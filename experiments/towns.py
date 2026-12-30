"""Does battle damage do in other towns what it did in those that it was chosen on?

    python experiments/towns.py draw cities15000.json
    python experiments/towns.py run NAME [NAME ...] [--former PATH]
    python experiments/towns.py table

The averages and the limit of version 3.0 were chosen on five destroyed towns and nine quiet ones
(README.md, section 3), and what section 2 says about it comes from the same towns. Here the method
is left as it is and shown towns that it has never seen. ``draw`` picks quiet ones at random from
the list of GeoNames, as the package geonamescache has it (CC BY 4.0), and writes them down beside
the destroyed ones, which were named beforehand. ``run`` reads their radar images (fetch.py) and
lets Snitch watch them through the past (replay.py). With ``--former`` it is the copy of Snitch at
PATH that watches, for example the version before. ``table`` prints what came of both."""
from __future__ import annotations

import json
import subprocess
import sys

import numpy as np

from forest import square_around
from places import DATA, HERE, RESULTS, write_result
from snitch import adapters, geo, landcover

TOWNS, SEED, KM = "drawn-towns.json", 20261230, 4.0
#: The change, the last image, the first day of watching, and for how many days.
WAR = {"Ukraine": ("2022-02-24", "2023-08-31", "2022-03-01", 550),
       "Gaza": ("2023-10-07", "2024-12-31", "2023-10-10", 445)}
#: Towns that were fought over until little of them was left, while the others were being watched.
#: Centres as OpenStreetMap has them.
RUINED = {"mariupol": (37.5500, 47.0958, "Ukraine"), "volnovakha": (37.4934, 47.6014, "Ukraine"),
          "siverskodonetsk": (38.4936, 48.9479, "Ukraine"), "izium": (37.2784, 49.1913, "Ukraine"),
          "lysychansk": (38.4286, 48.9173, "Ukraine"), "soledar": (38.0672, 48.6957, "Ukraine"),
          "khanyunis": (34.2970, 31.3656, "Gaza")}
#: As many quiet towns are drawn for each of two times: that of the war, and the latest.
QUIET = {"a": 5, "b": 5}
TIMES = {"a": WAR["Ukraine"], "b": ("2025-06-30", "2026-12-28", "2025-07-05", 540)}
#: People in the town, and how much of the square has to be built up on the land cover map.
PEOPLE, BUILT = (30_000, 500_000), 0.3


def news(result: dict) -> float:
    """On how many of 100 images there was a message: "44 of 83"."""
    told, of = map(int, result["dates_with_a_message"].split(" of "))
    return 100 * told / max(of, 1)


#: What two towns are compared by. For that the plan named only the first.
MEASURES = {"Ground ever confirmed, %": lambda r: r["ever_confirmed_percent"],
            "Confirmed places a year on 10 km²": lambda r: r["confirmed_a_year_per_10_km2"],
            "Dates with a message, %": news}
#: Not from countries in which there was war at the time.
AT_WAR = set("UA RU PS IL LB SY IQ IR YE SD SS ET SO MM AF LY ML BF NE NG CD CF HT".split())


def built(lon: float, lat: float, year: int) -> float:
    area = square_around(lon, lat, KM)
    crs = geo.utm_crs(area)
    transform, *shape = adapters.analysis_grid(area, crs, 20)
    try:
        return float(landcover.built_up(crs, transform, tuple(shape), year)[0].mean())
    except LookupError:
        return 0.0


def draw(path: str) -> None:
    """The first towns of a fixed random row that are built up as asked. Nothing else about them is
    looked at."""
    if (RESULTS / TOWNS).exists():
        raise SystemExit("They are drawn already. Drawing again until they please is no test.")
    for name, (lon, lat, where) in RUINED.items():
        write_result(TOWNS, name, {"kind": "destroyed", "where": where, "centre": [lon, lat],
                                   "time": WAR[where]})
    listed = sorted((c for c in json.load(open(path)).values()
                     if PEOPLE[0] <= c["population"] <= PEOPLE[1]
                     and c["countrycode"] not in AT_WAR), key=lambda c: c["geonameid"])
    row = iter(np.random.default_rng(SEED).permutation(len(listed)))
    asked = 0
    for letter, wanted in QUIET.items():
        got = 0
        while got < wanted:
            town, asked = listed[next(row)], asked + 1
            at = [round(town["longitude"], 4), round(town["latitude"], 4)]
            share = built(*at, int(TIMES[letter][0][:4]) - 1)
            if share >= BUILT:
                got += 1
                write_result(TOWNS, f"quiet-{letter}{got}", {
                    "kind": "quiet", "where": f"{town['name']}, {town['countrycode']}",
                    "centre": at, "time": TIMES[letter], "built": round(share, 2)})
    print(f"{asked} of {len(listed)} towns were asked")


