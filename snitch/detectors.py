"""Detector contract and local detector implementations. Pure array code, no I/O."""
from __future__ import annotations
import itertools
import warnings
from contextlib import contextmanager
from dataclasses import dataclass, field

import numpy as np

from . import pwtt, seasons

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
    #: How far around each pixel it looks, and how far around the site it has to, to know what
    #: the weather did.
    kernel_radius_px: int = 0
    surroundings_px: int = 0
    #: Compares every radar orbit with itself, so the site need not settle for one.
    every_orbit: bool = False
    #: Judges an image together with those of so many days before it. The first check of a site
    #: goes back further by that much, or the first results would know less than later ones.
    together_with_days: int = 0
    #: What makes a change certain for this method, in words that go on from "once". Beside so
    #: many images in a row, or, for a recipe that does not count images, instead of them.
    proof: str | None = None
    #: Watches trees by radar, which may see for months no difference between those that stand and
    #: those that lie. So when they were felled, photographs have to say.
    watches_trees: bool = False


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


class HarmonicResidual:
    """How much of its green the ground has lost, against what grows there on that day of the year.

    The idea is that of CCDC (Zhu & Woodcock 2014): every pixel has a seasonal curve of its own,
    and what lies far below it on image after image is a change. CCDC fits its curves again with
    every image. Fitted once, they went on along their trend, and within two years a fifth to a
    half of quiet ground counted as lost (experiments/README.md, section 12). The rest is Snitch's
    own: no trend, both indices have to fall, a real share of the green has to be gone and not
    only more than usual, and what the whole site lost on that day is taken for weather."""

    spec = DetectorSpec(
        id="harmonic_residual", version="2.0",
        display_name="Green lost against the seasonal normal (S2)", sensor="S2",
        required_bands=["B04", "B08", "B12"],
        needs_baseline=True, min_baseline_observations=30,
        score_units="z", score_polarity="higher_is_more_change",
        default_threshold=3.0,
        threshold_semantics=("3 means that a quarter of the usual green is gone, and that this is "
                             "three times as much as the ground normally varies. 4 asks for a "
                             "third and four times, 6 for half and six times. The vegetation "
                             "index and the burn ratio must both show it. What the whole site "
                             "lost on that day is left out, up to 15 % of its green."),
        reference={"citation": "Zhu, Z. & Woodcock, C.E. (2014), RSE 144, 152-171.",
                   "url": "https://doi.org/10.1016/j.rse.2014.01.011"},
        param_schema={"threshold": {"type": "number", "default": 3.0}},
    )

    INDICES = {"NDVI": ("B08", "B04"), "NBR": ("B08", "B12")}
    #: What bare ground shows in each of them. What lies above that is the green.
    BARE = {"NDVI": 0.15, "NBR": 0.0}
    #: Ground with a lower usual NDVI than this on that day has nothing to lose.
    GREEN = 0.25
    #: So many normal spreads weigh as much as all of the green.
    ALL = 12.0
    #: The least spread to assume, in either index.
    LEAST = 0.02
    #: Drought, smoke and haze take up to this share of the green from a whole site.
    WEATHER = 0.15

    def fit_baseline(self, stack, params):
        return _seasonal_normal(stack, {name: (lambda d, a=a, b=b: index(d, a, b))
                                        for name, (a, b) in self.INDICES.items()})

    def alignment_pair(self, target, baseline):
        """Comparable rasters for the check that images lie on top of each other: the usual
        level of an index, and what this image shows of it."""
        return baseline["coef"]["NDVI"][0], index(target, *self.INDICES["NDVI"])

    def spread(self, baseline, name: str, day) -> np.ndarray:
        """How far an index normally strays from its curve."""
        return np.maximum(baseline["sigma"][name], self.LEAST)

    def score(self, day, target, baseline, params):
        usual = {name: seasons.expected(of, day) for name, of in baseline["coef"].items()}
        off = {name: index(target, *bands) - usual[name] for name, bands in self.INDICES.items()}
        gone, times, weather = [], [], {}
        with np.errstate(invalid="ignore"):
            green = usual["NDVI"] >= self.GREEN
            for name, bare in self.BARE.items():
                had = np.maximum(usual[name] - bare, 0.1)
                lost = -off[name] / had
                tells = lost[green & np.isfinite(lost)]
                less = float(np.median(tells)) if tells.size >= 100 else 0.0
                weather[name.lower()] = float(np.clip(less, 0, self.WEATHER))
                gone.append(lost - weather[name.lower()])
                times.append(gone[-1] * had / self.spread(baseline, name, day))
            lost = np.min(gone, axis=0)
            score = np.minimum(self.ALL * lost, np.min(times, axis=0))
            score = np.where(green, score, np.minimum(score, 0))
        valid = np.isfinite(score)
        residuals = {name.lower(): v for name, v in off.items()}
        return DetectorResult(
            np.where(valid, score, np.nan).astype("float32"), valid,
            {k: float(np.nanmedian(v)) for k, v in residuals.items() if np.isfinite(v).any()},
            {"baseline_n_obs": baseline["n_obs"], "green_lost_everywhere": weather,
             "_residuals": {**residuals, "green": -lost}},
            _too_short(baseline, self.spec))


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


