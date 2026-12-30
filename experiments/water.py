"""Does the wind on open water pass for the weather, and can water be told without a map?

    python experiments/water.py try NAME... [--km 2.5]
    python experiments/water.py table

Every radar method takes out what the weather did to all of the ground. ``try`` asks for that in
overlapping squares of a place in data/ (fetch.py), once for every rule in RULES, and holds it
against what the land alone did, which is known from the yearly land cover map. What is usual is
learned from the first 330 days, and what counts are the images after them. ``table`` prints how
far off each rule was (root mean square), by how much of a square is water."""
from __future__ import annotations

import argparse
import json
import warnings
from collections import defaultdict
from datetime import timedelta

import numpy as np

from places import BANDS, DATA, RESULTS, Place, write_result
from snitch import detectors, landcover

warnings.filterwarnings("ignore")
#: Pixels are taken together in blocks of 50 m, as when Snitch learns.
BLOCK = 5
#: Squares by the share of water in them, in percent. Under 2 % of land there is nothing to go by.
SHARES = (0, 2, 20, 40, 50, 60, 70, 80, 98)


def land(vh: float, vv: float = np.inf, varies: float = 0.0):
    """All but what is darker than this in decibels, in both polarisations, and varies by more."""
    return lambda usual, spread: ~(
        (usual["VH"] < vh) & (usual["VV"] < vv) & (spread > varies))


#: How much each block counts, from its usual echo and by how much the one in VV varies.
RULES = {
    "all ground": lambda usual, spread: np.ones(spread.shape, bool),
    "Snitch": lambda usual, spread: ~detectors._open_water(usual["VH"], spread),
    "VH -20": land(-20), "VH -19, varies 1": land(-19, varies=1.0),
    "VH -21, varies 1": land(-21, varies=1.0), "VH -20, varies 1.3": land(-20, varies=1.3),
    "VH -20, VV -14, varies 1": land(-20, -14, 1.0),
    "steady ground counts more": lambda usual, spread: 1 / np.maximum(spread, 0.3) ** 2}


def map_of(place: Place) -> np.ndarray:
    """Where the land cover map of the first year shows water."""
    path = DATA / "land" / f"{place.name}.npy"
    if not path.exists():
        path.parent.mkdir(exist_ok=True)
        np.save(path, landcover._latest(place.crs, place.transform, place.stored["VV"].shape[1:],
                                        min(place.at).year)[0])
    return np.load(path) == 1


def blocks(plane: np.ndarray) -> np.ndarray:
    rows, columns = (n // BLOCK for n in plane.shape)
    return np.nanmean(plane[:rows * BLOCK, :columns * BLOCK].reshape(rows, BLOCK, columns, BLOCK),
                      axis=(1, 3))


def middle(off: np.ndarray, counts: np.ndarray) -> np.ndarray:
    """The median of every image, in which each block counts as much as that."""
    out = np.zeros(len(off))
    for i, row in enumerate(off):
        some = np.isfinite(row) & (counts > 0)
        if some.any():
            order = np.argsort(row[some])
            so_far = np.cumsum(counts[some][order])
            out[i] = row[some][order][np.searchsorted(so_far, so_far[-1] / 2)]
    return out


def attempt(name: str, km: float) -> None:
    place = Place.load(name)
    water, until = blocks(map_of(place).astype("float32")), min(place.at) + timedelta(days=330)
    side, wrong, squares = int(km * 1000 / 10 / BLOCK), defaultdict(list), defaultdict(int)
    for orbit in np.unique(place.orbit):
        images = np.flatnonzero(place.orbit == orbit)
        learn = np.array([place.at[i] < until for i in images])
        if learn.sum() < 12 or (~learn).sum() < 5:
            continue
        echo = {b: np.stack([detectors._db(blocks(place.power(b, i))) for i in images])
                for b in BANDS}
        for top in range(0, water.shape[0] - side + 1, side // 2):
            for left in range(0, water.shape[1] - side + 1, side // 2):
                box = np.s_[top:top + side, left:left + side]
                wet = water[box].ravel()
                dry = (wet < 0.05).astype(float)
                if dry.mean() < 0.02:
                    continue
                share = np.searchsorted(SHARES, 100 * wet.mean(), "right") - 1
                squares[share] += 1
                here = {b: echo[b][:, *box].reshape(len(images), -1) for b in BANDS}
                usual = {b: np.nanmedian(v[learn], 0) for b, v in here.items()}
                spread = np.nanstd(here["VV"][learn], 0)
                for text, rule in RULES.items():
                    counts = np.nan_to_num(rule(usual, spread)).astype(float)
                    if (counts > 0).sum() < 16:             # less than 4 ha, so all of it
                        counts = np.ones_like(counts)
                    for b in BANDS:
                        off = here[b] - usual[b]
                        far = middle(off, counts) - middle(off, dry)
                        far -= np.median(far[learn])        # that is what is learned as usual
                        wrong[b, text, share].append(float((far[~learn] ** 2).mean() ** 0.5))
    result = {"km": km, "images": len(place.at),
              "squares": {named(share): n for share, n in sorted(squares.items())}}
    for (b, text, share), some in sorted(wrong.items(), key=lambda x: x[0][2]):
        result.setdefault(b, {}).setdefault(text, {})[named(share)] = round(np.mean(some), 2)
    write_result("water.json", name, result)
    print(name, json.dumps(result["VV"]["all ground"]), "->", json.dumps(result["VV"]["Snitch"]))


def named(share: int) -> str:
    return f"{SHARES[share]}-{SHARES[share + 1]} %"


def table() -> None:
    known = json.loads((RESULTS / "water.json").read_text())
    shares = [named(i) for i in range(len(SHARES) - 1)]
    head = " | " + " | ".join(shares) + " |\n|---|" + "---|" * len(shares)
    for b in BANDS:
        print(f"\n{b}: how far off, in dB, by the share of water: all ground → Snitch\n\n"
              "| Place" + head)
        for name, r in known.items():
            print(f"| {name} | " + " | ".join(
                " → ".join(str(r[b][text][s]) for text in ("all ground", "Snitch"))
                if s in r["squares"] else "" for s in shares) + " |")
        print(f"\n{b}: the mean of the places for every rule\n\n| Rule" + head)
        for text in RULES:
            print(f"| {text} | " + " | ".join(f"{np.mean(some):.2f}" if some else "" for some in (
                [r[b][text][s] for r in known.values() if s in r["squares"]]
                for s in shares)) + " |")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    some = ap.add_subparsers(dest="what", required=True)
    one = some.add_parser("try")
    one.add_argument("names", nargs="+")
    one.add_argument("--km", type=float, default=2.5)
    some.add_parser("table")
    args = ap.parse_args()
    if args.what == "table":
        table()
    else:
        for name in args.names:
            attempt(name, args.km)
