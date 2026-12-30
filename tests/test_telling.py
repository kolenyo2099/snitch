"""From an alert to a person: channels, retries, and what happens when Snitch itself is the
problem."""
# ruff: noqa: F811 - the fixtures come from other files
import io
import json
import os
import re
import smtplib
import socketserver
import threading
import time
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from snitch import artifacts, config, db, notify, scheduler, watchdog, worker
from test_alerting import HERE, THERE, Site, con  # noqa: F401 - the fixture
import numpy as np

NOW = datetime.now(timezone.utc)


def at(**delta) -> str:
    return (NOW + timedelta(**delta)).isoformat(timespec="seconds")


@pytest.fixture
def patience(monkeypatch):
    """The seconds by which messages about Snitch itself are held back."""
    now = SimpleNamespace(at=1000.0)
    monkeypatch.setattr(notify, "time", SimpleNamespace(monotonic=lambda: now.at))
    monkeypatch.setattr(notify, "_misses", 0)
    monkeypatch.setattr(notify, "_not_before", 0.0)
    return now


@pytest.fixture
def channels(monkeypatch, patience):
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


def tell(con, site, **payload):
    job = con.execute("SELECT * FROM job WHERE id=?", (db.enqueue(
        con, "notify", {"incident_ids": [e["id"] for e in site.events()], **payload},
        site.project),)).fetchone()
    out = notify.deliver(con, job, json.loads(job["payload_json"]))
    db.finish(con, job["id"])
    return out


def waiting(con):
    return [(json.loads(j["payload_json"])["attempt"], j["available_at"]) for j in
            con.execute("SELECT * FROM job WHERE kind='notify' AND status='queued'")]


def open_problems(con):
    return {r["code"]: r["message"] for r in con.execute(
        "SELECT code, message FROM diagnostic WHERE resolved_at IS NULL")}


# --- one event, several channels ----------------------------------------------

def test_a_change_reaches_every_channel_once(con, channels):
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


def test_a_message_writes_every_day_the_same_way(con, channels, patience):
    sent, _ = channels
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    con.execute("UPDATE alert SET explanation_text='Comparing 2025-01-01 against the "
                "2023-02-28 to 2024-12-02 baseline, plot 2024-99-99 changed.'")
    tell(con, site)
    m = sent[0][1]
    assert ("Comparing 1 January 2025 against the 28 February 2023 to 2 December 2024 "
            "baseline, plot 2024-99-99 changed.") in m.text
    assert "Comparing 2025-01-01 against" in m.data["alerts"][0]["explanation"], "for programs"

    db.condition(con, "SOURCE_UNREACHABLE", "error", "Nothing since 2025-01-02.", site.project)
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    sent.clear()
    notify.problems(con)
    assert sent[0][1].text.startswith("t: Nothing since 2 January 2025.")


def test_a_site_sends_one_message_about_everything_that_is_new(con, channels):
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


def test_what_waits_to_be_sent_takes_later_news_along(con):
    site = Site(con)
    notify.queue(con, site.project, [1])
    notify.queue(con, site.project, [2, 1])
    notify.queue(con, site.project, [3], attempt=1, at="2999-01-01T00:00:00+00:00")
    jobs = [json.loads(j["payload_json"]) for j in
            con.execute("SELECT payload_json FROM job ORDER BY id")]
    assert jobs == [{"incident_ids": [1, 2], "attempt": 0},
                    {"incident_ids": [3], "attempt": 1}]


def test_a_channel_that_is_down_is_retried_and_the_other_is_not_repeated(con, channels):
    sent, broken = channels
    broken["slack"] = httpx.ConnectError("[Errno 111] Connection refused")
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    for attempt in range(3):
        tell(con, site, attempt=attempt)
    assert [name for name, _ in sent] == ["email"]
    assert [n for n, _ in waiting(con)] == [1, 2, 3]
    assert "by slack: Connection refused." in open_problems(con)["NOTIFICATION_FAILED"]

    broken.clear()
    # By now there is more to say, and one message says it.
    site.see("2025-01-06", site.scene((np.s_[10:20, 10:40], 5.0)))
    assert tell(con, site, attempt=3)["sent"] == ["slack"]
    assert not open_problems(con)
    # Email heard about it a moment ago; the news of the growth waits out the cooldown.
    assert [n for n, _ in waiting(con)][-1] == 0


def test_who_hears_of_it_for_the_first_time_is_told_its_size(con, channels, monkeypatch):
    """Slack was down when this began. "Has grown" would be news about nothing they know,
    and the growth alone would make it look smaller than it is."""
    real = config.get
    monkeypatch.setattr(config, "get", lambda k, d=None:
                        0 if k == "alerts.notification_cooldown_hours" else real(k, d))
    sent, broken = channels
    broken["slack"] = httpx.ConnectError("down")
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    tell(con, site)
    broken.clear()
    sent.clear()
    site.see("2025-01-06", site.scene((np.s_[10:20, 10:40], 5.0)))
    tell(con, site)
    assert {name: m.title for name, m in sent} == {
        "slack": "t: new change, 3.0 hectares",
        "email": "t: change has grown to 3.0 hectares"}


def _next_try(con, minutes=1):
    """Run the job that waits to be tried again, whenever it is due."""
    con.execute("UPDATE job SET available_at=? WHERE status='queued'", (at(minutes=-minutes),))
    assert worker.run_one(con, kinds=("notify",))


