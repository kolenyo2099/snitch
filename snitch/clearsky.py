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
or the whole 110 km tile was as good as cloudless that day, and no patch is too large to be a
roof."""
from __future__ import annotations

from typing import Callable, Iterable

import numpy as np

from . import seasons
from .seasons import MIN_DATES

#: Which recorded band plays which part. The first one present is used.
BANDS = {"blue": ("B02",), "red": ("B04",), "nir": ("B08", "B8A"), "swir": ("B11", "B12")}

#: Blue reflectance above normal that means cloud, and the most a restless site raises it to.
RISE, RISE_MAX = 0.03, 0.06
#: Red may rise by this many times as much as blue. More than that is bare ground.
REDDENING = 1.2
#: When red has risen by this much over most of the site, the ground has dried out.
DROUGHT = 0.02
#: Darker than this in shortwave infrared is open water, however bright it is in blue.
WATER_SWIR = 0.06
#: A cloud fades out over about this distance. Further away the same faint brightness is
#: haze across the whole scene, which hides nothing.
FADE_M = 100
#: No ground in the light of day is this short of blue, unless it always is. Archives take the
#: haze off each image, and under dense smoke they take off too much: below zero, on two thirds of
#: a site. What the other bands show there is as wrong.
NO_BLUE, SOME_BLUE = 0.0005, 0.01
#: Share of the tile under cloud, in percent, below which the day counts as cloudless. That can
#: still be 60 km² of cloud, more than most sites have ground: with a patch of more than so many
#: square metres at the site, it is not.
CLEAR_DAY, ROOF_M2 = 0.5, 100_000
#: And the share below which an image may be asked as well whether the ground looked like this
#: before, however little of the site was taken for ground on it. White ground over most of a site
#: hides the rest too, every time, and would never be recognised. Cloud that looks the same twice
#: is rare on such days (experiments/README.md, 11).
FAIR_DAY = 40.0
#: A shadow leaves less than this share of the usual near-infrared light.
SHADE = 0.65
#: Clouds that cast a shadow worth finding are below this height.
CLOUD_TOP_M = 5000


def planes(data: dict) -> dict | None:
    """The four parts, out of a loaded scene. None when the scene lacks one of them."""
    out = {}
    for part, bands in BANDS.items():
        band = next((b for b in bands if data.get(b) is not None), None)
        if band is None:
            return None
        out[part] = data[band]
    return out


def fit(scenes: list[tuple[float, dict]]) -> dict:
    """Learn the normal look of every pixel. ``scenes`` are unmasked; their band ``hidden``
    says where a classifier saw cloud. Works on any strip of rows."""
    X = seasons.basis([d for d, _ in scenes])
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
        blue <= seasons.quantile(np.where(seen, blue, np.nan), 0.6) + RISE, nan=False)
    at = X.astype("float32")
    for _ in range(4):
        curves = seasons.curves(X, [blue, red], keep)
        with np.errstate(invalid="ignore"):
            rise, reddening = blue - at @ curves[0], red - at @ curves[1]
            cloudy = (rise > RISE * 2 / 3) & (reddening < REDDENING * rise)
            keep = seen & ~cloudy & (rise > -0.04)
    spread = 1.4826 * seasons.quantile(np.where(keep, np.abs(rise), np.nan), 0.5)
    curves = np.concatenate([curves, seasons.curves(X, [nir, swir], keep)])
    unknown = keep.sum(axis=0) < MIN_DATES
    curves[..., unknown], spread[unknown] = np.nan, np.nan
    return {"coef": {k: curves[i].reshape(-1, *shape).astype("float32")
                     for i, k in enumerate(("blue", "red", "nir", "swir"))},
            "sigma": {"blue": spread.reshape(shape).astype("float32")}}


def normal(sky: dict, day: float) -> dict:
    """The look to expect on a given day, with ``spread``: how much blue varies here."""
    return {**{k: seasons.expected(v, day) for k, v in sky["coef"].items()},
            "spread": sky["sigma"]["blue"]}


def _near(a, b, slack) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return np.nan_to_num(np.abs(a - b) < slack, nan=False)


def _mostly(m: np.ndarray, size: int = 5) -> np.ndarray:
    """True where most of the surroundings are. Single pixels agree by accident."""
    from scipy.ndimage import uniform_filter
    return uniform_filter(m.astype("float32"), size) > 0.6


def _largest(m: np.ndarray) -> int:
    """How many pixels the largest patch has."""
    from scipy.ndimage import label
    return int(np.bincount(label(m)[0].ravel())[1:].max(initial=0))


def _disc(radius: int) -> np.ndarray:
    r = np.arange(-radius, radius + 1)
    return (r[:, None] ** 2 + r[None, :] ** 2) <= (radius + 0.5) ** 2


def _unchanged(seen: dict, usual: dict, earlier: Iterable[dict]) -> np.ndarray:
    """Ground that has changed since the baseline, and already looked like this on an
    earlier image. Smoke that lingers for a week is not that: it leaves the infrared as it
    was, and the ground underneath with it."""
    from scipy.ndimage import binary_propagation
    changed = ~_near(seen["swir"], usual["swir"], 0.04) | ~_near(seen["nir"], usual["nir"],
                                                                 0.06)
    out = np.zeros(changed.shape, bool)
    for look in earlier:
        same = changed.copy()
        for part in ("blue", "red", "swir"):
            same &= _near(seen[part], look[part],
                          np.maximum(0.02, 0.15 * np.abs(look[part])))
        # From where most of the surroundings agree, out to the edge of what agrees: a rim
        # left in doubt would hide a small building for good.
        out |= binary_propagation(_mostly(same) & same, mask=same) | _mostly(same)
    return out


def _white(change: dict, limit: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """What has turned white as under a cloud, clearly and faintly."""
    white = change["red"] < REDDENING * change["blue"]
    return white & (change["blue"] > limit), white & (change["blue"] > limit / 2)


def _smoke(change: dict, limit: np.ndarray, known: np.ndarray, reach: int) -> tuple:
    """The same above ground that a drought has turned pale and red, and the smoke of its fires
    with it. What the site did as a whole is taken out first: twice, because the smoke is part
    of that the first time. Shortwave infrared sees through smoke, so there the ground has to
    look as dry as all of it does."""
    from scipy.ndimage import binary_dilation, binary_opening
    found, clear = (np.zeros_like(known),) * 2, known
    for _ in range(2):
        if not clear.any():
            break
        whole = {k: float(np.median(v[clear])) for k, v in change.items()}
        if whole["red"] < max(DROUGHT, REDDENING * whole["blue"]):
            break
        own = {k: v - whole[k] for k, v in change.items()}
        found = tuple(m & (np.abs(own["swir"]) < 0.04) for m in _white(own, limit))
        clear = known & ~binary_dilation(binary_opening(found[0], np.ones((3, 3), bool)),
                                         iterations=reach)
    return found


def _shift(m: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """A boolean mask moved by so many pixels. What leaves on one side does not come back on
    the other, as it would with numpy.roll."""
    out = np.zeros_like(m)
    sy0, sy1 = max(0, -dy), min(m.shape[0], m.shape[0] - dy)
    sx0, sx1 = max(0, -dx), min(m.shape[1], m.shape[1] - dx)
    if sy1 > sy0 and sx1 > sx0:
        out[sy0 + dy:sy1 + dy, sx0 + dx:sx1 + dx] = m[sy0:sy1, sx0:sx1]
    return out


def _cast(cloud: np.ndarray, sun: tuple, resolution: float) -> np.ndarray:
    """Where the shadows of these clouds can fall, whatever height they are at."""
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
        change = {k: np.nan_to_num(seen[k] - usual[k]) for k in ("blue", "red", "swir")}
        rise, water = change["blue"], seen["swir"] < WATER_SWIR
        limit = np.clip(3 * np.nan_to_num(usual["spread"]), RISE, RISE_MAX)
        bright, faint = _white(change, limit)
        if cover is None or cover >= CLEAR_DAY:
            known = np.isfinite(seen["blue"]) & np.isfinite(usual["blue"])
            smoke = _smoke(change, limit, known, max(1, round(60 / resolution)))
            bright, faint = bright | smoke[0], faint | smoke[1]
        bright, faint = bright & ~water, faint & ~water
        ordinary = _mostly((np.abs(rise) < limit) & (np.abs(change["red"]) < 0.05)
                           & _near(seen["nir"], usual["nir"],
                                   np.maximum(0.05, 0.2 * usual["nir"])))
        light = np.nan_to_num(seen["nir"] / usual["nir"], nan=1.0)
        blank = binary_opening((seen["blue"] <= NO_BLUE) & (usual["blue"] > SOME_BLUE)
                               & (seen["nir"] > 0.1), block)
    labelled = classified & ~ordinary

    def clouds(suspected: np.ndarray) -> np.ndarray:
        core = binary_opening(suspected, block)
        cloudless = cover is not None and cover < CLEAR_DAY
        small = cloudless and _largest(core) * resolution ** 2 <= ROOF_M2
        return np.zeros_like(core) if small else core
    core = clouds(bright)
    if core.any() or labelled.any():
        settled = _unchanged(seen, usual, earlier())
        labelled &= ~settled
        core = clouds(bright & ~settled)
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
    out = np.zeros_like(cloud)
    for hidden, around in ((cloud, margin), (shadow, max(1, margin - 1)),
                           (blank, max(1, round(FADE_M / resolution)))):
        if hidden.any():
            out |= binary_dilation(hidden, _disc(around))
    return out