#: Open water usually sends less than this back in VH, in decibels, and in VV its echo differs
#: from image to image by more than that, with the wind. Dry sand is as dark, and stays the same.
#: (experiments/README.md, section 10)
WATER_DB, WIND_DB = -20.0, 1.0


def _open_water(vh_db: np.ndarray, vv_spread: np.ndarray) -> np.ndarray:
    """By the usual echo in VH, and by how much the one in VV varies."""
    with np.errstate(invalid="ignore"):
        return (vh_db < WATER_DB) & (vv_spread > WIND_DB)


def _enough(ground: np.ndarray, m2: float, seen: np.ndarray) -> np.ndarray:
    """This ground, or all there is if less than 4 ha of it are in sight. ``m2`` is the size of
    one of its squares."""
    return ground if int((ground & seen).sum()) * m2 >= 40_000 else np.ones_like(ground)


def _shifts(sample, block: int = 5) -> dict[str, np.ndarray]:
    """How far the land in each scene lies above or below the usual, in decibels. ``sample`` is
    a coarse copy of every scene, so this also works for sites read in strips. Open water does
    not count: its echo goes with the wind, and by the sea that would pass for the weather of
    everything."""
    y = {pol: np.stack([_db(d[pol]) for _, d in sample]) for pol in ("VV", "VH")}
    with _quiet():
        usual = {pol: np.nanmedian(v, axis=0) for pol, v in y.items()}
        water = _open_water(usual["VH"], np.nanstd(y["VV"], axis=0))
        tells = _enough(~water, 100 * block ** 2, np.isfinite(usual["VH"]))
        off = {pol: np.nanmedian((v - usual[pol])[:, tells], axis=1) for pol, v in y.items()}
    return {pol: np.clip(np.nan_to_num(v), -WEATHER_DB, WEATHER_DB) for pol, v in off.items()}


def _shift(now_db: np.ndarray, usual_db: np.ndarray) -> float:
    """The same for one new scene, both averaged over their surroundings. Between single
    pixels the noise is as wide as the changes, and a flood over a third of the site would
    pull the median along and hide part of itself."""
    return _middle(now_db - usual_db)


def _middle(off: np.ndarray, most: float = WEATHER_DB) -> float:
    off = off[np.isfinite(off)]
    return float(np.clip(np.median(off), -most, most)) if off.size else 0.0


def _middles(n: int, every: int, around: int) -> np.ndarray:
    """Where the parts of a side of ``n`` pixels have their middles, one ``every`` so many, each
    with all that lies ``around`` it. A side that is hardly longer than one part has one."""
    more = max(0, round((n - 2 * around) / every))
    return np.linspace(around, n - around, more + 1) if more else np.array([n / 2])


def _between(parts: np.ndarray, middles: list[np.ndarray], shape: tuple) -> np.ndarray:
    """For every pixel, what is known at the middles of the parts around it, by distance."""
    rows, columns = (np.stack([np.interp(np.arange(n), at, one) for one in np.eye(len(at))])
                     for n, at in zip(shape, middles))
    return (rows.T @ parts @ columns).astype("float32")


def _average(power: np.ndarray, radius: int) -> np.ndarray:
    """Mean over a disc of so many pixels, leaving gaps out and leaving them gaps."""
    seen = np.isfinite(power)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(seen, _disc_sum(np.where(seen, power, 0.0), radius)
                        / _disc_sum(seen, radius), np.nan).astype("float32")


