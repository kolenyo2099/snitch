"""Does a change to "Vegetation loss" hold on ground that nobody picked?

    python experiments/drawn.py draw
    python experiments/drawn.py fetch NAME [NAME ...]
    python experiments/drawn.py try NAME [NAME ...]
    python experiments/drawn.py sheets
    python experiments/drawn.py result

The places of the other experiments were picked by hand, and a rule looks better than it is on those
that it was chosen on. So this one goes the other way round. The question, the one rule to be tried,
the measure and the mark it has to reach were written down and committed first (README.md, section
13). Only then ``draw`` picked squares of 3 km at random. ``fetch`` reads their photographs at 10 m,
as Snitch does, and ``try`` follows the rules through them. The new rule can only take away from
what version 2.0 confirms. So what counts is how much of that was real. ``sheets`` picks some of
what it keeps, some of what it takes away and some ground that nobody marked, mixes them, and shows
what the photographs show of each, without saying which is which. What was seen there is written
into results/drawn-seen.json, and only then ``result`` puts the two together. A second reader, who
knew nothing of the rules, looked at the same sheets. What the first one saw decides."""
from __future__ import annotations

import argparse
import json
import math
import time
import zlib

import httpx
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

import vegetation as V
from forest import square_around
from places import RESULTS, write_result
from snitch import adapters, alerting, fetch as net, geo, landcover, seasons
from snitch.detectors import index
from vegetation import OWN, Place, Rule

SQUARES, FOUND, SEEN = "drawn-squares.json", "drawn.json", "drawn-seen.json"
SHEETS = V.FOLDER / "sheets"
KM, METRES, SINCE, UNTIL, YEAR_OF_MAP = 3.0, 10, "2024-07-01", "2026-12-29", 2023
#: What to draw: letter, how many, between which latitudes, and what the land cover map has to show
#: on at least half of the square (2: trees, 5: crops).
KINDS = {"T": ("forest in the tropics", 16, ((-23.5, 23.5),), 2),
         "N": ("forest elsewhere", 8, ((-60.0, -23.5), (23.5, 65.0)), 2),
         "F": ("fields", 6, ((-60.0, 65.0),), 5)}
SEED = 20261230
#: From every square of forest, so many to look at of what is kept, taken away, and never marked.
LOOKS = {"kept": 4, "taken": 4, "nothing": 1}
#: Until so many days later the new rule may confirm a place too, and on so much of it.
LATER, SHARE = 30, 0.2


# -- the one rule to be tried ----------------------------------------------------------------------

class BySeason(type(OWN)):
    """Version 2.0 with one thing changed. How far the ground normally strays from its curve is
    asked of the time of the year as well: the spread is no smaller than what it strayed by, as the
    root of the mean square, on those images of the years before that were taken within 45 days of
    this day of the year. Kept for eight days of the year, and on a straight line in between. Where
    fewer than three of the images show the ground, only the usual spread counts."""
    DAYS, WITHIN, FEWEST = 8, 45, 3

    def fit_baseline(self, stack, params):
        learned = super().fit_baseline(stack, params)
        at, learned["season"] = np.array([day for day, _ in stack]), {}
        for name, bands in self.INDICES.items():
            off = np.stack([index(image, *bands) - seasons.expected(learned["coef"][name], day)
                            for day, image in stack])
            planes = []
            for n in range(self.DAYS):
                apart = (at - n * seasons.YEAR / self.DAYS + seasons.YEAR / 2) % seasons.YEAR
                near = off[np.abs(apart - seasons.YEAR / 2) <= self.WITHIN]
                seen = np.isfinite(near).sum(0)
                strayed = np.sqrt(np.nansum(near ** 2, 0) / np.maximum(seen, 1))
                planes.append(np.where(seen >= self.FEWEST, strayed, 0).astype("float32"))
            learned["season"][name] = np.stack(planes)
        return learned

    def spread(self, baseline, name, day):
        turn = day / seasons.YEAR % 1 * self.DAYS
        first, part = int(turn), turn % 1
        planes = baseline["season"][name]
        return np.maximum(super().spread(baseline, name, day), (1 - part) * planes[
            first % self.DAYS] + part * planes[(first + 1) % self.DAYS])


