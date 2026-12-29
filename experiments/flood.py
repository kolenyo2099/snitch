"""How much of a flood is marked when it fills a small or a large part of a site, and what is marked
on dates without one.

    python experiments/flood.py NAME [--wet FROM TO] [--tag TAG] [--code PATH]

NAME is a place in data/ (fetch.py). The flood method learns from the first eleven months, and then
judges every later image of every orbit, in squares of 2 km, each as if it were a site of its own.
What it wants to see of the land around, it gets as far as the file goes: fetch 8 km. Between the
two days after ``--wet`` there is a flood: for that, the squares are sorted by how much of them is
under water, which is what the method marks if it takes nothing for weather. On all other dates
nothing should be marked. ``--code`` runs another copy of Snitch, to compare versions. Results are
added to results/floods.json under "TAG NAME"."""
from __future__ import annotations

import argparse
import sys
import warnings
from datetime import timedelta

import numpy as np
from skimage import measure

import places

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
ap.add_argument("name")
ap.add_argument("--wet", nargs=2, default=("9999", "9999"), metavar=("FROM", "TO"))
ap.add_argument("--tag", default="now")
ap.add_argument("--code")
args = ap.parse_args()
if args.code:
    sys.path.insert(0, args.code)

from snitch import detectors  # noqa: E402

warnings.filterwarnings("ignore")
method = detectors.S1RatioFlood()
SITE, HECTARE = 200, 100        # pixels of 10 m
AROUND = max(method.spec.kernel_radius_px, method.spec.surroundings_px)


def patches(marked) -> np.ndarray:
    """Without what is smaller than a hectare, as it would be reported."""
    labels = measure.label(marked, connectivity=2)
    size = np.bincount(labels.ravel())
    size[0] = 0
    return np.isin(labels, np.nonzero(size >= HECTARE)[0])


def reported(image, usual, part) -> np.ndarray:
    """What Snitch marks of a part of the image."""
    top, left = (max(p.start - AROUND, 0) for p in part)
    read = tuple(slice(max(p.start - AROUND, 0), p.stop + AROUND) for p in part)
    cut = {"coef": {b: v[(slice(None), *read)] for b, v in usual["coef"].items()},
           "sigma": {b: v[read] for b, v in usual["sigma"].items()}, "n_obs": usual["n_obs"]}
    score = method.score(0.0, {b: v[read] for b, v in image.items()}, cut, {}).score
    site = score[part[0].start - top:, part[1].start - left:][:SITE, :SITE]
    return patches(np.nan_to_num(site) >= method.spec.default_threshold)


def under_water(image, usual, part) -> np.ndarray:
    """What the published ratio marks if nothing is taken for weather."""
    before, spread = usual["coef"]["VH"][0][part], usual["sigma"]["VH"][part]
    now = detectors._db(detectors._average(image["VH"][part], method.spec.kernel_radius_px))
    return patches((now <= method.spec.default_threshold * before) & (now < method.DARK["VH"])
                   & (now - before < -method.SPREADS * np.maximum(spread, method.LEAST)))


place = places.Place.load(args.name, faults=True)
learned_until = min(place.at) + timedelta(days=330)
high, wide = place.stored["VV"].shape[1:]
# Every square overlaps the next one by half.
sites = [(slice(y, y + SITE), slice(x, x + SITE)) for y in range(0, high - SITE + 1, SITE // 2)
         for x in range(0, wide - SITE + 1, SITE // 2)]
dry, wet = [], []
for orbit in np.unique(place.orbit):
    images = np.nonzero(place.orbit == orbit)[0]
    learned = [i for i in images if place.at[i] < learned_until]
    if len(learned) < 12:
        continue
    usual = method.fit_baseline([(place.at[i].timestamp() / 86400, {
        b: place.power(b, i) for b in places.BANDS}) for i in learned], {})
    for i in images:
        day = f"{place.at[i]:%Y-%m-%d}"
        if place.at[i] < learned_until + timedelta(days=30):
            continue
        image = {b: place.power(b, i) for b in places.BANDS}
        if np.isfinite(image["VH"]).mean() < 0.95:
            continue
        flood = args.wet[0] <= day <= args.wet[1]
        for part in sites:
            found = reported(image, usual, part)
            if flood:
                water = under_water(image, usual, part)
                wet.append((water.mean(), (found & water).sum() / max(water.sum(), 1)))
            else:
                dry.append((float(found.mean()), day))

result = {
    "version": method.spec.version, "learned_until": f"{learned_until:%Y-%m-%d}",
    "dry": {"judged": len(dry), "something_marked": sum(m > 0 for m, _ in dry),
            "more_than_1_percent": sum(m >= 0.01 for m, _ in dry),
            "more_than_5_percent": sum(m >= 0.05 for m, _ in dry),
            "worst": [f"{day}: {100 * m:.0f} %" for m, day in sorted(dry, reverse=True)[:3] if m]}}
for least, most in ((0.02, 0.2), (0.2, 0.35), (0.35, 0.5), (0.5, 1.01)):
    share = [found for water, found in wet if least <= water < most]
    if share:
        result[f"{100 * least:.0f} to {min(100 * most, 100):.0f} percent under water"] = {
            "judged": len(share), "of_that_marked_percent": round(100 * float(np.mean(share)))}
places.write_result("floods.json", f"{args.tag} {args.name}", result)
print(args.tag, args.name, result)
