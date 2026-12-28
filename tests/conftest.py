import json
import os
import re
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

os.environ.setdefault("SNITCH_DATA_DIR", tempfile.mkdtemp(prefix="tw-test-"))
os.environ["SNITCH_ENV_FILES"] = ""     # what somebody runs here is none of our business

import pytest  # noqa: E402

AOI = {"type": "Polygon", "coordinates": [[[0.0, 0.0], [0.02, 0.0], [0.02, 0.02],
                                           [0.0, 0.02], [0.0, 0.0]]]}


class Clock:
    """Stands in for the scheduler thread and remembers what it was asked to do."""

    def __init__(self):
        self.jobs = {}

    def add_job(self, fn, trigger, args=(), id=None, **_):
        self.jobs[id] = trigger

    def remove_job(self, id):
        del self.jobs[id]

    def get_job(self, id):
        from datetime import datetime, timezone
        if id not in self.jobs:
            return None
        at = self.jobs[id].get_next_fire_time(None, datetime.now(timezone.utc))
        return type("Job", (), {"next_run_time": at})


@pytest.fixture
def server(tmp_path, monkeypatch):
    """The API on an empty data directory, with no scheduler thread."""
    monkeypatch.setenv("SNITCH_DATA_DIR", str(tmp_path))
    from snitch import api, auth, config, db, scheduler
    config.config.cache_clear()
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    clock = Clock()
    monkeypatch.setattr(scheduler, "start", lambda: clock)
    monkeypatch.setattr(auth, "_wrong", {})
    auth._key.cache_clear()
    api.app.state.clock = clock
    yield api.app
    config.config.cache_clear()


@pytest.fixture
def client(server):
    """A browser on the computer Snitch runs on."""
    from fastapi.testclient import TestClient
    with TestClient(server, base_url="http://localhost:8000",
                    client=("127.0.0.1", 50000)) as c:
        yield c


@pytest.fixture
def visitor(server):
    """A browser somewhere else."""
    from fastapi.testclient import TestClient
    with TestClient(server, base_url="http://snitch.example.org",
                    client=("203.0.113.7", 50000)) as c:
        yield c


class Records:
    """Writes down directly what the pipeline would have stored about a site."""

    def __init__(self, con):
        self.con = con
        self.n = 0

    def site(self, name="Site", recipe="vegetation_loss_optical", status="active",
             learned=True, aoi=AOI, **params):
        from snitch import db
        from snitch.recipes import REGISTRY
        t, r = db.now(), REGISTRY[recipe]
        settings = json.dumps({**r["defaults"], **params})
        pid = self.con.execute(
            "INSERT INTO project(uuid,name,aoi_geojson,aoi_area_km2,analysis_crs,recipe_id,"
            "recipe_version,params_json,adapter_preference,schedule_cron,status,created_at,"
            "updated_at) VALUES (?,?,?,4.9,'EPSG:32631',?,?,?,'[\"earthsearch\"]',"
            "'23 3 * * *',?,?,?)",
            (db.new_uuid(), name, json.dumps(aoi), recipe, r["version"], settings, status, t,
             t)).lastrowid
        m = db.ensure_methodologies(self.con, pid)[0]
        if learned:
            self.con.execute("INSERT OR IGNORE INTO artifact(id,sha256,path,media_type,bytes,"
                             "created_at) VALUES (900,'x','x','x',1,?)", (t,))
            self.con.execute("UPDATE project_methodology SET baseline_artifact_id=900,"
                             " baseline_start='2022-01-01', baseline_end='2024-01-01'"
                             " WHERE id=?", (m["id"],))
        return self.con.execute("SELECT project.*, ? mid FROM project WHERE id=?",
                                (m["id"], pid)).fetchone()

    def run(self, site, day, status="ok", kind="forward", scene=None, **summary) -> int:
        from snitch import db
        self.n += 1
        scene = scene or f"S2_{day}"
        obs = self.con.execute(
            "INSERT INTO observation(project_id,scene_id,platform,collection,adapter,"
            "sensed_at,discovered_at,valid_fraction,mask_summary_json,status,source_uri,"
            "stac_item_json) VALUES (?,?,'sentinel-2a','sentinel-2-l2a','fake',?,?,1,'{}',"
            "'usable','x','{}') ON CONFLICT(project_id,scene_id) DO UPDATE SET"
            " scene_id=scene_id RETURNING id",
            (site["id"], scene, f"{day}T10:00:00+00:00", db.now())).fetchone()["id"]
        return self.con.execute(
            "INSERT INTO run(uuid,project_id,methodology_id,kind,detector_id,"
            "detector_version,params_json,started_at,status,summary_json,scene_id,sensed_at,"
            "target_observation_id,compute_backend) VALUES"
            " (?,?,?,?,'d','1','{}',?,?,?,?,?,?,'local')",
            (f"run-{self.n}", site["id"], site["mid"], kind, db.now(), status,
             json.dumps(summary), scene, f"{day}T10:00:00+00:00", obs)).lastrowid

    def event(self, site, opened="2025-01-01", state="open") -> int:
        self.n += 1
        return self.con.execute(
            "INSERT INTO incident(uuid,project_id,methodology_id,opened_at,state,peak_score,"
            "cumulative_area_m2,title) VALUES (?,?,?,?,?,5,10000,'t')",
            (f"event-{self.n}", site["id"], site["mid"], opened, state)).lastrowid

    def alert(self, site, day, event=None, run=None, area=10000.0, severity="medium",
              confidence="confirmed", reason="opened", corner=(0.001, 0.001)) -> str:
        """An alert with its run, its event and its sighting. Returns its uuid."""
        from snitch import db
        run = run or self.run(site, day, changed_area_m2=area, score_patch=5.0)
        event = event or self.event(site, day)
        x, y = corner
        shape = {"type": "MultiPolygon", "coordinates": [[[
            [x, y], [x + 0.001, y], [x + 0.001, y + 0.001], [x, y + 0.001], [x, y]]]]}
        uuid = db.new_uuid()
        self.con.execute(
            "INSERT INTO alert(uuid,project_id,methodology_id,run_id,incident_id,raised_at,"
            "sensed_at,severity,confidence,reason,score,threshold,changed_area_m2,"
            "new_area_m2,changed_fraction,n_components,largest_component_m2,"
            "geometry_geojson,explanation_text,caveats_json) VALUES"
            " (?,?,?,?,?,?,?,?,?,?,5,3,?,?,0.01,1,?,?,'Something changed.','[]')",
            (uuid, site["id"], site["mid"], run, event, f"{day}T12:00:00+00:00",
             f"{day}T10:00:00+00:00", severity, confidence, reason, area, area, area,
             json.dumps(shape)))
        self.sighting(event, run, area=area)
        return uuid

    def sighting(self, event, run, state="seen", area=0.0) -> None:
        self.con.execute("INSERT INTO sighting(incident_id,run_id,state,area_m2) VALUES"
                         " (?,?,?,?)", (event, run, state, area))


