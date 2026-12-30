"""Nights at a site: poll, score, tell. What a real installation does unattended, played
through the job queue exactly as the worker does it.

Most of these began as a reproduced failure: an endless loop of jobs, a second method that
never saw an image, a cloudy month that looked like a quiet one."""
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest
from affine import Affine

from snitch import (
    adapters, alerting, api, baseline, db, dem, explain, geo, pipeline, registration, scheduler,
    worker)
from snitch.recipes import REGISTRY as RECIPES
from test_battle_damage import moved_down
from test_pipeline import CLEAR, SHAPE, TRANSFORM, FakeAdapter, _drain, _project
from test_pipeline import env  # noqa: F401 - the fixture

NOW = datetime.now(timezone.utc)
FIRST_HEALTHY = adapters.first_healthy          # before the fixtures put another in its place


def ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


class Sky(FakeAdapter):
    """The fake satellite, with weather, breakdowns and a calendar of its own: it came by
    every ten days, the last time three days ago, and what it saw follows from how long ago
    that was. So these tests give the same answer on every day of the year."""

    def __init__(self, name="fake"):
        super().__init__(name)
        self.cloudy = lambda day: False
        self.broken = lambda day: False
        self.partial = lambda day: False        # shows only the western half of the site
        self.down = False
        self.changed = None                     # date from which the clearing is there
        self.orbits = (None,)
        self.around = 0.0                       # degrees east, what the images show
        self.shown = lambda day: True
        self.searches, self.loads = [], []
        self.on_load = lambda scene: None

    def passes(self):
        midnight = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
        return [midnight - timedelta(days=3 + 10 * n) for n in reversed(range(145))]

    def cover(self, day):
        return 95.0 if self.cloudy(day) else 5.0

    def day(self, scene):
        return 5000 - (NOW - datetime.fromisoformat(
            scene.datetime.replace("Z", "+00:00"))).days

    def search(self, aoi, start, end, collection=None, limit=500, max_cloud=100.0):
        if self.down:
            raise ConnectionError(f"{self.name} did not answer")
        self.searches.append((start, end))
        out = []
        for s in super().search(aoi, start, end, limit=10**6):
            if not self.shown(s.datetime[:10]):
                continue
            east = 0.01 if self.partial(s.datetime[:10]) else self.around + 1
            s.item["geometry"]["coordinates"] = [
                [[-1, -1], [east, -1], [east, 1], [-1, 1], [-1, -1]]]
            for n, orbit in enumerate(self.orbits):
                if orbit is None:
                    out.append(s)
                    continue
                at = datetime.fromisoformat(s.datetime.replace("Z", "+00:00"))
                item = {**s.item, "id": f"S1_{orbit}_{s.datetime[:10]}",
                        "collection": "sentinel-1-rtc",
                        "properties": {**s.item["properties"],
                                       "datetime": (at + timedelta(hours=12 * n)).isoformat(),
                                       "sat:relative_orbit": orbit,
                                       "sat:orbit_state": "descending"}}
                from snitch import adapters
                out.append(adapters.scene_ref(item, self.name))
        return out

    def load(self, scene, aoi, bands):
        day = scene.datetime[:10]
        self.loads.append(day)
        self.on_load(scene)
        if self.broken(day):
            raise OSError(f"{day} cannot be read")
        self.event_date = self.changed
        self.cloudy_date = day if self.cloudy(day) else None
        if "VV" in bands:
            rng = np.random.default_rng(self.day(scene))
            looks = rng.gamma(4.4, 1 / 4.4, (2, *SHAPE)).astype("float32")
            return {"VV": 0.10 * looks[0], "VH": 0.02 * looks[1],
                    "_crs": "EPSG:32631", "_transform": TRANSFORM}
        have = [b for b in bands if b != "B8A"]
        data = super().load(scene, aoi, list(dict.fromkeys([*have, "B08"])))
        data |= {"B8A": data["B08"]}
        return {k: data[k] for k in [*bands, "_crs", "_transform"]}


@pytest.fixture
def site(env, monkeypatch):  # noqa: F811
    con, _, pipeline = env
    sky = Sky()
    monkeypatch.setattr(pipeline.adapters, "first_healthy", lambda prefs, sensor=None: sky)
    monkeypatch.setattr(pipeline.adapters, "get_adapter", lambda name: sky)
    monkeypatch.setattr(dem, "slope_deg", lambda *a, **k: np.zeros(SHAPE, "float32"))
    monkeypatch.setattr(dem, "hand_m", lambda *a, **k: np.zeros(SHAPE, "float32"))
    return con, sky, pipeline


def night(con, project, limit=400):
    db.enqueue(con, "poll", {"project_id": project["id"]}, project["id"])
    n = _drain(con, limit)
    assert n < limit, "the queue never emptied"
    return n


def runs(con, kind="forward", **where):
    sql = "SELECT * FROM run WHERE kind=?" + "".join(f" AND {k}=?" for k in where)
    return con.execute(sql + " ORDER BY sensed_at, id", (kind, *where.values())).fetchall()


def problems(con, open_only=True):
    """What is wrong right now."""
    return {r["code"]: r for r in con.execute(
        "SELECT * FROM diagnostic" + " WHERE resolved_at IS NULL" * open_only)}


def method(con, project):
    return db.methodology(con, project["id"])


# --- the ordinary night ------------------------------------------------------

def test_every_image_leaves_a_picture_clouds_and_all(site):
    """"Nothing changed" and "too cloudy" are claims. Whoever doubts them can look."""
    from snitch import artifacts, status
    con, sky, _ = site
    sky.cloudy = lambda day: day == str(ago(8).date())
    p = _project(con)
    night(con, p)
    looked = [i for i in status.images(con, p["id"])["items"] if i["results"]]
    assert {i["status"] for i in looked} >= {"usable"} and len(looked) >= 3
    assert all(i["picture"] for i in looked)
    assert looked[0]["picture"]["corners"] == geo.corners(TRANSFORM, SHAPE, "EPSG:32631")
    stretches = {json.dumps(json.loads(r["meta_json"])["stretch"]) for r in con.execute(
        "SELECT meta_json FROM artifact WHERE media_type='image/webp'")}
    assert len(stretches) == 1, "or two dates could not be compared"
    con.execute("UPDATE artifact SET created_at='2020-01-01T00:00:00+00:00'")
    artifacts.gc(con, dry_run=False)
    assert artifacts.read(con, looked[0]["picture"]["id"])[8:12] == b"WEBP"


def test_a_new_monitor_learns_what_is_normal_then_looks_at_the_last_month(site):
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    m = method(con, p)
    assert m["baseline_artifact_id"]
    assert datetime.fromisoformat(m["baseline_end"].replace("Z", "+00:00")) <= ago(30), \
        "whatever is happening now must not be learned as normal"
    dates = [r["sensed_at"][:10] for r in runs(con, status="ok")]
    assert dates == sorted(d for d in {x for x in sky.loads} if d >= str(ago(30).date()))
    assert len(dates) == 3
    assert not problems(con)


def test_checking_again_does_not_score_anything_twice(site):
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    before = len(runs(con))
    assert night(con, p) == 1, "only the check itself"
    # and two checks in the queue at once find the same images only once
    con.execute("DELETE FROM run")
    for _ in range(2):
        db.enqueue(con, "poll", {"project_id": p["id"]}, p["id"])
    _drain(con)
    assert len(runs(con)) == before


def test_a_second_method_sees_the_images_the_first_already_scored(site):
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    second = con.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,params_json,"
        "status,created_at,updated_at) VALUES (?,'burn_severity_optical','1.0','{}',"
        "'active',?,?)", (p["id"], db.now(), db.now())).lastrowid
    night(con, p)
    assert len(runs(con, methodology_id=second, status="ok")) == 3


def test_one_method_in_trouble_does_not_stop_the_other(site, monkeypatch):
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)
    first = method(con, p)["id"]
    second = con.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,params_json,"
        "status,created_at,updated_at) VALUES (?,'burn_severity_optical','1.0','{}',"
        "'active',?,?)", (p["id"], db.now(), db.now())).lastrowid
    con.execute("DELETE FROM run")
    real = pipeline._poll_one

    def poll_one(con, job, project_id, methodology_id, **how):
        if methodology_id == first:
            raise RuntimeError("this method is broken")
        return real(con, job, project_id, methodology_id, **how)
    monkeypatch.setattr(pipeline, "_poll_one", poll_one)
    with pytest.raises(RuntimeError):
        pipeline.poll(con, None, {"project_id": p["id"]})
    assert db.pending(con, "baseline", p["id"], methodology_id=second)


def test_a_method_that_failed_when_it_was_checked_alone_is_well_after_the_next_check(
        site, monkeypatch):
    """Switching a method on asks for a check of that method. The next one is for them all."""
    con, _, pipeline = site
    p = _project(con)
    night(con, p)
    real = pipeline._poll_one

    def broken(*a, **k):
        raise KeyError("features")
    monkeypatch.setattr(pipeline, "_poll_one", broken)
    scheduler.check_now(con, p["id"], method(con, p)["id"])
    for _ in range(5):
        con.execute("UPDATE job SET available_at=? WHERE status='queued'", (db.now(),))
        assert worker.run_one(con)
    assert "KeyError: 'features'" in problems(con)["RUN_FAILED"]["message"]
    monkeypatch.setattr(pipeline, "_poll_one", real)
    con.execute("DELETE FROM job WHERE status='queued'")
    night(con, p)
    assert not problems(con)


def test_an_outage_does_not_hide_that_another_method_is_broken(site, monkeypatch):
    """That no source answers is on record. The other thing is not."""
    con, _, pipeline = site
    p = _project(con)
    con.execute("INSERT INTO project_methodology(project_id,recipe_id,recipe_version,"
                "params_json,status,created_at,updated_at) VALUES (?,"
                "'burn_severity_optical','1.0','{}','active',?,?)", (p["id"], *[db.now()] * 2))
    faults = [worker.Reported("no source answered"), KeyError("B04")]
    monkeypatch.setattr(pipeline, "_poll_one", lambda *a, **k: (_ for _ in ()).throw(
        faults[a[3] % 2]))
    with pytest.raises(KeyError):
        pipeline.poll(con, None, {"project_id": p["id"]})


def test_a_method_that_is_off_learns_nothing_and_has_no_problems(site):
    """Switched off while its work was under way, or by an earlier version."""
    con, sky, _ = site
    p = _project(con)
    off = con.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,params_json,"
        "status,created_at,updated_at) VALUES (?,'general_change_optical','2.0','{}','off',"
        "?,?)", (p["id"], db.now(), db.now())).lastrowid
    con.execute("INSERT INTO project_methodology(project_id,recipe_id,recipe_version,"
                "params_json,status,created_at,updated_at) SELECT id,recipe_id,"
                "recipe_version,params_json,'on',created_at,updated_at FROM project")
    db.condition(con, "BASELINE_TOO_SHORT", "error", "...", p["id"],
                 key="general_change_optical")
    db.enqueue(con, "baseline", {"project_id": p["id"], "methodology_id": off}, p["id"])
    worker.run_one(con)
    assert not sky.loads
    night(con, p)
    assert sky.loads and not problems(con)


