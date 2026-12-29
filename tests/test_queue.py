"""P0: a job can be enqueued, leased, executed, completed — and retried cleanly."""
import json
import pytest

from snitch import db, worker
from test_alerting import Site


@pytest.fixture
def con(tmp_path):
    c = db.connect(str(tmp_path / "t.db"))
    yield c
    c.close()


def test_lease_is_exclusive(con):
    db.enqueue(con, "noop", {"x": 1})
    first = db.lease(con)
    assert first is not None and first["status"] == "leased"
    assert db.lease(con) is None            # no second worker gets the same job
    db.finish(con, first["id"])
    assert con.execute("SELECT status FROM job WHERE id=?",
                       (first["id"],)).fetchone()["status"] == "done"


def test_run_one_executes_handler(con):
    db.enqueue(con, "noop", {"hello": "world"})
    assert worker.run_one(con) is True
    assert worker.run_one(con) is False     # queue drained


def test_failure_retries_then_gives_up(con):
    @worker.handler("boom")
    def _boom(c, job, payload):
        raise RuntimeError("nope")

    jid = db.enqueue(con, "boom", {})
    for _ in range(3):
        # Rewind the backoff: this test is about the attempt lifecycle, not the wait.
        con.execute("UPDATE job SET available_at=? WHERE id=?", (db.now(), jid))
        assert worker.run_one(con) is True
    row = con.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone()
    assert row["status"] == "failed" and row["attempts"] == 3
    # a killed run leaves no partial alert, only a diagnostic
    assert con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"] == 0
    assert con.execute("SELECT code FROM diagnostic").fetchone()["code"] == "RUN_FAILED"
    assert con.execute("SELECT COUNT(*) n FROM diagnostic").fetchone()["n"] == 1


def test_failed_job_retries_with_backoff(con):
    @worker.handler("boom2")
    def _boom2(c, job, payload):
        raise RuntimeError("nope")

    jid = db.enqueue(con, "boom2", {})
    assert worker.run_one(con) is True
    row = con.execute("SELECT status, available_at FROM job WHERE id=?",
                      (jid,)).fetchone()
    assert row["status"] == "queued"
    assert row["available_at"] > db.now()   # first retry waits, not immediate


def test_load_handlers_explicitly_registers_backtest_even_after_cache(con):
    worker._load_handlers()
    expected = {"poll", "baseline", "run", "backtest", "reanalyse", "notify"}
    assert expected <= worker.HANDLERS.keys()
    worker.HANDLERS.pop("backtest")
    worker._load_handlers()
    assert worker.HANDLERS["backtest"].__name__ == "backtest"


def test_expired_lease_is_reclaimed(con):
    db.enqueue(con, "noop", {})
    db.lease(con, lease_seconds=-1)         # already expired
    assert db.lease(con) is not None and db.lease(con) is None


def test_a_site_has_one_job_running_at_a_time(con):
    """A date is judged by what the date before it showed. Two workers that score two dates of
    one site at once would each decide without the other."""
    here, there = Site(con).project, Site(con).project
    first, second, other = (db.enqueue(con, "noop", {}, p) for p in (here, here, there))
    assert [db.lease(con)["id"], db.lease(con)["id"]] == [first, other]
    assert db.lease(con) is None
    db.finish(con, first)
    assert db.lease(con)["id"] == second


def test_a_job_that_takes_its_worker_down_is_given_up(con):
    """Running out of memory leaves no exception that could be counted."""
    db.enqueue(con, "noop", {})
    for _ in range(3):
        assert db.reap(con) == 0 and db.lease(con, lease_seconds=-1)
    assert db.lease(con) is None and db.reap(con) == 1
    assert con.execute("SELECT status FROM job").fetchone()["status"] == "failed"
    assert con.execute("SELECT code FROM diagnostic").fetchone()["code"] == "RUN_FAILED"