def test_an_alert_is_never_given_up(con, channels):
    """A mail server can be down for a weekend, and a password can expire on holiday."""
    sent, broken = channels
    broken.update(slack=RuntimeError("gone"), email=RuntimeError("gone"))
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    notify.queue(con, site.project, [e["id"] for e in site.events()])
    for _ in range(12):
        _next_try(con)
        assert len(waiting(con)) == 1
    n, due = waiting(con)[0]
    assert n == len(notify.RETRY_AFTER), "the same for all that wait long, so they go together"
    due = datetime.fromisoformat(due) - NOW
    assert timedelta(hours=11) < due < timedelta(hours=13), "patiently, but for good"
    assert "NOTIFICATION_FAILED" in open_problems(con)
    broken.clear()
    _next_try(con)
    assert [name for name, _ in sent] == ["slack", "email"]
    assert not waiting(con) and not open_problems(con)


def test_what_was_reviewed_in_the_meantime_is_not_sent(con, channels):
    sent, broken = channels
    broken.update(slack=RuntimeError("gone"), email=RuntimeError("gone"))
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    notify.queue(con, site.project, [e["id"] for e in site.events()])
    _next_try(con)
    broken.clear()
    con.execute("UPDATE incident SET user_status='true'")
    _next_try(con)
    assert not sent and not waiting(con)


def test_an_event_that_was_scored_away_is_not_sent(con, channels):
    sent, _ = channels
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    site.see("2025-01-01", site.scene(), kind="reanalysis")
    assert tell(con, site) == {"sent": []}
    assert not sent


def test_a_picture_that_is_gone_does_not_hold_up_the_message(con, channels, tmp_path,
                                                             monkeypatch):
    sent, _ = channels
    monkeypatch.setattr(artifacts, "_root", lambda: str(tmp_path / "artifacts"))
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    ids = [artifacts.put_bytes(con, name.encode(), "png", {"kind": "chip"})
           for name in ("before", "overlay")]
    con.execute("UPDATE alert SET before_chip_id=?, overlay_chip_id=?", ids)
    os.unlink(artifacts.local_path(con, ids[0]))
    assert tell(con, site)["sent"] == ["slack", "email"]
    assert sent[0][1].pictures == {"overlay": b"overlay"}


def test_a_channel_that_works_again_sends_what_was_waiting_for_it(con, channels):
    """Somebody corrects the password and presses "Send a test". Twelve hours later is not the
    time to learn about the change."""
    sent, broken = channels
    broken.update(slack=RuntimeError("gone"))
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    tell(con, site, attempt=4)
    notify.queue(con, site.project, [99], at=at(hours=20))      # told lately, so not yet
    assert [(n, when > at(hours=11)) for n, when in waiting(con)] == [(5, True), (0, True)]
    broken.clear()
    assert notify.test(con, "slack") is None
    assert [(n, when > at(hours=11)) for n, when in waiting(con)] == [(5, False), (0, True)]
    assert worker.run_one(con, kinds=("notify",))
    assert [name for name, _ in sent] == ["email", "slack", "slack"], "email, the test, the alert"


def test_without_any_channel_a_change_waits_for_the_first_one(con, channels, monkeypatch):
    """Slack is broken, so somebody switches it off, and sets up email the next day. What was
    waiting must not get lost in between, and neither must what the night in between brought."""
    sent, broken = channels
    broken.update(slack=RuntimeError("revoked"))
    monkeypatch.setattr(notify, "enabled", lambda: {"slack": {}})
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    notify.queue(con, site.project, [e["id"] for e in site.events()])
    for _ in range(3):
        _next_try(con)
    assert "NOTIFICATION_FAILED" in open_problems(con)

    monkeypatch.setattr(notify, "enabled", dict)
    notify.hurry(con)
    assert not open_problems(con), "what is switched off cannot be broken"
    _next_try(con)
    site.see("2025-01-06", site.scene((HERE, 5.0), (THERE, 5.0)))
    notify.queue(con, site.project, [site.events()[1]["id"]])
    _next_try(con)
    assert {(r["channel"], r["status"], r["reason"]) for r in con.execute(
        "SELECT * FROM notification") if r["channel"] != "slack"} == {
            ("none", "waiting", "no notification channel is switched on")}
    con.execute("DELETE FROM notification")
    _next_try(con)
    assert not con.execute("SELECT 1 FROM notification WHERE status!='waiting'").fetchone()

    monkeypatch.setattr(notify, "enabled", lambda: {"email": {}})
    notify.hurry(con)
    while worker.run_one(con, kinds=("notify",)):
        pass
    assert [(name, m.title) for name, m in sent] == [
        ("email", "t: 2 changes. Largest: new change, 1.0 hectares")]
    assert not waiting(con)


def test_what_was_gone_before_it_was_confirmed_is_not_told_any_more(con, channels):
    sent, broken = channels
    broken.update(slack=RuntimeError("down"), email=RuntimeError("down"))
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    notify.queue(con, site.project, [e["id"] for e in site.events()])
    _next_try(con)
    site.see("2025-01-06", site.scene())
    site.see("2025-01-11", site.scene())
    assert site.events()[0]["state"] == "closed"
    broken.clear()
    _next_try(con)
    assert not sent and not waiting(con)


