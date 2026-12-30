"""Did a place in what looks like standing forest change after all? (README, section 1)

    python experiments/standing.py count SQUARE...
    python experiments/standing.py draw
    python experiments/standing.py result

``count`` follows Snitch and the published method through a square of forest.py. Every place that
they report in standing forest is judged twice: against the middle of the standing forest, and
against the greenest tenth of the forest that is left. ``draw`` draws places at random on which the
two disagree or agree, and some that "Vegetation loss" confirmed in standing forest (section 12).
Four photographs of each go on sheets, in mixed order and without a word on what it is. What
somebody saw on them goes into results/standing-seen.json, as "changed", "stands" or "unclear"
under the number of the place. ``result`` holds that against the key."""
from __future__ import annotations

import argparse
import json
import warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

import forest
from places import DATA, RESULTS, write_result
from snitch import adapters

warnings.filterwarnings("ignore")
FOLDER = DATA / "standing"
LEVELS = ("middle", "greenest")
#: How many are drawn, and how many of them at most from one square.
DRAWN = {"they disagree": (24, 4), "both say nothing": (8, 1), "both say changed": (8, 1)}
#: Where "Vegetation loss" confirmed most of what the photographs of forest.py call standing. K2 is
#: rubber that sheds its leaves, and C1 is the square on which the question came up.
LOST, EACH = ("G1", "P5", "V0"), 5
HALF, CHIP = 75, 230            # pixels of 10 m around the middle, and of a picture on the sheet


def window(mask: np.ndarray) -> tuple[list[int], np.ndarray]:
    """The middle of a place, and its outline within the 1.5 km around that."""
    row, column = (int(np.median(x)) for x in np.nonzero(mask))
    wide = np.pad(mask, HALF)
    return [row, column], wide[row:row + 2 * HALF, column:column + 2 * HALF]


def count(name: str) -> None:
    square, found, outlines = forest.Square(name), [], []
    behind = {level: square.fallen(level) for level in LEVELS}
    plain, total = forest.Square.changed, {}
    for method in ("code", "paper"):
        marks = [tuple(m.copy() for m in both)
                 for both in forest.follow(square, forest.rule(method))]
        for level in LEVELS:
            def changed(place, t, level=level, method=method):
                says = {}
                for which in LEVELS:
                    square.behind = behind[which]
                    says[which] = plain(square, place, t)
                if level == LEVELS[0]:
                    middle, outline = window(place)
                    found.append({"square": name, "method": method, "day": float(t),
                                  "at": middle, "ha": float(place.sum()) / 100, **says})
                    outlines.append(outline)
                return says[level]
            square.changed, follow = changed, forest.follow
            forest.follow = lambda *_, marks=marks: iter(marks)
            try:
                got = forest.judge(square, forest.rule(method))
            finally:
                forest.follow = follow
            total[f"{method}, {level}"] = got["false"]
    FOLDER.mkdir(parents=True, exist_ok=True)
    (FOLDER / f"{name}.json").write_text(json.dumps(found))
    np.savez_compressed(FOLDER / f"{name}.npz", outlines=np.array(outlines, bool))
    write_result("standing.json", name, {"km2_years": got["km2_years"], "false": total})
    print(name, json.dumps(total), flush=True)