def _disc_sum(a: np.ndarray, radius: int) -> np.ndarray:
    """A disc is a stack of rows, and the sum along a row is the difference of two running
    totals. That takes a fifth of the time of a convolution."""
    h, w = a.shape
    run = np.zeros((h + 2 * radius, w + 2 * radius + 1))
    run[radius:radius + h, radius + 1:radius + 1 + w] = a
    np.cumsum(run, axis=1, out=run)
    out = np.zeros((h, w))
    for down in range(2 * radius + 1):
        half = int(np.sqrt(radius ** 2 - (down - radius) ** 2))
        out += run[down:down + h, radius + half + 1:radius + half + 1 + w]
        out -= run[down:down + h, radius - half:radius - half + w]
    return out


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
    out = {"n_obs": len(stack), "day0": days[0], "coef": {}, "sigma": {}}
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
    return [f"What is normal here was learned from only {baseline['n_obs']} images; "
            f"{spec.min_baseline_observations} are recommended."]


def _logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


class RaddProbabilistic:
    """How likely it is that the trees are gone, after the RADD alerts (Reiche et al. 2018 and
    2021). Every pixel is compared with its own past, what moved the echo of the whole forest is
    weather, and the odds of "cleared" against "forest" add up from image to image after Bayes.

    The rest is Snitch's own. Held against the published rule on clearings of known date it finds
    as many, and reports far fewer places for nothing (experiments/README.md). A single pixel is
    mostly speckle, so each stands for the 150 m around it. Both polarisations count, not only the
    clearer one. One image counts at most a hundred to one, and is never enough to be certain. And
    what images have shown fades: grass, trunks and rain bring the echo of a clearing back after
    two to four months, while its trees are as gone as before."""

    spec = DetectorSpec(
        id="radd_probabilistic", version="2.1",
        display_name="Probability that forest is gone (S1)", sensor="S1",
        required_bands=["VV", "VH"], needs_baseline=True,
        min_baseline_observations=12, score_units="probability",
        score_polarity="higher_is_more_change", default_threshold=0.75,
        threshold_semantics=("The probability that the trees are gone, given this image and "
                             "the ones before it. What moves the echo of the whole forest, "
                             "such as rain or a dry spell, is taken out first."),
        reference={"citation": "Reiche et al. (2021), ERL 16, 024005.",
                   "url": "https://doi.org/10.1088/1748-9326/abd0a8"},
        param_schema={"confirmation_probability": {"type": "number", "default": 0.975},
                      "threshold": {"type": "number", "default": 0.75,
                                    "minimum": 0.5, "maximum": 0.95}},
        kernel_radius_px=7,
        # Two kilometres. A small site can be cleared as a whole, and often what lies next to
        # it goes at the same time. That must not pass for weather.
        surroundings_px=200,
        proof="several images together make it nearly certain that the trees are gone",
        watches_trees=True,
    )
    POLS = ("VV", "VH")
    #: The probability before any image has said anything. It never falls below that.
    PRIOR = 0.05
    #: A clearing sends this many decibels less back, and nothing varies less than that by itself.
    DROP, LEAST = 2.0, 0.45
    #: The most that one image counts, and all of them together, as log odds.
    ONE, ALL = float(np.log(100)), 9.0
    #: After so many days half of what an image has shown is forgotten.
    HALF_LIFE = 60.0
    #: With fewer trees than this in sight (50 ha), other ground helps to tell the weather.
    ENOUGH = 5000
    #: What returns so many decibels less than the rest of the forest may just have been felled.
    #: And if that is what all of it does, on several images in a row, it is hardly the weather:
    #: standing forest did so on 6 of 1,958 images of 19 places, and never on more than three.
    BELOW = 1.5
    #: Rain falls on one end of a large site and not on the other. So the weather is asked for once
    #: in every kilometre, of the forest two and a half kilometres around. No part may lie further
    #: from the whole than so many decibels, or all of its trees could go at once and pass for a
    #: shower. Real showers leave no more places for nothing with this limit than without one.
    EVERY, AROUND, APART = 100, 250, 0.4

    def reference(self, trees: np.ndarray, felled: np.ndarray | None = None) -> np.ndarray:
        """The ground that tells what the weather did. What has been felled does not: once that
        is half of the forest, every later clearing would pass for normal."""
        left = np.ones_like(trees) if felled is None else ~felled
        return trees & left if int((trees & left).sum()) >= self.ENOUGH else left

    def weather(self, off: dict, tells: np.ndarray, pixel: int = 1) -> dict[str, float]:
        """What the weather did in each polarisation: by how much the ground that tells it lies
        ``off`` its usual echo, in the middle. What was felled since the image before pulls that
        down with it, and so hides part of itself and of everything else. So whatever lies far
        below the rest is left out, with the ground that its echo is averaged into, and the middle
        is taken again, three times. Every ``pixel``-th row and column may do for that."""
        out = {pol: _middle(off[pol][tells]) for pol in self.POLS}
        for _ in range(3):
            with np.errstate(invalid="ignore"):
                low = sum(off[pol] - out[pol] for pol in self.POLS) / 2 < -self.BELOW
            left = tells & (_disc_sum(low, round(self.spec.kernel_radius_px / pixel)) < 0.5)
            if left.sum() * pixel ** 2 < self.ENOUGH / 2:
                break
            out = {pol: _middle(off[pol][left]) for pol in self.POLS}
        return out

    def weather_by_part(self, off: dict, tells: np.ndarray, whole: dict) -> dict:
        """The same for a large site, as a map of what lies ``AROUND`` each spot. In between it
        changes gradually. Where too little forest is in sight, the nearest part that has enough
        of it tells the weather. A small site is one part."""
        from scipy import ndimage

        middles = [_middles(n, self.EVERY, self.AROUND) for n in tells.shape]
        if max(map(len, middles)) == 1:
            return whole
        parts = [[np.s_[int(m - self.AROUND):int(m + self.AROUND):3] for m in along]
                 if len(along) > 1 else [np.s_[::3]] for along in middles]
        grid = np.full((2, *map(len, parts)), np.nan)
        for i, rows in enumerate(parts[0]):
            for j, columns in enumerate(parts[1]):
                some = tells[rows, columns]
                here = {pol: off[pol][rows, columns] for pol in self.POLS}
                if (some & np.isfinite(here["VV"])).sum() * 9 >= self.ENOUGH / 2:
                    grid[:, i, j] = list(self.weather(here, some, 3).values())
        unknown = np.isnan(grid[0])
        if unknown.all():
            return whole
        nearest = ndimage.distance_transform_edt(unknown, return_distances=False,
                                                 return_indices=True)
        return {pol: _between(np.clip(part[tuple(nearest)], whole[pol] - self.APART,
                                      whole[pol] + self.APART), middles, tells.shape)
                for pol, part in zip(self.POLS, grid)}

    def levels(self, sample, params) -> dict:
        return _shifts(sample)

    def fit_baseline(self, stack, params):
        levels = params.get("_levels") or self.levels(stack, params)
        out = {"n_obs": len(stack), "day0": stack[0][0], "coef": {}, "sigma": {}}
        for pol in self.POLS:
            y = np.stack([_db(_average(d[pol], self.spec.kernel_radius_px)) - shift
                          for (_, d), shift in zip(stack, levels[pol])])
            few = np.isfinite(y).sum(axis=0) < seasons.MIN_DATES
            with _quiet():
                for part, of in (("coef", np.nanmean), ("sigma", np.nanstd)):
                    out[part][pol] = np.where(few, np.nan, of(y, axis=0)).astype("float32")
            out["coef"][pol] = out["coef"][pol][None]
        return out

    def score(self, day, target, baseline, params):
        seen, start = params.get("_recorded", target), _logit(self.PRIOR)
        trees = baseline["coef"]["TREES"][0] > 0.5
        odds = np.zeros(trees.shape, "float32")         # how far above the start
        if params.get("_previous_probability") is not None:
            faded = 0.5 ** (params["_previous_days"] / self.HALF_LIFE)
            odds = np.nan_to_num(_logit(params["_previous_probability"]) - start) * faded
        tells = self.reference(trees, felled=odds + start >= _logit(0.975))
        water = _open_water(baseline["coef"]["VH"][0], baseline["sigma"]["VV"])
        tells = _enough(tells & ~water, 100, np.isfinite(seen["VH"]))
        off = {pol: _db(_average(seen[pol], self.spec.kernel_radius_px))
               - baseline["coef"][pol][0] for pol in self.POLS}
        weather = self.weather(off, tells)
        parts = self.weather_by_part(off, tells, weather)
        fell = {pol: off[pol] - parts[pol] for pol in self.POLS}
        evidence = np.zeros(trees.shape, "float32")
        for pol in self.POLS:
            spread = np.maximum(baseline["sigma"][pol], self.LEAST)
            evidence -= self.DROP / spread ** 2 * (fell[pol] + self.DROP / 2)
        odds = np.clip(odds + np.clip(evidence, -self.ONE, self.ONE), 0, self.ALL - start)
        valid = np.isfinite(odds)
        notes, less = _too_short(baseline, self.spec), min(weather.values())
        if less < -self.BELOW:
            notes.append(f"The forest as a whole returned {-less:.1f} dB less than usual, which "
                         "is what drought and frost do. That was taken as weather, so a clearing "
                         "of most of it at once would not show.")
        return DetectorResult(
            np.where(valid, 1 / (1 + np.exp(-(odds + start))), np.nan).astype("float32"), valid,
            {"backscatter": "decrease"},
            {"baseline_n_obs": baseline["n_obs"],
             "scene_shift_db": {pol.lower(): round(v, 2) for pol, v in weather.items()},
             "weather_by_part_db": {pol.lower(): [round(float(np.min(v)), 2),
                                                  round(float(np.max(v)), 2)]
                                    for pol, v in parts.items()},
             "_residuals": {f"{pol.lower()}_forest_db": v for pol, v in fell.items()}}, notes)