def test_a_message_never_gets_too_long_to_be_sent(con, channels):
    """Set up a channel after a year without one, and a site can have a lot to say."""
    sent, _ = channels
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    alert = dict(con.execute("SELECT * FROM alert").fetchone())
    for n in range(24):
        event = con.execute(
            "INSERT INTO incident(uuid,project_id,methodology_id,opened_at,state,title,"
            "peak_score,cumulative_area_m2) VALUES (?,?,?,'2025-01-01','open','t',5,1)",
            (f"e{n}", site.project, site.methodology)).lastrowid
        row = {**alert, "id": None, "uuid": f"a{n}", "incident_id": event}
        con.execute(f"INSERT INTO alert({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                    tuple(row.values()))
    assert tell(con, site)["sent"] == ["slack", "email"]
    m = sent[0][1]
    assert m.title.startswith("t: 25 changes.") and len(m.data["alerts"]) == 25
    assert m.text.count("/alerts/") == notify.MOST_LISTED
    assert m.text.endswith("And 5 more, none of them more severe.")


def test_the_same_news_keeps_its_number_and_other_news_gets_another(con, channels):
    """Matrix and mail servers drop a message whose number they have seen before."""
    site = Site(con)
    corners = np.s_[:10, :10], np.s_[:10, 50:], np.s_[50:, :10]
    site.see("2025-01-01", site.scene(*((where, 5.0) for where in corners)))
    first, second, third = [r["uuid"] for r in con.execute("SELECT uuid FROM alert")]

    def number(*uuids):
        return notify.about(con, [(u, "opened") for u in uuids]).id
    assert number(first, second) == number(second, first) != number(first, third)
    assert number(first) != number(second) and number(first) == number(first)


# --- the channels themselves ----------------------------------------------------

MESSAGE = notify.Message(id="abc", title='Site <A> & "B"', text="It changed.",
                         url="https://snitch.example/alerts/abc", data={"type": "alert"},
                         pictures={"overlay": b"\x89PNG"})


@pytest.fixture
def web(monkeypatch):
    """Capture outgoing requests at the socket's edge; answers with ``web.status``."""
    class Web:
        status, no_files, requests = 200, None, []
    Web.requests = []

    def answer(request):
        Web.requests.append(request)
        if Web.no_files and request.method == "PUT":
            if isinstance(Web.no_files, Exception):
                raise Web.no_files
            return httpx.Response(Web.no_files, request=request)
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
            self.sock = SimpleNamespace(settimeout=lambda s: log.append(("patience", s)))
            self.quit = self.close = lambda: None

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
    # Whoever looks for viruses takes a while, and must not be asked twice.
    assert log[-4:-2] == [("login", "me", "pw"), ("patience", 300)]
    msg = log[-2]
    assert msg["To"] == "a@x.org, b@x.org" and msg["Date"]
    assert msg["Message-ID"] == "<abc@x.org>"
    assert [a.get_filename() for a in msg.iter_attachments()] == ["overlay.png"]


@pytest.fixture
def mail(monkeypatch):
    """The real email channel and a mail server that can be difficult."""
    inbox = SimpleNamespace(messages=[], refuse={}, goodbye="221 bye")

    class Server(socketserver.StreamRequestHandler):
        def handle(self):
            say = lambda line: self.wfile.write(f"{line}\r\n".encode())
            to, text = [], b""
            say("220 mail.test")
            for line in self.rfile:
                verb = line[:4].decode().upper()
                if verb == "RCPT":
                    who = re.search(rb"<(.*)>", line)[1].decode()
                    to += [who] if who not in inbox.refuse else []
                    say(inbox.refuse.get(who, "250 ok"))
                elif verb == "DATA":
                    say("354 go on")
                    while not text.endswith(b"\r\n.\r\n"):
                        text += self.rfile.readline()
                    number = re.search(rb"Message-ID: (\S+)", text)[1].decode()
                    inbox.messages.append((to, number))
                    say("250 queued")
                elif verb == "QUIT":
                    return say(inbox.goodbye)
                else:
                    say("250 ok")
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Server)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    inbox.settings = {"enabled": True, "to": ["duty@x.org", "ranger@x.org"],
                      "from": "Snitch <snitch@x.org>", "smtp_host": "127.0.0.1",
                      "smtp_port": server.server_address[1]}
    real = config.get
    monkeypatch.setattr(config, "get", lambda k, d=None: {"email": inbox.settings}
                        if k == "notifications" else real(k, d))
    yield inbox
    server.shutdown()
    server.server_close()


def test_a_reader_whose_address_is_refused_gets_it_later_and_alone(con, mail, patience):
    """Many mail servers turn a stranger away at first, to see whether they come back."""
    mail.refuse["ranger@x.org"] = "450 4.2.0 greylisted"
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    assert notify.test(con, "email") == "ranger@x.org was refused (450 4.2.0 greylisted)"
    assert tell(con, site)["sent"] == ["email"]
    last = "SELECT status, error FROM notification ORDER BY id DESC LIMIT 1"
    assert tuple(con.execute(last).fetchone()) == (
        "sent", "ranger@x.org was refused (450 4.2.0 greylisted)")
    assert len(waiting(con)) == 1 and not open_problems(con), "that may be over in a minute"
    _next_try(con)
    _next_try(con)
    assert "ranger@x.org was refused" in open_problems(con)["NOTIFICATION_FAILED"]
    mail.refuse.clear()
    _next_try(con)
    assert [to for to, _ in mail.messages[1:]] == [["duty@x.org"], ["ranger@x.org"]]
    assert mail.messages[1][1] == mail.messages[2][1]
    assert tuple(con.execute(last).fetchone()) == ("sent", None)
    assert not waiting(con) and not open_problems(con)


