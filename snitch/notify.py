"""Telling people (spec §13.4). Every channel is optional.

Three kinds of message go out: something changed at a site, Snitch itself needs attention,
and now and then that the watch goes on. The last two matter as much as the first, because a
monitor that has gone blind looks exactly like a quiet site.

What is worth saying, and to which channel, is decided in ``alerting.worth_telling``. This
module puts it into words, delivers it, and keeps a record of what happened."""
from __future__ import annotations
import base64, contextlib, functools, hashlib, json, os, re, shutil, smtplib, ssl, subprocess
import sys, time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formatdate
from urllib.parse import quote, urlsplit

import httpx

from . import alerting, artifacts, chips, config, db, explain, geo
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

#: Events in one message that are written out, and those that come with their pictures. A
#: message a channel finds too long would never get through.
MOST_LISTED = 20
MOST_PICTURED = 4

#: Stands in for the channels while none is switched on.
NOBODY = "none"

#: A problem that lasts this long is not a hiccup.
PROBLEM_AFTER = timedelta(hours=1)
#: How often one that lasts, or that comes and goes, is said again.
PROBLEM_AGAIN = timedelta(days=7)
#: Without it for this long, it was over, and the next time is news.
PROBLEM_OVER = timedelta(days=1)

#: How many messages about Snitch itself have reached nobody, in a row, and when this process
#: may try the next. Without it a wrong password would be tried every minute, until the mail
#: server locks the account.
_misses, _not_before = 0, 0.0


@dataclass
class Message:
    #: The same for every attempt at the same news, so that who gets it twice can tell, and
    #: different for any other: Matrix and mail servers drop what they think they know.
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
    """A channel raises what kept a message from getting out. One with several readers
    returns those who were refused it, and why."""
    def deco(fn):
        @functools.wraps(fn)
        def send(message, cfg):
            if (why := unusable(name, cfg)):
                raise ValueError(why)
            return fn(message, cfg)
        CHANNELS[name] = send
        return send
    return deco


def enabled() -> dict[str, dict]:
    settings = config.get("notifications") or {}
    return {name: settings[name] for name in CHANNELS
            if (settings.get(name) or {}).get("enabled")}


def unusable(name: str, cfg: dict) -> str | None:
    """Why this channel cannot reach anybody, wherever its settings come from. The page does
    not save such a thing, but config.yaml and the environment can hold anything."""
    start = f"notifications.{name}."
    lacking = [config.SETTINGS[start + k].label for k in config.GROUPS[start] if not cfg.get(k)]
    if lacking:
        return "not filled in: " + ", ".join(lacking)
    for k, value in cfg.items():
        s = config.SETTINGS.get(start + k)
        if s and s.pattern and not re.fullmatch(s.pattern[0], str(value)):
            return f"{s.label} {s.pattern[1]}"
    return None


@channel("ntfy")
def _ntfy(m: Message, cfg):
    """Phones, without an account (https://docs.ntfy.sh/publish/). Nothing but the topic goes
    into the address, because addresses end up in the records of a server."""
    server, topic, text = cfg["server"].rstrip("/"), str(cfg["topic"]), m.text
    reachable = config.get("ui.base_url")
    if not reachable:                   # localhost leads nowhere on a phone
        text = "\n".join(line for line in text.split("\n") if not line.startswith(_base_url()))
    said = {"title": m.title, "message": _within(text.strip("\n"), NTFY_BYTES),
            "priority": _urgency(m.data), "sequence_id": m.id}
    if reachable:
        said["click"] = m.url
    rows: dict[str, list[bytes]] = {}
    for name, png in m.pictures.items():
        rows.setdefault(name.rpartition("-")[0], []).append(png)
    if rows:
        # Many servers take no files, and the public one only so many a day. Then the text
        # goes alone. It has the same number, so that no phone shows both, except an iPhone.
        with contextlib.suppress(httpx.TransportError, OSError):    # OSError: a broken picture
            if httpx.put(f"{server}/{topic}", content=chips.side_by_side(list(rows.values())),
                         headers={"X-Filename": "change.jpg", **{
                             f"X-{k.replace('_', '-')}": _in_a_header(str(v))
                             for k, v in said.items()}}, timeout=60).is_success:
                return
    httpx.post(server, content=json.dumps({"topic": topic, **said}, ensure_ascii=False).encode(),
               timeout=20).raise_for_status()


#: The server takes 4096. What is longer it turns into a file.
NTFY_BYTES = 4000