class DNBR:
    """Key & Benson's scaled differenced Normalized Burn Ratio, kept to ground that also
    looks burnt. The ratio alone cannot tell fire from a vineyard drying out in August, and
    over water it means nothing at all."""

    spec = DetectorSpec(
        id="dnbr", version="2.1", display_name="Burn extent and dNBR severity",
        sensor="S2", required_bands=["B03", "B8A", "B12"], needs_baseline=True,
        min_baseline_observations=6, score_units="scaled_dNBR",
        score_polarity="higher_is_more_change", default_threshold=100.0,
        threshold_semantics=("Usual minus current burn ratio, times 1000. 100 is the "
                             "published boundary of low severity. Ground scores zero "
                             "unless it also lost a fifth of its near-infrared and lies "
                             "three times its normal spread below its seasonal normal."),
        reference={"citation": "Key & Benson (2006), FIREMON RMRS-GTR-164-CD.",
                   "url": "https://research.fs.usda.gov/treesearch/24066"},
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
        id="mndwi_extent", version="2.1", display_name="Seasonal water extent change",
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
        id="builtup_dual", version="2.2", display_name="Built-up expansion evidence",
        sensor="S2", required_bands=["B02", "B03", "B04", "B08", "B11", "B12"],
        needs_baseline=True, min_baseline_observations=12, score_units="z",
        score_polarity="higher_is_more_change", default_threshold=3.0,
        threshold_semantics=("How many times its normal spread the ground lies above its "
                             "seasonal normal. In optical images that is the weaker of the "
                             "built-up index and visible brightness, so both must rise; in "
                             "radar it is a significantly stronger echo."),
        reference={"citation": "Zha, Gao & Ni (2003), IJRS 24(3), 583-594.",
                   "url": "https://doi.org/10.1080/01431160304987"},
        param_schema={"threshold": {"type": "number", "default": 3.0},
                      "optical_z_threshold": {"type": "number", "default": 3.0},
                      "radar_z_threshold": {"type": "number", "default": 3.0},
                      "enl": {"type": "number", "default": 4.4}},
        proof="radar images show it too",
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
                {"n_obs": watched, "day0": baseline["day0"],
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
            "There was no radar image from the days around this one to check it against, so a "
            "change has to show on more images before it counts as confirmed."])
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
        id="seasonal_distance", version="1.1", display_name="Distance from the seasonal normal",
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
        id="s1_ratio_flood", version="2.2",
        display_name="Flood extent (S1 backscatter ratio)", sensor="S1",
        required_bands=["VV", "VH"],
        needs_baseline=True, min_baseline_observations=8,
        score_units="ratio", score_polarity="higher_is_more_change",
        default_threshold=1.25,
        threshold_semantics=("The radar echo now divided by the usual one, both in decibels: "
                             "1.25 is a fall from -16 to -20 dB, and what UN-SPIDER recommends. "
                             "Ground scores 1, no evidence, unless it is also darker than its "
                             "own history explains. With \"otsu\" the threshold is derived from "
                             "each image instead and stored with the result."),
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
        # Two kilometres. A flood can fill the whole site. The hills and the land around it, which
        # it does not fill, tell what the weather did.
        surroundings_px=200,
    )
    POLS = ("VV", "VH")
    #: Below normal by this many times the ground's own spread, or it is not news.
    SPREADS, LEAST = 2.0, 0.5
    #: Water is darker than this, in decibels, unless the wind is strong.
    DARK = {"VH": -17.0, "VV": -12.0}
    #: So much, in decibels, is taken for frost or drought when all the ground is darker than
    #: usual. Frozen ground falls further, but hardly ever by as much more as water does. And
    #: with more left out, a flood that covered most of the ground was not seen at all.
    #: Where all of it has fallen by more than that, and further than on any image learned from,
    #: it takes more than this method to tell frost from water (experiments/README.md, section 16).
    WEATHER = 2.5

    def levels(self, sample, params) -> dict:
        shifts = _shifts(sample)
        y = {pol: np.stack([_db(d[pol]) for _, d in sample]) - shifts[pol][:, None, None]
             for pol in self.POLS}
        with _quiet():
            usual, unrest = np.nanmedian(y["VH"], axis=0), np.nanstd(y["VV"], axis=0)
        land = _enough(~_open_water(usual, unrest), 2500, np.isfinite(usual))
        return {**shifts, "darkest": min(
            self._below(now + shift - usual, land) for now, shift in zip(y["VH"], shifts["VH"]))}

    @staticmethod
    def _below(off: np.ndarray, land: np.ndarray, most: float = np.inf) -> float:
        """How far this ground as a whole lies from the usual, in decibels. A calm day darkens the
        sea, and a flood darkens the land. So ask the land alone and all of it, and take whichever
        fell less."""
        return max(_middle(off[land], most), _middle(off, most))

    def fit_baseline(self, stack: list[tuple[float, dict]], params: dict) -> dict:
        levels = params.get("_levels") or self.levels(stack, params)
        out = {"n_obs": len(stack), "day0": stack[0][0], "coef": {}, "sigma": {},
               "darkest": levels["darkest"]}
        for pol in self.POLS:
            y = np.stack([_db(_average(d[pol], self.spec.kernel_radius_px)) - shift
                          for (_, d), shift in zip(stack, levels[pol])])
            with _quiet():
                # A median, because one flooded date among the references must not move it.
                out["coef"][pol] = np.nanmedian(y, axis=0)[None].astype("float32")
                out["sigma"][pol] = np.nanstd(y, axis=0).astype("float32")
        return out

    def score(self, day: float, target: dict, baseline: dict,
              params: dict) -> DetectorResult:
        pol = _pols(params, "VH")[0]
        usual = baseline["coef"][pol][0]
        now = _db(_average(params.get("_recorded", target)[pol], self.spec.kernel_radius_px))
        spread = self.SPREADS * np.maximum(baseline["sigma"][pol], self.LEAST)
        valid = np.isfinite(now) & np.isfinite(usual)
        # What is always under water cannot be flooded.
        water = _open_water(baseline["coef"]["VH"][0], baseline["sigma"]["VV"])
        land = _enough(~water, 100, valid)

        def against(weather: float) -> tuple[np.ndarray, np.ndarray]:
            drop = now - weather - usual
            with np.errstate(invalid="ignore", divide="ignore"):
                ratio = (now - weather) / np.minimum(usual, -1.0)
                news = (drop < -spread) & (now < self.DARK[pol]) & ~water
                return drop, np.where(news, ratio, np.minimum(ratio, 1.0))

        def fallen(seen: np.ndarray) -> float:
            """By how much this ground is darker than usual."""
            return min(self._below((now - usual)[seen], land[seen], WEATHER_DB), 0.0)
        # Frost and drought darken everything, and a flood darkens some of it. What is under
        # water says nothing about the weather, or the larger a flood, the smaller it looks.
        shift = fallen(valid)
        weather, better = max(shift, -self.WEATHER), 1.0
        while better > 0.01:
            drop, ratio = against(weather)
            better = fallen(valid & (ratio < self.spec.default_threshold)) - weather
            weather += better if better > 0.01 else 0.0
        notes = _too_short(baseline, self.spec)
        whole = self._below((now - usual)[valid], land[valid])
        too_dark = whole <= -self.WEATHER and whole < baseline.get("darkest", -np.inf)
        if too_dark:
            notes.append(
                f"This site and the land around it returned {-whole:.1f} dB less than usual, and "
                "less than on any image that this method learned from. Frost, a drought and a "
                "flood over most of the land all do that, and it cannot tell which it is. "
                f"{-weather:.1f} dB were left out for the weather, so a flood would look smaller "
                "than it is.")
        elif weather < -1.5:
            notes.append(
                f"This site and the land around it returned {-shift:.1f} dB less than usual, "
                f"which is what frozen or very dry ground does. {-weather:.1f} dB were left out "
                "for that, so a flood that covers most of it would look smaller than it is.")
        aux: dict = {"polarisation": pol, "baseline_n_obs": baseline["n_obs"],
                     "scene_shift_db": round(weather, 2), "darker_by_db": round(-whole, 1),
                     "too_dark_to_tell": too_dark,
                     "threshold_mode": params.get("threshold_mode", "fixed"),
                     "_residuals": {f"{pol.lower()}_db": drop}}
        if params.get("threshold_mode") == "otsu":
            cut = _otsu(np.where(valid, (now - weather) / np.minimum(usual, -1.0), np.nan))
            if cut is None or cut <= 1.0:
                notes.append("Otsu's method found no split between wet and dry in this "
                             "image, so the fixed threshold was used.")
            else:
                aux["derived_threshold"] = float(cut)
        return DetectorResult(
            np.where(valid, ratio, np.nan).astype("float32"), valid,
            {f"{pol.lower()}_db": float(np.nanmedian(drop)) if valid.any() else 0.0},
            aux, notes)


