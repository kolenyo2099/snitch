"""What the screens show. Reads only.

Two questions come before all others: did anything change, and would I know if it had? The
second needs an answer that is worked out, not assumed: a site nobody can see and a site
where nothing happens look the same until something says which it is."""
from __future__ import annotations
import json
from functools import lru_cache

import numpy as np
from rasterio.errors import RasterioError, WindowError

from . import alerting, artifacts, config, db, explain, geo, notify, scheduler
from .detectors import REGISTRY as DETECTORS
from .recipes import REGISTRY as RECIPES, NoRecipe
from .worker import doing, in_a_line

#: Results in the small chart beside each site.
RECENT = 40
#: While one of these is open, no site is being watched.
STOPPED = ("WORKER_DOWN", "WORKER_STUCK", "DISK_LOW")


# --- problems --------------------------------------------------------------

def problems(con, project_id: int | None = None) -> list[dict]:
    """What is wrong right now, worst first. The same fault at the same site is one
    problem, however often it was noted."""
    sql = ("SELECT d.*, p.uuid project_uuid, p.name project_name FROM diagnostic d"
           " LEFT JOIN project p ON p.id=d.project_id WHERE d.acknowledged=0"
           " AND d.resolved_at IS NULL AND (p.id IS NULL OR p.status!='deleted')")
    args: tuple = ()
    if project_id is not None:
        sql, args = sql + " AND d.project_id=?", (project_id,)
    groups: dict[tuple, dict] = {}
    for r in con.execute(sql + " ORDER BY COALESCE(d.last_seen_at, d.occurred_at), d.id",
                         args):
        seen = r["last_seen_at"] or r["occurred_at"]
        detail = json.loads(r["detail_json"] or "{}")
        key = detail.get("key")
        title = (f"{doing(key.partition(':')[0], {})} failed"
                 if r["code"] == "RUN_FAILED" and key
                 else explain.problem_title(r["code"]))
        g = groups.setdefault((r["project_id"], r["code"], key), {
            "code": r["code"], "title": title, "ids": [],
            "since": r["occurred_at"], "severity": r["severity"], "n": 0,
            "site": ({"uuid": r["project_uuid"], "name": r["project_name"]}
                     if r["project_uuid"] else None)})
        said = r["message"].removeprefix(f"{title}: ")
        if said != r["message"]:
            said = said[:1].upper() + said[1:]
        # The newest one says how things stand; the oldest says since when.
        g.update(message=said, remedy=detail.get("remedy"), last_seen_at=seen,
                 since=min(g["since"], r["occurred_at"]), n=g["n"] + 1)
        if _WEIGHT.get(r["severity"], 0) > _WEIGHT.get(g["severity"], 0):
            g["severity"] = r["severity"]
        g["ids"].append(r["id"])
    full = artifacts.too_little_room() if project_id is None else None
    if full and not any(g["code"] == "DISK_LOW" for g in groups.values()):
        # Seen here first, or there is no room left to write it down.
        title, remedy = explain.DIAGNOSTICS["DISK_LOW"]
        groups[None, "DISK_LOW", None] = {
            "code": "DISK_LOW", "title": title, "ids": [], "since": db.now(), "n": 1,
            "severity": "error", "site": None, "message": full, "remedy": remedy,
            "last_seen_at": db.now()}
    for g in groups.values():
        #: A change could go unnoticed because of it, so nobody can dismiss it.
        g["blocking"] = g["severity"] == "error"
    return sorted(groups.values(), key=lambda g: (not g["blocking"],
                                                  -_WEIGHT.get(g["severity"], 0)))


_WEIGHT = {"info": 0, "warning": 1, "error": 2}


# --- one site --------------------------------------------------------------