def confirmed(name: str, rng) -> list[dict]:
    """Ground in standing forest that "Vegetation loss" 2.0 confirmed, one place for every hectare
    drawn at random."""
    import vegetation
    place, rule = vegetation.Place(name), vegetation.RULES["version 2.0"]
    limit = rule.threshold or rule.setting("threshold")
    in_a_row = np.zeros(place.shape, int)
    when = np.full(place.shape, np.nan)
    for i, score in rule.scores(place):
        seen = np.isfinite(score)
        marked = place.large(np.where(seen, score, -np.inf) >= limit,
                             rule.setting("min_mapping_unit_m2"))
        in_a_row = np.where(seen, np.where(marked, in_a_row + 1, 0), in_a_row)
        new = marked & (in_a_row >= rule.setting("consecutive_confirmations")) & np.isnan(when)
        when[new] = place.at[i]
    when[~place.trees] = np.nan
    spots, taken, out = np.argwhere(np.isfinite(when)), np.zeros(place.shape, bool), []
    for spot in rng.permutation(spots):
        if taken[tuple(spot)]:
            continue
        labels, _ = ndimage.label(when == when[tuple(spot)])
        patch = labels == labels[tuple(spot)]
        taken |= patch
        step = place.metres // 10
        middle, outline = window(patch.repeat(step, 0).repeat(step, 1))
        out.append({"square": name, "method": "Vegetation loss 2.0", "at": middle,
                    "day": float(when[tuple(spot)] - vegetation.day_of("2022-01-01")),
                    "ha": float(patch.sum()) * place.metres ** 2 / 1e4, "outline": outline})
        if len(out) == EACH:
            return out
    return out