def by_season(place):
    method = BySeason()
    normal = place.learn(method)
    for i in place.watch:
        yield i, method.score(place.at[i], place.image(i), normal, {}).score


NEW = Rule(by_season)


# -- the squares -----------------------------------------------------------------------------------

def map_of(lon: float, lat: float, metres: int) -> np.ndarray | None:
    """The land cover map of a square, or None where there is none, as on the open sea."""
    area = square_around(lon, lat, KM)
    crs = geo.utm_crs(area)
    transform, *shape = adapters.analysis_grid(area, crs, metres)
    land = np.zeros(shape, "uint8")
    with httpx.Client(timeout=60) as client:
        for square in landcover._files(*geo.bbox(area)):
            name = f"{square}_{YEAR_OF_MAP}.tif"
            there = net.patiently(lambda: client.head(f"{landcover.FILES}/{name}"))
            if there.status_code in (403, 404):
                continue
            there.raise_for_status()
            land = np.where(land == 0, landcover._read(name, crs, transform, shape), land)
            if land.all():
                break
    return land if land.any() else None


def draw() -> None:
    """The first points of a fixed row of random ones, evenly spread over the globe, on which the
    map shows what is asked for. Nothing else about them is looked at."""
    from concurrent.futures import ThreadPoolExecutor
    if (RESULTS / SQUARES).exists():
        raise SystemExit("They are drawn already. Drawing again until they please is no test.")
    for letter, (title, wanted, belts, what) in KINDS.items():
        dice, got, tried = np.random.default_rng([SEED, ord(letter)]), 0, 0

        def point():
            while True:
                lon = dice.uniform(-180, 180)
                lat = math.degrees(math.asin(dice.uniform(-1, 1)))
                if any(low <= lat <= high for low, high in belts):
                    return round(lon, 4), round(lat, 4)
        with ThreadPoolExecutor(12) as pool:
            while got < wanted:
                points = [point() for _ in range(48)]
                for at, land in zip(points, pool.map(lambda p: map_of(*p, 50), points)):
                    tried += 1
                    share = 0.0 if land is None else float((land == what).mean())
                    if share >= 0.5 and got < wanted:
                        got += 1
                        write_result(SQUARES, f"{letter}{got:02d}", {
                            "centre": list(at), "kind": title, "share": round(share, 2),
                            "point": tried})
        print(f"{title}: {got} squares among {tried} random points")


def squares() -> dict:
    return json.loads((RESULTS / SQUARES).read_text())


def fetch(names: list[str]) -> None:
    for name in names or squares():
        V.fetch(name, *squares()[name]["centre"], SINCE, UNTIL, KM, METRES)


# -- following the rules ---------------------------------------------------------------------------

def follow(place: Place, rule: Rule, ground: np.ndarray) -> tuple[list, dict]:
    """The places that a rule confirms on this ground, each when it was new: image and outline. And
    all that is confirmed, image by image."""
    threshold = rule.threshold or rule.setting("threshold")
    smallest, in_a_row = (rule.setting(k) for k in ("min_mapping_unit_m2",
                                                    "consecutive_confirmations"))
    streak, sure, places, certain = np.zeros(place.shape, int), np.zeros(place.shape, bool), [], {}
    for i, score in rule.scores(place):
        seen = np.isfinite(score)
        marked = place.large(np.where(seen, score, -np.inf) >= threshold, smallest)
        streak = np.where(seen, np.where(marked, streak + 1, 0), streak)
        certain[i] = marked & (streak >= in_a_row) & ground
        labels, sizes = alerting.patches(certain[i], place.pixels(smallest))
        places += [(i, spot) for n in range(1, len(sizes) + 1)
                   if not sure[spot := labels == n].any()]
        sure |= certain[i]
    return places, certain