def work(con, project_id: int) -> dict | None:
    """What the worker is doing for this site, or has been asked to do."""
    j = con.execute(
        "SELECT * FROM job WHERE project_id=? AND kind!='notify' AND (status='leased' OR"
        " (status='queued' AND available_at<=?))"
        " ORDER BY status='leased' DESC, available_at, id LIMIT 1",
        (project_id, db.now())).fetchone()
    if not j:
        return None
    return {"kind": j["kind"], "running": j["status"] == "leased", "since": j["updated_at"],
            "done": j["progress_done"], "total": j["progress_total"],
            "note": j["progress_note"],
            "error": in_a_line(j["last_error"]) if j["last_error"] else None,
            "methodology_id": json.loads(j["payload_json"]).get("methodology_id")}


def methods(con, project_id: int) -> list[dict]:
    """Each question asked of a site, with what is needed to read its numbers."""
    out = []
    for m in db.ensure_methodologies(con, project_id):
        recipe, gone = {}, None
        try:
            recipe = RECIPES[m["recipe_id"]]
        except NoRecipe as e:
            gone = str(e)
        det = DETECTORS.get(recipe.get("detector"))
        params = json.loads(m["params_json"])
        learned = bool(m["baseline_artifact_id"]) or not (det and det.spec.needs_baseline)
        out.append({
            "id": m["id"], "recipe_id": m["recipe_id"], "recipe_version": m["recipe_version"],
            "name": recipe.get("display_name", m["recipe_id"]),
            "question": recipe.get("plain_question"), "sensor": recipe.get("sensor"),
            "units": det.spec.score_units if det else None,
            "polarity": det.spec.score_polarity if det else None,
            "semantics": det.spec.threshold_semantics if det else None,
            "threshold": params.get("threshold", det.spec.default_threshold if det else None),
            "params": {k: v for k, v in params.items() if not k.startswith("_")},
            "state": ("off" if m["status"] == db.OFF else
                      "failed" if gone or m["baseline_error"] and not learned else
                      "watching" if learned else "learning"),
            "error": gone or m["baseline_error"],
            "baseline": ({"from": m["baseline_start"], "to": m["baseline_end"]}
                         if m["baseline_artifact_id"] else None),
            "needs_baseline": bool(det and det.spec.needs_baseline),
        })
    return out


def site(con, p, stopped: dict | None = None) -> dict:
    """One site, and in a sentence whether it is being watched. ``stopped`` is a problem
    that keeps every site from being watched."""
    asked, wrong, busy = methods(con, p["id"]), problems(con, p["id"]), work(con, p["id"])
    if p["status"] != "active":             # "the next image will do" helps nobody here
        wrong = [g for g in wrong if g["severity"] != "info"]
    aoi = json.loads(p["aoi_geojson"])
    last_seen = con.execute("SELECT MAX(sensed_at) t FROM run WHERE project_id=?"
                            f" AND {db.judged_run()} AND kind!='backtest'",
                            (p["id"],)).fetchone()["t"]
    last_check = con.execute("SELECT MAX(updated_at) t FROM job WHERE project_id=? AND"
                             " kind='poll' AND status='done'", (p["id"],)).fetchone()["t"]
    # A photograph if there is one: most people cannot read a radar image.
    latest = con.execute(
        "SELECT json_extract(picture_json, '$.artifact_id') id FROM observation WHERE"
        " project_id=? AND picture_json NOT NULL AND status='usable'"
        " ORDER BY json_extract(picture_json, '$.about') LIKE 'radar%', sensed_at DESC"
        " LIMIT 1", (p["id"],)).fetchone()
    next_check = scheduler.next_check(con, p) if p["status"] == "active" else None
    return {
        "uuid": p["uuid"], "name": p["name"], "description": p["description"],
        "status": p["status"], "area_km2": p["aoi_area_km2"], "aoi": aoi,
        "center": geo.landmark(aoi), "schedule_cron": p["schedule_cron"],
        "state": _state(p, asked, wrong, busy, last_seen, stopped),
        "last_seen_at": last_seen, "last_checked_at": last_check,
        "next_check_at": next_check, "picture": latest["id"] if latest else None,
        "open_events": events(con, project_id=p["id"], state="open", limit=0)["total"],
        "to_review": events(con, project_id=p["id"], review="waiting", limit=0)["total"],
        "methods": asked, "problems": wrong, "work": busy,
    }


