"""Do the radar images of one orbit lie on top of each other?

    python experiments/misplaced.py place NAME        every image of a place from data/
    python experiments/misplaced.py whole ID_A ID_B   two images all over the ground they share

Positive numbers mean that the image lies too far south or east, in metres: against the images of
the same orbit before it, or B against A."""
from __future__ import annotations

import sys
import warnings
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy import ndimage

from places import RESULTS, Place, write_result

warnings.filterwarnings("ignore")
PIXEL = 10.0


def moved(power: np.ndarray, down: float, right: float) -> np.ndarray:
    """An image moved by so many pixels, with the gaps in it."""
    if not (down or right):
        return power
    gone = ~np.isfinite(power)
    out = ndimage.shift(np.where(gone, 0, power), (down, right), order=1, mode="nearest")
    edge = ndimage.shift(gone.astype("float32"), (down, right), order=1, cval=1) > 0.01
    return np.where(edge, np.nan, np.maximum(out, 1e-4)).astype("float32")


def offset(power: np.ndarray, reference: np.ndarray) -> np.ndarray:
    """How many pixels too far down and right an image lies against the logarithm of others.
    Least squares on the slopes of the reference: what a small shift adds to a picture is its
    slope times the shift."""
    known, total = np.isfinite(reference), np.zeros(2)
    ground = ndimage.gaussian_filter(np.where(known, reference, np.nanmedian(reference)), 0.7)
    down, right = np.gradient(ground)
    for _ in range(4):
        now = np.log(moved(power, *-total))
        seen = np.isfinite(now) & known
        seen[:4] = seen[-4:] = seen[:, :4] = seen[:, -4:] = False
        smooth = ndimage.gaussian_filter(np.where(np.isfinite(now), now, np.nanmedian(now)), 0.7)
        terms = np.stack([-down[seen], -right[seen], ground[seen],
                          np.ones(int(seen.sum()), "float32")], 1)
        fit = np.linalg.lstsq(terms.T @ terms, terms.T @ smooth[seen], rcond=None)[0]
        step = np.clip(fit[:2] / max(fit[2], 0.2), -1, 1)
        total += step
        if np.abs(step).max() < 0.02:
            break
    return total


def of_place(name: str) -> None:
    place = Place.load(name)
    shifts = np.zeros((len(place.at), 2))
    for orbit in np.unique(place.orbit):
        mean, n = None, 0
        for i in np.nonzero(place.orbit == orbit)[0]:
            image = place.power("VV", i)
            if mean is not None:
                shifts[i] = offset(image, mean)
            if place.at[i] < place.change:      # the frame is that of the first image
                here = np.log(moved(image, *-shifts[i]))
                mean = here if mean is None else np.where(
                    np.isfinite(here) & np.isfinite(mean), mean + (here - mean) / (n + 1),
                    np.where(np.isfinite(mean), mean, here))
                n += 1
    RESULTS.mkdir(exist_ok=True)
    with open(RESULTS / f"misplaced-{name}.csv", "w") as f:
        f.write("image,orbit,south_m,east_m\n")
        for i, (south, east) in enumerate(shifts * PIXEL):
            f.write(f"{place.ids[i]},{place.orbit[i]},{south:.0f},{east:.0f}\n")
    for orbit in np.unique(place.orbit):
        for satellite in sorted({place.satellite(i) for i in range(len(place.at))}):
            mine = [i for i in np.nonzero(place.orbit == orbit)[0]
                    if place.satellite(i) == satellite]
            if mine:
                print(f"{name} orbit {orbit} {satellite}: " + " ".join(
                    f"{place.at[i]:%y-%m}:{10 * shifts[i][0]:+.0f}/{10 * shifts[i][1]:+.0f}"
                    for i in mine[::max(1, len(mine) // 16)]))


def whole(a: str, b: str, raster: int = 9, size: int = 256) -> None:
    import httpx
    import rasterio
    from rasterio.windows import Window
    api = "https://planetarycomputer.microsoft.com/api"
    token = httpx.get(f"{api}/sas/v1/token/sentinel-1-rtc", timeout=60).json()["token"]
    files = [httpx.get(f"{api}/stac/v1/collections/sentinel-1-rtc/items/{i}", timeout=60)
             .json()["assets"]["vv"]["href"] + "?" + token for i in (a, b)]
    settings = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_MAX_RETRY": "4"}
    with rasterio.Env(**settings):
        boxes = []
        for path in files:
            with rasterio.open(path) as f:
                boxes.append(f.bounds)
    west, south = (max(x[k] for x in boxes) for k in (0, 1))
    east, north = (min(x[k] for x in boxes) for k in (2, 3))

    def at(cell):
        row, column = divmod(cell, raster)
        x = west + (column + 0.5) / raster * (east - west)
        y = north - (row + 0.5) / raster * (north - south)
        read = []
        try:
            with rasterio.Env(**settings):
                for path in files:
                    with rasterio.open(path) as f:
                        r, c = f.index(x, y)
                        part = Window(c - size // 2, r - size // 2, size, size)
                        image = f.read(1, window=part, boundless=True, fill_value=0)
                        t = f.window_transform(part)
                    read.append((np.where(image < 1e-4, np.nan, image).astype("float32"),
                                 t.c, t.f))
        except rasterio.errors.RasterioError:
            return None
        if min(np.isfinite(image).mean() for image, *_ in read) < 0.9:
            return None
        (first, x0, y0), (second, x1, y1) = read
        down, right = offset(second, np.log(first)) * PIXEL
        return round(down + y0 - y1), round(right + x1 - x0)
    with ThreadPoolExecutor(12) as pool:
        got = list(pool.map(at, range(raster ** 2)))
    print(f"{b}\nagainst {a}: south/east in metres, over {(east - west) / 1000:.0f} x "
          f"{(north - south) / 1000:.0f} km, north at the top")
    for row in range(raster):
        print("  ".join("    .    " if v is None else f"{v[0]:+4d}/{v[1]:+4d}"
                        for v in got[row * raster:(row + 1) * raster]))
    write_result("misplaced-whole.json", f"{a} {b}", got)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "place":
        for name in sys.argv[2:]:
            of_place(name)
    elif len(sys.argv) == 4 and sys.argv[1] == "whole":
        whole(*sys.argv[2:])
    else:
        sys.exit(__doc__)
