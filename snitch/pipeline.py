"""From a new image to a message (spec §6), plus the job handlers.

The order of a normal night: the scheduler queues a ``poll``; it asks the catalogue what
is new and queues one ``run`` per clear look at the site, oldest first; each run scores
one date, compares it with the events already open, and queues a ``notify`` when there is
something to tell. Nothing here sends a message or decides on its own that a site is fine:
a date that could not be seen, read or scored leaves a record saying so."""
from __future__ import annotations
import itertools
import json
import os
import traceback
from bisect import bisect
from collections import Counter, OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from statistics import median

import numpy as np

from . import (adapters, alerting, artifacts, baseline as bl, chips, clearsky, config,
               constellation, dating, db, explain, fetch, geo, landcover, masks, notify,
               photographs, pwtt, registration, scheduler, seasons, vlm, worker)
from .constellation import last_change, spans_event
from .detectors import REGISTRY as DETECTORS
from .log import log
from .recipes import REGISTRY as RECIPES, margin, needs_orbit
from .worker import handler

EPOCH = datetime(2015, 1, 1, tzinfo=timezone.utc)

#: Every check looks this far back. Images are published days late, and a neighbouring
#: tile can follow hours after the first; what was already scored is skipped.
LOOK_BACK = timedelta(days=30)
#: After a long outage, how much of the gap is worth catching up on.
CATCH_UP = timedelta(days=90)
#: How long to wait for the tile that covers the rest of the site, once the first one is listed.
#: Of 359 passes in autumn 2026 the last tile came up to 2.3 hours after the first at Earth Search,
#: and up to 8.6 at the Planetary Computer.
NEIGHBOUR_WAIT = timedelta(hours=10)
#: A site without enough clear images to learn from is asked about again this often.
BASELINE_RETRY = timedelta(days=7)
#: A radar satellite is back on the same orbit after twelve days. Before that nobody can say
#: that it does not come any more.
EVERY_ORBIT = timedelta(days=13)
#: Fewer radar images than this say too little about what is normal.
MIN_RADAR = 8
#: Sentinel-2 is never further out than this. A larger estimate is the correlation being
#: led astray by a real change, not a shifted image.
MAX_SHIFT_PX = 3.0


def _dt(iso: str) -> datetime:
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _days(iso: str) -> float:
    return (_dt(iso) - EPOCH).days


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _day_there(aoi: dict, day: str) -> datetime:
    """When a day began at this site, by the sun. Fighting starts on a date of the place where it
    is: in the far east that day begins when it is still the afternoon before in Greenwich, and
    images count by the time there."""
    from shapely.geometry import shape
    return _dt(day[:10]) - timedelta(hours=shape(aoi).centroid.x / 15)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def _ctx(con, project_id: int, methodology_id: int | None = None):
    """A project may carry several methodologies; every job addresses exactly one.
    Recipe, parameters and baseline all come from that methodology, never from the
    project row, so two methodologies cannot read each other's baseline."""
    p = con.execute("SELECT * FROM project WHERE id=?", (project_id,)).fetchone()
    m = db.methodology(con, project_id, methodology_id)
    recipe = RECIPES[m["recipe_id"]]
    return p, m, recipe, DETECTORS[recipe["detector"]], json.loads(m["params_json"]), \
        json.loads(p["aoi_geojson"])


def _of_sensor(sensor: str) -> str:
    """SQL condition on ``observation``: an image from this kind of satellite."""
    return f"collection {'LIKE' if sensor == 'S1' else 'NOT LIKE'} 'sentinel-1%'"


# --- sources ---------------------------------------------------------------

def _on_record(project, item: dict, source: str, scene_id: str | None = None,
               sensed_at: str | None = None):
    """(adapter, scene) to read an image once more that was found earlier."""
    scene = adapters.scene_ref(item, source, scene_id, sensed_at)
    if source in adapters.RETIRED:
        return adapters.elsewhere(scene, json.loads(project["aoi_geojson"]))
    return adapters.get_adapter(source), scene


def _search(con, project, recipe, start: datetime, end: datetime, **filters):
    """Ask the preferred source what it has, and the next one if it cannot answer.
    Returns (adapter, scenes)."""
    aoi, sensor = json.loads(project["aoi_geojson"]), recipe["sensor"]
    left, failed, scenes = json.loads(project["adapter_preference"]), {}, None
    while scenes is None:
        try:
            if not left:
                raise RuntimeError("no other source to ask")
            adapter = adapters.first_healthy(left, sensor)
        except Exception as e:  # noqa: BLE001
            why = "; ".join(f"{adapters.title(k)}: {v}" for k, v in failed.items()) or str(e)
            db.condition(con, "SOURCE_UNREACHABLE", "error",
                         f"No source of Sentinel-{sensor[1]} images could be reached "
                         f"({why}). Nothing new can be seen until one answers.",
                         project_id=project["id"], key=sensor)
            raise worker.Reported(f"no image source answered: {why}") from e
        try:
            scenes = adapter.search(aoi, start, end,
                                    collection=adapters.COLLECTIONS[sensor], **filters)
        except Exception as e:  # noqa: BLE001
            failed[adapter.name] = fetch.why(e)
            left = [n for n in left if n != adapter.name][:len(left) - 1]
            log.warning("source failed", extra={"extra": {"adapter": adapter.name,
                                                          "error": str(e)}})
    db.resolve(con, project["id"], "SOURCE_UNREACHABLE", key=sensor)
    failed |= {h["adapter"]: h.get("error", "no answer")
               for h in getattr(adapter, "skipped", [])}
    if failed:
        db.condition(con, "ADAPTER_FALLBACK", "warning",
                     f"{' and '.join(map(adapters.title, failed))} did not answer; "
                     f"{adapters.title(adapter.name)} is standing in.",
                     project_id=project["id"], key=sensor,
                     detail={"used": adapter.name, "errors": failed})
    else:
        db.resolve(con, project["id"], "ADAPTER_FALLBACK", key=sensor)
    return adapter, scenes


def _orbit_reason(project, recipe, scene, learned: set | None = None) -> str | None:
    """The same-orbit / same-pass rule of spec §4.3. Every path that admits a radar
    scene into a project — forward polling, baseline fitting, backtests — goes through
    this one predicate, because a scene admitted anywhere is a scene compared. ``learned``
    are the orbits of a method that knows several, each by itself."""
    if recipe["sensor"] != "S1":
        return None
    if learned is not None:
        return (None if scene.relative_orbit in learned else
                f"nothing was learned about relative orbit {scene.relative_orbit}")
    if scene.relative_orbit != project["s1_relative_orbit"]:
        return (f"relative orbit {scene.relative_orbit} differs from the project's "
                f"{project['s1_relative_orbit']}; radar backscatter is "
                "geometry-dependent and may not be mixed")
    if project["s1_pass_direction"] and (scene.pass_direction or "").upper() != \
            project["s1_pass_direction"].upper():
        return (f"pass direction {scene.pass_direction} differs from the project's "
                f"{project['s1_pass_direction']}")
    return None


def _looks(con, project, recipe, scenes, learned: set | None = None) \
        -> list[adapters.SceneRef]:
    """From catalogue entries to looks at the ground: radar images only from where they can
    be compared, one entry per overpass, oldest first."""
    return _by_known_name(con, project, recipe["sensor"], adapters.acquisitions(
        [s for s in scenes if _orbit_reason(project, recipe, s, learned) is None],
        json.loads(project["aoi_geojson"])))


def _by_known_name(con, project, sensor: str, looks: list[adapters.SceneRef]) \
        -> list[adapters.SceneRef]:
    """An overpass that this site has on record goes by that name and time, and so does one that
    waits to be scored. Every source has names of its own, and another tile can turn out the
    better one a day later. Under two names one image would count as two, and one of them would
    confirm the other."""
    known = [(r["sensed_at"], r["scene_id"]) for r in con.execute(
        f"SELECT sensed_at, scene_id FROM observation WHERE project_id=? AND"
        f" {_of_sensor(sensor)}", (project["id"],))]
    for w in _waiting(con, project["id"]):
        if (w["item"].get("collection") == adapters.COLLECTIONS["S1"]) == (sensor == "S1"):
            known.append((_taken(w), w["scene_id"]))
    known = sorted((_dt(at), at, name) for at, name in known)
    times, out = [k[0] for k in known], []
    for s in looks:
        i = bisect(times, s.at)
        near = [k for k in known[max(i - 1, 0):i + 1]
                if abs(k[0] - s.at) <= adapters.SAME_PASS]
        if near and all(k[2] != s.scene_id for k in near):
            _, at, name = min(near, key=lambda k: abs(k[0] - s.at))
            s = replace(s, scene_id=name, datetime=at)
        out.append(s)
    return out


def _waiting(con, project_id: int) -> list[dict]:
    """The images of a site that are still to be scored."""
    return [json.loads(j["payload_json"]) for j in con.execute(
        "SELECT payload_json FROM job WHERE project_id=? AND kind='run'"
        " AND status IN ('queued','leased')", (project_id,))]


def _taken(waiting: dict) -> str:
    return waiting.get("sensed_at") or waiting["item"]["properties"]["datetime"]


def _learned_orbits(con, det, baseline_id: int | None) -> set | None:
    """The orbits a method can judge, if it is one that need not keep to the site's own."""
    if not det.spec.every_orbit:
        return None
    return pwtt.orbits((bl.meta(con, baseline_id) or {"bands": ()})["bands"])


def _floor(recipe) -> float:
    return float(recipe.get("min_valid_fraction", 0.70))


def _covers(project, recipe, scene) -> bool:
    return geo.coverage(scene.footprints,
                        json.loads(project["aoi_geojson"])) >= _floor(recipe)


# --- ask and admit -------------------------------------------------------

@handler("poll")
def poll(con, job, payload):
    """One poll covers the whole project. A methodology_id in the payload narrows it
    to that one; otherwise every methodology gets its own discovery pass, because two
    methodologies may want different sensors and admit different scenes."""
    project = con.execute("SELECT * FROM project WHERE id=?",
                          (payload["project_id"],)).fetchone()
    if project is None or project["status"] in ("deleted", "paused") or (
            payload.get("scheduled") and project["status"] != "active"):
        return {"enqueued": 0, "skipped": project["status"] if project else "deleted"}
    db.drop_orphans(con, project["id"])
    _report_gap(con, project)
    wanted = payload.get("methodology_id")
    ids = [r["id"] for r in db.ensure_methodologies(con, project["id"])
           if wanted in (None, r["id"]) and r["status"] != db.OFF]
    total, failed = 0, []
    for methodology_id in ids:
        try:
            total += _poll_one(con, job, project["id"], methodology_id,
                               patient=bool(payload.get("scheduled")))
        except Exception as e:  # noqa: BLE001 - one method's trouble is not the others'
            failed.append(e)
        else:                   # it may have failed when it was checked alone
            db.resolve(con, project["id"], "RUN_FAILED",
                       key=db.work_key("poll", {"methodology_id": methodology_id}))
    if failed:                  # what is not on record yet comes first
        raise min(failed, key=lambda e: isinstance(e, worker.Reported))
    db.progress(con, job, 1, 1, f"{total} new image{'s' * (total != 1)} to look at"
                if total else "Nothing new since the last check")
    return {"enqueued": total}


def _report_gap(con, project) -> None:
    """Snitch does not make up for more than so much of an outage. What it leaves out must not
    look like a quiet time."""
    last = con.execute("SELECT MAX(updated_at) t FROM job WHERE kind='poll' AND project_id=? AND"
                       " status='done'", (project["id"],)).fetchone()["t"]
    since = _now() - CATCH_UP
    if last and _dt(last) < since:
        db.diagnostic(con, "NOT_WATCHED", "info",
                      f"Nobody looked at the images from {last[:10]} to {since:%Y-%m-%d}, because "
                      "Snitch was off or this site was paused. What changed in that time and is "
                      "still there shows on the next images. What came and went was missed.",
                      project_id=project["id"])


def _poll_one(con, job, project_id: int, methodology_id: int, patient: bool) -> int:
    p, m, recipe, det, params, aoi = _ctx(con, project_id, methodology_id)
    if det.spec.needs_baseline and not m["baseline_artifact_id"]:
        _request_baseline(con, p, m)
        return 0
    _learn_what_is_missing(con, p, m, det, params)
    end = _now()
    start = news = end - LOOK_BACK
    last = con.execute("SELECT MAX(sensed_at) t FROM run WHERE methodology_id=?"
                       " AND kind!='backtest' AND status!='failed'", (m["id"],)
                       ).fetchone()["t"]
    if last:
        start = news = min(start, max(_dt(last), end - CATCH_UP))
    # What new images are judged together with has to be there. It is not on a new site, nor
    # where the method has got a new version since, nor after an outage while it was read.
    reach = timedelta(days=det.spec.together_with_days)
    alone = bool(reach) and not bl.outdated(
        det.spec, bl.meta(con, m["baseline_artifact_id"]) or {}) and (
            not last or _judged_by_another_version(con, det, m["id"], news - reach)
            or _some_unread(con, det, m["id"], news - reach))
    if alone:
        start -= reach
    war = params.get("war_start") and _day_there(aoi, params["war_start"])
    if war:                         # what is older shows the town as it was before
        start = max(start, war)
    if start >= end:
        return 0
    learned = _learned_orbits(con, det, m["baseline_artifact_id"])
    db.progress(con, job, 0)
    # Every scene, however cloudy the whole tile: the cloud may be elsewhere, and a week
    # of cloud over the site is something to report, not something to filter out.
    adapter, scenes = _search(con, p, recipe, start, end, max_cloud=100)
    if war:                         # catalogues are asked for whole days
        scenes = [s for s in scenes if s.at >= war]
    looks = _looks(con, p, recipe, scenes, learned)
    # These are only there for the others to be judged together with.
    before = [s for s in looks if alone and _covers(p, recipe, s)
              and (s.at < news or _already_scored(con, m["id"], s))]
    looks = [s for s in looks if s.at >= news]
    _check_supply(con, p, recipe, [s for s in scenes if s.at >= news], looks, max(start, news),
                  learned)
    n = 0
    for kind, some in (("backtest", _not_yet(con, det, p["id"], m["id"], before, patient)),
                       ("forward", _admit(con, p, recipe, looks, m["id"], patient))):
        for s in some:
            db.enqueue(con, "run", {"project_id": p["id"], "methodology_id": m["id"],
                                    "scene_id": s.scene_id, "sensed_at": s.datetime,
                                    "adapter": adapter.name, "item": s.item,
                                    "kind": kind}, p["id"])
            n += 1
    _check_visibility(con, p, recipe, m["id"])
    _photographs_too(con, p, recipe, bool(n))       # their turn comes when these are scored
    return n


def _judged_by_another_version(con, det, methodology_id: int, since: datetime) -> bool:
    """Has monitoring judged an image since then that this version of the method has not?"""
    return con.execute(
        "SELECT 1 FROM run WHERE methodology_id=:m AND kind!='backtest' AND sensed_at>=:since"
        " AND status IN ('ok','skipped') AND scene_id NOT IN (SELECT scene_id FROM run WHERE"
        " methodology_id=:m AND detector_version=:version)",
        {"m": methodology_id, "since": _iso(since), "version": det.spec.version}
    ).fetchone() is not None


def _some_unread(con, det, methodology_id: int, since: datetime) -> bool:
    """Is there an image since then that could not be read, and that is still missing?"""
    return con.execute(
        "SELECT 1 FROM run WHERE methodology_id=:m AND detector_version=:version AND"
        " status='failed' AND sensed_at>=:since AND scene_id NOT IN (SELECT scene_id FROM run"
        " WHERE methodology_id=:m AND detector_version=:version AND status IN ('ok','skipped'))",
        {"m": methodology_id, "since": _iso(since), "version": det.spec.version}
    ).fetchone() is not None


def _not_yet(con, det, project_id: int, methodology_id: int, looks: list,
             patient: bool = False) -> list:
    """Those that this version of the method has no result for, and none on its way.
    ``patient`` as for new images."""
    had = {w["scene_id"] for w in _waiting(con, project_id)
           if w.get("methodology_id") == methodology_id}
    failures: dict[str, list[datetime]] = {}
    for r in con.execute("SELECT scene_id, status, finished_at FROM run WHERE methodology_id=?"
                         " AND detector_version=?", (methodology_id, det.spec.version)):
        if r["status"] == "failed":
            failures.setdefault(r["scene_id"], []).append(_dt(r["finished_at"]))
        else:
            had.add(r["scene_id"])
    return [s for s in looks if s.scene_id not in had
            and not (patient and _too_soon(failures.get(s.scene_id, [])))]


