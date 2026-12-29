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

The program averages the images of two months and takes the largest value of all orbits, to draw
a map of all damage so far. A monitor has to tell soon what is new, and must not find something
every week where nothing happens. So there are two tests here, and the larger result counts.

*One image.* The steps above for the newest image alone. A street that burnt down yesterday stands
out at once.

*What lasts.* Shelling moves the echo of a house hardly further than the weather does, but it stays
there. So the last 3, 5 and 8 images of every orbit are averaged as well (:func:`lasting`), and
then the orbits with each other: noise averages out, damage does not. This is where most of a
shelled town is found; the first test alone marked about 1% of Bakhmut, Popasna and Rubizhne.

BUILD.md has the numbers. Two more things differ. These images are corrected for the terrain. That
multiplies all images of an orbit by the same map, which cancels out when logarithms are compared.
And the map of built-up ground is another one; see ``landcover``.
"""
from __future__ import annotations
import calendar
import itertools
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

# What the test of several images goes by. All of it was tried on five destroyed towns and nine
# where nothing had happened (BUILD.md, R9).
#: How many images of an orbit are averaged. No single one can mark ground this way.
WINDOWS = (3, 5, 8)
#: Images from longer ago than this say nothing about today.
RECENT = timedelta(days=100)
#: The part of the usual variation that lasts for weeks, like leaves on the trees or a wet
#: month. No number of images averages it out.
LASTS = 0.18
#: One image counts for so much at most, in usual spreads: not a flood, nor a damaged file.
MOST = 3.0
#: What a town as a whole has in common is taken for weather, but only so much of it, in usual
#: spreads. It is too little to mark a house that still stands, and a small site that was razed
#: as a whole still shows.
WEATHER = 1.0
#: The surroundings a pixel is averaged with here, in metres.
AROUND_M = 150
#: This brings it to the scale of the other test, so that one threshold serves both.
SCALE = 1.75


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

    def usual(self) -> np.ndarray:
        """What the town looks like from here, in decibels. The next image is laid on that."""
        both = (self.mean["VV"] + self.mean["VH"]) / 2 * DB
        return np.where(self.n > 0, both, np.nan).astype("float32")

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


def _around(plane: np.ndarray, counts: np.ndarray, radius: float, metres: float) -> np.ndarray:
    """The mean over a circle around every pixel, of the ground that counts."""
    from scipy.signal import oaconvolve
    reach = int(radius // metres)
    y, x = np.mgrid[-reach:reach + 1, -reach:reach + 1]
    circle = (x * x + y * y <= (radius / metres) ** 2).astype("float64")
    inside = np.rint(oaconvolve(counts.astype("float64"), circle, mode="same"))
    return oaconvolve(np.where(counts, plane, 0).astype("float64"), circle,
                      mode="same") / np.maximum(inside, 1)


def with_surroundings(t: np.ndarray, counts: np.ndarray, metres: float) -> np.ndarray:
    """Step 4. ``counts`` is the ground that takes part, ``metres`` the size of a pixel. NaN
    everywhere else."""
    from scipy.ndimage import median_filter
    seen = np.isfinite(t)
    counts = seen & counts
    middle = median_filter(np.where(seen, t, 0).astype("float32"), 3, mode="nearest")
    total = np.where(counts, middle, 0).astype("float64")
    for radius in CIRCLES_M:
        total += _around(middle, counts, radius, metres)
    return np.where(counts, total / (1 + len(CIRCLES_M)), np.nan).astype("float32")


def moved(before: Before, image: dict[str, np.ndarray], counts: np.ndarray,
          town: dict[str, float] | None = None) -> dict:
    """How far an image lies from those before the fighting, up or down, at every pixel and
    measured by how much it varied then: without the weather, as far as the town has it in
    common, and with a limit to what one image can say. For a part of a town, ``town`` is what
    :func:`weather` said about the whole."""
    out = _spreads(before, image, counts)
    town = _town(out) if town is None else town
    return {b: np.clip(out[b] - town[b], -MOST, MOST) for b in BANDS}


def weather(before: Before, image: dict[str, np.ndarray], counts: np.ndarray) -> dict:
    """What a town as a whole has in common, up to a limit, in usual spreads."""
    return _town(_spreads(before, image, counts))


def _spreads(before: Before, image: dict[str, np.ndarray], counts: np.ndarray) -> dict:
    out = {}
    for b in BANDS:
        with np.errstate(invalid="ignore", divide="ignore"):
            d = (image[b] - before.mean[b]) / np.sqrt(before.variance(b))
        out[b] = np.where(np.isfinite(d) & counts & (before.n >= 2), d, np.nan).astype("float32")
    return out


def _town(spreads: dict) -> dict:
    known = {b: d[np.isfinite(d)] for b, d in spreads.items()}
    return {b: float(np.clip(np.median(d), -WEATHER, WEATHER)) if d.size else 0.0
            for b, d in known.items()}


def _distance(summed: dict, seen: np.ndarray, before: Before) -> np.ndarray:
    """How far the mean of several images lies from before, by the spread that such a mean has
    where nothing happens. NaN where too few of them showed the ground."""
    images, learned = np.maximum(seen, 1), np.maximum(before.n, 1)
    farther = np.maximum(*(np.abs(summed[b]) for b in BANDS)) / images
    return np.where(seen >= WINDOWS[0],
                    farther / np.sqrt(1 / images + 1 / learned + LASTS), np.nan)


def lasting(orbits: Iterable[tuple[Before, Iterable[dict]]], counts: np.ndarray,
            metres: float) -> np.ndarray | None:
    """The second test. ``orbits`` are what each of them showed before the fighting, with its
    latest images, newest first. None if no orbit has enough of them.

    For every number of images in :data:`WINDOWS`: the distance of their mean from before, the
    larger one of the two polarisations; the mean of all orbits; and the mean of the ground
    around. The largest of these counts, so what is plain shows soon, in three images, and what
    is faint later, in eight."""
    total = {k: np.zeros(counts.shape, "float32") for k in WINDOWS}
    sides = {k: np.zeros(counts.shape, "uint8") for k in WINDOWS}
    for before, images in orbits:
        summed = {b: np.zeros(counts.shape, "float32") for b in BANDS}
        seen, after = np.zeros(counts.shape, "uint8"), {}
        for n, image in enumerate(itertools.islice(images, WINDOWS[-1]), 1):
            step = moved(before, image, counts)
            here = np.isfinite(step["VV"]) & np.isfinite(step["VH"])
            for b in BANDS:
                summed[b] += np.where(here, step[b], 0)
            seen += here
            if n in WINDOWS:
                after[n] = _distance(summed, seen, before)
        for k in WINDOWS:               # or of as many images as there are
            t = after[k] if k in after else _distance(summed, seen, before)
            total[k] += np.nan_to_num(t)
            sides[k] += np.isfinite(t)
    best = np.full(counts.shape, np.nan, "float32")
    for k in WINDOWS:
        use = counts & (sides[k] > 0)
        mean = _around(total[k] / np.maximum(sides[k], 1), use, AROUND_M, metres)
        best = np.fmax(best, np.where(use, SCALE * mean, np.nan))
    return best.astype("float32") if np.isfinite(best).any() else None


def shift_db(before: Before, image: dict[str, np.ndarray], counts: np.ndarray) -> dict:
    """How much stronger or weaker the echo of the town as a whole is than before.

    For the test of one image it is only reported, never taken out. A downpour does it, or
    frost; but so does the destruction of most of a town, and taking that out hid it: where a
    fire had razed three quarters of a neighbourhood, the marked share of that fell from 91 % to
    29 %, and what still stood was marked instead."""
    use = counts & (before.n > 0) & np.isfinite(image["VV"]) & np.isfinite(image["VH"])
    return {b: float(np.median((image[b] - before.mean[b])[use])) * DB if use.any() else 0.0
            for b in BANDS}


# --- echoes, as they are stored ------------------------------------------------------------

#: Tenths of a decibel are far below what one image differs from the next. Kept as whole
#: numbers, they take a third of the room.
STEPS_PER_DB, NOTHING = 10, -32768


def echo(image: dict[str, np.ndarray], counts: np.ndarray) -> list[np.ndarray]:
    """An image without its speckle, for the test of several images to come back to."""
    return [np.where(counts & np.isfinite(image[b]), np.rint(
        np.nan_to_num(image[b]) * DB * STEPS_PER_DB), NOTHING).astype("int16") for b in BANDS]


def from_echo(planes: Iterable[np.ndarray]) -> dict[str, np.ndarray]:
    return {b: np.where(p == NOTHING, np.nan, p / (DB * STEPS_PER_DB)).astype("float32")
            for b, p in zip(BANDS, planes)}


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