def test_after_two_months_offline_the_gap_is_filled(site):
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    con.execute("DELETE FROM run WHERE sensed_at>?", (str(ago(5)),))
    con.execute("UPDATE run SET sensed_at=?, scene_id='old', target_observation_id=NULL",
                (ago(65).isoformat(),))
    night(con, p)
    oldest = min(s for s, _ in sky.searches[-1:])
    assert 64 <= (NOW - oldest).days <= 66


@pytest.mark.parametrize("days", [80, 150])
def test_it_is_said_when_an_outage_was_too_long_to_make_up_for(site, days):
    """The images of the last 90 days are read. The time before that would have looked quiet."""
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    assert "NOT_WATCHED" not in problems(con), "a new site has missed nothing"
    con.execute("UPDATE job SET created_at=:t, updated_at=:t", {"t": ago(days).isoformat()})
    night(con, p)
    if days < 90:
        assert "NOT_WATCHED" not in problems(con)
        return
    told = problems(con)["NOT_WATCHED"]
    assert f"from {ago(150):%Y-%m-%d} to {ago(90):%Y-%m-%d}" in told["message"]
    assert told["severity"] == "info", "watching goes on, and what is still there will show"
    night(con, p)
    assert len(con.execute("SELECT 1 FROM diagnostic WHERE code='NOT_WATCHED'").fetchall()) == 1


def test_learning_again_that_falls_short_leaves_the_site_watched(site, client):
    """It said "Not being watched", though watching went on with what had been learned before."""
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    known = method(con, p)["baseline_artifact_id"]
    sky.cloudy = lambda day: day < str(ago(5).date())
    uuid, m = p["uuid"], method(con, p)["id"]
    assert client.post(f"/api/v1/projects/{uuid}/methodologies/{m}/relearn").status_code == 202
    _drain(con)
    assert method(con, p)["baseline_artifact_id"] == known
    assert client.get(f"/api/v1/projects/{uuid}").json()["state"]["level"] == "watching"
    told = problems(con)["BASELINE_TOO_SHORT"]
    assert told["severity"] == "warning"
    assert told["message"].endswith("Watching goes on with what was learned before.")


def test_new_images_are_looked_for_after_every_learning(site, client):
    """Learning that did not hold anything up was queued already when a check began to wait for
    it. The check was forgotten, and the images waited until the next day."""
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)
    db.enqueue(con, "baseline", {"project_id": p["id"], "methodology_id": method(con, p)["id"]},
               p["id"])
    con.execute("DELETE FROM run WHERE id=(SELECT MAX(id) FROM run)")
    before = len(runs(con))
    _drain(con)
    assert len(runs(con)) == before + 1


def test_a_method_that_learns_anew_after_an_update_does_not_count_as_watching(
        site, client, monkeypatch):
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)
    url = f"/api/v1/projects/{p['uuid']}"

    def state():
        got = client.get(url).json()
        return got["state"]["level"], got["methods"][0]["state"]
    assert state() == ("watching", "watching")
    det = pipeline.DETECTORS["harmonic_residual"]
    monkeypatch.setattr(type(det), "spec", replace(det.spec, version="9.0"))
    assert state() == ("watching", "watching"), "the next image sets it off"
    con.execute("DELETE FROM run WHERE id=(SELECT MAX(id) FROM run)")
    during = []
    sky.on_load = lambda scene: during.append(state()) if db.pending(
        con, "baseline", p["id"]) else None
    night(con, p)
    assert set(during) == {("learning", "learning")}
    assert state() == ("watching", "watching")


def test_a_paused_or_deleted_site_is_not_checked(site):
    con, sky, pipeline = site
    p = _project(con)
    con.execute("UPDATE project SET status='paused'")
    assert pipeline.poll(con, None, {"project_id": p["id"], "scheduled": True})["enqueued"] == 0
    con.execute("UPDATE project SET status='deleted'")
    assert pipeline.poll(con, None, {"project_id": p["id"]})["enqueued"] == 0
    assert not sky.searches


@pytest.mark.parametrize("while_", ["it learns", "images wait"])
def test_a_pause_counts_for_what_is_under_way_already(site, while_):
    """Paused while it was still learning, a site was checked right after that all the same. The
    page said "Paused", and messages went out."""
    con, sky, _ = site
    p = _project(con)
    if while_ == "images wait":
        night(con, p)
        con.execute("DELETE FROM run")

    def meanwhile(scene):
        if len(sky.loads) == (40 if while_ == "it learns" else 1):
            con.execute("UPDATE project SET status='paused'")
    sky.loads.clear()
    sky.on_load = meanwhile
    night(con, p)
    begun = len(runs(con))
    assert begun == (0 if while_ == "it learns" else 1)
    assert method(con, p)["baseline_artifact_id"], "what it had learned by then is kept"
    con.execute("UPDATE project SET status='active'")
    night(con, p)
    assert len(runs(con, status="ok")) == 3, "and nothing is lost by it"


@pytest.mark.parametrize("job", ["learning", "backtest", "reanalyse"])
def test_nothing_goes_on_for_a_site_that_was_deleted(site, job):
    """Every image of the last years was read all the same, for hours at a large site, while the
    others waited."""
    con, sky, _ = site
    p = _project(con)
    if job != "learning":
        night(con, p)
        db.enqueue(con, "backtest", {"project_id": p["id"], "years": 1}, p["id"])
        if job == "reanalyse":
            _drain(con, 400)
            db.enqueue(con, "reanalyse", {"project_id": p["id"]}, p["id"])
    before = len(con.execute("SELECT id FROM run").fetchall())

    def meanwhile(scene):
        if len(sky.loads) == 10:
            con.execute("UPDATE project SET status='deleted'")
    sky.loads.clear()
    sky.on_load = meanwhile
    if job == "learning":
        night(con, p)
    _drain(con, 400)
    assert 10 <= len(sky.loads) <= 12
    assert len(con.execute("SELECT id FROM run").fetchall()) - before <= 10
    assert {r["status"] for r in con.execute("SELECT status FROM job")} == {"done"}
    assert "RUN_FAILED" not in problems(con)


# --- when the site cannot be seen --------------------------------------------

def test_too_few_clear_images_is_said_once_and_asked_again_next_week(site):
    """This used to loop: no baseline, so fit one; the fit fails; the images still wait
    for a baseline, so fit one..."""
    con, sky, _ = site
    sky.cloudy = lambda day: True
    p = _project(con)
    assert night(con, p) == 2, "one check, one attempt to learn"
    m = method(con, p)
    assert "Found 0 clear images" in m["baseline_error"]
    assert problems(con)["BASELINE_TOO_SHORT"]["severity"] == "error"
    assert con.execute("SELECT status FROM project").fetchone()["status"] == "active"
    assert night(con, p) == 1, "not again tomorrow"

    sky.cloudy = lambda day: False
    con.execute("UPDATE project_methodology SET baseline_attempted_at=?",
                (ago(8).isoformat(),))
    night(con, p)
    assert method(con, p)["baseline_artifact_id"] and method(con, p)["baseline_error"] is None
    assert not problems(con)
    assert len(runs(con, status="ok")) == 3


@pytest.mark.parametrize("share, words", [(0.6999, "69%"), (0.7, "70%"), (0.29, "29%"),
                                          (0.9999, "99%"), (1.0, "100%"), (0.004, "under 1%"),
                                          (0.0, "0%")])
def test_what_could_be_seen_is_never_rounded_up(share, words):
    """"70% was visible, and 70% are needed" is no reason not to score an image."""
    assert explain.percent(share) == words


def test_a_blind_spell_is_one_open_record_until_it_clears(site):
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)
    con.execute("DELETE FROM run")
    con.execute("DELETE FROM observation WHERE sensed_at>?", (ago(30).isoformat(),))
    sky.cloudy = lambda day: day >= str(ago(30).date())
    night(con, p)
    assert [r["skip_reason"] for r in runs(con)] == ["gated"] * 3
    assert "0% of the site was visible" in json.loads(
        runs(con)[0]["summary_json"])["no_alert_reason_text"]
    blind = problems(con)
    assert {"LOW_VALID_FRACTION", "PERSISTENT_OCCLUSION"} <= blind.keys()
    assert "None of the last 3 images" in blind["PERSISTENT_OCCLUSION"]["message"]
    assert "ACQUISITION_OVERDUE" in blind, "though this very check brought three new images"

    con.execute("DELETE FROM run WHERE id=(SELECT MAX(id) FROM run)")
    sky.cloudy = lambda day: False
    night(con, p)
    assert not problems(con), "a clear image ends the spell"
    assert len(problems(con, open_only=False)) >= 2, "but it stays on record"


def test_a_site_is_not_called_unseen_while_newer_images_are_waiting(site, monkeypatch):
    """The first thing a new site said was that nobody had seen it for a while. After an outage
    with many images to catch up on, that could have become a message."""
    con, sky, pipeline = site
    p = _project(con)
    said, condition = [], db.condition
    monkeypatch.setattr(db, "condition", lambda con, code, *a, **k: (
        said.append(code), condition(con, code, *a, **k))[1])
    passes = [str(ago(d).date()) for d in (23, 13, 3)]
    sky.cloudy = lambda day: day in passes[:2]
    night(con, p)
    assert [r["status"] for r in runs(con)] == ["skipped", "skipped", "ok"] and said == []

    # If the newest one cannot be read, what the others showed counts, and not only a week later.
    con.execute("DELETE FROM run")
    con.execute("DELETE FROM observation WHERE sensed_at>?", (ago(30).isoformat(),))
    sky.cloudy, sky.broken = lambda day: True, lambda day: day == passes[2]
    night(con, p)
    assert [r["status"] for r in runs(con)] == ["skipped", "skipped"], "the third is tried again"
    assert "ACQUISITION_OVERDUE" in problems(con)


def test_images_that_wait_for_another_method_do_not_put_the_question_off(site):
    """They may be radar images. With them the question would be forgotten until next week."""
    from snitch.recipes import REGISTRY
    con, sky, pipeline = site
    p = _project(con)
    pipeline._write_observation(con, p, sky._scene(ago(3)), 0.1, {}, "partial")

    def judged(waiting_for: int):
        con.execute("DELETE FROM job")
        db.enqueue(con, "run", {"methodology_id": waiting_for}, p["id"])
        pipeline._check_visibility(con, p, REGISTRY["vegetation_loss_optical"], 1)
        return set(problems(con))
    assert judged(waiting_for=1) == set()
    assert judged(waiting_for=2) == {"LOW_VALID_FRACTION"}


