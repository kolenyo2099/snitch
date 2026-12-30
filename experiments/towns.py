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


def table() -> None:
    known = json.loads((RESULTS / "replays.json").read_text())
    towns = json.loads((RESULTS / TOWNS).read_text())
    for tag in ("unseen", "unseen-former"):
        marked = {}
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
            marked[kind] = [known[f"{tag} {n}"]["ever_confirmed_percent"] for n in towns
                            if towns[n]["kind"] == kind and known.get(f"{tag} {n}", {}).get(
                                "scored")]
        pairs = [(a > b) + (a == b) / 2 for a in marked["destroyed"] for b in marked["quiet"]]
        if pairs:
            print(f"\nIn the middle {np.median(marked['destroyed']):.1f} % of the destroyed and "
                  f"{np.median(marked['quiet']):.1f} % of the quiet towns. Of {len(pairs)} pairs, "
                  f"more is marked in the destroyed one in {sum(pairs):g}.")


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