def run(names: list[str], former: str | None = None) -> None:
    for name in names:
        town = json.loads((RESULTS / TOWNS).read_text())[name]
        change, end, start, days = town["time"]
        if not (DATA / f"{name}.npz").exists():
            subprocess.run([sys.executable, str(HERE / "fetch.py"), name,
                            *map(str, town["centre"]), change, end, "--km", str(KM)], check=True)
        subprocess.run([sys.executable, str(HERE / "replay.py"), name, start, str(days),
                        *(("--tag", "unseen-former", "--code", former) if former
                          else ("--tag", "unseen"))])


def pairs(destroyed: np.ndarray, quiet: np.ndarray) -> float:
    """In how many pairs of a destroyed and a quiet town it is more in the destroyed one. By chance
    it would be half of them, and a tie counts as half."""
    above, below = np.asarray(destroyed)[:, None], np.asarray(quiet)[None]
    return float(((above > below) + (above == below) / 2).sum())


def compare(now: list[np.ndarray], former: list[np.ndarray]) -> tuple[float, float, list[float]]:
    """The pairs of both versions, each given as (destroyed, quiet), and how far they lie apart in
    90 % of the cases when the towns are drawn again and again."""
    rng = np.random.default_rng(1)
    draws = [[rng.integers(0, len(v), len(v)) for v in now] for _ in range(4000)]
    apart = [pairs(*(v[i] for v, i in zip(now, d))) - pairs(*(v[i] for v, i in zip(former, d)))
             for d in draws]
    return pairs(*now), pairs(*former), [float(x) for x in np.percentile(apart, [5, 95])]


def table() -> None:
    known = json.loads((RESULTS / "replays.json").read_text())
    towns = json.loads((RESULTS / TOWNS).read_text())
    seen: dict = {}
    for tag in ("unseen", "unseen-former"):
        for kind in ("destroyed", "quiet"):
            print(f"\n| {kind.capitalize()} ({tag}) | Images | Ground ever confirmed | Confirmed "
                  "places a year on 10 km² | Dates with a message |\n|---|---|---|---|---|")
            for name, town in towns.items():
                r = known.get(f"{tag} {name}")
                if town["kind"] == kind:
                    print(f"| {name if kind == 'destroyed' else town['where']} | " + (
                        f"{r['scored']} | {r['ever_confirmed_percent']} % | "
                        f"{r['confirmed_a_year_per_10_km2']} | {r['dates_with_a_message']} |"
                        if r else "not judged | | | |"))
                    if r and r["scored"]:
                        seen.setdefault((tag, kind), []).append(r)
    if len(seen) < 4 or len({len(v) for (_, kind), v in seen.items() if kind == "quiet"}) > 1:
        return print("\nThe two versions have not watched the same towns yet.")
    print("\nIs it more in a destroyed town than in a quiet one? This version, and the former one")
    for words, value in MEASURES.items():
        now, former = ([np.array([value(r) for r in seen[tag, kind]])
                        for kind in ("destroyed", "quiet")] for tag in ("unseen", "unseen-former"))
        a, b, (low, high) = compare(now, former)
        print(f"{words}: in the middle {np.median(now[0]):.1f} and {np.median(now[1]):.1f}, former "
              f"{np.median(former[0]):.1f} and {np.median(former[1]):.1f}. In {a:g} of "
              f"{len(now[0]) * len(now[1])} pairs, former {b:g}, apart by {a - b:g} "
              f"({low:.0f} to {high:.0f})")


if __name__ == "__main__":
    what, *rest = sys.argv[1:] or ["-h"]
    if what == "draw":
        draw(rest[0])
    elif what == "run" and "--former" in rest:
        run(rest[:rest.index("--former")], rest[rest.index("--former") + 1])
    elif what == "run":
        run(rest)
    elif what == "table":
        table()
    else:
        print(__doc__)
