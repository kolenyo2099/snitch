"""How well does Snitch put radar images in their place?

    python experiments/in_place.py known NAME [KM...]   is a known shift found, on ground this wide?
    python experiments/in_place.py bands NAME           do VV and VH, looked at alone, agree?
    python experiments/in_place.py edges NAME           do images fit better at walls and banks?
    python experiments/in_place.py speckle              what is found where there is nothing to find

All use ``snitch/registration.py`` as it is. For each orbit the images before the change set the
frame, as in Snitch, and those after it are tried. Distances are in metres."""
from __future__ import annotations

import sys
import warnings

import numpy as np

from places import BANDS, Place, write_result

from snitch import registration

warnings.filterwarnings("ignore")
PIXEL = 10.0
#: Images tried for each orbit, spread over the time after the change.
IMAGES = 12


def orbits(name: str):
    """For each orbit: its number, what its images from before the change show, and some of
    those after it."""
    place = Place.load(name)
    for orbit in np.unique(place.orbit):
        mine = np.nonzero(place.orbit == orbit)[0]
        before = [i for i in mine if place.at[i] < place.change][-30:]
        after = [i for i in mine if place.at[i] >= place.change]
        if len(before) < 12 or not after:
            continue
        frame = registration.Frame()
        for i in before:
            image = {b: place.power(b, i) for b in BANDS}
            registration.put_in_place(image, frame.usual)
            frame.add(image)
        some = [after[n] for n in np.unique(np.linspace(0, len(after) - 1, IMAGES).astype(int))]
        yield int(orbit), frame, [{b: place.power(b, i) for b in BANDS} for i in some]


def known(name: str, widths: list[float]) -> dict:
    """Windows are cut out of an image 30 or 40 m beside where they should be, down and across.
    What the whole square of 4 km says about the image as it lies is taken as the truth."""
    rng, errors = np.random.default_rng(0), {}
    for _, frame, images in orbits(name):
        high, wide = frame.usual.shape
        for image in images:
            picture = registration.brightness(image)
            lies = registration.find(picture, frame.usual).at()
            for km in widths:
                n = int(km * 1000 / PIXEL)
                for _ in range(3):
                    y, x = rng.integers(8, high - n - 8), rng.integers(8, wide - n - 8)
                    off = rng.choice([-4, -3, 3, 4], 2)
                    window = np.s_[y:y + n, x:x + n]
                    found = registration.find(
                        picture[y - off[0]:y - off[0] + n, x - off[1]:x - off[1] + n],
                        frame.usual[window])
                    truth = lies[(slice(None), *window)].mean((1, 2)) + off
                    errors.setdefault(km, []).append((
                        PIXEL * float(np.hypot(*(found.at().mean((1, 2)) - truth))),
                        found.longest_px == 0))
    return {f"{km:g} km": {
        "tried": len(e), "within 7 m": share(d <= 7 for d, _ in e),
        "not moved": share(left for _, left in e),
        "moved wrongly": share(d > 7 and not left for d, left in e),
        "median error, m": round(float(np.median([d for d, _ in e])), 1)}
        for km, e in errors.items()}


def bands(name: str) -> dict:
    """Speckle is different in the two polarisations, the ground is not. So how far the two
    answers lie apart says how exact each of them is."""
    apart, moved = [], []
    for _, frame, images in orbits(name):
        for image in images:
            vv, vh = (registration.find(registration.brightness({"VV": image[b], "VH": image[b]}),
                                        frame.usual) for b in BANDS)
            apart += list(np.hypot(*(vv.points - vh.points)).ravel() * PIXEL)
            moved.append(vv.longest_px * PIXEL)
    return {"VV and VH apart, m": round(float(np.median(apart)), 1),
            "in 9 of 10 cases below, m": round(float(np.percentile(apart, 90)), 1),
            "moved by, m, median and most": [round(float(np.median(moved)), 1),
                                             round(float(np.max(moved)), 1)]}


def edges(name: str) -> dict:
    """The usual difference from the average, in decibels, on the tenth of the ground where the
    echo changes most from one pixel to the next."""
    out = {}
    for orbit, frame, images in orbits(name):
        slope = np.hypot(*np.gradient(np.where(np.isfinite(frame.usual), frame.usual,
                                               np.nanmedian(frame.usual))))
        steep = slope >= np.percentile(slope, 90)
        spread = []
        for image in images:
            lies = registration.brightness(image) - frame.usual
            registration.put_in_place(image, frame.usual)
            spread.append([float(np.nanstd(d[steep])) for d in (
                lies, registration.brightness(image) - frame.usual)])
        out[f"orbit {orbit}"] = dict(zip(("as they lie, dB", "in place, dB"),
                                         np.mean(spread, 0).round(2).tolist()))
    return out


def speckle() -> dict:
    """Even ground, with nothing on it but speckle: every shift that is found is wrong."""
    moved = []
    for seed in range(60):
        rng = np.random.default_rng(seed)

        def image():
            return {b: registration.ndimage.gaussian_filter(
                rng.gamma(4.4, 1 / 4.4, (400, 400)).astype("float32"), 0.7) for b in BANDS}
        frame = registration.Frame()
        for _ in range(12):
            frame.add(image())
        moved.append(registration.find(registration.brightness(image()), frame.usual).longest_px)
    return {"images": len(moved), "moved": int(np.count_nonzero(moved))}


def share(them) -> float:
    return round(float(np.mean(list(them))), 2)


if __name__ == "__main__":
    what, *rest = sys.argv[1:] or [""]
    if what == "speckle":
        key, result = "speckle", speckle()
    elif what == "known" and rest:
        key, result = f"known {rest[0]}", known(rest[0], [float(k) for k in rest[1:]] or
                                                [0.4, 0.8, 1.3, 2, 3])
    elif what in ("bands", "edges") and rest:
        key, result = f"{what} {rest[0]}", {"bands": bands, "edges": edges}[what](rest[0])
    else:
        sys.exit(__doc__)
    print(key, *(f"{k}: {v}" for k, v in result.items()), sep="\n  ")
    write_result("in_place.json", key, result)
