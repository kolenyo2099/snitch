"""Telling people (spec §13.4). Every channel is optional.

Three kinds of message go out: something changed at a site, Snitch itself needs attention,
and now and then that the watch goes on. The last two matter as much as the first, because a
monitor that has gone blind looks exactly like a quiet site.

What is worth saying, and to which channel, is decided in ``alerting.worth_telling``. This
module puts it into words, delivers it, and keeps a record of what happened."""
from __future__ import annotations
import json, os, re, shutil, smtplib, ssl, subprocess, sys, time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from urllib.parse import quote, urlsplit

import httpx

from . import alerting, artifacts, config, db, geo
from .log import log
from .recipes import REGISTRY as RECIPES
from .worker import handler

CHANNELS: dict[str, callable] = {}

#: A channel that does not answer is tried again after these many seconds, and from then on
#: every time the last of them has passed: an alert is never given up. In between, the event
#: may have moved on; whatever is true by then is what gets sent.
RETRY_AFTER = (60, 300, 1800, 7200, 43200)
#: Failures before the problem is put on the dashboard. The first may be a hiccup.
FAILURES_TO_REPORT = 3

#: Events in one message that come with their pictures.
MOST_PICTURED = 4

#: A problem that lasts this long is not a hiccup.
PROBLEM_AFTER = timedelta(hours=1)
#: The same kind of problem at the same site is not repeated within this time.
PROBLEM_AGAIN = timedelta(days=7)
#: Not an error, but a change could now go unnoticed.
BLIND = ("ACQUISITION_OVERDUE",)

#: How many messages about Snitch itself have reached nobody, in a row, and when this process
#: may try the next. Without it a wrong password would be tried every minute, until the mail
#: server locks the account.
_misses, _not_before = 0, 0.0


@dataclass
class Message:
    #: The same for every attempt at the same message, so a retry is not a second post.
    id: str
    title: str
    text: str
    url: str
    #: What a webhook receives.
    data: dict
    pictures: dict[str, bytes] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.title}\n\n{self.text}\n\n{self.url}"


# --- channels --------------------------------------------------------------

def channel(name):
    def deco(fn):
        CHANNELS[name] = fn
        return fn
    return deco


def enabled() -> dict[str, dict]:
    settings = config.get("notifications") or {}
    return {name: settings[name] for name in CHANNELS
            if (settings.get(name) or {}).get("enabled")}


def _need(name: str, cfg: dict, *keys: str) -> None:
    missing = [config.SETTINGS[f"notifications.{name}.{k}"].label for k in keys
               if not cfg.get(k)]
    if missing:
        raise ValueError(f"not filled in: {', '.join(missing)}")


@channel("webhook")
def _webhook(m: Message, cfg):
    _need("webhook", cfg, "url")
    httpx.post(cfg["url"], json={"id": m.id, "title": m.title, **m.data, "url": m.url},
               timeout=20).raise_for_status()


@channel("slack")
def _slack(m: Message, cfg):
    _need("slack", cfg, "webhook_url")
    # Slack reads <, > and & as markup, and place names may hold any of them.
    text = f"*{m.title}*\n{m.text}"
    for char, code in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;")):
        text = text.replace(char, code)
    httpx.post(cfg["webhook_url"], json={"text": f"{text}\n<{m.url}|Open in Snitch>"},
               timeout=20).raise_for_status()


@channel("matrix")
def _matrix(m: Message, cfg):
    _need("matrix", cfg, "homeserver", "room_id")
    name = cfg.get("token_env") or "MATRIX_TOKEN"
    if not os.environ.get(name):
        raise ValueError(f"the environment variable {name} is not set")
    # The room id lands in the URL path; left raw, a "?", "#" or "/" inside it
    # would rewrite the request target.
    room, transaction = quote(cfg["room_id"], safe=""), quote(m.id, safe="")
    httpx.put(f"{cfg['homeserver'].rstrip('/')}/_matrix/client/v3/rooms/{room}"
              f"/send/m.room.message/{transaction}",
              headers={"Authorization": f"Bearer {os.environ[name]}"},
              json={"msgtype": "m.text", "body": str(m)}, timeout=20).raise_for_status()