def _photographs_too(con, project, recipe, news: bool = False) -> None:
    """What radar finds is shown on photographs as well, and past images may say that it
    happened earlier than thought."""
    if recipe["sensor"] == "S1" and (news or photographs.wanted(con, project["id"])):
        photographs.queue(con, project["id"])


def _check_supply(con, project, recipe, scenes, looks, start, learned=None) -> None:
    """Is the satellite still coming by?"""
    sensor = recipe["sensor"]
    own = sensor if learned is None else recipe["id"]
    if not scenes:
        db.condition(con, "NO_ACQUISITION", "info",
                     f"The catalogue has no image of this site since {start.date()}.",
                     project_id=project["id"], key=sensor)
    elif not looks and _now() - start >= EVERY_ORBIT:
        orbits = sorted({s.relative_orbit for s in scenes if s.relative_orbit is not None})
        wanted = [project["s1_relative_orbit"]] if learned is None else sorted(learned)
        db.condition(con, "ORBIT_MISMATCH", "error",
                     f"No radar image on orbit {' or '.join(map(str, wanted))} since "
                     f"{start.date()}; the satellites now pass this site on "
                     f"{', '.join(map(str, orbits)) or 'other orbits'}. "
                     + ("This monitor only compares images from its own orbit, so it is seeing "
                        "nothing." if learned is None else
                        f"{recipe['display_name']} only knows the town from before as those "
                        "saw it, so it is seeing nothing."),
                     project_id=project["id"], key=own, detail={"orbits": orbits, **(
                         {} if learned is None else {"remedy": _LONGER_REFERENCE})})
    if scenes:
        db.resolve(con, project["id"], "NO_ACQUISITION", key=sensor)
    if looks:
        db.resolve(con, project["id"], "ORBIT_MISMATCH", key=own)


def _too_soon(failures: list[datetime]) -> bool:
    """Whether to leave an image that could not be scored alone for now. An archive can be
    down for a week, so no image is given up while the checks still reach back to it. But one
    that is broken for good is tried ever less often: after 1, 2, 3, 5, 8, 12 days."""
    return bool(failures) and \
        _now() - max(failures) < (max(failures) - min(failures)) / 2


def _admit(con, project, recipe, scenes, methodology_id: int, patient: bool = False):
    """The looks this methodology still has to score. ``patient`` leaves out those that have
    failed too often lately; somebody who asks for a check wants to see them tried.

    "Already done" is judged per methodology: a scene another methodology has scored
    must still be admitted here, or the second methodology would permanently miss
    everything the first one happened to run first. It is judged by time as well as by
    name, because the same overpass is often published again under a new one. A backtest
    does not count as done: it is a rehearsal on older reference years, and never
    alerts."""
    done: list[tuple[str, datetime]] = []
    failures: dict[str, list[datetime]] = {}
    for r in con.execute(
            "SELECT r.status, COALESCE(r.scene_id, o.scene_id) scene_id, r.finished_at,"
            " COALESCE(r.sensed_at, o.sensed_at) sensed_at FROM run r"
            " LEFT JOIN observation o ON o.id=r.target_observation_id"
            " WHERE r.methodology_id=? AND r.kind!='backtest'", (methodology_id,)):
        if r["status"] == "failed":
            failures.setdefault(r["scene_id"], []).append(_dt(r["finished_at"]))
        elif r["sensed_at"]:
            done.append((r["scene_id"], _dt(r["sensed_at"])))
    done += [(w["scene_id"], _dt(_taken(w))) for w in _waiting(con, project["id"])
             if w.get("methodology_id") == methodology_id]
    aoi, floor, out = json.loads(project["aoi_geojson"]), _floor(recipe), []
    for s in scenes:
        if patient and _too_soon(failures.get(s.scene_id, [])) or any(
                s.scene_id == name or abs(s.at - at) <= adapters.SAME_PASS
                for name, at in done):
            continue
        cover = geo.coverage(s.footprints, aoi)
        if cover < 0.99 and _now() - s.listed < NEIGHBOUR_WAIT:
            continue
        if cover < floor:
            _write_observation(con, project, s, valid_fraction=0.0, mask_summary={},
                               status="rejected", rejection_reason=(
                                   f"{_OFF_FRAME} {explain.percent(cover)} of the site. At "
                                   f"least {floor:.0%} are needed to score it."))
            continue
        out.append(s)
    return out


#: How the reason starts when an image ends inside the site. That is the satellite's track,
#: not the weather, so it never counts as being blind. The second is what older versions wrote.
_OFF_FRAME, _OFF_FRAME_OLD = "The image covers only", "AOI coverage"
_RANK = "CASE {}status WHEN 'usable' THEN 2 WHEN 'partial' THEN 1 ELSE 0 END"


def _write_observation(con, project, scene, valid_fraction, mask_summary, status,
                       rejection_reason=None, adapter_name=None, picture=None):
    """One row per image and project. A second look at the same image can only improve
    it: more of the site covered once the neighbouring tile is out, or seen by a method
    with fewer masks. Unless it turns out to show other ground."""
    row = con.execute(
        "INSERT INTO observation(project_id,scene_id,platform,collection,"
        "adapter,sensed_at,discovered_at,relative_orbit,pass_direction,valid_fraction,"
        "cloud_fraction,mask_summary_json,status,rejection_reason,source_uri,"
        "stac_item_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(project_id, scene_id) DO UPDATE SET"
        " valid_fraction=excluded.valid_fraction, status=excluded.status,"
        " mask_summary_json=excluded.mask_summary_json,"
        " rejection_reason=excluded.rejection_reason, adapter=excluded.adapter,"
        " source_uri=excluded.source_uri, stac_item_json=excluded.stac_item_json"
        " WHERE excluded.status='misplaced' OR"
        f" {_RANK.format('excluded.')}>{_RANK.format('observation.')}"
        f" OR ({_RANK.format('excluded.')}={_RANK.format('observation.')}"
        "      AND excluded.valid_fraction>observation.valid_fraction) RETURNING id",
        (project["id"], scene.scene_id, scene.platform, scene.collection,
         adapter_name or scene.adapter, scene.datetime, db.now(),
         scene.relative_orbit, scene.pass_direction, valid_fraction,
         scene.cloud_cover, json.dumps(mask_summary), status, rejection_reason,
         scene.source_uri, json.dumps(scene.item))).fetchone()
    obs_id = (row or con.execute(
        "SELECT id FROM observation WHERE project_id=? AND scene_id=?",
        (project["id"], scene.scene_id)).fetchone())["id"]
    con.execute(        # where it is to be found from now on
        "UPDATE observation SET adapter=?, source_uri=?, stac_item_json=? WHERE id=?"
        " AND adapter IN (SELECT value FROM json_each(?))",
        (adapter_name or scene.adapter, scene.source_uri, json.dumps(scene.item), obs_id,
         json.dumps(list(adapters.RETIRED))))
    if picture:
        con.execute("UPDATE observation SET picture_json=? WHERE id=?",
                    (json.dumps(picture), obs_id))
    return obs_id


# --- can the site be seen? ---------------------------------------------------

def _not_clouds(sensor: str) -> dict:
    """The usual advice for a site that cannot be seen is to add a method that uses radar."""
    return {"remedy": "Radar sees through clouds, so the weather is not the cause. Either no "
                      "satellite passed or the archive is behind: check the image sources "
                      "under Settings."} if sensor == "S1" else {}


def _days_between(con, project, sensor: str) -> int:
    """How often an image can be expected here. One satellite comes by on the same radar orbit
    every 12 days, two every 6, and what has come so far tells which it is."""
    if sensor == "S1":
        seen = [date.fromisoformat(r["day"]) for r in con.execute(
            "SELECT DISTINCT substr(sensed_at,1,10) day FROM observation WHERE project_id=?"
            f" AND {_of_sensor(sensor)} ORDER BY day DESC LIMIT 12", (project["id"],))]
        if len(seen) > 5:
            return round(median((later - day).days for later, day in zip(seen, seen[1:])))
    return geo.revisit_days(json.loads(project["aoi_geojson"]), sensor)


def _check_overdue(con, project, recipe):
    sensor = recipe["sensor"]
    last = con.execute("SELECT MAX(sensed_at) t FROM observation WHERE project_id=?"
                       f" AND status='usable' AND {_of_sensor(sensor)}",
                       (project["id"],)).fetchone()["t"]
    # A site that has never returned a usable scene is overdue too, counted from
    # activation — silence from day one is exactly the case worth shouting about.
    since = _dt(last or project["created_at"])
    every = _days_between(con, project, sensor)
    days = (_now() - since).days
    if days > max(15, min(3 * every, 30)):
        seen = (f"The last image that showed enough of this site is from "
                f"{since.day} {since:%B %Y}, {days} days ago" if last else
                f"No image has shown enough of this site in the {days} days since it was "
                "set up")
        away = con.execute("SELECT COUNT(*) n FROM observation WHERE project_id=? AND"
                           f" status='misplaced' AND sensed_at>? AND {_of_sensor(sensor)}",
                           (project["id"], last or "")).fetchone()["n"]
        why = {"remedy": f"{away} radar image{'s' * (away > 1)} since then show other ground "
                         "and were left out. The list of images says why."} if away else \
            _not_clouds(sensor)
        db.condition(con, "ACQUISITION_OVERDUE", "error",
                     f"{seen}. One is expected about every {every} days, so a change now "
                     "would go unnoticed.", project_id=project["id"], key=sensor,
                     detail={"last_usable": last, "days": days, **why})
    else:
        db.resolve(con, project["id"], "ACQUISITION_OVERDUE", key=sensor)


def _check_whole_forest(con, project, methodology_id: int, det) -> None:
    """What moves the whole forest is taken for the weather, so nothing is reported when most of
    it is felled at once. But no weather lasts like that."""
    low = []
    for r in con.execute(
            "SELECT sensed_at, MIN(json_extract(summary_json, '$.aux.scene_shift_db.vv'),"
            " json_extract(summary_json, '$.aux.scene_shift_db.vh')) db FROM run WHERE"
            f" methodology_id=? AND kind!='backtest' AND {db.judged_run()} AND {db.live_run()}"
            " ORDER BY sensed_at DESC", (methodology_id,)):
        if r["db"] is None or r["db"] >= -det.BELOW:
            break
        low.append(r)
    if len(low) < 3:
        db.resolve(con, project["id"], "WHOLE_FOREST", key=str(methodology_id))
        return
    db.condition(con, "WHOLE_FOREST", "warning",
                 f"On the last {len(low)} images, since {low[-1]['sensed_at'][:10]}, the forest as "
                 f"a whole returned at least {det.BELOW:.1f} dB less than usual. A drought or "
                 "frost does that for an image or two. If most of the trees have been felled at "
                 "once it looks the same, and no alert is raised.",
                 project_id=project["id"], key=str(methodology_id))


def _check_too_dark(con, project, methodology_id: int) -> None:
    """A flood over most of the land darkens everything, as frost and drought do. Little or nothing
    is marked then, and nobody would hear of it."""
    last = con.execute(
        "SELECT sensed_at, json_extract(summary_json, '$.aux.too_dark_to_tell') dark,"
        " json_extract(summary_json, '$.aux.darker_by_db') db FROM run WHERE methodology_id=?"
        f" AND kind!='backtest' AND {db.judged_run()} AND {db.live_run()}"
        " ORDER BY sensed_at DESC LIMIT 1", (methodology_id,)).fetchone()
    if not (last and last["dark"]):
        db.resolve(con, project["id"], "TOO_DARK_TO_TELL", key=str(methodology_id))
        return
    db.condition(con, "TOO_DARK_TO_TELL", "error",
                 f"On the radar image of {last['sensed_at'][:10]} the site and the land around it "
                 f"are darker than on any image that Snitch learned from: {last['db']:.1f} dB less "
                 "than usual came back. That is frost, a drought, or a flood over most of the "
                 "land. Radar cannot tell which.",
                 project_id=project["id"], key=str(methodology_id))


def _check_visibility(con, project, recipe, methodology_id):
    """Kept as open records that say since when, not as one warning per cloudy day."""
    # Images are looked at from the oldest to the newest. While more of them are to come, they
    # will answer this. Those of another method may be radar, and say nothing about this one.
    if con.execute("SELECT 1 FROM job WHERE kind='run' AND status='queued'"
                   " AND json_extract(payload_json, '$.methodology_id')=?",
                   (methodology_id,)).fetchone():
        return
    # However many images come in: if they all show cloud, nobody would notice a change.
    _check_overdue(con, project, recipe)
    sensor, blind = recipe["sensor"], []
    for r in con.execute(
            "SELECT status, sensed_at, valid_fraction FROM observation WHERE project_id=?"
            f" AND {_of_sensor(sensor)} AND status!='misplaced'"
            f" AND COALESCE(rejection_reason,'') NOT LIKE '{_OFF_FRAME}%'"
            f" AND COALESCE(rejection_reason,'') NOT LIKE '{_OFF_FRAME_OLD}%'"
            " ORDER BY sensed_at DESC", (project["id"],)):
        if r["status"] == "usable":
            break
        blind.append(r)
    if not blind:
        db.resolve(con, project["id"], "LOW_VALID_FRACTION", "PERSISTENT_OCCLUSION",
                   key=sensor)
        return
    floor = _floor(recipe)
    # One cloudy image is weather, not a fault. Several in a row is what follows.
    db.condition(con, "LOW_VALID_FRACTION", "info",
                 f"{explain.percent(blind[0]['valid_fraction']).capitalize()} of the ground was "
                 f"visible on {blind[0]['sensed_at'][:10]}; at least {floor:.0%} is needed to "
                 "score an image.", project_id=project["id"], key=sensor)
    if len(blind) >= 3:
        db.condition(con, "PERSISTENT_OCCLUSION", "warning",
                     f"None of the last {len(blind)} images, since "
                     f"{blind[-1]['sensed_at'][:10]}, showed enough of this site.",
                     project_id=project["id"], key=sensor, detail=_not_clouds(sensor))
    else:
        db.resolve(con, project["id"], "PERSISTENT_OCCLUSION", key=sensor)


# --- load, mask, gate ----------------------------------------------------

@dataclass
class Look:
    """One scene on the analysis grid. ``_mask`` fills in the second half, and blanks
    everything in ``data`` that could not be seen."""
    scene: adapters.SceneRef
    adapter: str
    data: dict
    shown: dict                 #: the bands a picture needs, as recorded, clouds and all
    invalid: np.ndarray | None = None
    masked: dict = field(default_factory=dict)  #: pixels each mask removed; None if it could not run
    valid_fraction: float = 0.0
    picture: dict | None = None     #: the whole site, if this image needs one stored
    moved: dict | None = None       #: how far a radar image lay from the others


def _load(project, recipe, adapter, scene, bands) -> dict:
    """Bands of one image on this site's grid. Whatever is to be laid over each other has to
    be read here, or it does not fit."""
    return adapters.load_scene(
        adapter, scene, json.loads(project["aoi_geojson"]), list(dict.fromkeys(bands)),
        resolution=recipe.get("resolution_m"), target_crs=project["analysis_crs"],
        buffer_px=margin(recipe, project))


def _read(project, recipe, adapter, scene) -> Look:
    """Read one scene. Touches no database, so several can run side by side."""
    data = _load(project, recipe, adapter, scene, recipe["bands"])
    return Look(scene, data.get("_source") or adapter.name, data,
                shown={b: data[b] for b in chips.display_bands(recipe) if b in data})


def _put_in_place(look: Look, usual: np.ndarray | None) -> None:
    """Lay a radar image on top of the others. Has to come before the masks, which know the
    ground and not the image."""
    shift = registration.put_in_place(look.data, usual)
    if shift is not None:
        look.moved = shift.summary()
        look.shown = {b: look.data[b] for b in look.shown}


def _usual_place(det, base, scene) -> np.ndarray | None:
    """What the images learned from show, for the next one to be laid on. The orbits of battle
    damage each have a place of their own."""
    if det.spec.id == "pwtt_damage":
        before = pwtt.unpacked(base, scene.relative_orbit)
        return None if before is None else before.usual()
    return base["coef"]["PLACE"][0] if "PLACE" in base["coef"] else None