def test_one_cloudy_image_is_weather_and_one_that_ends_inside_the_site_is_not_even_that(site):
    con, sky, pipeline = site
    p = _project(con)
    from snitch.recipes import REGISTRY

    def after(days, share, status, why=None):
        pipeline._write_observation(con, p, sky._scene(ago(days)), share, {}, status, why)
        pipeline._check_visibility(con, p, REGISTRY["vegetation_loss_optical"], 1)
        return set(problems(con))
    assert after(14, 1.0, "usable") == set()
    assert after(13, 0.1, "partial") == {"LOW_VALID_FRACTION"}
    for days in (12, 11, 10):
        assert after(days, 0.0, "rejected", f"{pipeline._OFF_FRAME} 50% of the site.") == \
            {"LOW_VALID_FRACTION"}
    assert after(8, 0.1, "partial") == {"LOW_VALID_FRACTION"}
    assert after(5, 0.1, "partial") == {"LOW_VALID_FRACTION", "PERSISTENT_OCCLUSION"}


def test_a_second_look_at_an_image_can_only_improve_it(site):
    """Two methods read the same image, and one of them masks more."""
    con, sky, pipeline = site
    p = _project(con)

    def after(share, status):
        pipeline._write_observation(con, p, sky._scene(ago(3)), share, {}, status)
        return tuple(con.execute("SELECT valid_fraction, status FROM observation").fetchone())
    assert after(0.4, "partial") == (0.4, "partial")
    assert after(0.9, "usable") == (0.9, "usable")
    assert after(0.5, "partial") == (0.9, "usable")
    assert after(0.8, "usable") == (0.9, "usable")
    assert after(0.0, "misplaced") == (0.0, "misplaced"), "it does not show the site at all"


def test_an_image_that_waits_to_be_scored_is_not_queued_again(site):
    con, _, _ = site
    p = _project(con)
    night(con, p)
    con.execute("DELETE FROM run")
    for _ in range(2):
        db.enqueue(con, "poll", {"project_id": p["id"]}, p["id"])
        assert worker.run_one(con, kinds=("poll",))
    waiting = [json.loads(j["payload_json"])["scene_id"] for j in con.execute(
        "SELECT payload_json FROM job WHERE kind='run' AND status='queued'")]
    assert len(waiting) == len(set(waiting)) == 3


def test_an_image_of_half_the_site_waits_for_the_other_half(site):
    con, sky, pipeline = site
    p = _project(con)
    from snitch.recipes import REGISTRY
    recipe, mid = REGISTRY["vegetation_loss_optical"], method(con, p)["id"]
    scene = sky._scene(NOW - timedelta(hours=3))
    scene.item["geometry"]["coordinates"] = [
        [[-1, -1], [0.01, -1], [0.01, 1], [-1, 1], [-1, -1]]]
    assert pipeline._admit(con, p, recipe, [scene], mid) == []
    # The second archive lists its images a day and a half late, and the other half with them.
    slow = sky._scene(NOW - timedelta(hours=40))
    slow.item["geometry"] = scene.item["geometry"]
    slow.item["properties"]["created"] = (NOW - timedelta(hours=2)).isoformat()
    assert pipeline._admit(con, p, recipe, [slow], mid) == []
    assert con.execute("SELECT COUNT(*) n FROM observation").fetchone()["n"] == 0

    late = sky._scene(NOW - timedelta(hours=30))
    late.item["geometry"] = scene.item["geometry"]
    assert pipeline._admit(con, p, recipe, [late], mid) == []
    o = con.execute("SELECT * FROM observation").fetchone()
    assert o["status"] == "rejected" and "covers only 50%" in o["rejection_reason"]

    # The neighbouring tile turned up after all.
    late.item["geometry"]["coordinates"] = [[[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]]]
    assert [s.scene_id for s in pipeline._admit(con, p, recipe, [late], mid)] == \
        [late.scene_id]


def test_the_same_overpass_under_a_new_name_is_not_a_new_image(site):
    """Archives republish. Different id, same moment, same ground."""
    con, sky, pipeline = site
    p = _project(con)
    from snitch.recipes import REGISTRY
    night(con, p)
    again = sky._scene(datetime.fromisoformat(runs(con)[-1]["sensed_at"].replace("Z", "+00:00")))
    again.scene_id = again.item["id"] = "S2_reprocessed"
    assert pipeline._admit(con, p, REGISTRY["vegetation_loss_optical"], [again],
                           method(con, p)["id"]) == []


def test_images_that_cannot_be_read_are_not_mistaken_for_cloudy_ones(site):
    """A network fault while learning must not end in "too cloudy, ask again next week"."""
    con, sky, _ = site
    sky.broken = lambda day: True
    p = _project(con)
    db.enqueue(con, "poll", {"project_id": p["id"]}, p["id"])
    for _ in range(1 + 5):              # the check, and every attempt to learn
        con.execute("UPDATE job SET available_at=?", (db.now(),))
        worker.run_one(con)
    m = method(con, p)
    assert m["baseline_error"] is None
    assert "images could not be read" in problems(con)["RUN_FAILED"]["message"]
    sky.broken = lambda day: False
    night(con, p)
    assert method(con, p)["baseline_artifact_id"]


def next_night(con, p, **asked):
    """The check that comes by itself, a day later, with all the attempts it is allowed.
    Returns how many images failed for good."""
    before = len(runs(con, status="failed"))
    for r in runs(con, status="failed"):
        con.execute("UPDATE run SET finished_at=? WHERE id=?", ((datetime.fromisoformat(
            r["finished_at"]) - timedelta(days=1)).isoformat(), r["id"]))
    db.enqueue(con, "poll", {"project_id": p["id"], **(asked or {"scheduled": True})}, p["id"])
    for _ in range(100):
        con.execute("UPDATE job SET available_at=? WHERE status='queued'", (db.now(),))
        if not worker.run_one(con):
            return len(runs(con, status="failed")) - before
    raise AssertionError("the queue never emptied")


def without(con, which: int) -> str:
    """Forget one result, counted like a list. Returns its day."""
    r = runs(con)[which]
    con.execute("DELETE FROM run WHERE id=?", (r["id"],))
    return r["sensed_at"][:10]


def test_an_image_that_cannot_be_read_is_tried_less_and_less_often(site):
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    bad = without(con, -1)
    sky.broken = lambda day: day == bad
    tried = [night for night in range(28) if next_night(con, p)]
    assert tried[:3] == [0, 1, 2] and len(tried) < 10, "it may be broken for good"
    assert tried[-1] > 14, "but nobody knows that"
    failed = runs(con, status="failed")
    assert len(failed) == len(tried), "one row for a night, not one for every attempt"
    assert "cannot be read" in json.loads(failed[0]["error_json"])["error"]
    said = problems(con)["RUN_FAILED"]
    assert f"Scoring the image of {bad} failed" in said["message"]
    assert next_night(con, p, by_hand=True) == 1, "whoever asks for a check gets one"


def test_an_archive_that_is_down_for_ten_days_costs_no_image(site):
    """Three nights without an answer were once the end of every image from that time."""
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    without(con, -1), without(con, -1)
    sky.broken = lambda day: True
    for _ in range(10):
        next_night(con, p)
    assert problems(con)["RUN_FAILED"]["severity"] == "error", "nothing new can be seen"
    sky.broken = lambda day: False
    for _ in range(7):
        next_night(con, p)
    assert len(runs(con, status="ok")) == 3 and "RUN_FAILED" not in problems(con)


def test_one_bad_image_among_good_ones_is_no_reason_for_alarm(site):
    """The site has been seen since. A message that it is not being watched would be
    untrue."""
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    bad = without(con, -2)
    sky.broken = lambda day: day == bad
    next_night(con, p)
    assert problems(con)["RUN_FAILED"]["severity"] == "warning"
    db.resolve(con, p["id"], "RUN_FAILED")
    con.execute("DELETE FROM job")
    con.execute("UPDATE run SET summary_json=json_set(summary_json,'$.valid_pixels',0)")
    next_night(con, p)
    assert problems(con)["RUN_FAILED"]["severity"] == "error", "compared with nothing since"
    con.execute("UPDATE run SET summary_json=json_remove(summary_json,'$.valid_pixels')")
    newest = without(con, -1)
    sky.broken = lambda day: day in (bad, newest)
    next_night(con, p)
    assert problems(con)["RUN_FAILED"]["severity"] == "error"


def test_a_dead_catalogue_is_replaced_and_said_so(site, monkeypatch):
    con, sky, pipeline = site
    spare = Sky("spare")
    by_name = {"fake": sky, "spare": spare}
    monkeypatch.setattr(pipeline.adapters, "first_healthy",
                        lambda prefs, sensor=None: by_name[prefs[0]])
    monkeypatch.setattr(pipeline.adapters, "get_adapter", by_name.get)
    p = _project(con)
    con.execute("UPDATE project SET adapter_preference='[\"fake\",\"spare\"]'")
    night(con, p)
    con.execute("DELETE FROM run")
    sky.down = True
    night(con, p)
    assert "spare is standing in" in problems(con)["ADAPTER_FALLBACK"]["message"]
    assert len(runs(con, status="ok")) == 3

    spare.down = True
    db.enqueue(con, "poll", {"project_id": p["id"]}, p["id"])
    for _ in range(3):
        con.execute("UPDATE job SET available_at=?", (db.now(),))
        worker.run_one(con)
    found = problems(con)
    assert "No source of Sentinel-2 images could be reached" in \
        found["SOURCE_UNREACHABLE"]["message"]
    assert "RUN_FAILED" not in found, "one problem, one message"

    sky.down = spare.down = False
    night(con, p)
    assert not problems(con)


class Copy(Sky):
    """One of two archives of the same photographs. Each has its own names for them. One dates
    them by when the satellite began to record, the other up to half an hour ``later``."""

    def __init__(self, name, later=0):
        super().__init__(name)
        self.later = timedelta(minutes=later)

    def passes(self):
        return [d + self.later for d in super().passes()]

    def _scene(self, d):
        s = super()._scene(d)
        name = f"{self.name}_{s.datetime[:10]}"
        return replace(s, scene_id=name, item={**s.item, "id": name})

    def health(self):
        return {"adapter": self.name, "ok": not self.down}


@pytest.fixture
def two_archives(site, monkeypatch):
    con, _, _ = site
    first, second = Copy("earthsearch", later=34), Copy("planetary")
    monkeypatch.setattr(adapters, "first_healthy", FIRST_HEALTHY)
    monkeypatch.setattr(adapters, "get_adapter",
                        {"earthsearch": first, "planetary": second}.__getitem__)
    p = _project(con)
    con.execute("UPDATE project SET adapter_preference='[\"earthsearch\",\"planetary\"]'")
    return con, first, second, p


def _names(rows):
    return [(r["scene_id"], r["sensed_at"]) for r in rows]


