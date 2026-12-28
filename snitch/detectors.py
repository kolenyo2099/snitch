"""Detector contract and local detector implementations. Pure array code, no I/O."""
from __future__ import annotations
import warnings
from contextlib import contextmanager
from dataclasses import dataclass, field

import numpy as np

from . import seasons

YEAR = seasons.YEAR


@dataclass(frozen=True)
class DetectorSpec:
    id: str
    version: str
    display_name: str
    sensor: str
    required_bands: list[str]
    needs_baseline: bool
    min_baseline_observations: int
    score_units: str
    score_polarity: str
    default_threshold: float
    threshold_semantics: str
    reference: dict
    param_schema: dict = field(default_factory=dict)
    kernel_radius_px: int = 0


@dataclass
class DetectorResult:
    score: np.ndarray
    valid: np.ndarray
    direction: dict | None
    aux: dict
    #: Everything the method has to say, stored with the run.
    notes: list[str]
    #: The notes that weaken *this* result. Limits that hold on every date belong in
    #: ``notes`` only: a caveat printed on every alert is a caveat nobody reads. None
    #: means every note counts.
    assumptions: list[str] | None = None


def index(data: dict, a: str, b: str) -> np.ndarray:
    """Normalised difference (a-b)/(a+b) with NaN propagation."""
    x, y = data[a], data[b]
    with np.errstate(invalid="ignore", divide="ignore"):
        return (x - y) / (x + y)


def _design(days: np.ndarray, harmonics: int) -> np.ndarray:
    cols = [np.ones_like(days), days / YEAR]
    for k in range(1, harmonics + 1):
        w = 2 * np.pi * k * days / YEAR
        cols += [np.cos(w), np.sin(w)]
    return np.stack(cols, axis=1)


def _least_squares(X: np.ndarray, Y: np.ndarray, good: np.ndarray) -> np.ndarray:
    """One regression per column of ``Y`` (dates by pixels), each over its own clear dates.
    NaN where a pixel has too few of them to say anything."""
    w = good.astype("float64")
    normal = np.einsum("tp,ti,tj->pij", w, X, X, optimize=True)
    rhs = np.einsum("tp,ti->pi", Y * w, X, optimize=True)
    # The pseudo-inverse is the same minimum-norm answer lstsq gives when a pixel was only
    # ever clear in one season and its seasonal terms cannot be told apart.
    coef = np.einsum("pij,pj->ip", np.linalg.pinv(normal, rcond=1e-12, hermitian=True), rhs,
                     optimize=True)
    coef[:, good.sum(0) < X.shape[1] + 2] = np.nan
    return coef


class HarmonicResidual:
    """CCDC-style: fit a harmonic model per pixel per index over the baseline,
    score new observations as residual / robust sigma (Zhu & Woodcock 2014)."""

    spec = DetectorSpec(
        id="harmonic_residual", version="1.0",
        display_name="Harmonic residual (CCDC-style)", sensor="S2",
        required_bands=["B04", "B08", "B11", "B12"],
        needs_baseline=True, min_baseline_observations=30,
        score_units="z", score_polarity="higher_is_more_change",
        default_threshold=3.0,
        threshold_semantics=("Robust standard deviations of the seasonal model "
                             "residual. 3.0 means the observation is 3 MAD-sigmas "
                             "away from what this pixel normally does on this date."),
        reference={"citation": "Zhu, Z. & Woodcock, C.E. (2014), RSE 144, 152-171.",
                   "url": "https://doi.org/10.1016/j.rse.2014.01.011"},
        param_schema={"harmonics": {"type": "integer", "default": 2, "refit": True},
                      "threshold": {"type": "number", "default": 3.0}},
    )

    INDICES = {"NDVI": ("B08", "B04"), "NBR": ("B08", "B12")}

    def fit_baseline(self, stack: list[tuple[float, dict]], params: dict) -> dict:
        """stack: list of (day_number, {band: 2D array}) sorted by date."""
        harmonics = params.get("harmonics", 2)
        days = np.array([d for d, _ in stack], dtype="float64")
        X = _design(days, harmonics)
        out = {"harmonics": harmonics, "n_obs": len(stack), "day0": days[0],
               "coef": {}, "sigma": {}}
        for name, (a, b) in self.INDICES.items():
            Y = np.stack([index(d, a, b) for _, d in stack])       # (t, y, x)
            t, ny, nx = Y.shape
            Yf = Y.reshape(t, -1).astype("float64")
            good = np.isfinite(Yf)
            coef = _least_squares(X, np.where(good, Yf, 0.0), good).astype("float32")
            resid = Yf - X @ coef
            resid[~good] = np.nan
            with _quiet():
                mad = np.nanmedian(np.abs(resid - np.nanmedian(resid, 0)), 0)
            sigma = np.where(np.isfinite(mad) & (mad > 0), 1.4826 * mad, np.nan)
            out["coef"][name] = coef.reshape((X.shape[1], ny, nx))
            out["sigma"][name] = sigma.reshape(ny, nx).astype("float32")
        return out

    def alignment_pair(self, target: dict, baseline: dict):
        """Comparable rasters for the stage-6 phase-correlation check: the model's
        mean-level plane and the observed index it predicts."""
        name = "NDVI"
        a, b = self.INDICES[name]
        return baseline["coef"][name][0], index(target, a, b)

    def score(self, day: float, target: dict, baseline: dict,
              params: dict) -> DetectorResult:
        notes: list[str] = []
        if baseline["n_obs"] < self.spec.min_baseline_observations:
            notes.append(f"BASELINE_TOO_SHORT: fitted on {baseline['n_obs']} "
                         f"observations, {self.spec.min_baseline_observations} "
                         "recommended; residual scale is unreliable.")
        X = _design(np.array([day]), baseline["harmonics"])[0]
        zs, direction, residuals = [], {}, {}
        for name, (a, b) in self.INDICES.items():
            obs = index(target, a, b)
            coef, sigma = baseline["coef"][name], baseline["sigma"][name]
            pred = np.tensordot(X, coef, axes=(0, 0))
            resid = obs - pred
            with np.errstate(invalid="ignore", divide="ignore"):
                zs.append(resid / sigma)
            residuals[name.lower()] = resid
            direction[name.lower()] = float(np.nanmedian(resid))
        z = np.stack(zs)
        # change-consistent direction only: a *drop* in NDVI/NBR
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            score = np.nanmax(-z, axis=0)
        valid = np.isfinite(score)
        score = np.where(valid, score, np.nan).astype("float32")
        if valid.sum() and np.nanmean(np.abs(np.stack(zs))[np.isfinite(np.stack(zs))]) > 10:
            notes.append("Residuals are unusually large everywhere; suspect an "
                         "unmasked cloud or a radiometric mismatch.")
        return DetectorResult(score, valid, direction,
                              {"baseline_n_obs": baseline["n_obs"],
                               "_residuals": residuals}, notes)


