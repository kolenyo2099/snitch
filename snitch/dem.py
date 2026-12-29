"""Elevation, slope and height above the nearest river, on the grid of a site.

Radar methods leave out ground they cannot judge: slopes, which radar distorts, and land too
high above the river to flood. Both come from the Copernicus elevation model, a public set of
files of one degree by one degree that needs no account and no catalogue: a file is named
after its south-western corner.
"""
from __future__ import annotations
import math
import time
from functools import lru_cache

import httpx
import numpy as np

from .fetch import GDAL_OPTIONS, patiently, twice
from .log import log

#: The finer release first. It leaves out Armenia, Azerbaijan and part of Georgia, which the
#: coarser one has. Where neither has a file there is only sea.
RELEASES = (("https://copernicus-dem-30m.s3.amazonaws.com", 10),
            ("https://copernicus-dem-90m.s3.amazonaws.com", 30))

#: Seconds until elevation that could not be read is asked for again. Not at the next image:
#: a job over hundreds of them would spend the night waiting for a server that is down.
PAUSE = 600

#: The view from afar in ``slope_deg``. The rule of 5 degrees comes from a method that used a
#: 90 m model, and this is about that scale.
SMOOTH_M = 45
_not_before: dict[tuple, float] = {}


def _known(find, *grid):
    """``find(*grid)``, or None if it cannot be read right now, which callers must be loud
    about. What was found is remembered; that it was not found must never be, or one bad
    minute would switch a mask off until the worker is restarted."""
    if time.monotonic() < _not_before.get(grid, 0.0):
        return None
    try:
        return find(*grid)
    except Exception as e:  # noqa: BLE001
        _not_before[grid] = time.monotonic() + PAUSE
        log.warning("elevation could not be read", extra={"extra": {"error": str(e)}})
        return None


def _file(client: httpx.Client, lat: int, lon: int) -> str | None:
    """Where to read the elevation of this square degree. None at sea."""
    for bucket, step in RELEASES:
        name = (f"Copernicus_DSM_COG_{step}_{'S' if lat < 0 else 'N'}{abs(lat):02d}_00_"
                f"{'W' if lon < 0 else 'E'}{abs(lon):03d}_00_DEM")
        there = patiently(lambda: client.head(f"{bucket}/{name}/{name}.tif"))
        if there.status_code != 404:
            there.raise_for_status()
            return str(there.url)
    return None


@lru_cache(maxsize=8)
def _elevation(crs: str, transform, shape: tuple) -> np.ndarray:
    """Metres above sea level, or an exception: half a landscape is not an answer."""
    import rasterio
    from rasterio.transform import array_bounds
    from rasterio.warp import Resampling, reproject, transform_bounds

    west, south, east, north = transform_bounds(crs, "EPSG:4326",
                                                *array_bounds(*shape, transform))
    if west > east:                     # across the date line
        east += 360
    out = np.full(shape, np.nan, dtype="float32")
    # The files reach half a pixel beyond their square, so its edge may be in the next one.
    edge = 0.001
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        for lat in range(math.floor(south - edge), math.floor(north + edge) + 1):
            for lon in range(math.floor(west - edge), math.floor(east + edge) + 1):
                file = _file(client, lat, (lon + 180) % 360 - 180)
                if file is None:
                    continue

                def read() -> np.ndarray:
                    tile = np.full(shape, np.nan, dtype="float32")
                    with rasterio.Env(**GDAL_OPTIONS), rasterio.open(file) as src:
                        reproject(rasterio.band(src, 1), tile, dst_crs=crs,
                                  dst_transform=transform, dst_nodata=np.nan,
                                  resampling=Resampling.bilinear)
                    return tile
                tile = twice(read, f"The elevation model {file}")
                out = np.where(np.isfinite(out), out, tile)
    return np.nan_to_num(out, nan=0.0)


def _with_surroundings(transform, shape: tuple) -> tuple[tuple, tuple]:
    """The grid with some land around the site, and how to cut the site out again. Without it
    a hillside would seem to end, and be half as steep, where the site does."""
    from affine import Affine
    a, _, west, _, e, north = tuple(transform)[:6]
    n = math.ceil(3 * SMOOTH_M / abs(a))
    wide = Affine(a, 0, west - n * a, 0, e, north - n * e), tuple(s + 2 * n for s in shape)
    return wide, np.s_[n:-n, n:-n]


def slope_deg(crs: str, transform, shape: tuple) -> np.ndarray | None:
    """Slope of the land in degrees.

    Trees and houses are in the model, so close up every edge of a wood is a cliff: a tenth
    of the flattest flood plains would be "too steep". From afar the walls of a narrow valley
    reach down onto its floor, which is the part that gets flooded. Only a hillside is steep
    in both views, so the gentler of the two counts."""
    from scipy.ndimage import gaussian_filter
    wide, site = _with_surroundings(transform, shape)
    z = _known(_elevation, crs, *wide)
    if z is None:
        return None
    step = abs(transform.e), abs(transform.a)

    def steep(z: np.ndarray) -> np.ndarray:
        dy, dx = np.gradient(z, *step)
        return np.degrees(np.arctan(np.hypot(dx, dy)))
    afar = gaussian_filter(z, [SMOOTH_M / s for s in step], mode="nearest")
    return np.minimum(steep(z), steep(afar))[site].astype("float32")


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


def hand_m(crs: str, transform, shape: tuple,
           drainage_area_m2: float = 1_000_000) -> np.ndarray | None:
    """Height above the nearest river in metres."""
    return _known(_hand, crs, transform, shape, float(drainage_area_m2))


@lru_cache(maxsize=8)
def _hand(crs: str, transform, shape: tuple, drainage_area_m2: float) -> np.ndarray:
    # Terrain does not change between scenes; routing water over it for every one of a
    # few hundred backtest dates was most of the cost of a flood backtest.
    wide, site = _with_surroundings(transform, shape)
    return hand_from_elevation(_elevation(crs, *wide), abs(transform.a * transform.e),
                               drainage_area_m2)[site]