def _mask(look: Look, recipe, params, aoi: dict, sky: dict | None = None,
          earlier=lambda: ()) -> None:
    """Decide what this date shows and blank the rest. ``sky`` is what the site looks like
    in clear weather, once that has been learned; ``earlier`` fetches the looks before."""
    def hide(cloud):
        return clearsky.obscured(look.data, sky, _days(look.scene.datetime), cloud,
                                 look.scene.cloud_cover, earlier)
    look.invalid, look.masked, look.valid_fraction = masks.apply_chain(
        look.data, recipe["mask_chain"], {**params, "_aoi": aoi}, hide if sky else None)
    for k, v in look.data.items():
        if not k.startswith("_"):
            look.data[k] = np.where(look.invalid, np.nan, v)


#: The last looks at each site as they were recorded, for the next one to be compared with. Only
#: a cache: after a restart they are read again.
_LOOKS: OrderedDict[tuple, dict] = OrderedDict()
LOOKS_BYTES = 256 << 20


def _name(project, scene_id: str, data: dict) -> tuple:
    """What a look goes by in there. Another method can read the same image on another grid."""
    shape = next(v.shape for k, v in data.items() if not k.startswith("_"))
    return project["uuid"], scene_id, *shape, *tuple(data["_transform"])[:6]


def _remember(name: tuple, parts: dict | None) -> None:
    if parts is None:
        return
    _LOOKS[name] = parts
    while len(_LOOKS) > 1 and sum(
            v.nbytes for look in _LOOKS.values() for v in look.values()) > LOOKS_BYTES:
        _LOOKS.popitem(last=False)


def _looks_before(con, project, scene, data: dict, read, which: str, *args) -> list[dict]:
    """The three images before this one, of those that match ``which``, that showed any of the
    site to speak of. Besides them the last three that showed less, though the day was fair:
    what looked like cloud there may be none. ``read`` gets one from the archive if it is not at
    hand any more."""
    out = []
    for r in con.execute(
            "SELECT scene_id, adapter, stac_item_json FROM (SELECT *, ROW_NUMBER() OVER"
            " (PARTITION BY valid_fraction>=0.3 ORDER BY sensed_at DESC) AS back"
            " FROM observation WHERE project_id=?"
            " AND (valid_fraction>=0.3 OR (cloud_fraction<? AND adapter IS NOT NULL))"
            f" AND sensed_at<? AND {which}) WHERE back<=3 ORDER BY sensed_at DESC",
            (project["id"], clearsky.FAIR_DAY, _iso(scene.at - adapters.SAME_PASS),
             *args)).fetchall():
        name = _name(project, r["scene_id"], data)
        if name not in _LOOKS:
            try:
                _remember(name, read(*_on_record(project, json.loads(r["stac_item_json"]),
                                                 r["adapter"], r["scene_id"])))
            except Exception as e:  # noqa: BLE001
                log.warning("earlier image could not be read", extra={"extra": {
                    "scene": r["scene_id"], "error": str(e)}})
                continue
        out.append(_LOOKS[name])
    return out


def _earlier_looks(con, project, recipe, look: Look) -> list[dict]:
    """The photographs that ``clearsky`` holds this one against."""
    bands = {part: next(b for b in clearsky.BANDS[part] if b in recipe["bands"])
             for part in ("blue", "red", "swir")}

    def read(adapter, scene):
        data = _load(project, recipe, adapter, scene, list(bands.values()))
        return {part: data[b] for part, b in bands.items()}
    return _looks_before(con, project, look.scene, look.data, read,
                         f"{_of_sensor('S2')} AND sensed_at>=?",
                         _iso(look.scene.at - timedelta(days=60)))


def _shows_other_ground(con, project, scene, data: dict, usual, read) -> str | None:
    """Why this radar image says nothing about the site, if it shows some other place. The
    fault that puts it there is known, or its picture gives it away."""
    known = constellation.fault(scene)
    if known:
        return known["description"]
    picture = registration.brightness(data)
    far = registration.displaced(picture, usual, lambda: [x["radar"] for x in _looks_before(
        con, project, scene, data, lambda *of: {"radar": registration.middle(
            registration.brightness(read(*of)))},
        f"{_of_sensor('S1')} AND relative_orbit=?", scene.relative_orbit)])
    if far is None:
        _remember(_name(project, scene.scene_id, data),
                  {"radar": registration.middle(picture)})
        return None
    return explain.other_ground(far * abs(data["_transform"].a))


def _still_there(con, project) -> None:
    """A look at the past takes hours at a large site, and those of other sites wait for it. So
    it ends if somebody deletes the site meanwhile."""
    if con.execute("SELECT status FROM project WHERE id=?",
                   (project["id"],)).fetchone()["status"] == "deleted":
        raise worker.NobodyAsks


def _images(con, job, project, recipe, adapter, scenes: list):
    """Read these one after the other: (scene, look, why it could not be read)."""
    for i, (s, look, error) in enumerate(_ahead(
            scenes, lambda s: _read(project, recipe, adapter, s), _readers(adapter))):
        _still_there(con, project)
        db.progress(con, job, i, len(scenes), f"Image of {s.datetime[:10]}")
        yield s, look, error


def _ahead(items, read, readers: int = 1):
    """Yield (item, result, error) in order, with the next few already being read. Nearly
    all the time of a long job is spent waiting for the network."""
    if readers <= 1:
        for item in items:
            try:
                result, error = read(item), None
            except Exception as e:  # noqa: BLE001
                result, error = None, e
            yield item, result, error
        return
    items = iter(items)
    pool, waiting = ThreadPoolExecutor(readers), deque()
    try:
        for item in itertools.islice(items, readers):
            waiting.append((item, pool.submit(read, item)))
        while waiting:
            item, future = waiting.popleft()
            for following in itertools.islice(items, 1):
                waiting.append((following, pool.submit(read, following)))
            try:
                result, error = future.result(), None
            except Exception as e:  # noqa: BLE001
                result, error = None, e
            yield item, result, error
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _readers(adapter) -> int:
    return getattr(adapter, "images_at_once", 1)


def _report_masks(con, project, recipe, look: Look, learned: dict) -> None:
    """What this source or this terrain takes away from the method, once per project.
    ``learned`` is what is on record about its baseline."""
    pid, day = project["id"], look.scene.datetime[:10]
    absent = {k for k, v in look.masked.items() if v is None}
    for name in recipe["mask_chain"]:
        if name in absent:
            db.condition(con, "MASK_UNAVAILABLE", "warning",
                         f"{masks.LABELS.get(name, name)} could not be applied on {day}. "
                         "Whatever it would have removed is still in the score.",
                         project_id=pid, key=name)
        else:
            db.resolve(con, pid, "MASK_UNAVAILABLE", key=name)
    key, left = recipe["id"], look.data.get("_scoreable_fraction", 1.0)
    year, war = learned.get("map_year"), learned.get("settings", {}).get("war_start")
    late = year and war and str(year) >= war[:4]
    if left >= 0.5 and not late:
        db.resolve(con, pid, "AREA_EXCLUDED", key=key)
    elif "trees" in recipe["mask_chain"]:       # nothing wrong with that, but good to know
        db.condition(con, "AREA_EXCLUDED", "info",
                     f"{recipe['display_name']} is only watched on {explain.percent(left)} of "
                     f"the site. By the map of land cover of {year} there were no trees on the "
                     "rest, or it is too steep.", project_id=pid, key=key, detail={
                         "remedy": "Nothing to do. The page of an image shows which ground "
                                   f"that is. {_NO_FOREST}"})
    elif "built_up" in recipe["mask_chain"]:
        db.condition(con, "AREA_EXCLUDED", "warning" if late else "info",
                     f"{recipe['display_name']} is only watched on {explain.percent(left)} of "
                     f"the site. By the map of land cover of {year} the rest was not built up."
                     + (" That is the oldest map there is, but the fighting had started by then. "
                        "What had been destroyed and cleared before is missing from it."
                        if late else ""), project_id=pid, key=key, detail={
                         "remedy": "Nothing to do. The page of an image shows which ground "
                                   "that is. “Site activity (radar)” watches ground of "
                                   "every kind."})
    else:
        db.condition(con, "AREA_EXCLUDED", "warning",
                     f"This method can only watch {explain.percent(left)} of the site: the "
                     "rest is too steep, too high above the river, or permanent water.",
                     project_id=pid, key=key)


# --- align ---------------------------------------------------------------

def _misregistration(reference: np.ndarray, target: np.ndarray) \
        -> tuple[np.ndarray, float, bool]:
    """Phase correlation against the baseline. Returns (shift_yx, magnitude, estimable).
    A featureless scene carries no alignment information; saying so is better than
    reporting a shift the data cannot support."""
    from skimage.registration import phase_cross_correlation
    a = np.nan_to_num(reference, nan=0.0).astype("float64")
    b = np.nan_to_num(target, nan=0.0).astype("float64")
    if a.shape != b.shape or min(a.shape) < 16:
        return np.zeros(2), 0.0, False
    a, b = a - a.mean(), b - b.mean()
    if a.std() < 1e-6 or b.std() < 1e-6:
        return np.zeros(2), 0.0, False
    # Unnormalised correlation yields a meaningful RMS error here. The library's
    # phase-only normalisation reports values near 1 even for translated noisy scenes.
    shift, error, _ = phase_cross_correlation(a, b, upsample_factor=4,
                                              normalization=None)
    if not np.isfinite(error) or error > 0.9:
        return np.zeros(2), 0.0, False          # no usable correlation peak
    return shift.astype("float64"), float(np.hypot(*shift)), True


def _coregister(data: dict, invalid: np.ndarray, shift_yx: np.ndarray):
    """Apply a sub-pixel target-to-reference correction to every loaded band.

    Continuous measurements use bilinear interpolation; categorical masks use nearest
    neighbour. Newly exposed edge pixels are invalid, so a correction cannot invent
    valid observations outside the source footprint.
    """
    from scipy.ndimage import shift as nd_shift
    for name, values in list(data.items()):
        if name.startswith("_") or not isinstance(values, np.ndarray) or values.ndim != 2:
            continue
        order = 0 if name in adapters.CATEGORICAL else 1
        data[name] = nd_shift(values.astype("float32"), shift_yx, order=order,
                              mode="constant", cval=np.nan, prefilter=False)
    corrected_invalid = nd_shift(invalid.astype("uint8"), shift_yx, order=0,
                                 mode="constant", cval=1, prefilter=False).astype(bool)
    for name, values in list(data.items()):
        if not name.startswith("_") and isinstance(values, np.ndarray) and values.ndim == 2:
            data[name] = np.where(corrected_invalid, np.nan, values)
    return corrected_invalid


def _likeness(a: np.ndarray, b: np.ndarray) -> float:
    both = np.isfinite(a) & np.isfinite(b)
    if both.sum() < 64:
        return 0.0
    x, y = a[both], b[both]
    return float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 and y.std() > 0 else 0.0


def _align(look: Look, det, base, params) -> dict | None:
    """Put a slightly shifted image back in place.

    The estimate alone is not trusted: a large real change pulls it off too. The image is
    only moved when moving it makes it more like the reference, and it is never thrown
    away — refusing to score a date is refusing to say what happened on it."""
    pair = getattr(det, "alignment_pair", None)
    if base is None or pair is None:
        return None
    reference, target = pair(look.data, base)
    shift_yx, shift, estimable = _misregistration(reference, target)
    if not estimable or shift <= float(params.get("max_misregistration_px", 0.5)) \
            or shift > MAX_SHIFT_PX:
        return None
    from scipy.ndimage import shift as nd_shift
    moved = nd_shift(target.astype("float32"), shift_yx, order=1, mode="constant",
                     cval=np.nan, prefilter=False)
    if _likeness(reference, moved) < _likeness(reference, target) + 0.01:
        return None
    found = {"applied": bool(params.get("auto_coregister", True)), "shift_px": shift,
             "shift_yx_px": shift_yx.tolist(), "edge_pixels_invalidated": 0}
    if found["applied"]:
        before = look.invalid
        look.invalid = _coregister(look.data, before, shift_yx)
        look.shown = {b: nd_shift(v.astype("float32"), shift_yx, order=1, mode="constant",
                                  cval=np.nan, prefilter=False)
                      for b, v in look.shown.items()}
        inside = look.data.get("_inside")
        if inside is not None:
            look.invalid |= ~inside
        lost = int((look.invalid & ~before).sum())
        seen = max(int((~before).sum()), 1)
        look.valid_fraction *= float((~look.invalid).sum()) / seen
        look.masked = {**look.masked, "coregistration_edges": lost}
        found["edge_pixels_invalidated"] = lost
    return found


def _saturation(data: dict, threshold: float = 0.05) -> tuple[float, list[str]]:
    """Return the largest clipped-pixel fraction among optical reflectance bands."""
    fractions = {}
    for name, values in data.items():
        if not name.startswith("B") or not isinstance(values, np.ndarray):
            continue
        finite = values[np.isfinite(values)]
        if finite.size:
            fractions[name] = float(((finite <= -0.0999) | (finite >= 0.9999)).mean())
    peak = max(fractions.values(), default=0.0)
    return peak, sorted(name for name, fraction in fractions.items()
                        if fraction >= threshold)


# --- what earlier dates showed ------------------------------------------------

def _nearby_scores(con, det, methodology_id: int, sensed_at: str, transform, shape,
                   limit: int = 5, later: bool = False, around: bool = False):
    """The dates before this one, or after it, nearest first: when, from which orbit, and the
    scores, where they were made on the same grid and mean the same as those of this version of
    the method. The same overpass under another name is not another date: a look at the past may
    have read it from a different source. ``around``: with those of the ground that was read but
    not judged, where a method keeps them."""
    import rasterio

    def read(path):
        with rasterio.open(path) as src:
            if src.shape == tuple(shape) and src.transform.almost_equals(transform, 1e-3):
                return src.read(1).astype("float32")
    side, order, edge = ((">", "ASC", adapters.SAME_PASS) if later else
                         ("<", "DESC", -adapters.SAME_PASS))
    last = None
    for r in con.execute(
            "WITH mine(detector_id, detector_version) AS (VALUES (?, ?))"
            " SELECT run.sensed_at, run.score_raster_id, o.relative_orbit,"
            " json_extract(run.summary_json, '$.aux.around_artifact_id') around FROM run JOIN mine"
            " LEFT JOIN observation o ON o.id=run.target_observation_id"
            f" WHERE run.methodology_id=? AND {db.comparable('run', 'mine')} AND"
            f" {db.judged_run()} AND run.score_raster_id IS NOT NULL AND run.sensed_at{side}?"
            f" AND {db.live_run(alike=True)} ORDER BY run.sensed_at {order} LIMIT ?",
            (det.spec.id, det.spec.version, methodology_id, _iso(_dt(sensed_at) + edge),
             limit)).fetchall():
        path = artifacts.local_path(con, r["score_raster_id"])
        if not path or not os.path.exists(path) or (
                last and abs(_dt(r["sensed_at"]) - last) <= adapters.SAME_PASS):
            continue
        score = read(path)
        if score is None:
            continue
        if around and r["around"]:
            rest = artifacts.local_path(con, r["around"])
            if rest and os.path.exists(rest):
                score = np.where(np.isfinite(score), score, read(rest))
        last = _dt(r["sensed_at"])
        yield r["sensed_at"], r["relative_orbit"], score


#: The settings that decide what to report. All others change the scores themselves.
RULES = ("threshold", "min_mapping_unit_m2", "consecutive_confirmations", "exit_ratio",
         "confirmation_probability")
#: How many pixels a rehearsal looks at before it leaves the oldest dates out. Somebody is
#: waiting for it: this takes about ten seconds.
REHEARSED_PX = 40e6