def test_a_reader_who_does_not_exist_is_reported_and_not_tried_again(con, mail, patience):
    mail.refuse["ranger@x.org"] = "550 5.1.1 no such mailbox"
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    assert tell(con, site)["sent"] == ["email"]
    assert not waiting(con)
    assert open_problems(con)["NOTIFICATION_FAILED"].startswith(
        "Alerts are not getting through by email: ranger@x.org was refused (550 5.1.1 no")
    # What is told about it reaches the other one, and does not go round in circles.
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    assert notify.problems(con) == ["email"]
    assert notify.problems(con) == [] and not waiting(con)
    # With nobody left who takes it, it is the whole channel that fails.
    mail.settings["to"] = ["ranger@x.org"]
    assert notify.test(con, "email") == "ranger@x.org was refused (550 5.1.1 no such mailbox)"


def test_what_a_reviewer_has_answered_is_not_sent_to_a_late_reader(con, mail, patience):
    mail.refuse["ranger@x.org"] = "450 4.2.0 greylisted"
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    tell(con, site)
    mail.refuse.clear()
    con.execute("UPDATE incident SET user_status='false'")
    _next_try(con)
    assert len(mail.messages) == 1 and not waiting(con)


def test_a_mail_that_was_taken_is_not_sent_again_over_a_rude_goodbye(con, mail, patience):
    mail.goodbye = "500 what?"
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    assert tell(con, site) == {"sent": ["email"], "failed": {}}
    assert len(mail.messages) == 1 and not waiting(con)


def test_an_unfinished_channel_says_what_is_missing(con, monkeypatch):
    monkeypatch.setattr(notify.config, "get", lambda k, d=None: {"email": {"to": ["a@x"]}}
                        if k == "notifications" else d)
    assert notify.test(con, "email") == "not filled in: Sender, Mail server"


# --- when Snitch itself is the problem --------------------------------------------

def test_a_problem_that_lasts_is_sent_once_and_a_hiccup_is_not(con, channels, patience):
    sent, broken = channels
    site = Site(con)
    db.condition(con, "SOURCE_UNREACHABLE", "error", "No source answered.", site.project)
    assert notify.problems(con) == [], "give it an hour"
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    broken.update(slack=OSError("x"), email=OSError("x"))
    assert notify.problems(con) == []
    broken.clear()
    assert notify.problems(con) == [], "not again at once"
    patience.at += 61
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