@pytest.mark.parametrize("missing", ["earthsearch", "planetary"])
def test_an_image_is_scored_once_whichever_archive_it_comes_from(two_archives, missing):
    """Scored again under its other name, an image would confirm what it had shown itself."""
    con, first, second, p = two_archives
    first.down = missing == "earthsearch"
    night(con, p)
    had = _names(runs(con, status="ok"))
    used = "planetary" if first.down else "earthsearch"
    assert len(had) == 3 and all(name.startswith(used) for name, _ in had)
    first.down = not first.down
    night(con, p)
    assert _names(runs(con)) == had

    # A method that joins now has yet to see them, and calls them what the site calls them.
    joined = _joined(con, "burn_severity_optical")
    night(con, p)
    assert _names(runs(con, methodology_id=joined)) == had
    assert con.execute("SELECT COUNT(*) n FROM observation GROUP BY substr(sensed_at,1,10)"
                       " ORDER BY n DESC").fetchone()["n"] == 1


def _joined(con, recipe):
    """A second method on the same site."""
    return con.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,params_json,"
        "status,created_at,updated_at) SELECT id, ?, 'x', '{}', 'on', created_at, updated_at"
        " FROM project", (recipe,)).lastrowid


def test_two_methods_call_an_image_the_same_whichever_archive_each_of_them_reached(
        two_archives):
    """The first archive was down for a moment, just when the first of them asked."""
    con, first, second, p = two_archives
    assert method(con, p)["recipe_id"] != "burn_severity_optical"
    _joined(con, "burn_severity_optical")
    last, asked = str(ago(3).date()), []
    first.shown = second.shown = lambda day: day != last
    night(con, p)
    first.shown = second.shown = lambda day: True

    def health():
        asked.append(1)
        return {"adapter": first.name, "ok": len(asked) > 1}
    first.health = health
    night(con, p)
    scored = [r for r in runs(con) if r["sensed_at"][:10] == last]
    assert [r["scene_id"] for r in scored] == [f"planetary_{last}"] * 2 and len(asked) > 1
    assert len({r["methodology_id"] for r in scored}) == 2
    assert con.execute("SELECT COUNT(*) n FROM observation WHERE sensed_at LIKE ?",
                       (last + "%",)).fetchone()["n"] == 1


def test_an_image_is_not_the_one_before_itself(two_archives):
    """A cloud is told from bright ground by the images before: what they show too is no cloud.
    So one that is on record under another name must not count as one of them."""
    con, first, second, p = two_archives
    night(con, p)
    recipe = RECIPES[p["recipe_id"]]
    day = str(ago(3).date())
    itself = second._scene(datetime.fromisoformat(f"{day}T00:00:00+00:00"))
    look = pipeline._read(p, recipe, second, itself)
    before = pipeline._earlier_looks(con, p, recipe, look)
    on_record = [r["scene_id"] for r in con.execute(
        "SELECT scene_id FROM observation ORDER BY sensed_at DESC LIMIT 4")]
    assert on_record[0] == f"earthsearch_{day}" and itself.scene_id == f"planetary_{day}"
    look.scene = replace(itself, datetime=(itself.at + timedelta(minutes=40)).isoformat())
    assert len(before) == len(pipeline._earlier_looks(con, p, recipe, look)) == 3
    wanted = [pipeline._LOOKS[pipeline._name(p, name, look.data)] for name in on_record[1:]]
    assert all(a is b for a, b in zip(pipeline._earlier_looks(con, p, recipe, look), wanted))


def test_what_was_learned_from_the_second_archive_is_learned_again_from_the_first(two_archives):
    """The same photographs differ a little from one to the other. That is fine for a while,
    but not for years."""
    con, first, second, p = two_archives

    def learned():
        return json.loads(con.execute("SELECT meta_json FROM artifact WHERE id=?", (method(
            con, p)["baseline_artifact_id"],)).fetchone()["meta_json"])
    first.down = True
    night(con, p)
    before = learned()
    first.down = False
    without(con, -1)
    night(con, p)
    assert learned()["adapter"] == before["adapter"] == "planetary", "not in the same week"
    con.execute("UPDATE project_methodology SET baseline_attempted_at=?",
                (ago(8).isoformat(),))
    without(con, -1)
    night(con, p)
    now = learned()
    assert now["adapter"] == "earthsearch" and len(runs(con, status="ok")) == 3
    assert abs(datetime.fromisoformat(now["fitted_to"]) - datetime.fromisoformat(
        before["fitted_to"])) < timedelta(days=11), "from the same time as before"
    first.down = True
    without(con, -1)
    con.execute("UPDATE project_methodology SET baseline_attempted_at=?",
                (ago(8).isoformat(),))
    night(con, p)
    assert learned()["adapter"] == "earthsearch", "and never from the stand-in once more"


def test_images_from_a_source_that_is_gone_stay_what_they_are_on_record(two_archives):
    """An earlier version read them from Copernicus with somebody's keys. They are the same
    overpass in the open archives, under another name and address."""
    con, first, second, p = two_archives
    night(con, p)
    con.execute("UPDATE observation SET adapter='cdse', scene_id='SAFE_'||scene_id,"
                " stac_item_json=json_set(stac_item_json, '$.id', 'SAFE_'||scene_id,"
                " '$.properties.datetime', substr(sensed_at,1,10)||'T00:00:09Z')")
    con.execute("UPDATE run SET scene_id='SAFE_'||scene_id")
    had = _names(runs(con))
    night(con, p)
    assert _names(runs(con)) == had, "none of them is new"

    first.shown = lambda day: day != had[1][1][:10]     # the second archive has that one
    db.enqueue(con, "reanalyse", {"project_id": p["id"]}, p["id"])
    _drain(con)
    assert _names(runs(con, kind="reanalysis")) == had
    now = {r["scene_id"]: r for r in con.execute("SELECT * FROM observation")}
    assert [now[name]["adapter"] for name, _ in had] == ["earthsearch", "planetary",
                                                         "earthsearch"]
    assert all(now[name]["stac_item_json"].count("SAFE_") == 0 for name, _ in had)

    # One that was waiting to be scored when Snitch was updated.
    name = had[-1][0]
    con.execute("DELETE FROM run WHERE scene_id=? AND supersedes_run_id NOT NULL", (name,))
    con.execute("DELETE FROM run WHERE scene_id=?", (name,))
    db.enqueue(con, "run", {
        "project_id": p["id"], "scene_id": name, "adapter": "cdse", "kind": "forward",
        "item": {"id": name, "properties": {"datetime": f"{had[-1][1][:10]}T00:00:09Z"}}},
        p["id"])
    _drain(con)
    assert [r["scene_id"] for r in runs(con, status="ok")][-1] == name


def test_an_image_that_no_archive_has_any_more_keeps_its_result(two_archives):
    con, first, second, p = two_archives
    night(con, p)
    con.execute("UPDATE observation SET adapter='gee'")
    gone = runs(con)[0]["sensed_at"][:10]
    first.shown = second.shown = lambda day: day != gone
    db.enqueue(con, "reanalyse", {"project_id": p["id"]}, p["id"])
    _drain(con)
    assert len(runs(con, kind="reanalysis", status="ok")) == 2
    said, = [r["error_json"] for r in runs(con, status="failed", kind="reanalysis")]
    assert "came from Google Earth Engine, where it cannot be read without an account" in said
    assert "1 of 3 dates could not be scored" in problems(con)["RUN_FAILED"]["message"]
    assert [r["sensed_at"][:10] for r in runs(con, status="ok") if con.execute(
        f"SELECT 1 FROM run WHERE id=? AND {db.live_run()}", (r["id"],)).fetchone()] == [gone]


def test_radar_from_another_orbit_is_never_compared(site):
    con, sky, pipeline = site
    sky.orbits = (110, 37)
    p = _project(con)
    con.execute("UPDATE project SET recipe_id='site_activity_radar', s1_relative_orbit=110,"
                " s1_pass_direction='descending', params_json='{\"min_mapping_unit_m2\":2000}'")
    pipeline.backtest(con, None, {"project_id": p["id"], "years": 1})
    night(con, p)
    orbits = {r["relative_orbit"] for r in con.execute("SELECT relative_orbit FROM observation")}
    assert orbits == {110}, "a backtest must obey the rule the monitoring obeys"
    assert "ORBIT_MISMATCH" not in problems(con)

    con.execute("DELETE FROM run")
    sky.orbits = (37,)                          # the satellite was moved
    night(con, p)
    assert "now pass this site on 37" in problems(con)["ORBIT_MISMATCH"]["message"]


@pytest.fixture
def radar_site(site, monkeypatch):
    """Watched by radar from orbit 110. The satellites also come by on 37."""
    con, sky, pipeline = site
    # 400 m of speckle is too little to tell by what place it shows.
    monkeypatch.setattr(registration, "displaced", lambda *a: None)
    sky.orbits = (110, 37)
    p = _project(con)
    con.execute("UPDATE project SET recipe_id='site_activity_radar', s1_relative_orbit=110,"
                " params_json='{\"min_mapping_unit_m2\":2000}'")
    return con, sky, p


def _choose_orbit(con, project, orbit):
    """As the page with the settings does it."""
    con.execute("UPDATE project SET s1_relative_orbit=?", (orbit,))
    api._forget_radar(con, con.execute("SELECT * FROM project WHERE id=?",
                                       (project["id"],)).fetchone())


def _compared(con):
    """(orbit of an image, orbit of the images that it was compared with) of every result."""
    return {tuple(r) for r in con.execute(
        "SELECT seen.relative_orbit, usual.relative_orbit FROM run JOIN observation seen ON"
        " seen.id=run.target_observation_id JOIN artifact a ON"
        " a.id=json_extract(run.summary_json, '$.baseline_artifact_id'),"
        " json_each(a.meta_json, '$.observation_ids') one JOIN observation usual ON"
        " usual.id=one.value")}


@pytest.mark.parametrize("during", ["learning", "backtest", "reanalyse"])
def test_an_orbit_chosen_while_it_learns_is_the_one_it_goes_by(radar_site, during):
    """Learning takes minutes. Afterwards every image would have looked like a change."""
    con, sky, p = radar_site
    if during != "learning":
        night(con, p)
        _save(con, p, enl=5.0)
        db.enqueue(con, during, {"project_id": p["id"], "years": 1}, p["id"])
    sky.loads.clear()

    def meanwhile(scene):
        if len(sky.loads) == 10:
            _choose_orbit(con, p, 37)
    sky.on_load = meanwhile
    night(con, p)
    assert _compared(con) == {(37, 37)} | ({(110, 110)} if during != "learning" else set())
    if during == "backtest":
        note = con.execute("SELECT progress_note FROM job WHERE kind='backtest'").fetchone()[0]
        assert note == ("Stopped: Another radar orbit was chosen for this site while it was "
                        "learning.")
        db.enqueue(con, "backtest", {"project_id": p["id"], "years": 1}, p["id"])
        night(con, p)
    assert _compared(con) <= {(110, 110), (37, 37)}
    assert len(runs(con, status="ok")) == (3 if during == "learning" else 6)
    assert not {"RUN_FAILED", "BASELINE_TOO_SHORT"} & set(problems(con))


