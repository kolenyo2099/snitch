"""A monitor that was set up with an earlier version of a method keeps working, keeps what
its owner chose, and says what is different."""
# ruff: noqa: F811 - the fixtures come from other files
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from snitch import db, recipes, status
from test_monitoring import method, night, problems, runs, site  # noqa: F401
from test_pipeline import _drain, _project
from test_pipeline import env  # noqa: F401 - the fixture


def _set(con, m, recipe, version, params):
    con.execute("UPDATE project_methodology SET recipe_id=?, recipe_version=?, params_json=?"
                " WHERE id=?", (recipe, version, json.dumps(params), m["id"]))


def test_old_settings_are_kept_unless_their_meaning_changed(env):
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


def test_only_what_is_new_to_a_monitor_is_said_and_changed(env):
    """Its threshold was chosen after the version that gave thresholds another meaning."""
    con, _, _ = env
    p = _project(con)
    first, second = recipes.REGISTRY["general_change_optical"]["upgrade"]
    chosen = {"threshold": 4.5, "threshold_provenance": {"source": "user"}}
    for version, told in (("2.0", [second]), ("1.0", [first, second])):
        con.execute("DELETE FROM diagnostic")
        _set(con, method(con, p), "general_change_optical", version, chosen)
        assert recipes.upgrade(con) == 1
        now = json.loads(method(con, p)["params_json"])
        assert now["threshold"] == (4.5 if version == "2.0" else 3.0)
        said = problems(con)["METHOD_UPDATED"]["message"]
        assert [s for s in (first, second) if s["note"] in said] == told
        assert ("not comparable" in said) == (version == "1.0"), "as the chart tells them apart"


def test_an_update_that_changes_no_numbers_is_not_announced(env, monkeypatch):
    con, _, _ = env
    p = _project(con)
    monkeypatch.setitem(recipes.REGISTRY["vegetation_loss_optical"], "upgrade", [])
    chosen = {"threshold": 4.5, "threshold_provenance": {"source": "user"}}
    _set(con, method(con, p), "vegetation_loss_optical", "1.0", chosen)
    assert recipes.upgrade(con) == 1
    assert json.loads(method(con, p)["params_json"]).items() >= chosen.items()
    assert "METHOD_UPDATED" not in problems(con)


def test_opening_an_old_database_upgrades_it(env):
    con, _, _ = env
    p = _project(con)
    _set(con, method(con, p), "general_change_optical", "1.0",
         {"threshold": 0.01, "max_iterations": 50})
    db._PREPARED.clear()                        # as after a restart
    again = db.connect()
    params = json.loads(method(again, p)["params_json"])
    again.close()
    assert params["threshold"] == 3.0 and "max_iterations" not in params


def test_a_problem_this_version_has_no_name_for_is_over(env):
    """Nothing would ever end it, and it would be told every week."""
    con, _, _ = env
    db.condition(con, "SCHEDULER_DOWN", "error", "What an earlier version called it.")
    db.condition(con, "DISK_LOW", "error", "This one is known.")
    db._PREPARED.clear()
    db.connect().close()
    assert [r["code"] for r in con.execute(
        "SELECT code FROM diagnostic WHERE resolved_at IS NULL")] == ["DISK_LOW"]


@pytest.mark.parametrize("recipe, had, asks", [
    ("vegetation_loss_optical", ["cdse", "earthsearch"], ["earthsearch", "planetary"]),
    ("vegetation_loss_optical", ["cdse"], ["earthsearch", "planetary"]),
    ("vegetation_loss_optical", ["earthsearch"], ["earthsearch"]),
    ("flood_radar", ["cdse", "earthsearch", "planetary"], ["earthsearch", "planetary"]),
    ("flood_radar", ["planetary"], ["planetary"])])
def test_a_site_asks_the_open_archives_instead_of_those_that_wanted_an_account(
        env, recipe, had, asks):
    con, _, _ = env
    p = _project(con)
    con.execute("UPDATE project SET recipe_id=?, adapter_preference=?",
                (recipe, json.dumps(had)))
    db._PREPARED.clear()
    db.connect().close()
    now = con.execute("SELECT adapter_preference FROM project WHERE id=?", (p["id"],))
    assert json.loads(now.fetchone()[0]) == asks


def test_what_belonged_to_the_sources_with_an_account_is_over(env):
    """The budget of Earth Engine, and the cloud masks that nobody else had."""
    con, _, _ = env
    p = _project(con)
    m = method(con, p)
    recipe = recipes.REGISTRY["vegetation_loss_optical"]
    _set(con, m, recipe["id"], recipe["version"], {
        "threshold": 4.5, "cloudscore_threshold": 0.6, "s2cloudless_threshold": 0.4,
        "_stretch": [[0, 1]]})
    for code, key in (("QUOTA_EXHAUSTED", recipe["id"]), ("CLOUD_MASK_SUBSTITUTED", "S2"),
                      ("MASK_UNAVAILABLE", "s2cloudless"), ("MASK_UNAVAILABLE", "scl_shadow")):
        db.condition(con, code, "error", "...", project_id=p["id"], key=key)
    db._PREPARED.clear()
    db.connect().close()
    assert [json.loads(r["detail_json"])["key"] for r in con.execute(
        "SELECT * FROM diagnostic WHERE resolved_at IS NULL")] == ["scl_shadow"]
    params = json.loads(method(con, p)["params_json"])
    assert params == {**recipe["defaults"], "threshold": 4.5, "_stretch": [[0, 1]]}