def _lasts(con, days, code="WORKER_DOWN", **where):
    """Let a problem go on for some days. Returns those on which somebody was told."""
    told = []
    for hour in range(0, 24 * days, 3):
        db.condition(con, code, "error", "It is broken.", **where)
        if notify.problems(con):
            told.append(hour // 24)
        _days_pass(con, 3 / 24)
    return told


def _days_pass(con, days):
    for col in ("occurred_at", "last_seen_at", "notified_at", "resolved_at"):
        con.execute(f"UPDATE diagnostic SET {col}=strftime('%Y-%m-%dT%H:%M:%S+00:00', {col},"
                    f" '-{days * 86400:.0f} seconds') WHERE {col} IS NOT NULL")


def test_an_outage_that_lasts_is_told_every_week(con, channels):
    sent, _ = channels
    assert _lasts(con, 16) == [0, 7, 14]
    assert "This has been so since" not in sent[0][1].text
    assert "This has been so since" in sent[2][1].text
    assert sent[0][1].id != sent[2][1].id


def test_an_outage_after_some_good_days_is_told_at_once(con, channels):
    """The worker was started again and dies for good three days later. Nobody would have
    heard of it, however long it lasted."""
    assert _lasts(con, 1) == [0]
    db.resolve(con, None, "WORKER_DOWN")
    _days_pass(con, 3)
    assert _lasts(con, 9) == [0, 7]


def test_what_comes_and_goes_is_told_once_a_week(con, channels):
    told = []
    for day in range(15):
        told += [day] * len(_lasts(con, 1))
        db.resolve(con, None, "WORKER_DOWN")
        _days_pass(con, 1 / 4)
    assert 2 <= len(told) <= 3 and told[0] == 0


def test_another_problem_of_the_same_kind_is_told_too(con, channels):
    assert _lasts(con, 1, "METHOD_FAILED", key="a") == [0]
    assert _lasts(con, 1, "METHOD_FAILED", key="b") == [0]


def test_a_message_dies_with_neither_process(con, channels):
    """One of them is killed between taking its turn and speaking."""
    sent, _ = channels
    db.condition(con, "DISK_LOW", "error", "The disk is full.")
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    turn = notify._my_turn(con)
    assert turn.__enter__()
    assert notify.problems(con) == [], "one at a time"
    con.execute("UPDATE heartbeat SET at=? WHERE name=?", (at(minutes=-31), notify._TURN))
    assert notify.problems(con) == ["slack", "email"]


def test_a_wrong_password_is_not_tried_every_minute(con, monkeypatch, patience):
    """1,440 times a day gets the account locked."""
    tries = []

    def refuse(message, cfg):
        tries.append(patience.at)
        raise smtplib.SMTPException("wrong password")
    monkeypatch.setattr(notify, "CHANNELS", {"email": refuse})
    monkeypatch.setattr(notify, "enabled", lambda: {"email": {}})
    db.condition(con, "DISK_LOW", "error", "The disk is full.")
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    for _ in range(24 * 60):
        patience.at += 60
        notify.problems(con)
    assert len(tries) == 6
    assert "by email: wrong password" in open_problems(con)["NOTIFICATION_FAILED"]
    patience.at += 60
    notify.hurry(con)                   # the password was changed
    notify.problems(con)
    assert len(tries) == 7


def test_a_channel_that_missed_a_message_about_snitch_gets_its_own_retries(con, channels):
    """With two channels, one that is broken would otherwise go unnoticed for weeks."""
    sent, broken = channels
    broken.update(slack=RuntimeError("revoked"))
    db.condition(con, "DISK_LOW", "error", "The disk is full.")
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    assert notify.problems(con) == ["email"]
    _next_try(con)
    assert "NOTIFICATION_FAILED" not in open_problems(con), "that may have been a hiccup"
    _next_try(con)
    assert "by slack: revoked" in open_problems(con)["NOTIFICATION_FAILED"]
    broken.clear()
    _next_try(con)
    assert [(name, m.text[:17]) for name, m in sent] == [
        ("email", "The disk is full."), ("slack", "The disk is full.")]
    assert not waiting(con) and set(open_problems(con)) == {"DISK_LOW"}


def _last_life(con, **ago):
    con.execute("UPDATE heartbeat SET at=? WHERE name='sign of life'", (at(**ago),))


def test_a_regular_message_says_that_the_watch_goes_on(client, records, channels, patience):
    """Nothing can report that its own computer is off. A message that stays away can."""
    con, (sent, broken) = records.con, channels
    assert notify.sign_of_life(con) == [], "the first one is due in a week"
    _last_life(con, days=-6)
    assert notify.sign_of_life(con) == []
    _last_life(con, days=-8)
    assert notify.sign_of_life(con) == [] and not sent, "there is no site to watch"

    records.site("Harbour")
    records.site("Old quarry", status="paused")
    _last_life(con, days=-8)
    broken.update(slack=OSError("x"), email=OSError("x"))
    assert notify.sign_of_life(con) == []
    broken.clear()
    patience.at += 61
    assert notify.sign_of_life(con) == ["slack", "email"], "nobody heard it the first time"
    assert notify.sign_of_life(con) == [], "once, whichever of the two processes asks"
    m = sent[0][1]
    assert m.title == "Your site is being watched", "a paused site is not expected to be"
    assert "No change is waiting" in m.text and "every 7 days" in m.text


def test_the_regular_message_names_what_is_not_being_watched(client, records, channels):
    con, (sent, _) = records.con, channels
    records.site("Harbour")
    ridge = records.site("Ridge")
    db.condition(con, "ORBIT_MISMATCH", "error", "Wrong orbit.", project_id=ridge["id"])
    notify.sign_of_life(con)
    _last_life(con, days=-8)
    assert notify.sign_of_life(con)
    m = sent[0][1]
    assert m.title == "1 of 2 sites is being watched"
    assert "Ridge: " in m.text and "Harbour" not in m.text
    assert m.data["type"] == "sign_of_life"
    assert [s["state"] for s in m.data["sites"]] == ["watching", "attention"]


def test_the_regular_message_can_be_turned_off(client, records, channels, monkeypatch):
    con = records.con
    records.site()
    notify.sign_of_life(con)
    _last_life(con, days=-400)
    real = config.get
    monkeypatch.setattr(config, "get", lambda k, d=None: 0 if k == "alerts.sign_of_life_days"
                        else real(k, d))
    assert notify.sign_of_life(con) == []


def test_a_draft_or_a_note_is_not_worth_a_message(con, channels):
    site = Site(con)
    db.condition(con, "AREA_EXCLUDED", "info", "a note", site.project)
    db.condition(con, "LOW_VALID_FRACTION", "warning", "one cloudy day", site.project)
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    assert notify.problems(con) == []
    db.condition(con, "RUN_FAILED", "error", "x", site.project)
    con.execute("UPDATE diagnostic SET occurred_at=?", (at(hours=-2),))
    con.execute("UPDATE project SET status='draft'")
    assert notify.problems(con) == []
    con.execute("UPDATE project SET status='active'")
    assert notify.problems(con)


def test_an_upgrade_does_not_mail_years_of_old_errors(con, channels):
    db.condition(con, "RUN_FAILED", "error", "in 2024")
    con.execute("UPDATE diagnostic SET occurred_at='2024-01-01T00:00:00+00:00',"
                " last_seen_at=NULL")
    assert notify.problems(con) == []


def _beats(con, **names):
    for name, when in names.items():
        db.beat(con, name)
        con.execute("UPDATE heartbeat SET at=? WHERE name=?", (when, name))


def test_a_dead_worker_is_noticed_and_its_return_too(con):
    _beats(con, api=at(minutes=-1), worker=at(minutes=-30))
    watchdog.tick(con, "api")
    assert "not running" in open_problems(con)["WORKER_DOWN"]
    db.beat(con, "worker")
    watchdog.tick(con, "api")
    assert not open_problems(con)


def test_both_processes_speak_up_about_snitch_itself(con, channels):
    """The one that is still alive has to say that the other is not."""
    sent, _ = channels
    for me in ("api", "worker"):
        _beats(con, api=at(), worker=at())
        db.condition(con, "NO_ACQUISITION", "error", f"seen by {me}")
        con.execute("UPDATE diagnostic SET occurred_at=?, notified_at=NULL", (at(hours=-2),))
        con.execute("DELETE FROM heartbeat WHERE name='sign of life'")
        sent.clear()
        watchdog.tick(con, me)
        assert f"seen by {me}" in sent[0][1].text
        assert con.execute("SELECT 1 FROM heartbeat WHERE name='sign of life'").fetchone()


def test_a_laptop_that_slept_is_not_a_dead_worker(con):
    _beats(con, api=at(hours=-8), worker=at(hours=-8, seconds=-50))
    watchdog.tick(con, "api")
    assert not open_problems(con)


def test_a_worker_that_never_started_is_noticed(con, monkeypatch):
    # Not since the tests began: on a slow machine that is longer ago than any worker needs.
    monkeypatch.setattr(watchdog, "_started", time.monotonic())
    watchdog.tick(con, "api")
    assert not open_problems(con), "it may still be starting"
    monkeypatch.setattr(watchdog, "_started", watchdog._started - 3600)
    watchdog.tick(con, "api")
    assert "WORKER_DOWN" in open_problems(con)


def test_a_full_disk_and_a_hung_job_are_noticed(con, monkeypatch):
    import shutil
    from collections import namedtuple
    from snitch import status
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(100, 99, 5 * 10**8))
    assert [g["code"] for g in status.problems(con)] == ["DISK_LOW"], "even before it is noted"
    db.enqueue(con, "backtest", {})
    db.lease(con)
    con.execute("UPDATE job SET updated_at=?", (at(hours=-4),))
    _beats(con, api=at(), worker=at())
    watchdog.tick(con, "worker")
    found = open_problems(con)
    assert "Only 0.5 GB" in found["DISK_LOW"]
    assert "Looking back at past images" in found["WORKER_STUCK"]


