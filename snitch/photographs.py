"""Photographs of what radar found.

Radar sees through cloud and in the dark, so it is often the first to notice a change. Its
pictures are coloured speckle, though, and whoever has to say whether the change is real
needs to see the ground. So an event found by radar is given the last clear photograph from
before the change and the first clear one from after the alert. If there is none yet, but looking
back has shown that the change is older, the latest one from since then does as well.

They are for the eye, and no alert waits for them. Only one thing is measured: where radar found
felled trees, whether they still stand on the photograph from before. An archive that does not
answer is no fault of the watch either; it is asked again next time."""
from __future__ import annotations
import json
from datetime import datetime, timedelta, timezone
from functools import partial

import numpy as np

from . import adapters, alerting, artifacts, chips, dating, db, fetch, geo, masks, status
from .detectors import REGISTRY as DETECTORS, index
from .log import log
from .recipes import REGISTRY as RECIPES, margin
from .worker import handler

#: How far back the photograph from before may lie. Long, because ground that is watched by
#: radar is often watched by radar for its clouds.
LONGEST = timedelta(days=365)
#: Alerts older than this are only looked into when somebody asks.
RECENT = timedelta(days=90)
#: Look through this many images at most, which is a year of them, and at this many events per
#: job. For most of them one small file tells that the place is hidden.
TRIES, EVENTS = 75, 10
#: An image is listed some hours after it was taken, by the stand-in archive two days, and after
#: trouble there later still. So the last days are asked for again, night after night.
LATE = timedelta(days=10)
RESOLUTION_M = 10.0
#: The same radar satellite is back after this time, so at most that long passed unseen
#: before the first image that showed a change.
RADAR_REVISIT = timedelta(days=12)
#: What has to be in plain view: the ground right around the change, and the whole picture.
CLOSE, WHOLE = 0.9, 0.7
CLOSE_PX = 10
#: Trees still stand if half of the ground has a burn ratio of at least ``GREEN``, and of at most
#: ``AS_GREEN`` less than the greenest tenth of what surrounds it. On clearings of known date that
#: was right in 99 of 100 cases (experiments/README.md, 4).
GREEN, AS_GREEN = 0.3, 0.05


def _at(iso: str) -> datetime:
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# --- which events ----------------------------------------------------------

def wanted(con, project_id: int) -> list[int]:
    """The alerts that stand for the site's radar events which somebody still has to judge
    without a photograph: first those nobody has looked for yet, the latest news first."""
    methods = [m["id"] for m in con.execute(
        "SELECT id, recipe_id FROM project_methodology WHERE project_id=?", (project_id,))
        if RECIPES.get(m["recipe_id"], {}).get("sensor") == "S1"]
    rows = con.execute(
        "SELECT * FROM (SELECT alert.*, ROW_NUMBER() OVER (PARTITION BY incident_id ORDER BY"
        f" {alerting.speaks_first()}) k FROM alert JOIN incident i ON i.id=incident_id"
        f" WHERE alert.methodology_id IN ({','.join('?' * len(methods))}) AND"
        " i.state!='superseded' AND i.user_status IN ('new','unclear')"
        f" AND {db.live_alert()}) WHERE k=1 AND sensed_at>?"
        " ORDER BY photographs_json NOT NULL, sensed_at DESC, id DESC",
        (*methods, (datetime.now(timezone.utc) - RECENT).isoformat())).fetchall()
    return [a["id"] for a in rows if _unsettled(con, a)][:EVENTS]


def _unsettled(con, alert) -> bool:
    """Whether another look can turn up something new: a photograph from after the change is
    missing, and images were taken since that nobody has looked at. Or past images have been
    scored since, which may date the change differently."""
    had = json.loads(alert["photographs_json"] or "{}")
    return "normal_until" not in had or "error" in had or (
        not had["after"] and _at(had["looked_until"]) < _over(con, alert["incident_id"])
        ) or bool(con.execute(
            "SELECT 1 FROM run WHERE methodology_id=? AND kind!='forward' AND finished_at>=?"
            " AND sensed_at<? LIMIT 1", (alert["methodology_id"], had["looked_at"],
                                         alert["sensed_at"])).fetchone())