def as_well(place: Place, i: int, spot: np.ndarray, certain: dict) -> int | None:
    """The image on which another rule has confirmed a place too, if it has."""
    for n, there in certain.items():
        if n >= i and place.at[n] <= place.at[i] + LATER and there[spot].mean() >= SHARE:
            return n
    return None


def ground_of(place: Place, kind: str) -> np.ndarray:
    if kind == KINDS["F"][0]:
        return place.green
    land = map_of(*squares()[place.name]["centre"], place.metres)
    if land.shape != place.shape:
        raise ValueError(f"{place.name}: the map is {land.shape}, photographs {place.shape}")
    return land == 2


def attempt(names: list[str]) -> None:
    for name in names or squares():
        began, place, about = time.time(), Place(name), squares()[name]
        hectare = 1e4 / place.metres ** 2
        ground = ground_of(place, about["kind"])
        place.trees = ground
        old, before = follow(place, V.RULES["version 2.0"], ground)
        new, certain = follow(place, NEW, ground)
        ever = np.any([*before.values(), np.zeros(place.shape, bool)], 0)
        when = [as_well(place, i, spot, certain) for i, spot in old]
        fits = {t: r for t, r in V.RULES.items() if t in ("version 1.1", "version 2.0")
                or r.recipe != "vegetation_loss_optical"}
        write_result(FOUND, name, json.loads(json.dumps({
            "learned": int(place.learned.sum()), "images": len(place.watch),
            "ground_ha": float(ground.sum() / hectare),
            "years": float((place.at.max() - place.at[place.watch].min()) / 365.25
                           * ground.sum() / hectare / 1e3) if len(place.watch) else 0.0,
            "places": [{"day": str(np.datetime64(int(place.at[i]), "D")),
                        "ha": float(spot.sum() / hectare),
                        "days_later": None if n is None else float(place.at[n] - place.at[i])}
                       for (i, spot), n in zip(old, when)],
            "only_new": sum(not (spot & ever).any() for _, spot in new),
            "rules": {t: V.judge(place, r) for t, r in {**fits, "by season": NEW}.items()}},
            default=lambda v: round(float(v), 6))))
        SHEETS.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(SHEETS / f"{name}.npz", ground=ground, ever=ever,
                            i=np.array([i for i, _ in old], int),
                            kept=[n is not None for n in when],
                            spots=np.array([s for _, s in old]).reshape(-1, *place.shape))
        print(f"{name}: done, {time.time() - began:.0f} s", flush=True)


# -- looking ---------------------------------------------------------------------------------------

def chosen(name: str) -> list[dict]:
    """What to look at from one square, at random."""
    z, place = np.load(SHEETS / f"{name}.npz"), None
    dice = np.random.default_rng([SEED, zlib.crc32(name.encode())])
    kept, spots, images = z["kept"].astype(bool), z["spots"], z["i"]
    out = []
    for group, those in (("kept", np.flatnonzero(kept)), ("taken", np.flatnonzero(~kept))):
        for k in dice.permutation(those)[:LOOKS[group]]:
            out.append({"square": name, "group": group, "place": int(k), "i": int(images[k]),
                        "spot": spots[k]})
    # The outline of a place, laid on forest that nobody marked, on the day of any image.
    place = Place(name)
    free = z["ground"] & ~z["ever"]
    shape = spots[dice.integers(len(spots))] if len(spots) else np.pad(
        np.ones((5, 5), bool), [(0, n - 5) for n in free.shape])
    ys, xs = np.nonzero(shape)
    for _ in range(LOOKS["nothing"]):
        for _ in range(500):
            y, x = (ys - ys.min() + dice.integers(free.shape[0] - np.ptp(ys)),
                    xs - xs.min() + dice.integers(free.shape[1] - np.ptp(xs)))
            if len(place.watch) and free[y, x].all():
                spot = np.zeros(free.shape, bool)
                spot[y, x] = True
                out.append({"square": name, "group": "nothing", "place": -1,
                            "i": int(dice.choice(place.watch)), "spot": spot})
                break
    return out