def test_a_disk_without_any_room_is_told_without_a_record(con, channels, monkeypatch):
    """Not even that can be written down then, and the message waited for its record."""
    import shutil
    import sqlite3
    from collections import namedtuple
    from types import SimpleNamespace
    sent, broken = channels
    clock, room = [10_000.0], [0]
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(10**12, 10**12, room[0]))
    monkeypatch.setattr(watchdog, "_full_since", None)
    monkeypatch.setattr(notify, "_said", {})
    for module in (watchdog, notify):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    con.execute("PRAGMA query_only=ON")         # every attempt to write fails, as it does then

    def after(minutes, me="worker"):
        clock[0] += minutes * 60
        with pytest.raises(sqlite3.OperationalError):
            watchdog.tick(con, me)
        return [name for name, _ in sent]
    assert after(0) == after(50) == [], "it may be over in a moment"
    assert after(20, me="api") == [], "one of the two is enough"
    broken["slack"] = broken["email"] = OSError("no way out")
    assert after(0) == []
    del broken["slack"]
    assert after(10) == [] and after(30) == ["slack"], "tried again after half an hour"
    text = sent[0][1].text
    assert "Only 0.0 GB" in text and "no site is being watched" in text and "Free" in text
    del broken["email"]
    assert after(60 * 24) == ["slack"], "once is enough"
    assert after(60 * 24 * 7) == ["slack", "slack", "email"], "but not for ever"

    # The database can be busy for other reasons, and there is room now.
    room[0] = 10**12
    monkeypatch.setattr(notify, "_said", {})
    assert len(after(60 * 24)) == 3
    con.execute("PRAGMA query_only=OFF")
    watchdog.tick(con, "worker")
    assert watchdog._full_since is None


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


def _checked(con, site, when, **payload):
    """The site was last checked then."""
    job = db.enqueue(con, "poll", payload, site.project)
    con.execute("UPDATE job SET created_at=?, updated_at=?, status='done' WHERE id=?",
                (when, when, job))


def _waiting(con):
    return [r["project_id"] for r in con.execute(
        "SELECT project_id FROM job WHERE kind='poll' AND status='queued' ORDER BY project_id")]


def _hourly(con, minutes_ago=30):
    """A schedule by which a check was due that long ago, whatever the time is now."""
    minute = (NOW - timedelta(minutes=minutes_ago)).minute
    con.execute("UPDATE project SET schedule_cron=?", (f"{minute} * * * *",))


def test_a_check_missed_while_the_computer_was_off_is_made_up_for(con):
    late, fresh, new, odd, paused = (Site(con) for _ in range(5))
    _hourly(con)
    con.execute("UPDATE project SET schedule_cron='gibberish' WHERE id=?", (odd.project,))
    con.execute("UPDATE project SET status='paused' WHERE id=?", (paused.project,))
    for s in (late, odd, paused):
        _checked(con, s, at(days=-2))
    _checked(con, fresh, at(minutes=-3))
    scheduler.queue_due(con)
    assert _waiting(con) == [late.project, new.project]
    assert {r["available_at"] <= db.now() for r in con.execute(
        "SELECT available_at FROM job WHERE status='queued'")} == {True}, "at once"
    odd = con.execute("SELECT message, severity FROM diagnostic WHERE project_id=?",
                      (odd.project,)).fetchone()
    assert "cannot be read" in odd["message"] and odd["severity"] == "error"


def test_a_check_is_queued_once_and_not_everywhere_in_the_same_minute(con):
    site = Site(con)
    _hourly(con, minutes_ago=0)
    _checked(con, site, at(hours=-1, minutes=-1))
    for _ in range(3):
        scheduler.queue_due(con)
    job, = con.execute("SELECT * FROM job WHERE status='queued'").fetchall()
    assert json.loads(job["payload_json"])["scheduled"] and job["available_at"] <= at(minutes=31)
    p = con.execute("SELECT * FROM project").fetchone()
    assert scheduler.next_check(con, p)[:16] >= db.now()[:16], "its turn, or the next one"


def test_a_check_of_one_method_is_not_the_check_of_the_site(con):
    site = Site(con)
    _hourly(con)
    _checked(con, site, at(days=-1))
    _checked(con, site, at(minutes=-1), methodology_id=7)       # just switched on
    scheduler.queue_due(con)
    assert _waiting(con) == [site.project]


