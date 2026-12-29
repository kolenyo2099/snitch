"""Read every radar image of a square from the Planetary Computer, without an account.

    python experiments/fetch.py NAME LON LAT CHANGE END [--km 4]

CHANGE is the day the fighting began (or any day, in a quiet town). Images are read from a year
before it until END, and stored in data/NAME.npz. A square of 4 km over 2.5 years is some 400
images, 60 MB and three minutes."""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import numpy as np

from places import BANDS, DATA, NOTHING, moment
from snitch import adapters, geo

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
ap.add_argument("name")
ap.add_argument("lon", type=float)
ap.add_argument("lat", type=float)
ap.add_argument("change")
ap.add_argument("end")
ap.add_argument("--km", type=float, default=4.0)
args = ap.parse_args()

h = args.km / 2 / 111.2
w = args.km / 2 / (111.32 * np.cos(np.radians(args.lat)))
west, east, south, north = args.lon - w, args.lon + w, args.lat - h, args.lat + h
area = {"type": "Polygon", "coordinates": [[[west, south], [east, south], [east, north],
                                            [west, north], [west, south]]]}
crs = geo.utm_crs(area)
archive = adapters.get_adapter("planetary")
found = archive.search(area, moment(args.change) - timedelta(days=372), moment(args.end),
                       collection=adapters.COLLECTIONS["S1"], limit=5000)
passes = adapters.acquisitions(found, area)
print(f"{args.name}: {len(passes)} passes by orbit",
      dict(Counter(s.relative_orbit for s in passes)), flush=True)


def read(scene):
    for attempt in range(4):
        try:
            data = adapters.load_scene(archive, scene, area, list(BANDS), resolution=10,
                                       target_crs=crs)
            break
        except Exception as e:  # noqa: BLE001 - the archive has bad moments
            trouble = e
            time.sleep(2 + 3 * attempt)
    else:
        print(f"  not read: {scene.scene_id}: {trouble!r}"[:200], flush=True)
        return None
    out = {}
    for band in BANDS:
        seen = np.isfinite(data[band]) & (data[band] > 0)
        out[band] = np.where(seen, np.round(1000 * np.log10(np.where(seen, data[band], 1))),
                             NOTHING).astype("int16")
    return scene, out, np.array(data["_transform"])[:6]


with ThreadPoolExecutor(6) as pool:
    got = [x for x in pool.map(read, passes) if x]
DATA.mkdir(exist_ok=True)
np.savez_compressed(
    DATA / f"{args.name}.npz", ids=[s.scene_id for s, *_ in got],
    at=[s.datetime for s, *_ in got], orbit=[s.relative_orbit for s, *_ in got],
    T=got[0][2], crs=str(crs), aoi=json.dumps(area), war=args.change,
    **{band: np.stack([x[band] for _, x, _ in got]) for band in BANDS})
print(f"{args.name}: {len(got)} images of {got[0][1]['VV'].shape} pixels")
