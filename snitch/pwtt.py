"""Battle damage with the Pixel-Wise T-Test (Ballinger 2025), worked out on this computer.

The test asks of every square of a town whether its radar echo differs from the echo before
the fighting by more than it varied then. Its author published it as a program for Google Earth
Engine, which nobody can use without an account. But the test itself is a page of arithmetic,
and the radar images lie open elsewhere too. These are the steps of that program (pwtt 0.1.0,
MIT, https://github.com/oballinger/PWTT):

1. Speckle is taken out of every image (Lee filter over 3 by 3 pixels, for an image of five
   looks), and the logarithm is taken.
2. Every orbit is compared with itself: a t statistic with pooled variance says how far the
   new images lie from those before.
3. The larger value of the two polarisations counts.
4. After a median over 3 by 3 pixels it is averaged with its surroundings of 50, 100 and 150 m,
   all of it over built-up ground only.

Three things are different, so the numbers are close to the author's without being the same.

The program averages the images of two months and takes the largest value of all orbits, to draw
a map of all damage so far. A monitor has to tell soon what is new, and a house that fell
yesterday hardly moves the mean of two months. So every image is tested alone here, and
Snitch's rule of two images in a row takes the place of the average. BUILD.md has the numbers.

These images are corrected for the terrain. That multiplies all images of an orbit by the same
map, which cancels out when logarithms are compared.

The map of built-up ground is another one; see ``landcover``.
"""
from __future__ import annotations
import calendar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Iterable

import numpy as np

BANDS = ("VV", "VH")
#: Equivalent number of looks of the images the speckle filter was written for.
LOOKS = 5
#: The surroundings a pixel is averaged with, in metres.
CIRCLES_M = (50, 100, 150)
#: How many pixels away the filter and the median look for their neighbours.
REACH_PX = 2
DB = 10 / np.log(10)


