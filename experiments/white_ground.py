"""Is it a cloud, or has the ground turned white?

    python experiments/white_ground.py fetch NAME LON LAT FROM UNTIL [--km 3]
    python experiments/white_ground.py cloud NAME FROM UNTIL [--rules RULE ...]
    python experiments/white_ground.py hall NAME DAY [DAY ...] [--rules RULE ...]
    python experiments/white_ground.py table

Snitch takes something white for a cloud until an earlier image shows the same. Which images may be
asked? ``cloud`` goes through all of them from one day to another as Snitch does, in sites of 16 ha
and of 1 km2 side by side, each with a history of its own, once for every rule in RULES. It counts
how much cloud each rule lets through: ground shown on an image although it was white there, and as
usual on the clear days before and after. And it counts the sites that were not judged on five clear
days in a row. ``hall`` lays white ground over a part of each site from DAY on, below the real
clouds, and counts the clear images until it is seen. What the place looks like in clear weather is
learned from the two years before."""
from __future__ import annotations

import argparse
import json
import time
import warnings
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from places import DATA, NOTHING, RESULTS, moment, write_result
from snitch import adapters, clearsky, geo, masks

warnings.filterwarnings("ignore")
FOLDER = DATA / "white"
BANDS = ("B02", "B04", "B08", "B11")
#: What a white roof reflects.
HALL = {"B02": 0.35, "B04": 0.36, "B08": 0.40, "B11": 0.38}
#: An earlier image may be asked if it showed this share of the site, or if less than this many
#: percent of the whole tile were under cloud. The last LOOKS of them all are, or, with a third
#: number, the last LOOKS of the first kind and besides them so many of the second. The last of
#: these rules is the one in Snitch.
RULES = {"30 % of the site": (0.3, 0), "or below 10 % cloud": (0.3, 10),
         "or below 20 % cloud": (0.3, 20), "or below 40 % cloud": (0.3, 40),
         "or below 60 % cloud": (0.3, 60), "any image": (0, 0),
         "and 1 below 40 % cloud": (0.3, 40, 1), "and 3 below 40 % cloud": (0.3, 40, 3)}
#: So many of them, from the last so many days.
LOOKS, DAYS = 3, 60
SITES = (40, 100)


def fetch(name: str, lon: float, lat: float, since: str, until: str, km: float) -> None:
    h, w = km / 2 / 111.2, km / 2 / (111.32 * np.cos(np.radians(lat)))
    west, east, south, north = lon - w, lon + w, lat - h, lat + h
    area = {"type": "Polygon", "coordinates": [[[west, south], [east, south], [east, north],
                                                [west, north], [west, south]]]}
    archive, crs = adapters.get_adapter("earthsearch"), geo.utm_crs(area)
    found = adapters.acquisitions(archive.search(
        area, moment(since), moment(until), collection=adapters.COLLECTIONS["S2"], limit=3000,
        max_cloud=100), area)

    def read(scene):
        for attempt in range(4):
            try:
                return scene, adapters.load_scene(archive, scene, area, [*BANDS, "SCL"],
                                                  resolution=10, target_crs=crs)
            except Exception as wrong:          # a broken file must not cost the others
                trouble = wrong
                time.sleep(1 + 2 * attempt)
        print("left out:", scene.scene_id, str(trouble)[:80])
    with ThreadPoolExecutor(10) as pool:
        got = [x for x in pool.map(read, found) if x]

    def packed(a):
        return np.where(np.isfinite(a), np.nan_to_num(a) * 1e4, NOTHING).astype("int16")
    FOLDER.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        FOLDER / f"{name}.npz", when=[s.datetime for s, _ in got],
        cover=[s.cloud_cover for s, _ in got],
        sun=[[d["_solar_azimuth"], d["_solar_zenith"]] for _, d in got],
        SCL=np.stack([np.nan_to_num(d["SCL"]).astype("uint8") for _, d in got]),
        **{b: np.stack([packed(d[b]) for _, d in got]) for b in BANDS})
    print(name, len(got), "photographs of", got[0][1]["SCL"].shape, "pixels")