def _over(con, incident_id: int) -> datetime:
    """Until when the change could be photographed: up to the first radar image that no
    longer showed it, or up to now."""
    gone = con.execute(
        "SELECT MIN(run.sensed_at) t FROM sighting s JOIN run ON run.id=s.run_id WHERE"
        f" s.incident_id=? AND s.state='gone' AND {db.live_run()} AND run.sensed_at>?",
        (incident_id, alerting.last_seen(con, incident_id) or "")).fetchone()["t"]
    return _at(gone) if gone else datetime.now(timezone.utc)


def queue(con, project_id: int, alert_id: int | None = None, besides=None) -> None:
    """Look for photographs once the work that watches and tells is done."""
    payload = {"project_id": project_id, "alert_id": alert_id}
    if not db.pending(con, "photographs", besides=besides, **payload):
        db.enqueue(con, "photographs", payload, project_id)


def _others_wait(con, project_id: int) -> bool:
    """A site's jobs run one at a time, so its news would wait until this one is done."""
    return bool(con.execute(
        "SELECT 1 FROM job WHERE project_id=? AND status='queued' AND available_at<=? AND"
        f" kind IN ({','.join('?' * len(db.LIVE_KINDS))})",
        (project_id, db.now(), *db.LIVE_KINDS)).fetchone())


@handler("photographs")
def find(con, job, payload):
    project = con.execute("SELECT * FROM project WHERE id=?",
                          (payload["project_id"],)).fetchone()
    asked = payload.get("alert_id")
    ids = [asked] if asked else wanted(con, project["id"])
    for n, alert_id in enumerate(ids):
        db.progress(con, job, n, len(ids))
        alert = con.execute("SELECT * FROM alert WHERE id=?", (alert_id,)).fetchone()
        try:
            found = _photograph(con, project, alert)
        except Exception as e:  # noqa: BLE001
            log.warning("no photograph", extra={"extra": {"alert": alert["uuid"],
                                                          "error": str(e)}})
            found = {**json.loads(alert["photographs_json"] or "{}"),
                     "error": fetch.why(e), "looked_at": db.now()}
        con.execute("UPDATE alert SET photographs_json=? WHERE id=?",
                    (json.dumps(found), alert_id))
        if "error" in found:            # it will not answer for the next event either
            break
        if ids[n + 1:] and _others_wait(con, project["id"]):
            queue(con, project["id"], besides=job)
            break


# --- one event -------------------------------------------------------------