def minus_months(when: datetime, months: float) -> datetime:
    """So many calendar months earlier, and thirty days for a whole one of what is left over."""
    whole = int(months)
    year, month = when.year, when.month - whole
    year += (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(when.day, calendar.monthrange(year, month)[1])
    return when.replace(year=year, month=month, day=day) - timedelta(
        days=round((months - whole) * 30))


def without_speckle(power: np.ndarray) -> np.ndarray:
    """Step 1. Where the surroundings vary no more than speckle does they are taken for one
    surface, and the pixel becomes their mean; the more they vary beyond that, the more of its
    own value it keeps."""
    from scipy.ndimage import uniform_filter
    seen = np.isfinite(power) & (power > 0)
    x = np.where(seen, power, 0).astype("float32")

    def around(plane):
        return uniform_filter(plane, 3, mode="constant")
    share = around(seen.astype("float32"))
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = around(x) / share
        spread = around(x * x) / share - mean * mean
        own = (spread - mean * mean / LOOKS) / (1 + 1 / LOOKS) / spread
        own = np.where(spread > 0, np.clip(own, 0, 1), 0)
        out = np.log(mean + own * (x - mean))
    return np.where(seen, out, np.nan).astype("float32")


@dataclass
class Before:
    """What one orbit showed before the fighting: at every pixel the number of images, their
    mean and the sum of their squared distances from it. Kept up image by image, so that a year
    of them takes no more room than one."""
    images: int = 0
    n: np.ndarray | None = None
    mean: dict[str, np.ndarray] = field(default_factory=dict)
    squares: dict[str, np.ndarray] = field(default_factory=dict)

    def add(self, image: dict[str, np.ndarray]) -> None:
        seen = np.isfinite(image["VV"]) & np.isfinite(image["VH"])
        if self.n is None:
            self.n = np.zeros(seen.shape, "float32")
            for held in (self.mean, self.squares):
                held.update({b: np.zeros(seen.shape, "float32") for b in BANDS})
        self.images += 1
        self.n += seen
        for b in BANDS:
            step = np.where(seen, image[b] - self.mean[b], 0).astype("float32")
            self.mean[b] += step / np.maximum(self.n, 1)
            self.squares[b] += step * np.where(seen, image[b] - self.mean[b], 0)

    def variance(self, band: str) -> np.ndarray:
        """Divided by n and not by n-1, as the published program does."""
        return self.squares[band] / np.maximum(self.n, 1)


def compare(before: Before, image: dict[str, np.ndarray]) -> np.ndarray:
    """Steps 2 and 3. With a single image after them, the pooled variance of the published
    formula is that of the images before. NaN where nothing is known of the time before."""
    out = np.full(before.n.shape, np.nan, "float32")
    for b in BANDS:
        with np.errstate(invalid="ignore", divide="ignore"):
            t = np.abs(image[b] - before.mean[b]) / np.sqrt(
                before.variance(b) * (1 + 1 / before.n))
        out = np.fmax(out, np.where((before.n >= 2) & np.isfinite(t), t, np.nan))
    return out.astype("float32")


def with_surroundings(t: np.ndarray, counts: np.ndarray, metres: float) -> np.ndarray:
    """Step 4. ``counts`` is the ground that takes part, ``metres`` the size of a pixel. NaN
    everywhere else."""
    from scipy.ndimage import median_filter
    from scipy.signal import oaconvolve
    seen = np.isfinite(t)
    counts = seen & counts
    middle = median_filter(np.where(seen, t, 0).astype("float32"), 3, mode="nearest")
    value, weight = np.where(counts, middle, 0).astype("float64"), counts.astype("float64")
    total = value.copy()
    for radius in CIRCLES_M:
        reach = int(radius // metres)
        y, x = np.mgrid[-reach:reach + 1, -reach:reach + 1]
        circle = (x * x + y * y <= (radius / metres) ** 2).astype("float64")
        inside = np.rint(oaconvolve(weight, circle, mode="same"))
        total += oaconvolve(value, circle, mode="same") / np.maximum(inside, 1)
    return np.where(counts, total / (1 + len(CIRCLES_M)), np.nan).astype("float32")


def shift_db(before: Before, image: dict[str, np.ndarray], counts: np.ndarray) -> dict:
    """How much stronger or weaker the echo of the town as a whole is than before.

    It is only reported, never taken out. A downpour does it, or frost; but so does the
    destruction of most of a town, and taking that out hid it: where a fire had razed three
    quarters of a neighbourhood, the marked share of that fell from 91 % to 29 %, and what still
    stood was marked instead."""
    use = counts & (before.n > 0) & np.isfinite(image["VV"]) & np.isfinite(image["VH"])
    return {b: float(np.median((image[b] - before.mean[b])[use])) * DB if use.any() else 0.0
            for b in BANDS}


# --- the time before, as it is stored ------------------------------------------------------

def packed(before: dict[int, Before], built: np.ndarray, fewest: int) -> dict:
    """In the form of any other baseline: named planes. Where an orbit shows the ground on
    fewer than ``fewest`` images, at the edge of its track, it says nothing about it."""
    coef, sigma = {"BUILT": built[None].astype("float32")}, {}
    for orbit, p in before.items():
        coef[f"N@{orbit}"] = np.where(p.n >= fewest, p.n, 0)[None]
        for b in BANDS:
            coef[f"{b}@{orbit}"] = p.mean[b][None]
            sigma[f"{b}@{orbit}"] = np.sqrt(p.variance(b))
    return {"harmonics": 0, "day0": 0, "n_obs": sum(p.images for p in before.values()),
            "coef": coef, "sigma": sigma}


def unpacked(baseline: dict, orbit: int) -> Before | None:
    """What this orbit showed before, or None if it has not been learned."""
    coef, sigma = baseline["coef"], baseline["sigma"]
    if f"N@{orbit}" not in coef:
        return None
    n = coef[f"N@{orbit}"][0]
    return Before(int(n.max()), n, {b: coef[f"{b}@{orbit}"][0] for b in BANDS},
                  {b: sigma[f"{b}@{orbit}"] ** 2 * n for b in BANDS})


def orbits(names: Iterable[str]) -> set[int]:
    """The orbits that a baseline with planes of these names has learned."""
    return {int(n.split("@")[1].split(":")[0]) for n in names if n.startswith("N@")}