def pictures(place: Place, i: int, spot: np.ndarray, side: int = 64, large: int = 220) -> list:
    """The year before, shortly before, that day, some weeks later, and a year later: red is short
    infrared (B11), green is near infrared (B08), blue is red light (B04)."""
    ys, xs = np.nonzero(spot)
    side = min(max(side, int(1.6 * max(np.ptp(ys), np.ptp(xs)))), min(spot.shape))
    y0, x0 = (int(np.clip((v.min() + v.max()) // 2 - side // 2, 0, n - side))
              for v, n in zip((ys, xs), spot.shape))
    cut = np.s_[y0:y0 + side, x0:x0 + side]
    seen = np.array([np.isfinite(b[spot]).mean() for b in place.bands["B08"]])
    day, at = place.at[i], place.at
    out = []
    for title, aim, low, high in (("year before", day - 365, day - 420, day - 310),
                                  ("before", day - 40, day - 120, day - 15),
                                  ("that day", day, day, day),
                                  ("weeks later", day + 40, day + 15, day + 90),
                                  ("year later", day + 365, day + 310, day + 420)):
        may = np.flatnonzero((at >= low) & (at <= high) & (seen >= 0.7))
        panel = np.zeros((large, large, 3), "uint8")
        label = f"{title}: none"
        if len(may):
            n = may[np.argmin(np.abs(at[may] - aim))]
            rgb = np.stack([place.bands[b][n][cut] / top for b, top in (
                ("B11", 0.40), ("B08", 0.45), ("B04", 0.18))], -1)
            rgb = np.where(np.isfinite(rgb), np.clip(rgb, 0, 1), 0.5)
            panel = np.array(Image.fromarray((rgb * 255).astype("uint8")).resize(
                (large, large), Image.NEAREST))
            edge = np.array(Image.fromarray(spot[cut]).resize((large, large), Image.NEAREST))
            ring = ndimage.binary_dilation(edge, iterations=3) & ~ndimage.binary_dilation(
                edge, iterations=2)
            panel[ring] = (255, 255, 255)
            label = f"{title} {np.datetime64(int(at[n]), 'D')}"
        picture = Image.fromarray(panel)
        ImageDraw.Draw(picture).text((4, 3), label, fill="white", stroke_width=2,
                                     stroke_fill="black")
        out.append(np.array(picture))
    return out


def sheets(names: list[str], per_sheet: int = 7) -> None:
    """Numbered in an order that says nothing. Which is which goes into a file that is not to be
    opened before all have been looked at."""
    names = names or [n for n, about in squares().items() if n[0] in "TN"
                      and (SHEETS / f"{n}.npz").exists()]
    all_ = [x for name in names for x in chosen(name)]
    order = np.random.default_rng([SEED, 1]).permutation(len(all_))
    loaded: dict[str, Place] = {}
    rows: list = [None] * len(all_)
    for number in sorted(range(len(all_)), key=lambda n: all_[order[n]]["square"]):
        x = all_[order[number]]
        if x["square"] not in loaded:
            loaded = {x["square"]: Place(x["square"])}
        row = np.concatenate(pictures(loaded[x["square"]], x["i"], x["spot"]), 1)
        strip = Image.new("RGB", (46, row.shape[0]))
        ImageDraw.Draw(strip).text((6, 95), str(number + 1), fill="yellow", font_size=20)
        rows[number] = np.concatenate([np.array(strip), row], 1)
    for n in range(0, len(rows), per_sheet):
        Image.fromarray(np.concatenate(rows[n:n + per_sheet])).save(
            SHEETS / f"sheet{n // per_sheet + 1:02d}.png")
    key = {str(n + 1): {k: all_[m][k] for k in ("square", "group", "place")}
           for n, m in enumerate(order)}
    (SHEETS / "key.json").write_text(json.dumps(key))
    print(f"{len(rows)} to look at on {math.ceil(len(rows) / per_sheet)} sheets in {SHEETS}")


# -- what came of it -------------------------------------------------------------------------------

def estimate(squares_: list[dict]) -> dict:
    """Over squares: how much was real of what is kept and of what is taken away. A square counts
    with all of its places, and the ones that were looked at stand for the others there."""
    total = {(g, k): 0.0 for g in ("kept", "taken") for k in ("real", "not")}
    for s in squares_:
        for g in ("kept", "taken"):
            some = s["seen"][g]
            if s[g] and some:
                total[g, "real"] += s[g] * sum(some) / len(some)
                total[g, "not"] += s[g] * (1 - sum(some) / len(some))
    real = total["kept", "real"] + total["taken", "real"]
    wrong = total["kept", "not"] + total["taken", "not"]
    return {"real_lost": total["taken", "real"] / real if real else math.nan,
            "wrong_gone": total["taken", "not"] / wrong if wrong else math.nan,
            "right_2.0": real / (real + wrong) if real + wrong else math.nan,
            "right_new": (total["kept", "real"] / (total["kept", "real"] + total["kept", "not"])
                          if total["kept", "real"] + total["kept", "not"] else math.nan)}


def counted(found: dict, key: dict, seen: dict) -> None:
    """What one reader's verdicts come to."""
    if missing := set(key) - set(seen):
        raise SystemExit(f"Not looked at yet: {len(missing)} of {len(key)}")
    per: dict[str, dict] = {}
    for name, f in found.items():
        if name[0] in "TN":
            late = [p["days_later"] for p in f["places"]]
            per[name] = {"kept": sum(d is not None for d in late),
                         "taken": sum(d is None for d in late), "years": f["years"],
                         "seen": {g: [] for g in LOOKS}, "unsure": 0}
    for number, x in key.items():
        what = seen[number]
        if what == "?":
            per[x["square"]]["unsure"] += 1
        else:
            per[x["square"]]["seen"][x["group"]].append(int(what))
    some = list(per.values())
    dice = np.random.default_rng([SEED, 2])
    again = [estimate([some[n] for n in dice.integers(len(some), size=len(some))])
             for _ in range(4000)]
    print(f"{len(some)} squares of forest, {sum(s['years'] for s in some):.1f} years on 10 km2")
    for g in LOOKS:
        looked = [v for s in some for v in s["seen"][g]]
        print(f"  {g}: {sum(s.get(g, 0) for s in some)} places, {len(looked)} looked at, "
              f"{sum(looked)} of them real")
    print(f"  could not be told: {sum(s['unsure'] for s in some)}")
    for k, v in estimate(some).items():
        low, high = np.nanpercentile([a[k] for a in again], (5, 95))
        print(f"  {k}: {v:.0%} (90 % interval {low:.0%} to {high:.0%})")


def result() -> None:
    found = json.loads((RESULTS / FOUND).read_text())
    known = json.loads((RESULTS / SEEN).read_text())
    key = known.get("key") or json.loads((SHEETS / "key.json").read_text())
    for reader, who in (("seen", "The first reader, who decides:"), ("second", "\nThe second:")):
        if reader in known:
            print(who)
            counted(found, key, known[reader])
    if "second" in known:
        both = [(known["seen"][n], known["second"][n]) for n in key]
        told = [(a, b) for a, b in both if "?" not in (a, b)]
        print(f"\nBoth could tell {len(told)} of {len(both)}, and agree on "
              f"{sum(a == b for a, b in told)}. Real for the first only: {told.count((1, 0))}, "
              f"for the second only: {told.count((0, 1))}.")
    for title in KINDS.values():
        names = [n for n in found if squares()[n]["kind"] == title[0]]
        print(f"\n{title[0]}: {len(names)} squares")
        for rule in found[names[0]]["rules"] if names else ():
            print(f"  {rule:24s}", V.summary([found[n]["rules"][rule] for n in names
                                              if found[n]["years"]]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    some = ap.add_subparsers(dest="what", required=True)
    some.add_parser("draw")
    for step in ("fetch", "try", "sheets"):
        some.add_parser(step).add_argument("names", nargs="*")
    some.add_parser("result")
    args = vars(ap.parse_args())
    {"draw": draw, "fetch": fetch, "try": attempt, "sheets": sheets, "result": result}[
        args.pop("what")](**args)
