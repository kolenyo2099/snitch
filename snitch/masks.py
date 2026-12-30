"""Mask chain. Each mask returns a boolean 'invalid' array plus a pixel count.

Two different questions are kept apart here. *Could this date be seen?* is about cloud,
shadow, snow and missing data, and decides whether the date is scored at all. *Can this
ground ever be scored?* is about terrain and permanent water, and is the same on every
date: it shrinks the area being watched, and must never make a clear day look cloudy."""
import numpy as np

SCL_CLOUD = (3, 8, 9, 10)   # shadow, cloud medium/high, cirrus
SCL_SNOW = (11,)
#: Snow is bright in green and near-infrared; water is dark in both (Hall et al. 1995,
#: the MODIS snow product's own guard against mapping lakes as snow).
SNOW_MIN_GREEN, SNOW_MIN_NIR = 0.10, 0.11


def _dilate(m: np.ndarray, r: int) -> np.ndarray:
    from scipy.ndimage import binary_dilation
    return binary_dilation(m, structure=np.ones((2 * r + 1, 2 * r + 1), bool))


def scl_shadow(data: dict, params: dict) -> np.ndarray | None:
    """Clouds and their shadows, by the classification that comes with every image."""
    scl = data.get("SCL")
    if scl is None:
        return None
    return _dilate(np.isin(np.nan_to_num(scl, nan=0).astype(int), SCL_CLOUD), 2)


def snow(data: dict, params: dict) -> np.ndarray:
    """Snow and ice. The green/shortwave index alone is also the standard index for open
    water, so it only counts on ground that is bright: lakes reflect almost nothing."""
    scl = data.get("SCL")
    m = np.isin(np.nan_to_num(scl, nan=0).astype(int), SCL_SNOW) if scl is not None \
        else np.zeros(next(iter(data.values())).shape, bool)
    if "B03" in data and "B11" in data:
        with np.errstate(invalid="ignore", divide="ignore"):
            ndsi = (data["B03"] - data["B11"]) / (data["B03"] + data["B11"])
            bright = data["B03"] > SNOW_MIN_GREEN
            nir = data.get("B08", data.get("B8A"))
            if nir is not None:
                bright &= nir > SNOW_MIN_NIR
        m |= (np.nan_to_num(ndsi, nan=0) > 0.4) & bright
    return m


#: Layers that describe other pixels rather than measure the ground. A gap in one is
#: judged by its own mask, not counted as missing imagery.
AUXILIARY = {"permanent_water"}


def nodata(data: dict, params: dict) -> np.ndarray:
    return ~np.all([np.isfinite(v) for k, v in data.items()
                    if not k.startswith("_") and k not in AUXILIARY], axis=0)


def slope(data: dict, params: dict) -> np.ndarray | None:
    """Terrain exclusion for the radar recipes (spec §8 R4, §4.3). Slopes above
    `max_slope_deg` are geometrically unreliable in SAR: foreshortening compresses
    them and layover/shadow destroys them outright. Returns None when the elevation could
    not be read, which the caller must surface rather than swallow."""
    from . import dem
    crs, transform = data.get("_crs"), data.get("_transform")
    shape = next(v.shape for k, v in data.items() if not k.startswith("_"))
    if not crs or transform is None:
        return None
    s = dem.slope_deg(crs, transform, shape)
    if s is None:
        return None
    return np.nan_to_num(s, nan=0.0) > float(params.get("max_slope_deg", 5.0))


def hand(data: dict, params: dict) -> np.ndarray | None:
    """Exclude terrain too high above its D8-derived downstream drainage."""
    from . import dem
    crs, transform = data.get("_crs"), data.get("_transform")
    shape = next(v.shape for k, v in data.items() if not k.startswith("_"))
    if not crs or transform is None:
        return None
    height = dem.hand_m(crs, transform, shape,
                        float(params.get("hand_drainage_area_m2", 1_000_000)))
    if height is None:
        return None
    return np.nan_to_num(height, nan=0.0) > float(params.get("max_hand_m", 15.0))


def water_permanent(data: dict, params: dict) -> np.ndarray | None:
    """Optional static permanent-water layer, aligned by the imagery adapter."""
    layer = data.get("permanent_water")
    if layer is None:
        return None
    return np.nan_to_num(layer, nan=0.0) >= float(
        params.get("permanent_water_threshold", 0.5))


def built_up(data: dict, params: dict) -> np.ndarray | None:
    """Ground without buildings, by a map from before the fighting (see ``landcover``). It
    comes with what the method has learned."""
    built = data.get("_built")
    return None if built is None else ~built


def trees(data: dict, params: dict) -> np.ndarray | None:
    """Ground without trees, by the same kind of map. It too comes with what was learned."""
    wood = data.get("_trees")
    return None if wood is None else ~wood


def reference(data: dict, params: dict) -> np.ndarray | None:
    """Ground that the images from before the fighting show too rarely, from the angle of this
    one, to know what was normal there. It comes with what the method has learned."""
    return data.get("_unknown")


