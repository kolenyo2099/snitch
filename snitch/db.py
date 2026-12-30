"""SQLite schema, connection, and the job queue."""
import json, os, sqlite3, uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from .config import data_dir
from .log import log

# One resolution for every stored thing: the config layer handles SNITCH_DATA_DIR and the
# storage.data_dir key, so the database, artifacts and logs cannot end up in different
# trees depending on which module resolved the path first.
DATA_DIR = data_dir()
DB_PATH = os.path.join(DATA_DIR, "snitch.db")


def _adopt_legacy_files() -> None:
    """The app was named TerraWatch before 1.0; its files are renamed in place so an
    existing data directory is adopted instead of silently starting over. Runs at
    import, before any connection: a database renamed together with its -wal/-shm
    sidecars is a consistent snapshot as long as no writer has it open."""
    pairs = [
        (os.path.join(DATA_DIR, "terrawatch.db"), DB_PATH),
        (os.path.join(DATA_DIR, "terrawatch.db-wal"), DB_PATH + "-wal"),
        (os.path.join(DATA_DIR, "terrawatch.db-shm"), DB_PATH + "-shm"),
    ]
    for old, new in pairs:
        if os.path.exists(old) and not os.path.exists(new):
            os.replace(old, new)
            log.info("adopted legacy file", extra={"extra": {"from": old, "to": new}})


_adopt_legacy_files()

