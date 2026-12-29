"""Is anything to be seen in photographs where radar marked a quiet town?

    python experiments/photographs.py REPLAY NAME BEFORE AFTER [--orbit N] [--clear FROM TO]

REPLAY is the TAG of a replay of the place NAME that was kept (replay.py --keep), with the orbit it
watched from if it was given one. BEFORE and AFTER are the days of two clear photographs, best from
the same season; ``--clear`` lists the clear ones between two days.

Every place with a confirmed alert is compared with 300 patches of the same shape, put down at
random, in the town if it lies there: did more change here than there? With two photographs from
before the replay the answer should be no. It is added to results/photographs.json, and a picture of
every place, once with the outline and then before and after, is written to
data/REPLAY-NAME-AFTER-*.png."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import numpy as np
import rasterio
from PIL import Image, ImageDraw
from rasterio.warp import Resampling, reproject
from scipy import ndimage

from places import DATA, Place, moment, write_result
from snitch import adapters, artifacts, geo, landcover

warnings.filterwarnings("ignore")
BANDS = ("B02", "B03", "B04", "B08", "B11")
#: No data, faulty, cloud or its shadow, in the classification that comes with a photograph.
HIDDEN = (0, 1, 3, 8, 9, 10)
#: So many patches of town to compare a place with, and so many tries to find them.
PATCHES, TRIES = 300, 4000

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
ap.add_argument("replay")
ap.add_argument("name")
ap.add_argument("before", nargs="?")
ap.add_argument("after", nargs="?")
ap.add_argument("--orbit", type=int)
ap.add_argument("--clear", nargs=2, metavar=("FROM", "TO"))
args = ap.parse_args()

place, archive = Place.load(args.name), adapters.get_adapter("earthsearch")
watched = args.name + (f"-{args.orbit}" if args.orbit else "")
folder = DATA / "replays" / f"{args.replay}-{watched}"
os.environ["SNITCH_DATA_DIR"] = str(folder)


def passes(since: str, until: str, max_cloud: int) -> list:
    return adapters.acquisitions(archive.search(
        place.area, moment(since), moment(until) + timedelta(days=1),
        collection=adapters.COLLECTIONS["S2"], limit=300, max_cloud=max_cloud), place.area)


def photograph(day: str) -> dict:
    scene = next(s for s in passes(day, day, 100) if s.datetime[:10] == day)
    return adapters.load_scene(archive, scene, place.area, [*BANDS, "SCL"], resolution=10,
                               target_crs=place.crs)


if args.clear:
    for s in passes(*args.clear, 12):
        print(s.datetime[:10], f"{s.item['properties'].get('eo:cloud_cover', 0):.0f} % cloud")
    raise SystemExit

with ThreadPoolExecutor(2) as pool:
    before, after = pool.map(photograph, (args.before, args.after))
transform, shape = before["_transform"], before["B04"].shape

con = sqlite3.connect(folder / "snitch.db")
con.row_factory = sqlite3.Row
learned = con.execute("SELECT artifact.id, meta_json FROM artifact JOIN project_methodology m ON"
                      " m.baseline_artifact_id=artifact.id").fetchone()
bands = json.loads(learned["meta_json"])["bands"]
if "BUILT:coef0" in bands:              # battle damage, which only judges what was built up
    town = np.zeros(shape, "float32")
    with rasterio.open(artifacts.local_path(con, learned["id"])) as src:
        reproject(rasterio.band(src, bands.index("BUILT:coef0") + 1), town,
                  dst_transform=transform, dst_crs=place.crs, resampling=Resampling.nearest)
    town = town > 0.5
else:
    town, _ = landcover.built_up(place.crs, transform, shape, moment(args.before).year)

# How much every spot has changed, in units of how much the town differs from itself anyway: the
# season, the light and the haze of the day are in both.
change = np.stack([ndimage.uniform_filter(np.nan_to_num(after[b] - before[b]), 3) for b in BANDS])
change -= np.median(change[:, town], axis=1)[:, None, None]
change /= 1.4826 * np.median(np.abs(change[:, town]), axis=1)[:, None, None]
change = np.sqrt((change ** 2).mean(axis=0))
change[np.isin(before["SCL"], HIDDEN) | np.isin(after["SCL"], HIDDEN)] = np.nan

chance = np.random.default_rng(0)


def like(ys, xs) -> list[float]:
    """The change in patches of the same shape, wherever they come to lie: in the town if the place
    is in the town, outside if it is outside."""
    out, same = [], town if town[ys, xs].mean() >= 0.5 else ~town
    for _ in range(TRIES):
        y = ys + chance.integers(-ys.min(), shape[0] - ys.max())
        x = xs + chance.integers(-xs.min(), shape[1] - xs.max())
        if same[y, x].mean() >= 0.8 and np.isfinite(change[y, x]).mean() > 0.8:
            out.append(float(np.nanmean(change[y, x])))
            if len(out) == PATCHES:
                break
    return out


def picture(photo: dict, window, outline=None) -> np.ndarray:
    rgb = np.clip(np.stack([photo[b][window] for b in ("B04", "B03", "B02")], -1) / 0.22, 0, 1)
    out = np.array(Image.fromarray((rgb ** 0.8 * 255).astype("uint8")).resize((360, 360)))
    if outline is not None:
        edge = Image.fromarray((outline[window] * 255).astype("uint8"))
        out[np.array(edge.resize((360, 360), Image.NEAREST)) > 0] = (255, 120, 0)
    return out


found, rows = [], []
for event in con.execute("SELECT incident_id id, MIN(sensed_at) first FROM alert GROUP BY 1 HAVING"
                         " SUM(confidence='confirmed') ORDER BY first").fetchall():
    ground = np.zeros(shape, bool)
    for a in con.execute("SELECT geometry_geojson FROM alert WHERE incident_id=? AND"
                         " confidence='confirmed'", (event["id"],)):
        ground |= geo.rasterise(json.loads(a[0]), place.crs, transform, shape)
    if not np.isfinite(change[ground]).any():
        continue
    ys, xs = np.nonzero(ground)
    here, others = float(np.nanmean(change[ground])), like(ys, xs)
    found.append({"first": event["first"][:10], "ha": round(float(ground.sum()) * 0.01, 2),
                  **({} if town[ground].mean() >= 0.5 else {"outside_the_town": True}),
                  "more_than_percent": round(100 * float(np.mean(np.array(others) < here)))})
    half = max(30, max(np.ptp(ys), np.ptp(xs)) // 2 + 8)
    window = np.s_[max(int(ys.mean()) - half, 0):int(ys.mean()) + half,
                   max(int(xs.mean()) - half, 0):int(xs.mean()) + half]
    outline = ground & ~ndimage.binary_erosion(ground)
    row = Image.fromarray(np.concatenate([picture(before, window, outline),
                                          picture(before, window), picture(after, window)], 1))
    ImageDraw.Draw(row).text((6, 6), "{first}  {ha} ha  more change than {more_than_percent} % "
                             "of like patches".format(**found[-1]), fill=(255, 255, 0))
    rows.append(np.array(row))
    print(found[-1], flush=True)

for n in range(0, len(rows), 5):
    Image.fromarray(np.concatenate(rows[n:n + 5])).save(
        DATA / f"{args.replay}-{watched}-{args.after}-{n // 5 + 1}.png")
shares = np.array([f["more_than_percent"] for f in found])
out = {"places": len(found), "more_than_80_percent": int((shares > 80).sum()),
       "more_than_95_percent": int((shares > 95).sum()), "each": found}
write_result("photographs.json", f"{args.replay} {watched} {args.before} {args.after}", out)
print(f"{len(found)} places. More change than 80 % of like patches: {out['more_than_80_percent']} "
      f"(by chance {0.2 * len(found):.0f}), than 95 %: {out['more_than_95_percent']} "
      f"(by chance {0.05 * len(found):.1f})")