def _state(p, asked: list[dict], wrong: list[dict], busy: dict | None,
           last_seen: str | None, stopped: dict | None) -> dict:
    """What stops a site from being watched comes before what merely could be better."""
    def say(level, title, text=None):
        return {"level": level, "title": title, "text": text}
    if p["status"] == "paused":
        return say("paused", "Paused", "New images are not being checked.")
    asked = [m for m in asked if m["state"] != "off"]
    learning = [m for m in asked if m["state"] == "learning"]
    if p["status"] != "active":
        if busy and busy["kind"] in ("backtest", "baseline"):
            return say("learning", "Looking back", "Trying the method on past images. "
                                                   "Watching has not started yet.")
        return say("setup", "Not started", "Nothing is being checked until you start it.")
    if stopped or not asked:
        return say("attention", "Not being watched",
                   stopped["message"] if stopped else "No method is switched on.")
    failed = [m for m in asked if m["state"] == "failed"]
    if failed:
        names = " and ".join(m["name"] for m in failed)
        return say("attention", "Not being watched" if len(failed) == len(asked)
                   else f"{names} is not working", failed[0]["error"])
    first = next((g for g in wrong if g["blocking"]), None)
    if first:
        return say("blind" if first["code"] == "ACQUISITION_OVERDUE" else "attention",
                   first["title"], first["message"])
    if learning and len(learning) == len(asked):
        return say("learning", "Learning what is normal here",
                   "The first new images are checked right after that.")
    if last_seen:
        return say("watching", "Being watched", None)
    return say("watching", "Being watched", "No clear image has come in yet.")


def recent(con, methodology_id: int, limit: int = RECENT) -> list[dict]:
    """How much of the site differed from normal on the latest scored dates."""
    rows = con.execute(
        "SELECT sensed_at, summary_json, EXISTS (SELECT 1 FROM alert WHERE run_id=run.id) hit"
        f" FROM run WHERE methodology_id=? AND {db.judged_run()} AND kind!='backtest'"
        f" AND {db.live_run()} ORDER BY sensed_at DESC LIMIT ?",
        (methodology_id, limit)).fetchall()
    return [{"t": r["sensed_at"], "alert": bool(r["hit"]),
             "area": json.loads(r["summary_json"] or "{}").get("changed_area_m2") or 0.0}
            for r in reversed(rows)]


def _results(con, condition: str, args: tuple) -> dict[tuple, dict]:
    """(method, image) -> the result that counts, for runs that meet ``condition``. A failure
    does not undo what an earlier attempt found out."""
    out: dict[tuple, dict] = {}
    for r in con.execute(
            "SELECT run.*, o.valid_fraction, o.platform, o.scene_id seen_scene,"
            " json_extract(o.picture_json, '$.artifact_id') picture,"
            " (SELECT json_group_array(uuid) FROM (SELECT uuid FROM alert WHERE"
            "  run_id=run.id ORDER BY changed_area_m2 DESC)) alerts"
            " FROM run LEFT JOIN observation o ON o.id=run.target_observation_id"
            f" WHERE {db.live_run()} AND {condition} ORDER BY run.id", args):
        key = r["methodology_id"], r["scene_id"] or r["seen_scene"] or r["uuid"]
        if r["status"] == "failed" and out.get(key, {}).get("status") in ("ok", "skipped"):
            continue
        s = json.loads(r["summary_json"] or "{}")
        judged = explain.judged(s)
        ok = r["status"] == "ok" and judged
        alerts = json.loads(r["alerts"])
        out[key] = {
            "run": r["uuid"], "t": r["sensed_at"], "kind": r["kind"],
            "status": r["status"] if judged else "skipped",
            "satellite": r["platform"], "visible": r["valid_fraction"],
            "area": s.get("changed_area_m2") if ok else None,
            "new_area": s.get("new_area_m2") if ok else None,
            "score": s.get("score_patch", s.get("score_headline")),
            "threshold": s.get("threshold"),
            "reason": s.get("no_alert_reason") if judged else "not_judged",
            "reason_text": explain.quiet(s), "picture": r["picture"],
            "alert": alerts[0] if alerts else None, "alerts": alerts,
        }
    return out