SCHEMA = """
CREATE TABLE IF NOT EXISTS project (
  id INTEGER PRIMARY KEY, uuid TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  description TEXT, aoi_geojson TEXT NOT NULL, aoi_area_km2 REAL NOT NULL,
  analysis_crs TEXT NOT NULL, recipe_id TEXT NOT NULL, recipe_version TEXT NOT NULL,
  params_json TEXT NOT NULL, adapter_preference TEXT NOT NULL,
  s1_relative_orbit INTEGER, s1_pass_direction TEXT, schedule_cron TEXT NOT NULL,
  status TEXT NOT NULL, baseline_start TEXT, baseline_end TEXT,
  baseline_artifact_id INTEGER REFERENCES artifact(id),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

-- What a project measures. A project may run several methodologies over the same
-- AOI at once; each keeps its own parameters, threshold and baseline, because a
-- baseline fitted for one detector means nothing to another.
CREATE TABLE IF NOT EXISTS project_methodology (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id),
  recipe_id TEXT NOT NULL, recipe_version TEXT NOT NULL, params_json TEXT NOT NULL,
  baseline_start TEXT, baseline_end TEXT,
  baseline_artifact_id INTEGER REFERENCES artifact(id),
  status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(project_id, recipe_id));

CREATE TABLE IF NOT EXISTS artifact (
  id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, path TEXT NOT NULL,
  media_type TEXT NOT NULL, bytes INTEGER NOT NULL, meta_json TEXT,
  created_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS observation (
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id),
  scene_id TEXT NOT NULL, platform TEXT NOT NULL, collection TEXT NOT NULL,
  adapter TEXT NOT NULL, sensed_at TEXT NOT NULL, discovered_at TEXT NOT NULL,
  relative_orbit INTEGER, pass_direction TEXT, valid_fraction REAL NOT NULL,
  cloud_fraction REAL, mask_summary_json TEXT NOT NULL, status TEXT NOT NULL,
  rejection_reason TEXT, source_uri TEXT NOT NULL, stac_item_json TEXT NOT NULL,
  UNIQUE(project_id, scene_id));

CREATE TABLE IF NOT EXISTS run (
  id INTEGER PRIMARY KEY, uuid TEXT NOT NULL UNIQUE,
  project_id INTEGER NOT NULL REFERENCES project(id), kind TEXT NOT NULL,
  detector_id TEXT NOT NULL, detector_version TEXT NOT NULL, params_json TEXT NOT NULL,
  target_observation_id INTEGER REFERENCES observation(id),
  reference_observation_ids TEXT, started_at TEXT NOT NULL, finished_at TEXT,
  status TEXT NOT NULL, skip_reason TEXT, error_json TEXT,
  score_raster_id INTEGER REFERENCES artifact(id),
  mask_raster_id INTEGER REFERENCES artifact(id), summary_json TEXT,
  supersedes_run_id INTEGER REFERENCES run(id), compute_backend TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS incident (
  id INTEGER PRIMARY KEY, uuid TEXT NOT NULL UNIQUE,
  project_id INTEGER NOT NULL REFERENCES project(id), opened_at TEXT NOT NULL,
  closed_at TEXT, state TEXT NOT NULL, peak_score REAL NOT NULL,
  cumulative_area_m2 REAL NOT NULL, title TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS alert (
  id INTEGER PRIMARY KEY, uuid TEXT NOT NULL UNIQUE,
  project_id INTEGER NOT NULL REFERENCES project(id),
  run_id INTEGER NOT NULL REFERENCES run(id),
  incident_id INTEGER REFERENCES incident(id), raised_at TEXT NOT NULL,
  sensed_at TEXT NOT NULL, severity TEXT NOT NULL, confidence TEXT NOT NULL,
  score REAL NOT NULL, threshold REAL NOT NULL, changed_area_m2 REAL NOT NULL,
  changed_fraction REAL NOT NULL, n_components INTEGER NOT NULL,
  largest_component_m2 REAL NOT NULL, geometry_geojson TEXT NOT NULL,
  direction_json TEXT, explanation_text TEXT NOT NULL, explanation_llm TEXT,
  before_chip_id INTEGER REFERENCES artifact(id),
  after_chip_id INTEGER REFERENCES artifact(id),
  overlay_chip_id INTEGER REFERENCES artifact(id), caveats_json TEXT NOT NULL,
  user_status TEXT NOT NULL DEFAULT 'new', user_note TEXT);

CREATE TABLE IF NOT EXISTS diagnostic (
  id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES project(id),
  code TEXT NOT NULL, severity TEXT NOT NULL, message TEXT NOT NULL,
  detail_json TEXT, occurred_at TEXT NOT NULL, resolved_at TEXT,
  acknowledged INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS job (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL,
  project_id INTEGER REFERENCES project(id), payload_json TEXT NOT NULL,
  status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 3, lease_expires_at TEXT,
  available_at TEXT NOT NULL, last_error TEXT,
  progress_done INTEGER NOT NULL DEFAULT 0, progress_total INTEGER,
  progress_note TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

-- What each scored date showed at the place of each open event: seen, faint (below the
-- threshold but not gone), hidden (that ground was under cloud), gone, or unjudged (the method
-- has stopped looking at that ground, so the event ends). Confirmation and
-- closing are decided from these rows, so "not seen again" is never confused with "could
-- not look".
CREATE TABLE IF NOT EXISTS sighting (
  incident_id INTEGER NOT NULL REFERENCES incident(id),
  run_id INTEGER NOT NULL REFERENCES run(id),
  state TEXT NOT NULL, area_m2 REAL NOT NULL DEFAULT 0, score REAL,
  PRIMARY KEY (incident_id, run_id));

-- One row per delivery attempt that reached a conclusion, so "was I told about this?"
-- has an answer on the alert itself rather than in a log file.
CREATE TABLE IF NOT EXISTS notification (
  id INTEGER PRIMARY KEY, alert_id INTEGER NOT NULL REFERENCES alert(id),
  channel TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, error TEXT,
  at TEXT NOT NULL);

-- Proof of life for the processes nobody looks at. A worker that died quietly is a
-- monitor that will never alert again.
CREATE TABLE IF NOT EXISTS heartbeat (
  name TEXT PRIMARY KEY, at TEXT NOT NULL, detail TEXT);

CREATE INDEX IF NOT EXISTS ix_meth ON project_methodology(project_id);
CREATE INDEX IF NOT EXISTS ix_obs ON observation(project_id, sensed_at);
CREATE INDEX IF NOT EXISTS ix_run ON run(project_id, started_at);
CREATE INDEX IF NOT EXISTS ix_alert ON alert(project_id, sensed_at);
CREATE INDEX IF NOT EXISTS ix_diag ON diagnostic(project_id, occurred_at);
CREATE INDEX IF NOT EXISTS ix_job ON job(status, available_at);
CREATE INDEX IF NOT EXISTS ix_job_project ON job(project_id, status, kind);
CREATE INDEX IF NOT EXISTS ix_notification ON notification(alert_id);
"""

#: Indexes on columns that older databases only gain in ``_migrate``.
_LATE_INDEXES = """
CREATE INDEX IF NOT EXISTS ix_run_scene ON run(methodology_id, scene_id);
CREATE INDEX IF NOT EXISTS ix_alert_run ON alert(run_id);
CREATE INDEX IF NOT EXISTS ix_alert_incident ON alert(incident_id);
"""


def judged_run(alias: str = "run") -> str:
    """SQL condition: this result says something about the ground. The first method for battle
    damage had nothing to compare an image with for two months, and stored that nothing
    differed (see ``explain.judged``)."""
    return (f"({alias}.status='ok' AND"
            f" json_extract({alias}.summary_json, '$.valid_pixels') IS NOT 0)")