class WishartOmnibus:
    """R7. Omnibus likelihood-ratio test for equality of the (diagonal) dual-pol
    covariance matrix between the baseline period and this observation (Conradsen et al.
    2016).

    The published test allows for speckle and nothing else, while fields, car parks and wet
    soil never return the same twice. Two things make its p-value honest on real ground: the
    shift of the scene as a whole is taken out, and the statistic is divided by how much more
    than speckle this pixel varied during the baseline period."""

    spec = DetectorSpec(
        id="wishart_omnibus", version="2.1",
        display_name="Site activity (Wishart omnibus change test)", sensor="S1",
        required_bands=["VV", "VH"],
        needs_baseline=True, min_baseline_observations=8,
        score_units="p_value", score_polarity="lower_is_more_change",
        default_threshold=0.01,
        threshold_semantics=("Per-pixel probability of seeing this much difference when "
                             "nothing changed, given speckle and how much this ground "
                             "normally varies. At 0.01, one pixel in a hundred is expected "
                             "to cross by chance alone; every image states how many that "
                             "is."),
        reference={"citation": ("Conradsen, K., Nielsen, A.A. & Skriver, H. (2016). "
                                "Determining the points of change in time series of "
                                "polarimetric SAR data. IEEE TGRS 54(5), 3007-3024."),
                   "url": "https://doi.org/10.1109/TGRS.2015.2510160"},
        param_schema={"enl": {"type": "number", "default": 4.4, "refit": True},
                      "threshold": {"type": "number", "default": 0.01, "minimum": 1e-12,
                                    "maximum": 0.2}},
        kernel_radius_px=5,             # to tell the weather, and open water. The test does not.
    )

    POLS = ("VV", "VH")

    def levels(self, sample, params) -> dict:
        return _shifts(sample)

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
        out = {"n_obs": len(stack), "day0": stack[0][0], "coef": {}, "sigma": {}}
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
        around = self.spec.kernel_radius_px
        with _quiet():
            spread = np.nanstd([_db(_average(p, around)) for p in power["VV"]], axis=0)
        out["coef"]["WATER"] = _open_water(_db(_average(out["coef"]["VH"][0], around)),
                                           spread)[None].astype("float32")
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

    def score(self, day: float, target: dict, baseline: dict,
              params: dict) -> DetectorResult:
        from scipy.ndimage import uniform_filter
        from scipy.stats import chi2

        enl = float(params.get("enl", 4.4))
        usual = {p: baseline["coef"][p][0] for p in self.POLS}
        # What was learned before version 2.1 was finished does not say where water is.
        water = np.zeros(usual["VH"].shape, bool)
        if "WATER" in baseline["coef"]:
            water = baseline["coef"]["WATER"][0] > 0.5
        land = _enough(~water, 100, np.isfinite(target["VH"]))
        now, shifts = {}, {}
        for p in self.POLS:
            a, b = (_db(_average(x, self.spec.kernel_radius_px)) for x in (target[p], usual[p]))
            shifts[p] = wind = _shift(a[land], b[land])
            if int(water.sum()) >= 400:         # what the wind does to all of it is no change
                wind = _shift(a[water], b[water])
            now[p] = target[p] / 10 ** (np.where(water, wind, shifts[p]) / 10)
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
        if abs(largest) > 1.5 and not (land & water).any():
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
                f"Chance alone makes about {by_chance:,} of the {int(valid.sum()):,} pixels "
                f"cross the threshold of {alpha:g}. That is why small patches are ignored."],
            assumptions)


