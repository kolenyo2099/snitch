"""The store: nothing that a record points at is ever swept away, and what is swept away
really frees its space."""
import json
import os

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from snitch import artifacts, db


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("SNITCH_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    con = db.connect()
    now = db.now()
    con.execute("INSERT INTO project(id,uuid,name,aoi_geojson,aoi_area_km2,analysis_crs,"
                "recipe_id,recipe_version,params_json,adapter_preference,schedule_cron,"
                "status,created_at,updated_at) VALUES (1,'p','P','{}',1,'EPSG:32631',"
                "'vegetation_loss_optical','1.0','{}','[]','0 5 * * *','active',?,?)",
                (now, now))
    db.ensure_methodologies(con, 1)
    yield con
    con.close()


def _put(con, text: str, days_old: int = 3) -> int:
    kept = artifacts.put_bytes(con, text.encode() * 100, "text/plain")
    con.execute("UPDATE artifact SET created_at=datetime('now', ?) WHERE id=?",
                (f"-{days_old} days", kept))
    return kept


def test_everything_a_record_points_at_survives_the_sweep(con):
    names = ("monitoring baseline", "rehearsal baseline", "earlier baseline", "score",
             "mask", "chip", "layer", "sidecar", "older sidecar", "backtest export")
    ids = {n: _put(con, n) for n in names}
    con.execute("UPDATE project_methodology SET baseline_artifact_id=?,"
                " backtest_baseline_id=?, params_json=?",
                (ids["monitoring baseline"], ids["rehearsal baseline"], json.dumps({
                    "threshold": 3, "_gee_sidecar_artifact_id": ids["sidecar"],
                    "threshold_provenance": {
                        "backtest_artifact_id": ids["backtest export"]}})))
    con.execute("INSERT INTO run(uuid,project_id,kind,detector_id,detector_version,"
                "params_json,started_at,status,compute_backend,score_raster_id,"
                "mask_raster_id,summary_json)"
                " VALUES ('r',1,'forward','d','1',?,?,'ok','local',?,?,?)",
                (json.dumps({"_gee_sidecar_artifact_id": ids["older sidecar"]}), db.now(),
                 ids["score"], ids["mask"], json.dumps({
                     "baseline_artifact_id": ids["earlier baseline"], "changed_pixels": 7,
                     "aux": {"calibration_chips": {"before": ids["chip"]},
                             "mask_layers": {"cloud": ids["layer"]}}})))
    orphan, fresh = _put(con, "nobody wants this"), _put(con, "still being made", days_old=0)
    assert artifacts.gc(con)["count"] == 1
    assert artifacts.read(con, orphan)                      # a dry run removes nothing
    out = artifacts.gc(con, dry_run=False)
    assert (out["count"], out["bytes"]) == (1, 1700)
    left = {r["id"] for r in con.execute("SELECT id FROM artifact")}
    assert left == {*ids.values(), fresh}
    assert all(artifacts.read(con, i) for i in left)


def test_sweeping_frees_the_copy_in_the_project_folder_too(con):
    orphan, kept = _put(con, "old picture"), _put(con, "current picture")
    con.execute("UPDATE project SET baseline_artifact_id=?", (kept,))
    gone = artifacts.link_project(con, orphan, 1, "chips", "old.png")
    stays = artifacts.link_project(con, kept, 1, "chips", "current.png")
    artifacts.gc(con, dry_run=False)
    assert not os.path.exists(gone) and os.path.exists(stays)


def test_a_raster_says_what_it_is_even_outside_the_store(con, tmp_path):
    meta = {"kind": "score", "run": "abc", "units": "z"}
    kept = artifacts.put_cog(con, np.eye(8, dtype="float32"), "EPSG:32631",
                             from_origin(500000, 0, 10, 10), meta=meta)
    copy = tmp_path / "copy.tif"
    copy.write_bytes(artifacts.read(con, kept))
    with rasterio.open(copy) as src:
        assert json.loads(src.tags()["snitch"]) == meta
        assert np.array_equal(src.read(1), np.eye(8))


def test_a_damaged_store_is_repaired_by_storing_again(con):
    kept = _put(con, "precious")
    whole = artifacts.read(con, kept)
    os.remove(artifacts.local_path(con, kept))
    assert _put(con, "precious") == kept and artifacts.read(con, kept) == whole
    with open(artifacts.local_path(con, kept), "wb"):
        pass                            # what a power cut leaves of a file
    assert _put(con, "precious") == kept and artifacts.read(con, kept) == whole


def test_a_disk_that_is_full_is_not_filled_up_with_halves(con, tmp_path, monkeypatch):
    def full(fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(artifacts.os, "fsync", full)
    with pytest.raises(OSError):
        _put(con, "one more")
    assert [f for _, _, files in os.walk(tmp_path / "artifacts") for f in files] == []
    assert con.execute("SELECT COUNT(*) FROM artifact").fetchone()[0] == 0