def pictures(square: forest.Square, one: dict) -> list[float]:
    """The days of four photographs: a year before the place was least green, some weeks before,
    that day itself, and some months after."""
    row, column = one["at"]
    top, left = max(row - HALF, 0) // 2, max(column - HALF, 0) // 2
    part = square.green[:, top:(row + HALF) // 2, left:(column + HALF) // 2]
    inside = one["outline"][max(HALF - row, 0)::2, max(HALF - column, 0)::2]
    inside = inside[:part.shape[1], :part.shape[2]]
    part = part[:, :inside.shape[0], :inside.shape[1]]
    shown = np.isfinite(part).mean((1, 2))
    here = part[:, inside]
    level = np.where(np.isfinite(here).mean(1) >= 0.6, np.nanmean(here, 1), np.nan)
    at = square.seen_at

    def clearest(since: float, until: float):
        some = np.flatnonzero((at >= since) & (at <= until) & (shown > 0.3))
        return [float(at[some[np.argmax(shown[some])]])] if len(some) else []
    near = np.flatnonzero((at > one["day"] - 100) & (at < one["day"] + 200) & np.isfinite(level))
    if not len(near):
        return []
    low = float(at[near[np.argmin(level[near])]])
    return [*clearest(low - 445, low - 285), *clearest(low - 130, low - 15), low,
            *clearest(low + 30, low + 180)]


def chip(square: forest.Square, one: dict, day: float) -> Image.Image:
    """Shortwave infrared, near infrared and red as red, green and blue: forest is green, bare
    ground pink, what has just burnt dark red."""
    about = json.loads((RESULTS / "forest-squares.json").read_text())[one["square"]]
    lon, lat = about["centre"]
    high, wide = square.stands.shape
    lat += (high / 2 - one["at"][0]) * 10 / 111_320
    lon += (one["at"][1] - wide / 2) * 10 / (111_320 * np.cos(np.radians(lat)))
    area = forest.square_around(lon, lat, 2 * HALF / 100)
    archive, since = adapters.get_adapter("earthsearch"), forest.date_of(day)
    scenes = [s for s in archive.search(area, since - timedelta(days=1), since + timedelta(days=2),
                                        collection=adapters.COLLECTIONS["S2"], limit=20,
                                        max_cloud=100)]
    scene = min(adapters.acquisitions(scenes, area), key=lambda s: abs(s.at - since))
    data = adapters.load_scene(archive, scene, area, ["B11", "B08", "B04"], resolution=10)
    colours = np.stack([data["B11"] / 0.4, data["B08"] / 0.45, data["B04"] / 0.16], -1)
    out = Image.fromarray((np.clip(np.nan_to_num(colours), 0, 1) * 255).astype("uint8"))
    out = out.resize((CHIP, CHIP), Image.BICUBIC)
    line = np.array(Image.fromarray(one["outline"]).resize((CHIP, CHIP), 0))
    paint = np.array(out)
    paint[line & ~ndimage.binary_erosion(line)] = (255, 255, 0)
    out = Image.fromarray(paint)
    ImageDraw.Draw(out).text((4, 2), f"{since:%Y-%m-%d}", fill="white")
    return out


def draw() -> None:
    rng, chosen = np.random.default_rng(16), []
    known = []
    for path in sorted(FOLDER.glob("*.json")):
        if path.stem in ("key", "K2"):
            continue
        outlines = np.load(path.with_suffix(".npz"))["outlines"]
        known += [{**row, "outline": outline}
                  for row, outline in zip(json.loads(path.read_text()), outlines)]
    for group, (many, most) in DRAWN.items():
        want = {"they disagree": lambda r: r["middle"] != r["greenest"],
                "both say nothing": lambda r: not (r["middle"] or r["greenest"]),
                "both say changed": lambda r: r["middle"] and r["greenest"]}[group]
        some, each = [r for r in known if want(r)], Counter()
        for n in rng.permutation(len(some)):
            one = some[n]
            beside = any(one["square"] == c["square"]
                         and np.hypot(*np.subtract(one["at"], c["at"])) < 40 for c in chosen)
            if each[one["square"]] < most and sum(each.values()) < many and not beside:
                each[one["square"]] += 1
                chosen.append({**one, "group": group})
    for name in LOST:
        chosen += [{**one, "group": "Vegetation loss"} for one in confirmed(name, rng)]
    chosen = [chosen[n] for n in rng.permutation(len(chosen))]
    squares: dict[str, forest.Square] = {}

    def row(one: dict) -> Image.Image:
        square = squares[one["square"]]
        out = Image.new("RGB", (4 * CHIP, CHIP), "gray")
        for n, day in enumerate(pictures(square, one)[:4]):
            try:
                out.paste(chip(square, one, day), (n * CHIP, 0))
            except Exception as wrong:          # a file that cannot be read leaves a gap
                print("no picture:", one["square"], str(wrong)[:80])
        return out
    for one in chosen:
        if one["square"] not in squares:
            squares[one["square"]] = forest.Square(one["square"])
    with ThreadPoolExecutor(8) as pool:
        rows = list(pool.map(row, chosen))
    each = 10
    for first in range(0, len(rows), each):
        some = rows[first:first + each]
        sheet = Image.new("RGB", (8 * CHIP + 20, 5 * (CHIP + 16)), "black")
        for n, one in enumerate(some):
            x, y = (n // 5) * (4 * CHIP + 20), (n % 5) * (CHIP + 16)
            sheet.paste(one, (x, y + 14))
            ImageDraw.Draw(sheet).text((x + 2, y), f"place {first + n + 1}", fill="yellow")
        sheet.save(FOLDER / f"sheet{first // each + 1}.png")
    (FOLDER / "key.json").write_text(json.dumps(
        [{k: v for k, v in one.items() if k != "outline"} for one in chosen]))
    print(len(chosen), "places on", -(-len(rows) // each), "sheets in", FOLDER)


def result() -> None:
    key = json.loads((FOLDER / "key.json").read_text())
    seen = json.loads((RESULTS / "standing-seen.json").read_text())
    out: dict = {}
    for n, one in enumerate(key, 1):
        out.setdefault(one["group"], Counter())[seen[str(n)]] += 1
        if one["group"] in ("they disagree", "Vegetation loss"):
            out.setdefault(f"{one['group']}, {one['square']}", Counter())[seen[str(n)]] += 1
    write_result("standing.json", "seen", {
        "places": {str(n): {k: one[k] for k in ("group", "square", "method", "day", "at", "ha")}
                   for n, one in enumerate(key, 1)}, "counts": out})
    for group in out:
        print(group, dict(out[group]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("what", choices=("count", "draw", "result"))
    ap.add_argument("names", nargs="*")
    args = ap.parse_args()
    if args.what == "count":
        for each in args.names:
            count(each)
    else:
        {"draw": draw, "result": result}[args.what]()