def test_an_image_that_waited_while_another_orbit_was_chosen_is_left_alone(radar_site):
    con, sky, p = radar_site
    night(con, p)
    late = runs(con)[-1]
    con.execute("DELETE FROM run WHERE id=?", (late["id"],))
    db.enqueue(con, "poll", {"project_id": p["id"]}, p["id"])
    worker.run_one(con)
    con.execute("UPDATE job SET available_at='2999' WHERE kind='run' AND status='queued'")
    _choose_orbit(con, p, 37)
    night(con, p)
    con.execute("UPDATE job SET available_at=? WHERE status='queued'", (db.now(),))
    assert late["scene_id"] in {w["scene_id"] for w in pipeline._waiting(con, p["id"])}
    _drain(con)
    assert not pipeline._waiting(con, p["id"])
    assert _compared(con) == {(110, 110), (37, 37)}


def test_scoring_again_does_not_compare_images_of_an_orbit_given_up(radar_site, monkeypatch):
    """After an update every image is scored anew, with what the method learned anew. From the
    old orbit there is nothing of the kind."""
    con, sky, p = radar_site
    det = pipeline.DETECTORS["wishart_omnibus"]
    with monkeypatch.context() as before:
        before.setattr(type(det), "spec", replace(det.spec, version="2.0"))
        night(con, p)
        _choose_orbit(con, p, 37)
        night(con, p)
    assert _compared(con) == {(110, 110), (37, 37)}
    _again(con, p)
    assert _compared(con) == {(110, 110), (37, 37)}
    counting = con.execute(
        "SELECT run.detector_version, o.relative_orbit FROM run JOIN observation o ON"
        f" o.id=run.target_observation_id WHERE {db.live_run()}").fetchall()
    assert sorted(map(tuple, counting)) == [("2.0", 110)] * 3 + [(det.spec.version, 37)] * 3
    note = con.execute("SELECT progress_note FROM job WHERE kind='reanalyse'").fetchone()[0]
    assert note == "Done: 3 dates scored again; 3 from another orbit keep their old result"


def _drawn_to_fit(con, sky):
    """A site where its images are here, and as large: 400 m, too little to see by itself where a
    radar image lies."""
    west, north, east, south = 500001, 99999, 500399, 99601
    ring = geo.corners(Affine(east - west, 0, west, 0, south - north, north), (1, 1), "EPSG:32631")
    con.execute("UPDATE project SET aoi_geojson=?", (json.dumps(
        {"type": "Polygon", "coordinates": [[*ring, ring[0]]]}),))
    sky.around = 3.0                            # degrees east, where this is


def _with_surroundings(data, px):
    """As the archives give it to whoever asks for so many pixels around the site."""
    grid = TRANSFORM @ TRANSFORM.translation(-px, -px)
    return {b: v if b.startswith("_") else np.pad(v, px, mode="reflect" if px < min(SHAPE) else
                                                  "symmetric") for b, v in data.items()} | {
        "_transform": grid}


class BothEyes(Sky):
    """Photographs, and radar when the archive for that is asked."""
    radar_down = False

    def __init__(self):
        super().__init__()
        self.lies_off = lambda day: 0           # so many pixels further down than the others

    def load(self, scene, aoi, bands, resolution, target_crs, buffer_px):
        data = _with_surroundings(super().load(scene, aoi, bands), buffer_px)
        if "VV" in bands:
            size = data["VV"].shape
            ground = 10 ** np.random.default_rng(0).normal(-1, 0.3, size)
            looks = np.random.default_rng(self.day(scene)).gamma(4.4, 1 / 4.4, (2, *size))
            beyond = 10 ** np.random.default_rng(1).normal(-1, 0.3, (200, size[1]))
            for band, echo in (("VV", ground * looks[0]), ("VH", ground * looks[1] / 5)):
                data[band] = moved_down(echo, self.lies_off(scene.datetime[:10]), beyond)
        return data

    def search(self, aoi, start, end, collection=None, **asked):
        radar = collection == "sentinel-1-rtc"
        if radar and self.radar_down:
            raise ConnectionError("the radar archive did not answer")
        self.orbits = (110,) if radar else (None,)
        return super().search(aoi, start, end, collection, **asked)


@pytest.fixture
def building_site(site, monkeypatch):
    con, _, pipeline = site
    sky = BothEyes()
    monkeypatch.setattr(pipeline.adapters, "first_healthy", lambda prefs, sensor=None: sky)
    monkeypatch.setattr(pipeline.adapters, "get_adapter", lambda name: sky)
    p = _project(con)
    con.execute("UPDATE project SET recipe_id='construction_optical', s1_relative_orbit=110,"
                " params_json=?", (json.dumps(pipeline.RECIPES["construction_optical"]
                                              ["defaults"]),))
    con.execute("DELETE FROM project_methodology")
    _drawn_to_fit(con, sky)
    return con, sky, p


