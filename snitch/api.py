"""REST API under /api/v1, and the built frontend as static files.

What the screens show is worked out in ``status``. This module checks what comes in, changes
what it asks for, and leaves everything slow to the worker."""
from __future__ import annotations
import json
import os
import sqlite3
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.gzip import GZipMiddleware

from . import (adapters, alerting, artifacts, auth, config, db, explain, fetch, geo, masks, notify,
               photographs, recipes, scheduler, status, watchdog)
from .detectors import REGISTRY as DETECTORS
from .log import log
from .recipes import REGISTRY as RECIPES

V1 = auth.V1

#: A look back over more ground than this takes hours, and says so.
SLOW_KM2 = 500.0


@asynccontextmanager
async def lifespan(_app):
    db.connect().close()
    watchdog.start()
    if auth.password() is None:
        log.info("ui.password is not set and ui.trust_local is off: nobody gets in. Set a "
                 "password." if config.get("ui.trust_local") is False else
                 "no ui.password set: only this computer gets in")
    log.info("api started", extra={"extra": {"recipes": sorted(RECIPES)}})
    try:
        yield
    finally:
        watchdog.stop()
        log.info("api stopped")


class _Compress(GZipMiddleware):
    """Pictures and archives are compressed already."""

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].endswith(("/raw", ".png", "/export")):
            await self.app(scope, receive, send)
        else:
            await super().__call__(scope, receive, send)


app = FastAPI(title="Snitch", version="1.0", lifespan=lifespan)
app.add_middleware(_Compress, minimum_size=2048, compresslevel=5)
app.middleware("http")(auth.gate)
app.include_router(auth.router)


def con():
    c = db.connect()
    try:
        yield c
    finally:
        c.close()


def _asked(fn, *args, **kw):
    """``fn(...)``, with what it refuses turned into an answer to the caller."""
    try:
        return fn(*args, **kw)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


# --- rows ------------------------------------------------------------------

def _row(r) -> dict:
    """JSON-typed text columns are decoded so clients never parse strings themselves."""
    d = dict(r)
    for k, v in list(d.items()):
        if not isinstance(v, str):
            continue
        name = (k[:-8] if k.endswith("_geojson") else k[:-5] if k.endswith("_json") else
                k if k == "adapter_preference" else None)
        if name is None:
            continue
        try:
            d[name] = json.loads(v)
        except json.JSONDecodeError:
            continue
        if k.endswith("_geojson"):
            d[k] = d[name]
    return d


def _page(c, sql: str, params: tuple, limit: int, cursor: int | None):
    """Newest first, with the total, so that a page never passes for the whole."""
    limit = max(1, min(limit, 1000))
    total = c.execute(f"SELECT COUNT(*) n FROM ({sql})", params).fetchone()["n"]
    rows = c.execute(sql + (" AND id<?" if cursor else "") + " ORDER BY id DESC LIMIT ?",
                     (*params, *((cursor,) if cursor else ()), limit + 1)).fetchall()
    return {"items": [_row(r) for r in rows[:limit]], "total": total,
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None}


def _project(c, uuid: str):
    r = c.execute("SELECT * FROM project WHERE uuid=? AND status!='deleted'",
                  (uuid,)).fetchone()
    if not r:
        raise HTTPException(404, "There is no such site.")
    return r


def _methodology(c, p, methodology_id: int | None):
    try:
        return db.methodology(c, p["id"], methodology_id)
    except KeyError:
        raise HTTPException(404, "This site has no such method.") from None


def _recipes(c, p) -> list[dict]:
    """How a site is watched, as far as that is still written down."""
    return [RECIPES[m["recipe_id"]] for m in db.ensure_methodologies(c, p["id"])
            if m["recipe_id"] in RECIPES]


def _find(c, table: str, uuid: str, what: str):
    r = c.execute(f"SELECT * FROM {table} WHERE uuid=?", (uuid,)).fetchone()
    if not r:
        raise HTTPException(404, f"There is no such {what}.")
    return r


# --- checking what comes in ------------------------------------------------

def _area(doc: dict) -> dict:
    try:
        return geo.clean(doc)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except Exception as e:  # noqa: BLE001 - whatever a malformed file makes shapely raise
        raise HTTPException(400, f"That area could not be read as a shape: {e}") from None


def _name(text: Any) -> str:
    name = " ".join(str(text or "").split())
    if not name:
        raise ValueError("Give the site a name.")
    if len(name) > 120:
        raise ValueError("That name is too long. Keep it under 120 characters.")
    return name


def _cron(text: Any) -> str:
    cron = " ".join(str(text or "").split())
    rule = scheduler.trigger(cron)
    first = rule.get_next_fire_time(None, datetime.now(timezone.utc))
    if first is None:
        raise ValueError("That schedule never comes round.")
    second = rule.get_next_fire_time(first, first + timedelta(seconds=1))
    if second and second - first < timedelta(hours=1):
        raise ValueError("More often than once an hour gains nothing: a satellite comes by "
                         "every few days.")
    return cron


def _sources(chosen: Any, sensors: set[str]) -> list[str]:
    """The sources to ask, in order. A list somebody chose has to serve every sensor."""
    if not chosen:
        return list(dict.fromkeys(name for s in ("S2", "S1") if s in sensors
                                  for name in adapters.SOURCES[s]))
    if not isinstance(chosen, list):
        raise ValueError("adapter_preference must be a list of source names")
    unknown = [n for n in chosen if n not in adapters.ENDPOINTS]
    if unknown:
        raise ValueError(f"unknown adapter {unknown[0]}")
    served = {s for s, names in adapters.SOURCES.items() if set(names) & set(chosen)}
    if sensors - served:
        raise ValueError(f"The chosen sources {', '.join(chosen)} have no "
                         f"{' or '.join(sorted(sensors - served))} images, which these "
                         "methods need.")
    return chosen


def _orbit(chosen: list[dict], orbit: Any, direction: Any) -> tuple[int | None, str | None]:
    """Radar images may only be compared with others from the same orbit."""
    if orbit is None:
        if any(_needs_orbit(r) for r in chosen):
            raise ValueError("A radar method needs one relative orbit (s1_relative_orbit): "
                             "images from different orbits look at the ground from "
                             "different sides and cannot be compared.")
        return None, None
    if isinstance(orbit, bool) or not isinstance(orbit, int) or not 1 <= orbit <= 175:
        raise ValueError("A Sentinel-1 relative orbit is a whole number from 1 to 175.")
    direction = str(direction or "").upper() or None
    if direction not in (None, "ASCENDING", "DESCENDING"):
        raise ValueError("s1_pass_direction must be ASCENDING or DESCENDING")
    return orbit, direction


def _needs_orbit(recipe: dict) -> bool:
    return "S1" in (recipe["sensor"], recipe.get("secondary_sensor")) and \
        not DETECTORS[recipe["detector"]].spec.every_orbit


def _recipe(recipe_id: Any) -> dict:
    if recipe_id not in RECIPES:
        raise ValueError(f"unknown recipe {recipe_id}")
    return RECIPES[recipe_id]


def _settings_for(recipe: dict, given: dict, area_km2: float) -> dict:
    """Everything this method needs to know, from its defaults and what was given."""
    return recipes.check(recipe, {**recipe["defaults"], **given}, area_km2 * 1e6)


# --- the first screen, and events --------------------------------------------

@app.get(f"{V1}/overview")
def overview(c=Depends(con)):
    return status.overview(c)