def rehearse(con, p, m, *versions: dict) -> dict:
    """What a method would have reported on the images it has scored so far, for each of
    these settings: the alert rules played over the stored scores. Only :data:`RULES` make a
    difference here. A look at past years counts too, which is what it is for."""
    import rasterio
    recipe = RECIPES[m["recipe_id"]]
    det = DETECTORS[recipe["detector"]]
    polarity, looks, grid = det.spec.score_polarity, [], None
    for r in con.execute(
            "WITH mine(detector_id, detector_version) AS (VALUES (?, ?))"
            " SELECT run.sensed_at, run.score_raster_id, run.summary_json, o.relative_orbit"
            " FROM run JOIN mine LEFT JOIN observation o ON o.id=run.target_observation_id"
            f" WHERE run.methodology_id=? AND {db.comparable('run', 'mine')} AND"
            f" {db.judged_run()} AND run.score_raster_id IS NOT NULL AND"
            f" {db.live_run(alike=True)} ORDER BY run.sensed_at DESC",
            (det.spec.id, det.spec.version, m["id"])):
        path = artifacts.local_path(con, r["score_raster_id"])
        if not path or not os.path.exists(path):
            continue
        with rasterio.open(path) as src:
            grid = grid or (src.shape, src.transform)
            if src.shape != grid[0] or not src.transform.almost_equals(grid[1], 1e-3):
                continue
            aux = json.loads(r["summary_json"] or "{}").get("aux", {})
            looks.append((r["sensed_at"], src.read(1).astype("float32"), aux,
                          r["relative_orbit"]))
        if (len(looks) + 1) * looks[0][1].size > REHEARSED_PX:
            break
    looks.reverse()
    out = {"images": [at for at, *_ in looks], "results": []}
    past = alerting.history(con, m["id"], "9999", det.spec)
    for params in versions:
        def dates():
            for at, score, aux, orbit in looks:
                threshold = float(aux.get("derived_threshold")
                                  or params.get("threshold", det.spec.default_threshold))
                yield at, {"power": alerting.strength(score, polarity),
                           "confirms": _own_rule(det, score, params, {}),
                           "side": orbit if det.spec.every_orbit else None,
                           **_bars(threshold, params, polarity, geo.pixel_area_m2(grid[1]))}
        found = alerting.rehearse(
            dates(), past, transform=grid and grid[1], polarity=polarity,
            needed=int(params.get("consecutive_confirmations", 1)),
            watched_m2=p["aoi_area_km2"] * 1e6, apart=alerting.apart(det.spec.id))
        out["results"].append({
            "events": len(found),
            "confirmed": sum(r.event.confidence == "confirmed" for r in found),
            "told": sorted({at for r in found for at in r.told})})
    return out


def _so_far(con, det, methodology_id: int, sensed_at: str, transform,
            wanted: np.ndarray) -> dict:
    """Where a sequential method had got to at each pixel it wants to go on with, and how many
    days ago. Ground hidden on the last date picks up from the date before that; one gap must
    not blank a pixel for ever. Ground around the site counts as well: what has been felled there
    must not pass for the weather."""
    probability = np.full(wanted.shape, np.nan, "float32")
    days, missing = np.zeros(wanted.shape, "float32"), wanted.copy()
    for at, _, earlier in _nearby_scores(con, det, methodology_id, sensed_at, transform,
                                         wanted.shape, around=True):
        found = missing & np.isfinite(earlier)
        probability[found] = earlier[found]
        days[found] = _days(sensed_at) - _days(at)
        missing &= ~found
        if not missing.any():
            break
    return {"_previous_probability": probability, "_previous_days": days}


def _echoes(con, det, methodology_id: int, scene, war: datetime, transform, shape) -> dict:
    """The images just before this one, as :func:`pwtt.lasting` wants them: by orbit, newest
    first, when each was taken and where its echo is stored. An orbit that has not come by for
    weeks says nothing about today."""
    import rasterio
    out = {}
    for r in con.execute(
            "SELECT run.sensed_at, o.relative_orbit,"
            " json_extract(run.summary_json, '$.aux.echo_artifact_id') echo FROM run"
            " JOIN observation o ON o.id=run.target_observation_id"
            " WHERE run.methodology_id=? AND run.detector_version=? AND echo IS NOT NULL AND"
            f" {db.judged_run()} AND {db.live_run(of_version=True)} AND"
            " run.sensed_at BETWEEN ? AND ? ORDER BY run.sensed_at DESC",
            (methodology_id, det.spec.version, *map(_iso, (
                max(scene.at - pwtt.RECENT, war), scene.at - adapters.SAME_PASS)))).fetchall():
        held = out.setdefault(r["relative_orbit"], [])
        room = pwtt.WINDOWS[-1] - (r["relative_orbit"] == scene.relative_orbit) - len(held)
        at, path = _dt(r["sensed_at"]), artifacts.local_path(con, r["echo"])
        if room <= 0 or not path or not os.path.exists(path) or (
                held and held[-1][0] - at <= adapters.SAME_PASS):
            continue
        with rasterio.open(path) as src:
            if src.shape == tuple(shape) and src.transform.almost_equals(transform, 1e-3):
                held.append((at, path))
    return {o: held for o, held in out.items() if held and (
        scene.at - held[0][0]).days <= alerting.LOST}


def _echo(path: str) -> dict:
    import rasterio
    with rasterio.open(path) as src:
        return pwtt.from_echo(src.read())


def _standing(looks, shape, orbits: set | None) -> np.ndarray:
    """Ground that had already changed the last time it was visible, or that had on the last
    image from any of the ``orbits``, if the method uses several. What crosses the threshold
    outside it is new on this date; that is the number to compare dates by."""
    standing, asked = np.zeros(shape, bool), {}
    for look in itertools.islice(looks, 5 * len(orbits or [None])):
        open_question = asked.setdefault(look.side, np.ones(shape, bool))
        standing |= open_question & look.faint
        open_question &= look.hidden
        if asked.keys() >= (orbits or set()) and not any(q.any() for q in asked.values()):
            break
    return standing


# --- baseline --------------------------------------------------------------

def _lacks_sky(recipe, meta: dict) -> bool:
    """Fitted before Snitch learned what a site looks like in clear weather."""
    return "clear_sky" in recipe["mask_chain"] and \
        not any(name.startswith(bl.SKY) for name in meta["bands"])


def _from_a_stand_in(project, recipe, meta: dict, look: Look) -> bool:
    """Learned while another source stood in for the usual one, or from one that is no longer
    asked. The same photographs differ a little from source to source."""
    usual = adapters.usable(json.loads(project["adapter_preference"]), recipe["sensor"])
    return meta.get("adapter") not in (None, look.adapter) and usual[:1] == [look.adapter]


def _fell_short(con, project, m, recipe, det, reason: str, detail: dict) -> None:
    """There is too little to learn from. Nothing is watched then, unless this was tried once
    more and the method still has what it learned before."""
    known = bl.meta(con, m["baseline_artifact_id"])
    goes_on = known is not None and not bl.outdated(det.spec, known)
    db.condition(con, "BASELINE_TOO_SHORT", "warning" if goes_on else "error",
                 f"{reason} {_GOES_ON}" if goes_on else reason, project_id=project["id"],
                 key=recipe["id"], detail=detail)


_GOES_ON = "Watching goes on with what was learned before."


def _request_baseline(con, project, m, before: str | None = None,
                      blocked: bool = True) -> bool:
    """Queue the learning step unless it is already under way, or was tried recently and
    there simply were not enough clear images. ``before`` keeps it to the period that an
    existing baseline was learned from. Unless ``blocked``, monitoring goes on meanwhile
    with the baseline there is."""
    if db.pending(con, "baseline", project["id"], methodology_id=m["id"]):
        return False
    if (m["baseline_error"] or not blocked) and _just_learned(m):
        return False
    payload = {"project_id": project["id"], "methodology_id": m["id"]}
    db.enqueue(con, "baseline", {**payload, **({"before": before} if before else {})},
               project["id"])
    return True


def _learn_what_is_missing(con, project, m, det, params) -> None:
    """Monitoring goes on with what was learned before until the new settings have been learned.
    If the archive was down just then, somebody has to come back to it, or the date they
    corrected would count for nothing for ever. That there simply are not enough images is an
    answer, though, and not asked again."""
    meta = bl.meta(con, m["baseline_artifact_id"]) or {}
    if meta.get("unread"):
        _request_baseline(con, project, m, blocked=False)
    if bl.outdated(det.spec, meta) or not _learned_otherwise(det, meta, params) or \
            db.pending(con, "reanalyse", project["id"], methodology_id=m["id"]):
        return
    last = con.execute("SELECT status FROM job WHERE kind='reanalyse' AND project_id=? AND"
                       " json_extract(payload_json,'$.methodology_id')=? ORDER BY id DESC"
                       " LIMIT 1", (project["id"], m["id"])).fetchone()
    if last and last["status"] == "failed":
        db.enqueue(con, "reanalyse", {"project_id": project["id"], "methodology_id": m["id"],
                                      "relearn": True}, project["id"])


def _just_learned(m) -> bool:
    """Or tried to, which is as good a reason not to read years of images again."""
    return bool(m["baseline_attempted_at"]) and \
        _now() - _dt(m["baseline_attempted_at"]) < BASELINE_RETRY


@handler("baseline")
def fit_baseline(con, job, payload):
    """Learn what this site normally looks like, for monitoring from now on. The month
    before activation is left out, so that whatever is happening there right now is
    compared with normal instead of becoming part of it."""
    p, m, recipe, det, params, aoi = _ctx(con, payload["project_id"],
                                          payload.get("methodology_id"))
    if p["status"] == "deleted" or m["status"] == db.OFF:
        return {"fitted": False, "skipped": "nobody asks any more"}
    out = {"fitted": True, "observations": 0}
    if det.spec.needs_baseline:
        end = _dt(payload["before"]) if payload.get("before") else _now() - LOOK_BACK
        out = _fit_baseline(con, job, p, m, recipe, det, params, end, live=True)
        wanted = json.loads(db.methodology(con, p["id"], m["id"])["params_json"])
        # Somebody may have changed them since: learning takes a while.
        changed = _shaping(det, wanted) != _shaping(det, params)
        if not out["fitted"] and (changed or out.get("moved")):
            db.enqueue(con, "baseline", {**payload, "before": None} if out.get("moved")
                       else payload, p["id"])
            return out
        _go_by(con, m["id"], out)
        if not out["fitted"]:
            db.progress(con, job, 1, 1, out["reason"])
            return out
        if changed and not db.pending(con, "reanalyse", p["id"], methodology_id=m["id"]):
            db.enqueue(con, "reanalyse", {"project_id": p["id"],
                                          "methodology_id": m["id"]}, p["id"])
    # Images may have been waiting for this.
    if con.execute("SELECT 1 FROM project WHERE id=? AND status='active'", (p["id"],)).fetchone():
        scheduler.check_now(con, p["id"])
    return out


def _go_by(con, methodology_id: int, out: dict) -> None:
    """From now on monitoring goes by what was learned, or says why there is nothing."""
    if out.get("moved"):
        return
    if out["fitted"]:
        con.execute(
            "UPDATE project_methodology SET baseline_artifact_id=?, baseline_start=?,"
            " baseline_end=?, baseline_error=NULL,"
            " baseline_attempted_at=?, updated_at=? WHERE id=?",
            (out["artifact_id"], *out["dates"], _iso(_now()), db.now(), methodology_id))
        _set_params(con, methodology_id, out["notes"])
    else:
        con.execute("UPDATE project_methodology SET baseline_error=?,"
                    " baseline_attempted_at=?, updated_at=? WHERE id=?",
                    (out["reason"], _iso(_now()), db.now(), methodology_id))


def _shaping(det, params: dict) -> dict:
    """The settings that shape what is learned, and not only what is made of it."""
    return {k: params.get(k, v.get("default")) for k, v in det.spec.param_schema.items()
            if v.get("refit")}


def _learned_otherwise(det, meta: dict, params: dict) -> bool:
    """Learned with other settings than these, or by an earlier version of the method."""
    wanted = _shaping(det, params)
    return bl.outdated(det.spec, meta) or (meta.get("settings") or wanted) != wanted


def _set_params(con, methodology_id: int, values: dict) -> None:
    """These, and nothing else: somebody may have changed other settings since they were
    read. Learning what is normal takes a while."""
    for name, value in values.items():
        con.execute("UPDATE project_methodology SET params_json=json_set(params_json, ?,"
                    " json(?)) WHERE id=?", (f"$.{name}", json.dumps(value), methodology_id))


_OTHER_ORBIT = ("If the radar satellite also passes on another orbit, choose that one in the "
                "settings of this site.")
_LONGER_REFERENCE = ("Choose a longer reference period in the settings of this site. There are "
                     "radar images from October 2014 on.")


def _fit_baseline(con, job, p, m, recipe, det, params, end: datetime, live: bool) -> dict:
    """Read the years before ``end`` and fit. Writes the artifact and returns ``fitted``,
    and either ``reason`` or what the caller must store. What falls short is a problem of
    the site only when monitoring goes by it (``live``): that there are no images from
    before 2017 is nothing to warn anybody about."""
    if det.spec.id == "pwtt_damage":
        return _learn_undamaged(con, job, p, m, recipe, det, params, live)
    out = _learn_normal(con, job, p, m, recipe, det, params, end, live)
    if needs_orbit(recipe) and con.execute(
            "SELECT s1_relative_orbit FROM project WHERE id=?", (p["id"],)
            ).fetchone()[0] != p["s1_relative_orbit"]:
        # It is the view from the old orbit, and every image from the new one would differ.
        return {"fitted": False, "moved": True, "observations": 0, "reason":
                "Another radar orbit was chosen for this site while it was learning."}
    return out