class TwoOrbits(BothEyes):
    """The radar passes on two orbits. From each of them some houses shine that the other one
    hardly sees."""

    def load(self, scene, aoi, bands, resolution, target_crs, buffer_px):
        data = super().load(scene, aoi, bands, resolution, target_crs, buffer_px)
        if "VV" in bands:
            size = data["VV"].shape
            blocks = np.random.default_rng(scene.relative_orbit).normal(
                0, 0.3, [n // 6 + 1 for n in size])
            shine = 10 ** np.kron(blocks, np.ones((6, 6)))[:size[0], :size[1]]
            data |= {b: (data[b] * shine).astype("float32") for b in ("VV", "VH")}
        return data

    def search(self, aoi, start, end, collection=None, **asked):
        self.orbits = (110, 37) if collection == "sentinel-1-rtc" else (None,)
        return Sky.search(self, aoi, start, end, collection, **asked)


def test_a_photograph_goes_with_radar_from_the_orbit_that_was_learned_from(
        building_site, client, monkeypatch):
    """Somebody chose another orbit and had past images scored again later. Those from before
    were judged by what had been learned from the old orbit, beside radar images from the new
    one, and more than two hectares had been built where nothing had."""
    con, _, p = building_site
    sky = TwoOrbits()
    _drawn_to_fit(con, sky)
    monkeypatch.setattr(pipeline.adapters, "first_healthy", lambda prefs, sensor=None: sky)
    monkeypatch.setattr(pipeline.adapters, "get_adapter", lambda name: sky)
    night(con, p)

    def seen():
        return [(s["aux"]["radar_scene"]["relative_orbit"], s["changed_area_m2"]) for s in (
            json.loads(r["summary_json"]) for r in con.execute(
                f"SELECT * FROM run WHERE status='ok' AND {db.live_run()}"))]
    before = seen()
    assert before and set(before) == {(110, 0)}
    url = f"/api/v1/projects/{p['uuid']}"
    assert client.patch(url, json={"s1_relative_orbit": 37}).status_code == 200
    _drain(con, 400)
    client.patch(f"{url}/methodologies/{db.methodology(con, p['id'])['id']}",
                 json={"rescore": True})
    _drain(con, 400)
    assert {r["kind"] for r in con.execute("SELECT kind FROM run")} == {"forward", "reanalysis"}
    assert seen() == before


def _streams(con):
    return [json.loads(r["summary_json"])["aux"]["streams"] for r in runs(con, status="ok")]


def test_building_work_is_watched_without_radar_and_with_it_once_that_is_back(building_site):
    """The archive was down for the hour in which the site learned. That was called an
    outage of the site, though it was being watched, and it stayed without radar for good."""
    from snitch import status
    con, sky, p = building_site
    sky.radar_down = True
    night(con, p)
    assert _streams(con) and all(s == ["optical"] for s in _streams(con))
    wrong, now = problems(con), status.overview(con)["sites"][0]
    assert wrong.keys() == {"RADAR_MISSING"} and "did not answer" in \
        wrong["RADAR_MISSING"]["message"]
    assert now["state"]["level"] == "watching"

    sky.radar_down = False
    con.execute("DELETE FROM run")
    night(con, p)
    assert problems(con).keys() == {"RADAR_MISSING"}, "not again every night"
    con.execute("DELETE FROM run")
    con.execute("UPDATE project_methodology SET baseline_attempted_at=?",
                (ago(8).isoformat(),))
    night(con, p)
    con.execute("DELETE FROM run")
    night(con, p)
    assert all(s == ["optical", "radar"] for s in _streams(con))
    assert not problems(con)


def test_one_missing_radar_image_is_noted_until_the_next_one_comes(building_site):
    con, sky, p = building_site
    night(con, p)
    assert not problems(con)
    con.execute("DELETE FROM run")
    sky.radar_down = True
    night(con, p)
    assert "judged by the photograph alone" in problems(con)["RADAR_MISSING"]["message"]
    con.execute("DELETE FROM run")
    sky.radar_down = False
    night(con, p)
    assert not problems(con)


def test_a_radar_image_goes_where_those_learned_from_lie(building_site, monkeypatch):
    con, sky, p = building_site
    night(con, p)
    learned = baseline.load(con, con.execute(
        "SELECT baseline_artifact_id a FROM project_methodology").fetchone()["a"])
    known = np.isfinite(learned["coef"]["RADAR_VV"][0])
    assert known[80:120, 80:120].all() and known.sum() == 1600, "what is around is not learned"
    con.execute("DELETE FROM run")
    seen, pair = {}, pipeline._pair_radar

    def paired(con, project, recipe, look, base):
        found = pair(con, project, recipe, look, base)
        seen.setdefault(look.scene.scene_id, []).append(look.data["VV"][80:120, 80:120])
        return found
    monkeypatch.setattr(pipeline, "_pair_radar", paired)
    night(con, p)
    con.execute("DELETE FROM run")
    sky.lies_off = lambda day: 4
    night(con, p)
    assert seen and all(np.abs(np.log(there / back)).mean() < 0.03
                        for there, back in seen.values()), "to the same place"
    for r in runs(con, status="ok"):
        s = json.loads(r["summary_json"])
        assert s["aux"]["radar_scene"]["coregistration"]["shift_yx_px"] == pytest.approx(
            [-4, 0], abs=0.05)
        assert any("its radar image about 40 m beside" in n for n in s["notes"])


def test_a_photograph_is_not_paired_with_a_radar_image_of_other_ground(building_site):
    con, sky, p = building_site
    night(con, p)
    con.execute("DELETE FROM run")
    day = str(ago(3).date())
    sky.lies_off = lambda taken: 90 * (taken == day)
    night(con, p)
    judged = {r["sensed_at"][:10]: json.loads(r["summary_json"])["aux"]
              for r in runs(con, status="ok")}
    assert len(judged) > 1 and judged[day]["streams"] == ["optical"]
    assert all(aux["streams"] == ["optical", "radar"] for at, aux in judged.items() if at != day)
    assert not problems(con)


def test_an_orbit_without_radar_images_is_said_to_have_none(building_site):
    """"Only 0 radar images were found", and a hint to check the internet connection."""
    con, sky, p = building_site
    con.execute("UPDATE project SET s1_relative_orbit=37")
    night(con, p)
    said = problems(con)["RADAR_MISSING"]
    assert "there are no radar images of this site from its orbit" in said["message"]
    assert "another orbit" in json.loads(said["detail_json"])["remedy"]


def test_looking_back_too_far_is_no_problem_of_the_site(site):
    """There is nothing from before 2017. A site that was being watched said for ever that
    it had too few images to learn from, and sent that out."""
    from snitch import status
    con, _, pipeline = site
    p = _project(con)
    night(con, p)
    db.enqueue(con, "backtest", {"project_id": p["id"], "years": 4}, p["id"])
    _drain(con, 50)
    job = con.execute("SELECT * FROM job WHERE kind='backtest'").fetchone()
    assert job["status"] == "done" and "Found 0 clear images" in job["progress_note"]
    assert not problems(con)
    assert status.overview(con)["sites"][0]["state"]["level"] == "watching"


def test_a_site_that_learned_from_few_images_is_being_watched_all_the_same(site):
    from snitch import status
    con, sky, _ = site
    sky.shown = lambda day: day[8] in "01" or day > str(ago(60).date())
    kept = [d for d in sky.passes() if sky.shown(str(d.date()))]
    sky.passes = lambda: kept[-25:]
    p = _project(con)
    night(con, p)
    said = problems(con)["BASELINE_TOO_SHORT"]
    assert said["severity"] == "warning" and "Its scores are less certain" in said["message"]
    assert status.overview(con)["sites"][0]["state"]["level"] == "watching"


def test_silence_from_the_satellite_is_reported(site):
    con, sky, _ = site
    p = _project(con)
    night(con, p)
    con.execute("DELETE FROM run")
    con.execute("DELETE FROM observation WHERE sensed_at>?", (ago(60).isoformat(),))
    con.execute("UPDATE project SET created_at=?", (ago(700).isoformat(),))
    sky.shown = lambda day: day < str(ago(60).date())
    night(con, p)
    found = problems(con)
    assert "NO_ACQUISITION" in found
    assert "a change now would go unnoticed" in found["ACQUISITION_OVERDUE"]["message"]
    sky.shown = lambda day: True
    night(con, p)
    assert not problems(con), "and so is its return"


# --- when something changes ---------------------------------------------------

def test_a_change_is_one_event_however_many_images_show_it(site):
    con, sky, _ = site
    p = _project(con, consecutive_confirmations=2)
    sky.changed = str(ago(22).date())
    night(con, p)
    events = con.execute("SELECT * FROM incident").fetchall()
    assert len(events) == 1
    reasons = [r["reason"] for r in con.execute("SELECT reason FROM alert ORDER BY sensed_at")]
    assert reasons == ["opened", "confirmed"]
    quiet = [json.loads(r["summary_json"])["no_alert_reason"] for r in runs(con)]
    assert quiet[0] in ("below_threshold", "below_mmu") and quiet[1:] == [None, None]


def test_the_before_picture_shows_the_site_before_it_changed(site, monkeypatch):
    con, sky, pipeline = site
    seen = []
    real = pipeline.chips.render
    monkeypatch.setattr(pipeline.chips, "render", lambda *a, **k: (
        seen.append((k["before_date"], k["after_date"])), real(*a, **k))[1])
    p = _project(con, consecutive_confirmations=2)
    changed = str(ago(22).date())
    sky.changed = changed
    night(con, p)
    assert len(seen) == 2
    assert all(before < changed <= after for before, after in seen), seen


def test_an_image_that_was_compared_with_nothing_is_not_the_one_from_before(records,
                                                                             monkeypatch):
    """It may show the change already: nobody could tell on that day."""
    s = records.site(recipe="site_activity_radar")
    for day, pixels in (("2025-04-01", 9), ("2025-05-01", 0), ("2025-05-12", 0)):
        records.run(s, day, valid_pixels=pixels)
    records.con.execute("UPDATE observation SET collection='sentinel-1-rtc', relative_orbit=7")
    monkeypatch.setattr(pipeline, "_on_record", lambda project, item, adapter: (None, None))
    monkeypatch.setattr(pipeline, "_load", lambda *a: {"VV": np.zeros((4, 4))})
    here = SimpleNamespace(data={"VV": np.zeros((4, 4))}, scene=SimpleNamespace(relative_orbit=7))
    _, day = pipeline._before_frame(
        records.con, s, RECIPES["site_activity_radar"], ["VV"], s["mid"],
        {"meta": {"observation_ids": []}}, "2025-06-01", here, [])
    assert day == "2025-04-01"


def test_an_image_only_another_method_could_read_is_not_the_one_from_before(site,
                                                                              monkeypatch):
    """The archive did not answer when it was this method's turn. The next image shows the
    change, and so did the one in between: next to it nobody would see a difference."""
    from snitch import status
    con, sky, pipeline = site
    p = _project(con)
    this = method(con, p)["id"]
    con.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,params_json,"
        "status,created_at,updated_at) SELECT id,'burn_severity_optical','1.0','{}','active',"
        "created_at,created_at FROM project WHERE id=?", (p["id"],))
    began = str(sky.passes()[-2].date())
    sky.changed, real, down = began, pipeline._read, True

    def read(project, recipe, adapter, scene):
        if down and recipe["id"] == p["recipe_id"] and scene.datetime[:10] == began:
            raise OSError("the archive did not answer")
        return real(project, recipe, adapter, scene)
    monkeypatch.setattr(pipeline, "_read", read)
    # Without a channel a message waits for one, and these nights skip every pause.
    monkeypatch.setitem(worker.HANDLERS, "notify", lambda *a: None)
    sky.shown = lambda day: day <= began
    next_night(con, p)
    sky.shown = lambda day: True
    next_night(con, p)
    assert con.execute("SELECT 1 FROM observation WHERE status='usable' AND sensed_at LIKE ?",
                       (began + "%",)).fetchone(), "the other method has seen it"

    def event():
        return next(e for e in status.events(con)["items"] if e["method"]["id"] == this)
    assert event()["opened_at"][:10] > began
    assert event()["pictures"]["before"]["taken"] < began
    down = False
    for _ in range(4):
        next_night(con, p)
    assert event()["opened_at"][:10] == began
    assert event()["pictures"]["before"]["taken"] < began


def test_an_event_says_between_which_images_it_happened(site):
    """An image with a cloud over that very ground narrows nothing down, and ground that
    looked changed at the first clear look may have been so for years."""
    from snitch import artifacts, status
    con, sky, pipeline = site
    p = _project(con)
    sky.changed = str(ago(12).date())
    night(con, p)
    event = con.execute("SELECT id, opened_at FROM incident").fetchone()
    pipeline.backtest(con, None, {"project_id": p["id"], "years": 1})
    before = con.execute(f"SELECT * FROM run WHERE {db.live_run()} AND sensed_at<?"
                         " ORDER BY sensed_at DESC", (event["opened_at"],)).fetchall()
    assert len(before) > 30 and {r["status"] for r in before} == {"ok"}

    def answer():
        found = status.event(con, event["id"])["happened"]
        return (found["after"] or {}).get("run"), found["by"]["run"]

    def shows(run, score, on=slice(None), hidden=()):
        scores = np.zeros(SHAPE, "float32")
        scores[on] = score
        for rows in hidden:
            scores[rows] = np.nan
        raster = artifacts.put_cog(con, scores, "EPSG:32631", TRANSFORM,
                                   {"run": run["uuid"], "score": f"{score} {on} {hidden}"})
        con.execute("UPDATE run SET score_raster_id=? WHERE id=?", (raster, run["id"]))
    newest, second, third = (r["uuid"] for r in before[:3])
    assert answer() == (newest, None)
    was = before[0]["detector_version"]
    for version, asked in (("0.9", second), (f"{was.split('.')[0]}.99", newest), (was, newest)):
        con.execute("UPDATE run SET detector_version=? WHERE id=?", (version, before[0]["id"]))
        assert answer() == (asked, None), "scores of another first number mean something else"
    shows(before[0], np.nan)
    assert answer() == (second, None), "nobody could see the ground on the first"
    shows(before[0], 50.0, slice(None, None, 3))
    assert answer() == (second, None), "a third of the ground: it had begun"
    shows(before[0], 50.0, slice(None, None, 6), hidden=(slice(1, None, 6), slice(2, None, 6)))
    assert answer() == (second, None), "a quarter of what could be seen, not a sixth of it all"
    shows(before[0], 0.0)
    con.execute("UPDATE run SET summary_json=json_set(summary_json,'$.valid_pixels',0)"
                " WHERE id=?", (before[0]["id"],))
    assert answer() == (second, None), "it was compared with nothing, so 0 says nothing"
    # Looked back at later: it had been there, and nobody was told.
    shows(before[1], 50.0)
    assert answer() == (third, second)
    for r in before[2:]:
        shows(r, 50.0)
    assert answer() == (None, before[-1]["uuid"]), "every image shows it"
    shows(before[-1], 51.0)
    os.remove(artifacts.local_path(con, con.execute(
        "SELECT score_raster_id FROM run WHERE id=?", (before[-1]["id"],)).fetchone()[0]))
    assert answer() == (None, before[-2]["uuid"]), "a file that is gone says nothing"


def test_the_pictures_of_an_alert_say_when_they_were_taken(site):
    from snitch import status
    con, sky, _ = site
    p = _project(con)
    changed = sky.changed = str(ago(12).date())
    night(con, p)
    e = status.events(con)["items"][0]
    shown = e["pictures"]
    assert shown["before"]["taken"] < changed <= shown["after"]["taken"]
    assert shown["outlined"]["taken"] == shown["after"]["taken"] == e["sensed_at"][:10]
    assert shown["before"]["size"] == shown["after"]["size"]
    con.execute("UPDATE artifact SET meta_json='{}'")
    old = status.events(con)["items"][0]["pictures"]["before"]
    assert old["id"] and old["taken"] is None, "from before this was written down"


def test_a_flood_is_shown_next_to_the_dry_ground_too(site, monkeypatch):
    """The flood method averages over 50 m, and an image may have to be put in its place, so they
    are read with a margin around the site. The picture from before was read without one, did not
    fit, and was left out without a word: no flood alert ever showed what the place looks like dry.
    By the end of the night there are photographs of it as well, for those who cannot read a radar
    picture."""
    from snitch import status
    from test_photographs import Archive
    con, sky, _ = site
    archive = Archive()
    margins, p = _by_a_river(con, sky, monkeypatch, archive, np.s_[CLEAR, CLEAR], 10.0)
    changed = sky.changed = str(ago(12).date())
    night(con, p)
    e = status.events(con)["items"][0]
    assert len(set(margins)) == 1, "every image of a site is read the same way"
    assert 2 * margins[0] + min(SHAPE) >= registration.WIDE_PX, "and with enough ground"
    assert e["pictures"]["before"]["taken"] < changed <= e["pictures"]["after"]["taken"]
    assert e["photographs"]["before"]["taken"] < changed <= e["photographs"]["after"]["taken"]
    assert len({str(shown[side]["size"]) for shown in (e["pictures"], e["photographs"])
                for side in ("before", "after")}) == 1, "the same piece of ground"


def test_a_flood_that_fills_the_site_is_reported(site, monkeypatch):
    """Where everything that can be under water is, all that the method watches darkens at once,
    as it does in a frost. The land around it, which stayed dry, says that this was no frost."""
    from snitch import status
    con, sky, _ = site
    _, p = _by_a_river(con, sky, monkeypatch, sky, np.s_[:, :], 3.5)
    sky.changed = str(ago(12).date())
    night(con, p)
    event, = status.events(con)["items"]
    # All of it but the edge, which is averaged with the dry ground outside.
    assert event["area_m2"] > 0.95 * 340 * 340
    assert "DETECTOR_ASSUMPTION" not in {c["code"] for c in event["caveats"]}, "no frost"


def _by_a_river(con, sky, monkeypatch, photographs, flooded, times):
    """A small site that is watched for floods. When one comes, the echo of ``flooded`` ground is
    so many times weaker. Returns how much was read around the site, and the site."""
    from snitch.recipes import REGISTRY
    margins, plain, recipe = [], sky.load, REGISTRY["flood_radar"]

    def load(scene, aoi, bands, resolution=None, target_crs=None, buffer_px=0):
        margins.append(buffer_px)
        data = _with_surroundings(plain(scene, aoi, bands), buffer_px)
        if sky.changed and scene.datetime[:10] >= sky.changed:
            for b in ("VV", "VH"):
                data[b][buffer_px:, buffer_px:][:SHAPE[0], :SHAPE[1]][flooded] /= times
        return data
    sky.load, sky.orbits = load, (110,)
    monkeypatch.setattr(adapters, "first_healthy",
                        lambda prefs, sensor=None: photographs if sensor == "S2" else sky)
    p = _project(con)
    _drawn_to_fit(con, sky)
    for layer in ("slope_deg", "hand_m"):
        monkeypatch.setattr(dem, layer, lambda crs, transform, shape, *more: np.zeros(shape))
    con.execute("UPDATE project SET recipe_id=?, s1_relative_orbit=110,"
                " s1_pass_direction='DESCENDING', params_json=?",
                (recipe["id"], json.dumps(recipe["defaults"])))
    return margins, con.execute("SELECT * FROM project WHERE id=?", (p["id"],)).fetchone()


def test_a_crash_after_storing_the_result_does_not_store_it_twice(site):
    con, sky, pipeline = site
    p = _project(con)
    sky.changed = str(ago(12).date())
    night(con, p)
    before = (len(runs(con)), con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"])
    for j in con.execute("SELECT payload_json FROM job WHERE kind='run'").fetchall():
        assert "skipped" in pipeline.run_scene(con, None, json.loads(j["payload_json"]))
    assert before == (len(runs(con)),
                      con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"])


def test_a_result_and_its_alert_are_stored_together_or_not_at_all(site, monkeypatch):
    con, sky, pipeline = site
    p = _project(con)
    sky.changed = str(ago(12).date())
    real = alerting.commit
    monkeypatch.setattr(alerting, "commit", lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("disk full")))
    night(con, p)
    assert not runs(con, status="ok"), "a scored date nobody was told about is a lost alert"
    monkeypatch.setattr(alerting, "commit", real)
    con.execute("UPDATE job SET available_at=?", (db.now(),))
    _drain(con)
    assert con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"] >= 1


# --- rehearsals and second opinions ---------------------------------------------

def test_a_rehearsal_alerts_nobody_and_hides_nothing_from_monitoring(site):
    con, sky, pipeline = site
    p = _project(con)
    sky.changed = str(ago(200).date())
    pipeline.backtest(con, None, {"project_id": p["id"], "years": 1})
    past = runs(con, "backtest", status="ok")
    assert len(past) in (36, 37)
    assert con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"] == 0
    assert con.execute("SELECT COUNT(*) n FROM incident").fetchone()["n"] == 0
    # The clearing is new once. Every later date still shows it, and says so.
    new = [r for r in past if json.loads(r["summary_json"])["new_area_m2"]]
    assert len(new) == 1
    m = method(con, p)
    assert m["backtest_baseline_id"] and not m["baseline_artifact_id"], \
        "monitoring must not compare with a baseline from before the rehearsal"
    night(con, p)
    assert len(runs(con, "forward", status="ok")) == 3


def test_a_rehearsal_leaves_a_running_monitor_running(site):
    con, sky, pipeline = site
    p = _project(con)
    pipeline.backtest(con, None, {"project_id": p["id"], "years": 1})
    assert con.execute("SELECT status FROM project").fetchone()["status"] == "active"


def test_an_interrupted_rehearsal_carries_on_where_it_stopped(site):
    con, sky, pipeline = site
    p = _project(con)

    def stop(scene):
        if len(runs(con, "backtest")) >= 10:
            raise worker.StopWorker("SIGTERM")
    real = pipeline._read
    pipeline._read = lambda *a: (stop(a[-1]), real(*a))[1]
    try:
        db.enqueue(con, "backtest", {"project_id": p["id"], "years": 1}, p["id"])
        with pytest.raises(worker.StopWorker):
            _drain(con)
    finally:
        pipeline._read = real
    job = con.execute("SELECT * FROM job WHERE kind='backtest'").fetchone()
    assert (job["status"], job["attempts"]) == ("queued", 0)
    done = len(runs(con, "backtest"))
    assert done >= 10
    fits = con.execute("SELECT backtest_baseline_id FROM project_methodology").fetchone()[0]
    sky.loads.clear()
    _drain(con)
    everything = runs(con, "backtest")
    assert len({r["scene_id"] for r in everything}) == len(everything) in (36, 37)
    assert len(sky.loads) == len(everything) - done, "nothing is read twice"
    assert fits == method(con, p)["backtest_baseline_id"]


def test_tonights_images_do_not_wait_for_another_sites_rehearsal(site):
    con, sky, pipeline = site
    studied, watched = _project(con), _project(con)
    night(con, watched)
    con.execute("DELETE FROM run")
    con.execute("DELETE FROM job")
    asked = []

    def arrive(scene):
        if not asked:
            asked.append(db.enqueue(con, "poll", {"project_id": watched["id"]},
                                    watched["id"]))
    real = pipeline._read
    pipeline._read = lambda *a: (arrive(a[-1]), real(*a))[1]
    try:
        pipeline.backtest(con, None, {"project_id": studied["id"], "years": 1})
    finally:
        pipeline._read = real
    assert con.execute("SELECT status FROM job WHERE id=?", (asked[0],)).fetchone()[0] == "done"
    assert len(runs(con, "forward", project_id=watched["id"])) == 3


def test_nor_for_the_rehearsal_of_their_own_site(site):
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)
    last = runs(con)[-1]
    con.execute("DELETE FROM run WHERE id=?", (last["id"],))

    def meanwhile(scene):
        if len(runs(con, "backtest")) == 5:
            scheduler.check_now(con, p["id"])
    sky.on_load = meanwhile
    db.enqueue(con, "backtest", {"project_id": p["id"], "years": 1}, p["id"])
    _drain(con)
    new, = con.execute("SELECT * FROM run WHERE kind='forward' AND id>?", (last["id"],))
    assert new["scene_id"] == last["scene_id"]
    assert 5 <= len([r for r in runs(con, "backtest") if r["id"] < new["id"]]) <= 7
    past = {r["scene_id"] for r in runs(con, "backtest")}
    assert len(past) > 30 and new["scene_id"] not in past, "monitoring has judged that one"


def test_what_scores_the_past_again_is_not_disturbed_by_new_images(site):
    """It builds the events of the site anew. A new image would add to one that is about to go."""
    con, sky, pipeline = site
    p = _project(con)
    sky.changed = str(ago(22).date())
    night(con, p)
    last = runs(con)[-1]
    con.execute("DELETE FROM sighting WHERE run_id=?", (last["id"],))
    con.execute("DELETE FROM notification")
    con.execute("DELETE FROM alert WHERE run_id=?", (last["id"],))
    con.execute("DELETE FROM run WHERE id=?", (last["id"],))
    sky.on_load = lambda scene: scheduler.check_now(con, p["id"])
    _again(con, p)
    order = [r["kind"] for r in con.execute("SELECT kind FROM run WHERE id>? ORDER BY id",
                                            (runs(con)[0]["id"],))]
    assert order[-3:] == ["reanalysis", "reanalysis", "forward"]
    assert [r["state"] for r in con.execute("SELECT state FROM incident ORDER BY id")] == [
        "superseded", "open"]


def _save(con, project, **params):
    for name, value in params.items():
        con.execute("UPDATE project_methodology SET params_json=json_set(params_json, ?, ?)"
                    " WHERE project_id=?", (f"$.{name}", value, project["id"]))


def _again(con, project, **params):
    """Save new settings and have the past scored again with them."""
    _save(con, project, **params)
    db.enqueue(con, "reanalyse", {"project_id": project["id"]}, project["id"])
    _drain(con)


def _used(con, name):
    """The setting each date that counts was scored with."""
    return [json.loads(r["params_json"])[name] for r in con.execute(
        f"SELECT params_json FROM run WHERE status='ok' AND {db.live_run()}"
        " ORDER BY sensed_at")]


def test_a_pass_over_the_past_keeps_to_one_set_of_settings(site):
    """Somebody saves another threshold while it runs. That is for the images to come, or
    for the next pass, and must not leave one half of the past judged differently."""
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)
    sky.on_load = lambda scene: _save(con, p, threshold=4.0)
    _again(con, p, threshold=2.0)
    assert _used(con, "threshold") == [2.0] * 3
    assert json.loads(method(con, p)["params_json"])["threshold"] == 4.0