def _within(text: str, most: int) -> str:
    """As many of its lines as fit into so many bytes."""
    if len(text.encode()) <= most:
        return text
    return text.encode()[:most - 5].decode(errors="ignore").rsplit("\n", 1)[0] + "\n…"


def _in_a_header(text: str) -> str:
    return f"=?UTF-8?B?{base64.b64encode(text.encode()).decode()}?="


def _urgency(data: dict) -> int:
    """4 comes up over whatever the phone is showing, 3 makes a sound, 2 waits in silence."""
    if data["type"] == "sign_of_life":
        return 2
    return 4 if any(a["severity"] == "high" for a in data.get("alerts", ())) else 3


@channel("webhook")
def _webhook(m: Message, cfg):
    httpx.post(cfg["url"], json={"id": m.id, "title": m.title, **m.data, "url": m.url},
               timeout=20).raise_for_status()


@channel("slack")
def _slack(m: Message, cfg):
    # Slack reads <, > and & as markup, and place names may hold any of them.
    text = f"*{m.title}*\n{m.text}"
    for char, code in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;")):
        text = text.replace(char, code)
    httpx.post(cfg["webhook_url"], json={"text": f"{text}\n<{m.url}|Open in Snitch>"},
               timeout=20).raise_for_status()


@channel("matrix")
def _matrix(m: Message, cfg):
    name = cfg.get("token_env") or "MATRIX_TOKEN"
    token = _secret(name)
    if not token:
        raise ValueError(f"the environment variable {name} is not set")
    # The room id lands in the URL path; left raw, a "?", "#" or "/" inside it
    # would rewrite the request target.
    room, transaction = quote(cfg["room_id"], safe=""), quote(m.id, safe="")
    httpx.put(f"{cfg['homeserver'].rstrip('/')}/_matrix/client/v3/rooms/{room}"
              f"/send/m.room.message/{transaction}",
              headers={"Authorization": f"Bearer {token}"},
              json={"msgtype": "m.text", "body": str(m)}, timeout=20).raise_for_status()


def _secret(name: str) -> str:
    """Files that hold a secret often end with a line break, which is no part of it."""
    return (os.environ.get(name) or "").strip("\r\n")


@channel("email")
def _email(m: Message, cfg):
    msg = EmailMessage()
    msg["Subject"] = f"[Snitch] {' '.join(m.title.split())}"
    msg["From"], msg["To"] = cfg["from"], ", ".join(cfg["to"])
    msg["Date"] = formatdate()
    domain = cfg["from"].rpartition("@")[2].strip("> ") or "snitch.invalid"
    msg["Message-ID"] = f"<{m.id}@{domain}>"
    msg.set_content(f"{m.text}\n\n{m.url}\n")
    for name, png in m.pictures.items():
        msg.add_attachment(png, maintype="image", subtype="png", filename=f"{name}.png")
    password = _secret("SMTP_PASSWORD")
    port = int(cfg.get("smtp_port") or 587)
    # The certificate is checked: a password is about to be sent.
    tls = ssl.create_default_context()
    server = (smtplib.SMTP_SSL(cfg["smtp_host"], port, timeout=30, context=tls)
              if port == 465 else smtplib.SMTP(cfg["smtp_host"], port, timeout=30))
    try:
        if password:
            if port != 465:
                server.starttls(context=tls)
            server.login(cfg.get("smtp_user") or cfg["from"], password)
        # Many servers look for viruses and spam before they say that they have a message.
        # It is theirs by then, and whoever does not wait for the answer sends it twice.
        server.sock.settimeout(MAIL_ACCEPTED_WITHIN)
        refused = server.send_message(msg)
        # It is on its way. How they say goodbye does not matter any more.
        with contextlib.suppress(smtplib.SMTPException, OSError):
            server.sock.settimeout(10)
            server.quit()
    finally:
        server.close()
    return {who: _answer(*said) for who, said in (refused or {}).items()}


#: Seconds a mail server may take to accept a message.
MAIL_ACCEPTED_WITHIN = 300


def _answer(code: int, text: bytes | str) -> str:
    text = text.decode(errors="replace") if isinstance(text, bytes) else str(text)
    return " ".join(f"{code} {text}".split())