@app.get(f"{V1}/events")
def events(c=Depends(con), site: str | None = None, method: str | None = None,
           review: str | None = None, state: str | None = None,
           severity: str | None = None, confidence: str | None = None,
           since: str | None = None, until: str | None = None, geometry: bool = False,
           sort: Literal["newest", "largest"] = "newest", limit: int = 50,
           cursor: str | None = None):
    """One entry per event, newest first unless ``sort`` says otherwise. ``review`` is waiting
    (for a verdict), early (one image shows it so far), new, true, false, unclear, acknowledged
    or decided; ``state`` is open or closed; ``since`` and ``until`` are days."""
    if cursor:
        last, _, number = cursor.rpartition("|")
        try:
            status.SORTS[sort][1](last), int(number)
        except ValueError:
            raise HTTPException(400, "That is not a cursor this list handed out.") from None
    return status.events(
        c, project_id=_project(c, site)["id"] if site else None, recipe_id=method,
        review=review, state=state, severity=severity, confidence=confidence, since=since,
        until=until, geometry=geometry, sort=sort, limit=max(1, min(limit, 500)),
        cursor=cursor)


@app.get(f"{V1}/alerts/{{uuid}}")
def alert_detail(uuid: str, c=Depends(con)):
    a = _find(c, "alert", uuid, "alert")
    run = c.execute("SELECT * FROM run WHERE id=?", (a["run_id"],)).fetchone()
    p = c.execute("SELECT uuid, name, status, aoi_geojson FROM project WHERE id=?",
                  (a["project_id"],)).fetchone()
    # The method that raised it, not whatever the site lists first.
    m = db.methodology(c, a["project_id"], a["methodology_id"])
    d = _row(a)
    d["run"] = _row(run)
    d["methodology"] = _row(m)
    d["recipe"] = _described(RECIPES.get(m["recipe_id"]))
    d["site"] = {"uuid": p["uuid"], "name": p["name"], "status": p["status"],
                 "aoi": json.loads(p["aoi_geojson"])}
    d["event"] = status.event(c, a["incident_id"]) if a["incident_id"] else None
    d["replaced_by"] = _replacement(c, a, run)
    return d


def _replacement(c, a, run) -> dict | None:
    """Re-scoring leaves old alerts as they were. A link in an old message should still
    lead to what is thought of that day now."""
    newer = c.execute("SELECT id, uuid FROM run WHERE methodology_id=? AND scene_id=? AND"
                      " id>? AND status IN ('ok','skipped') ORDER BY id DESC LIMIT 1",
                      (run["methodology_id"], run["scene_id"], run["id"])).fetchone()
    if not newer:
        return None
    here = json.loads(a["geometry_geojson"])
    same = next((x["uuid"] for x in c.execute(
        "SELECT uuid, geometry_geojson FROM alert WHERE run_id=? ORDER BY changed_area_m2"
        " DESC", (newer["id"],)) if geo.overlaps(json.loads(x["geometry_geojson"]), here)),
        None)
    return {"run": newer["uuid"], "alert": same}


class TriageIn(BaseModel):
    user_status: Literal["new", "acknowledged", "true", "false", "unclear"] | None = None
    user_note: str | None = Field(None, max_length=5000)


@app.patch(f"{V1}/alerts/{{uuid}}")
def triage(uuid: str, body: TriageIn, c=Depends(con)):
    """The verdict and the note belong to the event, so every alert of it shows them. A verdict
    on an alert is refused if the event has changed since."""
    _find(c, "alert", uuid, "alert")
    if alerting.decide(c, [uuid], body.user_status, body.user_note)[1]:
        raise HTTPException(409, "There is news about this event that came after what you looked "
                                 "at, so your verdict was not saved. Please look again.")
    return alert_detail(uuid, c)


@app.post(f"{V1}/alerts/{{uuid}}/photographs", status_code=202)
def look_for_photographs(uuid: str, c=Depends(con)):
    """Search the archive of photographs for a change that radar found. New alerts are
    looked up on their own; this is for older ones, and for asking again."""
    a = _find(c, "alert", uuid, "alert")
    m = db.methodology(c, a["project_id"], a["methodology_id"])
    if RECIPES.get(m["recipe_id"], {}).get("sensor") != "S1" or not a["incident_id"]:
        raise HTTPException(409, "This change was found on photographs, and its page shows "
                                 "them.")
    photographs.queue(c, a["project_id"], a["id"])
    return alert_detail(uuid, c)


class BulkTriageIn(BaseModel):
    uuids: list[str] = Field(max_length=5000)
    user_status: Literal["new", "acknowledged", "true", "false", "unclear"]


@app.post(f"{V1}/alerts/triage")
def triage_bulk(body: BulkTriageIn, c=Depends(con)):
    """One decision about several events at once, each named by one of its alerts. ``outdated``
    lists the alerts whose event has changed since, so that it needs another look."""
    n, outdated = alerting.decide(c, body.uuids, body.user_status)
    return {"ok": True, "updated": n, "outdated": outdated}


@app.get(f"{V1}/projects/{{uuid}}/alerts")
def alerts(uuid: str, c=Depends(con), limit: int = 100, cursor: int | None = None):
    p = _project(c, uuid)
    return _page(c, "SELECT * FROM alert WHERE project_id=?", (p["id"],), limit, cursor)


# --- an area, before it is a site --------------------------------------------

class AoiIn(BaseModel):
    aoi_geojson: dict


@app.post(f"{V1}/aoi/preview")
def aoi_preview(body: AoiIn):
    """The area as Snitch reads it, and whether it is one it can watch."""
    aoi = _area(body.aoi_geojson)
    ground = adapters.frame_km2(aoi)
    # Radar takes less, but some radar methods read the land around the site as well.
    around = adapters.frame_km2(aoi, max(d.spec.surroundings_px for d in DETECTORS.values()))
    gb = adapters.GB_PER_1000_KM2
    return {"aoi": aoi, "area_km2": geo.area_km2(aoi), "slow": ground > SLOW_KM2,
            "memory_gb": round(max(ground * gb["S2"], around * gb["S1"]) / 1000, 1),
            "too_large": adapters.too_large(ground), "analysis_crs": geo.utm_crs(aoi)}


@app.post(f"{V1}/aoi/supply")
def aoi_supply(body: AoiIn):
    """How often the satellites really see this area, and from which radar orbits."""
    aoi, out = _area(body.aoi_geojson), {"errors": {}}
    with ThreadPoolExecutor(2) as pool:
        asked = {"optical": pool.submit(_optical_supply, aoi),
                 "radar": pool.submit(_radar_supply, aoi)}
        for name, answer in asked.items():
            try:
                out[name] = answer.result()
            except Exception as e:  # noqa: BLE001
                out[name], out["errors"][name] = None, fetch.why(e)
    return out


def _optical_supply(aoi: dict) -> dict:
    end = datetime.now(timezone.utc)
    source = adapters.first_healthy(adapters.SOURCES["S2"], "S2")
    looks = adapters.acquisitions(source.search(
        aoi, end - timedelta(days=365), end, collection=adapters.COLLECTIONS["S2"],
        max_cloud=100), aoi)
    # The cloud figure is for a tile of 110 km, so this is an estimate for the site.
    clear = [s for s in looks if (s.cloud_cover or 0) < 50]
    return {"source": source.name, "images_per_year": len(looks),
            "clear_per_year": len(clear)}