def test_a_pass_asked_for_while_another_one_runs_does_everything_again(site):
    """It used to take what the first one still wrote for its own work."""
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)

    def meanwhile(scene):
        sky.on_load = lambda scene: None
        _save(con, p, threshold=4.0)
        db.enqueue(con, "reanalyse", {"project_id": p["id"]}, p["id"])
    sky.on_load = meanwhile
    _again(con, p, threshold=2.0)
    assert _used(con, "threshold") == [4.0] * 3


def test_a_pass_that_was_cut_short_goes_on_where_it_stopped(site):
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)

    def stop(scene):
        if len(sky.loads) == 2:
            raise worker.StopWorker()
    sky.loads.clear()
    sky.on_load = stop
    with pytest.raises(worker.StopWorker):
        _again(con, p, threshold=2.0)
    sky.on_load = lambda scene: None
    _drain(con)
    assert _used(con, "threshold") == [2.0] * 3 and len(sky.loads) == 4


def test_learning_does_not_take_back_what_was_saved_meanwhile(site):
    con, sky, pipeline = site
    p = _project(con)

    def meanwhile(scene):
        sky.on_load = lambda scene: None
        _save(con, p, threshold=4.0, harmonics=1)
    sky.on_load = meanwhile
    night(con, p)
    params = json.loads(method(con, p)["params_json"])
    assert params["threshold"] == 4.0 and params["harmonics"] == 1 and params["_stretch"]
    # The images were first compared with what had been learned the old way, and it says so
    # on record. Then it learned again.
    first = con.execute("SELECT params_json FROM run WHERE kind='forward'").fetchone()
    assert json.loads(first["params_json"])["harmonics"] == 2
    assert _used(con, "harmonics") == [1] * 3
    m = method(con, p)
    assert baseline.meta(con, m["baseline_artifact_id"])["settings"] == {"harmonics": 1}