def live_run(alias: str = "run", of_version: bool = False, alike: bool = False) -> str:
    """SQL condition: this is the result that counts for its scene.

    Nothing is ever overwritten, so a scene that was re-scored has several runs. The one
    that counts is the newest that finished, per methodology and scene, but a look back never
    takes the place of what monitoring found. Every reader that ranks, counts, plots or alerts
    must say so, or old results are counted twice. Readers that compare scores ask for the one
    that counts among those whose scores mean the same (``alike``, see :func:`comparable`), or
    among those by the very same version of the method (``of_version``)."""
    same = (f" AND newer.detector_version={alias}.detector_version" if of_version else
            f" AND {comparable('newer', alias)}" if alike else "")
    return ("NOT EXISTS (SELECT 1 FROM run newer"
            f" WHERE newer.methodology_id={alias}.methodology_id"
            f" AND newer.scene_id={alias}.scene_id AND {_replaces('newer', alias)}{same})")


def live_alert(alias: str = "alert") -> str:
    """SQL condition: the run that raised this alert has not been replaced since."""
    return ("NOT EXISTS (SELECT 1 FROM run mine JOIN run newer"
            " ON newer.methodology_id=mine.methodology_id AND newer.scene_id=mine.scene_id"
            f" WHERE mine.id={alias}.run_id AND {_replaces('newer', 'mine')})")


def comparable(a: str, b: str) -> str:
    """SQL condition: the scores of these two results mean the same. When they come to mean
    something else, the first number of a method's version goes up."""
    return (f"({a}.detector_id={b}.detector_id AND CAST({a}.detector_version AS INTEGER)"
            f"=CAST({b}.detector_version AS INTEGER))")


def replacement(con, run_id: int):
    """The result that counts for the same scene instead of this one, or None."""
    return con.execute(
        "SELECT newer.id, newer.uuid FROM run mine JOIN run newer"
        " ON newer.methodology_id=mine.methodology_id AND newer.scene_id=mine.scene_id"
        f" WHERE mine.id=? AND {_replaces('newer', 'mine')}"
        " ORDER BY newer.kind!='backtest' DESC, newer.id DESC LIMIT 1", (run_id,)).fetchone()