def _radar_supply(aoi: dict) -> dict:
    if not config.get("adapters.planetary.enabled", True):
        raise RuntimeError("The only source of radar images is switched off under Settings.")
    end = datetime.now(timezone.utc)
    passes = defaultdict(list)
    for s in adapters.get_adapter("planetary").search(
            aoi, end - timedelta(days=90), end, collection=adapters.COLLECTIONS["S1"]):
        if s.relative_orbit is not None:
            passes[s.relative_orbit, s.pass_direction].append(s)
    orbits = []
    for (orbit, direction), scenes in passes.items():
        looks = adapters.acquisitions(scenes, aoi)
        orbits.append({"relative_orbit": orbit, "pass_direction": direction,
                       "images_per_90_days": len(looks),
                       "covers": round(median(geo.coverage(s.footprints, aoi)
                                              for s in looks), 2)})
    # An orbit that only shows half the site is no use, however often it comes by.
    orbits.sort(key=lambda o: (-(o["covers"] >= 0.95), -o["images_per_90_days"],
                               -o["covers"], o["relative_orbit"]))
    return {"source": "planetary", "orbits": orbits}


# --- sites -------------------------------------------------------------------

class MethodIn(BaseModel):
    recipe_id: str
    params: dict = Field(default_factory=dict)


class SiteIn(BaseModel):
    name: str
    description: str | None = None
    aoi_geojson: dict
    #: What to watch for. ``methods`` gives each its own settings; the other two forms name
    #: one recipe, or several that share ``params``.
    methods: list[MethodIn] | None = None
    recipe_id: str | None = None
    recipe_ids: list[str] | None = None
    params: dict = Field(default_factory=dict)
    adapter_preference: list[str] | None = None
    s1_relative_orbit: int | None = None
    s1_pass_direction: str | None = None
    schedule_cron: str | None = None
    #: Start watching at once instead of leaving a draft.
    start: bool = False


def _wanted(p: SiteIn) -> list[tuple[dict, dict]]:
    """(recipe, settings given for it) for every method asked for."""
    if p.methods:
        chosen = {m.recipe_id: m.params for m in p.methods}
        return [(_recipe(r), given) for r, given in chosen.items()]
    ids = list(dict.fromkeys(p.recipe_ids or ([p.recipe_id] if p.recipe_id else [])))
    if not ids:
        raise ValueError("Choose at least one thing to watch for.")
    chosen = [_recipe(r) for r in ids]
    nowhere = sorted(k for k in p.params if not any(k in r["defaults"] for r in chosen))
    if nowhere:
        raise ValueError(f"None of these methods has a setting called {', '.join(nowhere)}.")
    if len(chosen) > 1 and "threshold" in p.params:
        raise ValueError("Each method measures something else, so they cannot share one "
                         "threshold. Give each its own under `methods`.")
    return [(r, {k: v for k, v in p.params.items() if k in r["defaults"]}) for r in chosen]


@app.get(f"{V1}/projects")
def list_projects(c=Depends(con), limit: int = 50, cursor: int | None = None):
    page = _page(c, "SELECT * FROM project WHERE status!='deleted'", (), limit, cursor)
    for p in page["items"]:
        p["methodologies"] = [_row(m) for m in db.ensure_methodologies(c, p["id"])]
    return page


@app.post(f"{V1}/projects", status_code=201)
def create_project(p: SiteIn, c=Depends(con)):
    aoi = _area(p.aoi_geojson)
    area = geo.area_km2(aoi)
    if no := adapters.too_large(adapters.frame_km2(aoi)):
        raise HTTPException(400, no)

    def checked():
        wanted = _wanted(p)
        chosen = [r for r, _ in wanted]
        return (_name(p.name), [(r, _settings_for(r, given, area))
                                for r, given in wanted],
                _orbit(chosen, p.s1_relative_orbit, p.s1_pass_direction),
                _sources(p.adapter_preference, {r["sensor"] for r in chosen}),
                _cron(p.schedule_cron or geo.suggest_cron(aoi, chosen[0]["sensor"])))
    name, wanted, (orbit, direction), sources, cron = _asked(checked)
    now, uuid, (first, params) = db.now(), db.new_uuid(), wanted[0]
    with db.transaction(c):
        pid = c.execute(
            "INSERT INTO project(uuid,name,description,aoi_geojson,aoi_area_km2,"
            "analysis_crs,recipe_id,recipe_version,params_json,adapter_preference,"
            "s1_relative_orbit,s1_pass_direction,schedule_cron,status,created_at,"
            "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'draft',?,?)",
            (uuid, name, p.description, json.dumps(aoi), area, geo.utm_crs(aoi),
             first["id"], first["version"], json.dumps(params), json.dumps(sources), orbit,
             direction, cron, now, now)).lastrowid
        for r, settings in wanted:
            _add_method(c, pid, r, settings)
    if p.start:
        _start(c, _project(c, uuid))
    return get_project(uuid, c)


def _add_method(c, project_id: int, recipe: dict, params: dict) -> int:
    t = db.now()
    return c.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,params_json,"
        "status,created_at,updated_at) VALUES (?,?,?,?,'on',?,?)",
        (project_id, recipe["id"], recipe["version"], json.dumps(params), t, t)).lastrowid


@app.get(f"{V1}/projects/{{uuid}}")
def get_project(uuid: str, c=Depends(con)):
    p = _project(c, uuid)
    d = _row(p)
    ms = [_row(m) for m in db.ensure_methodologies(c, p["id"])]
    d["methodologies"] = ms
    # What describes one method describes the first, for clients that know only one.
    for k in ("recipe_id", "recipe_version", "params", "baseline_start", "baseline_end",
              "baseline_artifact_id"):
        d[k] = ms[0][k]
    stopped = next((g for g in status.problems(c) if g["code"] in status.STOPPED), None)
    return {**d, **status.site(c, p, stopped)}


@app.patch(f"{V1}/projects/{{uuid}}")
def patch_project(uuid: str, body: dict, c=Depends(con)):
    p = _project(c, uuid)
    known = {"name", "description", "schedule_cron", "adapter_preference",
             "s1_relative_orbit", "s1_pass_direction"}
    if set(body) - known:
        what = ", ".join(sorted(set(body) - known))
        raise HTTPException(400, f"{what} cannot be changed here. Settings of a method are "
                                 "changed under its methodology, and /reanalyse applies "
                                 "them to the past.")
    chosen = _recipes(c, p)

    def checked() -> dict:
        new = {}
        if "name" in body:
            new["name"] = _name(body["name"])
        if "description" in body:
            new["description"] = str(body["description"] or "").strip() or None
        if "schedule_cron" in body:
            new["schedule_cron"] = _cron(body["schedule_cron"])
        if "adapter_preference" in body:
            new["adapter_preference"] = json.dumps(_sources(
                body["adapter_preference"], {r["sensor"] for r in chosen}))
        if "s1_relative_orbit" in body or "s1_pass_direction" in body:
            orbit = body.get("s1_relative_orbit", p["s1_relative_orbit"])
            new["s1_relative_orbit"], new["s1_pass_direction"] = _orbit(
                chosen, orbit, body.get("s1_pass_direction") if orbit !=
                p["s1_relative_orbit"] else
                body.get("s1_pass_direction", p["s1_pass_direction"]))
        return new
    new = _asked(checked)
    if new:
        c.execute(f"UPDATE project SET {','.join(f'{k}=?' for k in new)}, updated_at=?"
                  " WHERE id=?", (*new.values(), db.now(), p["id"]))
    if new.get("s1_relative_orbit", p["s1_relative_orbit"]) != p["s1_relative_orbit"]:
        _forget_radar(c, p)
    if "schedule_cron" in new:
        db.resolve(c, p["id"], "SCHEDULE_INVALID")
    return get_project(uuid, c)