def _photograph(con, project, alert) -> dict:
    """What the archive has for this alert, on top of what was found before."""
    had = json.loads(alert["photographs_json"] or "{}")
    had.pop("error", None)
    incident = con.execute("SELECT * FROM incident WHERE id=?",
                           (alert["incident_id"],)).fetchone()
    news = status.alerts_of(con, incident["id"])
    ground = json.loads(alert["geometry_geojson"])
    recipe = RECIPES[con.execute("SELECT recipe_id FROM project_methodology WHERE id=?",
                                 (alert["methodology_id"],)).fetchone()["recipe_id"]]
    trees = DETECTORS[recipe["detector"]].spec.watches_trees
    window = _window(project, recipe, ground)
    source = adapters.first_healthy(        # a site watched by radar need not name any
        list(dict.fromkeys([*json.loads(project["adapter_preference"]),
                            *adapters.SOURCES["S2"]])), sensor="S2")

    def taken(start: datetime, end: datetime) -> list:
        if start >= end:
            return []
        found = source.search(window, start, end, collection=adapters.COLLECTIONS["S2"])
        return [s for s in adapters.acquisitions(found, window) if start < s.at < end]

    pictures, before, after = {}, None, None
    stretch = had.get("stretch")
    end = _last_normal(con, news[0])
    dated_anew = had.get("normal_until") != end.isoformat()
    if dated_anew:
        had["before"] = None                # what there is goes by another date
        looks = taken(end - LONGEST, end)[::-1]
        if trees:
            before, stood = _last_with_trees(source, project, window, ground, looks)
        else:
            before = _first_clear(source, project, window, ground, looks)
    if not had.get("after"):
        # What an event has grown by since was not there yet when it began.
        latest = [news[0], *(a for a in news[1:] if a["sensed_at"] <= alert["sensed_at"]
                             and {"grew", "stronger"} & set((a["reason"] or "").split(",")))][-1]
        began = _at(max(incident["opened_at"], latest["sensed_at"]))
        start = max(began, _at(had["looked_until"])) if had.get("looked_until") else began
        over, in_vain = _over(con, incident["id"]), had.get("in_vain", {})
        since = [s for s in taken(start, over) if _files(s) not in in_vain]
        after = _first_clear(source, project, window, ground, since)
        if not after and dated_anew:        # nobody had been told yet, but there it was
            there = max(end, _at(dating.dated(con, latest)["by"]["t"]))
            after = _first_clear(source, project, window, ground, taken(there, began)[::-1])
        # What this job has not come to yet, the next one looks at.
        until = min(since[TRIES - 1].at if len(since) > TRIES else over,
                    datetime.now(timezone.utc) - LATE)
        had["looked_until"] = until.isoformat(timespec="seconds")
        had["in_vain"] = {name: at for name, at in {
            **in_vain, **{_files(s): s.datetime for s in since[:TRIES]}}.items() if _at(at) > until}
    if before or after:
        stretch = stretch or chips.stretch_from((before or after)[1], chips.RGB)
        data = (before or after)[1]
        mask = geo.rasterise(ground, data["_crs"], data["_transform"],
                             data[chips.RGB[0]].shape)
        drawn = chips.render(
            before and before[1], after and after[1], mask, stretch,
            before_date=before and before[0].datetime[:10],
            after_date=after and after[0].datetime[:10], resolution_m=RESOLUTION_M)
        for name, (png, facts) in drawn.items():
            if name == "overlay" and had.get("after"):
                continue                    # the one there is shows it as it was found
            scene, shown = (after or before if name == "overlay" else
                            after if name == "after" else before)
            artifact_id = artifacts.put_bytes(con, png, "image/png", {
                "kind": f"{name}_photograph", "scene": scene.scene_id, "stretch": stretch,
                **facts})
            artifacts.link_project(con, artifact_id, project["id"], "photographs",
                                   f"{facts['taken']}_{alert['uuid']}_{name}.png")
            pictures[name] = {"artifact_id": artifact_id, "scene_id": scene.scene_id,
                              "source": shown.get("_source") or source.name}
            if name == "before" and trees:
                pictures[name] |= {"t": scene.at.isoformat(), "trees": stood}
    return {"before": None, "after": None, "overlay": None, **had, **pictures,
            "stretch": stretch, "looked_at": db.now(), "normal_until": end.isoformat()}


def _files(scene) -> str:
    """Another tile of the same pass may be listed later, and show what this one does not."""
    return "+".join([scene.scene_id, *(i["id"] for i in scene.item.get(adapters.MOSAIC, []))])


def _last_normal(con, first) -> datetime:
    """Until when the ground is known to have been without the change. For trees nobody knows
    that, so every photograph up to the first radar image without them is asked itself."""
    happened = dating.dated(con, first)
    if happened["trees"]:
        return _at(happened["by"]["t"])
    if happened["after"]:
        return _at(happened["after"]["t"])
    end = _at(happened["by"]["t"]) - RADAR_REVISIT
    # That nobody was told before means something, unless single images show the change only
    # faintly.
    if not happened["likely"] and any(r["kind"] != "backtest"
                                      for r in dating.looks_before(con, first)):
        return end
    # The first image of all shows whatever has happened since the ones the method learned
    # from: for a war, that can be years.
    learned = con.execute("SELECT baseline_end t FROM project_methodology WHERE id=?",
                          (first["methodology_id"],)).fetchone()["t"]
    return min(end, _at(learned)) if learned else end