def _replaces(newer: str, older: str) -> str:
    return (f"{newer}.status IN ('ok','skipped') AND ({newer}.kind!='backtest', {newer}.id)"
            f">({older}.kind!='backtest', {older}.id)")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def transaction(con):
    """All of it or none of it. A run without its alert, or an alert without its event, is
    a change nobody is told about."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def new_uuid() -> str:
    return str(uuid.uuid4())


_CHECKED = False


def _integrity_check(con, path: str) -> None:
    """Fail loudly on a damaged file instead of writing more into it. Once per
    process: quick_check is cheap but not free, and every job leases a connection."""
    global _CHECKED
    result = con.execute("PRAGMA quick_check(1)").fetchone()[0]
    _CHECKED = True
    if result != "ok":
        raise sqlite3.DatabaseError(
            f"{path} failed its integrity check ({result}). Refusing to open it; "
            f"recover with: sqlite3 {path} .recover | sqlite3 {path}.recovered")


#: Files this process has already created or migrated. Every API request opens its own
#: connection, and none of them needs to re-read the whole schema first.
_PREPARED: set[str] = set()


def _prepare(con) -> None:
    """Create and migrate. The API and the worker usually start in the same second, so
    the check-then-alter runs under one write lock: the loser waits and finds the
    columns already there instead of failing on a duplicate."""
    con.executescript(SCHEMA)
    con.execute("BEGIN IMMEDIATE")
    try:
        _migrate(con)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.executescript(_LATE_INDEXES)


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    known = path in _PREPARED and os.path.exists(path)
    # check_same_thread=False: FastAPI runs a sync dependency's teardown on whatever
    # worker thread is free, which is not always the one that opened the connection.
    # Each request still gets its own connection, so no two threads share one.
    con = sqlite3.connect(path, timeout=10, isolation_level=None,
                          check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=10000")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA synchronous=FULL")
    if not _CHECKED:
        _integrity_check(con, path)
    if not known:
        _prepare(con)
        _PREPARED.add(path)
    return con


#: Columns added after the first release, per table. New databases get them the same
#: way old ones do, so there is one definition of each.
_ADDED_COLUMNS = {
    # The whole site as this image shows it: {artifact_id, corners, bands, about, covered}.
    "observation": (("picture_json", "TEXT"),),
    # The part of an event that had looked normal for long enough by that date.
    "sighting": (("over_geojson", "TEXT"),),
    "job": (("progress_done", "INTEGER NOT NULL DEFAULT 0"),
            ("progress_total", "INTEGER"), ("progress_note", "TEXT")),
    # Which scene a run attempted, and when that scene was taken. Without them a scene
    # that failed to load has no date at all, and history can only be ordered by when
    # the computer got round to it.
    "run": (("scene_id", "TEXT"), ("sensed_at", "TEXT")),
    # Ground this alert covers that no earlier alert of its event did, why it was raised
    # (opened, confirmed, grew, stronger; "seen" for those of the first version, which
    # raised one on every date), and what its severity was judged against.
    # Photographs for an alert that came from radar (see ``photographs``).
    "alert": (("new_area_m2", "REAL"), ("severity_basis", "TEXT"), ("reason", "TEXT"),
              ("photographs_json", "TEXT")),
    # What the person decided about the event as a whole, and what each notification
    # channel last said about it.
    "incident": (("user_status", "TEXT NOT NULL DEFAULT 'new'"), ("user_note", "TEXT"),
                 ("decided_at", "TEXT"), ("told_json", "TEXT NOT NULL DEFAULT '{}'")),
    # A backtest needs a baseline from before the years it scores; monitoring needs one
    # from the years just gone. Sharing one made every change of the last three years
    # look new on the first night.
    "project_methodology": (("baseline_error", "TEXT"),
                            ("baseline_attempted_at", "TEXT"),
                            ("backtest_baseline_id", "INTEGER REFERENCES artifact(id)")),
    "diagnostic": (("last_seen_at", "TEXT"), ("occurrences", "INTEGER NOT NULL DEFAULT 1"),
                   ("notified_at", "TEXT")),
}

_BACKFILL = {
    ("run", "scene_id"): "UPDATE run SET scene_id=(SELECT scene_id FROM observation o"
                         " WHERE o.id=run.target_observation_id)",
    ("run", "sensed_at"): "UPDATE run SET sensed_at=(SELECT sensed_at FROM observation o"
                          " WHERE o.id=run.target_observation_id)",
}

#: What the first version wrote down that this one would misread. Put right once, when a
#: database of that version is opened for the first time.
_FROM_FIRST_VERSION = (
    # What it had not seen again in time it declared "not sure yet" by itself, in the place
    # for what people say, and nobody was asked about it any more. That is no verdict.
    "UPDATE alert SET user_status='new' WHERE user_status='unclear'"
    " AND user_note LIKE '%[retracted: never confirmed]'",
    "UPDATE alert SET user_note=NULLIF(TRIM(REPLACE(user_note,"
    " '[retracted: never confirmed]', '')), '')"
    " WHERE user_note LIKE '%[retracted: never confirmed]%'",
    # Verdicts and notes belonged to single alerts. The event takes over the last verdict
    # anybody gave, and every note.
    "UPDATE incident SET user_status=COALESCE((SELECT user_status FROM alert a"
    " WHERE a.incident_id=incident.id AND a.user_status!='new'"
    " ORDER BY a.sensed_at DESC, a.id DESC LIMIT 1), 'new')",
    "UPDATE incident SET user_note=(SELECT group_concat(user_note, char(10)) FROM"
    " (SELECT user_note FROM alert a WHERE a.incident_id=incident.id AND"
    " TRIM(user_note)!='' GROUP BY user_note ORDER BY MIN(a.sensed_at)))",
    # Areas were added up over all dates, so an event could be larger than its site.
    "UPDATE incident SET cumulative_area_m2=COALESCE((SELECT MAX(changed_area_m2) FROM"
    " alert a WHERE a.incident_id=incident.id), cumulative_area_m2)",
    # Every date raised an alert, and none said why.
    "UPDATE alert SET reason=CASE WHEN EXISTS (SELECT 1 FROM alert e WHERE"
    " e.incident_id=alert.incident_id AND (e.sensed_at, e.id)<(alert.sensed_at, alert.id))"
    " THEN 'seen' ELSE 'opened' END",
    # Problems were never closed when they were over, so a site that is fine would open
    # with a list of old ones for ever. What still holds is reported by the next check.
    "UPDATE diagnostic SET resolved_at=strftime('%Y-%m-%dT%H:%M:%S+00:00','now')"
    " WHERE resolved_at IS NULL",
    # Learning what is normal was queued again for every image that waited for it. The
    # first of those images asks for it again, once.
    "DELETE FROM job WHERE kind='baseline' AND status IN ('queued','leased')",
)


def _columns(con, table: str) -> set[str]:
    return {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}


def _migrate(con) -> None:
    """Attribute every scored result to the methodology that produced it. Runs on a
    database written before projects could hold more than one."""
    for table in ("run", "alert", "incident"):
        if "methodology_id" not in _columns(con, table):
            con.execute(f"ALTER TABLE {table} ADD COLUMN methodology_id INTEGER"
                        f" REFERENCES project_methodology(id)")
    first_version = "told_json" not in _columns(con, "incident")
    for table, cols in _ADDED_COLUMNS.items():
        have = _columns(con, table)
        for col, decl in cols:
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                backfill = _BACKFILL.get((table, col))
                if backfill:
                    con.execute(backfill)
    if first_version:       # or a new database, where there is nothing to put right
        for statement in _FROM_FIRST_VERSION:
            con.execute(statement)
    # Every alert raised before sightings were recorded is itself one.
    if not con.execute("SELECT 1 FROM sighting LIMIT 1").fetchone():
        con.execute("INSERT OR IGNORE INTO sighting(incident_id, run_id, state, area_m2,"
                    " score) SELECT incident_id, run_id, 'seen', changed_area_m2, score"
                    " FROM alert WHERE incident_id IS NOT NULL")
    # A problem that this version has no name for would never end, nor one with a mask that no
    # method uses any more.
    from . import masks
    from .explain import DIAGNOSTICS
    con.execute("UPDATE diagnostic SET resolved_at=:now WHERE resolved_at IS NULL AND"
                " (code NOT IN (SELECT value FROM json_each(:codes)) OR code='MASK_UNAVAILABLE'"
                " AND json_extract(detail_json,'$.key') NOT IN"
                " (SELECT value FROM json_each(:masks)))",
                {"now": now(), "codes": json.dumps(list(DIAGNOSTICS)),
                 "masks": json.dumps(masks.KNOWN)})
    from . import recipes
    for p in con.execute("SELECT * FROM project").fetchall():
        _only_open_sources(con, p, ensure_methodologies(con, p["id"]))
    recipes.upgrade(con)


def _only_open_sources(con, project, methods) -> None:
    """Sources that wanted an account are not asked any more. What takes their place is asked
    after those that somebody chose."""
    from . import adapters, recipes
    chosen = json.loads(project["adapter_preference"])
    if not set(chosen) & set(adapters.RETIRED):
        return
    sensors = {recipes.REGISTRY[m["recipe_id"]]["sensor"] for m in methods
               if m["recipe_id"] in recipes.REGISTRY}
    now_asked = [n for s in ("S2", "S1") if s in sensors for n in adapters.SOURCES[s]]
    con.execute("UPDATE project SET adapter_preference=? WHERE id=?", (json.dumps(list(
        dict.fromkeys([n for n in chosen if n not in adapters.RETIRED] + now_asked))),
        project["id"]))


#: Status of a methodology that was switched off: it keeps its history and looks at nothing
#: new. Any other status means it is on.
OFF = "off"


def ensure_methodologies(con, project_id: int) -> list:
    """Every project has at least one methodology. Projects created before this table
    existed carry theirs on the project row, so adopt that on first read rather than
    demanding a migration step that a fresh test fixture would never run."""
    rows = con.execute("SELECT * FROM project_methodology WHERE project_id=?"
                       " ORDER BY id", (project_id,)).fetchall()
    if rows:
        return rows
    p = con.execute("SELECT * FROM project WHERE id=?", (project_id,)).fetchone()
    if not p:
        raise KeyError(f"project {project_id}")
    t = now()
    mid = con.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,"
        "params_json,baseline_start,baseline_end,baseline_artifact_id,status,"
        "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (project_id, p["recipe_id"], p["recipe_version"], p["params_json"],
         p["baseline_start"], p["baseline_end"], p["baseline_artifact_id"],
         p["status"], t, t)).lastrowid
    for table in ("run", "alert", "incident"):
        con.execute(f"UPDATE {table} SET methodology_id=? WHERE project_id=?"
                    f" AND methodology_id IS NULL", (mid, project_id))
    return con.execute("SELECT * FROM project_methodology WHERE project_id=?"
                       " ORDER BY id", (project_id,)).fetchall()


def methodology(con, project_id: int, methodology_id: int | None = None):
    """The addressed methodology, or the project's first when none is named."""
    rows = ensure_methodologies(con, project_id)
    if methodology_id is None:
        return rows[0]
    for r in rows:
        if r["id"] == methodology_id:
            return r
    raise KeyError(f"methodology {methodology_id} is not part of project {project_id}")