def test_a_clock_that_ran_ahead_does_not_put_off_the_checks(con):
    site = Site(con)
    _hourly(con)
    _checked(con, site, at(days=-1))
    _checked(con, site, at(days=3000))
    scheduler.queue_due(con)
    assert _waiting(con) == [site.project]


def test_whichever_process_is_left_goes_on_checking(con):
    """Without the server its pages are gone. The sites are watched all the same, and that is
    what people are told."""
    site = Site(con)
    _hourly(con)
    _beats(con, api=at(days=-5), worker=at(minutes=-1))
    watchdog.tick(con, "worker")
    assert _waiting(con) == [site.project]
    said = open_problems(con)["SERVER_DOWN"]
    assert "pages cannot be opened" in said and "still being watched" in said
    from snitch import status
    con.execute("UPDATE project_methodology SET recipe_id='vegetation_loss_optical'")
    assert status.overview(con)["sites"][0]["state"]["title"] != "Not being watched"
    watchdog.tick(con, "api")
    assert "SERVER_DOWN" not in open_problems(con), "it is back, and says so itself"


def test_the_last_check_is_remembered_however_long_ago_it_was(con):
    """Some sites are checked four times a year."""
    site = Site(con)
    _checked(con, site, at(days=-200))
    _checked(con, site, at(days=-100))
    con.execute("UPDATE project SET schedule_cron=?",
                (f"0 3 {(NOW + timedelta(days=30)).strftime('%-d %-m')} *",))
    _beats(con, api=at(), worker=at())
    for _ in range(2):
        watchdog.tick(con, "worker")
    assert con.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 1 and not _waiting(con)


def test_a_check_that_fails_is_made_again_until_it_works(con):
    """By the schedule the next one may be a week away."""
    @worker.handler("poll")
    def _fails(con, job, payload):
        raise OSError("no route to host")
    site, pauses, told = Site(con), [], []
    db.enqueue(con, "poll", {"project_id": site.project}, site.project)
    try:
        for _ in range(7):
            con.execute("UPDATE job SET available_at=?", (db.now(),))
            assert worker.run_one(con)
            job = con.execute("SELECT * FROM job").fetchone()
            assert job["status"] == "queued"
            pauses.append(round((datetime.fromisoformat(job["available_at"])
                                 - datetime.now(timezone.utc)).total_seconds() / 60))
            told.append("RUN_FAILED" in open_problems(con))
        assert pauses in ([0, 1, 15, 40, 240, 240, 240], [1, 1, 15, 40, 240, 240, 240])
        assert told == [False] * 4 + [True] * 3, "after an hour it is no hiccup any more"
        worker.HANDLERS["poll"] = lambda con, job, payload: None
        con.execute("UPDATE job SET available_at=?", (db.now(),))
        assert worker.run_one(con) and not open_problems(con)
    finally:
        worker._load_handlers()


def test_nobody_hears_of_a_site_that_was_deleted_meanwhile(con, channels):
    """An image that is being scored cannot be stopped. What comes of it is not sent."""
    sent, _ = channels
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    con.execute("UPDATE project SET status='deleted'")
    assert tell(con, site) == {"sent": []} and not sent


def test_the_rounds_go_on_after_a_bad_one(monkeypatch):
    """A mistake in one round must neither end the rounds nor keep the worker from work."""
    asked, done = [], []

    def tick(con, me):
        asked.append(me)
        raise RuntimeError("a bad round")
    monkeypatch.setattr(watchdog, "tick", tick)
    monkeypatch.setattr(watchdog, "EVERY", 0.01)
    watchdog.start()
    watchdog.start()                    # there is only ever one
    deadline = time.monotonic() + 5
    while len(asked) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    watchdog.stop()
    assert asked[:3] == ["api"] * 3

    def one(con):
        done.append(1)
        if len(done) == 2:
            raise worker.StopWorker("enough")
        return True
    monkeypatch.setattr(watchdog, "EVERY", 60)
    monkeypatch.setattr(worker, "run_one", one)
    monkeypatch.setattr(worker.signal, "signal", lambda *a: None)
    worker.main(poll_seconds=0.01)
    assert len(done) == 2 and "worker" in asked


def test_the_worker_stops_when_asked_even_inside_a_long_job(con):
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


def test_a_problem_already_explained_is_not_reported_twice(con):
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


# --- phones: checked against a real ntfy server, version 2.40 ------------------------

PHONE = {"server": "https://ntfy.sh/", "topic": "snitch-x7"}


def picture(colour, size=(512, 554)):
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "PNG")
    return out.getvalue()


def event(text="Forêt: it changed.\nWhere: 5, 5", **more):
    return notify.Message(**{
        "id": "abc-opened", "title": "Ñandú: new change", "text": text,
        "url": "https://snitch.example/alerts/abc",
        "data": {"type": "alert", "alerts": [{"severity": "low"}, {"severity": "high"}]}, **more})


def heard(request):
    """What the phone makes of the lines above a file."""
    return {k[2:]: "".join(part.decode(code) if code else part for part, code in
                           decode_header(v)) for k, v in request.headers.items()
            if k.startswith("x-")}