def history(con, methodology_id: int) -> list[dict]:
    """Every image this method looked at, oldest first, with the result that counts."""
    found = _results(con, "run.methodology_id=?", (methodology_id,)).values()
    return sorted((x for x in found if x["t"]), key=lambda x: x["t"])


def picture(stored: str | None) -> dict | None:
    """The whole site as one image shows it, and where on the map that lies."""
    p = json.loads(stored) if stored else None
    return p and {"id": p["artifact_id"], "corners": p["corners"], "about": p["about"]}


#: Which images to list: those that led to an alert, and those no method could use.
_SHOW = {
    None: "",
    "changed": " AND EXISTS (SELECT 1 FROM run JOIN alert ON alert.run_id=run.id WHERE"
               f" run.project_id=:site AND run.scene_id=s.scene_id AND {db.live_run()})",
    "unseen": " AND NOT EXISTS (SELECT 1 FROM run WHERE run.project_id=:site AND"
              " run.scene_id=s.scene_id AND run.status='ok') AND NOT EXISTS (SELECT 1 FROM"
              " observation o WHERE o.project_id=:site AND o.scene_id=s.scene_id AND"
              " o.status='usable')",
}


def images(con, project_id: int, *, show: str | None = None, limit: int = 60,
           cursor: str | None = None) -> dict:
    """Every image of a site, newest first, and what each method made of it. The ones that
    showed nothing are listed too, with the reason. Left out, they would look like a quiet
    week."""
    at, _, last = (cursor or "").rpartition("|")
    rows = con.execute(
        "SELECT * FROM (SELECT scene_id, MAX(sensed_at) t FROM ("
        " SELECT scene_id, sensed_at FROM observation WHERE project_id=:site UNION ALL"
        " SELECT scene_id, sensed_at FROM run WHERE project_id=:site AND scene_id NOT NULL)"
        " GROUP BY scene_id) s WHERE t NOT NULL" + _SHOW[show]
        + (" AND (t, scene_id)<(:at, :last)" if cursor else "")
        + " ORDER BY t DESC, scene_id DESC LIMIT :n",
        {"site": project_id, "at": at, "last": last, "n": limit + 1}).fetchall()
    page = rows[:limit]
    names = json.dumps([r["scene_id"] for r in page])
    seen = {o["scene_id"]: o for o in con.execute(
        "SELECT * FROM observation WHERE project_id=? AND scene_id IN"
        " (SELECT value FROM json_each(?))", (project_id, names))}
    by_scene: dict[str, list] = {}
    for (method, scene), r in _results(
            con, "run.project_id=? AND run.scene_id IN (SELECT value FROM json_each(?))",
            (project_id, names)).items():
        by_scene.setdefault(scene, []).append({"method": method, **r})
    items = []
    for r in page:
        o = seen.get(r["scene_id"])
        items.append({
            "scene_id": r["scene_id"], "t": r["t"],
            "satellite": o["platform"] if o else None, "source": o["adapter"] if o else None,
            "visible": o["valid_fraction"] if o else None,
            "status": o["status"] if o else "failed",
            "reason": o["rejection_reason"] if o else None,
            "picture": picture(o["picture_json"]) if o else None,
            "results": sorted(by_scene.get(r["scene_id"], []), key=lambda x: x["method"]),
        })
    return {"items": items, "next_cursor": (f"{page[-1]['t']}|{page[-1]['scene_id']}"
                                            if len(rows) > limit else None)}


# --- events ----------------------------------------------------------------

def _firm() -> str:
    """Condition: worth a person's time now. The same rule decides about messages: a small
    change that a single image showed waits for the next one, and often is gone by then."""
    at_once = [f"'{s}'" for s in alerting.LEVELS if alerting.tell_at_first_sight(s)]
    return f"(l.confirmed OR (i.state='open' AND l.severity IN ({','.join(at_once)})))"