# --- job queue -------------------------------------------------------------

#: How long a leased job is safe from being reclaimed. A job that runs longer must
#: keep extending its lease (see ``progress`` and the worker's heartbeat) — anything
#: that lets the expiry pass while the job still runs gets the same backtest executed
#: twice by the next worker that comes along.
LEASE_SECONDS = 300


def _lease_expires(seconds: int = LEASE_SECONDS) -> str:
    return (datetime.now(timezone.utc)
            + timedelta(seconds=seconds)).isoformat(timespec="seconds")


#: Seconds until a job that failed is tried again. Whatever watches a site or tells somebody
#: gets all of these tries, because an outage lasts longer than a minute. Anything else gets
#: the first two: whoever asked for it is waiting for an answer.
PAUSES = (30, 60, 15 * 60, 40 * 60)
#: From then on a check is made every four hours until it works. The next one on the schedule
#: may be a week away.
CHECK_AGAIN = 4 * 3600


def enqueue(con, kind: str, payload: dict, project_id: int | None = None,
            available_at: str | None = None) -> int:
    t = now()
    cur = con.execute(
        "INSERT INTO job(kind, project_id, payload_json, status, available_at, max_attempts,"
        " created_at, updated_at) VALUES (?,?,?,'queued',?,?,?,?)",
        (kind, project_id, json.dumps(payload), available_at or t,
         len(PAUSES) + 1 if kind in LIVE_KINDS else 3, t, t))
    return cur.lastrowid