def _forget_radar(c, p) -> None:
    """What was normal seen from the old orbit says nothing about the new one."""
    for m in db.ensure_methodologies(c, p["id"]):
        if m["recipe_id"] in RECIPES and _needs_orbit(RECIPES[m["recipe_id"]]):
            c.execute("UPDATE project_methodology SET baseline_artifact_id=NULL,"
                      " backtest_baseline_id=NULL, baseline_start=NULL, baseline_end=NULL,"
                      " baseline_error=NULL, baseline_attempted_at=NULL, updated_at=?"
                      " WHERE id=?", (db.now(), m["id"]))
            db.resolve(c, p["id"], "BASELINE_TOO_SHORT", "RADAR_MISSING",
                       key=m["recipe_id"])
    db.resolve(c, p["id"], "ORBIT_MISMATCH")
    if p["status"] == "active":
        scheduler.check_now(c, p["id"])


# --- watching ----------------------------------------------------------------

def _start(c, p) -> None:
    c.execute("UPDATE project SET status='active', updated_at=? WHERE id=?",
              (db.now(), p["id"]))
    scheduler.check_now(c, p["id"])


@app.post(f"{V1}/projects/{{uuid}}/activate")
def activate(uuid: str, c=Depends(con)):
    """Start watching, or go on after a pause. The first check happens right away; it learns
    what is normal first where that is still to be done."""
    _start(c, _project(c, uuid))
    return get_project(uuid, c)


@app.post(f"{V1}/projects/{{uuid}}/pause")
def pause(uuid: str, c=Depends(con)):
    p = _project(c, uuid)
    c.execute("UPDATE project SET status='paused', updated_at=? WHERE id=?",
              (db.now(), p["id"]))
    c.execute("DELETE FROM job WHERE project_id=? AND kind='poll' AND status='queued'",
              (p["id"],))
    return get_project(uuid, c)


@app.delete(f"{V1}/projects/{{uuid}}", status_code=204)
def soft_delete(uuid: str, c=Depends(con)):
    """The site disappears and is no longer watched. What was recorded stays on disk."""
    p = _project(c, uuid)
    c.execute("UPDATE project SET status='deleted', updated_at=? WHERE id=?",
              (db.now(), p["id"]))
    c.execute("DELETE FROM job WHERE project_id=? AND status='queued'", (p["id"],))
    return Response(status_code=204)


@app.post(f"{V1}/projects/{{uuid}}/run-now", status_code=202)
def run_now(uuid: str, c=Depends(con)):
    return {"job_id": scheduler.check_now(c, _project(c, uuid)["id"])}


@app.get(f"{V1}/projects/{{uuid}}/jobs")
def project_jobs(uuid: str, c=Depends(con), limit: int = 5):
    """Background work for this site: what is running, then the newest."""
    p = _project(c, uuid)
    return {"items": [_row(r) for r in c.execute(
        "SELECT * FROM job WHERE project_id=? ORDER BY status='leased' DESC, id DESC LIMIT ?",
        (p["id"], max(1, min(limit, 100))))]}


# --- methods -------------------------------------------------------------------

@app.get(f"{V1}/projects/{{uuid}}/methodologies")
def list_methodologies(uuid: str, c=Depends(con)):
    return {"items": status.methods(c, _project(c, uuid)["id"])}


class AddMethodIn(MethodIn):
    #: For the first radar method of a site that so far had none.
    s1_relative_orbit: int | None = None
    s1_pass_direction: str | None = None


@app.post(f"{V1}/projects/{{uuid}}/methodologies", status_code=201)
def add_methodology(uuid: str, body: AddMethodIn, c=Depends(con)):
    """Watch the same ground for something else as well. The new method first learns on its
    own what is normal; the others carry on."""
    p = _project(c, uuid)
    have = _recipes(c, p)
    sources = json.loads(p["adapter_preference"])

    def checked():
        recipe = _recipe(body.recipe_id)
        orbit = _orbit([recipe], p["s1_relative_orbit"] or body.s1_relative_orbit,
                       p["s1_pass_direction"] if p["s1_relative_orbit"] else
                       body.s1_pass_direction)
        sensors = {r["sensor"] for r in have}
        # A list that Snitch made grows with the site. One that somebody made does not.
        chosen = None if sources == _sources(None, sensors) else sources
        return (recipe, _settings_for(recipe, body.params, p["aoi_area_km2"]), orbit,
                _sources(chosen, sensors | {recipe["sensor"]}))
    recipe, params, (orbit, direction), sources = _asked(checked)
    if recipe in have:
        raise HTTPException(409, f"This site already watches for that "
                                 f"({recipe['display_name']}).")
    with db.transaction(c):
        c.execute("UPDATE project SET adapter_preference=?, s1_relative_orbit=?,"
                  " s1_pass_direction=?, updated_at=? WHERE id=?",
                  (json.dumps(sources), orbit or p["s1_relative_orbit"],
                   direction or p["s1_pass_direction"], db.now(), p["id"]))
        mid = _add_method(c, p["id"], recipe, params)
    if p["status"] == "active":
        scheduler.check_now(c, p["id"], mid)
    return next(m for m in status.methods(c, p["id"]) if m["id"] == mid)


class MethodPatchIn(BaseModel):
    params: dict = Field(default_factory=dict)
    #: Where a new threshold comes from: the look at past images, or somebody's own mind.
    source: Literal["calibrated", "manual"] = "manual"
    #: Apply the new settings to past images too, so old and new results compare.
    rescore: bool = False
    #: Off keeps the history and looks at nothing new.
    on: bool | None = None


@app.patch(f"{V1}/projects/{{uuid}}/methodologies/{{methodology_id}}")
def patch_methodology(uuid: str, methodology_id: int, body: MethodPatchIn, c=Depends(con)):
    p = _project(c, uuid)
    m = _methodology(c, p, methodology_id)
    if body.on is False:
        _others_are_on(c, p, m)
    out = (_change(c, p, m, body.params, body.source, body.rescore)
           if body.params or body.rescore else {"job_id": None, "relearning": False})
    if body.on is not None and body.on != (m["status"] != db.OFF):
        c.execute("UPDATE project_methodology SET status=?, updated_at=? WHERE id=?",
                  ("on" if body.on else db.OFF, db.now(), m["id"]))
        db.drop_orphans(c, p["id"])
        if body.on and p["status"] == "active":
            scheduler.check_now(c, p["id"], m["id"])
    return {**next(x for x in status.methods(c, p["id"]) if x["id"] == m["id"]), **out}


def _others_are_on(c, p, m) -> None:
    """A site without any method that is on looks like one where nothing happens."""
    if not any(x["id"] != m["id"] and x["status"] != db.OFF
               for x in db.ensure_methodologies(c, p["id"])):
        raise HTTPException(400, "This is the only method that is on. Switch another one on "
                                 "first, or pause the site.")