@pytest.mark.parametrize("alerts, restarted", [(1, False), (2, False), (2, True)])
def test_a_verdict_given_while_the_past_is_scored_again_is_not_lost(site, monkeypatch, alerts,
                                                                    restarted):
    con, sky, pipeline = site
    p = _project(con, consecutive_confirmations=alerts)
    sky.changed = str(ago(22).date())
    night(con, p)
    told = [r["uuid"] for r in con.execute("SELECT uuid FROM alert ORDER BY id")]
    assert len(told) == alerts

    def meanwhile(scene):
        if con.execute("SELECT COUNT(*) FROM incident").fetchone()[0] == 2:
            alerting.decide(con, told[-1:], "false", "Planned felling")     # too late to inherit
            sky.on_load = lambda scene: None
            if restarted:
                raise worker.StopWorker("SIGTERM")
    sky.on_load = meanwhile
    if restarted:
        with pytest.raises(worker.StopWorker):
            _again(con, p)
        later = (datetime.now(timezone.utc) + timedelta(seconds=9)).isoformat(timespec="seconds")
        monkeypatch.setattr(db, "now", lambda: later)
        _drain(con)
    else:
        _again(con, p)
    assert [tuple(r) for r in con.execute(
        "SELECT state, user_status, user_note FROM incident ORDER BY id")] == [
            ("superseded", "false", "Planned felling"), ("open", "false", "Planned felling")]
    assert {r["user_status"] for r in con.execute("SELECT * FROM alert")} == {"false"}


def test_a_pass_queued_by_an_earlier_version_brings_its_settings(site):
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)
    db.enqueue(con, "reanalyse", {"project_id": p["id"], "params": {"threshold": 4.5}}, p["id"])
    _drain(con)
    assert _used(con, "threshold") == [4.5] * 3
    assert json.loads(method(con, p)["params_json"])["threshold"] == 4.5


def test_rescoring_replaces_results_instead_of_adding_to_them(site):
    con, sky, pipeline = site
    p = _project(con)
    sky.changed = str(ago(22).date())
    pipeline.backtest(con, None, {"project_id": p["id"], "years": 1})
    night(con, p)
    live = f"SELECT * FROM run WHERE status IN ('ok','skipped') AND {db.live_run()}"
    before = con.execute(live).fetchall()
    scenes = {r["scene_id"] for r in before}
    assert len(before) == len(scenes)
    ever = len(con.execute("SELECT 1 FROM run").fetchall())
    db.enqueue(con, "reanalyse", {"project_id": p["id"], "params": {"threshold": 4.0}}, p["id"])
    _drain(con)
    after = con.execute(live).fetchall()
    assert {r["scene_id"] for r in after} == scenes and len(after) == len(scenes)
    assert {r["kind"] for r in after} == {"backtest", "reanalysis"}
    assert all(json.loads(r["params_json"])["threshold"] == 4.0 for r in after)
    assert all(r["supersedes_run_id"] for r in after)
    # nothing was overwritten, and the event is still one event
    assert len(con.execute("SELECT 1 FROM run").fetchall()) == ever + len(scenes)
    states = [r["state"] for r in con.execute("SELECT state FROM incident ORDER BY id")]
    assert states == ["superseded", "open"]


def test_a_stricter_threshold_takes_back_events_it_would_not_have_raised(site):
    con, sky, pipeline = site
    p = _project(con)
    sky.changed = str(ago(22).date())
    night(con, p)
    assert con.execute("SELECT state FROM incident").fetchone()["state"] == "open"
    _again(con, p, threshold=9999.0)
    assert [r["state"] for r in con.execute("SELECT state FROM incident")] == ["superseded"]
    assert not con.execute(f"SELECT 1 FROM alert WHERE {db.live_alert()}").fetchall()


def test_a_setting_that_shapes_the_baseline_makes_it_learn_again(site):
    con, sky, pipeline = site
    p = _project(con)
    night(con, p)
    first = method(con, p)["baseline_artifact_id"]
    _again(con, p, threshold=3.5)
    assert method(con, p)["baseline_artifact_id"] == first
    _again(con, p, harmonics=1)
    m = method(con, p)
    assert m["baseline_artifact_id"] != first
    used = {json.loads(r["summary_json"])["baseline_artifact_id"]
            for r in con.execute(f"SELECT summary_json FROM run WHERE {db.live_run()}")}
    assert used == {m["baseline_artifact_id"]}


def test_past_dates_keep_the_baseline_they_were_compared_with(site):
    con, sky, pipeline = site
    p = _project(con)
    pipeline.backtest(con, None, {"project_id": p["id"], "years": 1})
    night(con, p)
    m = method(con, p)
    _again(con, p, threshold=3.5)
    for kind, expected in (("backtest", m["backtest_baseline_id"]),
                           ("reanalysis", m["baseline_artifact_id"])):
        live = con.execute(f"SELECT summary_json FROM run WHERE kind=? AND {db.live_run()}",
                           (kind,)).fetchall()
        assert live and {json.loads(r["summary_json"])["baseline_artifact_id"]
                         for r in live} == {expected}


# --- single steps -------------------------------------------------------------------

def test_an_image_is_only_moved_when_moving_it_helps(site):
    from scipy.ndimage import gaussian_filter, shift
    from snitch.detectors import REGISTRY
    _, _, pipeline = site
    rng = np.random.default_rng(0)
    ground = gaussian_filter(rng.normal(size=(64, 64)), 2) + 1

    class Det:
        @staticmethod
        def alignment_pair(data, base):
            return base, data["B04"]

    def look(target):
        return pipeline.Look(None, "fake", {"B04": target.astype("float32")}, {},
                             np.zeros((64, 64), bool), {}, 1.0)
    moved = look(shift(ground, (1.0, -1.0), order=1, mode="nearest"))
    found = pipeline._align(moved, Det, ground, {})
    assert found["applied"] and found["shift_yx_px"] == pytest.approx([-1, 1], abs=0.3)
    assert found["edge_pixels_invalidated"] and moved.valid_fraction < 1
    assert pipeline._align(look(ground), Det, ground, {}) is None

    # A real change drags the estimate along. The image itself is where it should be.
    changed = ground.copy()
    changed[10:40, 10:40] -= 3 * gaussian_filter(rng.random((30, 30)), 4)
    kept = look(changed)
    assert pipeline._align(kept, Det, ground, {}) is None
    assert np.array_equal(kept.data["B04"], changed.astype("float32"))
    assert "harmonic_residual" in REGISTRY


def test_a_gap_over_a_pixel_does_not_make_a_sequential_method_forget_it(site, monkeypatch):
    con, _, pipeline = site
    newest = np.full(SHAPE, 0.9, "float32")
    newest[:, :20] = np.nan
    older = np.full(SHAPE, 0.4, "float32")
    older[:10] = np.nan
    asked = []

    def nearby(*a, **k):
        for look in (("2025-01-06", None, newest), ("2025-01-01", None, older),
                     ("2024-12-01", None, np.full(SHAPE, np.nan, "float32"))):
            asked.append(look[0])
            yield look
    monkeypatch.setattr(pipeline, "_nearby_scores", nearby)
    wanted = np.ones(SHAPE, bool)
    got = pipeline._so_far(con, None, 1, "2025-01-18", TRANSFORM, wanted)
    p, days = got["_previous_probability"], got["_previous_days"]
    assert (p[20, 30], days[20, 30]) == (pytest.approx(0.9), 12)    # seen last time
    assert (p[20, 5], days[20, 5]) == (pytest.approx(0.4), 17)      # missing then, seen before
    assert np.isnan(p[0, 0])                                        # never seen
    # Ground that nobody watches is not a reason to go through years of images.
    del asked[:]
    wanted[:10, :20] = False
    pipeline._so_far(con, None, 1, "2025-01-18", TRANSFORM, wanted)
    assert asked == ["2025-01-06", "2025-01-01"]


def test_ground_that_had_already_changed_is_not_new(site):
    from snitch import alerting
    _, _, pipeline = site
    newest = np.zeros(SHAPE, "float32")
    newest[CLEAR, CLEAR] = np.nan                   # under cloud on the last date
    older = np.zeros(SHAPE, "float32")
    older[CLEAR, CLEAR] = 9.0
    newest[30:, ::4] = 9.0                          # a few bright pixels, not a change

    def look(day, score, side=None):
        return alerting.Look(day, alerting.strength(score, "higher_is_more_change"), level=3.0,
                             exit_at=2.0, smallest=20, side=side)
    standing = pipeline._standing([look("2025-01-06", newest), look("2025-01-01", older)],
                                  SHAPE, None)
    assert standing[CLEAR, CLEAR].all() and not standing[0, 0] and not standing[32:].any()
    # What another orbit did not show last time may well have stood there.
    blank = np.zeros(SHAPE, "float32")
    sides = [look("2025-01-07", blank, 64), look("2025-01-01", older, 137),
             look("2024-12-27", np.full(SHAPE, 9.0, "float32"), 64)]
    standing = pipeline._standing(sides, SHAPE, {64, 137})
    assert standing[CLEAR, CLEAR].all() and not standing[0, 0]


def test_reading_ahead_keeps_the_order_and_survives_a_bad_scene(site):
    import time
    _, _, pipeline = site

    def read(x):
        time.sleep(0.01 * (5 - x % 5))
        if x == 7:
            raise OSError("bad")
        return x * 10
    for readers in (1, 3):
        got = list(pipeline._ahead(range(12), read, readers))
        assert [x for x, _, _ in got] == list(range(12))
        assert [r for _, r, _ in got] == [None if x == 7 else x * 10 for x in range(12)]
        assert [e is not None for _, _, e in got] == [x == 7 for x in range(12)]


def test_one_overpass_under_two_names_is_one_look(site):
    """A look at the past may have read it from another source. It must not confirm what the
    same overpass shows now."""
    con, _, pipeline = site
    p = _project(con)
    night(con, p)
    last = datetime.fromisoformat(runs(con, status="ok")[-1]["sensed_at"].replace("Z", "+00:00"))
    det = pipeline.DETECTORS[runs(con)[-1]["detector_id"]]

    def looks(at, **k):
        return len(list(pipeline._nearby_scores(con, det, method(con, p)["id"], at.isoformat(),
                                                TRANSFORM, SHAPE, limit=40, **k)))
    before = looks(last)
    assert looks(last + timedelta(seconds=10)) == before
    assert looks(last + timedelta(days=1)) == before + 1
    assert looks(last - timedelta(seconds=10), later=True) == 0
    assert looks(last - timedelta(days=1), later=True) == 1