def _window(project, recipe, ground: dict) -> dict:
    """The part of the map that the radar pictures of this change show."""
    from rasterio.windows import Window, transform as corner_of
    transform, *grid = adapters.analysis_grid(
        json.loads(project["aoi_geojson"]), project["analysis_crs"],
        float(recipe.get("resolution_m") or RESOLUTION_M), margin(recipe, project))
    rows, cols = chips.focus(geo.rasterise(ground, project["analysis_crs"], transform,
                                           tuple(grid)))
    height, width = rows.stop - rows.start, cols.stop - cols.start
    ring = geo.corners(corner_of(Window(cols.start, rows.start, width, height), transform),
                       (height, width), project["analysis_crs"])
    return {"type": "Polygon", "coordinates": [[*ring, ring[0]]]}


def _first_clear(source, project, window: dict, ground: dict, looks: list):
    """(scene, true colour) of the first of these images on which the place can be seen."""
    for scene, read, _, _ in _clear(source, project, window, ground, looks):
        return scene, read(*chips.RGB)
    return None


def _last_with_trees(source, project, window: dict, ground: dict, looks: list) -> tuple:
    """(scene, true colour) of the first of these images, the latest one first, on which the trees
    still stand, and True. If they do on none, the oldest clear one, and False: it is the likeliest
    to show them, but often does not."""
    oldest = None
    for scene, read, mask, classes in _clear(source, project, window, ground, looks):
        if _standing(index(read("B8A", "B12"), "B8A", "B12"), mask, _seen(classes)):
            return (scene, read(*chips.RGB)), True
        oldest = scene, read
    return oldest and (oldest[0], oldest[1](*chips.RGB)), False


def _clear(source, project, window: dict, ground: dict, looks: list):
    """Those of these images on which the place can be seen, one after the other: the scene, what
    reads more of it, where the change is, and the classes of the ground."""
    def load(scene, *bands):
        return adapters.load_scene(source, scene, window, list(bands),
                                   resolution=RESOLUTION_M,
                                   target_crs=project["analysis_crs"])
    for scene in looks[:TRIES]:
        small = load(scene, "SCL")      # one small file tells whether the rest is worth it
        classes = small["SCL"]
        mask = geo.rasterise(ground, small["_crs"], small["_transform"], classes.shape)
        if _in_view(classes, mask):
            yield scene, partial(load, scene), mask, classes


def _standing(burn: np.ndarray, mask: np.ndarray, seen: np.ndarray) -> bool:
    """Whether the trees still stand on some ground, going by how green it and what surrounds it
    are."""
    here, around = (burn[seen & np.isfinite(burn) & part] for part in (mask, ~mask))
    return bool(here.size and around.size and np.median(here) >= max(
        GREEN, np.percentile(around, 90) - AS_GREEN))


def _seen(classes: np.ndarray) -> np.ndarray:
    return np.isfinite(classes) & ~np.isin(np.nan_to_num(classes).astype(int),
                                           masks.SCL_CLOUD + masks.SCL_SNOW)


def _in_view(classes: np.ndarray, mask: np.ndarray) -> bool:
    """Whether the ground around the change is in plain view. The change itself does not
    count: the classes take bright new roofs for cloud and dark floodwater for its shadow,
    and a real cloud would not end exactly where the change does."""
    from scipy.ndimage import binary_dilation
    seen = _seen(classes)
    if mask.all():
        return bool(seen.mean() >= WHOLE)
    around = binary_dilation(mask, iterations=CLOSE_PX) & ~mask
    return bool(seen[around].mean() >= CLOSE if around.any() else True) and bool(
        seen[~mask].mean() >= WHOLE)