def _pictures(con, before: int | None, after: int | None, outlined: int | None) -> dict:
    """Three pictures of a change, each with the day it was taken, what its colours are and
    its size. Pictures from before Snitch wrote this down come without it."""
    facts = {r["id"]: json.loads(r["meta_json"] or "{}") for r in con.execute(
        "SELECT id, meta_json FROM artifact WHERE id IN (?,?,?)", (before, after, outlined))}
    return {name: {"id": i, **{k: facts[i].get(k) for k in ("taken", "about", "size")}}
            if i in facts else None
            for name, i in (("before", before), ("after", after), ("outlined", outlined))}


def _photographs(con, alert) -> dict:
    """The photographs of a change that radar found (see ``photographs``), and whether
    anybody has looked for some yet."""
    found = json.loads(alert["photographs_json"] or "{}")
    ids = [(found.get(k) or {}).get("artifact_id") for k in ("before", "after", "overlay")]
    return {**_pictures(con, *ids), "looked_at": found.get("looked_at"),
            "error": found.get("error")}


#: alert uuid -> a point on its ground. An outline can run to hundreds of kilobytes, the
#: first screen asks every half minute, and an alert never moves.
_places: dict[str, tuple | None] = {}


def _place(alert) -> tuple | None:
    if alert["uuid"] not in _places:
        if len(_places) > 20_000:
            _places.clear()
        _places[alert["uuid"]] = geo.landmark(json.loads(alert["geometry_geojson"]))
    return _places[alert["uuid"]]


def _event(con, incident, alert, n_alerts: int, confirmed: bool,
           geometry: bool = False) -> dict:
    """One change as it stands now. ``alert`` is the one that stands for it."""
    p = con.execute("SELECT uuid, name, aoi_geojson FROM project WHERE id=?",
                    (incident["project_id"],)).fetchone()
    m = con.execute("SELECT recipe_id FROM project_methodology WHERE id=?",
                    (incident["methodology_id"],)).fetchone()
    recipe = RECIPES.get(m["recipe_id"] if m else None) or {}
    det = DETECTORS.get(recipe.get("detector"))
    where = _place(alert)
    # Under cloud, or from the other side, an image says nothing about this ground.
    images = [dict(r) for r in con.execute(
        "SELECT s.state, run.sensed_at FROM sighting s JOIN run ON run.id=s.run_id"
        f" WHERE s.incident_id=? AND {db.live_run()} ORDER BY run.sensed_at DESC",
        (incident["id"],))]
    blind = next((i for i, r in enumerate(images) if r["state"] != "hidden"), 0)
    last = images[blind] if images else {"state": "seen", "sensed_at": alert["sensed_at"]}
    a = dict(alert)
    sure = con.execute("SELECT MAX(changed_area_m2) m2 FROM alert WHERE incident_id=? AND"
                       f" confidence='confirmed' AND {db.live_alert()}",
                       (incident["id"],)).fetchone()["m2"] or 0.0
    return {
        "id": incident["id"], "state": incident["state"],
        "opened_at": incident["opened_at"], "closed_at": incident["closed_at"],
        "last_seen_at": alerting.last_seen(con, incident["id"]) or alert["sensed_at"],
        "now": last["state"], "now_at": last["sensed_at"], "blind_since": blind,
        "user_status": incident["user_status"], "user_note": incident["user_note"],
        "decided_at": incident["decided_at"],
        "confidence": "confirmed" if confirmed else "provisional",
        "certainty": alerting.certainty(con, a),
        "severity": a["severity"], "severity_basis": a["severity_basis"],
        "headline": notify.headline(a), "area_m2": a["changed_area_m2"],
        "new_area_m2": a["new_area_m2"], "largest_area_m2": incident["cumulative_area_m2"],
        # Wet snow marks a whole town for a day. Growth of less than a tenth is not told.
        "largest_confirmed": incident["cumulative_area_m2"] < 1.2 * sure,
        "alert": a["uuid"], "sensed_at": a["sensed_at"], "reason": a["reason"],
        "n_alerts": n_alerts, "caveats": explain.caveats(json.loads(a["caveats_json"])),
        "pictures": _pictures(con, a["before_chip_id"], a["after_chip_id"],
                              a["overlay_chip_id"]),
        "photographs": _photographs(con, a) if recipe.get("sensor") == "S1" else None,
        "location": {"lon": where[0], "lat": where[1]} if where else None,
        "part": geo.part_of(json.loads(p["aoi_geojson"]), where) if where else None,
        "site": {"uuid": p["uuid"], "name": p["name"]},
        "method": {"id": incident["methodology_id"], "recipe_id": recipe.get("id"),
                   "name": recipe.get("display_name", incident["title"]),
                   "units": det.spec.score_units if det else None,
                   "polarity": det.spec.score_polarity if det else None},
        **({"geometry": json.loads(a["geometry_geojson"])} if geometry else {}),
    }


