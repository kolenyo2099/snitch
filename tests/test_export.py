"""The evidence bundle has to convince somebody who does not have Snitch."""
import hashlib
import io
import json
import os
import zipfile

import pytest

from snitch import artifacts, db, export
from snitch.detectors import REGISTRY as DETECTORS
from snitch.recipes import REGISTRY as RECIPES

V1 = "/api/v1"


def opened(r) -> dict[str, bytes]:
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return {n: z.read(n) for n in z.namelist()}


@pytest.fixture
def told(client, records):
    """A site with two methods, one event in two alerts, a quiet date, and one date that was
    scored a second time."""
    con = records.con
    site = records.site("Río Ñ")
    t = db.now()
    con.execute("INSERT INTO project_methodology(project_id,recipe_id,recipe_version,"
                "params_json,status,created_at,updated_at) VALUES"
                " (?,'water_extent_optical','2.0','{\"threshold\":0.2}','on',?,?)",
                (site["id"], t, t))
    event = records.event(site, "2025-05-01")
    alerts = [records.alert(site, "2025-05-01", event, confidence="provisional"),
              records.alert(site, "2025-05-11", event, reason="confirmed")]
    records.run(site, "2025-05-21")
    records.run(site, "2025-05-06")
    records.run(site, "2025-05-06", kind="reanalysis")
    for i, r in enumerate(con.execute("SELECT id FROM run ORDER BY id").fetchall()):
        aid = artifacts.put_bytes(con, f"raster {i}".encode(), "image/tiff", ".tif")
        con.execute("UPDATE run SET score_raster_id=? WHERE id=?", (aid, r["id"]))
    for i, a in enumerate(alerts):
        aid = artifacts.put_bytes(con, f"picture {i}".encode(), "image/png", ".png")
        con.execute("UPDATE alert SET after_chip_id=? WHERE uuid=?", (aid, a))
    return client, records, site, alerts


def test_a_whole_site_says_what_counts_and_leaves_nothing_out_silently(told):
    client, records, site, alerts = told
    files = opened(client.get(f"{V1}/projects/{site['uuid']}/export"))
    method = files["method.md"].decode()
    assert "Río Ñ" in method, "names are not mangled"
    assert "## Vegetation loss" in method and "## Water extent" in method
    runs = json.loads(files["runs.json"])
    assert len(runs) == 5
    old, new = [r for r in runs if r["sensed_at"].startswith("2025-05-06")]
    assert old["replaced_by"] == new["uuid"] and new["replaced_by"] is None
    event, = json.loads(files["events.json"])
    assert [s["state"] for s in event["sightings"]] == ["seen", "seen"]
    assert sum(n.startswith("rasters/") for n in files) == 2, "only dates that said something"
    manifest = json.loads(files["manifest.json"])
    assert "raised an alert" in manifest["rasters"]
    assert set(manifest["files"]) == set(files) - {"manifest.json"}
    for name, meta in manifest["files"].items():
        assert meta == {"sha256": hashlib.sha256(files[name]).hexdigest(),
                        "bytes": len(files[name])}
    for name in ("runs.json", "sources.json", "rasters/<run>_score.tif"):
        assert name in method


def test_one_alert_is_about_that_alert(told):
    client, _, _, (first, second) = told
    files = opened(client.get(f"{V1}/alerts/{second}/export"))
    assert [a["uuid"] for a in json.loads(files["alerts.json"])] == [second]
    assert len(json.loads(files["runs.json"])) == 1
    assert "## What was claimed" in files["method.md"].decode()
    assert "## Water extent" not in files["method.md"].decode(), "not the method behind it"
    assert f"chips/{second}_after.png" in files and f"chips/{first}_after.png" not in files


def test_every_kind_of_ground_that_is_left_out_is_described():
    """Battle damage said nothing but "built_up"."""
    assert {m for r in RECIPES.values() for m in r["mask_chain"]} <= set(export.MASK_SOURCES)