def pending(con, kind: str, project_id: int | None = None, besides=None, **match) -> bool:
    """Is a job like this already waiting or running? ``match`` compares payload keys;
    ``besides`` is the job that is asking."""
    for r in con.execute("SELECT id, payload_json FROM job WHERE kind=? AND project_id IS"
                         " ? AND status IN ('queued','leased')", (kind, project_id)):
        payload = json.loads(r["payload_json"])
        if not (besides and r["id"] == besides["id"]) and \
                all(payload.get(k) == v for k, v in match.items()):
            return True
    return False


#: Work that watches a site or tells someone about it goes ahead of work that studies
#: the past: a three-year backtest must not delay tonight's alert.
LIVE_KINDS = ("notify", "run", "poll", "baseline")
#: Comes after all of that and before any study of the past: somebody may be waiting for it.
SOON_KINDS = (*LIVE_KINDS, "photographs")


def lease(con, lease_seconds: int = LEASE_SECONDS, kinds: tuple[str, ...] | None = None,
          within=None):
    """Atomically claim one due job. Returns a Row or None.

    A project's jobs run one at a time, in order. Confirmation, hysteresis and incident
    grouping all read the previous date's result, so two workers scoring two dates of one
    site at once would each decide without the other. Only a job that pauses for this one
    (``within``) does not stand in its way."""
    t = now()
    expires = _lease_expires(lease_seconds)
    only = f" AND j.kind IN ({','.join('?' * len(kinds))})" if kinds else ""
    con.execute("BEGIN IMMEDIATE")
    try:
        row = con.execute(
            "UPDATE job SET status='leased', attempts=attempts+1,"
            " lease_expires_at=?, updated_at=? WHERE id = ("
            "  SELECT j.id FROM job j WHERE j.available_at<=? AND ("
            "    j.status='queued' OR (j.status='leased' AND j.lease_expires_at<?"
            "                          AND j.attempts<j.max_attempts))"
            "  AND NOT EXISTS (SELECT 1 FROM job busy WHERE busy.project_id=j.project_id"
            "    AND busy.id NOT IN (j.id, ?) AND busy.status='leased'"
            "    AND busy.lease_expires_at>=?)"
            + only +
            f"  ORDER BY j.kind NOT IN ({','.join('?' * len(LIVE_KINDS))}),"
            f"  j.kind NOT IN ({','.join('?' * len(SOON_KINDS))}),"
            "  j.available_at, j.id LIMIT 1) RETURNING *",
            (expires, t, t, t, within["id"] if within else 0, t, *(kinds or ()), *LIVE_KINDS,
             *SOON_KINDS)).fetchone()
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return row