#: Of every event that still counts: the alert that stands for it, and whether any of them
#: was confirmed. One image that shows more of a confirmed change does not make it doubtful.
_STANDS = (
    "SELECT * FROM (SELECT alert.id alert_id, incident_id, sensed_at, severity,"
    " changed_area_m2, COUNT(*) OVER event n, MAX(confidence='confirmed') OVER event"
    " confirmed, ROW_NUMBER() OVER (PARTITION BY incident_id ORDER BY"
    f" {alerting.speaks_first()}) k FROM alert WHERE {db.live_alert()}"
    " WINDOW event AS (PARTITION BY incident_id)) WHERE k=1")
#: What a list of events can be ordered by, most of it first.
SORTS = {"newest": ("l.sensed_at", str), "largest": ("l.changed_area_m2", float)}


def events(con, *, project_id: int | None = None, recipe_id: str | None = None,
           review: str | None = None, state: str | None = None, severity: str | None = None,
           confidence: str | None = None, since: str | None = None, until: str | None = None,
           sort: str = "newest", limit: int = 50, cursor: str | None = None,
           geometry: bool = False) -> dict:
    """Events, the latest news first. One event is one entry, however many alerts it led
    to. ``review`` is a verdict, "decided" for any of them, "waiting" for what somebody
    should look at, or "early" for what is small and not confirmed yet."""
    sql = (f" FROM ({_STANDS}) l JOIN incident i ON i.id=l.incident_id"
           " JOIN project p ON p.id=i.project_id"
           " LEFT JOIN project_methodology m ON m.id=i.methodology_id"
           " WHERE p.status!='deleted' AND i.state!='superseded'")
    args: list = []

    def only(condition: str, value) -> None:
        nonlocal sql
        if value not in (None, ""):
            sql += f" AND {condition}"
            args.append(value)
    only("i.project_id=?", project_id)
    only("m.recipe_id=?", recipe_id)
    if review == "decided":
        sql += " AND i.user_status!='new'"
    elif review == "waiting":
        sql += f" AND i.user_status='new' AND {_firm()}"
    elif review == "early":
        sql += f" AND i.user_status='new' AND i.state='open' AND NOT {_firm()}"
    else:
        only("i.user_status=?", review)
    only("i.state=?", state)
    only("l.severity=?", severity)
    only("l.confirmed=?", confidence and int(confidence == "confirmed"))
    only("l.sensed_at>=?", since)
    only("l.sensed_at<?", f"{until}T99" if until else None)     # the whole last day
    total = con.execute("SELECT COUNT(*) n" + sql, args).fetchone()["n"]
    by, kind = SORTS[sort]
    if cursor:
        last, _, last_id = cursor.rpartition("|")
        sql += f" AND ({by}, i.id)<(?,?)"
        args += [kind(last), int(last_id)]
    rows = con.execute(f"SELECT i.*, l.alert_id, l.n, l.confirmed, {by} position" + sql +
                       f" ORDER BY {by} DESC, i.id DESC LIMIT ?",
                       [*args, limit + 1]).fetchall()
    items = [_event(con, r, con.execute("SELECT * FROM alert WHERE id=?",
                                        (r["alert_id"],)).fetchone(),
                    r["n"], r["confirmed"], geometry) for r in rows[:limit]]
    more = 0 < limit < len(rows)
    return {"items": items, "total": total,
            "next_cursor": (f"{rows[limit - 1]['position']}|{rows[limit - 1]['id']}"
                            if more else None)}