def _change(c, p, m, given: dict, source: str, rescore: bool) -> dict:
    """New settings for a method. They count from the next image on; ``rescore`` applies
    them to the past as well. A setting that shaped what was learned always does both, or
    the record would name a setting that was never used."""
    recipe = RECIPES[m["recipe_id"]]
    given = _asked(recipes.check, recipe, given, p["aoi_area_km2"] * 1e6)
    schema = DETECTORS[recipe["detector"]].spec.param_schema
    learned = bool(m["baseline_artifact_id"])
    with db.transaction(c):
        now = json.loads(c.execute("SELECT params_json FROM project_methodology WHERE id=?",
                                   (m["id"],)).fetchone()["params_json"])
        changed = _changed(recipe, now, given, source)
        if changed:
            c.execute("UPDATE project_methodology SET params_json=?, updated_at=? WHERE id=?",
                      (json.dumps({**now, **changed}), db.now(), m["id"]))
        shaping = any(schema.get(k, {}).get("refit") for k in changed)
        relearn = shaping and (learned or bool(m["backtest_baseline_id"]))
        job = _rescore(c, p, m, relearn) if relearn or rescore else None
        if shaping and not learned:     # this may be just what kept it from learning
            c.execute("UPDATE project_methodology SET baseline_error=NULL,"
                      " baseline_attempted_at=NULL WHERE id=?", (m["id"],))
            db.resolve(c, p["id"], "BASELINE_TOO_SHORT", key=recipe["id"])
    if shaping and not learned and p["status"] == "active" and m["status"] != db.OFF:
        scheduler.check_now(c, p["id"], m["id"])
    return {"job_id": job, "relearning": relearn}


def _changed(recipe: dict, now: dict, given: dict, source: str) -> dict:
    changed = {k: v for k, v in given.items() if now.get(k) != v}
    if "threshold" in given and ("threshold" in changed or source == "calibrated"):
        default = given["threshold"] == recipe["defaults"].get("threshold") and \
            source != "calibrated"
        changed["threshold"] = given["threshold"]
        changed["threshold_provenance"] = {
            "source": "default" if default else source, "at": db.now(), "default_kind": (
                recipe.get("default_provenance", {}).get("threshold") if default else None)}
    return changed


def _rescore(c, p, m, relearn: bool) -> int:
    """It goes by the settings as they are when it begins, so one that has not begun yet
    does for everything saved until then. One that is running does not."""
    for job in c.execute("SELECT id, payload_json FROM job WHERE kind='reanalyse' AND"
                         " project_id=? AND status='queued'", (p["id"],)).fetchall():
        waiting = json.loads(job["payload_json"])
        if waiting.get("methodology_id") == m["id"]:
            if relearn:
                c.execute("UPDATE job SET payload_json=? WHERE id=?",
                          (json.dumps({**waiting, "relearn": True}), job["id"]))
            return job["id"]
    return db.enqueue(c, "reanalyse", {"project_id": p["id"], "methodology_id": m["id"],
                                       "relearn": relearn}, p["id"])


class RehearseIn(BaseModel):
    params: dict = Field(default_factory=dict)


@app.post(f"{V1}/projects/{{uuid}}/methodologies/{{methodology_id}}/rehearse")
def rehearse(uuid: str, methodology_id: int, body: RehearseIn, c=Depends(con)):
    """How many events other settings would have reported on the images scored so far, beside
    the current ones. The alert rules run over the stored scores; nothing is written and
    nobody is told."""
    from . import pipeline
    p = _project(c, uuid)
    m = _methodology(c, p, methodology_id)
    recipe, now = RECIPES[m["recipe_id"]], json.loads(m["params_json"])
    given = _asked(recipes.check, recipe, body.params, p["aoi_area_km2"] * 1e6)
    changed = {k: v for k, v in given.items() if now.get(k) != v}
    rules = {k: v for k, v in changed.items() if k in pipeline.RULES}
    out = pipeline.rehearse(c, p, m, now, *([{**now, **rules}] if rules else []))
    results = out.pop("results")
    return {**out, "now": results[0], "then": results[-1], "not_shown": [
        s["label"] for s in recipes.settings(recipe) if s["key"] in changed.keys() - rules]}


@app.delete(f"{V1}/projects/{{uuid}}/methodologies/{{methodology_id}}", status_code=204)
def remove_methodology(uuid: str, methodology_id: int, c=Depends(con)):
    p = _project(c, uuid)
    m = _methodology(c, p, methodology_id)
    _others_are_on(c, p, m)
    if c.execute("SELECT 1 FROM run WHERE methodology_id=? LIMIT 1", (m["id"],)).fetchone():
        raise HTTPException(409, "This method has results on record, which would be lost. "
                                 "Switch it off instead.")
    with db.transaction(c):
        for job in c.execute("SELECT id, payload_json FROM job WHERE project_id=? AND"
                             " status='queued'", (p["id"],)).fetchall():
            if json.loads(job["payload_json"]).get("methodology_id") == m["id"]:
                c.execute("DELETE FROM job WHERE id=?", (job["id"],))
        c.execute("DELETE FROM project_methodology WHERE id=?", (m["id"],))
        db.drop_orphans(c, p["id"])
    return Response(status_code=204)


@app.post(f"{V1}/projects/{{uuid}}/methodologies/{{methodology_id}}/relearn",
          status_code=202)
def relearn(uuid: str, methodology_id: int, c=Depends(con)):
    """Learn afresh what is normal here, from the years up to now. Watching goes on with
    what was learned before until that is done."""
    p = _project(c, uuid)
    m = _methodology(c, p, methodology_id)
    if not DETECTORS[RECIPES[m["recipe_id"]]["detector"]].spec.needs_baseline:
        raise HTTPException(400, "This method compares images directly and learns nothing "
                                 "beforehand.")
    if not db.pending(c, "baseline", p["id"], methodology_id=m["id"]):
        db.enqueue(c, "baseline", {"project_id": p["id"], "methodology_id": m["id"],
                                   "then_poll": p["status"] == "active"}, p["id"])
    return {"ok": True}


# --- looking back --------------------------------------------------------------

@app.post(f"{V1}/projects/{{uuid}}/backtest", status_code=202)
def start_backtest(uuid: str, years: int | None = None, methodology: int | None = None,
                   c=Depends(con)):
    """Try the method on past images, to see what it would have reported: over so many years,
    or else since the start of the fighting, and over three years where there is none. A large
    area is slow, not wrong, so it gets a warning and not a refusal."""
    p = _project(c, uuid)
    m = _methodology(c, p, methodology)
    war = json.loads(m["params_json"]).get("war_start")
    if years is None and not war:
        years = 3
    if years is not None and not 1 <= years <= 8:
        raise HTTPException(400, "Look back between 1 and 8 years. Sentinel-2 has images "
                                 "since 2017.")
    warning = None
    ground = adapters.frame_km2(json.loads(p["aoi_geojson"]))
    if ground > SLOW_KM2:
        span = years or (datetime.now() - datetime.fromisoformat(war[:10])).days / 365
        warning = (f"The rectangle around this site is {ground:,.0f} km². Looking back that far "
                   f"over it will take about {max(ground * span / 900, 1):.0f} hours. New images "
                   "go first in the meantime.")
    waiting = c.execute("SELECT id FROM job WHERE kind='backtest' AND project_id=? AND"
                        " status IN ('queued','leased') AND"
                        " json_extract(payload_json,'$.methodology_id')=?",
                        (p["id"], m["id"])).fetchone()
    if waiting:
        return {"job_id": waiting["id"], "warning": warning}
    # A site that is being watched goes on being watched.
    c.execute("UPDATE project SET status='calibrating', updated_at=? WHERE id=? AND"
              " status='draft'", (db.now(), p["id"]))
    return {"job_id": db.enqueue(c, "backtest", {"project_id": p["id"],
                                                 "methodology_id": m["id"],
                                                 "years": years}, p["id"]),
            "warning": warning}