def reap(con) -> int:
    """Give up on jobs that keep taking their worker down with them. A job that dies
    without raising (out of memory, a killed container) never reaches ``finish``, so
    without this its lease expires and it is retried until the end of time."""
    dead = con.execute(
        "UPDATE job SET status='failed', updated_at=?, last_error=? WHERE"
        " status='leased' AND lease_expires_at<? AND attempts>=max_attempts RETURNING *",
        (now(), "The worker stopped without finishing this job on every attempt; it may "
                "have run out of memory.", now())).fetchall()
    from .worker import doing
    for job in dead:
        what = doing(job["kind"], json.loads(job["payload_json"]))
        gave_up(con, job, f"{what} failed: the worker stopped {job['attempts']} times while it "
                          "was at it, which usually means that the computer ran out of memory. "
                          "Try a smaller area.")
    return len(dead)


#: Work that somebody asked for once. Watching goes on without it.
ASKED_ONCE = ("backtest", "reanalyse", "photographs")


def gave_up(con, job, message: str, detail: dict | None = None) -> None:
    """Report a job that has failed for good. That keeps a site from being watched, unless
    nobody watches by it, or a newer image has been scored by the same method since."""
    payload = json.loads(job["payload_json"])
    key, severity = work_key(job["kind"], payload), "error"
    if job["kind"] in ASKED_ONCE:
        severity = "warning"
        # Whoever asks again and gets the same answer should hear it, even if the first one
        # has been dismissed.
        resolve(con, job["project_id"], "RUN_FAILED", key=key)
    elif job["kind"] == "run" and con.execute(
            f"SELECT 1 FROM run WHERE methodology_id=? AND {judged_run()} AND kind!='backtest'"
            " AND sensed_at>?", (payload.get("methodology_id"), payload.get("item", {}).get(
                "properties", {}).get("datetime", "9999"))).fetchone():
        severity = "warning"
    condition(con, "RUN_FAILED", severity, message, project_id=job["project_id"], key=key,
              detail={"job_id": job["id"], **(detail or {})})


def work_key(kind: str, payload: dict) -> str:
    """Which failures are the same problem: this kind of work, for this method. By kind
    alone, one method's success would hide that another one fails on every image."""
    method = payload.get("methodology_id")
    return f"{kind}:{method}" if method else kind


def beat(con, name: str, detail: str | None = None) -> None:
    con.execute("INSERT INTO heartbeat(name, at, detail) VALUES (?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET at=excluded.at, detail=excluded.detail",
                (name, now(), detail))


def progress(con, job, done: int, total: int | None = None,
             note: str | None = None) -> None:
    """Report how far a long job has got, so the UI can show a real bar instead of a
    spinner. Best-effort: handlers are also called directly (from tests and from
    ``backtest``, which reuses its own job row), and a failed progress write must
    never fail the job itself."""
    if job is None:
        return
    job_id = job["id"] if not isinstance(job, int) else job
    try:
        con.execute("UPDATE job SET progress_done=?, progress_total=COALESCE(?,"
                    "progress_total), progress_note=COALESCE(?,progress_note),"
                    " updated_at=? WHERE id=?", (done, total, note, now(), job_id))
        # A job that reports progress is still running: push its lease expiry out so
        # a slow job is not reclaimed and executed a second time (status-guarded, so
        # a report racing the finish never resurrects a done job's lease).
        con.execute("UPDATE job SET lease_expires_at=? WHERE id=? AND status='leased'",
                    (_lease_expires(), job_id))
    except Exception:  # noqa: BLE001
        log.warning("progress update failed", extra={"extra": {"job": job_id}})


def requeue(con, job_id: int):
    """Put a leased job back untouched: the worker was told to stop, not the job to
    fail. The attempt made on lease is undone, so a deploy or a closed laptop does
    not spend the job's retry budget on a shutdown it survived."""
    con.execute("UPDATE job SET status='queued', attempts=MAX(attempts-1,0),"
                " lease_expires_at=NULL, updated_at=? WHERE id=?",
                (now(), job_id))


def finish(con, job_id: int, error: str | None = None):
    row = con.execute("SELECT kind, attempts, max_attempts FROM job WHERE id=?",
                      (job_id,)).fetchone()
    if error is None:
        status, avail = "done", now()
    elif row["attempts"] >= row["max_attempts"] and row["kind"] != "poll":
        status, avail = "failed", now()
    else:
        pauses = (*PAUSES, CHECK_AGAIN)
        avail = _lease_expires(pauses[min(max(row["attempts"], 1), len(pauses)) - 1])
        status = "queued"
    con.execute("UPDATE job SET status=?, last_error=?, available_at=?, updated_at=?"
                " WHERE id=?", (status, error, avail, now(), job_id))
    return status


