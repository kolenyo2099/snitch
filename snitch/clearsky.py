"""What a site looks like without cloud, learned from the site itself.

The scene classification that comes with every Sentinel-2 image misses thin cloud, cloud
edges and smoke, and calls them vegetation or bare soil. It also takes bright roofs for
cloud. Unnoticed, the first raises alerts about weather, and the second hides new buildings
for good. A monitor has something the classifier has not: years of images of the same ground.

Each pixel gets a normal brightness for the time of year, fitted while leaving out the dates
that were too bright, after Tmask (Zhu & Woodcock 2014, doi:10.1016/j.rse.2014.06.012). A
new image is then compared with it, after Hagolle et al. (2010,
doi:10.1016/j.rse.2010.03.002): cloud brightens blue at least as much as red, whereas
cleared or dried-out ground turns red far more than blue.

Three things overrule a suspicion of cloud. The ground looks the way it always does; or it
already looked the same on an earlier image, because a roof comes back and a cloud does not;
or the whole 110 km tile was as good as cloudless that day."""
from __future__ import annotations

from typing import Callable, Iterable

import numpy as np

#: Which recorded band plays which part. The first one present is used.
BANDS = {"blue": ("B02",), "red": ("B04",), "nir": ("B08", "B8A"), "swir": ("B11", "B12")}

#: Blue reflectance above normal that means cloud, and the most a restless site raises it to.
RISE, RISE_MAX = 0.03, 0.06
#: Red may rise by this many times as much as blue. More than that is bare ground.
REDDENING = 1.2
#: Darker than this in shortwave infrared is open water, however bright it is in blue.
WATER_SWIR = 0.06
#: A cloud fades out over about this distance. Further away the same faint brightness is
#: haze across the whole scene, which hides nothing.
FADE_M = 100
#: Share of the tile under cloud, in percent, below which the day counts as cloudless.
CLEAR_DAY = 0.5
#: A shadow leaves less than this share of the usual near-infrared light.
SHADE = 0.65
#: Clouds that cast a shadow worth finding are below this height.
CLOUD_TOP_M = 5000
#: Fewer clear dates than this say nothing about what is normal.
MIN_DATES = 5


def planes(data: dict) -> dict | None:
    """The four parts, out of a loaded scene. None when the scene lacks one of them."""
    out = {}
    for part, bands in BANDS.items():
        band = next((b for b in bands if data.get(b) is not None), None)
        if band is None:
            return None
        out[part] = data[band]
    return out


def _season(days) -> np.ndarray:
    turn = 2 * np.pi * np.asarray(days, "float64") / 365.25
    return np.stack([np.ones_like(turn), np.cos(turn), np.sin(turn)], axis=1)


def _quantile(values: np.ndarray, q: float) -> np.ndarray:
    """Along the dates, ignoring gaps. NumPy's own version does this one pixel at a time."""
    ordered = np.sort(values, axis=0)               # gaps go last
    count = np.isfinite(values).sum(axis=0)
    at = np.clip(np.round(q * (count - 1)).astype(int), 0, None)
    return np.take_along_axis(ordered, at[None], axis=0)[0]


def _curves(X: np.ndarray, series: list[np.ndarray], keep: np.ndarray) -> np.ndarray:
    """One seasonal curve per pixel and series, over the dates in ``keep``: coefficients as
    (series, terms, pixels)."""
    terms, used = X.shape[1], keep.astype("float32")
    squares = np.einsum("ti,tj->ijt", X, X).reshape(terms * terms, -1).astype("float32")
    left = (squares @ used).T.reshape(-1, terms, terms)
    # The seasonal terms stay near zero unless enough dates speak for them: a site only ever
    # seen in summer says nothing about its winter.
    left = left + np.diag([1e-6, 0.5, 0.5]).astype("float32")
    right = np.stack([X.T.astype("float32") @ np.where(keep, y, 0) for y in series], -1)
    return np.linalg.solve(left, right.transpose(1, 0, 2)).transpose(2, 1, 0)


def fit(scenes: list[tuple[float, dict]]) -> dict:
    """Learn the normal look of every pixel. ``scenes`` are unmasked; their band ``hidden``
    says where a classifier saw cloud. Works on any strip of rows."""
    X = _season([d for d, _ in scenes])
    parts = [planes(data) for _, data in scenes]
    shape = parts[0]["blue"].shape
    dates = len(scenes)
    blue, red, nir, swir = (np.stack([p[k] for p in parts]).reshape(dates, -1)
                            for k in ("blue", "red", "nir", "swir"))
    hidden = np.stack([np.asarray(data["hidden"]) > 0.5 for _, data in scenes]) \
        .reshape(dates, -1)
    # Ground called cloud on most dates is bright ground.
    hidden &= hidden.mean(axis=0) < 0.5
    seen = np.isfinite(blue) & np.isfinite(red) & np.isfinite(nir) & np.isfinite(swir) \
        & ~hidden
    keep = seen & np.nan_to_num(
        blue <= _quantile(np.where(seen, blue, np.nan), 0.6) + RISE, nan=False)
    at = X.astype("float32")
    for _ in range(4):
        curves = _curves(X, [blue, red], keep)
        with np.errstate(invalid="ignore"):
            rise, reddening = blue - at @ curves[0], red - at @ curves[1]
            cloudy = (rise > RISE * 2 / 3) & (reddening < REDDENING * rise)
            keep = seen & ~cloudy & (rise > -0.04)
    spread = 1.4826 * _quantile(np.where(keep, np.abs(rise), np.nan), 0.5)
    curves = np.concatenate([curves, _curves(X, [nir, swir], keep)])
    unknown = keep.sum(axis=0) < MIN_DATES
    curves[..., unknown], spread[unknown] = np.nan, np.nan
    return {"coef": {k: curves[i].reshape(-1, *shape).astype("float32")
                     for i, k in enumerate(("blue", "red", "nir", "swir"))},
            "sigma": {"blue": spread.reshape(shape).astype("float32")}}