def test_a_result_of_an_earlier_version_is_not_described_as_one_of_this(client, records):
    """The program of today did not make it, and running it again gives something else."""
    site = records.site(recipe="battle_damage_radar")
    alert = records.alert(site, "2025-05-01")
    now = DETECTORS["pwtt_damage"].spec.version
    ways = {}
    for version in ("1.0", now):
        records.con.execute("UPDATE run SET detector_id='pwtt_damage', detector_version=?",
                            (version,))
        ways[version] = opened(client.get(f"{V1}/alerts/{alert}/export"))["method.md"].decode()
    said = f"This result was made by version 1.0. What follows describes version {now}."
    assert said in ways["1.0"]
    assert RECIPES["battle_damage_radar"]["upgrade"][0]["note"] in ways["1.0"]
    assert "This result was made by" not in ways[now]


def test_what_has_changed_since_a_result_is_counted_by_what_made_it():
    """A method and the calculation in it have versions of their own."""
    recipe = RECIPES["general_change_optical"]
    first, second = (step["note"] for step in recipe["upgrade"])

    def said(detector, version):
        text = "\n".join(export._method(recipe, recipe["defaults"], detector, version))
        return [note for note in (first, second) if note in text]
    assert said("irmad_cva", "1.0") == [first, second], "what it was before"
    assert said("seasonal_distance", "1.0") == [second]
    assert said("seasonal_distance", DETECTORS["seasonal_distance"].spec.version) == []


def test_a_file_that_is_gone_is_listed_as_gone(told):
    client, records, site, _ = told
    row = records.con.execute("SELECT artifact.* FROM artifact JOIN run ON"
                              " run.score_raster_id=artifact.id ORDER BY run.id").fetchone()
    os.remove(artifacts.local_path(records.con, row["id"]))
    manifest = json.loads(opened(client.get(f"{V1}/projects/{site['uuid']}/export"))
                          ["manifest.json"])
    assert [x["why"] for x in manifest["left_out"]] == ["no longer stored"]


def test_a_threshold_somebody_set_is_not_passed_off_as_the_default(told):
    client, records, site, _ = told
    method = opened(client.get(f"{V1}/projects/{site['uuid']}/export"))["method.md"].decode()
    assert "the default of the method (heuristic)" in method
    client.patch(f"{V1}/projects/{site['uuid']}/methodologies/{site['mid']}",
                 json={"params": {"threshold": 4.5}})
    method = opened(client.get(f"{V1}/projects/{site['uuid']}/export"))["method.md"].decode()
    assert "Threshold: **4.5**, set by hand" in method


def test_exports_do_not_pile_up_and_a_failed_one_leaves_nothing(told, tmp_path, monkeypatch):
    client, records, site, _ = told
    opened(client.get(f"{V1}/projects/{site['uuid']}/export"))
    assert os.listdir(tmp_path / "exports") == []

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(export, "_method_md", full)
    with pytest.raises(OSError):
        export.build(records.con, project_uuid=site["uuid"])
    assert os.listdir(tmp_path / "exports") == []


def test_what_does_not_exist_cannot_be_exported(client):
    for path in ("projects", "runs", "alerts"):
        assert client.get(f"{V1}/{path}/nothing/export").status_code == 404, path


def test_the_backup_can_be_restored(records, tmp_path):
    import subprocess, sqlite3, tarfile
    from snitch import config
    records.site("kept")
    artifacts.put_bytes(records.con, b"raster", "image/tiff", ".tif")
    config.save({"alerts.cooldown_days": 20})
    # The API calls its database snitch.db; the fixture does not.
    with sqlite3.connect(tmp_path / "snitch.db") as dst:
        records.con.backup(dst)
    out = subprocess.run([os.path.join(config.ROOT, "scripts", "backup.sh"),
                          str(tmp_path / "backups")], capture_output=True, text=True,
                         env={**os.environ, "SNITCH_DATA_DIR": str(tmp_path)}, timeout=60)
    assert out.returncode == 0, out.stderr
    archive = out.stdout.strip()
    assert os.listdir(tmp_path / "backups") == [os.path.basename(archive)]
    assert os.stat(archive).st_mode & 0o077 == 0, "it holds passwords"
    with tarfile.open(archive) as t:
        t.extractall(tmp_path / "restored", filter="data")
    root = tmp_path / "restored" / os.path.basename(archive).removesuffix(".tar.gz")
    con = sqlite3.connect(root / "snitch.db")
    assert con.execute("SELECT name FROM project").fetchall() == [("kept",)]
    assert (root / "config.yaml").exists() and "20" in (root / "settings.yaml").read_text()
    stored = [f for _, _, names in os.walk(root / "artifacts") for f in names]
    assert len(stored) == 1