def _with_remedy(code: str, detail: dict | None) -> dict:
    from .explain import DIAGNOSTICS
    return {"remedy": DIAGNOSTICS.get(code, ("", None))[1], **(detail or {})}


def condition(con, code: str, severity: str, message: str, project_id: int | None = None,
              detail: dict | None = None, key: str | None = None) -> None:
    """Report something that is true until it stops being true: a site nobody can see, a
    source that is down, a baseline that would not fit.

    One open row per project, code and ``key``, refreshed in place, so a monitor that has
    been blind for a month reads "blind since 3 June" rather than thirty separate
    warnings. An "error" keeps a site from being watched. People get a message about it, and
    nobody can wave it away: it is over when it is over (``resolve``). Anything less stays
    out of sight once somebody has dismissed it, until it has ended and comes back, or
    becomes an error."""
    detail = _with_remedy(code, detail)
    if key is not None:
        detail["key"] = key
    t = now()
    updated = con.execute(
        "UPDATE diagnostic SET message=?, severity=?, detail_json=?, last_seen_at=?,"
        " occurrences=occurrences+1, acknowledged=acknowledged AND ?!='error'"
        " WHERE project_id IS ? AND code=? AND resolved_at IS NULL"
        " AND json_extract(detail_json, '$.key') IS ?",
        (message, severity, json.dumps(detail), t, severity, project_id, code,
         key)).rowcount
    if not updated:
        con.execute(
            "INSERT INTO diagnostic(project_id, code, severity, message, detail_json,"
            " occurred_at, last_seen_at) VALUES (?,?,?,?,?,?,?)",
            (project_id, code, severity, message, json.dumps(detail), t, t))


def resolve(con, project_id: int | None, *codes: str, key: str | None = None) -> int:
    """The condition no longer holds. The row stays as history, with an end date."""
    marks = ",".join("?" * len(codes))
    sql = (f"UPDATE diagnostic SET resolved_at=? WHERE project_id IS ? AND code IN ({marks})"
           " AND resolved_at IS NULL")
    args: list = [now(), project_id, *codes]
    if key is not None:
        sql += " AND json_extract(detail_json, '$.key') IS ?"
        args.append(key)
    return con.execute(sql, args).rowcount


def drop_orphans(con, project_id: int) -> None:
    """End the problems of methods that are off or gone, and of a kind of image or mask that
    no method uses any more. A site that was given radar because of the clouds would
    otherwise say for ever that it cannot see."""
    from .masks import KNOWN
    from .recipes import REGISTRY
    on = [m for m in ensure_methodologies(con, project_id) if m["status"] != OFF]
    recipes = [REGISTRY[m["recipe_id"]] for m in on if m["recipe_id"] in REGISTRY]
    unused = {*REGISTRY, *KNOWN, "S1", "S2"}.difference(
        *((r["id"], r["sensor"], *r["mask_chain"]) for r in recipes))
    working = {str(m["id"]) for m in on}
    for r in con.execute(
            "SELECT id, json_extract(detail_json, '$.key') key FROM diagnostic WHERE"
            " project_id=? AND resolved_at IS NULL", (project_id,)).fetchall():
        method = (r["key"] or "").partition(":")[2]
        if r["key"] in unused or (method and method not in working):
            con.execute("UPDATE diagnostic SET resolved_at=? WHERE id=?", (now(), r["id"]))


def diagnostic(con, code: str, severity: str, message: str,
               project_id: int | None = None, detail: dict | None = None):
    """Report something that happened once, usually to one scene. Only somebody who
    dismisses it ends it, so it must not be an "error". For a state that persists, use
    ``condition``."""
    detail = _with_remedy(code, detail)
    # A scene-scoped fact is recorded once while it stays open: backtests and
    # re-analyses revisit the same scenes constantly, and without this the same
    # warning refloods the panel on every pass (4,305 copies of one fact). The next
    # occurrence after an acknowledge is recorded again.
    scene = detail.get("scene")
    if scene and project_id is not None:
        seen = con.execute(
            "SELECT 1 FROM diagnostic WHERE project_id=? AND code=?"
            " AND acknowledged=0 AND resolved_at IS NULL"
            " AND json_extract(detail_json, '$.scene')=? LIMIT 1",
            (project_id, code, scene)).fetchone()
        if seen:
            return
    t = now()
    con.execute(
        "INSERT INTO diagnostic(project_id, code, severity, message, detail_json,"
        " occurred_at, last_seen_at) VALUES (?,?,?,?,?,?,?)",
        (project_id, code, severity, message, json.dumps(detail), t, t))