def looks_before(con, alert) -> list:
    """The results that can tell whether the ground of an alert had changed before, the latest
    first. What radar shows from one side it may not show from the other, however long it has
    been there, so a method that uses every orbit is asked about the same one."""
    spec = _spec(con, alert["methodology_id"])
    return con.execute(
        "SELECT run.uuid, run.sensed_at, run.kind, a.sha256 FROM run"
        " LEFT JOIN artifact a ON a.id=run.score_raster_id"
        " LEFT JOIN observation o ON o.id=run.target_observation_id"
        f" WHERE run.methodology_id=:m AND {db.judged_run()} AND run.sensed_at<:t AND"
        f" {db.live_run()} AND (NOT :sides OR o.relative_orbit IS (SELECT s.relative_orbit"
        " FROM run r JOIN observation s ON s.id=r.target_observation_id WHERE r.id=:run))"
        " ORDER BY run.sensed_at DESC",
        {"m": alert["methodology_id"], "t": alert["sensed_at"], "run": alert["run_id"],
         "sides": bool(spec and spec.every_orbit)}).fetchall()


def _spec(con, methodology_id: int):
    m = con.execute("SELECT recipe_id FROM project_methodology WHERE id=?",
                    (methodology_id,)).fetchone()
    recipe = RECIPES.get(m["recipe_id"] if m else None)
    return DETECTORS[recipe["detector"]].spec if recipe else None


def dated(con, first) -> dict:
    """When a change happened, from its first alert: ``after`` the last image that clearly did
    not show it, and ``by`` the first one since then that did. That can be years before anybody
    was told, if the site was looked back at. ``after`` is None where no image shows the ground
    without the change."""
    out = {"after": None, "by": {"t": first["sensed_at"], "run": None}}
    spec = _spec(con, first["methodology_id"])
    if not spec:
        return out
    changed_at = float(alerting.strength(first["threshold"], spec.score_polarity))
    for r in filter(lambda r: r["sha256"], looks_before(con, first)):
        try:
            shown = _shown(artifacts.path_for(r["sha256"]), first["geometry_geojson"],
                           changed_at, spec.score_polarity)
        except (RasterioError, WindowError):
            continue                    # deleted, or from before the site was drawn anew
        this = {"t": r["sensed_at"], "run": r["uuid"]}
        if shown is None:
            continue
        if shown < CLEARLY_NOT:
            return {**out, "after": this}
        if shown >= 0.5:
            out["by"] = this
    return out


#: Where less than this share of the ground of a change shows it, it is not there yet. Between
#: this and half of it, it is under way.
CLEARLY_NOT = 0.2


@lru_cache(4096)
def _shown(path: str, ground: str, changed_at: float, polarity: str) -> float | None:
    """The share of some ground that stands above the threshold in a stored result. None if
    less than half of it could be seen. A result never changes, so each is read once."""
    import rasterio
    from rasterio.features import geometry_mask, geometry_window
    from rasterio.transform import from_bounds
    from rasterio.warp import transform_geom
    with rasterio.open(path) as src:
        where = [transform_geom("EPSG:4326", src.crs, json.loads(ground), precision=-1)]
        window = geometry_window(src, where)
        # An event all over a large site is looked at from further away.
        every = max(1, round(max(window.height, window.width) / 500))
        shape = max(1, round(window.height / every)), max(1, round(window.width / every))
        score = src.read(1, window=window, out_shape=shape)
        at = from_bounds(*src.window_bounds(window), *shape[::-1])
    score = score[geometry_mask(where, shape, at, invert=True)]
    if not score.size or np.isfinite(score).mean() < 0.5:
        return None
    return float((alerting.strength(score, polarity) >= changed_at).mean())


