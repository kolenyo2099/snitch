"""Let Snitch watch a place through the past: its own worker, real radar images, only the clock is
moved. What it would have said, night by night.

    python experiments/replay.py NAME FROM DAYS [--tag TAG] [--every 2] [--code PATH]
                                 [--recipe ID] [--orbit N]

NAME is a place in data/ (fetch.py). Monitoring starts on FROM and goes on for DAYS. ``--code`` runs
another copy of Snitch, to compare versions, and ``--recipe`` another radar method than battle
damage. The others watch from one orbit: ``--orbit``, or the one with most images. Results are added
to results/replays.json under "TAG NAME"; ``--table TAG...`` prints them. Needs time-machine besides
the requirements:

    pip install time-machine"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import time
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

import places

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
ap.add_argument("name", nargs="?")
ap.add_argument("start", nargs="?")
ap.add_argument("days", nargs="?", type=int)
ap.add_argument("--tag", default="now")
ap.add_argument("--every", type=int, default=2, help="days between two checks")
ap.add_argument("--code", help="another copy of Snitch")
ap.add_argument("--recipe", default="battle_damage_radar")
ap.add_argument("--orbit", type=int)
ap.add_argument("--settings", default="{}", help="settings of the method, as JSON")
ap.add_argument("--keep", action="store_true", help="keep the installation it ran in")
ap.add_argument("--table", nargs="+", metavar="TAG")


def table(tags) -> None:
    known = json.loads((places.RESULTS / "replays.json").read_text())
    months = [""]
    for tag in tags:
        print(f"\n**{tag}**\n\n| Place | Judged, km² | Images | Events | Confirmed | a year per "
              "10 km² | Dates with a message | Ground ever confirmed | Marked at the end |\n"
              "|---|---|---|---|---|---|---|---|---|")
        for key, r in known.items():
            if key.split(" ", 1)[0] != tag:
                continue
            months = list(r["marked_by_month"].values())
            print(f"| {key.split(' ', 1)[1]} | {r['judged_km2']} | {r['scored']} | {r['events']} "
                  f"| {r['confirmed']} | {r['confirmed_a_year_per_10_km2']} | "
                  f"{r['dates_with_a_message']} | {r['ever_confirmed_percent']} % | "
                  f"{months[-1]} % |")


args = ap.parse_args()
if args.table:
    table(args.table)
    sys.exit()
if args.days is None:
    ap.error("NAME, FROM and DAYS are needed")
if args.code:
    sys.path.insert(0, args.code)

home = places.DATA / "replays" / "-".join(filter(None, (
    args.tag, args.name, args.orbit and str(args.orbit))))
shutil.rmtree(home, ignore_errors=True)
home.mkdir(parents=True)
os.environ.update(SNITCH_DATA_DIR=str(home), SNITCH_ENV_FILES="")
logging.disable(logging.CRITICAL)
warnings.filterwarnings("ignore")

import rasterio  # noqa: E402
import time_machine  # noqa: E402
from pyproj import Transformer  # noqa: E402

from snitch import adapters, artifacts, db, geo, landcover, photographs, worker  # noqa: E402
from snitch.detectors import REGISTRY as DETECTORS  # noqa: E402
from snitch.recipes import REGISTRY as RECIPES  # noqa: E402

place = places.Place.load(args.name, faults=True)      # to leave them out is up to Snitch
HEIGHT, WIDTH = place.stored["VV"].shape[1:]
recipe = RECIPES[args.recipe]
method = DETECTORS[recipe["detector"]].spec
#: What has to be left around the site: 100 m for battle damage, and two kilometres for forests
#: and floods, which take a file of 8 km. Versions before the forest radar knew nothing of that.
MARGIN = max(method.kernel_radius_px, getattr(method, "surroundings_px", 0)) + 8
to_degrees = Transformer.from_crs(place.crs, 4326, always_xy=True).transform
corner = place.transform * (MARGIN, MARGIN)
wide, high = WIDTH - 2 * MARGIN, HEIGHT - 2 * MARGIN
site = geo.clean({"type": "Polygon", "coordinates": [[
    list(to_degrees(corner[0] + a * 10, corner[1] - b * 10))
    for a, b in ((.5, .5), (wide - .5, .5), (wide - .5, high - .5), (.5, high - .5), (.5, .5))]]})


class Archive:
    """Answers as the real one would have on that day, from the stored file."""
    name = "planetary"

    def health(self):
        return {"adapter": self.name, "ok": True}

    def search(self, area, start, end, collection=None, limit=9999, max_cloud=100):
        if collection and "sentinel-1" not in collection:
            return []
        now = datetime.now(timezone.utc)
        return [self.scene(i) for i, at in enumerate(place.at)
                if start.date() <= at.date() <= end.date() and at <= now]

    def scene(self, i):
        (west, south), (east, north) = (to_degrees(corner[0] - 9e3, corner[1] - 3e4),
                                        to_degrees(corner[0] + 3e4, corner[1] + 9e3))
        return adapters.scene_ref({
            "id": place.ids[i], "collection": "sentinel-1-rtc", "assets": {}, "links": [],
            "geometry": {"type": "Polygon", "coordinates": [[
                [west, south], [east, south], [east, north], [west, north], [west, south]]]},
            "properties": {"datetime": place.at[i].isoformat(), "platform": "sentinel-1",
                           "sat:relative_orbit": int(place.orbit[i]),
                           "sat:orbit_state": "ascending"}}, self.name)

    def load(self, scene, area, bands, resolution, target_crs, buffer_px):
        transform, h, w = adapters.analysis_grid(area, target_crs, resolution, buffer_px)
        column, row = (round(v) for v in ~place.transform * (transform.c, transform.f))
        # What is asked for beyond the stored square is no data, as at the edge of a pass.
        i, out = place.ids.index(scene.item["id"]), {}
        top, left = max(row, 0), max(column, 0)
        bottom, right = min(row + h, HEIGHT), min(column + w, WIDTH)
        for band in bands:
            whole = np.full((h, w), np.nan, "float32")
            whole[top - row:bottom - row, left - column:right - column] = (
                place.power(band, i)[top:bottom, left:right])
            out[band] = whole
        return {**out, "_crs": target_crs, "_transform": transform, "_resolution_m": resolution}


archive = Archive()
adapters.first_healthy = lambda *a, **k: archive
adapters.get_adapter = lambda name: archive
photographs.queue = lambda *a, **k: None        # photographs are another matter
once, ask = {}, landcover.built_up
landcover.built_up = lambda *a: once.get(str(a)) or once.setdefault(str(a), ask(*a))

worker._load_handlers()
fighting = f"{place.change:%Y-%m-%d}"
orbit = None if method.every_orbit else (
    args.orbit or int(np.bincount(place.orbit).argmax()))
settings = {**recipe["defaults"], **json.loads(args.settings)}
if "war_start" in settings:
    settings["war_start"] = settings["war_start"] or fighting
day = places.moment(args.start)
last, began = day + timedelta(days=args.days), time.time()
con = db.connect()
con.execute("PRAGMA synchronous=OFF")
with time_machine.travel(day, tick=True):
    now = db.now()
    project = con.execute(
        "INSERT INTO project(uuid,name,aoi_geojson,aoi_area_km2,analysis_crs,recipe_id,"
        "recipe_version,params_json,s1_relative_orbit,s1_pass_direction,adapter_preference,"
        "schedule_cron,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,"
        "'[\"planetary\"]','23 3 * * *','active',?,?)",
        (db.new_uuid(), args.name, json.dumps(site), geo.area_km2(site), geo.utm_crs(site),
         recipe["id"], recipe["version"], json.dumps(settings), orbit, orbit and "ASCENDING",
         now, now)).lastrowid
    db.ensure_methodologies(con, project)
while day <= last:
    with time_machine.travel(day, tick=True):
        if not db.pending(con, "poll", project):
            db.enqueue(con, "poll", {"project_id": project, "scheduled": True}, project)
        while worker.run_one(con):
            pass
    day += timedelta(days=args.every)

watched = con.execute("SELECT * FROM project_methodology").fetchone()
if not watched["baseline_artifact_id"]:
    sys.exit(f"{args.name}: could not learn: {watched['baseline_error']}")
learned = con.execute("SELECT meta_json FROM artifact WHERE id=?",
                      (watched["baseline_artifact_id"],)).fetchone()
with rasterio.open(artifacts.local_path(con, watched["baseline_artifact_id"])) as f:
    bands, grid = json.loads(learned["meta_json"])["bands"], f.transform
    judged = geo.rasterise(site, place.crs, grid, f.shape)
    if "BUILT:coef0" in bands:
        judged &= f.read(bands.index("BUILT:coef0") + 1) > 0.5
hectares = judged.sum() / 100

runs = [r for r in con.execute("SELECT * FROM run ORDER BY sensed_at") if r["status"] == "ok"]
alerts = con.execute("SELECT * FROM alert ORDER BY sensed_at, id").fetchall()
confirmed = [a for a in alerts if a["confidence"] == "confirmed"]
# Small changes wait for a second image before anybody is told.
told = {a["sensed_at"] for a in alerts if a["confidence"] == "confirmed"
        or a["severity"] in ("medium", "high", "critical")}
ever, months = np.zeros(judged.shape, bool), {}
for a in confirmed:
    ever |= geo.rasterise(json.loads(a["geometry_geojson"]), place.crs, grid, judged.shape)
for r in runs:
    area = json.loads(r["summary_json"])["changed_area_m2"] / 1e4
    months.setdefault(r["sensed_at"][:7], []).append(100 * area / hectares)
events = len({a["incident_id"] for a in alerts})
sure = len({a["incident_id"] for a in confirmed})
result = {
    "version": method.version,
    "method": recipe["id"], **({"orbit": orbit} if orbit else {}),
    "watched": f"{args.start} for {args.days} days", "change": fighting,
    "judged_km2": round(hectares / 100, 1), "scored": len(runs), "events": events,
    "confirmed": sure,
    "confirmed_a_year_per_10_km2": round(sure / (args.days / 365) / (hectares / 1000), 1),
    "dates_with_a_message": f"{len(told)} of {len(runs)}",
    "ever_confirmed_percent": round(100 * float((ever & judged).sum() / judged.sum()), 1),
    "marked_by_month": {k: round(float(np.median(v)), 1) for k, v in months.items()},
    "failed_jobs": con.execute("SELECT COUNT(*) FROM job WHERE status='failed'").fetchone()[0]}
key = f"{args.tag} {args.name}" + (f" {orbit}" if orbit else "")
places.write_result("replays.json", key, result)
print(f"{key} in {time.time() - began:.0f} s:",
      json.dumps(result, ensure_ascii=False))
con.close()
if not args.keep:
    shutil.rmtree(Path(home))