class Ground:
    """All photographs of a square, and what it looks like in clear weather."""

    def __init__(self, name: str, since: float):
        z = np.load(FOLDER / f"{name}.npz")
        self.at = np.array([day_of(w) for w in z["when"]])
        self.cover, self.sun = z["cover"].astype(float), z["sun"].astype(float)
        self.stored, self.classes = {b: z[b] for b in BANDS}, z["SCL"]
        self.shape, learn = self.classes.shape[1:], []
        for i in np.flatnonzero((self.at < since) & (self.at > since - 760) & (self.cover < 60)):
            image = self.image(i)
            cloud = masks.scl_shadow(image, {}) | masks.snow(image, {})
            if (cloud | masks.nodata(image, {})).mean() < 0.3:
                learn.append((self.at[i], {**{b: image[b] for b in BANDS},
                                           "hidden": cloud.astype("float32")}))
        self.sky, self.learned = clearsky.fit(learn), len(learn)

    def image(self, i: int, box=np.s_[:, :]) -> dict:
        out = {b: np.where(a[i][box] == NOTHING, np.nan, a[i][box] / 1e4).astype("float32")
               for b, a in self.stored.items()}
        return {**out, "SCL": self.classes[i][box].astype("float32"), "_resolution_m": 10.0,
                "_solar_azimuth": self.sun[i][0], "_solar_zenith": self.sun[i][1]}

    def between(self, since: float, until: float) -> np.ndarray:
        return np.flatnonzero((self.at >= since) & (self.at < until))

    def follow(self, box, images, rule: tuple, change=lambda i, image: image):
        """The images as Snitch goes through them: what is hidden on each, and how much was left."""
        sky = {"coef": {k: v[(slice(None), *box)] for k, v in self.sky["coef"].items()},
               "sigma": {k: v[box] for k, v in self.sky["sigma"].items()}}
        before = []
        for i in images:
            image, at = change(i, self.image(i, box)), self.at[i]
            looks = asked([x for x in reversed(before) if x[0] > at - DAYS], *rule)
            recorded = clearsky.planes({b: image[b] for b in BANDS})
            hidden, _, share = masks.apply_chain(
                image, ["scl_shadow", "clear_sky", "snow"], {}, lambda cloud: clearsky.obscured(
                    image, sky, at, cloud, self.cover[i], lambda: looks))
            before.append((at, share, self.cover[i], recorded))
            yield i, hidden, share

    def white(self, i: int) -> np.ndarray:
        """What has turned white as under a cloud."""
        image, usual = self.image(i), clearsky.normal(self.sky, self.at[i])
        limit = np.clip(3 * np.nan_to_num(usual["spread"]), clearsky.RISE, clearsky.RISE_MAX)
        rise, red = image["B02"] - usual["blue"], image["B04"] - usual["red"]
        return ((rise > limit) & (red < clearsky.REDDENING * rise)
                & (image["B11"] > clearsky.WATER_SWIR))


def day_of(text: str) -> float:
    return moment(text).timestamp() / 86400


def asked(before: list, share: float, cover: float, besides: int = 0) -> list:
    """Which of the images before, the last one first, are asked whether it looked like this."""
    showed = [x for x in before if x[1] >= share]
    if besides:
        fair = [x for x in before if x[1] < share and x[2] < cover]
        return [x[3] for x in showed[:LOOKS] + fair[:besides]]
    return [x[3] for x in before if x[1] >= share or x[2] < cover][:LOOKS]


def boxes(shape: tuple, size: int, every: int) -> list:
    return [np.s_[a:a + size, b:b + size] for a in range(0, shape[0] - size + 1, every)
            for b in range(0, shape[1] - size + 1, every)]


def cloud(name: str, since: str, until: str, rules: list[str]) -> None:
    ground = Ground(name, day_of(since))
    images = ground.between(day_of(since), day_of(until))
    white, clear = {i: ground.white(i) for i in images}, images[ground.cover[images] < 5]
    for size in SITES:
        for text, rule in ((text, RULES[text]) for text in rules):
            shown, judged, blind = {i: np.zeros(ground.shape, bool) for i in images}, [], []
            for box in boxes(ground.shape, size, size):
                row, rows = 0, [0]
                for i, hidden, share in ground.follow(box, images, rule):
                    shown[i][box] = ~hidden
                    judged.append((i in clear, share >= 0.7))
                    if i in clear:
                        row = 0 if share >= 0.7 else row + 1
                        rows.append(row)
                blind.append(max(rows))
            all_, gone, judged = 0, 0, np.array(judged)
            for i in images:
                around = [j for j in (clear[clear < i][-1:], clear[clear > i][:1])
                          if len(j) and abs(ground.at[j[0]] - ground.at[i]) < 40]
                seen = white[i] & shown[i]
                all_ += seen.sum()
                if len(around) == 2:
                    gone += (seen & ~white[around[0][0]] & ~white[around[1][0]]).sum()
            result = {"images": len(images), "learned_from": ground.learned,
                      "judged": round(float(judged[:, 1].mean()), 4),
                      "judged_on_clear_days": round(float(judged[judged[:, 0], 1].mean()), 4)
                      if len(clear) else None,
                      "sites": len(blind), "blind": sum(n >= 5 for n in blind),
                      "white_shown_ha": round(all_ / 100), "of_it_cloud_ha": round(gone / 100)}
            write_result("white_ground.json", f"cloud {name} {size * 10} m, {text}", result)
            print(f"{name} {size * 10:4d} m, {text:20s}", result, flush=True)


