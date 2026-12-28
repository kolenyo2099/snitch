"""From an alert to a person: channels, retries, and what happens when Snitch itself is the
problem."""
import json
import smtplib
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from snitch import config, db, notify, scheduler, watchdog, worker
from test_alerting import HERE, Site, con  # noqa: F401 - the fixture
import numpy as np

NOW = datetime.now(timezone.utc)


def at(**delta) -> str:
    return (NOW + timedelta(**delta)).isoformat(timespec="seconds")


@pytest.fixture
def channels(monkeypatch):
    """Two channels that record what they were given, and can be made to fail."""
    sent, broken = [], {}

    def make(name):
        def send(message, cfg):
            if name in broken:
                raise broken[name]
            sent.append((name, message))
        return send
    monkeypatch.setattr(notify, "CHANNELS", {n: make(n) for n in ("slack", "email")})
    monkeypatch.setattr(notify, "enabled", lambda: {"slack": {}, "email": {}})
    monkeypatch.setattr(notify, "RECIPES", {"r": {"display_name": "Vegetation loss"}})
    return sent, broken


def tell(con, site, **payload):  # noqa: F811
    job = con.execute("SELECT * FROM job WHERE id=?", (db.enqueue(
        con, "notify", {"incident_ids": [e["id"] for e in site.events()], **payload},
        site.project),)).fetchone()
    out = notify.deliver(con, job, json.loads(job["payload_json"]))
    db.finish(con, job["id"])
    return out


def waiting(con):  # noqa: F811
    return [(json.loads(j["payload_json"])["attempt"], j["available_at"]) for j in
            con.execute("SELECT * FROM job WHERE kind='notify' AND status='queued'")]


def open_problems(con):  # noqa: F811
    return {r["code"]: r["message"] for r in con.execute(
        "SELECT code, message FROM diagnostic WHERE resolved_at IS NULL")}


# --- one event, several channels ----------------------------------------------

def test_a_change_reaches_every_channel_once(con, channels):  # noqa: F811
    sent, _ = channels
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    assert tell(con, site)["sent"] == ["slack", "email"]
    assert tell(con, site)["sent"] == []
    assert [name for name, _ in sent] == ["slack", "email"]
    m = sent[0][1]
    assert m.title == "t: new change, 1.0 hectares"
    assert "Medium severity, confirmed. Image of 1 January 2025." in m.text
    assert "Method: Vegetation loss." in m.text and "Where: 5" in m.text
    alert = con.execute("SELECT uuid FROM alert").fetchone()["uuid"]
    assert m.url == f"http://localhost:8000/alerts/{alert}"
    rows = con.execute("SELECT channel, status, reason FROM notification ORDER BY id")
    assert [tuple(r) for r in rows] == [
        ("slack", "sent", "opened"), ("email", "sent", "opened"),
        ("slack", "skipped", "nothing new since the last message"),
        ("email", "skipped", "nothing new since the last message")]


def test_a_site_sends_one_message_about_everything_that_is_new(con, channels):  # noqa: F811
    sent, _ = channels
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    tell(con, site)
    sent.clear()
    site.see("2025-01-06", site.scene((HERE, 5.0), (np.s_[0:4, 56:60], 5.0),
                                      (np.s_[50:60, 0:20], 5.0)))
    assert len(site.events()) == 3
    assert tell(con, site)["sent"] == ["slack", "email"]
    assert [name for name, _ in sent] == ["slack", "email"]
    m = sent[0][1]
    assert m.title == "t: 2 changes. Largest: new change, 2.0 hectares"
    assert m.url.startswith("http://localhost:8000/projects/")
    assert m.text.startswith("1. New change, 2.0 hectares (Vegetation loss)\n")
    assert "\n\n2. New change, 1,600 m² (Vegetation loss)\n" in m.text
    alerts = [a["uuid"] for a in con.execute("SELECT uuid FROM alert ORDER BY id")][1:]
    assert all(f"/alerts/{uuid}" in m.text for uuid in alerts)
    assert {a["alert_uuid"] for a in m.data["alerts"]} == set(alerts)
    assert tell(con, site)["sent"] == [], "each of them has now been told"


def test_what_waits_to_be_sent_takes_later_news_along(con):  # noqa: F811
    site = Site(con)
    notify.queue(con, site.project, [1])
    notify.queue(con, site.project, [2, 1])
    notify.queue(con, site.project, [3], attempt=1, at="2999-01-01T00:00:00+00:00")
    jobs = [json.loads(j["payload_json"]) for j in
            con.execute("SELECT payload_json FROM job ORDER BY id")]
    assert jobs == [{"incident_ids": [1, 2], "attempt": 0},
                    {"incident_ids": [3], "attempt": 1}]