def test_a_phone_gets_both_pictures_with_the_text(web):
    notify._ntfy(event(pictures={"1-before": picture("green"), "1-overlay": picture("red"),
                                 "2-overlay": picture("blue", (700, 742))}), PHONE)
    sent, = web.requests
    assert (sent.method, str(sent.url)) == ("PUT", "https://ntfy.sh/snitch-x7"), \
        "addresses are kept in the records of a server, so they say nothing"
    assert heard(sent) == {
        "filename": "change.jpg", "title": "Ñandú: new change", "priority": "4",
        "message": "Forêt: it changed.\nWhere: 5, 5", "sequence-id": "abc-opened"}
    sheet = Image.open(io.BytesIO(sent.content)).convert("RGB")
    assert sheet.size == (512 + 6 + 512, 554 + 6 + 742)
    seen = [sheet.getpixel(at) for at in ((100, 100), (800, 100), (100, 800), (900, 1200))]
    assert [max(range(3), key=p.__getitem__) for p in seen[:3]] == [1, 0, 2]
    assert max(seen[3]) < 40, "nothing where the second event has no picture from before"


@pytest.mark.parametrize("why", [400, 413, httpx.WriteError("closed")])
def test_a_server_that_takes_no_files_gets_the_text(web, why):
    web.no_files = why
    notify._ntfy(event(pictures={"overlay": picture("red")}), PHONE)
    _, alone = web.requests
    assert (alone.method, str(alone.url)) == ("POST", "https://ntfy.sh")
    assert json.loads(alone.content) == {
        "topic": "snitch-x7", "title": "Ñandú: new change", "priority": 4,
        "message": "Forêt: it changed.\nWhere: 5, 5", "sequence_id": "abc-opened"}
    web.status = 429
    with pytest.raises(httpx.HTTPStatusError) as e:
        notify._ntfy(event(pictures={"overlay": picture("red")}), PHONE)
    assert notify._why(e.value) == "ntfy.sh answered 429 Too Many Requests"


def test_a_broken_picture_does_not_hold_up_the_text(web):
    notify._ntfy(event(pictures={"overlay": b"\x89PNG"}), PHONE)
    assert [r.method for r in web.requests] == ["POST"]


def test_a_phone_is_only_as_loud_as_it_has_to_be(web):
    for data in ({"type": "alert", "alerts": [{"severity": "medium"}]}, {"type": "problem"},
                 {"type": "sign_of_life"}, {"type": "test"}):
        notify._ntfy(event(data=data), PHONE)
    assert [json.loads(r.content)["priority"] for r in web.requests] == [3, 3, 2, 3]


def test_a_text_that_is_too_long_for_a_phone_ends_with_a_line(web):
    """What is over 4096 bytes arrives as a file that nobody opens."""
    notify._ntfy(event(text="\n".join(f"{n}. Größe: 森林" for n in range(400))), PHONE)
    text = json.loads(web.requests[0].content)["message"]
    assert 3900 < len(text.encode()) <= 4000 and len(web.requests[0].content) < 2 * 4096
    assert re.search(r"\n\d+\. Größe: 森林\n…$", text)


def test_a_tap_on_a_phone_opens_snitch_where_that_can_work(web, monkeypatch):
    monkeypatch.setenv("SNITCH_UI__BASE_URL", "https://snitch.example")
    config.config.cache_clear()
    try:
        notify._ntfy(event(), PHONE)
    finally:
        monkeypatch.undo()
        config.config.cache_clear()
    assert json.loads(web.requests[0].content)["click"] == "https://snitch.example/alerts/abc"


def test_a_phone_gets_no_links_that_lead_nowhere(web, monkeypatch):
    text = ("1. New change\nWhere: 5, 5\nhttp://localhost:8000/alerts/a\n\n"
            "2. New change\nhttp://localhost:8000/alerts/b")
    notify._ntfy(event(text=text), PHONE)
    assert json.loads(web.requests[0].content)["message"] == \
        "1. New change\nWhere: 5, 5\n\n2. New change"
    monkeypatch.setenv("SNITCH_UI__BASE_URL", "http://localhost:8000")
    config.config.cache_clear()
    try:
        notify._ntfy(event(text=text), PHONE)
    finally:
        monkeypatch.undo()
        config.config.cache_clear()
    assert json.loads(web.requests[1].content)["message"] == text, "somebody says that they work"


def test_an_address_that_would_lose_every_alert_is_refused_when_sending_too(web):
    """config.yaml and the environment are not checked when somebody saves them."""
    for server in ("https://ntfy.sh/some-topic", "ntfy.sh"):
        with pytest.raises(ValueError, match="^Server must be the address of the server alone"):
            notify.CHANNELS["ntfy"](event(), {**PHONE, "server": server})
    with pytest.raises(ValueError, match="^Topic can only have letters"):
        notify.CHANNELS["ntfy"](event(), {**PHONE, "topic": "a/b"})
    assert not web.requests
    notify.CHANNELS["ntfy"](event(), PHONE)
    assert len(web.requests) == 1


def test_a_token_is_never_quoted_in_an_error(web, monkeypatch):
    """Files with secrets often end with a line break, and httpx quotes a header that it
    cannot send."""
    cfg = {"homeserver": "https://matrix.org", "room_id": "!a:matrix.org"}
    monkeypatch.setenv("MATRIX_TOKEN", "syt_secret\n")
    notify._matrix(MESSAGE, cfg)
    assert web.requests[0].headers["authorization"] == "Bearer syt_secret"
    why = notify._why(httpx.LocalProtocolError("Illegal header value b'Bearer syt_se\\ncret'"))
    assert "syt" not in why and "characters" in why


def test_settings_decide_which_channels_are_used(monkeypatch):
    monkeypatch.setenv("SNITCH_NOTIFICATIONS__SLACK__ENABLED", "true")
    config.config.cache_clear()
    try:
        assert list(notify.enabled()) == ["slack"]
    finally:
        monkeypatch.undo()
        config.config.cache_clear()