def normal(sky: dict, day: float) -> dict:
    """The look to expect on a given day, with ``spread``: how much blue varies here."""
    x = _season([day])[0].astype("float32")
    return {**{k: np.einsum("i,ihw->hw", x, v) for k, v in sky["coef"].items()},
            "spread": sky["sigma"]["blue"]}


def _near(a, b, slack) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return np.nan_to_num(np.abs(a - b) < slack, nan=False)


def _mostly(m: np.ndarray, size: int = 5) -> np.ndarray:
    """True where most of the surroundings are. Single pixels agree by accident."""
    from scipy.ndimage import uniform_filter
    return uniform_filter(m.astype("float32"), size) > 0.6


def _disc(radius: int) -> np.ndarray:
    r = np.arange(-radius, radius + 1)
    return (r[:, None] ** 2 + r[None, :] ** 2) <= (radius + 0.5) ** 2


def _unchanged(seen: dict, usual: dict, earlier: Iterable[dict]) -> np.ndarray:
    """Ground that has changed since the baseline, and already looked like this on an
    earlier image. Smoke that lingers for a week is not that: it leaves the infrared as it
    was, and the ground underneath with it."""
    changed = ~_near(seen["swir"], usual["swir"], 0.04) | ~_near(seen["nir"], usual["nir"],
                                                                 0.06)
    out = np.zeros(changed.shape, bool)
    for look in earlier:
        same = changed.copy()
        for part in ("blue", "red", "swir"):
            same &= _near(seen[part], look[part],
                          np.maximum(0.02, 0.15 * np.abs(look[part])))
        out |= _mostly(same)
    return out


def _cast(cloud: np.ndarray, sun: tuple, resolution: float) -> np.ndarray:
    """Where the shadows of these clouds can fall, whatever height they are at."""
    from .masks import _shift
    azimuth, zenith = (float(v) for v in sun)
    away = np.deg2rad((azimuth + 180.0) % 360.0)
    dx, dy = np.sin(away), -np.cos(away)
    reach = int(np.tan(np.deg2rad(min(zenith, 75.0))) * CLOUD_TOP_M / resolution)
    # A quarter of the resolution is plenty for a corridor, and sixteen times quicker.
    h, w = cloud.shape
    small = np.zeros((-(-h // 4), -(-w // 4)), bool)
    ys, xs = np.nonzero(cloud)
    small[ys // 4, xs // 4] = True
    corridor = np.zeros_like(small)
    for step in range(1, reach // 4 + 1):
        if step > max(small.shape) * 1.5:
            break
        corridor |= _shift(small, int(round(dy * step)), int(round(dx * step)))
    return np.repeat(np.repeat(corridor, 4, axis=0), 4, axis=1)[:h, :w]


def obscured(data: dict, sky: dict, day: float, classified: np.ndarray,
             cover: float | None = None,
             earlier: Callable[[], Iterable[dict]] = lambda: ()) -> np.ndarray | None:
    """Pixels where cloud, smoke or their shadow hides the ground on this date.

    ``classified`` is what a classifier called cloud or shadow. ``cover`` is the share of
    the whole tile under cloud, in percent. ``earlier`` fetches the four parts of the images
    before this one, and is only called when something looks like cloud. None when the
    scene lacks a band this needs."""
    from scipy.ndimage import binary_dilation, binary_opening
    seen = planes(data)
    if seen is None:
        return None
    usual = normal(sky, day)
    resolution = float(data.get("_resolution_m") or 10.0)
    block = np.ones((3, 3), bool)
    with np.errstate(invalid="ignore", divide="ignore"):
        rise = np.nan_to_num(seen["blue"] - usual["blue"])
        reddening = np.nan_to_num(seen["red"] - usual["red"])
        limit = np.clip(3 * np.nan_to_num(usual["spread"]), RISE, RISE_MAX)
        whitish = (reddening < REDDENING * rise) & ~(seen["swir"] < WATER_SWIR)
        bright, faint = whitish & (rise > limit), whitish & (rise > limit / 2)
        ordinary = _mostly((np.abs(rise) < limit) & (np.abs(reddening) < 0.05)
                           & _near(seen["nir"], usual["nir"],
                                   np.maximum(0.05, 0.2 * usual["nir"])))
        light = np.nan_to_num(seen["nir"] / usual["nir"], nan=1.0)
    if cover is not None and cover < CLEAR_DAY:
        bright = np.zeros_like(bright)
    labelled = classified & ~ordinary
    core = binary_opening(bright, block)
    if core.any() or labelled.any():
        settled = _unchanged(seen, usual, earlier())
        labelled &= ~settled
        core = binary_opening(bright & ~settled, block)
    cloud = core
    if core.any():
        cloud = binary_dilation(core, mask=core | faint,
                                iterations=max(1, round(FADE_M / resolution)))
    cloud = cloud | labelled
    # A shadow lies on the far side of its cloud. Without that condition every fresh burn
    # scar would be one.
    shadow = np.zeros_like(cloud)
    sun = data.get("_solar_azimuth"), data.get("_solar_zenith")
    if cloud.any() and None not in sun:
        dark = (light < SHADE) & (usual["nir"] > 0.1) & (rise < limit / 2)
        shadow = binary_opening(dark & _cast(cloud, sun, resolution), block)
    margin = max(1, round(30 / resolution))
    return (binary_dilation(cloud, _disc(margin)) if cloud.any() else cloud) | (
        binary_dilation(shadow, _disc(max(1, margin - 1))) if shadow.any() else shadow)