CHAIN = {"scl_shadow": scl_shadow, "snow": snow, "nodata": nodata, "slope": slope,
         "hand": hand, "water_permanent": water_permanent, "built_up": built_up,
         "trees": trees, "reference": reference}

#: Masks that describe the ground rather than the day.
STATIC = ("slope", "hand", "water_permanent", "built_up", "trees")

#: Masks that judge an image on its own, without knowing the site. ``clear_sky`` (see
#: ``clearsky``) knows it, and has the last word where it can be used.
CLASSIFIERS = ("scl_shadow",)

#: Every name a recipe may list.
KNOWN = (*CHAIN, "clear_sky")

LABELS = {"nodata": "Missing data", "scl_shadow": "Sentinel-2's own cloud mask",
          "clear_sky": "The comparison with this site in clear weather",
          "snow": "The snow mask", "slope": "The steep terrain mask",
          "hand": "The height above river mask",
          "water_permanent": "The permanent water mask",
          "built_up": "The map of built-up ground", "trees": "The map of trees",
          "reference": "The count of images from before the fighting"}

#: Why ground could not be seen or was left out, for somebody looking at one image.
CAUSES = {"nodata": "No data in the image",
          "scl_shadow": "Cloud or shadow, by Sentinel-2's own map",
          "clear_sky": "Cloud, haze or shadow, compared with clear days here",
          "snow": "Snow or ice", "slope": "Steep ground",
          "hand": "Too high above the river to flood", "water_permanent": "Permanent water",
          "built_up": "Not built up before the fighting",
          "trees": "No trees there the year before",
          "reference": "Too few images from before the fighting, from this angle",
          "coregistration_edges": "Edges lost when the image was lined up",
          # On record from earlier versions. Where the layer was missing, and that was nearly
          # everywhere, Sentinel-2's own map stood in for it under the same name.
          "cloudscore_plus": "Cloud or shadow", "s2cloudless": "Cloud or shadow"}


def inside_aoi(data: dict, params: dict, shape: tuple) -> np.ndarray | None:
    """Which pixels of the grid lie inside the drawn area. The grid is the area's bounding
    box, so without this a triangle is "half cloud" on the clearest day of the year.
    None when the grid's position is unknown."""
    aoi, crs, transform = params.get("_aoi"), data.get("_crs"), data.get("_transform")
    if not aoi or not crs or transform is None:
        return None
    from .geo import rasterise
    try:
        inside = rasterise(aoi, crs, transform, shape)
    except Exception:  # noqa: BLE001 - a grid that cannot be placed is just unknown
        return None
    return inside if inside.any() else None


def apply_chain(data: dict, names: list[str], params: dict | None = None, hide=None):
    """Returns (invalid_mask, {mask_name: pixels_removed}, valid_fraction).

    ``valid_fraction`` is the share of the *scoreable* area that this date showed: inside
    the drawn shape, and not permanently excluded by terrain or water. Pixel counts are
    likewise only of pixels inside the shape.

    ``hide`` applies the ``clear_sky`` mask: given what the classifiers called cloud, it
    returns what is really hidden, or None if it cannot tell."""
    params = params or {}
    shape = next(v.shape for k, v in data.items() if not k.startswith("_"))
    inside = inside_aoi(data, params, shape)
    counted = inside if inside is not None else np.ones(shape, bool)
    found: dict[str, np.ndarray | None] = {}
    for n in ["nodata"] + [x for x in names if x in CHAIN and x != "nodata"]:
        m = CHAIN[n](data, params)
        found[n] = None if m is None else m.astype(bool)
    removed = dict(found)
    if "clear_sky" in names:
        cloud = np.zeros(shape, bool)
        for n in CLASSIFIERS:
            if found.get(n) is not None:
                cloud |= found[n]
        hidden = hide(cloud) if hide else None
        found["clear_sky"] = removed["clear_sky"] = hidden
        if hidden is not None:              # it overrules the others in both directions
            removed |= {n: found[n] & hidden for n in CLASSIFIERS
                        if found.get(n) is not None}

    invalid, excluded, summary = np.zeros(shape, bool), np.zeros(shape, bool), {}
    for n, m in removed.items():
        if m is None:
            summary[n] = None      # declared by the recipe, unavailable at run time
            continue
        summary[n] = int((m & ~invalid & counted).sum())
        invalid |= m
        if n in STATIC:
            excluded |= m
    for n in names:
        if n not in KNOWN:
            summary[n] = None      # declared by the recipe, not implemented here
    scoreable = counted & ~excluded
    total, seen = int(scoreable.sum()), int((scoreable & ~invalid).sum())
    valid_fraction = float(seen / total) if total else 0.0
    if inside is not None:
        invalid |= ~inside
    data["_mask_components"] = {n: m & counted for n, m in found.items() if m is not None}
    data["_inside"], data["_left_out"] = inside, excluded
    data["_scoreable_fraction"] = float(total / max(int(counted.sum()), 1))
    return invalid, summary, valid_fraction