@app.get(f"{V1}/projects/{{uuid}}/backtest")
def backtest_status(uuid: str, methodology: int | None = None, c=Depends(con)):
    """How far the look back is, and what it found so far."""
    p = _project(c, uuid)
    m = _methodology(c, p, methodology)
    job = c.execute("SELECT * FROM job WHERE kind='backtest' AND project_id=? AND"
                    " COALESCE(json_extract(payload_json,'$.methodology_id'),?)=?"
                    " ORDER BY id DESC LIMIT 1", (p["id"], m["id"], m["id"])).fetchone()
    runs = status.history(c, m["id"])
    return {"job": _row(job) if job else None, "runs": runs,
            "n_runs": sum(r["kind"] == "backtest" for r in runs)}


class ThresholdIn(BaseModel):
    threshold: float
    source: Literal["calibrated", "default", "manual"] = "calibrated"


@app.post(f"{V1}/projects/{{uuid}}/threshold")
def set_threshold(uuid: str, body: ThresholdIn, methodology: int | None = None,
                  c=Depends(con)):
    p = _project(c, uuid)
    m = _methodology(c, p, methodology)
    if body.source == "default":
        body.threshold = RECIPES[m["recipe_id"]]["defaults"]["threshold"]
    _change(c, p, m, {"threshold": body.threshold},
            "calibrated" if body.source == "calibrated" else "manual", rescore=False)
    return get_project(uuid, c)


@app.post(f"{V1}/projects/{{uuid}}/reanalyse", status_code=202)
def reanalyse(uuid: str, body: dict | None = None, methodology: int | None = None,
              c=Depends(con)):
    """Score every past image again, with new settings if any are given. Old results are
    kept and marked as replaced."""
    p = _project(c, uuid)
    m = _methodology(c, p, methodology)
    return {"job_id": _change(c, p, m, body or {}, "manual", rescore=True)["job_id"]}


# --- the record ------------------------------------------------------------------

@app.get(f"{V1}/projects/{{uuid}}/history")
def history(uuid: str, methodology: int | None = None, c=Depends(con)):
    """Every image a method looked at, with the result that counts, oldest first."""
    p = _project(c, uuid)
    m = _methodology(c, p, methodology)
    return {"methodology_id": m["id"], "items": status.history(c, m["id"])}


@app.get(f"{V1}/projects/{{uuid}}/images")
def images(uuid: str, c=Depends(con), show: Literal["changed", "unseen"] | None = None,
           limit: int = 60, cursor: str | None = None):
    """Every image of a site with its picture and what each method made of it, newest
    first. ``show`` is changed or unseen."""
    return status.images(c, _project(c, uuid)["id"], show=show,
                         limit=max(1, min(limit, 500)), cursor=cursor)


@app.get(f"{V1}/projects/{{uuid}}/observations")
def observations(uuid: str, c=Depends(con), limit: int = 200, cursor: int | None = None):
    p = _project(c, uuid)
    return _page(c, "SELECT * FROM observation WHERE project_id=?", (p["id"],),
                 limit, cursor)


@app.get(f"{V1}/projects/{{uuid}}/runs")
def runs(uuid: str, c=Depends(con), limit: int = 200, cursor: int | None = None,
         methodology: int | None = None):
    """Every attempt as recorded, replaced ones included. ``/history`` has what counts."""
    p = _project(c, uuid)
    sql, args = "SELECT * FROM run WHERE project_id=?", (p["id"],)
    if methodology is not None:
        sql, args = sql + " AND methodology_id=?", (*args, methodology)
    return _page(c, sql, args, limit, cursor)


@app.get(f"{V1}/runs/{{uuid}}")
def run_detail(uuid: str, c=Depends(con)):
    r = _find(c, "run", uuid, "result")
    d = _row(r)
    p = c.execute("SELECT uuid, name, aoi_geojson FROM project WHERE id=?",
                  (r["project_id"],)).fetchone()
    d["site"] = {"uuid": p["uuid"], "name": p["name"], "aoi": json.loads(p["aoi_geojson"])}
    m = db.methodology(c, r["project_id"], r["methodology_id"])
    d["recipe"] = _described(RECIPES.get(m["recipe_id"]))
    d["alerts"] = [_row(a) for a in c.execute(
        "SELECT uuid, severity, confidence, reason, changed_area_m2, new_area_m2,"
        " user_status, incident_id, geometry_geojson FROM alert WHERE run_id=?"
        " ORDER BY changed_area_m2 DESC", (r["id"],))]
    newer = c.execute("SELECT uuid FROM run WHERE methodology_id=? AND scene_id=? AND id>?"
                      " AND status IN ('ok','skipped') ORDER BY id DESC LIMIT 1",
                      (r["methodology_id"], r["scene_id"], r["id"])).fetchone()
    d["replaced_by"] = newer["uuid"] if newer else None
    o = c.execute("SELECT * FROM observation WHERE id=?",
                  (r["target_observation_id"],)).fetchone()
    d["image"] = _row(o) if o else None
    if o:
        d["image"]["picture"] = status.picture(o["picture_json"])
        d["image"]["source"] = adapters.title(o["adapter"])
    learned = c.execute(
        "SELECT COUNT(*) n, MIN(sensed_at) first, MAX(sensed_at) last FROM observation"
        " WHERE id IN (SELECT value FROM json_each(?))",
        (r["reference_observation_ids"] or "[]",)).fetchone()
    d["learned_from"] = dict(learned) if learned["n"] else None
    layers = ((d.get("summary") or {}).get("aux") or {}).get("mask_layers") or {}
    #: What hid part of the site, one raster per reason. Two masks of an earlier version have
    #: the same name, because Sentinel-2's own map stood in for both.
    named: dict[str, int] = {}
    for name, i in layers.items():
        named.setdefault(masks.CAUSES.get(name, name), i)
    d["masks"] = [{"id": i, "label": label} for label, i in named.items()]
    d["hidden"] = _hidden(d.get("summary") or {})
    if d.get("summary"):
        d["summary"]["no_alert_reason_text"] = explain.quiet(d["summary"])
    for name, sign, order in (("previous", "<", "DESC"), ("next", ">", "ASC")):
        near = c.execute(
            "SELECT uuid, sensed_at FROM run WHERE methodology_id=? AND status IN"
            f" ('ok','skipped') AND sensed_at{sign}? AND {db.live_run()}"
            f" ORDER BY sensed_at {order} LIMIT 1",
            (r["methodology_id"], r["sensed_at"])).fetchone()
        d[name] = dict(near) if near else None
    return d


@app.get(f"{V1}/runs/{{uuid}}/changed")
def run_changed(uuid: str, c=Depends(con)):
    """Where the ground differed from normal on this image."""
    from . import pipeline
    return {"run": uuid,
            "geometry": pipeline.changed_ground(c, _find(c, "run", uuid, "result"))}


def _hidden(summary: dict) -> list[dict]:
    """What kept part of the site from being judged, and how much of it, largest first. That
    includes ground the method never judges, of which ``valid_fraction`` knows nothing."""
    counted: dict[str, int] = {}
    for k, n in (summary.get("mask_summary") or {}).items():
        if n:
            label = masks.CAUSES.get(k, k)
            counted[label] = counted.get(label, 0) + n
    judged = (summary.get("valid_fraction") or 0) * summary.get("scoreable_fraction", 1.0)
    unseen, total = 1 - judged, sum(counted.values())
    return [{"label": label, "share": unseen * n / total}
            for label, n in sorted(counted.items(), key=lambda kv: -kv[1])]