@channel("email")
def _email(m: Message, cfg):
    _need("email", cfg, "to", "from", "smtp_host")
    msg = EmailMessage()
    msg["Subject"] = f"[Snitch] {' '.join(m.title.split())}"
    msg["From"], msg["To"] = cfg["from"], ", ".join(cfg["to"])
    msg["Date"] = formatdate()
    msg["Message-ID"] = make_msgid(domain=cfg["from"].rpartition("@")[2].strip("> ")
                                   or "snitch.invalid")
    msg.set_content(f"{m.text}\n\n{m.url}\n")
    for name, png in m.pictures.items():
        msg.add_attachment(png, maintype="image", subtype="png", filename=f"{name}.png")
    password = os.environ.get("SMTP_PASSWORD")
    port = int(cfg.get("smtp_port") or 587)
    # Without a timeout a hung SMTP server parks the single worker thread forever —
    # the one outbound call in the package that smtplib does not bound by default.
    # The certificate is checked: a password is about to be sent.
    tls = ssl.create_default_context()
    server = (smtplib.SMTP_SSL(cfg["smtp_host"], port, timeout=30, context=tls)
              if port == 465 else smtplib.SMTP(cfg["smtp_host"], port, timeout=30))
    with server as s:
        if password:
            if port != 465:
                s.starttls(context=tls)
            s.login(cfg.get("smtp_user") or cfg["from"], password)
        s.send_message(msg)