class PwttDamage:
    """R9. Pixel-Wise T-Test battle-damage detection (Ballinger 2025), one new image at a time
    and together with those just before it. The arithmetic, and what sets it apart from the
    published program, is in ``pwtt``.

    ``target`` says which ground counts: the site, where it was built up. The speckle filter
    needs the ground next to that as well, so the image itself comes as it was recorded.
    ``_echoes`` are the images before it, by orbit and newest first."""

    spec = DetectorSpec(
        id="pwtt_damage", version="3.0",
        display_name="Battle damage (Pixel-Wise T-Test)", sensor="S1",
        required_bands=["VV", "VH"],
        needs_baseline=True, min_baseline_observations=12,
        kernel_radius_px=pwtt.REACH_PX, every_orbit=True,
        together_with_days=pwtt.RECENT.days,
        score_units="t_statistic", score_polarity="higher_is_more_change",
        default_threshold=3.3,
        threshold_semantics=("The t statistic of the published test: how far the radar echo lies "
                             "from its mean before the fighting, measured by how much it varied "
                             "then, and averaged with its surroundings. Worked out for the image "
                             "alone and for the last images together, on the same scale. The "
                             "larger one counts. The publication cuts at 3, the application of "
                             "its author at 3.3."),
        reference={"citation": "Ballinger (2025), RSE 331, 115025.",
                   "url": "https://doi.org/10.1016/j.rse.2025.115025"},
        param_schema={"war_start": {"type": "string", "default": None, "refit": True},
                      "pre_interval": {"type": "number", "default": 12.0, "refit": True},
                      "min_scenes_per_orbit": {"type": "integer", "default": 12, "minimum": 5,
                                               "refit": True},
                      "threshold": {"type": "number", "default": 3.3}},
    )

    #: With fewer images from before than this, chance marks about twice as much.
    ENOUGH = 20
    #: Beyond this many decibels the town as a whole is not what it was.
    UNUSUAL_DB = 1.5

    def score(self, day: float, target: dict, baseline: dict,
              params: dict) -> DetectorResult:
        orbit = params.get("_orbit")
        before = pwtt.unpacked(baseline, orbit)
        if before is None:
            raise ValueError(f"nothing is known of how radar saw this site from orbit {orbit} "
                             "before the fighting")
        image = {b: pwtt.without_speckle((params.get("_recorded") or target)[b])
                 for b in pwtt.BANDS}
        counts = (baseline["coef"]["BUILT"][0] > 0.5) & np.all(
            [np.isfinite(target[b]) for b in pwtt.BANDS], axis=0)
        metres = float(target.get("_resolution_m") or 10.0)
        score = pwtt.with_surroundings(pwtt.compare(before, image), counts, metres)
        valid = np.isfinite(score)
        earlier = {orbit: (), **(params.get("_echoes") or {})}
        lasting = pwtt.lasting(
            [(known, itertools.chain([image] if o == orbit else (), images))
             for o, images in earlier.items() if (known := pwtt.unpacked(baseline, o))],
            valid, metres)
        if lasting is not None:
            score = np.fmax(score, lasting)
        shifts = pwtt.shift_db(before, image, valid)
        doubts, largest = [], max(shifts.values(), key=abs)
        if abs(largest) > self.UNUSUAL_DB:
            doubts.append(
                f"The town as a whole returned {abs(largest):.1f} dB "
                f"{'more' if largest > 0 else 'less'} than before the fighting. Heavy rain, "
                "frost and wet snow do that, and then places are marked where nothing happened. "
                "So does the destruction of a large part of a town. An image from some days later "
                "tells which it was.")
        if before.images < self.ENOUGH:
            doubts.append(
                f"From this angle there are only {before.images} images from before the "
                "fighting, so chance marks more places than usual.")
        return DetectorResult(
            score, valid, None,
            {"orbit": orbit, "images_before": before.images,
             "scene_shift_db": {b.lower(): v for b, v in shifts.items()},
             "weather": pwtt.weather(before, image, valid), "_echo": pwtt.echo(image, valid),
             "_residuals": {f"{b.lower()}_town_db": (image[b] - before.mean[b]) * pwtt.DB
                            for b in pwtt.BANDS}}, doubts)


REGISTRY = {d.spec.id: d for d in [
    HarmonicResidual(), RaddProbabilistic(), DNBR(), S1RatioFlood(), MNDWIExtent(),
    BuiltupDual(), WishartOmnibus(), SeasonalDistance(), PwttDamage(),
]}