@pytest.fixture
def records(server):
    """What is on record, for tests that ask the API about it."""
    from snitch import db
    con = db.connect()
    yield Records(con)
    con.close()


def tif(values, crs, transform) -> bytes:
    """A small image file."""
    import numpy as np
    from rasterio.io import MemoryFile
    values = np.asarray(values)
    with MemoryFile() as m:
        with m.open(driver="GTiff", height=values.shape[0], width=values.shape[1], count=1,
                    dtype=values.dtype, crs=crs, transform=transform, tiled=True,
                    blockxsize=256, blockysize=256) as f:
            f.write(values, 1)
        return m.read()


@pytest.fixture
def image_server(monkeypatch):
    """Somewhere to read images from. Serves ``files`` by path; ``bad`` is what is wrong with
    it at the moment; whoever comes without ``key`` is turned away. Nobody really waits."""
    from snitch import fetch
    state = SimpleNamespace(files={}, bad=None, key=None, asked=[], waited=[], now=0, most=0,
                            pause=0.0)
    counting, sleep = threading.Lock(), time.sleep

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_HEAD(self):
            self.answer(send=False)

        def do_GET(self):
            with counting:
                state.now += 1
                state.most = max(state.most, state.now)
            sleep(state.pause)
            try:
                self.answer(send=True)
            finally:
                with counting:
                    state.now -= 1

        def answer(self, send):
            state.asked.append((self.command, self.path))
            body = state.files.get(self.path)
            code = {"not found": 404, "busy": 503}.get(state.bad, 200 if body else 404)
            if state.key and f"Credential={state.key}/" not in self.headers.get(
                    "Authorization", ""):
                code = 403
            if state.bad == "hangs up":
                self.close_connection = True
                return
            if code != 200:
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            part = re.match(r"bytes=(\d+)-(\d+)?", self.headers.get("Range", ""))
            a, b = 0, len(body) - 1
            if part:
                a, b = int(part[1]), min(int(part[2] or b), b)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {a}-{b}/{len(body)}")
            else:
                self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(b - a + 1))
            self.end_headers()
            if send and state.bad in ("breaks off", "breaks off once") and b - a > 20_000:
                self.wfile.write(body[a:a + 5_000])
                self.close_connection = True
                if state.bad == "breaks off once":
                    state.bad = None
            elif send:
                self.wfile.write(body[a:b + 1])

        def log_message(self, *a):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    state.host = f"127.0.0.1:{http.server_port}"
    state.url = f"http://{state.host}"
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.setenv(name, "127.0.0.1")
    monkeypatch.setattr(fetch, "time", SimpleNamespace(sleep=state.waited.append))
    monkeypatch.setitem(fetch.GDAL_OPTIONS, "GDAL_HTTP_MAX_RETRY", 0)
    yield state
    http.shutdown()
    http.server_close()