def test_a_channel_that_is_down_is_retried_and_the_other_is_not_repeated(con, channels):  # noqa: F811
    sent, broken = channels
    broken["slack"] = httpx.ConnectError("refused")
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    for attempt in range(3):
        tell(con, site, attempt=attempt)
    assert [name for name, _ in sent] == ["email"]
    assert [n for n, _ in waiting(con)] == [1, 2, 3]
    assert "by slack: refused" in open_problems(con)["NOTIFICATION_FAILED"]

    broken.clear()
    # By now there is more to say, and one message says it.
    site.see("2025-01-06", site.scene((np.s_[10:20, 10:40], 5.0)))
    assert tell(con, site, attempt=3)["sent"] == ["slack"]
    assert "grown" in sent[-1][1].title
    assert not open_problems(con)
    # Email heard about it a moment ago; the news of the growth waits out the cooldown.
    assert [n for n, _ in waiting(con)][-1] == 0


def test_giving_up_on_a_channel_is_not_silent(con, channels):  # noqa: F811
    _, broken = channels
    broken.update(slack=RuntimeError("gone"), email=RuntimeError("gone"))
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    tell(con, site, attempt=len(notify.RETRY_AFTER))
    assert not waiting(con)
    assert "NOTIFICATION_FAILED" in open_problems(con)


def test_without_any_channel_the_alert_says_nobody_was_told(con, monkeypatch):  # noqa: F811
    monkeypatch.setattr(notify, "enabled", dict)
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    tell(con, site)
    row = con.execute("SELECT * FROM notification").fetchone()
    assert (row["status"], row["reason"]) == ("skipped", "no notification channel is set up")


# --- the channels themselves ----------------------------------------------------

MESSAGE = notify.Message(id="abc", title='Site <A> & "B"', text="It changed.",
                         url="https://snitch.example/alerts/abc", data={"type": "alert"},
                         pictures={"overlay": b"\x89PNG"})


@pytest.fixture
def web(monkeypatch):
    """Capture outgoing requests at the socket's edge; answers with ``web.status``."""
    class Web:
        status, requests = 200, []
    Web.requests = []

    def answer(request):
        Web.requests.append(request)
        return httpx.Response(Web.status, request=request)
    client = httpx.Client(transport=httpx.MockTransport(answer))
    for verb in ("post", "put"):
        monkeypatch.setattr(notify.httpx, verb, getattr(client, verb))
    return Web


def test_a_secret_address_never_ends_up_in_an_error(web):
    web.status = 404
    with pytest.raises(httpx.HTTPStatusError) as e:
        notify._slack(MESSAGE, {"webhook_url": "https://hooks.slack.com/services/T0/B0/SECRET"})
    assert "SECRET" in str(e.value), "which is why the raw text must not be used"
    assert notify._why(e.value) == "hooks.slack.com answered 404 Not Found"


def test_slack_text_cannot_be_read_as_markup(web):
    notify._slack(MESSAGE, {"webhook_url": "https://hooks.slack.com/x"})
    text = json.loads(web.requests[0].content)["text"]
    assert "Site &lt;A&gt; &amp;" in text and "<https://snitch.example/alerts/abc|" in text


def test_matrix_uses_the_same_transaction_for_a_retry(web, monkeypatch):
    """Without one, a message whose answer got lost is posted twice."""
    cfg = {"homeserver": "https://matrix.org/", "room_id": "!a/b?c:matrix.org"}
    with pytest.raises(ValueError, match="MATRIX_TOKEN is not set"):
        notify._matrix(MESSAGE, cfg)
    monkeypatch.setenv("MATRIX_TOKEN", "t")
    notify._matrix(MESSAGE, cfg)
    notify._matrix(MESSAGE, cfg)
    assert {r.method for r in web.requests} == {"PUT"}
    assert len({str(r.url) for r in web.requests}) == 1
    assert "%21a%2Fb%3Fc%3Amatrix.org/send/m.room.message/abc" in str(web.requests[0].url)