def hall(name: str, days: list[str], rules: list[str]) -> None:
    ground, counts = Ground(name, day_of(days[0]) - 60), defaultdict(list)
    for since in map(day_of, days):
        images = ground.between(since - 60, since + 200)
        really = {i: hidden for i, hidden, _ in ground.follow(
            np.s_[:, :], images, RULES["or below 10 % cloud"])}
        for size in SITES:
            for box in boxes(ground.shape, size, 120 if size == 40 else ground.shape[0] - size):
                clear = [i for i in images
                         if ground.at[i] >= since and (~really[i][box]).mean() > 0.95]
                for share in (0.7, 1.0):
                    for called, scl in (("bare ground", 5), ("cloud", 9)):
                        def built(i, image):
                            """White where the ground can be seen."""
                            if ground.at[i] >= since:
                                spot = ~really[i][box]
                                spot[int(size * share):] = False
                                noise = np.random.default_rng(i).normal(0, 0.006, spot.shape)
                                for b in BANDS:
                                    image[b] = np.where(spot, HALL[b] + noise, image[b])
                                image["SCL"] = np.where(spot, scl, image["SCL"])
                            return image
                        for text, rule in ((text, RULES[text]) for text in rules):
                            seen = {i for i, hidden, left in ground.follow(
                                box, images, rule, built)
                                if left >= 0.7 and (~hidden[:int(size * share)]).mean() >= 0.5}
                            first = next((i for i in clear if i in seen), None)
                            counts[f"{size * 10} m, {share:.0%} white, called {called}, {text}"
                                   ].append((first and clear.index(first) + 1, len(seen & {*clear}),
                                             len(clear), first and ground.at[first] - since))
    for key, all_ in counts.items():
        found = [x for x in all_ if x[0]]
        result = {"sites": len(all_), "never": len(all_) - len(found),
                  "first_clear_image": float(np.median([x[0] for x in found])) if found else None,
                  "days": round(float(np.median([x[3] for x in found]))) if found else None,
                  "of_clear_images": round(sum(x[1] for x in all_) / sum(x[2] for x in all_), 3)}
        write_result("white_ground.json", f"hall {name} {key}", result)
        print(name, key, result, flush=True)


def table() -> None:
    known = json.loads((RESULTS / "white_ground.json").read_text())
    print("Ground shown although it was white, and how much of that was cloud, ha")
    for text in RULES:
        print(f"  {text:20s}", *(f"{k.split()[1]} {v['white_shown_ha']} {v['of_it_cloud_ha']} |"
                                 for k, v in known.items()
                                 if k.startswith("cloud ") and k.endswith(f"400 m, {text}")))
    print("Sites that were not judged on five clear days in a row")
    for text in RULES:
        print(f"  {text:20s}", *(f"{k.split()[1]} {k.split()[2]} {v['blind']} of {v['sites']} |"
                                 for k, v in known.items()
                                 if k.startswith("cloud ") and k.endswith(f"m, {text}")))
    print("White ground over most of a site: never shown, day it was, of clear images in 100")
    for text in RULES:
        for name in sorted({k.split()[1] for k in known if k.startswith("hall ")}):
            some = [v for k, v in known.items()
                    if k.startswith(f"hall {name} ") and k.endswith(f", {text}")]
            print(f"  {text:20s} {name:12s} {sum(v['never'] for v in some):3d} of"
                  f" {sum(v['sites'] for v in some):3d}, median day"
                  f" {np.median([v['days'] or np.inf for v in some]):4.0f},"
                  f" {100 * np.mean([v['of_clear_images'] for v in some]):3.0f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    some = ap.add_subparsers(dest="what", required=True)
    one = some.add_parser("fetch")
    for text in ("name", "lon", "lat", "since", "until"):
        one.add_argument(text, type=float if text in ("lon", "lat") else str)
    one.add_argument("--km", type=float, default=3.0)
    one = some.add_parser("cloud")
    for text in ("name", "since", "until"):
        one.add_argument(text)
    one.add_argument("--rules", nargs="+", choices=RULES, default=list(RULES))
    one = some.add_parser("hall")
    one.add_argument("name")
    one.add_argument("days", nargs="+")
    one.add_argument("--rules", nargs="+", choices=RULES, default=list(RULES))
    some.add_parser("table")
    args = vars(ap.parse_args())
    {"fetch": fetch, "cloud": cloud, "hall": hall, "table": table}[args.pop("what")](**args)
