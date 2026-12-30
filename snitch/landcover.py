"""Which ground was built up, or covered by trees, in a given year, on the grid of a site.

From the yearly land cover maps that Impact Observatory makes from Sentinel-2 for Esri: 10 m,
nine classes, CC BY 4.0. They lie open on Amazon's servers and need neither account nor
catalogue: there is a file for every year, zone of longitude (6 degrees) and band of latitude
(8 degrees), named after them.
"""
from __future__ import annotations
import httpx
import numpy as np

from .fetch import GDAL_OPTIONS, patiently, twice

FILES = "https://io-10m-annual-lulc.s3.us-west-2.amazonaws.com"
SOURCE = "land cover map by Impact Observatory and Esri"
#: The numbers of trees and of built-up ground in the maps. 0 is no data.
TREES, BUILT = 2, 7
#: Sentinel-2 did not see the whole world before.
FIRST_YEAR = 2017
BANDS = "CDEFGHJKLMNPQRSTUVWX"


def _files(west: float, south: float, east: float, north: float) -> list[str]:
    """The squares that a rectangle in degrees touches, then their neighbours to the west and
    east: the zones are drawn wider in places, as around Norway."""
    def zone(lon):
        return int((lon + 180) // 6)

    def band(lat):
        return min(max(int((lat + 80) // 8), 0), len(BANDS) - 1)
    rows = range(band(south), band(north) + 1)
    first, last = zone(west), zone(east)
    zones = [*range(first, last + 1), first - 1, last + 1]
    return [f"{z % 60 + 1:02d}{BANDS[r]}" for z in zones for r in rows]


def _read(name: str, crs: str, transform, shape: tuple) -> np.ndarray:
    import rasterio
    from rasterio.vrt import WarpedVRT
    from rasterio.warp import Resampling

    def read() -> np.ndarray:
        with rasterio.Env(**GDAL_OPTIONS), rasterio.open(f"{FILES}/{name}") as src, \
                WarpedVRT(src, crs=crs, transform=transform, height=shape[0], width=shape[1],
                          resampling=Resampling.nearest) as warped:
            return warped.read(1)
    return twice(read, f"The land cover map {name}")


def built_up(crs: str, transform, shape: tuple, year: int) -> tuple[np.ndarray, int]:
    """(where it was built up, the year the map is from)."""
    land, used = _latest(crs, transform, shape, year)
    return land == BUILT, used


def trees(crs: str, transform, shape: tuple, year: int) -> tuple[np.ndarray, int]:
    """(where there were trees, the year the map is from)."""
    land, used = _latest(crs, transform, shape, year)
    return land == TREES, used


def _latest(crs: str, transform, shape: tuple, year: int) -> tuple[np.ndarray, int]:
    """The map of a year comes out some months after its end. Until then, or if none comes out
    any more, the latest before it has to do."""
    from rasterio.transform import array_bounds
    from rasterio.warp import transform_bounds
    west, south, east, north = transform_bounds(crs, "EPSG:4326",
                                                *array_bounds(*shape, transform))
    if west > east:                     # across the date line
        east += 360
    with httpx.Client(timeout=60) as client:
        for used in range(max(year, FIRST_YEAR), FIRST_YEAR - 1, -1):
            land = np.zeros(shape, "uint8")
            for square in _files(west, south, east, north):
                name = f"{square}_{used}.tif"
                there = patiently(lambda: client.head(f"{FILES}/{name}"))
                if there.status_code in (403, 404):     # there is no such file
                    continue
                there.raise_for_status()
                land = np.where(land == 0, _read(name, crs, transform, shape), land)
                if land.all():
                    break
            if land.any():
                return land, used
    raise LookupError(f"There is no land cover map of this place up to {year}.")