@pytest.mark.parametrize("port,tls", [(587, "starttls"), (465, "implicit")])
def test_email_checks_the_certificate_before_sending_the_password(monkeypatch, port, tls):
    log = []

    class Server:
        def __init__(self, host, port, timeout, context=None):
            log.append(("connect", host, port, context is not None))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def starttls(self, context):
            log.append(("starttls", context.check_hostname))

        def login(self, user, password):
            log.append(("login", user, password))

        def send_message(self, msg):
            log.append(msg)
    monkeypatch.setattr(smtplib, "SMTP", Server)
    monkeypatch.setattr(smtplib, "SMTP_SSL", Server)
    monkeypatch.setenv("SMTP_PASSWORD", "pw")
    notify._email(MESSAGE, {"to": ["a@x.org", "b@x.org"], "from": "snitch@x.org",
                            "smtp_host": "mail.x.org", "smtp_port": port,
                            "smtp_user": "me"})
    assert log[0] == ("connect", "mail.x.org", port, tls == "implicit")
    assert (("starttls", True) in log) == (tls == "starttls")
    assert log[-2] == ("login", "me", "pw")
    msg = log[-1]
    assert msg["To"] == "a@x.org, b@x.org" and msg["Date"] and msg["Message-ID"]
    assert [a.get_filename() for a in msg.iter_attachments()] == ["overlay.png"]


def test_an_unfinished_channel_says_what_is_missing(con, monkeypatch):  # noqa: F811
    monkeypatch.setattr(notify.config, "get", lambda k, d=None: {"email": {"to": ["a@x"]}}
                        if k == "notifications" else d)
    assert notify.test(con, "email") == "not filled in: Sender, Mail server"


# --- when Snitch itself is the problem --------------------------------------------

def test_a_problem_that_lasts_is_sent_once_and_a_hiccup_is_not(con, channels):  # noqa: F811
    sent, broken = channels
    site = Site(con)
    db.condition(con, "SOURCE_UNREACHABLE", "error", "No source answered.", site.project)
    assert notify.problems(con) == [], "give it an hour"
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    broken.update(slack=OSError("x"), email=OSError("x"))
    assert notify.problems(con) == []
    broken.clear()
    assert notify.problems(con) == ["slack", "email"], "nobody heard it the first time"
    assert notify.problems(con) == []
    m = sent[0][1]
    assert m.title == "t is not being watched properly"
    assert m.text.startswith("t: No source answered. Check the internet connection")

    # It comes and goes. One message a week is plenty.
    db.resolve(con, site.project, "SOURCE_UNREACHABLE")
    db.condition(con, "SOURCE_UNREACHABLE", "error", "No source answered.", site.project)
    con.execute("UPDATE diagnostic SET occurred_at=? WHERE notified_at IS NULL",
                (at(hours=-2),))
    assert notify.problems(con) == []


def test_a_draft_or_a_note_is_not_worth_a_message(con, channels):  # noqa: F811
    site = Site(con)
    db.condition(con, "CLOUD_MASK_SUBSTITUTED", "info", "a note", site.project)
    db.condition(con, "LOW_VALID_FRACTION", "warning", "one cloudy day", site.project)
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    assert notify.problems(con) == []
    db.condition(con, "RUN_FAILED", "error", "x", site.project)
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    con.execute("UPDATE project SET status='draft'")
    assert notify.problems(con) == []
    con.execute("UPDATE project SET status='active'")
    assert notify.problems(con)


def test_an_upgrade_does_not_mail_years_of_old_errors(con, channels):  # noqa: F811
    db.diagnostic(con, "RUN_FAILED", "error", "in 2024")
    con.execute("UPDATE diagnostic SET occurred_at='2024-01-01T00:00:00+00:00',"
                " last_seen_at=NULL")
    assert notify.problems(con) == []


def _beats(con, **names):  # noqa: F811
    for name, when in names.items():
        db.beat(con, name)
        con.execute("UPDATE heartbeat SET at=? WHERE name=?", (when, name))


def test_a_dead_worker_is_noticed_and_its_return_too(con):  # noqa: F811
    _beats(con, api=at(minutes=-1), worker=at(minutes=-30))
    watchdog.tick(con, "api")
    assert "not running" in open_problems(con)["WORKER_DOWN"]
    db.beat(con, "worker")
    watchdog.tick(con, "api")
    assert not open_problems(con)


def test_a_laptop_that_slept_is_not_a_dead_worker(con):  # noqa: F811
    _beats(con, api=at(hours=-8), worker=at(hours=-8, seconds=-50))
    watchdog.tick(con, "api")
    assert not open_problems(con)


def test_a_worker_that_never_started_is_noticed(con, monkeypatch):  # noqa: F811
    watchdog.tick(con, "api")
    assert not open_problems(con), "it may still be starting"
    monkeypatch.setattr(watchdog, "_started", watchdog._started - 3600)
    watchdog.tick(con, "api")
    assert "WORKER_DOWN" in open_problems(con)