@channel("desktop")
def _desktop(m: Message, cfg):
    # The text is passed as an argument, never interpolated into the AppleScript
    # source: alert text is data, and a trailing backslash inside an interpolated
    # string literal can re-quote the script — up to `do shell script`.
    body = m.text[:200]
    if sys.platform == "darwin":
        command = ["osascript", "-e", "on run argv",
                   "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                   "-e", "end run", "--", m.title, body]
    elif shutil.which("notify-send"):
        command = ["notify-send", "--app-name=Snitch", "--", m.title, body]
    else:
        raise ValueError("this computer has no way to show a notification; inside a "
                         "container there is no desktop to show it on")
    subprocess.run(command, check=True, timeout=15, capture_output=True)


def _why(e: Exception) -> str:
    """The error without the address it happened at: a Slack webhook address is itself
    the credential."""
    if isinstance(e, httpx.HTTPStatusError):
        r = e.response
        return f"{urlsplit(str(r.url)).hostname} answered {r.status_code} {r.reason_phrase}"
    if isinstance(e, httpx.TimeoutException):
        return "no answer within 20 seconds"
    if isinstance(e, (httpx.InvalidURL, httpx.UnsupportedProtocol)):
        return "the address is not a valid URL"
    return re.sub(r"^\[Errno -?\d+\] ", "", str(e)) or type(e).__name__


# --- a change at a site ----------------------------------------------------

def _base_url() -> str:
    return (config.get("ui.base_url") or "http://localhost:8000").rstrip("/")


def _day(iso: str) -> str:
    d = datetime.fromisoformat(iso[:10])
    return f"{d.day} {d:%B %Y}"


def _in_words(text: str) -> str:
    """Stored sentences name a day the way the catalogue does. A person reads 2 December 2026."""
    def day(found) -> str:
        try:
            return _day(found[0])
        except ValueError:              # it only looked like one
            return found[0]
    return re.sub(r"\b\d{4}-\d\d-\d\d\b", day, text)


def _alert(con, alert_uuid: str) -> dict:
    a = dict(con.execute(
        "SELECT a.*, p.name project_name, p.uuid project_uuid, i.uuid incident_uuid,"
        " i.opened_at, m.recipe_id FROM alert a JOIN project p ON p.id=a.project_id"
        " LEFT JOIN incident i ON i.id=a.incident_id"
        " LEFT JOIN project_methodology m ON m.id=a.methodology_id"
        " WHERE a.uuid=?", (alert_uuid,)).fetchone())
    a["method"] = RECIPES.get(a["recipe_id"], {}).get("display_name", a["recipe_id"])
    a["where"] = geo.landmark(json.loads(a["geometry_geojson"]))
    return a


def _standing(a: dict) -> list[str]:
    since = (f", first seen {_day(a['opened_at'])}"
             if a["opened_at"] and a["opened_at"][:10] != a["sensed_at"][:10] else "")
    lines = [f"{a['severity'].capitalize()} severity, {a['confidence']}. "
             f"Image of {_day(a['sensed_at'])}{since}."]
    if a["where"]:
        lines.append(f"Where: {a['where'][1]:.5f}, {a['where'][0]:.5f}")
    return lines


def _pictures(con, a: dict, label: str = "") -> dict[str, bytes]:
    out = {}
    for name in ("before", "overlay"):
        if a[f"{name}_chip_id"]:
            try:
                out[label + name] = artifacts.read(con, a[f"{name}_chip_id"])
            except OSError:             # a missing picture must not hold up the message
                pass
    return out


def _facts(a: dict, reason: str | None) -> dict:
    where = a["where"]
    return {"alert_uuid": a["uuid"], "event_uuid": a["incident_uuid"],
            "method": a["method"], "reason": reason, "sensed_at": a["sensed_at"],
            "first_seen_at": a["opened_at"], "severity": a["severity"],
            "severity_basis": a["severity_basis"], "confidence": a["confidence"],
            "score": a["score"], "threshold": a["threshold"],
            "changed_area_ha": round(a["changed_area_m2"] / 10_000, 2),
            "new_area_ha": round((a["new_area_m2"] or 0) / 10_000, 2),
            "location": {"lon": where[0], "lat": where[1]} if where else None,
            "explanation": a["explanation_text"], "caveats": json.loads(a["caveats_json"]),
            "url": f"{_base_url()}/alerts/{a['uuid']}"}


def about(con, items: list[tuple[str, str | None]]) -> Message:
    """Everything a person needs to decide whether to open the laptop. ``items`` are the
    alerts of one site with the reason each is news, and make one message together."""
    alerts = [(_alert(con, uuid), reason) for uuid, reason in items]
    alerts.sort(key=lambda x: (-alerting.LEVELS.get(x[0]["severity"], 0),
                               -(x[0]["changed_area_m2"] or 0)))
    first, why = alerts[0]
    data = {"type": "alert", "project": first["project_name"],
            "project_uuid": first["project_uuid"],
            "alerts": [_facts(a, reason) for a, reason in alerts]}
    if len(alerts) == 1:
        state, *where = _standing(first)
        return Message(
            id=f"{first['uuid']}-{why or 'alert'}",
            title=f"{first['project_name']}: {headline(first, why)}",
            text="\n".join([state, f"Method: {first['method']}.",
                            _in_words(first["explanation_text"]), *where]),
            url=data["alerts"][0]["url"], pictures=_pictures(con, first), data=data)
    text, pictures = [], {}
    for n, (a, reason) in enumerate(alerts, 1):
        news = headline(a, reason)
        text.append("\n".join([f"{n}. {news[0].upper()}{news[1:]} "
                               f"({a['method']})", *_standing(a),
                               f"{_base_url()}/alerts/{a['uuid']}"]))
        if n <= MOST_PICTURED:
            pictures |= _pictures(con, a, f"{n}-")
    return Message(
        id="-".join([first["uuid"], str(len(alerts)), why or "alert"]),
        title=f"{first['project_name']}: {len(alerts)} changes. Largest: "
              + headline(*max(alerts, key=lambda x: x[0]["changed_area_m2"])),
        text="\n\n".join(text), pictures=pictures, data=data,
        url=f"{_base_url()}/projects/{first['project_uuid']}")


def headline(a: dict, told: str | None = None) -> str:
    """What is new about an event, in a few words. ``told`` is what makes it news to the
    person who reads it (see ``alerting.worth_telling``): somebody who has not heard of an
    event yet cannot be told that it has grown."""
    from .explain import area
    reasons = [told] if told else (a["reason"] or "").split(",")
    size = area(a["changed_area_m2"])
    if "grew" in reasons:
        return f"change has grown to {size}"
    if "confirmed" in reasons:
        return f"change confirmed, {size}"
    if "stronger" in reasons:
        return f"change is now {a['severity']} severity"
    return f"change still there, {size}" if "seen" in reasons else f"new change, {size}"


def queue(con, project_id: int, incident_ids: list[int], attempt: int = 0,
          at: str | None = None) -> None:
    """Ask for a message about these events. A site sends one message, however many events
    or images a night brings: what is already waiting to be sent takes the new ones along."""
    due = at or db.now()
    for job in con.execute("SELECT id, payload_json, available_at FROM job WHERE"
                           " kind='notify' AND project_id=? AND status='queued'",
                           (project_id,)).fetchall():
        waiting = json.loads(job["payload_json"])
        if waiting.get("attempt", 0) == attempt:
            ids = list(dict.fromkeys([*_events(waiting), *incident_ids]))
            con.execute("UPDATE job SET payload_json=?, available_at=? WHERE id=?",
                        (json.dumps({"incident_ids": ids, "attempt": attempt}),
                         min(due, job["available_at"]), job["id"]))
            return
    db.enqueue(con, "notify", {"incident_ids": list(incident_ids), "attempt": attempt},
               project_id, available_at=due)


def _events(payload: dict) -> list[int]:
    return payload.get("incident_ids") or [payload["incident_id"]]


@handler("notify")
def deliver(con, job, payload) -> dict:
    """Bring every channel up to date about these events."""
    if "message" in payload:
        return _once_more(con, payload)
    attempt, latest = payload.get("attempt", 0), {}
    for incident_id in _events(payload):
        row = con.execute(
            f"SELECT id FROM alert WHERE incident_id=? AND {db.live_alert()}"
            " ORDER BY sensed_at DESC, id DESC LIMIT 1", (incident_id,)).fetchone()
        if row:                         # else replaced by a newer result: nothing to say
            latest[incident_id] = row["id"]
    if not latest:
        return {"sent": []}
    channels = enabled()
    if not channels:
        for alert_id in latest.values():
            _note(con, alert_id, "none", "skipped", "no notification channel is set up")
        return {"sent": []}
    sent, failed = [], {}
    waits: dict[int, str] = {}
    unsent: set[int] = set()
    for name, cfg in channels.items():
        news = {}
        for incident_id, alert_id in latest.items():
            d = alerting.worth_telling(con, incident_id, name, db.now())
            if d["alert"] is not None:
                news[incident_id] = d
                continue
            if d["retry_at"]:
                waits[incident_id] = min(d["retry_at"],
                                         waits.get(incident_id, d["retry_at"]))
            _note(con, alert_id, name, "waiting" if d["retry_at"] else "skipped",
                  d["reason"])
        if not news:
            continue
        try:
            CHANNELS[name](about(con, [(d["alert"]["uuid"], d["reason"])
                                       for d in news.values()]), cfg)
        except Exception as e:  # noqa: BLE001
            failed[name] = _why(e)
            unsent |= news.keys()
            for d in news.values():
                _note(con, d["alert"]["id"], name, "failed", d["reason"], failed[name])
            log.warning("notification failed", extra={"extra": {
                "channel": name, "attempt": attempt + 1, "error": failed[name]}})
            continue
        for incident_id, d in news.items():
            alerting.mark_told(con, incident_id, name, db.now())
            _note(con, d["alert"]["id"], name, "sent", d["reason"])
        _works(con, name)
        sent.append(name)
    if attempt + 1 >= FAILURES_TO_REPORT:
        for name, error in failed.items():
            _broken(con, name, error)
    # Whatever is true by then is what will be said.
    project_id = job["project_id"] if job is not None else None
    if waits:
        queue(con, project_id, list(waits), at=min(waits.values()))
    if unsent:
        at = datetime.now(timezone.utc) + timedelta(seconds=_wait(attempt))
        queue(con, project_id, sorted(unsent), min(attempt + 1, len(RETRY_AFTER)),
              at=at.isoformat(timespec="seconds"))
    return {"sent": sent, "failed": failed}


def _wait(failures: int) -> int:
    return RETRY_AFTER[min(failures, len(RETRY_AFTER) - 1)]


def _broken(con, name: str, error: str) -> None:
    db.condition(con, "NOTIFICATION_FAILED", "error",
                 f"Alerts are not getting through by {name}: {error}.", key=name)


def _works(con, name: str) -> None:
    if db.resolve(con, None, "NOTIFICATION_FAILED", key=name):
        hurry(con)


def hurry(con) -> None:
    """A channel may work again. What has been waiting for one goes out now, not in up to
    twelve hours."""
    global _not_before
    _not_before = 0.0
    con.execute("UPDATE job SET available_at=? WHERE kind='notify' AND status='queued'"
                " AND json_extract(payload_json, '$.attempt')>0", (db.now(),))


def _note(con, alert_id: int, name: str, status: str, reason: str | None,
          error: str | None = None) -> None:
    """So that "was anyone told about this?" has an answer on the alert itself."""
    last = con.execute("SELECT status, reason, error FROM notification WHERE alert_id=? AND"
                       " channel=? ORDER BY id DESC LIMIT 1", (alert_id, name)).fetchone()
    if last and tuple(last) == (status, reason, error):
        return
    con.execute("INSERT INTO notification(alert_id, channel, status, reason, error, at)"
                " VALUES (?,?,?,?,?,?)", (alert_id, name, status, reason, error, db.now()))


# --- the monitor itself ----------------------------------------------------

def _broadcast(con, message: Message) -> list[str]:
    """Send a message about Snitch itself to every channel. Returns those it reached. It goes
    out from here and not from the queue, because it may say that the worker is gone."""
    global _misses, _not_before
    sent, failed = [], {}
    for name, cfg in enabled().items():
        try:
            CHANNELS[name](message, cfg)
        except Exception as e:  # noqa: BLE001
            failed[name] = _why(e)
            log.warning("message about Snitch failed", extra={"extra": {
                "channel": name, "error": failed[name]}})
        else:
            _works(con, name)
            sent.append(name)
    if sent:
        _misses = 0
        for name in failed:
            _later(con, name, asdict(message), 1)
    elif failed:
        _misses += 1
        _not_before = time.monotonic() + _wait(_misses - 1)
        if _misses >= FAILURES_TO_REPORT:
            for name, error in failed.items():
                _broken(con, name, error)
    return sent


def _later(con, name: str, message: dict, attempt: int) -> None:
    at = datetime.now(timezone.utc) + timedelta(seconds=_wait(attempt - 1))
    db.enqueue(con, "notify", {"message": message, "channel": name, "attempt": attempt},
               available_at=at.isoformat(timespec="seconds"))


def _once_more(con, payload) -> dict:
    """A message about Snitch itself, for the one channel that did not take it. The others
    have it, so this one is given up when it keeps failing, but not in silence."""
    name, attempt, cfg = payload["channel"], payload["attempt"], enabled().get(payload["channel"])
    if cfg is None:
        return {"sent": []}
    try:
        CHANNELS[name](Message(**payload["message"]), cfg)
    except Exception as e:  # noqa: BLE001
        if attempt + 1 >= FAILURES_TO_REPORT:
            _broken(con, name, _why(e))
        if attempt < len(RETRY_AFTER):
            _later(con, name, payload["message"], attempt + 1)
        return {"sent": [], "failed": {name: _why(e)}}
    _works(con, name)
    return {"sent": [name]}


def problems(con) -> list[str]:
    """Send one message about everything that has gone wrong and stayed wrong. Called every
    minute by both processes; a problem is claimed before it is sent, so only one does."""
    if (time.monotonic() < _not_before or not enabled()
            or not config.get("alerts.notify_problems", True)):
        return []
    now = datetime.now(timezone.utc)
    iso = lambda d: d.isoformat(timespec="seconds")
    due = ("notified_at IS NULL AND resolved_at IS NULL AND acknowledged=0"
           " AND occurred_at<=:before AND COALESCE(last_seen_at, occurred_at)>=:recent"
           f" AND (severity='error' OR code IN ({','.join(repr(c) for c in BLIND)}))"
           " AND (project_id IS NULL OR project_id IN"
           "      (SELECT id FROM project WHERE status='active'))")
    args = {"now": iso(now), "before": iso(now - PROBLEM_AFTER),
            "recent": iso(now - timedelta(days=2)), "again": iso(now - PROBLEM_AGAIN)}
    if not con.execute(f"SELECT 1 FROM diagnostic WHERE {due}", args).fetchone():
        return []
    claimed = con.execute(
        f"UPDATE diagnostic SET notified_at=:now WHERE {due} RETURNING *", args).fetchall()
    mine = {r["id"] for r in claimed}
    told = {(r["project_id"], r["code"]) for r in con.execute(
        "SELECT id, project_id, code FROM diagnostic WHERE notified_at>=:again", args)
        if r["id"] not in mine}
    fresh = {(r["project_id"], r["code"]): r for r in claimed
             if (r["project_id"], r["code"]) not in told}
    if not fresh:
        return []
    sent = _broadcast(con, _trouble(con, list(fresh.values())))
    if not sent:                        # nobody heard; try again later
        con.executemany("UPDATE diagnostic SET notified_at=NULL WHERE id=?",
                        [(r["id"],) for r in claimed])
    return sent


def _trouble(con, rows) -> Message:
    names = {r["id"]: r for r in con.execute("SELECT id, uuid, name FROM project")}
    items = []
    for r in rows:
        site = names.get(r["project_id"])
        remedy = json.loads(r["detail_json"] or "{}").get("remedy", "")
        items.append(f"{site['name']}: " if site else "")
        items[-1] += _in_words(f"{r['message']} {remedy}".strip())
    sites = {r["project_id"] for r in rows}
    only = names.get(next(iter(sites))) if len(sites) == 1 else None
    title = (f"{only['name']} is not being watched properly" if only else
             "Snitch needs attention")
    text = items[0] if len(items) == 1 else "\n".join(f"• {i}" for i in items)
    return Message(
        id=f"problem-{rows[0]['id']}", title=title, text=text,
        url=_base_url() + (f"/projects/{only['uuid']}" if only else "/"),
        data={"type": "problem", "problems": [
            {"code": r["code"], "message": r["message"], "since": r["occurred_at"],
             "project": names[r["project_id"]]["name"] if r["project_id"] in names
             else None} for r in rows]})


def sign_of_life(con) -> list[str]:
    """Say regularly that the watch goes on. Snitch cannot report that the computer it runs on
    is off, but a message that stays away can."""
    every = float(config.get("alerts.sign_of_life_days", 7))
    if not every or time.monotonic() < _not_before or not enabled():
        return []
    now = datetime.now(timezone.utc)
    con.execute("INSERT OR IGNORE INTO heartbeat(name, at) VALUES (?,?)",
                (_LIFE, now.isoformat(timespec="seconds")))
    last = con.execute("SELECT at FROM heartbeat WHERE name=?", (_LIFE,)).fetchone()["at"]
    if now - datetime.fromisoformat(last) < timedelta(days=every):
        return []
    # Both processes get here. The one that moves the date on sends the message.
    if not con.execute("UPDATE heartbeat SET at=? WHERE name=? AND at=?",
                       (now.isoformat(timespec="seconds"), _LIFE, last)).rowcount:
        return []
    message = _still_watching(con, every)
    if message is None:
        return []
    sent = _broadcast(con, message)
    if not sent:
        con.execute("UPDATE heartbeat SET at=? WHERE name=?", (last, _LIFE))
    return sent


_LIFE = "sign of life"


def _still_watching(con, every: float) -> Message | None:
    from . import status
    now = status.overview(con)
    sites = [s for s in now["sites"] if s["status"] == "active"]
    if not sites:
        return None
    well = [s for s in sites if s["state"]["level"] == "watching"]
    n, waiting = len(sites), now["to_review"]
    title = (("Your site is being watched" if n == 1 else f"All {n} sites are being watched")
             if len(well) == n else f"{len(well)} of {n} sites {'is' if len(well) == 1 else 'are'} "
                                    "being watched")
    lines = [f"{waiting} change{'s wait' if waiting != 1 else ' waits'} for your review."
             if waiting else "No change is waiting for your review.",
             *(f"{s['name']}: {s['state']['title']}." for s in sites if s not in well),
             f"This message comes every {'day' if every == 1 else f'{every:g} days'}. If it stays "
             "away, Snitch or the computer it runs on has stopped."]
    return Message(
        id=f"life-{now['at'][:10]}", title=title, text="\n".join(lines), url=_base_url() + "/",
        data={"type": "sign_of_life", "to_review": waiting,
              "sites": [{"name": s["name"], "uuid": s["uuid"], "state": s["state"]["level"]}
                        for s in sites]})


# --- trying it out ---------------------------------------------------------

def test(con, name: str) -> str | None:
    """Send a test message through one channel, enabled or not. Returns what went wrong."""
    cfg = (config.get("notifications") or {}).get(name) or {}
    message = Message(id=f"test-{db.new_uuid()}", title="Test message",
                      text="This is what an alert from Snitch will look like here. Nothing "
                           "has changed at any of your sites.",
                      url=_base_url(), data={"type": "test"})
    try:
        CHANNELS[name](message, cfg)
    except Exception as e:  # noqa: BLE001
        return _why(e)
    db.resolve(con, None, "NOTIFICATION_FAILED", key=name)
    hurry(con)
    return None