def _learn_normal(con, job, p, m, recipe, det, params, end: datetime, live: bool) -> dict:
    """What the site looks like in every season, by the images of its last years."""
    def no(reason: str, learned_from: int = 0, **detail: str) -> dict:
        if live:
            _fell_short(con, p, m, recipe, det, reason, detail)
        stack.close()
        return {"fitted": False, "observations": learned_from, "reason": reason}
    spec = recipe.get("baseline", {})
    years, need = spec.get("min_years", 2), spec.get("min_observations", 30)
    fewest = max(seasons.MIN_DATES, det.spec.min_baseline_observations // 4)
    knows_sky = "clear_sky" in recipe["mask_chain"]
    parts = [next((b for b in bands if b in recipe["bands"]), None)
             for bands in clearsky.BANDS.values()] + ["hidden"] if knows_sky else []
    stack = bl.Stack(dict.fromkeys([*det.spec.required_bands, *parts]),
                     packed=recipe["sensor"] == "S2")
    frame = registration.Frame() if recipe["sensor"] == "S1" else None
    looks_in: list[Look] = []           # what the stack holds, without its arrays
    last, adapter, trees, mapped = None, None, None, None
    unread, why_unread, found, matched = 0, None, 0, 0
    start = end - timedelta(days=365 * years + 30)
    windows = [(start, end)] + [
        # A cloudy place needs more years to show the same number of clear days.
        (start - timedelta(days=365 * (n + 1)), start - timedelta(days=365 * n, seconds=1))
        for n in range(2)]
    for since, until in windows:
        db.progress(con, job, 0, None, "Looking up which images exist…")
        used, scenes = _search(con, p, recipe, since, until, max_cloud=60)
        if adapter is not None and used.name != adapter.name:
            break                       # never one baseline from two sources
        adapter = used
        looks = [s for s in _looks(con, p, recipe, scenes)
                 if _covers(p, recipe, s) and not constellation.fault(s)]
        found, matched = found + len(scenes), matched + len(looks)
        for s, look, error in _images(con, job, p, recipe, adapter, looks):
            if error is not None:
                unread, why_unread = unread + 1, error
                log.warning("baseline scene skipped", extra={"extra": {
                    "scene": s.scene_id, "error": str(error)}})
                continue
            if "trees" in recipe["mask_chain"]:
                if trees is None:
                    grid = look.data["_crs"], look.data["_transform"], look.data["VV"].shape
                    try:
                        trees, mapped = landcover.trees(*grid, end.year - 1)
                    except LookupError as e:
                        return no(str(e), title="No map of forest", remedy=_NO_FOREST)
                look.data["_trees"] = trees
            if frame:
                if frame.shows_other_ground(look.data):
                    continue
                _put_in_place(look, frame.usual)
            recorded = dict(look.data)
            _mask(look, recipe, params, json.loads(p["aoi_geojson"]))
            if trees is not None and not look.data["_scoreable_fraction"]:
                return no(f"There is no forest at this site that could be watched. By the "
                          f"{landcover.SOURCE} there were no trees here in {mapped}, or only on "
                          "steep ground.", title="No forest at this site", remedy=_NO_FOREST)
            if look.valid_fraction < _floor(recipe):
                continue
            if frame:
                frame.add(recorded)
            stack.add(_days(s.datetime), _with_clouds(recorded, look) if knows_sky else
                      recorded if det.spec.surroundings_px else look.data)
            if last is None or s.datetime > last.scene.datetime:
                last = look
            looks_in.append(replace(look, invalid=None, shown={}, data={
                k: look.data.get(k) for k in ("_solar_azimuth", "_solar_zenith",
                                              "_resolution_m")}))
        if len(stack) >= need:
            break
    sky = None
    if knows_sky and len(stack) >= clearsky.MIN_DATES:
        db.progress(con, job, len(stack), len(stack),
                    "Working out what clear weather looks like here…")
        sky = _learn_sky(stack, looks_in, last)
    clear = [x for x in looks_in if x.valid_fraction >= _floor(recipe)]
    items = [x.scene for x in clear]
    obs_ids = [_write_observation(con, p, x.scene, x.valid_fraction, x.masked, "usable",
                                  adapter_name=adapter.name) for x in clear]
    if len(clear) < fewest and unread:
        # Trouble with the source, not with the weather: worth another try soon.
        stack.close()
        raise RuntimeError(f"{unread} images could not be read, which leaves too few to "
                           f"learn from: {why_unread}") from why_unread
    if len(clear) < fewest:
        kind = "clear images" if recipe["sensor"] == "S2" else "usable radar images"
        reason = (f"None of the {found} radar images from before {end.date()} was taken "
                  f"from this project's orbit, {p['s1_relative_orbit']}."
                  if recipe["sensor"] == "S1" and found and not matched else
                  f"Found {len(clear)} {kind} of this site from before {end.date()}; "
                  f"{recipe['display_name']} needs at least {fewest}, and works best with "
                  f"{need}.")
        return no(reason, len(clear),
                  **{"remedy": _OTHER_ORBIT} if recipe["sensor"] == "S1" else {})
    db.progress(con, job, len(stack), len(stack), "Working out what is normal in each season…")
    crs, transform = last.data["_crs"], last.data["_transform"]
    tells = det.reference(trees) if trees is not None else None
    whole = ({"_levels": det.levels(stack.sample(tells), params)} if hasattr(det, "levels")
             else {})
    fitted = bl.fit(lambda scenes: det.fit_baseline(scenes, {**params, **whole}), stack,
                    reach=det.spec.kernel_radius_px)
    fitted["sky"] = sky
    if trees is not None:
        fitted["coef"]["TREES"] = trees[None].astype("float32")
    if frame:
        fitted["coef"]["PLACE"] = frame.usual[None]
    fitted_on = len(clear)
    clearest = max(range(len(looks_in)), key=lambda i: (
        round(looks_in[i].valid_fraction, 1), looks_in[i].scene.datetime))
    stretch = chips.stretch_from(stack.scene(clearest), chips.display_bands(recipe))
    stack.close()
    dates = (min(s.datetime for s in items), max(s.datetime for s in items))
    if det.spec.id == "builtup_dual":
        ids, without = _add_radar_baseline(con, p, recipe, det, fitted, _dt(dates[0]), end,
                                           last)
        obs_ids += ids
        if live:
            _report_radar(con, p, recipe, without)
    artifact_id = bl.save(con, fitted, crs, transform, obs_ids, dates, det.spec.id,
                          det.spec.version, adapter=adapter.name,
                          settings=_shaping(det, params), learned_from=fitted_on,
                          map_year=mapped)
    notes = {"_stretch": stretch}
    if live:
        _report_learned(con, p, recipe, fitted_on, need, dates)
    return {"fitted": True, "observations": fitted_on, "artifact_id": artifact_id,
            "dates": dates, "notes": notes}


def _learn_undamaged(con, job, p, m, recipe, det, params, live: bool) -> dict:
    """What a town looked like before the fighting, seen from every orbit by itself. The start
    of the fighting settles which images show that. There is nothing to choose, and nothing to
    learn from later ones."""
    aoi, floor = json.loads(p["aoi_geojson"]), _floor(recipe)
    war = _day_there(aoi, params["war_start"])
    since = pwtt.minus_months(war, float(params["pre_interval"]))
    fewest = int(params["min_scenes_per_orbit"])

    def no(reason: str, remedy: str | None = None) -> dict:
        if live:
            _fell_short(con, p, m, recipe, det, reason, {"remedy": remedy} if remedy else {})
        return {"fitted": False, "observations": 0, "reason": reason}
    db.progress(con, job, 0, None, "Looking up which images exist…")
    adapter, scenes = _search(con, p, recipe, since, war)
    passes = [s for s in _by_known_name(con, p, "S1", adapters.acquisitions(scenes, aoi))
              if since <= s.at < war and s.relative_orbit is not None
              and adapters.carries(s, recipe["bands"]) and not constellation.fault(s)]
    looks = [s for s in passes if _covers(p, recipe, s)]
    per_orbit = Counter(s.relative_orbit for s in looks)
    enough = [s for s in looks if per_orbit[s.relative_orbit] >= fewest]
    before: dict[int, pwtt.Before] = {}
    lately: dict[int, deque] = {}
    used, built, last, unread, why_unread = [], None, None, Counter(), None
    for s, look, error in _images(con, job, p, recipe, adapter, enough):
        if error is not None:
            unread[s.relative_orbit] += 1
            why_unread = error
            log.warning("baseline scene skipped", extra={"extra": {
                "scene": s.scene_id, "error": str(error)}})
            continue
        if built is None:
            grid = look.data["_crs"], look.data["_transform"], look.data["VV"].shape
            try:
                # The year as it was given: in the east, January begins in December UTC.
                built, mapped = landcover.built_up(*grid, int(params["war_start"][:4]) - 1)
            except LookupError as e:
                return no(str(e), _NOT_BUILT_UP)
        look.data["_built"], look.data["_unknown"] = built, np.zeros_like(built)
        so_far = before.setdefault(s.relative_orbit, pwtt.Before())
        newest = lately.setdefault(s.relative_orbit, deque(maxlen=registration.BEFORE))
        usual, picture = (so_far.usual() if so_far.images else None,
                          registration.brightness(look.data))
        if registration.displaced(picture, usual, lambda: newest) is not None:
            continue
        _put_in_place(look, usual)
        _mask(look, recipe, params, aoi)
        if not look.data["_scoreable_fraction"]:
            return no(f"No ground of this site was built up in {mapped}, by the "
                      f"{landcover.SOURCE}. {recipe['display_name']} only judges places that "
                      "were.", _NOT_BUILT_UP)
        if look.valid_fraction < floor:
            continue
        newest.append(registration.middle(picture))
        so_far.add({b: pwtt.without_speckle(look.shown[b]) for b in pwtt.BANDS})
        used.append((s, look.valid_fraction, look.masked))
        last = look
    if built is not None:
        judged = built & (last.data["_inside"] if last and last.data["_inside"] is not None
                          else True)
    # An orbit that knows less of the site than an image has to show would only bring images
    # that cannot be scored.
    known = {o: b for o, b in before.items() if b.images >= fewest
             and (b.n >= fewest)[judged].mean() >= floor}
    used = [x for x in used if x[0].relative_orbit in known]
    # Those that would be known if everything could be read.
    missing = {o: n for o, n in unread.items() if o not in known
               and n + (before[o].images if o in before else 0) >= fewest}
    have = bl.meta(con, m["baseline_artifact_id"] if live else None)
    had = (set() if not have or _learned_otherwise(det, have, params)
           else pwtt.orbits(have["bands"]))
    if had & missing.keys():        # this was to add an orbit, not to lose one
        return {"fitted": True, "observations": 0, "artifact_id": m["baseline_artifact_id"],
                "dates": (m["baseline_start"], m["baseline_end"]), "notes": {}}
    again = job is not None and job["attempts"] < job["max_attempts"]
    if missing and (not known or again and not had):
        raise RuntimeError(f"{sum(missing.values())} images could not be read, which leaves too "
                           f"few to learn from: {why_unread}") from why_unread
    if not known:
        day = params["war_start"]
        ends = f"From {since.date()} until the start of the fighting on {day}"
        if any(n >= fewest for n in Counter(s.relative_orbit for s in passes).values()):
            return no(f"{ends} radar images of this site were taken, but too few of them show at "
                      f"least {floor:.0%} of it.", _TRACK_ENDS)
        most = max(per_orbit.values(), default=0)
        return no(f"{ends} there "
                  + (f"are at most {most} radar images of this site from the same orbit. "
                     if most else "is no radar image of this site. ")
                  + f"{recipe['display_name']} needs at least {fewest}.", _LONGER_REFERENCE)
    ids = [_write_observation(con, p, s, share, masked, "usable", adapter_name=adapter.name)
           for s, share, masked in used]
    dates = min(s.datetime for s, *_ in used), max(s.datetime for s, *_ in used)
    artifact_id = bl.save(con, pwtt.packed(known, built, fewest), *grid[:2], ids, dates,
                          det.spec.id, det.spec.version, adapter=adapter.name,
                          settings=_shaping(det, params), map_year=mapped,
                          unread=missing or None)
    if live:
        _report_orbits(con, p, recipe, sorted(known), missing)
    return {"fitted": True, "observations": len(used), "artifact_id": artifact_id,
            "dates": dates, "notes": {"_stretch": chips.stretch_from(
                last.shown, chips.display_bands(recipe))}}


_NOT_BUILT_UP = "“Site activity (radar)” watches ground of every kind."
_NO_FOREST = ("The map takes some plantations and dry woods for fields or grassland. “Vegetation "
              "loss” watches those too, and “Site activity (radar)” any ground.")
_TRACK_ENDS = ("The satellite's track ends inside this site. Draw a smaller one, or split it into "
               "several sites.")


def _report_orbits(con, project, recipe, known: list[int], missing: dict[int, int]) -> None:
    if not missing:
        db.resolve(con, project["id"], "BASELINE_TOO_SHORT", key=recipe["id"])
        return
    orbits, name = " and ".join(map(str, sorted(missing))), recipe["display_name"]
    db.condition(con, "BASELINE_TOO_SHORT", "warning",
                 f"{sum(missing.values())} radar images from before the fighting could not be "
                 f"read. So {name} does not know yet how this site looked from orbit {orbits}, "
                 f"and only goes by orbit {' and '.join(map(str, known))}: it notices new damage "
                 "later than it could, and misses what only shows from the other side.",
                 project_id=project["id"], key=recipe["id"], detail={
                     "remedy": "Nothing to do. Snitch tries again once a week. To try now, let "
                               "it learn again in the settings of this site."})


def _report_learned(con, project, recipe, n: int, need: int, dates: tuple) -> None:
    """How sure one can be of what was learned."""
    pid, key = project["id"], recipe["id"]
    if n < need:
        db.condition(con, "BASELINE_TOO_SHORT", "warning",
                     f"{recipe['display_name']} learned from {n} clear images, fewer than "
                     f"the {need} it works best with. Its scores are less certain.",
                     project_id=pid, key=key, detail={
                         "remedy": "Nothing to do. Once there are more, it can learn again: "
                                   "see the settings of this site."})
    else:
        db.resolve(con, pid, "BASELINE_TOO_SHORT", key=key)
    crossed = spans_event(*dates, recipe["sensor"])
    if crossed:
        day, title = last_change(crossed, dates[1])
        db.condition(con, "BASELINE_SPANS_CONSTELLATION_EVENT", "warning",
                     f"The images {recipe['display_name']} learned from were taken before and "
                     f"after changes to the satellites, the last on {day}: {title}.",
                     project_id=pid, key=key, detail={
                         "events": crossed,
                         "remedy": f"Learn again after {_dt(day) + timedelta(days=366):%Y-%m-%d}, "
                                   "when a full year of images from the new satellites exists."})
    else:
        db.resolve(con, pid, "BASELINE_SPANS_CONSTELLATION_EVENT", key=key)


def _with_clouds(recorded: dict, look: Look) -> dict:
    """What goes into the stack while clouds are still in question: everything as recorded,
    except ground that is out for another reason, and the classifiers' opinion beside it."""
    layers = look.data["_mask_components"]
    hidden = np.zeros(look.invalid.shape, bool)
    for name in masks.CLASSIFIERS:
        if name in layers:
            hidden |= layers[name]
    out = look.invalid & ~hidden
    return {**{k: np.where(out, np.nan, v) for k, v in recorded.items()
               if not k.startswith("_")}, "hidden": hidden.astype("float32")}


def _learn_sky(stack, looks: list[Look], last: Look) -> dict:
    """Fit the clear-weather look of the site, then use it to take the clouds that the
    classifiers missed back out of the stack, and put back the ground they had mistaken for
    cloud. Otherwise "normal" would be partly made of weather."""
    bands = [next(b for b in names if b in stack) for names in clearsky.BANDS.values()]
    sky = bl.fit(clearsky.fit, stack, only=[*bands, "hidden"])
    inside = last.data["_inside"]
    site = int(inside.sum()) if inside is not None else int(np.prod(stack.shape))
    before: deque[dict] = deque(maxlen=3)
    for i in stack.order():
        look, data = looks[i], stack.scene(i)
        classified = data.pop("hidden") > 0.5
        hidden = clearsky.obscured({**data, **look.data}, sky, _days(look.scene.datetime),
                                   classified, look.scene.cloud_cover, lambda: before)
        before.append(clearsky.planes(data))
        stack.blank(i, hidden)
        seen = np.isfinite(before[-1]["blue"]) & ~hidden
        look.valid_fraction = float(seen.sum()) / max(site, 1)
        look.masked = {**look.masked, "clear_sky": int((hidden & ~classified).sum())}
    return sky


# --- the radar half of the construction method -------------------------------

def _radar_scenes(con, project, start: datetime, end: datetime, learned: set | None = None):
    if not config.get("adapters.planetary.enabled", True):
        raise RuntimeError("the only source of radar images is switched off under Settings")
    adapter = adapters.get_adapter("planetary")
    scenes = adapter.search(json.loads(project["aoi_geojson"]), start, end,
                            collection=adapters.COLLECTIONS["S1"])
    return adapter, [s for s in _looks(con, project, {"sensor": "S1"}, scenes, learned)
                     if not constellation.fault(s)]


def _radar_on(project, recipe, adapter, scene, like: Look) -> dict:
    """The radar image on the photograph's own grid."""
    data = adapters.load_scene(
        adapter, scene, json.loads(project["aoi_geojson"]), registration.BANDS,
        resolution=abs(like.data["_transform"].a), target_crs=like.data["_crs"],
        buffer_px=margin(recipe, project))
    grid = like.invalid.shape
    if data["VV"].shape != grid:
        raise ValueError(f"radar grid {data['VV'].shape} does not match {grid}")
    return data


def _of_the_site(data: dict, like: Look) -> tuple[dict, float]:
    """Without what lies around the site, and the share of the site that shows."""
    inside = like.data.get("_inside")
    inside = np.ones(like.invalid.shape, bool) if inside is None else inside
    data = {b: np.where(inside, data[b], np.nan) for b in registration.BANDS}
    seen = np.all([np.isfinite(v) for v in data.values()], axis=0)
    return data, float(seen.sum() / inside.sum())


def _add_radar_baseline(con, project, recipe, det, fitted, start, end, like: Look):
    """Returns the observation ids used, and why there are none. Without radar the method
    still works, on three optical confirmations, so trouble here is not raised."""
    ids: list[int] = []
    stack, unread, frame = bl.Stack(["VV", "VH"]), None, registration.Frame()
    try:
        adapter, scenes = _radar_scenes(con, project, start, end)
        for s, image, error in _ahead(
                scenes, lambda s: _radar_on(project, recipe, adapter, s, like),
                _readers(adapter)):
            unread = unread or error
            if error is not None:
                continue
            if frame.shows_other_ground(image):
                continue
            registration.put_in_place(image, frame.usual)
            data, share = _of_the_site(image, like)
            if share < _floor(recipe):
                continue
            frame.add(image)
            stack.add(_days(s.datetime), data)
            ids.append(_write_observation(con, project, s, share, {}, "usable",
                                          adapter_name=adapter.name))
        if len(stack) >= MIN_RADAR:
            levels = det.radar_levels(stack.sample())
            radar = bl.fit(lambda scenes: det.fit_radar_baseline(scenes, levels), stack,
                           reach=DETECTORS["wishart_omnibus"].spec.kernel_radius_px)
            shape = stack.shape
            fitted["coef"].update(radar["coef"])
            fitted["sigma"].update(radar["sigma"])
            fitted["coef"]["_RADAR_PLACE"] = frame.usual[None]
            fitted["coef"]["_RADAR_COUNT"] = np.full((1, *shape), len(stack), "float32")
            fitted["sigma"]["_RADAR_COUNT"] = np.zeros(shape, "float32")
            return ids, None
    except Exception as e:  # noqa: BLE001
        unread = e
    finally:
        stack.close()
    if unread is not None:
        return [], (f"the radar images could not be read ({fetch.why(unread)})", None)
    n = len(stack)
    return [], ("there are no radar images of this site from its orbit" if not n else
                f"there {'is' if n == 1 else 'are'} only {n} radar image{'s' * (n > 1)} of "
                "this site from its orbit", _OTHER_ORBIT)


def _report_radar(con, project, recipe, without: tuple | None) -> None:
    if without is None:
        db.resolve(con, project["id"], "RADAR_MISSING", key=recipe["id"])
        return
    why, remedy = without
    db.condition(con, "RADAR_MISSING", "warning",
                 f"{recipe['display_name']} is watched on photographs only, because {why}. "
                 "Changes are found all the same, but confirmed later.",
                 project_id=project["id"], key=recipe["id"],
                 detail={"remedy": remedy} if remedy else None)


def _radar_is_back(con, project, m, det, base) -> bool:
    """Learned while radar images were missing, and by now there are enough of them."""
    if det.spec.id != "builtup_dual" or _knows_radar(base) or _just_learned(m):
        return False
    learned = (_dt(base["meta"][k]) for k in ("fitted_from", "fitted_to"))
    try:
        scenes = _radar_scenes(con, project, *learned)[1]
    except Exception:  # noqa: BLE001 - not yet
        return False
    return len(scenes) >= MIN_RADAR


def _knows_radar(base) -> bool:
    return "RADAR_VV" in base["coef"]


def _pair_radar(con, project, recipe, look: Look, base) -> dict | None:
    """Add the radar image nearest in time to ``look``. Returns where it came from."""
    at, usual = look.scene.at, base["coef"]["_RADAR_PLACE"][0]
    # The site may have been given another orbit since that was learned.
    learned = {r["relative_orbit"] for r in con.execute(
        "SELECT DISTINCT relative_orbit FROM observation WHERE id IN"
        f" (SELECT value FROM json_each(?)) AND {_of_sensor('S1')}",
        (json.dumps(base["meta"]["observation_ids"]),))}

    def read(adapter, scene):
        return _radar_on(project, recipe, adapter, scene, look)
    try:
        adapter, scenes = _radar_scenes(con, project, at - timedelta(days=6),
                                        at + timedelta(days=6), learned)
        for scene in sorted(scenes, key=lambda s: abs(s.at - at)):
            image = read(adapter, scene)
            if not _shows_other_ground(con, project, scene, image, usual, read):
                break
        else:
            return None
    except Exception as e:  # noqa: BLE001
        db.condition(con, "RADAR_MISSING", "warning",
                     f"The radar image that goes with {look.scene.datetime[:10]} could not "
                     f"be read ({fetch.why(e)}). That date was judged by the photograph "
                     "alone.", project_id=project["id"], key=recipe["id"])
        return None
    db.resolve(con, project["id"], "RADAR_MISSING", key=recipe["id"])
    shift = registration.put_in_place(image, usual)
    data, share = _of_the_site(image, look)
    for band in ("VV", "VH"):
        look.data[band] = np.where(look.invalid, np.nan, data[band])
    return {"scene_id": scene.scene_id, "sensed_at": scene.datetime,
            "source_uri": scene.source_uri, "relative_orbit": scene.relative_orbit,
            "pass_direction": scene.pass_direction, "coregistration": shift.summary(),
            "observation_id": _write_observation(
                con, project, scene, share, {}, "usable" if share > 0 else "rejected",
                adapter_name=adapter.name)}


# --- score, judge, illustrate, store -------------------------------------

@dataclass
class Scored:
    """One date's result, before anything about it is written down."""
    score: np.ndarray
    threshold: float
    power: np.ndarray           #: larger is always more change
    level: float
    exit_at: float
    smallest: int
    crossing: np.ndarray
    kept: np.ndarray            #: crossing, in patches large enough to count
    areas: list[float]
    direction: dict | None
    aux: dict
    notes: list[str]
    caveats: list[str]
    layers: dict = field(default_factory=dict)


def _score(con, p, m, recipe, det, params, look: Look, base, kind: str) -> Scored:
    """Align, score, and see what stands above the threshold."""
    scene, data = look.scene, look.data
    transform = data["_transform"]
    caveats: list[str] = []
    if base and base["meta"].get("adapter") not in (None, look.adapter):
        caveats.append("PROVENANCE_DISCONTINUITY")
    radar = (_pair_radar(con, p, recipe, look, base)
             if det.spec.id == "builtup_dual" and _knows_radar(base) else None)
    aligned = _align(look, det, base, params)
    if aligned:
        caveats.append("MISREGISTRATION")
        if kind == "forward":
            db.diagnostic(con, "MISREGISTRATION", "warning",
                          f"The image of {scene.datetime[:10]} was "
                          f"{aligned['shift_px']:.1f} pixels out of place"
                          + (" and was moved back." if aligned["applied"] else "."),
                          project_id=p["id"], detail={"scene": scene.scene_id, **aligned})
    if look.moved and look.moved["too_far"]:
        caveats.append("MISREGISTRATION")
    if look.valid_fraction < 0.95:
        caveats.append("LOW_VALID_FRACTION")

    extra, together = {}, {}
    if det.spec.id == "pwtt_damage":
        together = _echoes(con, det, m["id"], scene, _day_there(
            json.loads(p["aoi_geojson"]), params["war_start"]), transform, look.invalid.shape)
        extra = {"_orbit": scene.relative_orbit, "_recorded": look.shown,
                 "_echoes": {o: (_echo(path) for _, path in held)
                             for o, held in together.items()}}
    elif det.spec.surroundings_px:
        extra = {"_recorded": look.shown}
        if det.spec.id == "radd_probabilistic":
            extra |= _so_far(con, det, m["id"], scene.datetime, transform,
                             np.isfinite(look.shown["VV"]))
    result = det.score(_days(scene.datetime), data, base, {**params, **extra})
    score = np.where(result.valid & ~look.invalid, result.score, np.nan).astype("float32")

    # A detector may derive its own threshold from the scene (R4 `otsu` mode); when it
    # does, the derived value is what the run is judged and recorded against.
    polarity = det.spec.score_polarity
    threshold = float(result.aux.get("derived_threshold")
                      or params.get("threshold", det.spec.default_threshold))
    power, px_area = alerting.strength(score, polarity), geo.pixel_area_m2(transform)
    bars = _bars(threshold, params, polarity, px_area)
    crossing = power >= bars["level"]
    labels, sizes = alerting.patches(crossing, bars["smallest"])

    # What weakens this result, before anything is added that has a caveat of its own.
    assumptions = list(result.notes if result.assumptions is None else result.assumptions)
    saturated, clipped = _saturation(
        data, float(params.get("saturation_fraction_threshold", 0.05)))
    if clipped:
        caveats.append("SATURATION")
        result.notes.append(f"{saturated:.0%} of the visible ground is as bright or as dark as "
                            f"{', '.join(clipped)} can record.")
    moved = look.moved or (radar and radar["coregistration"])
    if moved and (metres := moved["shift_px"] * abs(transform.a)) >= 10:
        result.notes.append(f"The archive had placed {'its radar image' if radar else 'this image'}"
                            f" about {metres:.0f} m beside the others. It was moved back before it"
                            " was compared.")
    layers = {k: result.aux.pop(k) for k in
              ("_residuals", "_loewner", "_cross_stream_agreement", "_echo") if k in result.aux}
    if det.spec.id == "radd_probabilistic":
        layers["_around"] = np.where(np.isfinite(score), np.nan, result.score)
    if assumptions:
        caveats.append("DETECTOR_ASSUMPTION")
        layers["assumptions"] = assumptions
    # A test counts what differed between satellites as part of the usual spread.
    if base and det.spec.id != "pwtt_damage" and spans_event(
            base["meta"]["fitted_from"], base["meta"]["fitted_to"], recipe["sensor"]):
        caveats.append("BASELINE_SPANS_CONSTELLATION_EVENT")
    aux = dict(result.aux)
    if aligned or look.moved:
        aux["coregistration"] = aligned or look.moved
    if radar:
        aux["radar_scene"] = radar
    if together:
        aux["together_with"] = {
            "images": sum(map(len, together.values())),
            "since": min(held[-1][0] for held in together.values()).isoformat()}
    kept = labels > 0
    scored = Scored(
        score=score, threshold=threshold, power=power, **bars, crossing=crossing, kept=kept,
        areas=[float(n) * px_area for n in sizes],
        direction=result.direction, aux=aux, notes=list(result.notes), caveats=caveats,
        layers=layers)
    scored.direction = _direction(scored, kept)
    if "_cross_stream_agreement" in layers:
        aux["cross_stream_agreement_fraction"] = _share_of(
            layers["_cross_stream_agreement"], kept)
    return scored


def _bars(threshold: float, params: dict, polarity: str, px_area: float) -> dict:
    """What a patch has to clear to count, and what an event must stay above to go on."""
    leave = alerting.exit_level(threshold, float(params.get("exit_ratio", 0.7)), polarity)
    return {"level": float(alerting.strength(threshold, polarity)),
            "exit_at": float(alerting.strength(leave, polarity)),
            "smallest": alerting.min_pixels(params.get("min_mapping_unit_m2", 0), px_area)}


def changed_ground(con, run) -> dict | None:
    """The outline of all ground that differed from normal on one image, whether it was news
    or not. An alert only has its own event, and a look back has none at all."""
    import rasterio
    summary = json.loads(run["summary_json"] or "{}")
    path = summary.get("changed_area_m2") and artifacts.local_path(con, run["score_raster_id"])
    # Results of the first version do not say what they were judged by.
    if not path or not os.path.exists(path) or "threshold" not in summary:
        return None
    with rasterio.open(path) as src:
        score, transform, crs = src.read(1), src.transform, str(src.crs)
    polarity = summary.get("polarity", "")
    bars = _bars(summary["threshold"], json.loads(run["params_json"]), polarity,
                 geo.pixel_area_m2(transform))
    crossing = alerting.strength(score, polarity) >= bars["level"]
    return geo.vectorise(alerting.patches(crossing, bars["smallest"])[0] > 0, transform, crs)


def _share_of(layer: np.ndarray, mask: np.ndarray) -> float:
    return float((layer & mask).sum()) / max(int(mask.sum()), 1)


def _direction(scored: Scored, mask: np.ndarray) -> dict | None:
    """What changed, across the changed ground and not the whole scene (spec §12.1)."""
    residuals, loewner = scored.layers.get("_residuals"), scored.layers.get("_loewner")
    if not mask.any():
        return scored.direction
    if residuals:
        return {k: float(np.nanmedian(v[mask])) for k, v in residuals.items()
                if np.isfinite(v[mask]).any()}
    if loewner:
        up, down = (_share_of(loewner[k], mask) for k in ("increase", "decrease"))
        return {"loewner": ("increase" if up > 0.6 else
                            "decrease" if down > 0.6 else "indefinite"),
                "fraction_increase": up, "fraction_decrease": down,
                "fraction_indefinite": max(0.0, 1.0 - up - down)}
    return scored.direction


def _own_rule(det, score: np.ndarray, params: dict, layers: dict):
    """How a method that publishes its own confirmation rule decides, per footprint: all of it is
    certain, or none, or just this ground."""
    if det.spec.id == "radd_probabilistic":
        certain = np.nan_to_num(score) >= float(params.get("confirmation_probability", 0.975))
        return lambda mask: certain
    agreement = layers.get("_cross_stream_agreement")
    if agreement is not None:
        return lambda mask: True if _share_of(agreement, mask) > 0.6 else None
    return lambda mask: None


def _summary(scored: Scored, look: Look, det, new_mask, baseline_id) -> dict:
    """What a list, a chart or a report needs to know about this date without opening the
    raster."""
    polarity = det.spec.score_polarity
    finite = scored.score[np.isfinite(scored.score)]
    # The tail toward change: upper for a z-score, lower for a p-value. The keys keep
    # their names so the UI stays one component; `polarity` says which way they run.
    qs = [50, 90, 95, 99] if polarity != alerting.LOWER else [50, 10, 5, 1]
    pct = np.percentile(finite, qs).tolist() if finite.size else [None] * 4
    extreme = (None if not finite.size else
               float(finite.min() if polarity == alerting.LOWER else finite.max()))
    patch = alerting.in_units(alerting.patch_score(scored.power, scored.smallest), polarity)
    fresh = np.where(new_mask, scored.power, -np.inf)
    new_sizes = alerting.patches(fresh >= scored.level, scored.smallest)[1]
    px_area = geo.pixel_area_m2(look.data["_transform"])
    return {
        "score_p50": pct[0], "score_p90": pct[1], "score_p95": pct[2],
        "score_p99": pct[3], "score_max": extreme,
        # The number a date is judged by, and the same for ground that had not already
        # changed. Comparing the second with a threshold says how many alerts it raises.
        "score_patch": patch, "score_headline": patch,
        "score_new": alerting.in_units(alerting.patch_score(fresh, scored.smallest),
                                       polarity),
        "new_area_m2": float(new_sizes.sum()) * px_area,
        "valid_pixels": int(finite.size), "valid_fraction": look.valid_fraction,
        "scoreable_fraction": look.data.get("_scoreable_fraction", 1.0),
        "changed_pixels": int(scored.kept.sum()), "changed_area_m2": sum(scored.areas),
        "n_components": len(scored.areas),
        "largest_component_m2": scored.areas[0] if scored.areas else 0.0,
        "direction": scored.direction, "aux": scored.aux, "notes": scored.notes,
        "caveats": scored.caveats, "threshold": scored.threshold,
        "mask_summary": look.masked, "units": det.spec.score_units, "polarity": polarity,
        "baseline_artifact_id": baseline_id,
    }


@handler("run")
def run_scene(con, job, payload, look: Look | None = None, recent: list | None = None):
    """Score one date. ``look`` is the scene when the caller has already read it, and
    ``recent`` the last clear looks it still has in memory, for the before picture."""
    p, m, recipe, det, params, aoi = _ctx(con, payload["project_id"],
                                          payload.get("methodology_id"))
    # A pass over the past keeps to the settings it began with, whatever is saved meanwhile.
    params = payload.get("params") or params
    if p["status"] == "deleted":
        return {"skipped": "deleted"}
    scene = adapters.scene_ref(payload["item"], payload["adapter"], payload["scene_id"],
                               payload.get("sensed_at"))
    kind, supersedes = payload.get("kind", "forward"), payload.get("supersedes")
    if kind == "forward" and m["status"] == db.OFF:
        return {"skipped": "switched off"}
    if kind == "forward" and p["status"] == "paused":   # the check after the pause finds it again
        return {"skipped": "paused"}
    if kind == "forward" and not supersedes and _already_scored(con, m["id"], scene):
        return {"skipped": "already scored"}    # the worker died after storing the result
    # It may have waited while another orbit was chosen for the site.
    if kind == "forward" and not det.spec.every_orbit and \
            (apart := _orbit_reason(p, recipe, scene)):
        return {"skipped": apart}
    baseline_id = (payload.get("baseline_artifact_id") or m["baseline_artifact_id"]
                   or m["backtest_baseline_id"]) if det.spec.needs_baseline else None
    if det.spec.needs_baseline and baseline_id is None:
        _request_baseline(con, p, m)
        return {"deferred": "baseline"}
    row = {"uuid": db.new_uuid(), "project_id": p["id"], "methodology_id": m["id"],
           "kind": kind, "detector_id": det.spec.id, "detector_version": det.spec.version,
           "params_json": json.dumps(params), "started_at": db.now(),
           "scene_id": scene.scene_id, "sensed_at": scene.datetime,
           "supersedes_run_id": supersedes, "compute_backend": "local"}
    try:
        base = bl.load(con, baseline_id) if baseline_id else None
        if base and bl.outdated(det.spec, base["meta"]):
            if kind != "forward":
                raise ValueError("what is normal here was learned by an earlier version of "
                                 "this method; learn it again first")
            _request_baseline(con, p, m, before=base["meta"]["fitted_to"])
            return {"deferred": "baseline"}     # the check that follows picks it up again
        # Until it has learned again, what is compared with it goes by what shaped it.
        params = {**params, **(base["meta"].get("settings") or {} if base else {})}
        row["params_json"] = json.dumps(params)
        look = look or _read(p, recipe, *_on_record(
            p, scene.item, scene.adapter, scene.scene_id, scene.datetime))
        if base and "BUILT" in base["coef"]:
            built = look.data["_built"] = base["coef"]["BUILT"][0] > 0.5
            look.data["_unknown"] = base["coef"].get(
                f"N@{scene.relative_orbit}", np.zeros((1, *built.shape)))[0] == 0
        if base and "TREES" in base["coef"]:
            look.data["_trees"] = base["coef"]["TREES"][0] > 0.5
        if base and recipe["sensor"] == "S1":
            usual = _usual_place(det, base, scene)
            why = _shows_other_ground(con, p, scene, look.data, usual, lambda adapter, scene:
                                      _load(p, recipe, adapter, scene, registration.BANDS))
            if why:
                return _record_other_ground(con, p, m, recipe, params, look, row, why)
            _put_in_place(look, usual)
        recorded = clearsky.planes(look.data)
        _mask(look, recipe, params, aoi, sky=base["sky"] if base else None,
              earlier=lambda: _earlier_looks(con, p, recipe, look))
        _remember(_name(p, scene.scene_id, look.data), recorded and {
            k: recorded[k] for k in ("blue", "red", "swir")})
        if kind == "forward":
            _report_masks(con, p, recipe, look, base["meta"] if base else {})
            if base and (_lacks_sky(recipe, base["meta"])
                         or _from_a_stand_in(p, recipe, base["meta"], look)
                         or _radar_is_back(con, p, m, det, base)):
                _request_baseline(con, p, m, before=base["meta"]["fitted_to"],
                                  blocked=False)
        look.picture = _site_picture(con, p, recipe, params, look)
        if look.valid_fraction < _floor(recipe):
            return _record_blind(con, p, m, recipe, det, params, look, row)
        scored = _score(con, p, m, recipe, det, params, look, base, kind)
        return _conclude(con, p, m, recipe, det, params, look, base, scored, row,
                         baseline_id, recent)
    except Exception as e:  # noqa: BLE001
        # A gap in the history reads as quiet skies, so an attempt that failed for good
        # leaves a row saying so. While the queue will still try again, it does not.
        # Nor when what is wrong is not the image.
        if not isinstance(e, worker.Reported) and (
                job is None or job["attempts"] >= job["max_attempts"]):
            _insert_run(con, {**row, "status": "failed", "error_json": json.dumps(
                {"error": str(e), "traceback": traceback.format_exc()})})
        if kind == "forward":       # the images before it may have been waiting for this one
            _check_visibility(con, p, recipe, m["id"])
        raise


def _insert_run(con, row: dict) -> int:
    row = {"finished_at": db.now(), **row}
    return con.execute(f"INSERT INTO run({','.join(row)}) VALUES"
                       f" ({','.join('?' * len(row))})", tuple(row.values())).lastrowid


def _already_scored(con, methodology_id: int, scene) -> bool:
    """Has monitoring been here? One overpass is one image, whatever its name."""
    return con.execute("SELECT 1 FROM run WHERE methodology_id=? AND kind!='backtest' AND"
                       " status IN ('ok','skipped') AND (scene_id=? OR sensed_at BETWEEN ? AND"
                       " ?)", (methodology_id, scene.scene_id, *(
                           _iso(scene.at + side * adapters.SAME_PASS) for side in (-1, 1)))
                       ).fetchone() is not None


def _record_other_ground(con, p, m, recipe, params, look: Look, row: dict, why: str) -> dict:
    """The image does not show this site. It is kept with the reason and its picture, so that
    whoever doubts that can look."""
    picture = _site_picture(con, p, recipe, params, look)
    with db.transaction(con):
        obs_id = _write_observation(con, p, look.scene, 0.0, {}, "misplaced",
                                    rejection_reason=why, adapter_name=look.adapter,
                                    picture=picture)
        _insert_run(con, {**row, "status": "skipped", "skip_reason": "misplaced",
                          "target_observation_id": obs_id, "summary_json": json.dumps(
                              {"no_alert_reason": "misplaced", "no_alert_reason_text": why})})
        if row["kind"] == "forward":
            _check_visibility(con, p, recipe, m["id"])
    return {"run": row["uuid"], "gated": True, "alert": None, "alerts": []}


def _record_blind(con, p, m, recipe, det, params, look: Look, row: dict) -> dict:
    """The date could not be scored. That is a result, and it is kept like one."""
    scene, vf, floor = look.scene, look.valid_fraction, _floor(recipe)
    mask_id = (None if row["kind"] == "backtest" else artifacts.put_cog(
        con, (~look.invalid).astype("float32"), look.data["_crs"], look.data["_transform"],
        meta={"kind": "valid_mask", "run": row["uuid"], "masks": look.masked}))
    scoreable = look.data.get("_scoreable_fraction", 1.0)
    visible = f"{explain.percent(vf)} of the {explain.ground(scoreable)} was visible"
    if look.masked.get("reference"):
        visible = (f"{explain.percent(vf)} of the {explain.ground(scoreable)} could be compared "
                   "with enough images from before the fighting, taken from the same angle")
    summary = {"valid_fraction": vf, "mask_summary": look.masked,
               "scoreable_fraction": scoreable,
               "threshold": params.get("threshold", det.spec.default_threshold),
               "units": det.spec.score_units, "polarity": det.spec.score_polarity,
               "no_alert_reason": "gated", "no_alert_reason_text":
                   f"Not scored: {visible}, and this method needs at least {floor:.0%}."}
    with db.transaction(con):
        obs_id = _write_observation(
            con, p, scene, vf, look.masked, "partial" if vf > 0 else "rejected",
            rejection_reason=(f"{visible[0].upper()}{visible[1:]}. At least {floor:.0%} are "
                              "needed to score it."),
            adapter_name=look.adapter, picture=look.picture)
        _insert_run(con, {**row, "status": "skipped", "skip_reason": "gated",
                          "target_observation_id": obs_id, "mask_raster_id": mask_id,
                          "summary_json": json.dumps(summary)})
        if row["kind"] == "forward":
            _check_visibility(con, p, recipe, m["id"])
    return {"run": row["uuid"], "gated": True, "alert": None, "alerts": []}


def _conclude(con, p, m, recipe, det, params, look: Look, base, scored: Scored, row: dict,
              baseline_id, recent) -> dict:
    """Judge, illustrate, and store it all at once."""
    scene, kind, polarity = look.scene, row["kind"], det.spec.score_polarity
    crs, transform = look.data["_crs"], look.data["_transform"]
    grid, needed = scored.score.shape, int(params.get("consecutive_confirmations", 1))
    aoi_area_m2 = p["aoi_area_km2"] * 1e6
    orbits = _learned_orbits(con, det, baseline_id)
    bars = {"level": scored.level, "exit_at": scored.exit_at, "smallest": scored.smallest}

    def neighbours(later=False):
        for at, orbit, score in _nearby_scores(con, det, m["id"], scene.datetime, transform,
                                               grid, limit=alerting.MAX_LOOKS, later=later):
            yield alerting.Look(at, alerting.strength(score, polarity), **bars,
                                side=orbit if det.spec.every_orbit else None)
    before = alerting.Looks(neighbours())
    standing = _standing(before, grid, orbits)
    summary = _summary(scored, look, det, ~standing, baseline_id)
    sightings: list[alerting.Sighting] = []
    if kind != "backtest":              # a rehearsal opens no events and alerts nobody
        past = alerting.history(con, m["id"], scene.datetime, det.spec)
        events = alerting.open_events(con, m["id"], scene.datetime, crs, transform, grid,
                                      late=kind == "forward", looks=before, needed=needed)
        sightings = alerting.judge(
            events, scene.datetime, power=scored.power, **bars, transform=transform,
            needed=needed, watched_m2=aoi_area_m2 * summary["scoreable_fraction"],
            past=past, polarity=polarity,
            confirms=_own_rule(det, scored.score, params, scored.layers),
            before=before, after=neighbours(later=True) if kind == "forward" else (),
            side=scene.relative_orbit if det.spec.every_orbit else None,
            apart=alerting.apart(det.spec.id), left_out=look.data.get("_left_out"))
        reason = alerting.quiet_reason(sightings, bool(scored.crossing.any()))
    else:
        reason = (None if summary["new_area_m2"] else "continuing" if scored.areas else
                  "below_mmu" if scored.crossing.any() else "below_threshold")
    summary["no_alert_reason"] = reason
    summary["no_alert_reason_text"] = explain.no_alert_reason(reason) if reason else None

    day = scene.datetime[:10]
    learned = [base["meta"][k][:10] for k in ("fitted_from", "fitted_to")] if base else []
    references = base["meta"]["observation_ids"] if base else []
    compared = (f"the image of {day} with the reference period" if not base else
                f"the image of {day} with what was normal here from {' to '.join(learned)}")
    if "images_before" in scored.aux:       # nothing taken from another side was compared
        same = con.execute(
            "SELECT id, sensed_at FROM observation WHERE relative_orbit=? AND id IN"
            " (SELECT value FROM json_each(?)) ORDER BY sensed_at",
            (scored.aux["orbit"], json.dumps(references))).fetchall()
        references = [r["id"] for r in same]
        compared = (f"the image of {day} with {len(same)} images from before the fighting, taken "
                    f"from the same angle between {same[0]['sensed_at'][:10]} and "
                    f"{same[-1]['sensed_at'][:10]}")
        if others := scored.aux.get("together_with"):
            compared += (f". Also the average of this image and the {others['images']} before it, "
                         f"since {others['since'][:10]}, because weaker damage only shows in "
                         "several images together")
    drafts = {}
    for i, s in enumerate(sightings):
        if not s.reasons:
            continue
        caveats = scored.caveats + ["CLOUD_NEARBY"] * _cloud_near(look, s.mask) + [
            "METHOD_UPDATED"] * dating.newly_judged(con, m["id"], det.spec, scene.datetime,
                                                    s.event and s.event.id)
        direction = _direction(scored, s.mask)
        text = explain.explain(
            compared=compared, changed_area_m2=s.area_m2, aoi_area_m2=aoi_area_m2,
            n_components=len(s.areas),
            largest_component_m2=max(s.areas), direction=direction or {}, score=s.score,
            history=[h["score"] for h in past], valid_fraction=look.valid_fraction,
            caveats=caveats, polarity=polarity,
            lead=alerting.lead(s, alerting.proof(det.spec.id, params)),
            notes=scored.layers.get("assumptions"),
            scoreable=summary["scoreable_fraction"],
            beside_m2=(_beside(scored, s.mask, geo.pixel_area_m2(transform))
                       if det.spec.id == "harmonic_residual" else 0.0))
        chip_ids = _render_chips(con, p, recipe, m["id"], base, look, s.mask, params, recent,
                                 before=s.event.opened_at if s.event else scene.datetime)
        drafts[i] = alerting.Draft(geometry=geo.vectorise(s.mask, transform, crs),
                                   text=text, direction=direction, chips=chip_ids,
                                   llm=vlm.describe(con, chip_ids, text), caveats=caveats)
    over = {i: geo.vectorise(s.event.over, transform, crs) for i, s in enumerate(sightings)
            if s.event and s.event.over.any()}
    if kind == "backtest" and summary["new_area_m2"]:
        summary["aux"]["calibration_chips"] = _render_chips(
            con, p, recipe, m["id"], base, look, scored.kept & ~standing, params, recent,
            before=scene.datetime)

    def store(array, nodata=np.nan, **meta):
        return artifacts.put_cog(con, array, crs, transform, nodata=nodata,
                                 meta={**meta, "run": row["uuid"]})
    score_id = store(scored.score, kind="score", units=det.spec.score_units)
    if "_echo" in scored.layers:
        summary["aux"]["echo_artifact_id"] = store(
            scored.layers["_echo"], nodata=pwtt.NOTHING, kind="echo", bands=pwtt.BANDS,
            units=f"1/{pwtt.STEPS_PER_DB} dB")
    if "_around" in scored.layers:
        summary["aux"]["around_artifact_id"] = store(
            scored.layers["_around"], kind="score_around", units=det.spec.score_units)
    mask_id = store((~look.invalid).astype("float32"), kind="valid_mask", masks=look.masked)
    if kind != "backtest":
        summary["aux"]["mask_layers"] = {
            name: store((~layer).astype("float32"), kind="mask_layer", mask=name)
            for name, layer in look.data.get("_mask_components", {}).items() if layer.any()}

    # One transaction: a run without its alert, or an alert without its message, is a
    # change nobody hears about, and it would never be looked at again.
    with db.transaction(con):
        obs_id = _write_observation(con, p, scene, look.valid_fraction, look.masked,
                                    "usable", adapter_name=look.adapter, picture=look.picture)
        run_id = _insert_run(con, {
            **row, "status": "ok", "skip_reason": reason, "target_observation_id": obs_id,
            "reference_observation_ids": json.dumps(references),
            "score_raster_id": score_id, "mask_raster_id": mask_id,
            "summary_json": json.dumps(summary)})
        raised = alerting.commit(
            con, run_id, project_id=p["id"], methodology_id=m["id"],
            sensed_at=scene.datetime, polarity=polarity, threshold=scored.threshold,
            aoi_area_m2=aoi_area_m2, title=recipe["display_name"], sightings=sightings,
            drafts=drafts, needed=needed, over=over,
            awaited=notify.awaited(con, p["id"]) if kind == "reanalysis" else None)
        for r in raised:
            if r["instead_of"]:
                notify.hand_over(con, p["id"], r["incident_id"], r["instead_of"])
        if kind == "forward":
            if raised:
                notify.queue(con, p["id"], [r["incident_id"] for r in raised])
            _check_visibility(con, p, recipe, m["id"])
            if det.spec.id == "radd_probabilistic":
                _check_whole_forest(con, p, m["id"], det)
            if det.spec.id == "s1_ratio_flood":
                _check_too_dark(con, p, m["id"])
    if recent is not None:
        recent.append(look)
        del recent[:-3]
    for r in raised:
        log.info("alert raised", extra={"extra": r})
    return {"run": row["uuid"], "reason": reason, "alerts": raised,
            "alert": raised[0]["alert"] if raised else None,
            "confidence": raised[0]["confidence"] if raised else None}


def _beside(scored: Scored, mask: np.ndarray, px_area: float) -> float:
    """How much ground connected with a change falls short of the threshold, but would keep the
    event going. Where the green goes up and down a lot over the year, a clearing can lie just
    about at the threshold, and half of it below. To draw the outline further took in more that
    was wrong than right (experiments/README.md, section 15), so it is only mentioned."""
    labels, _ = alerting.patches(scored.power >= scored.exit_at, scored.smallest)
    connected = np.isin(labels, np.unique(labels[mask])) & (labels > 0)
    return float((connected & ~scored.kept).sum()) * px_area


def _cloud_near(look: Look, mask: np.ndarray, distance_px: int = 20) -> bool:
    """A cloud edge the mask missed is the commonest false alarm in optical images, and it
    is always next to a cloud the mask caught."""
    layers = look.data.get("_mask_components", {})
    cloud = np.zeros(mask.shape, bool)
    for name in ("clear_sky",) if "clear_sky" in layers else masks.CLASSIFIERS:
        if name in layers:
            cloud |= layers[name]
    return bool((cloud & alerting.widen(mask, distance_px)).any())


# --- pictures --------------------------------------------------------------

def _before_frame(con, project, recipe, bands, methodology_id: int, base, before: str,
                  like: Look, recent):
    """The clearest recent look from before the change began, as (data, date) or None.

    Only images that this method has judged, or learned from, are known to be from before.
    One that it could not read yet, but another method could, may show the change already,
    and two pictures that look the same make a real change look like a false alarm."""
    shape = next(v.shape for k, v in like.data.items() if not k.startswith("_"))
    # Radar draws the same street differently from every side.
    orbit = like.scene.relative_orbit if recipe["sensor"] == "S1" else None
    held = [l for l in recent or [] if l.scene.datetime < before
            and orbit in (None, l.scene.relative_orbit)]
    if held:
        best = max(held, key=lambda l: (l.valid_fraction >= 0.95, l.scene.datetime))
        return best.shown, best.scene.datetime[:10]
    rows = con.execute(
        "SELECT stac_item_json, adapter, scene_id, sensed_at FROM observation"
        f" WHERE project_id=:site AND status='usable' AND {_of_sensor(recipe['sensor'])}"
        " AND sensed_at<:before AND (:orbit IS NULL OR relative_orbit=:orbit)"
        " AND (:learned IS NULL"
        " OR id IN (SELECT value FROM json_each(:learned)) OR id IN (SELECT"
        f" target_observation_id FROM run WHERE methodology_id=:method AND {db.judged_run()}))"
        " ORDER BY sensed_at DESC LIMIT 12",
        {"site": project["id"], "before": before, "method": methodology_id, "orbit": orbit,
         "learned": json.dumps(base["meta"]["observation_ids"]) if base else None}).fetchall()
    clear = con.execute(
        "SELECT scene_id FROM observation WHERE project_id=? AND valid_fraction>=0.95",
        (project["id"],)).fetchall()
    clear = {r["scene_id"] for r in clear}
    for r in sorted(rows, key=lambda r: r["scene_id"] not in clear)[:3]:
        try:
            data = _load(project, recipe, *_on_record(
                project, json.loads(r["stac_item_json"]), r["adapter"]), bands)
            found = next(v.shape for k, v in data.items() if not k.startswith("_"))
            if found != shape:
                raise ValueError(f"its grid is {found}, not {shape}")
            return data, r["sensed_at"][:10]
        except Exception as e:  # noqa: BLE001
            log.warning("before picture could not be read", extra={"extra": {
                "scene": r["scene_id"], "error": str(e)}})
    return None


def _stretch(params, look: Look, bands) -> dict:
    """The same range of values for every picture of a site. Only a site that has not learned
    one yet takes it from the image."""
    stored = params.get("_stretch")
    return (stored if chips.usable_stretch(stored, bands) else
            chips.stretch_from(look.data, bands))


def _site_picture(con, project, recipe, params, look: Look) -> dict | None:
    """The whole site as this image shows it, whether or not anything came of it. "Nothing
    changed" and "too cloudy" are claims, and here is what they were made from.

    One per image, however many methods look at it: true colour if any of them loads the
    bands for it, and drawn again when more of the site has come in."""
    bands = chips.display_bands(recipe)
    if not all(b in look.shown for b in bands):
        return None
    covered = round(float(np.isfinite(look.shown[bands[0]]).mean()), 3)
    had = con.execute("SELECT picture_json FROM observation WHERE project_id=? AND scene_id=?"
                      " AND picture_json IS NOT NULL",
                      (project["id"], look.scene.scene_id)).fetchone()
    if had:
        old = json.loads(had["picture_json"])
        if (tuple(old["bands"]) == chips.RGB, old["covered"]) >= (bands == chips.RGB, covered):
            return None
    stretch = _stretch(params, look, bands)
    artifact_id = artifacts.put_bytes(
        con, chips.site_view(look.shown, stretch, bands), "image/webp",
        {"kind": "site_picture", "scene": look.scene.scene_id, "stretch": stretch})
    artifacts.link_project(con, artifact_id, project["id"], "pictures",
                           f"{look.scene.datetime[:10]}_{look.scene.scene_id}.webp")
    return {"artifact_id": artifact_id, "bands": bands, "covered": covered,
            "about": chips.describe(bands, stretch),
            "corners": geo.corners(look.data["_transform"], look.shown[bands[0]].shape,
                                   look.data["_crs"])}


def _render_chips(con, project, recipe, methodology_id: int, base, look: Look, mask, params,
                  recent, before: str) -> dict:
    """Before frame is the last usable pre-event observation, same stretch as after."""
    bands = chips.display_bands(recipe)
    stretch = _stretch(params, look, bands)
    frame = _before_frame(con, project, recipe, bands, methodology_id, base, before, look,
                          recent)
    # As recorded, clouds included: whoever judges the change should see what the satellite
    # saw, not a picture with holes in it.
    pngs = chips.render(frame[0] if frame else None, look.shown, mask, stretch,
                        before_date=frame[1] if frame else None,
                        after_date=look.scene.datetime[:10], bands=bands,
                        resolution_m=abs(look.data["_transform"].a))
    ids = {k: artifacts.put_bytes(con, png, "image/png",
                                  {"kind": f"{k}_chip", "scene": look.scene.scene_id,
                                   "stretch": stretch, **facts})
           for k, (png, facts) in pngs.items()}
    for name, artifact_id in ids.items():
        artifacts.link_project(con, artifact_id, project["id"], "chips",
                               f"{look.scene.scene_id}_{recipe['id']}_{name}.png")
    return ids


# --- backtest and reanalysis ----------------------------------------------

@handler("backtest")
def backtest(con, job, payload):
    """Rehearse: score the last years against the years before them, so a threshold can be
    chosen by looking at what it would have reported."""
    p, m, recipe, det, params, aoi = _ctx(con, payload["project_id"],
                                          payload.get("methodology_id"))
    try:
        return _backtest(con, job, p, m, recipe, det, params, payload)
    finally:
        # The API set 'calibrating' when the backtest was requested. However this ends,
        # the project must not keep a state that nothing will ever clear.
        con.execute("UPDATE project SET status='draft', updated_at=? WHERE id=?"
                    " AND status='calibrating'", (db.now(), p["id"]))


def _comparable(params: dict | str) -> dict:
    """The settings that decide a score. Underscored entries are the app's own notes."""
    params = json.loads(params) if isinstance(params, str) else params
    return {k: v for k, v in params.items()
            if not k.startswith("_") and k != "threshold_provenance"}


def _backtest_baseline(con, job, p, m, recipe, det, params, split: datetime):
    """Fitted on the years before the replay begins, so that nothing being replayed is
    already part of normal. Returns (artifact id, params), or (None, why not)."""
    if det.spec.every_orbit:        # the time before the fighting is the same for every replay
        for have in filter(None, (m["baseline_artifact_id"], m["backtest_baseline_id"])):
            meta = bl.meta(con, have)
            if not _learned_otherwise(det, meta, params) and not meta.get("unread"):
                return have, params
    have = None if det.spec.every_orbit else m["backtest_baseline_id"]
    if have:
        meta = bl.meta(con, have)
        fitted_to = (None if not meta or _lacks_sky(recipe, meta)
                     or _learned_otherwise(det, meta, params) else meta["fitted_to"])
        if fitted_to and -90 <= (split - _dt(fitted_to)).days <= 90:
            return have, params
    out = _fit_baseline(con, job, p, m, recipe, det, params, split, live=False)
    if not out["fitted"]:
        return None, out["reason"]
    con.execute("UPDATE project_methodology SET backtest_baseline_id=?, updated_at=?"
                " WHERE id=?", (out["artifact_id"], db.now(), m["id"]))
    _set_params(con, m["id"], out["notes"])
    return out["artifact_id"], {**params, **out["notes"]}


def _yield_to_live_work(con, rehearsal=None) -> None:
    """Looking at the past takes minutes to hours; tonight's images do not wait for it. A
    ``rehearsal`` opens no events, so even those of its own site can come in between. Scoring
    again builds the events of the site anew, and until that is done nothing can be added."""
    while worker.run_one(con, kinds=db.SOON_KINDS, within=rehearsal):
        pass


def _backtest(con, job, p, m, recipe, det, params, payload):
    years, end = payload.get("years"), _now()
    split = end - timedelta(days=365 * (years or 3))
    if params.get("war_start"):         # before that there was no destruction to look for
        war = _day_there(json.loads(p["aoi_geojson"]), params["war_start"])
        split = max(split, war) if years else war
    baseline_id = None
    if det.spec.needs_baseline:
        baseline_id, params = _backtest_baseline(con, job, p, m, recipe, det, params, split)
        if baseline_id is None:
            db.progress(con, job, 1, 1, f"Stopped: {params}")
            return {"fitted": False, "reason": params}
    db.progress(con, job, 0, None, "Looking up which images exist…")
    adapter, scenes = _search(con, p, recipe, split, end)
    settled = {}
    for r in con.execute("SELECT scene_id, kind, params_json, summary_json FROM run WHERE"
                         " methodology_id=? AND status IN ('ok','skipped') AND"
                         f" {db.live_run()}", (m["id"],)):
        # What monitoring found is never replaced by a rehearsal, and one that was
        # interrupted carries on where it stopped.
        settled[r["scene_id"]] = r["kind"] != "backtest" or (
            _comparable(r["params_json"]) == _comparable(params)
            and json.loads(r["summary_json"] or "{}").get("baseline_artifact_id",
                                                          baseline_id) == baseline_id)
    todo = [s for s in _looks(con, p, recipe, scenes,
                              _learned_orbits(con, det, baseline_id))
            if s.at >= split and _covers(p, recipe, s) and not settled.get(s.scene_id)]
    counts, last_error, recent = Counter(), None, []
    for s, look, error in _images(con, job, p, recipe, adapter, todo):
        if _already_scored(con, m["id"], s):        # monitoring came first, a moment ago
            continue
        try:
            if error is not None:
                raise error
            out = run_scene(con, None, {
                "project_id": p["id"], "methodology_id": m["id"], "scene_id": s.scene_id,
                "sensed_at": s.datetime, "adapter": adapter.name, "item": s.item,
                "kind": "backtest",
                "params": params, "baseline_artifact_id": baseline_id},
                look=look, recent=recent)
            counts["hidden" if out.get("gated") else "scored"] += 1
        except Exception as e:  # noqa: BLE001
            counts["failed"] += 1
            last_error = e
            log.warning("backtest scene failed",
                        extra={"extra": {"scene": s.scene_id, "error": str(e)}})
        _yield_to_live_work(con, rehearsal=job)
    if last_error is not None and not counts["scored"] and not counts["hidden"]:
        raise last_error
    note = f"Done: {counts['scored']} dates scored, {counts['hidden']} " + (
        "too cloudy" if recipe["sensor"] == "S2" else "left out")
    if counts["failed"]:
        note += f", {counts['failed']} could not be read"
    db.progress(con, job, len(todo), len(todo), note)
    _photographs_too(con, p, recipe)
    return dict(counts)


@handler("reanalyse")
def reanalyse(con, job, payload):
    """Score every past image again with the settings as they are when this begins. Creates
    new runs that supersede the old ones; nothing is ever overwritten (spec §1.3)."""
    if payload.get("params"):           # queued by an earlier version, with new settings
        _set_params(con, db.methodology(con, payload["project_id"],
                                        payload.get("methodology_id"))["id"], payload["params"])
    p, m, recipe, det, params, aoi = _ctx(con, payload["project_id"],
                                          payload.get("methodology_id"))
    began = job["created_at"] if job else db.now()      # the worker may have been restarted since
    if det.spec.needs_baseline and not (m["baseline_artifact_id"] or m["backtest_baseline_id"]):
        # Scored by a version of the method that did not have to learn anything first.
        out = _fit_baseline(con, job, p, m, recipe, det, params, _now() - LOOK_BACK, live=True)
        _go_by(con, m["id"], out)
        if not out["fitted"]:
            db.progress(con, job, 1, 1, f"Stopped: {out['reason']}")
            return {"reanalysed": 0, "failed": 0, "reason": out["reason"]}
        m = db.methodology(con, p["id"], m["id"])
    renewed, why_not = _learn_again(con, job, p, m, recipe, det, params,
                                    payload.get("relearn"))
    if why_not:
        db.progress(con, job, 1, 1, f"Stopped: {why_not}")
        return {"reanalysed": 0, "failed": 0, "reason": why_not}
    current = con.execute("SELECT baseline_artifact_id, backtest_baseline_id, params_json"
                          " FROM project_methodology WHERE id=?", (m["id"],)).fetchone()
    params |= {k: v for k, v in json.loads(current["params_json"]).items() if k[0] == "_"}

    def learned_from(r) -> int | None:
        """The baseline this date was scored with, or what has taken its place. None if that
        describes the view from another orbit."""
        used = json.loads(r["summary_json"] or "{}").get("baseline_artifact_id")
        used = renewed.get(used, used)
        if used and not _learned_otherwise(det, bl.meta(con, used) or {}, params):
            return used
        if recipe["sensor"] == "S1" and not det.spec.every_orbit and \
                r["relative_orbit"] != p["s1_relative_orbit"]:
            return None
        return ((r["kind"] == "backtest" and current["backtest_baseline_id"])
                or current["baseline_artifact_id"])

    def done(r) -> bool:
        """By an earlier attempt at this same job."""
        return bool(job is not None and r["supersedes_run_id"]
                    and r["started_at"] >= job["created_at"]
                    and _comparable(r["params_json"]) == _comparable(params))
    rows = [r for r in con.execute(
        "SELECT run.id, run.kind, run.started_at, run.supersedes_run_id, run.summary_json,"
        " run.params_json, o.stac_item_json, o.adapter, o.scene_id, o.sensed_at,"
        " o.relative_orbit FROM run"
        " JOIN observation o ON o.id=run.target_observation_id WHERE run.methodology_id=?"
        f" AND run.status IN ('ok','skipped') AND {db.live_run()} ORDER BY o.sensed_at",
        (m["id"],)) if not done(r)]
    n = failures = apart = 0
    for r in rows:
        _still_there(con, p)
        db.progress(con, job, n + failures + apart, len(rows),
                    f"Image of {r['sensed_at'][:10]}")
        baseline_id = learned_from(r)
        if det.spec.needs_baseline and baseline_id is None:
            apart += 1
            continue
        try:
            run_scene(con, None, {
                "project_id": p["id"], "methodology_id": m["id"],
                "scene_id": r["scene_id"], "sensed_at": r["sensed_at"],
                "adapter": r["adapter"], "item": json.loads(r["stac_item_json"]),
                "supersedes": r["id"],
                "kind": "backtest" if r["kind"] == "backtest" else "reanalysis",
                "params": params, "baseline_artifact_id": baseline_id})
            n += 1
        except Exception as e:  # noqa: BLE001
            # One bad scene must not abandon the reanalysis halfway: the parameters
            # are already updated, so a partial pass is worse than a complete one.
            failures += 1
            log.warning("reanalyse scene failed",
                        extra={"extra": {"scene": r["scene_id"], "error": str(e)}})
        _yield_to_live_work(con)
    alerting.retire(con, m["id"], began)
    note = f"Done: {n} dates scored again"
    if apart:
        note += f"; {apart} from another orbit keep their old result"
    if failures:
        note += f"; {failures} could not be read and keep their old result"
        db.diagnostic(con, "RUN_FAILED", "warning",
                      f"{failures} of {len(rows)} dates could not be scored with the new "
                      "settings. They keep their old result.", project_id=p["id"])
    db.progress(con, job, len(rows), len(rows), note)
    _photographs_too(con, p, recipe)
    return {"reanalysed": n, "failed": failures}


def _learn_again(con, job, p, m, recipe, det, params: dict, asked: bool | None
                 ) -> tuple[dict, str | None]:
    """Some settings shape the baseline itself, and so does a new version of the method.
    Returns old baseline id -> new, and why monitoring has to go on with the old one, if it
    has to. ``asked`` says that such a setting has changed, for a baseline from before they
    were written down with it."""
    renewed = {}
    for column in ("baseline_artifact_id", "backtest_baseline_id"):
        have = m[column]
        if not have or have in renewed:
            continue
        meta, live = bl.meta(con, have), column == "baseline_artifact_id"
        if not _learned_otherwise(det, meta, params) and not meta.get("unread") and \
                not (asked and not meta.get("settings")):
            if live:        # what was tried in between is no problem any more
                _report_again(con, p, recipe, det, meta)
            continue
        out = _fit_baseline(con, job, p, m, recipe, det, params,
                            _dt(meta["fitted_to"]) + timedelta(days=1), live=live)
        if out.get("moved"):
            return renewed, out["reason"]
        if not out["fitted"]:
            if live:
                return renewed, f"{out['reason']} {_GOES_ON}"
            continue
        renewed[have] = out["artifact_id"]
        if live:
            _go_by(con, m["id"], out)
        else:
            con.execute("UPDATE project_methodology SET backtest_baseline_id=?, updated_at=?"
                        " WHERE id=?", (out["artifact_id"], db.now(), m["id"]))
            _set_params(con, m["id"], out["notes"])
    return renewed, None


def _report_again(con, project, recipe, det, meta: dict) -> None:
    """How sure one can be of a baseline that is kept."""
    if det.spec.every_orbit:
        _report_orbits(con, project, recipe, sorted(pwtt.orbits(meta["bands"])), {})
    elif meta.get("learned_from"):
        _report_learned(con, project, recipe, meta["learned_from"],
                        recipe.get("baseline", {}).get("min_observations", 30),
                        (meta["fitted_from"], meta["fitted_to"]))
