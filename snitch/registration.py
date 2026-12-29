"""Puts radar images on top of each other.

The images of the one free archive do not lie in the same place, not even those that one satellite
took from one orbit. Each is worked out by itself from a strip of some 170 km, with an error of up
to 40 m that depends on where in its strip a place lies. While the strips are cut alike nobody
notices. When they are cut elsewhere everything jumps, and stays there for months. At every wall
and every river bank that looks like a change that lasts (experiments/README.md has the numbers).

So every image is compared with the average of those before it, and moved to where they lie. The
error changes along the strip, by up to 9 m from one kilometre to the next. That is why the shift
is worked out for points 2.5 km apart, and blended in between. Where the ground has nothing to go
by, such as an open field, the points around it decide.

The first image settles where all others go. Nobody knows which of them lies right, so what Snitch
outlines can lie some tens of metres beside the place.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

BANDS = ("VV", "VH")
#: An image is read so many pixels beyond the site, or moving it would leave a gap at the edge.
#: Further than that no image is moved. None of some 4,000 lay further off than 5. So where the
#: search ends beyond ``DOUBT_PX``, the place the image belongs to may well be out of reach.
REACH_PX, DOUBT_PX = 8, 6.5
#: So many pixels of ground it takes to see that an image lies beside the others. Moved by 3 or 4
#: pixels, nearly every one is found out on 2 km of a town or a forest, and every other on 800 m.
WIDE_PX = 200
#: Closer than this is in place, and moving it would only blur it.
CLOSE_PX = 0.1
#: The shift is worked out for points so many pixels apart, from squares of this size.
POINTS_PX, SQUARE_PX = 256, 32
#: What to expect before looking: shifts of so many pixels, and how much they differ from one
#: pixel to the next, going south and going east. The satellites fly nearly north to south.
USUAL_PX, SLOPE = 3.0, (0.005, 0.002)
#: First the place is found and then the exact place. For each: how far the picture is smoothed, how
#: far it may move in one step, and every how many pixels it is looked at. Those in between say
#: much the same.
ROUNDS = ((3.0, 2.0, 4), (0.7, 1.0, 2))
#: A step this small is the last, as a part of what the picture was smoothed by.
SMALL = 0.05
#: Neighbouring pixels repeat each other: the images are themselves smooth by so many pixels.
OWN_BLUR_PX = 1.0
#: An image is only moved if that makes it fit better by so much more than chance would. On even
#: ground, such as closed forest, the search follows nothing but speckle.
BETTER = 4.0
#: Squares for every point. More would only make it slower.
ENOUGH = 12


def margin(height: int, width: int, around: int = 0) -> int:
    """How many pixels to read on every side of a site of this size, for a method that looks at
    so many of them ``around`` it."""
    return max(REACH_PX + around, -((min(height, width) - WIDE_PX) // 2))


@dataclass
class Shift:
    """How far an image lies from where it should: ``points`` holds pixels down and right, for
    points spread evenly from edge to edge."""
    points: np.ndarray
    shape: tuple[int, int]
    #: It lies further off than it can be moved, as far as can be told.
    too_far: bool = False

    def at(self, rows: slice = slice(None)) -> np.ndarray:
        """The shift of every pixel of these rows."""
        down, across = (_between(n, k) for n, k in zip(self.shape, self.points.shape[1:]))
        return np.stack([down[rows] @ p @ across.T for p in self.points])

    @property
    def longest_px(self) -> float:
        return float(np.hypot(*self.points).max())

    def summary(self) -> dict:
        """For the record, in pixels: how far it is moved in the middle, down and right, and how
        much that differs within the site."""
        middle = self.points.mean(axis=(1, 2))
        return {"applied": self.longest_px >= CLOSE_PX,
                "shift_px": round(float(np.hypot(*middle)), 2),
                "shift_yx_px": [round(float(-v), 2) for v in middle],
                "varies_px": round(float(np.ptp(self.points, axis=(1, 2)).max()), 2),
                "too_far": self.too_far}


class Frame:
    """The average of the images that lie in place, which is where the next one belongs."""

    def __init__(self):
        self.usual: np.ndarray | None = None
        self._n: np.ndarray | None = None

    def add(self, data: dict) -> None:
        picture = brightness(data)
        seen = np.isfinite(picture)
        if self.usual is None:
            self.usual = np.full(seen.shape, np.nan, "float32")
            self._n = np.zeros(seen.shape, "uint16")
        self._n += seen
        so_far = np.where(np.isfinite(self.usual), self.usual, 0)
        self.usual = np.where(seen, so_far + (np.where(seen, picture, 0) - so_far)
                              / np.maximum(self._n, 1), self.usual).astype("float32")


def _between(pixels: int, points: int) -> np.ndarray:
    """How much each point counts at each pixel."""
    where = np.arange(pixels) * (points - 1) / max(pixels - 1, 1)
    left = np.minimum(where.astype(int), points - 2)
    out = np.zeros((pixels, points), "float32")
    out[np.arange(pixels), left] = 1 - (where - left)
    out[np.arange(pixels), left + 1] = where - left
    return out


def brightness(data: dict) -> np.ndarray:
    """Both polarisations as one picture, in decibels. Speckle differs between them, the ground
    does not."""
    with np.errstate(invalid="ignore", divide="ignore"):
        both = [10 * np.log10(np.where(data[b] > 0, data[b], np.nan)) for b in BANDS]
    return ((both[0] + both[1]) / 2).astype("float32")


def _closed(picture: np.ndarray, gaps: np.ndarray) -> np.ndarray:
    """Gaps filled from what lies around them, so that they have no edge."""
    if not gaps.any():
        return picture
    if gaps.all():
        return np.zeros_like(picture)
    share = ndimage.gaussian_filter((~gaps).astype("float32"), 2.0)
    known = ndimage.gaussian_filter(np.where(gaps, 0, picture), 2.0)
    near = share > 1e-3
    return np.where(gaps, np.where(near, known / np.where(near, share, 1),
                                   np.nanmedian(picture)), picture).astype("float32")


def _squares(use: np.ndarray, points: int) -> tuple[np.ndarray, np.ndarray]:
    """Rows and columns of the pixels to compare, by squares spread evenly over the site. Of a
    large one a part is enough."""
    starts = [np.round(np.linspace(0, n - SQUARE_PX, int(np.ceil(n / SQUARE_PX)))).astype(int)
              for n in use.shape]
    top, left = (x.ravel()[:, None, None] for x in np.meshgrid(*starts, indexing="ij"))
    most = ENOUGH * points
    if len(top) > most:
        some = np.sort(np.random.default_rng(0).permutation(len(top))[:most])
        top, left = top[some], left[some]
    y, x = np.mgrid[:SQUARE_PX, :SQUARE_PX]
    rows, cols = top + y, left + x
    seen = use[rows, cols].mean(axis=(1, 2)) > 0.5
    return rows[seen], cols[seen]


def _expected(points: tuple[int, int], shape: tuple[int, int]) -> np.ndarray:
    """What is known about the shift before looking, as weights: it is small, and hardly
    differs between neighbours."""
    number = np.arange(points[0] * points[1]).reshape(points)
    out = np.eye(number.size) / USUAL_PX ** 2
    for axis in (0, 1):
        apart = (shape[axis] - 1) / (points[axis] - 1)
        a = np.take(number, range(points[axis] - 1), axis).ravel()
        b = np.take(number, range(1, points[axis]), axis).ravel()
        weight = 1 / (SLOPE[axis] * max(apart, 1)) ** 2
        for i, j, sign in ((a, a, 1), (b, b, 1), (a, b, -1), (b, a, -1)):
            np.add.at(out, (i, j), sign * weight)
    return out


def find(picture: np.ndarray, usual: np.ndarray) -> Shift:
    """Where ``picture`` lies against ``usual``, both in decibels.

    Least squares on the slopes of the usual picture: what a small shift adds to a picture is its
    slope times the shift. Repeated until it fits. Every square of 320 m is compared by
    itself, so that wet or cleared ground does not pull. The more a pixel differs the less it
    counts, and from three times the usual difference not at all: what is new here is not what
    is misplaced. Without that, rows of trees that had been felled looked like a field that had
    moved by half the distance between them."""
    h, w = usual.shape
    points = tuple(max(2, int(np.ceil(n / POINTS_PX)) + 1) for n in (h, w))
    found = Shift(np.zeros((2, *points)), (h, w))
    if min(h, w) < SQUARE_PX + 4:
        return found
    gaps, unknown = ~np.isfinite(picture), ~np.isfinite(usual)
    # What is unknown does not count, but its surroundings do: in the hills radar leaves small
    # shadows everywhere.
    use = ~gaps
    use[:2] = use[-2:] = use[:, :2] = use[:, -2:] = False
    if unknown.any():
        use &= ~ndimage.binary_dilation(unknown, iterations=2)
    rows, cols = _squares(use, points[0] * points[1])
    if not len(rows):
        return found
    down, across = (_between(n, k) for n, k in zip((h, w), points))
    counts = np.einsum("ni,nj->nij", down[rows[:, SQUARE_PX // 2, 0]],
                       across[cols[:, 0, SQUARE_PX // 2]]).reshape(len(rows), -1)
    expected, roughly = _expected(points, (h, w)), False
    picture, usual = _closed(picture, gaps), _closed(usual, unknown)
    for blur, most_px, every in ROUNDS:
        y, x = rows[:, ::every, ::every], cols[:, ::every, ::every]
        ok = use[y, x]
        many = np.maximum(ok.sum(axis=(1, 2), keepdims=True), 1)

        def alone(plane):       # every square against its own mean
            plane = np.where(ok, plane, 0)
            return np.where(ok, plane - plane.sum(axis=(1, 2), keepdims=True) / many, 0)
        ground = ndimage.gaussian_filter(usual, blur)
        smooth = ndimage.gaussian_filter(picture, blur)
        slopes = [alone(slope[y, x]) for slope in np.gradient(ground)]
        ground = ground[y, x]
        tells = np.block([[counts.T @ ((a * b).sum(axis=(1, 2))[:, None] * counts)
                           for a in slopes] for b in slopes])
        alike = 4 * np.pi * (blur ** 2 + OWN_BLUR_PX ** 2) / every ** 2

        def difference(shifts):
            # A square is moved as a whole: within it the shift hardly differs.
            at = [counts @ p.ravel() for p in shifts]
            return alone(ndimage.map_coordinates(smooth, [
                (y + at[0][:, None, None]).astype("float32"),
                (x + at[1][:, None, None]).astype("float32")], order=1, mode="nearest")
                - ground)
        for _ in range(8):
            off = difference(found.points)
            most = max(3 * 1.4826 * float(np.median(np.abs(off[ok][::4]))), 1e-3)
            noise = max(alike * float((np.clip(off, -most, most) ** 2).sum()) / int(ok.sum()),
                        1e-6)
            off = off * np.clip(1 - (off / most) ** 2, 0, None) ** 2
            pull = np.concatenate([
                counts.T @ (slope * off).sum(axis=(1, 2)) / noise + expected @ p.ravel()
                for slope, p in zip(slopes, found.points)])
            step = -np.linalg.solve(tells / noise + np.kron(np.eye(2), expected), pull)
            step = np.clip(step, -most_px, most_px).reshape(found.points.shape)
            found.points = np.clip(found.points + step, -REACH_PX, REACH_PX)
            if np.abs(step).max() < SMALL * blur:
                break
        # If this were chance, the opposite shift would do as well. Leaving the image where it is
        # would be no fair comparison: going between pixels smooths it.
        there, opposite = (np.clip(difference(side * found.points), -most, most)
                           for side in (1, -1))
        better = float(((there - opposite) * alone(ground)).sum()) / (2 * noise)
        if better < BETTER * found.points.size:
            # Found roughly but not exactly: the place it belongs to is out of reach.
            found.too_far, roughly = roughly, False
            found.points[:] = 0
        else:
            roughly = True
    found.too_far |= bool(np.abs(found.points).max() > DOUBT_PX)
    return found


def moved(power: np.ndarray, shift: Shift, strip: int = 512) -> np.ndarray:
    """An image of linear power where it belongs. Values between pixels come from a smooth curve
    through the decibels. The average of the neighbours would take away speckle as well, from
    this image and not from others, and that would pass for a change of the ground."""
    gaps = ~(np.isfinite(power) & (power > 0))
    if gaps.all():
        return power
    with np.errstate(invalid="ignore", divide="ignore"):
        curve = ndimage.spline_filter(_closed(np.log(np.where(gaps, np.nan, power)), gaps),
                                      order=3, output="float32")
    h, w = power.shape
    out = np.empty((h, w), "float32")
    for top in range(0, h, strip):
        rows = slice(top, min(top + strip, h))
        at = np.mgrid[rows, :w].astype("float32") + shift.at(rows)
        part = np.exp(ndimage.map_coordinates(curve, at, order=3, mode="nearest",
                                              prefilter=False))
        beyond = (at[0] < -0.5) | (at[0] > h - 0.5) | (at[1] < -0.5) | (at[1] > w - 0.5)
        if gaps.any():
            beyond |= ndimage.map_coordinates(gaps.astype("float32"), at, order=1,
                                              mode="nearest") > 0.01
        out[rows] = np.where(beyond, np.nan, part)
    return out


def put_in_place(data: dict, usual: np.ndarray | None) -> Shift | None:
    """Move both polarisations of an image, in ``data`` itself, to where the others lie. Returns
    how far off it was, or None if there is nothing yet to go by."""
    if usual is None:
        return None
    shift = find(brightness(data), usual)
    if shift.longest_px >= CLOSE_PX:
        data.update({b: moved(data[b], shift) for b in BANDS})
    return shift