def test_a_job_that_is_long_silent_keeps_its_lease(con, tmp_path, monkeypatch):
    """Or the next worker would do it a second time, alerts and all."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    db.enqueue(con, "noop", {})
    job = db.lease(con, lease_seconds=1)

    class Once:
        asked = 0

        def wait(self, _):
            self.asked += 1
            return self.asked > 1
    worker._keep_alive(job["id"], "noop", Once())
    renewed = con.execute("SELECT lease_expires_at FROM job").fetchone()[0]
    assert renewed > job["lease_expires_at"]


def test_one_method_that_works_does_not_hide_that_another_fails(con):
    @worker.handler("moody")
    def _moody(c, job, payload):
        if payload["methodology_id"] == 1:
            raise RuntimeError("not this one")
    for method in (1, 2):
        db.enqueue(con, "moody", {"methodology_id": method})
        con.execute("UPDATE job SET max_attempts=1")
        assert worker.run_one(con)
    said = con.execute("SELECT * FROM diagnostic WHERE resolved_at IS NULL").fetchone()
    assert "not this one" in said["message"]


def test_a_job_that_works_again_takes_its_complaint_back(con):
    works = []

    @worker.handler("moody")
    def _moody(c, job, payload):
        if not works:
            raise RuntimeError("not today")

    def attempt():
        con.execute("UPDATE job SET available_at=? WHERE status='queued'", (db.now(),))
        assert worker.run_one(con)
        return [r["code"] for r in con.execute(
            "SELECT code FROM diagnostic WHERE resolved_at IS NULL")]
    db.enqueue(con, "moody", {})
    assert [attempt(), attempt(), attempt()] == [[], [], ["RUN_FAILED"]]
    works.append(True)
    db.enqueue(con, "moody", {})
    assert attempt() == []


def test_what_was_asked_for_again_and_failed_again_is_said_again(con):
    """A look back that failed is no problem of the watch, so it can be dismissed. But that
    must not swallow the answer to the next attempt."""
    @worker.handler("backtest")
    def _fails(c, job, payload):
        raise RuntimeError("the archive is empty")
    try:
        for _ in range(2):
            db.enqueue(con, "backtest", {"methodology_id": 1})
            con.execute("UPDATE job SET max_attempts=1")
            assert worker.run_one(con)
            open_now = con.execute("SELECT severity, acknowledged FROM diagnostic WHERE"
                                   " resolved_at IS NULL").fetchall()
            assert [tuple(d) for d in open_now] == [("warning", 0)]
            con.execute("UPDATE diagnostic SET acknowledged=1")
    finally:
        worker._load_handlers()


@pytest.mark.parametrize("error, words", [
    (RuntimeError("The archive said no."), "failed: The archive said no."),
    (ValueError("This site is too large."), "failed: This site is too large."),
    (KeyError("B04"), "failed: KeyError: 'B04'")])
def test_a_failure_is_told_as_a_sentence(con, error, words):
    @worker.handler("moody")
    def _moody(c, job, payload):
        raise error
    db.enqueue(con, "moody", {})
    con.execute("UPDATE job SET max_attempts=1")
    assert worker.run_one(con)
    said = con.execute("SELECT message FROM diagnostic").fetchone()["message"]
    assert said.endswith(words) and "Error" not in said.replace("KeyError", "")


def test_progress_renews_a_leased_job(con):
    """A job that reports progress is still running: its lease must be pushed out,
    or the next worker reclaims and double-executes it."""
    db.enqueue(con, "noop", {})
    j = db.lease(con)
    con.execute("UPDATE job SET lease_expires_at=? WHERE id=?",
                (db.now(), j["id"]))          # lease about to expire
    db.progress(con, j, 1, 2, "halfway")
    row = con.execute("SELECT lease_expires_at, status FROM job WHERE id=?",
                      (j["id"],)).fetchone()
    assert row["lease_expires_at"] > db.now() and row["status"] == "leased"


def test_progress_never_renews_a_finished_job(con):
    db.enqueue(con, "noop", {})
    j = db.lease(con)
    db.finish(con, j["id"])
    db.progress(con, j, 2, 2)
    row = con.execute("SELECT status FROM job WHERE id=?", (j["id"],)).fetchone()
    assert row["status"] == "done"            # no resurrected lease


def test_a_problem_comes_with_a_remedy_and_is_as_bad_as_whoever_reports_it_says(con):
    """Raised to the worst its code can mean, "learned from few images" was an outage."""
    db.diagnostic(con, "BASELINE_TOO_SHORT", "warning", "Learned from 20 clear images.")
    row = con.execute("SELECT severity, detail_json FROM diagnostic").fetchone()
    assert row["severity"] == "warning"
    assert "tries again by itself" in json.loads(row["detail_json"])["remedy"]


def test_legacy_terrawatch_files_are_adopted(tmp_path, monkeypatch):
    """A data directory written before the rename must be taken over, not silently
    replaced with a fresh, empty database."""
    (tmp_path / "terrawatch.db").write_bytes(b"")
    (tmp_path / "terrawatch.db-wal").write_bytes(b"")
    monkeypatch.setattr(db, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "snitch.db"))
    db._adopt_legacy_files()
    assert (tmp_path / "snitch.db").exists()
    assert (tmp_path / "snitch.db-wal").exists()
    assert not (tmp_path / "terrawatch.db").exists()
    # never clobber a database that is already the new name
    (tmp_path / "terrawatch.db").write_bytes(b"")
    db._adopt_legacy_files()
    assert (tmp_path / "terrawatch.db").exists()


def test_scene_diagnostics_dedupe_until_acknowledged(con):
    """Backtests revisit the same scenes on every pass; one open record per
    (project, code, scene) keeps the panel readable without hiding new facts."""
    con.execute(
        "INSERT INTO project(id,uuid,name,aoi_geojson,aoi_area_km2,analysis_crs,"
        "recipe_id,recipe_version,params_json,adapter_preference,schedule_cron,"
        "status,created_at,updated_at) VALUES (1,'u','t','{}',1,'EPSG:32631','r','1',"
        "'{}','[]','* * * * *','draft','t','t')")
    for _ in range(2):
        db.diagnostic(con, "MASK_UNAVAILABLE", "warning", "same scene",
                      project_id=1, detail={"scene": "S1"})
    db.diagnostic(con, "MASK_UNAVAILABLE", "warning", "other scene",
                  project_id=1, detail={"scene": "S2"})
    db.diagnostic(con, "RUN_FAILED", "warning", "no scene key", project_id=1)
    assert con.execute("SELECT COUNT(*) n FROM diagnostic").fetchone()["n"] == 3
    con.execute("UPDATE diagnostic SET acknowledged=1 WHERE code='MASK_UNAVAILABLE'")
    db.diagnostic(con, "MASK_UNAVAILABLE", "warning", "after acknowledge",
                  project_id=1, detail={"scene": "S1"})
    assert con.execute("SELECT COUNT(*) n FROM diagnostic").fetchone()["n"] == 4