@pytest.fixture
def first_version(tmp_path, monkeypatch):
    """A database the first version wrote."""
    path = str(tmp_path / "t.db")
    monkeypatch.setattr(db, "DB_PATH", path)
    old = sqlite3.connect(path)
    old.executescript(Path(__file__).with_name("old_installation.sql").read_text())
    yield old
    old.close()


@pytest.fixture
def taken_over(first_version):
    """The same, opened by this one."""
    first_version.close()
    con = db.connect()
    yield con
    con.close()


def test_the_problems_of_the_old_version_do_not_stay_for_ever(taken_over):
    """It never closed one when it was over. A site that was fine opened with "No radar
    images from the chosen orbit", and an hour later that went out as a message."""
    con = taken_over
    assert con.execute("SELECT COUNT(*) FROM diagnostic WHERE code='ORBIT_MISMATCH'"
                       ).fetchone()[0], "it is still there to look up"
    assert problems(con).keys() <= {"METHOD_UPDATED"}
    assert status.overview(con)["sites"][0]["state"]["level"] != "attention"


def test_verdicts_and_notes_on_alerts_become_those_of_the_event(taken_over):
    events = {e["id"]: e for e in status.events(taken_over)["items"]}
    assert [events[n]["user_status"] for n in (1, 2)] == ["true", "true"], \
        "a later alert that nobody judged does not undo the verdict on the first"
    assert events[1]["user_note"] == "Seen from the road.\nThe dam is open."
    assert events[2]["user_note"] is None


def test_what_the_first_version_said_in_the_place_of_people_is_no_verdict(first_version):
    """It marked what it had not seen again within weeks as "not sure yet", with a note, and
    the change waited for nobody any more. Some people had written there as well."""
    marks = {1: ("unclear", " [retracted: never confirmed]"),
             2: ("unclear", "Ask Ana. [retracted: never confirmed]"),
             3: ("false", "Only a shadow. [retracted: never confirmed]"),
             4: ("unclear", "The road is closed.")}
    for alert, (verdict, note) in marks.items():
        first_version.execute("UPDATE alert SET user_status=?, user_note=?, incident_id=?"
                              " WHERE id=?", (verdict, note, alert, alert))
        first_version.execute(
            "INSERT OR IGNORE INTO incident SELECT ?, ? || uuid, project_id, opened_at,"
            " closed_at, state, peak_score, cumulative_area_m2, title, methodology_id"
            " FROM incident WHERE id=1", (alert, alert))
    first_version.commit()
    con = db.connect()
    events = {e["id"]: (e["user_status"], e["user_note"]) for e in status.events(con)["items"]}
    assert events == {1: ("new", None), 2: ("new", "Ask Ana."), 3: ("false", "Only a shadow."),
                      4: ("unclear", "The road is closed.")}
    con.close()


def test_an_old_event_is_no_larger_than_its_site_and_new_only_once(taken_over):
    """Areas were added up over all dates, and every date raised an alert."""
    e = status.event(taken_over, 1)
    assert e["area_m2"] < e["largest_area_m2"] == 12465700 < 16e6
    assert [a["headline"].split(",")[0] for a in e["alerts"]] == [
        "new change", "change still there", "change still there"]


def test_what_is_normal_is_not_learned_once_for_every_image_that_waited(taken_over):
    """The first version queued it again with each of them: an hour of reading images for
    a site that had been switched on with a month to catch up on."""
    left = {r["kind"]: r["n"] for r in taken_over.execute(
        "SELECT kind, COUNT(*) n FROM job WHERE status IN ('queued','leased') GROUP BY kind")}
    assert left == {"run": 1}, "the image that waited is still there, and asks for it"


def test_every_page_of_an_old_installation_opens(taken_over, client):
    v1 = "/api/v1"
    p, *_ = client.get(f"{v1}/projects").json()["items"]
    runs, alerts = (client.get(f"{v1}/projects/{p['uuid']}/{what}").json()["items"]
                    for what in ("runs", "alerts"))
    assert (len(runs), len(alerts)) == (4, 4)
    pages = ["/overview", "/events", "/health", "/config", f"/projects/{p['uuid']}",
             *(f"/runs/{r['uuid']}" for r in runs), *(f"/alerts/{a['uuid']}" for a in alerts),
             f"/projects/{p['uuid']}/history", f"/alerts/{alerts[0]['uuid']}/export"]
    assert {page: client.get(v1 + page).status_code for page in pages} == {
        page: 200 for page in pages}


def test_every_method_that_works_differently_now_is_named(taken_over):
    """They were taken for one and the same problem, of which only the last was shown."""
    site, = status.overview(taken_over)["sites"]
    said = [g["message"].split(" works")[0] for g in site["problems"]]
    assert sorted(said) == ["Flooding", "Site activity (radar)"]


def test_a_new_version_names_settings_as_the_form_does(taken_over):
    said = taken_over.execute("SELECT message FROM diagnostic WHERE code='METHOD_UPDATED' AND"
                              " message LIKE 'Site activity%'").fetchone()["message"]
    assert said.endswith("start again from the new default: Smallest change to report.")


@pytest.fixture
def newer_method(site, monkeypatch):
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


def test_a_rehearsal_after_the_update_does_not_reuse_the_old_normal(site, monkeypatch):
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
                  {"upgrade": [{"to": "2.0", "note": "", "reset": ["no_such_setting"]}]},
                  {"upgrade": [{"to": "9.0", "note": "Not made yet."}]}):
        with pytest.raises(ValueError):
            check(**wrong)