# --- problems ----------------------------------------------------------------------

@app.get(f"{V1}/diagnostics")
def diagnostics(c=Depends(con), limit: int = 100, cursor: int | None = None,
                severity: str | None = None, code: str | None = None,
                project: str | None = None, acknowledged: bool | None = None):
    sql, args = "SELECT * FROM diagnostic WHERE 1=1", []
    for condition, value in (("severity=?", severity), ("code=?", code),
                             ("acknowledged=?", None if acknowledged is None else
                              int(acknowledged)),
                             ("project_id=(SELECT id FROM project WHERE uuid=?)", project)):
        if value is not None:
            sql, args = f"{sql} AND {condition}", [*args, value]
    return _page(c, sql, tuple(args), limit, cursor)


@app.get(f"{V1}/diagnostics/summary")
def diagnostics_summary(c=Depends(con), project: str | None = None):
    """What is wrong now: one entry per fault and site, however often it was noted."""
    return {"items": status.problems(c, _project(c, project)["id"] if project else None)}


class AcknowledgeIn(BaseModel):
    ids: list[int] | None = None
    code: str | None = None
    project: str | None = None


@app.post(f"{V1}/diagnostics/acknowledge")
def acknowledge_many(body: AcknowledgeIn, c=Depends(con)):
    """Stop showing these. One that is still true comes back if it clears and returns. What
    keeps a site from being watched is left as it is: that ends when it is over."""
    if not body.ids and not body.code:
        raise HTTPException(400, "Say which: `ids`, or a `code`.")
    sql, args = ("UPDATE diagnostic SET acknowledged=1 WHERE acknowledged=0"
                 " AND severity!='error'"), []
    if body.ids:
        sql += f" AND id IN ({','.join('?' * len(body.ids))})"
        args += body.ids
    if body.code:
        sql, args = sql + " AND code=? AND resolved_at IS NULL", [*args, body.code]
    if body.project:
        sql, args = sql + " AND project_id=?", [*args, _project(c, body.project)["id"]]
    return {"ok": True, "acknowledged": c.execute(sql, args).rowcount}


@app.post(f"{V1}/diagnostics/{{diag_id}}/acknowledge")
def acknowledge(diag_id: int, c=Depends(con)):
    d = c.execute("SELECT severity FROM diagnostic WHERE id=?", (diag_id,)).fetchone()
    if not d:
        raise HTTPException(404, "There is no such problem.")
    if d["severity"] == "error":
        raise HTTPException(409, "Because of this a change could go unnoticed. It disappears "
                                 "by itself when it is over.")
    c.execute("UPDATE diagnostic SET acknowledged=1 WHERE id=?", (diag_id,))
    return {"ok": True}


# --- what Snitch can look for ----------------------------------------------------------

@app.get(f"{V1}/recipes")
def list_recipes():
    return [_described(r) for r in RECIPES.values()]


def _described(recipe: dict | None) -> dict | None:
    """A recipe with its settings explained and what its numbers mean. None for a method
    that a later version no longer has."""
    if not recipe:
        return None
    spec = DETECTORS[recipe["detector"]].spec
    return {**recipe, "settings": recipes.settings(recipe), "units": spec.score_units,
            "polarity": spec.score_polarity, "semantics": spec.threshold_semantics,
            "needs_baseline": spec.needs_baseline, "needs_orbit": _needs_orbit(recipe),
            "days_apart": alerting.apart(spec.id).days, "proof": spec.proof}


@app.get(f"{V1}/detectors")
def list_detectors():
    return [asdict(d.spec) for d in DETECTORS.values()]


# --- settings --------------------------------------------------------------------------

@app.get(f"{V1}/config")
def get_config():
    keys = {}
    for name, s in config.SETTINGS.items():
        value, env = config.get(name), config.overridden(name)
        keys[name] = {
            # A credential is never returned, only whether there is one.
            "value": None if s.secret else value,
            "set": value not in (None, "") if s.secret else None,
            "default": None if s.secret else s.default, "type": s.type, "label": s.label,
            "help": s.help, "secret": s.secret,
            "choices": list(s.choices), "minimum": s.minimum, "maximum": s.maximum,
            "env": env,
            "readOnly": s.by_hand or env is not None}
    return {"path": config.saved_path(), "keys": keys}


class ConfigIn(BaseModel):
    values: dict[str, Any]


@app.put(f"{V1}/config")
def put_config(body: ConfigIn, request: Request, response: Response, c=Depends(con)):
    good, rejected = {}, {}
    for name, value in body.values.items():
        s = config.SETTINGS.get(name)
        if s and s.secret and isinstance(value, str) and not value.strip():
            continue                    # an empty write-only field means "keep it"
        try:
            good[name] = config.check(name, value)
        except ValueError as e:
            rejected[name] = str(e)
    for name, why in auth.shuts_out(request, good).items():
        rejected[name] = why
        del good[name]
    waiting = config.whole(good, rejected)
    if good:
        try:
            config.save(good)
        except OSError as e:
            raise HTTPException(500, f"{config.saved_path()} cannot be written: {e.strerror}. "
                                     "Nothing was changed.") from None
    if "ui.password" in good:
        auth.stay_in(request, response)
    if any(name.startswith("notifications.") for name in good):
        notify.hurry(c)
    if any(name.startswith("explanations.") for name in good):
        db.resolve(c, None, "VISION_MODEL")     # whether this one answers, the next alert shows
    return {"applied": sorted(good), "rejected": rejected,
            #: Nothing is wrong with these, but they belong to something that was refused.
            "waiting": waiting}


@app.get(f"{V1}/notifications")
def list_channels(c=Depends(con)):
    return {"items": status.channels(c)}


@app.post(f"{V1}/notifications/{{channel}}/test")
def test_channel(channel: str, c=Depends(con)):
    """Send a message now, to find out before it matters."""
    if channel not in notify.CHANNELS:
        raise HTTPException(404, "There is no such channel.")
    error = notify.test(c, channel)
    return {"ok": error is None, "error": error}


# --- is Snitch itself well? ---------------------------------------------------------------

@app.get(f"{V1}/health")
def health(c=Depends(con), check_adapters: bool = False):
    late = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="seconds")
    # Due and not picked up. A job put off on purpose is waiting, not stalled.
    stalled = c.execute("SELECT COUNT(*) n FROM job WHERE status='queued' AND"
                        " available_at<?", (late,)).fetchone()["n"]
    busy = c.execute("SELECT 1 FROM job WHERE status='leased' AND lease_expires_at>=?",
                     (db.now(),)).fetchone()
    wrong = [g for g in status.problems(c) if g["site"] is None]
    down = next((g for g in wrong if g["code"] in ("WORKER_DOWN", "WORKER_STUCK")), None)
    stalled = 0 if busy else stalled    # a busy worker gets to them in turn
    beats = {r["name"]: r["at"] for r in c.execute("SELECT name, at FROM heartbeat")}
    return {
        "ok": True,
        "queue": {r["status"]: r["n"] for r in c.execute(
            "SELECT status, COUNT(*) n FROM job GROUP BY status")},
        "worker": {"ok": not stalled and not down, "stalled_jobs": stalled,
                   "last_seen_at": beats.get("worker"),
                   "hint": down["message"] if down else
                   "Nothing has been picked up for over five minutes. Is the background "
                   "worker running? Start it with: python -m snitch.worker"
                   if stalled else None},
        "problems": wrong,
        "adapters": ([adapters.get_adapter(n).health() for n in adapters.ENDPOINTS
                      if config.get(f"adapters.{n}.enabled", True)]
                     if check_adapters else None),
        "credentials": config.credential_status(),
        "storage": {**artifacts.usage(c),
                    "gc_enabled": bool(config.get("storage.gc_enabled", False))},
        "projects": c.execute("SELECT COUNT(*) n FROM project WHERE status='active'"
                              ).fetchone()["n"]}


