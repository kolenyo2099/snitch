"""End-to-end spine: discover -> gate -> baseline -> score -> alert -> export.

Runs entirely against a synthetic adapter, so it is a regression suite that needs
no network. Real cached-scene golden fixtures land in P8.
"""
import json
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from affine import Affine

from snitch import adapters, artifacts, db, geo, worker
from snitch.adapters import SceneRef
from snitch.recipes import REGISTRY as RECIPES

AOI = {"type": "Polygon", "coordinates": [[[0.0, 0.0], [0.02, 0.0], [0.02, 0.02],
                                           [0.0, 0.02], [0.0, 0.0]]]}
SHAPE = (40, 40)
TRANSFORM = Affine(10.0, 0, 500000, 0, -10.0, 100000)
CRS = "EPSG:32631"
CLEAR = slice(10, 26)


class FakeAdapter:
    """Two years of clean history, then a clearing, then a fully clouded scene."""
    name = "fake"
    event_date = None
    cloudy_date = None
    #: What the ground around a clearing loses with it. The clearing itself loses half.
    around = 0.0

    def __init__(self, name="fake"):
        self.name = name

    def health(self):
        return {"adapter": self.name, "ok": True}

    def passes(self):
        """When the satellite came by."""
        first = datetime(2023, 1, 5, tzinfo=timezone.utc)
        n = (datetime.now(timezone.utc) - first).days // 10
        return [first + timedelta(days=10 * k) for k in range(n + 1)]

    def search(self, aoi, start, end, collection=None, limit=500, max_cloud=90.0):
        return [self._scene(d) for d in self.passes() if start <= d <= end][:limit]

    def day(self, scene) -> int:
        """What the season and the noise of an image follow from."""
        return (datetime.fromisoformat(scene.datetime.replace("Z", "+00:00"))
                - datetime(2015, 1, 1, tzinfo=timezone.utc)).days

    def cover(self, day: str) -> float:
        """How much of the whole tile is under cloud. Hardly ever little, if all of the site is."""
        return 95.0 if day == self.cloudy_date else 5.0

    def _scene(self, d):
        iso = d.isoformat().replace("+00:00", "Z")
        return SceneRef(scene_id=f"S2_{iso[:10]}", platform="S2A", datetime=iso,
                        collection="sentinel-2-l2a", adapter=self.name,
                        relative_orbit=22, pass_direction=None,
                        source_uri=f"https://example.invalid/{iso[:10]}",
                        item={"id": f"S2_{iso[:10]}", "collection": "sentinel-2-l2a",
                              "geometry": {"type": "Polygon", "coordinates":
                                           [[[-1, -1], [1, -1], [1, 1], [-1, 1],
                                             [-1, -1]]]},
                              "properties": {"datetime": iso, "platform": "S2A",
                                             "eo:cloud_cover": self.cover(iso[:10])},
                              "links": [{"href": f"https://example.invalid/{iso[:10]}"}],
                              "assets": {}})

    def load(self, scene, aoi, bands):
        day = self.day(scene)
        rng = np.random.default_rng(day)
        ndvi = np.full(SHAPE, 0.7 + 0.15 * np.sin(2 * np.pi * day / 365.25)) \
            + rng.normal(0, 0.01, SHAPE)
        scl = np.zeros(SHAPE, "float32")
        if self.event_date and scene.datetime[:10] >= self.event_date:
            ndvi[6:30, 6:30] -= self.around
            ndvi[CLEAR, CLEAR] -= 0.5 - self.around
        b08 = np.full(SHAPE, 0.3, "float32")
        b04 = (b08 * (1 - ndvi) / (1 + ndvi)).astype("float32")
        b02 = np.full(SHAPE, 0.05, "float32")
        if self.cloudy_date and scene.datetime[:10] == self.cloudy_date:
            scl[:] = 9
            thick = 0.4 + 0.13 * (day // 10 % 4)        # no cloud looks like the one before
            b02[:], b04[:], b08[:] = thick, thick, thick + 0.05
        data = {"B02": b02,
                "B03": np.full(SHAPE, 0.1, "float32"), "B04": b04, "B08": b08,
                "B11": np.full(SHAPE, 0.25, "float32"), "B12": b04.copy(),
                "SCL": scl}
        data["_crs"], data["_transform"] = CRS, TRANSFORM
        return {k: data[k] for k in bands} | {"_crs": CRS, "_transform": TRANSFORM}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SNITCH_DATA_DIR", str(tmp_path))
    from snitch import config
    config.config.cache_clear()
    fake = FakeAdapter()
    monkeypatch.setattr(adapters, "first_healthy", lambda prefs, sensor=None: fake)
    monkeypatch.setattr(adapters, "get_adapter", lambda name: fake)
    from snitch import pipeline
    monkeypatch.setattr(pipeline.adapters, "first_healthy", lambda prefs, sensor=None: fake)
    monkeypatch.setattr(pipeline.adapters, "get_adapter", lambda name: fake)
    # Chips render for real: the two-band display_bands crash hid here for months
    # precisely because this suite stubbed rendering out.
    con = db.connect(str(tmp_path / "t.db"))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    worker._load_handlers()
    yield con, fake, pipeline
    con.close()


def _project(con, **kw):
    now = db.now()
    pid = con.execute(
        "INSERT INTO project(uuid,name,aoi_geojson,aoi_area_km2,analysis_crs,recipe_id,"
        "recipe_version,params_json,adapter_preference,schedule_cron,status,created_at,"
        "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,'active',?,?)",
        (db.new_uuid(), "test", json.dumps(AOI), geo.area_km2(AOI), CRS,
         "vegetation_loss_optical", "1.0",
         json.dumps({"threshold": 3.0, "min_mapping_unit_m2": 2000,
                     "consecutive_confirmations": 1, **kw}),
         json.dumps(["fake"]), "0 3 */5 * *", now, now)).lastrowid
    return con.execute("SELECT * FROM project WHERE id=?", (pid,)).fetchone()


def _learn(con, project):
    """What is normal here, from the years before. The check of new images that would follow is
    left out."""
    db.enqueue(con, "baseline", {"project_id": project["id"], "before": "2025-01-01"},
               project["id"])
    assert worker.run_one(con, kinds=("baseline",))
    con.execute("DELETE FROM job WHERE kind='poll'")


def _drain(con, limit=200):
    n = 0
    while worker.run_one(con) and n < limit:
        n += 1
    return n


def test_phase_correlation_correction_shifts_all_bands_without_edge_wrap():
    from scipy.ndimage import shift as nd_shift
    from snitch.pipeline import _coregister, _misregistration

    rng = np.random.default_rng(42)
    reference = rng.normal(size=(64, 64)).astype("float32")
    target = nd_shift(reference, (2.0, -3.0), order=1, mode="constant", cval=0)
    shift_yx, magnitude, estimable = _misregistration(reference, target)

    assert estimable
    assert shift_yx == pytest.approx((-2.0, 3.0), abs=0.3)
    assert magnitude == pytest.approx(np.hypot(2, 3), abs=0.3)

    data = {"B04": target.copy(), "SCL": np.ones((64, 64), "float32")}
    invalid = _coregister(data, np.zeros((64, 64), bool), shift_yx)
    interior = np.s_[5:-5, 5:-5]
    assert np.mean(np.abs(data["B04"][interior] - reference[interior])) < 0.03
    assert invalid[:3].any() or invalid[:, -4:].any()
    assert np.isnan(data["B04"][invalid]).all()


def test_saturation_reports_only_widespread_optical_clipping():
    from snitch.pipeline import _saturation

    data = {"B04": np.full((10, 10), 0.3), "B08": np.full((10, 10), 0.4),
            "VV": np.full((10, 10), 1.0)}
    data["B04"][:3] = 1.0
    fraction, bands = _saturation(data)
    assert fraction == pytest.approx(0.3)
    assert bands == ["B04"]

    data["B04"][:] = 0.3
    data["B04"][0, 0] = 1.0
    assert _saturation(data)[1] == []


def test_clearing_raises_one_explained_alert(env):
    con, fake, pipeline = env
    p = _project(con)
    fake.event_date = "2025-06-01"
    _learn(con, p)
    assert con.execute("SELECT baseline_artifact_id FROM project_methodology"
                       " WHERE project_id=?",
                       (p["id"],)).fetchone()["baseline_artifact_id"]

    scene = fake._scene(datetime(2025, 6, 15, tzinfo=timezone.utc))
    pipeline.run_scene(con, None, {"project_id": p["id"], "scene_id": scene.scene_id,
                                   "adapter": "fake", "item": scene.item,
                                   "kind": "forward"})
    a = con.execute("SELECT * FROM alert").fetchone()
    assert a, "a 2.5 ha clearing must raise an alert"
    assert a["changed_area_m2"] > 20_000
    assert a["n_components"] == 1
    assert "hectares" in a["explanation_text"]
    assert "It looks like vegetation that was cut down" in a["explanation_text"]
    assert json.loads(a["geometry_geojson"])["type"] == "MultiPolygon"
    # Real rendered chips, not stubs: the overlay must be an actual PNG artifact.
    for col in ("before_chip_id", "after_chip_id", "overlay_chip_id"):
        blob = artifacts.read(con, a[col])
        assert blob[:8] == b"\x89PNG\r\n\x1a\n", f"{col} is not a PNG"

    run = con.execute("SELECT * FROM run WHERE id=?", (a["run_id"],)).fetchone()
    assert run["status"] == "ok" and run["compute_backend"] == "local"
    s = json.loads(run["summary_json"])
    assert {"score_p50", "score_p99", "changed_area_m2", "n_components",
            "largest_component_m2", "direction", "notes", "valid_fraction"} <= s.keys()


def test_an_alert_says_when_much_beside_the_outline_lost_nearly_as_much(env):
    """Of a clearing of 325 hectares in dry forest 208 reached the threshold, and nothing said
    that the outline was not all of it."""
    con, fake, pipeline = env
    p = _project(con)
    fake.event_date = "2025-06-01"
    _learn(con, p)
    texts = []
    for day, around in ((15, 0.0), (25, 0.16)):
        fake.around = around
        con.execute("DELETE FROM alert")
        scene = fake._scene(datetime(2025, 6, day, tzinfo=timezone.utc))
        pipeline.run_scene(con, None, {"project_id": p["id"], "scene_id": scene.scene_id,
                                       "adapter": "fake", "item": scene.item, "kind": "forward"})
        a = con.execute("SELECT * FROM alert").fetchone()
        assert 24_000 < a["changed_area_m2"] < 28_000, "the outline stays where it is"
        texts.append(a["explanation_text"])
    assert "right next to it" not in texts[0]
    assert ("Another 3.2 hectares right next to it lost nearly as much, so all of it may be "
            "larger than the outline." in texts[1])


def test_other_settings_can_be_tried_on_the_images_scored_so_far(env, client, shaping):
    """Counting threshold crossings is not enough: a clearing is one event, however many
    images show it, and the answer has to be the one the alerts would have given."""
    con, fake, _ = env
    fake.event_date = (datetime.now(timezone.utc) - timedelta(days=25)).strftime("%Y-%m-%d")
    p = _project(con)
    db.enqueue(con, "baseline", {"project_id": p["id"]}, p["id"])
    _drain(con)
    m = db.methodology(con, p["id"])
    url = f"/api/v1/projects/{p['uuid']}/methodologies/{m['id']}/rehearse"
    counts = [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("run", "alert", "incident", "sighting", "job")]

    got = client.post(url, json={"params": {"threshold": 9000}}).json()
    assert got["images"] == [r[0] for r in con.execute(
        "SELECT sensed_at FROM run WHERE status='ok' ORDER BY sensed_at")] and got["images"][1:]
    told = [r[0] for r in con.execute("SELECT DISTINCT sensed_at FROM alert")]
    assert got["now"] == {"events": 1, "confirmed": 1, "told": told}
    assert got["then"] == {"events": 0, "confirmed": 0, "told": []}
    assert got["not_shown"] == []

    got = client.post(url, json={"params": {"enl": 5}}).json()
    assert got["then"] == got["now"] and len(got["not_shown"]) == 1
    assert client.post(url, json={"params": {"threshold": -1}}).status_code == 400

    for (raster,) in con.execute("SELECT DISTINCT score_raster_id FROM run"
                                 " WHERE score_raster_id IS NOT NULL").fetchall():
        os.unlink(artifacts.local_path(con, raster))
    gone = client.post(url, json={"params": {}}).json()
    assert (gone["images"], gone["now"]["events"]) == ([], 0)
    assert counts == [con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("run", "alert", "incident", "sighting", "job")]


def test_quiet_scene_records_why_no_alert(env):
    con, fake, pipeline = env
    p = _project(con)
    _learn(con, p)
    scene = fake._scene(datetime(2025, 6, 15, tzinfo=timezone.utc))
    out = pipeline.run_scene(con, None, {"project_id": p["id"],
                                         "scene_id": scene.scene_id, "adapter": "fake",
                                         "item": scene.item, "kind": "forward"})
    assert out["alert"] is None
    run = con.execute("SELECT * FROM run WHERE uuid=?", (out["run"],)).fetchone()
    assert run["skip_reason"] in ("below_threshold", "below_mmu")
    assert json.loads(run["summary_json"])["no_alert_reason_text"]
    assert con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"] == 0


def _under_a_hall(env, monkeypatch, share, called, clouds="...") -> list[float]:
    """A white hall stands on this share of the site from June on. How much of it is seen on one
    image after the other, some of them under ``x``, a cloud that covers little but the site?"""
    con, fake, pipeline = env
    p, load = _project(con), FakeAdapter.load
    white = np.s_[:round(share * SHAPE[0])]
    days = [d for d in fake.passes() if d >= datetime(2025, 6, 1, tzinfo=timezone.utc)]
    covered = {d.isoformat()[:10] for d, sky in zip(days, clouds) if sky == "x"}

    def hall(self, scene, aoi, bands):
        self.cloudy_date = scene.datetime[:10] if scene.datetime[:10] in covered else None
        data = load(self, scene, aoi, bands)
        if scene.datetime[:10] >= "2025-06-01" and not self.cloudy_date:
            rng = np.random.default_rng(self.day(scene) + 1)
            for b, v in {"B02": .35, "B03": .36, "B04": .36, "B08": .40, "B11": .38,
                         "B12": .36}.items():
                if b in data:
                    data[b][white] = v + rng.normal(0, 0.005, data[b][white].shape)
            if called == "cloud" and "SCL" in data:
                data["SCL"][white] = 9
        return data
    monkeypatch.setattr(FakeAdapter, "load", hall)
    monkeypatch.setattr(FakeAdapter, "cover", lambda self, day: 30.0 if day in covered else 5.0)
    _learn(con, p)
    seen = []
    for d, _ in zip(days, clouds):
        s = fake._scene(d)
        pipeline.run_scene(con, None, {"project_id": p["id"], "scene_id": s.scene_id,
                                       "adapter": "fake", "item": s.item, "kind": "forward"})
        seen.append(con.execute("SELECT valid_fraction v FROM observation WHERE scene_id=?",
                                (s.scene_id,)).fetchone()["v"])
    return seen


@pytest.mark.parametrize("called", ["bare ground", "cloud"])
@pytest.mark.parametrize("share", [0.7, 1.0])
def test_white_ground_over_most_of_a_site_is_a_cloud_only_once(env, monkeypatch, share, called):
    """A hall, a yard of concrete, a lake bed white with salt. It was told from cloud by the
    images before that showed a third of the site or more, and with so much of it hidden none
    ever did again: the site was blind for good."""
    seen = _under_a_hall(env, monkeypatch, share, called)
    assert seen[0] < 0.3 and min(seen[1:]) > 0.8
    assert env[0].execute("SELECT COUNT(*) n FROM alert").fetchone()["n"]


def test_a_roof_that_is_known_stays_known_after_cloudy_visits(env, monkeypatch):
    """Images from such days are asked besides the last three that showed something, and not in
    their place: three clouds in a row had made the roof a cloud again."""
    seen = _under_a_hall(env, monkeypatch, 0.5, "cloud", "..xxx.")
    assert 0.3 < seen[0] < 0.6 and seen[1] > 0.8
    assert max(seen[2:5]) < 0.1 and seen[5] > 0.8


def test_a_clouded_month_is_loud_and_produces_no_alert(env):
    con, fake, pipeline = env
    p = _project(con)
    _learn(con, p)
    for i in range(3):
        d = datetime(2025, 6, 5 + i * 10, tzinfo=timezone.utc)
        fake.cloudy_date = d.isoformat()[:10]
        s = fake._scene(d)
        pipeline.run_scene(con, None, {"project_id": p["id"], "scene_id": s.scene_id,
                                       "adapter": "fake", "item": s.item,
                                       "kind": "forward"})
    codes = {r["code"] for r in con.execute("SELECT code FROM diagnostic")}
    assert "LOW_VALID_FRACTION" in codes
    assert "PERSISTENT_OCCLUSION" in codes
    assert con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"] == 0
    obs = con.execute("SELECT status FROM observation WHERE sensed_at LIKE '2025-06%'"
                      " AND status!='usable'").fetchall()
    assert obs, "gated dates must still be recorded as observations, not vanish"


def test_evidence_bundle_is_self_contained(env):
    con, fake, pipeline = env
    from snitch.export import build
    p = _project(con)
    fake.event_date = "2025-06-01"
    _learn(con, p)
    s = fake._scene(datetime(2025, 6, 15, tzinfo=timezone.utc))
    pipeline.run_scene(con, None, {"project_id": p["id"], "scene_id": s.scene_id,
                                   "adapter": "fake", "item": s.item, "kind": "forward"})
    a = con.execute("SELECT uuid FROM alert").fetchone()["uuid"]

    import zipfile, hashlib
    path = build(con, alert_uuid=a)
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        assert {"manifest.json", "method.md", "runs.json", "alerts.json",
                "observations.json", "diagnostics.json", "sources.json"} <= names
        assert any(n.endswith("_score.tif") for n in names)
        manifest = json.loads(z.read("manifest.json"))
        for name, meta in manifest["files"].items():
            assert hashlib.sha256(z.read(name)).hexdigest() == meta["sha256"]
        method = z.read("method.md").decode()
        assert "doi.org/10.1016/j.rse.2014.01.011" in method
        assert all(limit in method for limit in RECIPES["vegetation_loss_optical"]["limitations"])
        assert "Threshold and how it was chosen" in method


def test_properties_hold(env):
    con, fake, pipeline = env
    import rasterio, io
    p = _project(con)
    fake.event_date = "2025-06-01"
    _learn(con, p)
    s = fake._scene(datetime(2025, 6, 15, tzinfo=timezone.utc))
    pipeline.run_scene(con, None, {"project_id": p["id"], "scene_id": s.scene_id,
                                   "adapter": "fake", "item": s.item, "kind": "forward"})
    run = con.execute("SELECT * FROM run WHERE status='ok'").fetchone()

    # every alert resolves to a run, an observation, and at least one artifact
    for a in con.execute("SELECT * FROM alert"):
        r = con.execute("SELECT * FROM run WHERE id=?", (a["run_id"],)).fetchone()
        assert r and r["target_observation_id"]
        assert con.execute("SELECT COUNT(*) n FROM observation WHERE id=?",
                           (r["target_observation_id"],)).fetchone()["n"] == 1
        assert r["score_raster_id"] and r["mask_raster_id"]

    # no score values where the mask says invalid
    with rasterio.open(io.BytesIO(artifacts.read(con, run["score_raster_id"]))) as src:
        score = src.read(1)
    with rasterio.open(io.BytesIO(artifacts.read(con, run["mask_raster_id"]))) as src:
        valid = src.read(1) > 0.5
    assert np.isnan(score[~valid]).all() or not (~valid).any()

    # runs are never mutated after finished_at
    assert run["finished_at"]
    before = dict(run)
    _drain(con)
    after = dict(con.execute("SELECT * FROM run WHERE id=?", (run["id"],)).fetchone())
    assert before == after


def test_duplicate_observation_write_returns_the_existing_row(env):
    """sqlite's lastrowid after an ignored INSERT OR IGNORE is the *previous* insert's
    id, never None, so 'lastrowid or SELECT' used to hand back an unrelated row."""
    con, fake, pipeline = env
    p = _project(con)
    scene = fake._scene(datetime(2025, 6, 15, tzinfo=timezone.utc))
    first = pipeline._write_observation(con, p, scene, 1.0, {}, "usable")
    again = pipeline._write_observation(con, p, scene, 1.0, {}, "usable")
    assert first == again
    assert con.execute("SELECT COUNT(*) n FROM observation").fetchone()["n"] == 1


def test_baseline_from_another_adapter_flags_provenance_discontinuity(env, monkeypatch):
    """The baseline records the adapter that fitted it; a run served by a different
    source must carry the caveat on the alert, not just in a log line."""
    con, fake, pipeline = env
    p = _project(con)
    fake.event_date = "2025-06-01"
    _learn(con, p)
    other = FakeAdapter("other")
    other.event_date = fake.event_date
    monkeypatch.setattr(pipeline.adapters, "get_adapter", lambda name: other)
    scene = fake._scene(datetime(2025, 6, 15, tzinfo=timezone.utc))
    pipeline.run_scene(con, None, {"project_id": p["id"], "scene_id": scene.scene_id,
                                   "adapter": "other", "item": scene.item,
                                   "kind": "forward"})
    a = con.execute("SELECT caveats_json FROM alert").fetchone()
    assert a, "the clearing must still raise an alert"
    assert "PROVENANCE_DISCONTINUITY" in json.loads(a["caveats_json"])


def test_a_scene_scored_by_one_methodology_is_still_admitted_for_another(env):
    """Two methodologies race: if the second's poll pass sees the observation the
    first's run already wrote, it must still admit the scene — otherwise whichever
    methodology's worker ran first would permanently blind the other."""
    con, fake, pipeline = env
    p = _project(con)
    mid1 = db.methodology(con, p["id"])["id"]
    mid2 = con.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,"
        "params_json,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?)",
        (p["id"], "burn_severity_optical", "1.0", "{}", "draft", db.now(),
         db.now())).lastrowid
    scene = fake._scene(datetime(2025, 6, 15, tzinfo=timezone.utc))
    obs = pipeline._write_observation(con, p, scene, 1.0, {}, "usable")
    con.execute(
        "INSERT INTO run(uuid,project_id,methodology_id,kind,detector_id,"
        "detector_version,params_json,target_observation_id,started_at,status,"
        "compute_backend) VALUES (?,?,?,?,?,?,?,?,?,'ok','local')",
        (db.new_uuid(), p["id"], mid1, "forward", "harmonic_residual", "1.0", "{}",
         obs, db.now()))
    recipe = RECIPES["vegetation_loss_optical"]
    assert pipeline._admit(con, p, recipe, [scene], mid1) == []
    admitted = pipeline._admit(con, p, recipe, [scene], mid2)
    assert [s.scene_id for s in admitted] == [scene.scene_id]


