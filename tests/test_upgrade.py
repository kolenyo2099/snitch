"""A monitor that was set up with an earlier version of a method keeps working, keeps what
its owner chose, and says what is different."""
import json
from dataclasses import replace

import pytest

from snitch import db, recipes
from test_monitoring import method, night, problems, runs, site  # noqa: F401
from test_pipeline import _drain, _project
from test_pipeline import env  # noqa: F401 - the fixture


def _set(con, m, recipe, version, params):
    con.execute("UPDATE project_methodology SET recipe_id=?, recipe_version=?, params_json=?"
                " WHERE id=?", (recipe, version, json.dumps(params), m["id"]))


def test_old_settings_are_kept_unless_their_meaning_changed(env):  # noqa: F811
    con, _, _ = env
    p = _project(con)
    m = method(con, p)
    new = recipes.REGISTRY["flood_radar"]["defaults"]
    _set(con, m, "flood_radar", "1.0", {
        "threshold": 2.4, "threshold_provenance": {"source": "user"}, "max_slope_deg": 9.0,
        "polarisation": "VV", "a_setting_since_removed": 7, "_stretch": [[0, 1]]})
    assert recipes.upgrade(con) == 1
    m = method(con, p)
    params = json.loads(m["params_json"])
    assert m["recipe_version"] == recipes.REGISTRY["flood_radar"]["version"]
    assert params["threshold"] == new["threshold"]          # it was a ratio of other units
    assert "threshold_provenance" not in params
    assert (params["max_slope_deg"], params["polarisation"]) == (9.0, "VV")
    assert params["max_hand_m"] == new["max_hand_m"]        # a setting that is new to it
    assert "a_setting_since_removed" not in params and params["_stretch"] == [[0, 1]]
    said = problems(con)["METHOD_UPDATED"]
    assert "threshold" in said["message"]
    assert json.loads(said["detail_json"])["before"] == {"threshold": 2.4}
    assert recipes.upgrade(con) == 0
    assert len(con.execute("SELECT * FROM diagnostic WHERE code='METHOD_UPDATED'")
               .fetchall()) == 1


def test_an_update_that_changes_no_numbers_is_not_announced(env):  # noqa: F811
    con, _, _ = env
    p = _project(con)
    chosen = {"threshold": 4.5, "threshold_provenance": {"source": "user"}}
    _set(con, method(con, p), "vegetation_loss_optical", "1.0", chosen)
    assert recipes.upgrade(con) == 1
    assert json.loads(method(con, p)["params_json"]).items() >= chosen.items()
    assert "METHOD_UPDATED" not in problems(con)


def test_opening_an_old_database_upgrades_it(env):  # noqa: F811
    con, _, _ = env
    p = _project(con)
    _set(con, method(con, p), "general_change_optical", "1.0",
         {"threshold": 0.01, "max_iterations": 50})
    db._PREPARED.clear()                        # as after a restart
    again = db.connect()
    params = json.loads(method(again, p)["params_json"])
    again.close()
    assert params["threshold"] == 3.0 and "max_iterations" not in params


@pytest.fixture
def newer_method(site, monkeypatch):  # noqa: F811
    """A monitor that has been running, and then its method gets a new version."""
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)
    det = pipeline.DETECTORS["harmonic_residual"]
    monkeypatch.setattr(type(det), "spec", replace(det.spec, version="9.0"))
    return con, sky, pipeline, p


def test_normal_is_learned_again_before_the_next_image_is_scored(newer_method):
    con, sky, pipeline, p = newer_method
    before, scored = method(con, p)["baseline_artifact_id"], len(runs(con))
    con.execute("DELETE FROM run WHERE id=(SELECT MAX(id) FROM run)")   # tonight's image
    night(con, p)
    m = method(con, p)
    assert m["baseline_artifact_id"] != before
    assert pipeline._baseline_meta(con, m["baseline_artifact_id"])["detector_version"] == "9.0"
    now = runs(con)
    assert len(now) == scored
    assert json.loads(now[-1]["summary_json"])["baseline_artifact_id"] == \
        m["baseline_artifact_id"]
    assert not con.execute("SELECT 1 FROM run WHERE status='failed'").fetchone()
    # It learns from the same years as before, not from whatever has happened since.
    old, new = (pipeline._baseline_meta(con, i)
                for i in (before, m["baseline_artifact_id"]))
    assert new["fitted_to"][:7] == old["fitted_to"][:7]


def test_rescoring_history_uses_the_new_version_throughout(newer_method):
    con, sky, pipeline, p = newer_method
    m = method(con, p)
    db.enqueue(con, "reanalyse", {"project_id": p["id"], "methodology_id": m["id"],
                                  "params": {}}, p["id"])
    _drain(con)
    live = con.execute(f"SELECT * FROM run WHERE {db.live_run()} AND status='ok'").fetchall()
    assert live and {r["detector_version"] for r in live} == {"9.0"}
    used = {json.loads(r["summary_json"])["baseline_artifact_id"] for r in live}
    assert used == {method(con, p)["baseline_artifact_id"]} != {m["baseline_artifact_id"]}


def test_a_rehearsal_after_the_update_does_not_reuse_the_old_normal(site, monkeypatch):  # noqa: F811
    con, sky, pipeline = site
    p, kept = _project(con), []
    det = pipeline.DETECTORS["harmonic_residual"]
    for version in ("8.0", "8.0", "9.0"):
        monkeypatch.setattr(type(det), "spec", replace(det.spec, version=version))
        db.enqueue(con, "backtest", {"project_id": p["id"], "years": 1}, p["id"])
        _drain(con)
        kept.append(method(con, p)["backtest_baseline_id"])
        assert pipeline._baseline_meta(con, kept[-1])["detector_version"] == version
    assert kept[0] == kept[1] != kept[2]


def test_recipes_with_mistakes_are_refused(tmp_path, monkeypatch):
    import yaml
    with open(f"{recipes.ROOT}/general_change_optical.yaml") as f:
        good = yaml.safe_load(f)
    monkeypatch.setattr(recipes, "ROOT", str(tmp_path))

    def check(**over):
        (tmp_path / "r.yaml").write_text(yaml.safe_dump({**good, **over}))
        return recipes.load()
    assert check()
    for wrong in ({"mask_chain": ["clowds"]}, {"display_bands": ["B04", "B99", "B02"]},
                  {"upgrade": {"reset": ["no_such_setting"]}}):
        with pytest.raises(ValueError):
            check(**wrong)