@app.get(f"{V1}/projects/{{uuid}}/health")
def project_health(uuid: str, c=Depends(con)):
    p = _project(c, uuid)
    last = c.execute("SELECT MAX(sensed_at) t FROM observation WHERE project_id=?"
                     " AND status='usable'", (p["id"],)).fetchone()["t"]
    days = None
    if last:
        at = datetime.fromisoformat(last.replace("Z", "+00:00"))
        days = (datetime.now(timezone.utc)
                - (at if at.tzinfo else at.replace(tzinfo=timezone.utc))).days
    return {"last_usable_observation": last, "days_since": days,
            "problems": status.problems(c, p["id"]), "next_poll": scheduler.next_check(c, p),
            "status": p["status"],
            "adapter_preference": json.loads(p["adapter_preference"])}


@app.post(f"{V1}/maintenance/gc")
def garbage_collect(c=Depends(con), dry_run: bool = True):
    if not dry_run and not config.get("storage.gc_enabled", False):
        raise HTTPException(400, "Deleting stored files is switched off "
                                 "(storage.gc_enabled).")
    return artifacts.gc(c, dry_run=dry_run)


# --- files ------------------------------------------------------------------------------

def _bundle(c, name: str, **what) -> FileResponse:
    from .export import build
    path = build(c, **what)
    return FileResponse(path, filename=name, media_type="application/zip",
                        background=BackgroundTask(os.remove, path))


@app.get(f"{V1}/projects/{{uuid}}/export")
def export_project(uuid: str, c=Depends(con)):
    _project(c, uuid)
    return _bundle(c, f"snitch_{uuid}.zip", project_uuid=uuid)


@app.get(f"{V1}/runs/{{uuid}}/export")
def export_run(uuid: str, c=Depends(con)):
    _find(c, "run", uuid, "result")
    return _bundle(c, f"snitch_run_{uuid}.zip", run_uuid=uuid)


@app.get(f"{V1}/alerts/{{uuid}}/export")
def export_alert(uuid: str, c=Depends(con)):
    _find(c, "alert", uuid, "alert")
    return _bundle(c, f"snitch_alert_{uuid}.zip", alert_uuid=uuid)


def _artifact(c, artifact_id: int) -> tuple[str, Any]:
    r = c.execute("SELECT * FROM artifact WHERE id=?", (artifact_id,)).fetchone()
    path = artifacts.local_path(c, artifact_id) if r else None
    if not path or not os.path.exists(path):
        raise HTTPException(404, "That file is not in the store.")
    return path, r


def _tagged(request: Request, sha: str, send) -> Response:
    """Browsers keep pictures, and ask whether they still hold: a number can be given to
    another file after the first was deleted."""
    headers = {"ETag": f'"{sha}"', "Cache-Control": "private, no-cache"}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    out = send()
    out.headers.update(headers)
    return out


@app.get(f"{V1}/artifacts/{{artifact_id}}/raw")
def artifact_raw(artifact_id: int, request: Request, c=Depends(con)):
    path, r = _artifact(c, artifact_id)
    return _tagged(request, r["sha256"],
                   lambda: FileResponse(path, media_type=r["media_type"]))


@app.get(f"{V1}/artifacts/{{artifact_id}}/overlay")
def artifact_overlay(artifact_id: int, c=Depends(con)):
    """Where on the map a stored raster belongs, and its picture."""
    import rasterio
    path, _ = _artifact(c, artifact_id)
    with rasterio.open(path) as src:
        corners = geo.corners(src.transform, src.shape, src.crs)
    return {"url": f"{V1}/artifacts/{artifact_id}/overlay.png", "coordinates": corners}


@app.get(f"{V1}/artifacts/{{artifact_id}}/overlay.png")
def artifact_overlay_png(artifact_id: int, request: Request, c=Depends(con)):
    path, r = _artifact(c, artifact_id)
    return _tagged(request, r["sha256"] + "-overlay", lambda: _mask_png(path))


def _mask_png(path: str) -> Response:
    import io
    import numpy as np
    import rasterio
    from PIL import Image
    with rasterio.open(path) as src:
        shrink = max(1.0, max(src.height, src.width) / 2048)
        shown = src.read(1, out_shape=(round(src.height / shrink), round(src.width / shrink)),
                         resampling=rasterio.enums.Resampling.nearest) >= 0.5
    rgba = np.zeros((*shown.shape, 4), "uint8")
    rgba[~shown] = (217, 164, 65, 150)
    out = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(out, format="PNG", optimize=True)
    return Response(out.getvalue(), media_type="image/png")


# --- the page itself -------------------------------------------------------------------------

_DIST = os.path.join(config.ROOT, "frontend", "dist")


@app.exception_handler(sqlite3.OperationalError)
async def _not_saved(_request: Request, exc: sqlite3.OperationalError):
    """Nothing is wrong with the request, so whoever sent it should not have to guess."""
    log.error("database error", exc_info=exc)
    return JSONResponse({"detail": f"{artifacts.too_little_room()} Nothing can be saved until "
                                   "there is more." if artifacts.too_little_room() else
                         "Snitch is busy and could not do this. Try again in a moment."
                         if "locked" in str(exc) else f"The database reports: {exc}."},
                        status_code=503)


@app.exception_handler(recipes.NoRecipe)
async def _no_recipe(_request: Request, exc: recipes.NoRecipe):
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.exception_handler(Exception)
async def _broken(_request: Request, exc: Exception):
    """The server writes the rest into its log."""
    return JSONResponse({"detail": f"This is a fault in Snitch ({type(exc).__name__}). Its log "
                                   "says where."}, status_code=500)


@app.exception_handler(StarletteHTTPException)
async def _not_found(request: Request, exc: StarletteHTTPException):
    """The address of a screen (/alerts/<uuid>) is not a file; the page finds its own way.
    A missing script is missing: answering it with the page would only hide that."""
    path = request.url.path
    if exc.status_code == 404 and request.method in ("GET", "HEAD") and os.path.isdir(_DIST) \
            and not path.startswith(("/api", "/assets")) and "." not in path.rpartition("/")[2]:
        return FileResponse(os.path.join(_DIST, "index.html"),
                            headers={"Cache-Control": "no-cache"})
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                        headers=getattr(exc, "headers", None))


class _Page(StaticFiles):
    """Scripts carry their content in their name and never change. The page that names them
    does, with every update."""

    def file_response(self, full_path, *args, **kw):
        out = super().file_response(full_path, *args, **kw)
        fixed = f"{os.sep}assets{os.sep}" in str(full_path)
        out.headers["Cache-Control"] = ("public, max-age=31536000, immutable" if fixed else
                                        "no-cache")
        return out


if os.path.isdir(_DIST):
    app.mount("/", _Page(directory=_DIST, html=True), name="frontend")