def _not_to(refused: dict[str, str]) -> str | None:
    return ", ".join(f"{who} was refused ({why})" for who, why in refused.items()) or None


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
    if isinstance(e, TimeoutError):
        return "no answer in time"
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return _not_to({who: _answer(*said) for who, said in e.recipients.items()})
    if isinstance(e, smtplib.SMTPResponseException):
        return f"the mail server answered {_answer(e.smtp_code, e.smtp_error)}"
    if isinstance(e, (httpx.InvalidURL, httpx.UnsupportedProtocol)):
        return "the address is not a valid URL"
    if isinstance(e, httpx.LocalProtocolError):     # quotes what could not be sent: the token
        return "one of its settings has characters in it that cannot be sent"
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
    a["certainty"] = alerting.certainty(con, a)["label"]
    return a


def _standing(a: dict) -> list[str]:
    since = (f", first seen {_day(a['opened_at'])}"
             if a["opened_at"] and a["opened_at"][:10] != a["sensed_at"][:10] else "")
    lines = [f"{a['severity'].capitalize()} severity, {a['certainty']}. "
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
    for n, (a, reason) in enumerate(alerts[:MOST_LISTED], 1):
        news = headline(a, reason)
        text.append("\n".join([f"{n}. {news[0].upper()}{news[1:]} "
                               f"({a['method']})", *_standing(a),
                               f"{_base_url()}/alerts/{a['uuid']}"]))
        if n <= MOST_PICTURED:
            pictures |= _pictures(con, a, f"{n}-")
    if len(alerts) > MOST_LISTED:
        text.append(f"And {len(alerts) - MOST_LISTED} more, none of them more severe.")
    return Message(
        id=_digest(f"{a['uuid']}-{reason}" for a, reason in alerts),
        title=f"{first['project_name']}: {len(alerts)} changes. Largest: "
              + headline(*max(alerts, key=lambda x: x[0]["changed_area_m2"])),
        text="\n\n".join(text), pictures=pictures, data=data,
        url=f"{_base_url()}/projects/{first['project_uuid']}")


def _digest(parts) -> str:
    return hashlib.sha256("\n".join(sorted(parts)).encode()).hexdigest()[:32]


def headline(a: dict, told: str | None = None) -> str:
    """What is new about an event, in a few words. ``told`` is what makes it news to the
    person who reads it (see ``alerting.worth_telling``): somebody who has not heard of an
    event yet cannot be told that it has grown."""
    reasons = [told] if told else (a["reason"] or "").split(",")
    size = explain.area(a["changed_area_m2"])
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
        if "channel" not in waiting and waiting.get("attempt", 0) == attempt:
            ids = list(dict.fromkeys([*_events(waiting), *incident_ids]))
            con.execute("UPDATE job SET payload_json=?, available_at=? WHERE id=?",
                        (json.dumps({"incident_ids": ids, "attempt": attempt}),
                         min(due, job["available_at"]), job["id"]))
            return
    db.enqueue(con, "notify", {"incident_ids": list(incident_ids), "attempt": attempt},
               project_id, available_at=due)


def _events(payload: dict) -> list[int]:
    return payload.get("incident_ids") or [payload["incident_id"]]


def _queued(con, project_id: int) -> dict[int, dict]:
    """The messages about events of this site that have not gone out yet."""
    jobs = {j["id"]: json.loads(j["payload_json"]) for j in con.execute(
        "SELECT id, payload_json FROM job WHERE kind='notify' AND project_id=? AND"
        " status IN ('queued','leased')", (project_id,))}
    return {i: payload for i, payload in jobs.items() if "channel" not in payload}


def awaited(con, project_id: int) -> set[int]:
    """The events somebody still has to be told about."""
    return {i for payload in _queued(con, project_id).values() for i in _events(payload)}


def hand_over(con, project_id: int, incident_id: int, instead_of: list[int]) -> None:
    """An event takes the place of others when past images are scored again. What was still
    to be told about those is then told about this one."""
    for job, payload in _queued(con, project_id).items():
        ids = _events(payload)
        if set(ids) & set(instead_of) and incident_id not in ids:
            con.execute("UPDATE job SET payload_json=? WHERE id=?", (json.dumps(
                {**payload, "incident_ids": [*ids, incident_id]}), job))


@handler("notify")
def deliver(con, job, payload) -> dict:
    """Bring every channel up to date about these events. While there is none, they wait:
    whoever switches one off because it is broken wants to hear by another."""
    if "channel" in payload:
        return _once_more(con, payload)
    if job is not None:
        if con.execute("SELECT 1 FROM project WHERE id=? AND status='deleted'",
                       (job["project_id"],)).fetchone():
            return {"sent": []}         # deleted while its last image was being scored
        payload = _with_what_else_is_due(con, job, payload)
    attempt, latest = payload.get("attempt", 0), {}
    for incident_id in _events(payload):
        alerts = alerting.alerts(con, incident_id)
        if alerts:                      # else replaced by a newer result: nothing to say
            latest[incident_id] = alerts[0]["id"]
    if not latest:
        return {"sent": []}
    sent, failed = [], {}
    waits: dict[int, str] = {}
    unsent: set[int] = set()
    for name, cfg in (enabled() or {NOBODY: {}}).items():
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
        if name == NOBODY:
            unsent |= news.keys()
            for d in news.values():
                _note(con, d["alert"]["id"], name, "waiting",
                      "no notification channel is switched on")
            continue
        items = [(d["alert"]["uuid"], d["reason"]) for d in news.values()]
        try:
            refused = CHANNELS[name](about(con, items), cfg) or {}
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
            _note(con, d["alert"]["id"], name, "sent", d["reason"], _not_to(refused))
        _got_out(con, name, refused, {"items": items})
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


def _with_what_else_is_due(con, job, payload: dict) -> dict:
    """A site sends one message, also when some of it has waited longer than the rest."""
    with db.transaction(con):
        due = {r["id"] for r in con.execute(
            "SELECT id FROM job WHERE kind='notify' AND project_id=? AND status='queued' AND"
            " available_at<=? AND id!=?", (job["project_id"], db.now(), job["id"]))}
        others = {i: p for i, p in _queued(con, job["project_id"]).items() if i in due}
        if others:
            ids = [i for p in (payload, *others.values()) for i in _events(p)]
            payload = {"incident_ids": list(dict.fromkeys(ids)),
                       "attempt": min(p.get("attempt", 0) for p in (payload, *others.values()))}
            con.execute("UPDATE job SET payload_json=? WHERE id=?",
                        (json.dumps(payload), job["id"]))
            con.executemany("DELETE FROM job WHERE id=?", [(i,) for i in others])
    return payload


def _wait(failures: int) -> int:
    return RETRY_AFTER[min(failures, len(RETRY_AFTER) - 1)]


def _broken(con, name: str, error: str) -> None:
    db.condition(con, "NOTIFICATION_FAILED", "error",
                 f"Alerts are not getting through by {name}: {error}.", key=name)


def _got_out(con, name: str, refused: dict[str, str], what: dict, attempt: int = 0) -> None:
    """A channel took a message. Readers who were refused it get ``what`` by themselves
    later, unless the answer was final (one that begins with a 5)."""
    if not refused:
        _works(con, name)
        return
    again = [who for who, why in refused.items() if not why.startswith("5")]
    if attempt + 1 >= FAILURES_TO_REPORT or len(again) < len(refused):
        _broken(con, name, _not_to(refused))
    if again and attempt < len(RETRY_AFTER):
        _later(con, name, {**what, "to": again}, attempt + 1)


def _works(con, name: str) -> None:
    if db.resolve(con, None, "NOTIFICATION_FAILED", key=name):
        hurry(con)


def hurry(con) -> None:
    """A channel may work again. What has been waiting for one goes out now, not in up to
    twelve hours."""
    global _not_before
    _not_before = 0.0
    _forget_those_switched_off(con)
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
            refused = CHANNELS[name](message, cfg) or {}
        except Exception as e:  # noqa: BLE001
            failed[name] = _why(e)
            log.warning("message about Snitch failed", extra={"extra": {
                "channel": name, "error": failed[name]}})
        else:
            _got_out(con, name, refused, {"message": asdict(message)})
            sent.append(name)
    if sent:
        _misses = 0
        for name in failed:
            _later(con, name, {"message": asdict(message)}, 1)
    elif failed:
        _misses += 1
        _not_before = time.monotonic() + _wait(_misses - 1)
        if _misses >= FAILURES_TO_REPORT:
            for name, error in failed.items():
                _broken(con, name, error)
    return sent


def _later(con, name: str, what: dict, attempt: int) -> None:
    at = datetime.now(timezone.utc) + timedelta(seconds=_wait(attempt - 1))
    db.enqueue(con, "notify", {**what, "channel": name, "attempt": attempt},
               available_at=at.isoformat(timespec="seconds"))


def _once_more(con, payload) -> dict:
    """A message others already have, for the one channel that did not take it or for those
    of its readers who were refused (``to``). So this one is given up when it keeps failing,
    but not in silence."""
    name, attempt = payload["channel"], payload["attempt"]
    cfg = enabled().get(name)
    what = {k: payload[k] for k in ("message", "items", "to") if k in payload}
    if "items" in what:
        what["items"] = [i for i in what["items"] if _still_news(con, i[0])]
    if cfg is None or not (what.get("items") or "message" in what):
        return {"sent": []}
    try:
        message = (Message(**what["message"]) if "message" in what
                   else about(con, what["items"]))
        refused = CHANNELS[name](message, {**cfg, "to": what["to"]} if "to" in what
                                 else cfg) or {}
    except Exception as e:  # noqa: BLE001
        if attempt + 1 >= FAILURES_TO_REPORT:
            _broken(con, name, _why(e))
        if attempt < len(RETRY_AFTER):
            _later(con, name, what, attempt + 1)
        return {"sent": [], "failed": {name: _why(e)}}
    for uuid, reason in what.get("items", []):
        _note(con, con.execute("SELECT id FROM alert WHERE uuid=?", (uuid,)).fetchone()["id"],
              name, "sent", reason, _not_to(refused))
    _got_out(con, name, refused, what, attempt)
    return {"sent": [name]}


def _still_news(con, alert_uuid: str) -> bool:
    return bool(con.execute(
        "SELECT 1 FROM alert JOIN incident i ON i.id=alert.incident_id JOIN project p"
        " ON p.id=alert.project_id WHERE alert.uuid=? AND i.user_status='new'"
        f" AND p.status!='deleted' AND {db.live_alert()}", (alert_uuid,)).fetchone())


def problems(con) -> list[str]:
    """Send one message about everything that has gone wrong and stayed wrong. Called every
    minute by both processes."""
    _forget_those_switched_off(con)
    if (time.monotonic() < _not_before or not enabled()
            or not config.get("alerts.notify_problems", True) or not _untold(con)):
        return []
    with _my_turn(con) as mine:
        rows = _untold(con) if mine else []         # the other one may have said it by now
        if not rows:
            return []
        at, sent = db.now(), _broadcast(con, _trouble(con, rows))
        if sent:
            con.executemany("UPDATE diagnostic SET notified_at=? WHERE id=?",
                            [(at, r["id"]) for r in rows])
        return sent


def _untold(con) -> list:
    """What has lasted long enough to be told. It is told again when it has lasted another
    week, and at once if it comes back after a day without it. Something that comes and goes
    is told once a week."""
    now = datetime.now(timezone.utc)
    iso = lambda d: d.isoformat(timespec="seconds")
    same = ("x.code=d.code AND x.project_id IS d.project_id AND json_extract(x.detail_json,"
            " '$.key') IS json_extract(d.detail_json, '$.key')")
    return con.execute(
        "SELECT d.* FROM diagnostic d WHERE d.resolved_at IS NULL AND d.severity='error'"
        " AND d.occurred_at<=:before AND COALESCE(d.last_seen_at, d.occurred_at)>=:recent"
        " AND (d.project_id IS NULL OR d.project_id IN"
        "      (SELECT id FROM project WHERE status='active'))"
        f" AND (NOT EXISTS (SELECT 1 FROM diagnostic x WHERE {same} AND"
        "                   x.notified_at>:again)"
        f"      OR d.notified_at IS NULL AND NOT EXISTS (SELECT 1 FROM diagnostic x WHERE"
        f"         {same} AND x.id!=d.id AND"
        "          julianday(x.resolved_at)>julianday(d.occurred_at)-:over)) ORDER BY d.id",
        {"before": iso(now - PROBLEM_AFTER), "recent": iso(now - timedelta(days=2)),
         "again": iso(now - PROBLEM_AGAIN), "over": PROBLEM_OVER / timedelta(days=1)}
    ).fetchall()


def off_the_record(code: str, message: str) -> list[str]:
    """Say something that cannot be written down, because there is no room left to write. Only
    this process knows that it has been said, so after a restart it is said again."""
    if time.monotonic() < _said.get(code, 0.0):
        return []
    m = Message(id=f"problem-{code}-{db.now()[:10]}", title="Snitch needs attention",
                text=f"{message} Nothing can be recorded any more, so no site is being watched. "
                     f"{explain.DIAGNOSTICS[code][1]}", url=_base_url() + "/",
                data={"type": "problem", "problems": [
                    {"code": code, "message": message, "since": None, "project": None}]})
    sent = []
    for name, cfg in enabled().items():
        try:
            CHANNELS[name](m, cfg)
            sent.append(name)
        except Exception as e:  # noqa: BLE001
            log.warning("message about Snitch failed", extra={"extra": {
                "channel": name, "error": _why(e)}})
    _said[code] = time.monotonic() + (PROBLEM_AGAIN.total_seconds() if sent else RETRY_AFTER[2])
    return sent


#: When each of these may be said again.
_said: dict[str, float] = {}


@contextlib.contextmanager
def _my_turn(con):
    """Both processes want to speak about Snitch, and one message is enough. Whoever has the
    turn keeps it until what was said is on record. If it dies before that, the other has
    the turn after half an hour, and says it."""
    now = datetime.now(timezone.utc)
    con.execute("INSERT OR IGNORE INTO heartbeat(name, at) VALUES (?, '')", (_TURN,))
    mine = con.execute("UPDATE heartbeat SET at=? WHERE name=? AND at<?", (
        now.isoformat(timespec="seconds"), _TURN,
        (now - timedelta(minutes=30)).isoformat(timespec="seconds"))).rowcount
    try:
        yield bool(mine)
    finally:
        if mine:
            con.execute("UPDATE heartbeat SET at='' WHERE name=?", (_TURN,))


_TURN = "speaking"


def _forget_those_switched_off(con) -> None:
    """A channel nobody uses any more is no problem."""
    on = enabled()
    for r in con.execute("SELECT DISTINCT json_extract(detail_json, '$.key') key FROM"
                         " diagnostic WHERE code='NOTIFICATION_FAILED' AND"
                         " resolved_at IS NULL").fetchall():
        if r["key"] not in on:
            db.resolve(con, None, "NOTIFICATION_FAILED", key=r["key"])


def _trouble(con, rows) -> Message:
    names = {r["id"]: r for r in con.execute("SELECT id, uuid, name FROM project")}
    items = []
    for r in rows:
        site = names.get(r["project_id"])
        remedy = json.loads(r["detail_json"] or "{}").get("remedy", "")
        still = f"This has been so since {r['occurred_at'][:10]}." if r["notified_at"] else ""
        items.append(f"{site['name']}: " if site else "")
        items[-1] += _in_words(" ".join(x for x in (r["message"], still, remedy) if x))
    sites = {r["project_id"] for r in rows}
    only = names.get(next(iter(sites))) if len(sites) == 1 else None
    title = (f"{only['name']} is not being watched properly" if only else
             "Snitch needs attention")
    if only and {r["code"] for r in rows} == {"TOO_DARK_TO_TELL"}:      # it may be the flood
        what = explain.problem_title("TOO_DARK_TO_TELL")
        title = f"{only['name']}: {what[:1].lower()}{what[1:]}"
    text = items[0] if len(items) == 1 else "\n".join(f"• {i}" for i in items)
    return Message(
        id="problem-" + _digest(f"{r['id']} {r['notified_at']}" for r in rows),
        title=title, text=text,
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
    con.execute("INSERT OR IGNORE INTO heartbeat(name, at) VALUES (?,?)", (_LIFE, db.now()))

    def due() -> bool:
        last = con.execute("SELECT at FROM heartbeat WHERE name=?", (_LIFE,)).fetchone()["at"]
        return datetime.now(timezone.utc) - datetime.fromisoformat(last) >= \
            timedelta(days=every)
    if not due():
        return []
    with _my_turn(con) as mine:
        if not mine or not due():
            return []
        at, message = db.now(), _still_watching(con, every)
        sent = _broadcast(con, message) if message else []
        if sent or message is None:
            con.execute("UPDATE heartbeat SET at=? WHERE name=?", (at, _LIFE))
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
    title = (f"Your site is {'' if well else 'not '}being watched" if n == 1 else
             f"All {n} sites are being watched" if len(well) == n else
             f"None of the {n} sites is being watched" if not well else
             f"{len(well)} of {n} sites {'is' if len(well) == 1 else 'are'} being watched")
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
        refused = CHANNELS[name](message, cfg)
    except Exception as e:  # noqa: BLE001
        return _why(e)
    if refused:
        return _not_to(refused)
    db.resolve(con, None, "NOTIFICATION_FAILED", key=name)
    hurry(con)
    return None