def test_overdue_fires_when_no_usable_observation_ever_arrived(env):
    con, fake, pipeline = env
    p = _project(con)
    con.execute("UPDATE project SET created_at='2020-01-01T00:00:00+00:00' WHERE id=?",
                (p["id"],))
    p = con.execute("SELECT * FROM project WHERE id=?", (p["id"],)).fetchone()
    pipeline._check_overdue(con, p, RECIPES["vegetation_loss_optical"])
    codes = {r["code"] for r in con.execute(
        "SELECT code FROM diagnostic WHERE project_id=?", (p["id"],))}
    assert "ACQUISITION_OVERDUE" in codes


def test_failed_backtest_releases_the_project_from_calibrating(env, monkeypatch):
    """A backtest that dies must not leave the project in 'calibrating' forever —
    that state is owned by the backtest run, success or failure."""
    con, fake, pipeline = env
    p = _project(con)
    con.execute("UPDATE project SET status='calibrating' WHERE id=?", (p["id"],))

    def boom(*a, **k):
        raise RuntimeError("catalogue unreachable")

    monkeypatch.setattr(fake, "search", boom)
    with pytest.raises(RuntimeError):
        pipeline.backtest(con, None, {"project_id": p["id"], "years": 1})
    assert con.execute("SELECT status FROM project WHERE id=?",
                       (p["id"],)).fetchone()["status"] == "draft"
