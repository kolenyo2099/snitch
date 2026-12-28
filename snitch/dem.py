"""Copernicus GLO-30 DEM on the analysis grid, and slope derived from it.

Used by the radar recipes: slope drives the >5 degree exclusion of R4 (spec §8, R4)
and stands in for the layover/shadow reasoning of §4.3 on any product that is not
already terrain-corrected. Tiles are public anonymous COGs on Earth Search.
"""
from __future__ import annotations
from functools import lru_cache

import numpy as np

from .log import log

COLLECTION = "cop-dem-glo-30"


def _key(crs: str, transform, shape) -> tuple:
    t = transform
    return (crs, round(t.c, 1), round(t.f, 1), round(t.a, 4), round(t.e, 4), shape)


def elevation(aoi: dict, crs: str, transform, shape) -> np.ndarray | None:
    """GLO-30 elevation in metres, reprojected onto (crs, transform, shape).
    Returns None if no tile is reachable — callers must stay loud about that."""
    return _elevation(_key(crs, transform, shape), _freeze(aoi), crs, transform, shape)


def _freeze(aoi: dict) -> str:
    import json
    return json.dumps(aoi, sort_keys=True)


@lru_cache(maxsize=8)
def _elevation(_k, aoi_json: str, crs: str, transform, shape) -> np.ndarray | None:
    import json
    import rasterio
    from rasterio.warp import Resampling, reproject

    from .adapters import get_adapter
    from datetime import datetime, timezone

    aoi = json.loads(aoi_json)
    try:
        # The DEM is static; the datetime range only satisfies the STAC API.
        scenes = get_adapter("earthsearch").search(
            aoi, datetime(2000, 1, 1, tzinfo=timezone.utc),
            datetime.now(timezone.utc), collection=COLLECTION, limit=20,
            max_cloud=100)
    except Exception as e:  # noqa: BLE001
        log.warning("dem search failed", extra={"extra": {"error": str(e)}})
        return None
    if not scenes:
        return None
    out = np.full(shape, np.nan, dtype="float32")
    got = False
    for s in scenes:
        href = next((a["href"] for k, a in s.item["assets"].items()
                     if k in ("data", "elevation")), None)
        if not href:
            continue
        try:
            with rasterio.open(href) as src:
                tile = np.full(shape, np.nan, dtype="float32")
                reproject(rasterio.band(src, 1), tile, dst_crs=crs,
                          dst_transform=transform, dst_nodata=np.nan,
                          resampling=Resampling.bilinear)
        except Exception as e:  # noqa: BLE001
            log.warning("dem tile failed", extra={"extra": {"tile": s.scene_id,
                                                            "error": str(e)}})
            continue
        out = np.where(np.isfinite(out), out, tile)
        got = True
    return out if got and np.isfinite(out).any() else None


def slope_deg(aoi: dict, crs: str, transform, shape) -> np.ndarray | None:
    """Slope in degrees from the GLO-30 surface, on the analysis grid."""
    z = elevation(aoi, crs, transform, shape)
    if z is None:
        return None
    dy, dx = np.gradient(z, abs(transform.e), abs(transform.a))
    return np.degrees(np.arctan(np.hypot(dx, dy))).astype("float32")


def _lowest_neighbour(z: np.ndarray) -> np.ndarray:
    """Flat index of the cell each cell drains to: its lowest strictly lower neighbour,
    or itself in a sink."""
    h, w = z.shape
    own = np.arange(h * w).reshape(h, w)
    receiver, best = own.copy(), np.where(np.isfinite(z), z, -np.inf)
    padded = np.pad(np.where(np.isfinite(z), z, np.inf), 1, constant_values=np.inf)
    indices = np.pad(own, 1, constant_values=-1)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if not (dy or dx):
                continue
            window = np.s_[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
            lower = padded[window] < best
            best = np.where(lower, padded[window], best)
            receiver = np.where(lower, indices[window], receiver)
    return receiver


def hand_from_elevation(z: np.ndarray, pixel_area_m2: float,
                        drainage_area_m2: float = 1_000_000) -> np.ndarray:
    """D8 height above nearest downstream drainage, in metres.

    Flow accumulation identifies the drainage network; each cell inherits the elevation
    of its first downstream drainage cell. Closed sinks conservatively drain to themselves.
    """
    z = np.asarray(z, dtype="float64")
    h, w = z.shape
    receiver = _lowest_neighbour(z)
    valid = np.isfinite(z)
    flat_z, recv = z.ravel(), receiver.ravel()
    accumulation = np.where(valid.ravel(), pixel_area_m2, 0.0)
    order = np.argsort(np.nan_to_num(flat_z, nan=-np.inf))[::-1]
    for i in order:
        if recv[i] != i:
            accumulation[recv[i]] += accumulation[i]
    drainage = accumulation >= drainage_area_m2
    base = np.full(h * w, np.nan)
    for i in order[::-1]:  # downstream (lower) cells are resolved first
        if not np.isfinite(flat_z[i]):
            continue
        base[i] = flat_z[i] if drainage[i] or recv[i] == i else base[recv[i]]
    return np.maximum(0.0, flat_z - base).reshape(h, w).astype("float32")


def hand_m(aoi: dict, crs: str, transform, shape,
           drainage_area_m2: float = 1_000_000) -> np.ndarray | None:
    # Terrain does not change between scenes; routing water over it for every one of a
    # few hundred backtest dates was most of the cost of a flood backtest.
    return _hand(_key(crs, transform, shape), _freeze(aoi), crs, transform, shape,
                 float(drainage_area_m2))


@lru_cache(maxsize=8)
def _hand(_k, aoi_json: str, crs: str, transform, shape, drainage_area_m2: float):
    import json
    z = elevation(json.loads(aoi_json), crs, transform, shape)
    if z is None:
        return None
    return hand_from_elevation(z, abs(transform.a * transform.e), drainage_area_m2)