def test_a_full_disk_and_a_hung_job_are_noticed(con, monkeypatch):  # noqa: F811
    import shutil
    from collections import namedtuple
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(100, 99, 5 * 10**8))
    db.enqueue(con, "backtest", {})
    db.lease(con)
    con.execute("UPDATE job SET updated_at=?", (at(hours=-4),))
    _beats(con, api=at(), worker=at())
    watchdog.tick(con, "worker")
    found = open_problems(con)
    assert "Only 0.5 GB" in found["DISK_LOW"] and "one backtest job" in found["WORKER_STUCK"]


# --- the calendar -----------------------------------------------------------------

@pytest.mark.parametrize("field,days", [
    ("1", "mon"), ("0", "sun"), ("7", "sun"), ("1-5", "mon,tue,wed,thu,fri"),
    ("0-2", "sun,mon,tue"), ("mon,4", "mon,thu"), ("*", "*"), ("1-7/2", "mon,wed,fri,sun")])
def test_weekdays_mean_what_cron_says_they_mean(field, days):
    assert scheduler._weekdays(field) == days


def test_every_monday_runs_on_monday_in_utc():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)           # a Thursday
    due = scheduler.trigger("23 3 * * 1").get_next_fire_time(None, start)
    assert (due.strftime("%A"), due.hour, due.utcoffset()) == ("Monday", 3, timedelta(0))
    for nonsense in ("", "every day", "1 2 3 4", "99 3 * * *", "0 3 * * 9"):
        with pytest.raises(ValueError):
            scheduler.trigger(nonsense)


@pytest.fixture
def clock(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "s.db"))
    scheduler.shutdown()
    yield db.connect()
    scheduler.shutdown()


def test_a_check_missed_while_the_computer_was_off_is_made_up_for(clock):
    con = clock  # noqa: F811
    late, fresh, odd = Site(con), Site(con), Site(con)
    con.execute("UPDATE project SET schedule_cron='23 3 * * *'")
    con.execute("UPDATE project SET schedule_cron='gibberish' WHERE id=?", (odd.project,))
    for s, when in ((late, at(days=-2)), (fresh, at(seconds=-5))):
        job = db.enqueue(con, "poll", {}, s.project)
        con.execute("UPDATE job SET created_at=?, status='done' WHERE id=?", (when, job))
    scheduler.start()
    queued = [r["project_id"] for r in con.execute(
        "SELECT project_id FROM job WHERE kind='poll' AND status='queued'")]
    minute = NOW.hour * 60 + NOW.minute
    assert late.project in queued
    assert fresh.project not in queued or abs(minute - (3 * 60 + 23)) <= 1
    assert "cannot be read" in con.execute(
        "SELECT message FROM diagnostic WHERE project_id=?", (odd.project,)).fetchone()[0]


def test_the_worker_stops_when_asked_even_inside_a_long_job(con):  # noqa: F811
    """The long jobs survive a bad scene by catching exceptions. A stop is not one."""
    @worker.handler("careless")
    def careless(con, job, payload):
        for _ in range(3):
            try:
                raise worker.StopWorker("SIGTERM")
            except Exception:  # noqa: BLE001
                pytest.fail("the request to stop was mistaken for a bad scene")
    db.enqueue(con, "careless", {})
    with pytest.raises(worker.StopWorker):
        worker.run_one(con)
    job = con.execute("SELECT status, attempts FROM job").fetchone()
    assert tuple(job) == ("queued", 0)


def test_a_problem_already_explained_is_not_reported_twice(con):  # noqa: F811
    @worker.handler("explained")
    def explained(con, job, payload):
        db.condition(con, "SOURCE_UNREACHABLE", "error", "No source answered.")
        raise worker.Reported("no source")
    db.enqueue(con, "explained", {})
    for _ in range(3):
        con.execute("UPDATE job SET available_at=?", (db.now(),))
        worker.run_one(con)
    assert con.execute("SELECT status FROM job").fetchone()["status"] == "failed"
    assert set(open_problems(con)) == {"SOURCE_UNREACHABLE"}


def test_settings_decide_which_channels_are_used(monkeypatch):
    monkeypatch.setenv("SNITCH_NOTIFICATIONS__SLACK__ENABLED", "true")
    config.config.cache_clear()
    try:
        assert list(notify.enabled()) == ["slack"]
    finally:
        monkeypatch.undo()
        config.config.cache_clear()