def alerts_of(con, incident_id: int) -> list:
    """The alerts of an event, oldest first: those that count, or all of them once every one
    has been replaced by newer results."""
    alerts = "SELECT * FROM alert WHERE incident_id=? {} ORDER BY sensed_at, id"
    return (con.execute(alerts.format(f"AND {db.live_alert()}"), (incident_id,)).fetchall()
            or con.execute(alerts.format(""), (incident_id,)).fetchall())


def event(con, incident_id: int) -> dict:
    """The whole story of one event: every alert, every later look at the same ground, and
    who was told."""
    incident = con.execute("SELECT * FROM incident WHERE id=?", (incident_id,)).fetchone()
    alerts = alerts_of(con, incident_id)
    told: dict[int, list[dict]] = {}
    marks = ",".join("?" * len(alerts))
    for n in con.execute("SELECT alert_id, channel, status, reason, error, at FROM"
                         f" notification WHERE alert_id IN ({marks}) ORDER BY id",
                         [a["id"] for a in alerts]):
        told.setdefault(n["alert_id"], []).append({k: n[k] for k in n.keys()
                                                   if k != "alert_id"})
    # One that has been replaced as a whole is shown as it was in the end.
    stands = next(iter(alerting.alerts(con, incident_id)), alerts[-1])
    out = _event(con, incident, stands, len(alerts),
                 any(a["confidence"] == "confirmed" for a in alerts))
    out["happened"] = dated(con, alerts[0])
    if out["photographs"]:
        out["photographs"]["looking"] = any(
            db.pending(con, "photographs", incident["project_id"], alert_id=i)
            for i in (None, stands["id"]))
    out["alerts"] = [{
        "uuid": a["uuid"], "sensed_at": a["sensed_at"], "raised_at": a["raised_at"],
        "headline": notify.headline(dict(a)), "reason": a["reason"],
        "confidence": a["confidence"], "severity": a["severity"],
        "area_m2": a["changed_area_m2"], "new_area_m2": a["new_area_m2"],
        "messages": told.get(a["id"], [])} for a in alerts]
    out["sightings"] = [dict(s) for s in con.execute(
        "SELECT run.sensed_at t, s.state, s.area_m2 area, run.uuid run FROM sighting s"
        f" JOIN run ON run.id=s.run_id WHERE s.incident_id=? AND {db.live_run()}"
        " ORDER BY run.sensed_at", (incident_id,))]
    return out


# --- the first screen ------------------------------------------------------

def overview(con) -> dict:
    """Everything the first screen shows, from one moment."""
    wrong = [g for g in problems(con) if g["site"] is None]
    stopped = next((g for g in wrong if g["code"] in STOPPED), None)
    sites = []
    for p in con.execute("SELECT * FROM project WHERE status!='deleted' ORDER BY name"
                         " COLLATE NOCASE, id").fetchall():
        s = site(con, p, stopped)
        for m in s["methods"]:
            m["recent"] = recent(con, m["id"])
        sites.append(s)
    waiting = events(con, review="waiting", limit=200)
    items = waiting["items"]
    # What needs a decision first: the worst, then the largest. A list by date alone puts
    # whatever speck was seen last above the clearing found a week ago.
    items.sort(key=lambda e: (-alerting.LEVELS.get(e["severity"], 0),
                              -(e["area_m2"] or 0)))
    return {"at": db.now(), "sites": sites, "problems": wrong,
            "review": items, "to_review": waiting["total"],
            "early": events(con, review="early", limit=0)["total"],
            "channels": [n for n, cfg in notify.enabled().items() if not notify.unusable(n, cfg)]}


def channels(con) -> list[dict]:
    """Every way of being told, whether it is on, and how its last message went."""
    settings = config.get("notifications") or {}
    out = []
    for name in notify.CHANNELS:
        last = con.execute("SELECT status, error, at FROM notification WHERE channel=? AND"
                           " status IN ('sent','failed') ORDER BY id DESC LIMIT 1",
                           (name,)).fetchone()
        out.append({"id": name, "enabled": bool((settings.get(name) or {}).get("enabled")),
                    "last": dict(last) if last else None})
    return out