# --- radar detectors -------------------------------------------------------
#
# All take **linear gamma0 power** as loaded by the RTC adapter. The Wishart test must see it
# unfiltered, because filtering destroys the per-pixel statistics that the likelihood ratio
# is built on (spec §8, R7 limitations). The flood method averages over 50 m, as published.

#: Frozen, dry or soaked ground shifts the return of a whole scene by up to about this many
#: decibels. More than that is not weather.
WEATHER_DB = 4.0


@contextmanager
def _quiet():
    """A pixel that is NaN on every date is normal (RTC layover, AOI corners); numpy's
    all-NaN-slice warning for it is noise in the worker log, not information."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        yield


def _pols(params: dict, default: str) -> tuple[str, ...]:
    p = params.get("polarisation", default)
    return tuple(x.strip().upper() for x in (p if isinstance(p, list) else [p]))


def _db(x):
    with np.errstate(invalid="ignore", divide="ignore"):
        return 10.0 * np.log10(np.where(np.asarray(x) > 0, x, np.nan))


def _shifts(sample, pols) -> dict[str, np.ndarray]:
    """How far each whole scene lies above or below the usual, in decibels. ``sample`` is a
    coarse copy of every scene, so this also works for sites read in strips."""
    out = {}
    for pol in pols:
        y = np.stack([_db(d[pol]) for _, d in sample])
        with _quiet():
            off = np.nanmedian((y - np.nanmedian(y, axis=0)).reshape(len(y), -1), axis=1)
        out[pol] = np.clip(np.nan_to_num(off), -WEATHER_DB, WEATHER_DB)
    return out


def _shift(now_db: np.ndarray, usual_db: np.ndarray) -> float:
    """The same for one new scene, both averaged over their surroundings. Between single
    pixels the noise is as wide as the changes, and a flood over a third of the site would
    pull the median along and hide part of itself."""
    off = now_db - usual_db
    off = off[np.isfinite(off)]
    return float(np.clip(np.median(off), -WEATHER_DB, WEATHER_DB)) if off.size else 0.0


def _average(power: np.ndarray, radius: int) -> np.ndarray:
    """Mean over a disc of so many pixels, leaving gaps out and leaving them gaps."""
    from scipy.ndimage import convolve1d
    seen = np.isfinite(power)
    filled = np.where(seen, power, 0.0).astype("float32")
    r = np.arange(-radius, radius + 1)
    total, count = np.zeros_like(filled), np.zeros_like(filled)
    # A disc is a stack of rows, and a row is a running mean.
    for dy in r:
        half = int(np.sqrt(radius ** 2 - dy ** 2))
        line = np.ones(2 * half + 1, "float32")
        down = np.zeros(2 * radius + 1, "float32")
        down[radius + dy] = 1.0
        for field_, into in ((filled, total), (seen.astype("float32"), count)):
            into += convolve1d(convolve1d(field_, line, axis=1, mode="constant"),
                               down, axis=0, mode="constant")
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(seen, total / count, np.nan).astype("float32")


def _otsu(values: np.ndarray, bins: int = 256) -> float | None:
    """Otsu (1979) on a finite 1-D sample. Returns the threshold value."""
    v = values[np.isfinite(values)]
    if v.size < 64:
        return None
    hist, edges = np.histogram(v, bins=bins)
    w = hist.cumsum()
    centres = (edges[:-1] + edges[1:]) / 2
    m = (hist * centres).cumsum()
    total_w, total_m = w[-1], m[-1]
    w1 = total_w - w
    ok = (w > 0) & (w1 > 0)
    if not ok.any():
        return None
    with np.errstate(invalid="ignore", divide="ignore"):
        between = (total_m * w - m * total_w) ** 2 / (w * w1 * total_w ** 2)
    between = np.where(ok, between, -np.inf)
    return float(centres[int(np.argmax(between))])


def _seasonal_normal(stack, quantities: dict[str, callable]) -> dict:
    """What each quantity normally is on every day of the year, pixel by pixel, and how far
    clear dates stray from it."""
    days = [day for day, _ in stack]
    out = {"harmonics": 0, "n_obs": len(stack), "day0": days[0], "coef": {}, "sigma": {}}
    for name, of in quantities.items():
        out["coef"][name], out["sigma"][name] = seasons.learn(
            days, np.stack([of(data) for _, data in stack]))
    return out


def _odds(value, usual, spread, least: float):
    """Distance from normal, in normal spreads. ``least`` keeps ground that hardly varied
    from turning the noise of one image into an event."""
    with np.errstate(invalid="ignore"):
        return (value - usual) / np.maximum(spread, least)


def _too_short(baseline: dict, spec: DetectorSpec) -> list[str]:
    if baseline["n_obs"] >= spec.min_baseline_observations:
        return []
    return [f"BASELINE_TOO_SHORT: what is normal here was learned from {baseline['n_obs']} "
            f"images; {spec.min_baseline_observations} are recommended."]


def _gaussian_pdf(x, mean, sigma):
    sigma = np.maximum(sigma, 0.15)
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        return np.exp(-0.5 * ((x - mean) / sigma) ** 2) / sigma


class RaddProbabilistic:
    """RADD-style forest disturbance probability from dual-pol radar backscatter."""

    spec = DetectorSpec(
        id="radd_probabilistic", version="1.0",
        display_name="All-weather forest disturbance probability", sensor="S1",
        required_bands=["VV", "VH"], needs_baseline=True,
        min_baseline_observations=12, score_units="probability",
        score_polarity="higher_is_more_change", default_threshold=0.75,
        threshold_semantics=("Posterior probability that backscatter belongs to the "
                             "lower-return disturbance component after stable-forest "
                             "median normalisation."),
        reference={"citation": "Reiche et al. (2021), ERL 16, 024005.",
                   "url": "https://doi.org/10.1088/1748-9326/abd0a8"},
        param_schema={"flag_probability": {"type": "number", "default": 0.75},
                      "confirmation_probability": {"type": "number", "default": 0.975},
                      "disturbance_prior": {"type": "number", "default": 0.05},
                      "threshold": {"type": "number", "default": 0.75,
                                    "minimum": 0.5, "maximum": 0.999}},
    )
    POLS = ("VV", "VH")

    def fit_baseline(self, stack, params):
        out = {"harmonics": 0, "n_obs": len(stack), "day0": stack[0][0],
               "coef": {}, "sigma": {}}
        for pol in self.POLS:
            Y = np.stack([_db(d[pol]) for _, d in stack])
            with _quiet():
                q25, q75 = np.nanpercentile(Y, [25, 75], axis=0)
                spread = np.nanstd(Y, axis=0)
            low, high = q25, q75
            s_low = s_high = np.maximum(spread * 0.75, 0.5)
            for _ in range(20):
                p0 = _gaussian_pdf(Y, low, s_low)
                p1 = _gaussian_pdf(Y, high, s_high)
                den = p0 + p1 + 1e-12
                r0, r1 = p0 / den, p1 / den
                w0, w1 = np.nansum(r0, 0), np.nansum(r1, 0)
                low = np.nansum(r0 * Y, 0) / np.maximum(w0, 1e-6)
                high = np.nansum(r1 * Y, 0) / np.maximum(w1, 1e-6)
                s_low = np.sqrt(np.nansum(r0 * (Y - low) ** 2, 0) /
                                np.maximum(w0, 1e-6))
                s_high = np.sqrt(np.nansum(r1 * (Y - high) ** 2, 0) /
                                 np.maximum(w1, 1e-6))
            swap = low > high
            lo, hi = np.where(swap, high, low), np.where(swap, low, high)
            slo = np.where(swap, s_high, s_low)
            shi = np.where(swap, s_low, s_high)
            # Component scales travel as coefficient planes because the baseline COG
            # contract reserves `sigma` for one 2-D plane per variable.
            out["coef"][pol] = np.stack([lo, hi, slo, shi]).astype("float32")
            out["sigma"][pol] = np.maximum(spread, 0.15).astype("float32")
        return out

    def alignment_pair(self, target, baseline):
        return baseline["coef"]["VH"][1], _db(target["VH"])

    def score(self, day, target, baseline, params):
        # A monitored forest starts with a conservative disturbance prior; both
        # polarisations then update those odds from the fitted class likelihoods.
        previous = params.get("_previous_probability")
        if previous is None:
            prior = float(params.get("disturbance_prior", 0.05))
            prior = float(np.clip(prior, 1e-6, 1 - 1e-6))
            log_odds = np.full_like(target["VH"], np.log(prior / (1 - prior)),
                                    dtype="float64")
        else:
            previous = np.clip(np.asarray(previous, dtype="float64"), 1e-6, 1 - 1e-6)
            if previous.shape != target["VH"].shape:
                raise ValueError("previous RADD probability grid does not match target")
            log_odds = np.log(previous / (1 - previous))
        offsets = {}
        valid = np.ones_like(target["VH"], dtype=bool)
        for pol in self.POLS:
            x = _db(target[pol])
            forest = baseline["coef"][pol][1]
            finite = np.isfinite(x) & np.isfinite(forest)
            offset = float(np.nanmedian(x[finite] - forest[finite])) if finite.any() else 0.0
            offset = float(np.clip(offset, -1.5, 1.5))
            x = x - offset
            low, high, slo, shi = baseline["coef"][pol]
            # A shared scale keeps the posterior monotonic below the component
            # midpoint. Separate tiny EM variances can otherwise call an extreme
            # backscatter collapse "forest" merely because both densities underflow.
            shared = np.maximum((slo + shi) / 2.0, 0.35)
            log_low = -0.5 * ((x - low) / shared) ** 2
            log_high = -0.5 * ((x - high) / shared) ** 2
            log_odds += log_low - log_high
            valid &= np.isfinite(x) & np.isfinite(log_odds)
            offsets[f"{pol.lower()}_normalisation_db"] = offset
        clipped = np.clip(log_odds, -80, 80)
        probability = 1.0 / (1.0 + np.exp(-clipped))
        probability = np.where(valid, probability, np.nan).astype("float32")
        notes = []
        if baseline["n_obs"] < self.spec.min_baseline_observations:
            notes.append("BASELINE_TOO_SHORT: radar mixture components are unstable.")
        return DetectorResult(probability, valid, {"backscatter": "decrease"},
                              {**offsets, "baseline_n_obs": baseline["n_obs"],
                               "confirmation_probability": float(params.get(
                                   "confirmation_probability", 0.975)),
                               "previous_probability_used": previous is not None}, notes)


class DNBR:
    """Key & Benson's scaled differenced Normalized Burn Ratio, kept to ground that also
    looks burnt. The ratio alone cannot tell fire from a vineyard drying out in August, and
    over water it means nothing at all."""

    spec = DetectorSpec(
        id="dnbr", version="2.0", display_name="Burn extent and dNBR severity",
        sensor="S2", required_bands=["B03", "B8A", "B12"], needs_baseline=True,
        min_baseline_observations=6, score_units="scaled_dNBR",
        score_polarity="higher_is_more_change", default_threshold=100.0,
        threshold_semantics=("Usual minus current burn ratio, times 1000. 100 is the "
                             "published boundary of low severity. Ground scores zero "
                             "unless it also lost a fifth of its near-infrared and lies "
                             "three times its normal spread below its seasonal normal."),
        reference={"citation": "Key & Benson (2006), FIREMON RMRS-GTR-164-CD.",
                   "url": "https://www.fs.usda.gov/research/treesearch/24066"},
        param_schema={"threshold": {"type": "number", "default": 100.0}},
    )
    CLASSES = [(-np.inf, -250, "enhanced_regrowth_high"),
               (-250, -100, "enhanced_regrowth_low"),
               (-100, 100, "unburned"), (100, 270, "low"),
               (270, 440, "moderate_low"), (440, 660, "moderate_high"),
               (660, np.inf, "high")]
    #: Char swallows near-infrared; grass that only dries keeps most of it.
    DARKENING = 0.20
    SPREADS = 3.0
    #: Unburnt ground drifts with the season. What it drifts by is taken off, up to the
    #: range that Key & Benson call unburnt.
    DRIFT = 100.0

    @staticmethod
    def _nbr(data):
        return index(data, "B8A", "B12")

    def fit_baseline(self, stack, params):
        return _seasonal_normal(stack, {"NBR": self._nbr, "NIR": lambda d: d["B8A"],
                                        "GREEN": lambda d: d["B03"]})

    def alignment_pair(self, target, baseline):
        return baseline["coef"]["NBR"][0], self._nbr(target)

    def score(self, day, target, baseline, params):
        usual = {k: seasons.expected(v, day) for k, v in baseline["coef"].items()}
        dnbr = 1000.0 * (usual["NBR"] - self._nbr(target))
        valid = np.isfinite(dnbr)
        with np.errstate(invalid="ignore"):
            water = (target["B03"] > target["B8A"]) | (usual["GREEN"] > usual["NIR"])
            kept = target["B8A"] / usual["NIR"]
            unburnt = valid & ~water & (kept > 0.9)
            drift = (float(np.clip(np.median(dnbr[unburnt]), 0, self.DRIFT))
                     if unburnt.sum() >= 100 else 0.0)
            dnbr = dnbr - drift
            burnt = (valid & ~water & (kept < 1 - self.DARKENING)
                     & (dnbr > 1000.0 * self.SPREADS * baseline["sigma"]["NBR"]))
        score = np.where(burnt, dnbr, np.minimum(dnbr, 0.0))
        breaks = params.get("severity_breaks", [-250, -100, 100, 270, 440, 660])
        if len(breaks) != 6 or list(breaks) != sorted(breaks):
            raise ValueError("severity_breaks must contain six increasing numbers")
        names = [x[2] for x in self.CLASSES]
        edges = [-np.inf, *[float(x) for x in breaks], np.inf]
        counts = {name: int(((score >= lo) & (score < hi) & valid).sum())
                  for lo, hi, name in zip(edges[:-1], edges[1:], names)}
        return DetectorResult(np.where(valid, score, np.nan).astype("float32"), valid,
                              {"nbr": float(np.nanmedian(-dnbr / 1000.0))
                               if valid.any() else 0.0},
                              {"severity_pixel_counts": counts,
                               "severity_breaks": [float(x) for x in breaks],
                               "unburnt_drift": drift,
                               "baseline_n_obs": baseline["n_obs"],
                               "_residuals": {"nbr": -dnbr / 1000.0}},
                              _too_short(baseline, self.spec))


class MNDWIExtent:
    """Open water against what this ground normally is on this day of the year."""

    spec = DetectorSpec(
        id="mndwi_extent", version="2.0", display_name="Seasonal water extent change",
        sensor="S2", required_bands=["B03", "B08", "B11"], needs_baseline=True,
        min_baseline_observations=12, score_units="fraction",
        score_polarity="higher_is_more_change", default_threshold=0.10,
        threshold_semantics=("Water gained or lost, as a share of the water that is normal "
                             "here on this day of the year. 0.10 means ten percent. Ground "
                             "counts only if it is three times its normal spread away from "
                             "its seasonal normal, so a shore that moves every month does "
                             "not."),
        reference={"citation": "Xu (2006), IJRS 27(14), 3025-3033.",
                   "url": "https://doi.org/10.1080/01431160600589179"},
        param_schema={"threshold": {"type": "number", "default": 0.10, "minimum": 0.005},
                      "water_index": {"type": "number", "default": 0.0}},
    )
    SPREADS, LEAST = 3.0, 0.05
    #: Water is dark in near-infrared. Snow and cloud share its index, but not that.
    BRIGHT = 0.15
    #: A dry pan has no usual area to take a share of. This many pixels stand in for it.
    FEWEST = 25

    def _mndwi(self, data):
        index_ = index(data, "B03", "B11")
        with np.errstate(invalid="ignore"):
            return np.where(data["B08"] < self.BRIGHT, index_, np.minimum(index_, -0.05))

    def fit_baseline(self, stack, params):
        return _seasonal_normal(stack, {"MNDWI": self._mndwi})

    def alignment_pair(self, target, baseline):
        return baseline["coef"]["MNDWI"][0], self._mndwi(target)

    def score(self, day, target, baseline, params):
        cut = float(params.get("water_index", 0.0))
        now, usual = self._mndwi(target), seasons.expected(baseline["coef"]["MNDWI"], day)
        valid = np.isfinite(now) & np.isfinite(usual)
        with np.errstate(invalid="ignore"):
            odd = np.abs(_odds(now, usual, baseline["sigma"]["MNDWI"],
                               self.LEAST)) > self.SPREADS
            gained = valid & odd & (now > cut) & (usual <= cut)
            lost = valid & odd & (now <= cut) & (usual > cut)
        normal = int((valid & (usual > cut)).sum())
        share = (int(gained.sum()) - int(lost.sum())) / max(normal, self.FEWEST)
        score = np.where(gained if share > 0 else lost, abs(share), 0.0)
        return DetectorResult(np.where(valid, score, np.nan).astype("float32"), valid,
                              {"water_extent": "increase" if share > 0 else
                               "decrease" if share < 0 else "same", "fraction": share},
                              {"water_index": cut, "usual_water_pixels": normal,
                               "gained_pixels": int(gained.sum()),
                               "lost_pixels": int(lost.sum()),
                               "baseline_n_obs": baseline["n_obs"]},
                              _too_short(baseline, self.spec))


class BuiltupDual:
    """Optical and radar built-up evidence fused on the shared analysis grid."""

    spec = DetectorSpec(
        id="builtup_dual", version="2.0", display_name="Built-up expansion evidence",
        sensor="S2", required_bands=["B02", "B03", "B04", "B08", "B11", "B12"],
        needs_baseline=True, min_baseline_observations=12, score_units="z",
        score_polarity="higher_is_more_change", default_threshold=3.0,
        threshold_semantics=("How many times its normal spread the ground lies above its "
                             "seasonal normal. In optical images that is the weaker of the "
                             "built-up index and visible brightness, so both must rise; in "
                             "radar it is a significant increase in the return."),
        reference={"citation": "Zha, Gao & Ni (2003), IJRS 24(3), 583-594.",
                   "url": "https://doi.org/10.1080/01431160304987"},
        param_schema={"threshold": {"type": "number", "default": 3.0},
                      "optical_z_threshold": {"type": "number", "default": 3.0},
                      "radar_z_threshold": {"type": "number", "default": 3.0},
                      "enl": {"type": "number", "default": 4.4}},
    )
    #: The least spread to assume: index points, and reflectance.
    LEAST = {"NDBI": 0.03, "BRIGHTNESS": 0.01}

    @staticmethod
    def _ndbi(data):
        return index(data, "B11", "B08")

    @staticmethod
    def _brightness(data):
        return (data["B02"] + data["B03"] + data["B04"]) / 3

    def fit_baseline(self, stack, params):
        return _seasonal_normal(stack, {"NDBI": self._ndbi, "BRIGHTNESS": self._brightness})

    def radar_levels(self, sample) -> dict:
        return WishartOmnibus().levels(sample, {})

    def fit_radar_baseline(self, stack, levels: dict | None = None):
        """The radar half, under names that do not collide with the optical one."""
        radar = WishartOmnibus().fit_baseline(stack, {"_levels": levels})
        return {**radar, **{part: {f"RADAR_{k}": v for k, v in radar[part].items()}
                            for part in ("coef", "sigma")}}

    def alignment_pair(self, target, baseline):
        return baseline["coef"]["NDBI"][0], self._ndbi(target)

    def score(self, day, target, baseline, params):
        now = {"NDBI": self._ndbi(target), "BRIGHTNESS": self._brightness(target)}
        usual = {k: seasons.expected(baseline["coef"][k], day) for k in now}
        residuals = {k.lower(): now[k] - usual[k] for k in now}
        optical = np.minimum(*(_odds(now[k], usual[k], baseline["sigma"][k], self.LEAST[k])
                               for k in now))
        radar, watched = None, 0
        if (all(p in target for p in WishartOmnibus.POLS)
                and "RADAR_VV" in baseline["coef"]):
            from scipy.stats import norm
            watched = int(baseline["coef"]["_RADAR_COUNT"][0, 0, 0])
            wishart = WishartOmnibus().score(
                day, {p: target[p] for p in WishartOmnibus.POLS},
                {"n_obs": watched, "harmonics": 0, "day0": baseline["day0"],
                 **{part: {k.removeprefix("RADAR_"): v for k, v in baseline[part].items()
                           if k.startswith("RADAR_")} for part in ("coef", "sigma")}},
                {"enl": params.get("enl", 4.4)})
            with np.errstate(invalid="ignore"):
                strength = norm.isf(np.clip(wishart.score, 1e-12, 1 - 1e-12))
            radar = np.where(wishart.aux["_loewner"]["increase"], strength, 0.0)
        score = np.fmax(optical, radar) if radar is not None else optical
        valid = np.isfinite(score)
        agreement = ((optical >= float(params.get("optical_z_threshold", 3.0))) &
                     (radar >= float(params.get("radar_z_threshold", 3.0)))
                     if radar is not None else np.zeros_like(valid))
        notes = _too_short(baseline, self.spec) + ([] if radar is not None else [
            "No same-orbit radar observation was available near this optical date; "
            "confirmation therefore requires three optical observations."])
        return DetectorResult(np.where(valid, score, np.nan).astype("float32"), valid,
                              {k: float(np.nanmedian(v)) for k, v in residuals.items()
                               if np.isfinite(v).any()},
                              {"_residuals": residuals,
                               "streams": (["optical", "radar"] if radar is not None
                                           else ["optical"]),
                               "_cross_stream_agreement": agreement,
                               "radar_baseline_n_obs": watched,
                               "baseline_n_obs": baseline["n_obs"]}, notes)


class SeasonalDistance:
    """How far a pixel is from its own seasonal normal, in all bands together. This is the
    test at the heart of COLD, which watches the same ground image after image. Comparing two
    dates cannot do that: something always differs between two dates."""

    BANDS = ("B02", "B03", "B04", "B08", "B11", "B12")
    spec = DetectorSpec(
        id="seasonal_distance", version="1.0", display_name="Distance from the seasonal normal",
        sensor="S2", required_bands=list(BANDS), needs_baseline=True,
        min_baseline_observations=12, score_units="z",
        score_polarity="higher_is_more_change", default_threshold=3.0,
        threshold_semantics=("Average distance from the seasonal normal over six bands, in "
                             "multiples of the ground's own normal spread. 3 means three "
                             "times further off than usual."),
        reference={"citation": "Zhu et al. (2020), RSE 238, 111116.",
                   "url": "https://doi.org/10.1016/j.rse.2019.03.009"},
        param_schema={"threshold": {"type": "number", "default": 3.0}},
    )
    #: The least spread to assume, in reflectance: what the correction for the atmosphere
    #: leaves behind even over ground that never changes.
    LEAST = 0.008
    #: The same error can shift a whole scene by this much.
    HAZE = 0.02
    #: No single band counts for more than this many spreads, so none can raise an alert alone.
    MOST = 5.0
    #: The darkest a cloud's shadow makes the ground.
    SHADE = 0.3

    def fit_baseline(self, stack, params):
        return _seasonal_normal(stack, {b: (lambda d, band=b: d[band]) for b in self.BANDS})

    def alignment_pair(self, target, baseline):
        return baseline["coef"]["B04"][0], target["B04"]

    def _haze(self, off) -> float:
        seen = off[np.isfinite(off)]
        return float(np.clip(np.median(seen), -self.HAZE, self.HAZE)) if seen.size else 0.0

    def _distance(self, now, usual, baseline):
        return np.sqrt(sum(
            np.minimum(np.abs(_odds(now[b], usual[b], baseline["sigma"][b], self.LEAST)),
                       self.MOST) ** 2 for b in self.BANDS) / len(self.BANDS))

    def score(self, day, target, baseline, params):
        usual = {b: seasons.expected(baseline["coef"][b], day) for b in self.BANDS}
        now = {b: target[b] - self._haze(target[b] - usual[b]) for b in self.BANDS}
        # The shadow of a cloud nobody saw darkens the ground alike in every band. Only what
        # is left after lighting it up again is a change of the ground itself.
        with _quiet():
            light = np.clip(np.median([now[b] / usual[b] for b in ("B04", "B08", "B11", "B12")],
                                      axis=0), self.SHADE, 1.0)
        lit = {b: v / light for b, v in now.items()}
        score = np.minimum(self._distance(now, usual, baseline), self._distance(lit, usual, baseline))
        valid = np.isfinite(score)
        residuals = {name: index(target, a, b) - index(usual, a, b)
                     for name, a, b in (("ndvi", "B08", "B04"), ("nbr", "B08", "B12"))}
        return DetectorResult(np.where(valid, score, np.nan).astype("float32"), valid,
                              {k: float(np.nanmedian(v)) for k, v in residuals.items()
                               if np.isfinite(v).any()},
                              {"baseline_n_obs": baseline["n_obs"], "_residuals": residuals},
                              _too_short(baseline, self.spec))


class S1RatioFlood:
    """R4. Backscatter on Sentinel-1 against the reference period, both in decibels. Open
    water throws the radar beam away from the satellite, so flooding shows as a large drop.

    The published rule divides decibels by decibels. Read as linear power, its 1.25 is a drop
    of 1 dB, which every pixel shows on every other date by speckle alone."""

    spec = DetectorSpec(
        id="s1_ratio_flood", version="2.0",
        display_name="Flood extent (S1 backscatter ratio)", sensor="S1",
        required_bands=["VV", "VH"],
        needs_baseline=True, min_baseline_observations=8,
        score_units="ratio", score_polarity="higher_is_more_change",
        default_threshold=1.25,
        threshold_semantics=("Backscatter now divided by the usual, both in decibels: 1.25 "
                             "is a fall from -16 to -20 dB. It is the UN-SPIDER recommended "
                             "value. Ground scores 1, no evidence, unless it is also darker "
                             "than its own history explains. In `otsu` mode the threshold is "
                             "derived from this scene's own histogram and recorded on the "
                             "run."),
        reference={"citation": ("UN-SPIDER Recommended Practice: Flood Mapping and "
                                "Damage Assessment Using Sentinel-1 SAR Data in "
                                "Google Earth Engine; DeVries et al. (2020), RSE 240, "
                                "111664; Otsu, N. (1979), IEEE TSMC 9(1), 62-66."),
                   "url": "https://doi.org/10.1016/j.rse.2020.111664"},
        param_schema={"polarisation": {"type": "string", "default": "VH",
                                       "enum": ["VH", "VV"]},
                      "threshold_mode": {"type": "string", "default": "fixed",
                                         "enum": ["fixed", "otsu"]},
                      "threshold": {"type": "number", "default": 1.25, "minimum": 1.01,
                                    "maximum": 3.0},
                      "max_slope_deg": {"type": "number", "default": 5.0}},
        kernel_radius_px=5,             # 50 m, as published
    )
    POLS = ("VV", "VH")
    #: Below normal by this many times the ground's own spread, or it is not news.
    SPREADS, LEAST = 2.0, 0.5
    #: Water is darker than this in any wind, in decibels.
    DARK = {"VH": -17.0, "VV": -12.0}

    def levels(self, sample, params) -> dict:
        return _shifts(sample, self.POLS)

    def fit_baseline(self, stack: list[tuple[float, dict]], params: dict) -> dict:
        levels = params.get("_levels") or self.levels(stack, params)
        out = {"harmonics": 0, "n_obs": len(stack), "day0": stack[0][0],
               "coef": {}, "sigma": {}}
        for pol in self.POLS:
            y = np.stack([_db(_average(d[pol], self.spec.kernel_radius_px)) - shift
                          for (_, d), shift in zip(stack, levels[pol])])
            with _quiet():
                # A median, because one flooded date among the references must not move it.
                out["coef"][pol] = np.nanmedian(y, axis=0)[None].astype("float32")
                out["sigma"][pol] = np.nanstd(y, axis=0).astype("float32")
        return out

    def alignment_pair(self, target: dict, baseline: dict):
        pol = _pols({}, "VH")[0]
        return baseline["coef"][pol][0], _db(target[pol])

    def score(self, day: float, target: dict, baseline: dict,
              params: dict) -> DetectorResult:
        pol = _pols(params, "VH")[0]
        usual = baseline["coef"][pol][0]
        now = _db(_average(target[pol], self.spec.kernel_radius_px))
        # Frost and drought darken everything. A flood darkens some of it.
        weather = min(_shift(now, usual), 0.0)
        drop = now - weather - usual
        with np.errstate(invalid="ignore", divide="ignore"):
            ratio = (now - weather) / np.minimum(usual, -1.0)
            unusual = drop < -self.SPREADS * np.maximum(baseline["sigma"][pol], self.LEAST)
            ratio = np.where(unusual & (now < self.DARK[pol]), ratio, np.minimum(ratio, 1.0))
        valid = np.isfinite(now) & np.isfinite(usual)
        assumptions = _too_short(baseline, self.spec)
        if weather < -1.5:
            assumptions.append(
                f"The whole site returned {-weather:.1f} dB less than usual, which is what "
                "frozen or very dry ground does. That much was left out, so a flood that "
                "covers most of the site would look smaller than it is.")
        aux: dict = {"polarisation": pol, "baseline_n_obs": baseline["n_obs"],
                     "scene_shift_db": weather,
                     "threshold_mode": params.get("threshold_mode", "fixed"),
                     "_residuals": {f"{pol.lower()}_db": drop}}
        if params.get("threshold_mode") == "otsu":
            cut = _otsu(np.where(valid, (now - weather) / np.minimum(usual, -1.0), np.nan))
            if cut is None or cut <= 1.0:
                assumptions.append("Otsu could not find a split in this scene; the fixed "
                                   "threshold was used instead.")
            else:
                aux["derived_threshold"] = float(cut)
        return DetectorResult(
            np.where(valid, ratio, np.nan).astype("float32"), valid,
            {f"{pol.lower()}_db": float(np.nanmedian(drop)) if valid.any() else 0.0},
            aux, assumptions=assumptions, notes=assumptions + [
                "SAR reads smooth dry surfaces — tarmac, sand, dry riverbeds — as "
                "water, under-detects flooding beneath vegetation canopy and in dense "
                "urban areas because of double bounce, and loses open water entirely "
                "when wind roughens the surface."],
            )


class WishartOmnibus:
    """R7. Omnibus likelihood-ratio test for equality of the (diagonal) dual-pol
    covariance matrix between the baseline period and this observation (Conradsen et al.
    2016).

    The published test allows for speckle and nothing else, while fields, car parks and wet
    soil never return the same twice. Two things make its p-value honest on real ground: the
    shift of the scene as a whole is taken out, and the statistic is divided by how much more
    than speckle this pixel varied during the baseline period."""

    spec = DetectorSpec(
        id="wishart_omnibus", version="2.0",
        display_name="Site activity (Wishart omnibus change test)", sensor="S1",
        required_bands=["VV", "VH"],
        needs_baseline=True, min_baseline_observations=8,
        score_units="p_value", score_polarity="lower_is_more_change",
        default_threshold=0.01,
        threshold_semantics=("Per-pixel probability of seeing this much difference when "
                             "nothing changed, given speckle and how much this ground "
                             "normally varies. At 0.01, one pixel in a hundred is expected "
                             "to cross by chance alone; the run summary states that "
                             "expected count for this AOI."),
        reference={"citation": ("Conradsen, K., Nielsen, A.A. & Skriver, H. (2016). "
                                "Determining the points of change in time series of "
                                "polarimetric SAR data. IEEE TGRS 54(5), 3007-3024."),
                   "url": "https://doi.org/10.1109/TGRS.2015.2510160"},
        param_schema={"enl": {"type": "number", "default": 4.4, "refit": True},
                      "threshold": {"type": "number", "default": 0.01, "minimum": 1e-12,
                                    "maximum": 0.2}},
    )

    POLS = ("VV", "VH")
    #: Radius, in pixels, over which the scene's overall shift is averaged.
    SURROUNDINGS = 5

    def levels(self, sample, params) -> dict:
        return _shifts(sample, self.POLS)

    @classmethod
    def _statistic(cls, reference: dict, now: dict, n1, n2):
        """-2lnQ for equality of two complex Wishart scale matrices, diagonal case. Two
        channels, so two degrees of freedom, and a mean of 2 under speckle alone."""
        total = 0.0
        with np.errstate(invalid="ignore", divide="ignore"):
            for p in cls.POLS:
                pooled = (n1 * reference[p] + n2 * now[p]) / (n1 + n2)
                total = total + 2.0 * ((n1 + n2) * np.log(pooled)
                                       - n1 * np.log(reference[p]) - n2 * np.log(now[p]))
        return total

    def fit_baseline(self, stack: list[tuple[float, dict]], params: dict) -> dict:
        """The sufficient statistic for a Wishart period is the mean intensity per
        channel; the period's equivalent number of looks is ENL times the number of
        observations that went into it."""
        enl = float(params.get("enl", 4.4))
        levels = params.get("_levels") or self.levels(stack, params)
        out = {"harmonics": 0, "n_obs": len(stack), "day0": stack[0][0],
               "coef": {}, "sigma": {}}
        power, total, count = {}, {}, {}
        for pol in self.POLS:
            y = np.stack([d[pol] / 10 ** (shift / 10)
                          for (_, d), shift in zip(stack, levels[pol])])
            with _quiet():
                usual = np.nanmedian(_db(y), axis=0)
            power[pol], count[pol] = y, np.isfinite(y).sum(0)
            total[pol] = np.nansum(y, axis=0)
            with np.errstate(invalid="ignore", divide="ignore"):
                mean = total[pol] / count[pol]
            out["coef"][pol] = np.stack([mean, usual]).astype("float32")
            out["sigma"][pol] = count[pol].astype("float32")
        # Each date against all the others: a pixel that keeps failing the test while nothing
        # happens varies by more than speckle.
        spare, terms = np.zeros(mean.shape), np.zeros(mean.shape)
        for i in range(len(stack)):
            others = {}
            for p in self.POLS:
                with np.errstate(invalid="ignore", divide="ignore"):
                    others[p] = (total[p] - np.nan_to_num(power[p][i])) / (count[p] - 1)
            stat = self._statistic(others, {p: power[p][i] for p in self.POLS},
                                   enl * (count["VV"] - 1), enl)
            seen = np.isfinite(stat)
            spare += np.where(seen, stat, 0.0)
            terms += seen
        out["coef"]["UNREST"] = (spare / np.maximum(terms, 1) / 2.0)[None].astype("float32")
        out["sigma"]["UNREST"] = terms.astype("float32")
        return out

    def alignment_pair(self, target: dict, baseline: dict):
        return baseline["coef"]["VV"][1], _db(target["VV"])

    def score(self, day: float, target: dict, baseline: dict,
              params: dict) -> DetectorResult:
        from scipy.ndimage import uniform_filter
        from scipy.stats import chi2

        enl = float(params.get("enl", 4.4))
        shifts = {p: _shift(_db(_average(target[p], self.SURROUNDINGS)),
                            _db(_average(baseline["coef"][p][0], self.SURROUNDINGS)))
                  for p in self.POLS}
        now = {p: target[p] / 10 ** (shifts[p] / 10) for p in self.POLS}
        usual = {p: baseline["coef"][p][0] for p in self.POLS}
        looks = enl * np.nanmax(np.stack([baseline["sigma"][p] for p in self.POLS]), 0)
        stat = self._statistic(usual, now, looks, enl)
        # The unrest of one pixel over a few dates is itself uncertain; its surroundings
        # steady it. Speckle is the least there can be.
        unrest = np.maximum(uniform_filter(
            np.nan_to_num(baseline["coef"]["UNREST"][0], nan=1.0), 5), 1.0)
        # Identical means give zero, and rounding can take that just below: no evidence of
        # change, which is an answer, not a gap in the data.
        stat = np.where(np.isfinite(stat), np.maximum(stat, 0.0), np.nan) / unrest
        p_value = chi2.sf(stat, len(self.POLS)).astype("float32")
        valid = np.isfinite(p_value)
        p_value = np.where(valid, p_value, 1.0).astype("float32")   # 1.0 = no evidence

        # Loewner order: is the change an increase in both channels, a decrease in
        # both, or neither? "Indefinite" is a real and common answer and saying so
        # beats forcing a direction the data does not support.
        up = np.all([now[p] > usual[p] for p in self.POLS], axis=0)
        down = np.all([now[p] < usual[p] for p in self.POLS], axis=0)
        alpha = float(params.get("threshold", self.spec.default_threshold))
        by_chance = int(round(alpha * int(valid.sum())))
        assumptions = _too_short(baseline, self.spec)
        largest = max(shifts.values(), key=abs)
        if abs(largest) > 1.5:
            assumptions.append(
                f"The whole site returned {abs(largest):.1f} dB "
                f"{'more' if largest > 0 else 'less'} than usual, as wet, frozen or very dry "
                "ground does. That was taken as weather, so a change that covers most of the "
                "site at once would look smaller than it is.")
        return DetectorResult(
            p_value, valid, None,
            {"baseline_n_obs": baseline["n_obs"], "enl": enl, "alpha": alpha,
             "scene_shift_db": {p.lower(): v for p, v in shifts.items()},
             "unrest_p50": float(np.median(unrest[valid])) if valid.any() else 1.0,
             "expected_false_positives": by_chance,
             "_loewner": {"increase": up, "decrease": down}},
            assumptions + [
                f"At alpha={alpha:g} over {int(valid.sum())} valid pixels, {by_chance} pixels "
                "are expected to cross by chance alone; the minimum mapping unit is what "
                "suppresses them.",
                "The Wishart model assumes unfiltered multilook intensities. Speckle "
                "filtering this input would invalidate the p-value."],
            assumptions)


class PwttDamage:
    """R9. Pixel-Wise T-Test battle-damage detection (Ballinger 2025).

    Unlike every other detector here this one is not pure array code: the statistic is
    defined on Earth Engine's own `S1_GRD_FLOAT` preprocessing and on Dynamic World,
    so it is computed server-side by the published `pwtt` package and only the
    finished raster is brought back to the analysis grid. Reimplementing it on local
    RTC arrays would change the numbers, which is precisely what must not happen to a
    method whose value is that it is the published one. The Earth Engine call lives in
    `snitch.pwtt`; this class only frames it as a detector.

    The two-period test is unchanged. It is evaluated once per new acquisition with
    the post-event window *ending* on that acquisition, so a forward run never reads
    imagery it could not have seen.
    """

    spec = DetectorSpec(
        id="pwtt_damage", version="1.0",
        display_name="Battle damage (Pixel-Wise T-Test)", sensor="S1",
        required_bands=["VV", "VH"],
        # The reference period is a date window evaluated inside Earth Engine, not a
        # fitted baseline artifact, so no baseline job runs for this method.
        needs_baseline=False, min_baseline_observations=0,
        score_units="t_statistic", score_polarity="higher_is_more_change",
        default_threshold=3.3,
        threshold_semantics=("Multi-scale two-sample t statistic on log Sentinel-1 "
                             "backscatter, pre-conflict period versus the two months "
                             "ending on this acquisition. The published cut is 3; the "
                             "reference application ships 3.3."),
        reference={"citation": ("Ballinger, O. (2025). The Pixelwise T-Test: a new "
                                "algorithm for battle damage detection using "
                                "Sentinel-1 imagery. Remote Sensing of Environment."),
                   "url": "https://www.sciencedirect.com/science/article/pii/S0034425725004298"},
        param_schema={"war_start": {"type": "string", "default": None},
                      "pre_interval": {"type": "number", "default": 12.0},
                      "post_interval": {"type": "number", "default": 2.0},
                      "threshold": {"type": "number", "default": 3.3}},
    )

    def score(self, day: float, target: dict, baseline: dict | None,
              params: dict) -> DetectorResult:
        from datetime import datetime

        from . import pwtt

        aoi, sensed_at = params.get("_aoi"), params.get("_sensed_at")
        if not aoi or not sensed_at:
            raise ValueError("the PWTT detector needs the AOI and the acquisition "
                             "date; it is driven by the pipeline, not called directly")
        if not params.get("war_start"):
            raise ValueError(
                "This method needs a conflict start date. Set the `war_start` "
                "parameter on the methodology (the date the pre-conflict reference "
                "period ends).")
        settings = pwtt._params({k: params.get(k) for k in
                                 ("pre_interval", "post_interval", "threshold")})
        settings["war_start"] = str(params["war_start"])[:10]
        settings["inference_start"] = pwtt.window_for(sensed_at, settings)

        shape = next(v.shape for k, v in target.items() if not k.startswith("_"))
        war = datetime.fromisoformat(settings["war_start"])
        if datetime.fromisoformat(settings["inference_start"]) < war:
            # The post-event window would reach back across the conflict start and
            # compare the reference period against itself. Saying so beats a score.
            return DetectorResult(
                np.full(shape, np.nan, "float32"), np.zeros(shape, bool), None,
                {"inference_start": settings["inference_start"],
                 "war_start": settings["war_start"]},
                [f"The two-month window ending on {sensed_at[:10]} starts before the "
                 f"conflict date {settings['war_start']}, so no damage test is "
                 "possible for this acquisition."])

        coverage = pwtt.coverage(aoi, settings)
        score = pwtt.t_statistic_grid(aoi, settings, target["_crs"],
                                      target["_transform"], shape,
                                      scale=float(params.get("resolution_m", 10.0)))
        valid = np.isfinite(score)
        notes = []
        floor = int(params.get("min_scenes_per_orbit", 4))
        if min(coverage["min_pre_scenes_per_orbit"],
               coverage["min_post_scenes_per_orbit"]) < floor:
            notes.append(
                f"BASELINE_TOO_SHORT: the thinnest orbit contributes "
                f"{coverage['min_pre_scenes_per_orbit']} pre-conflict and "
                f"{coverage['min_post_scenes_per_orbit']} post-event scenes; the "
                "normal approximation behind the p-values assumes more.")
        assumptions = list(notes)
        notes.append("Damage is scored only where Dynamic World reported built-up "
                     "cover above 0.1 before the conflict; everything outside that "
                     "mask is unscored, not undamaged.")
        return DetectorResult(
            np.where(valid, score, np.nan).astype("float32"), valid, None,
            {"compute_backend": "gee", "method_windows": settings,
             "coverage": coverage,
             "eecu_estimate": pwtt.eecu_estimate(shape, coverage["post_scenes"])},
            notes, assumptions)


REGISTRY = {d.spec.id: d for d in [
    HarmonicResidual(), RaddProbabilistic(), DNBR(), S1RatioFlood(), MNDWIExtent(),
    BuiltupDual(), WishartOmnibus(), SeasonalDistance(), PwttDamage(),
]}
