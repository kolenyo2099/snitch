"""When a site is checked.

The project table says how often, and the job table says when it last happened. Once a minute
both processes compare the two and queue what is due (see ``watchdog``). Nothing else has to be
remembered or told: a check that was missed because the computer was off or the database busy is
still due at the next look, and monitoring does not depend on the web server."""
import json
import random
import re
from datetime import datetime, timedelta, timezone

from apscheduler.triggers.cron import CronTrigger

from . import config, db

#: A check this late was missed. It is made at once, without waiting for its turn.
LATE = timedelta(minutes=5)

_DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def _weekdays(text: str) -> str:
    """Cron counts weekdays from Sunday, APScheduler from Monday. Left as numbers, "every
    Monday" would run on Tuesdays."""
    if not re.search(r"\d", text) or re.fullmatch(r"\*/\d+", text):
        return text
    days = []
    for part in text.lower().split(","):
        span, _, step = part.partition("/")
        first, _, last = span.partition("-")
        if not first.isdigit():
            days.append(part)
            continue
        a, b = int(first), int(last or (6 if step else first))
        if not (0 <= a <= 7 and 0 <= b <= 7 and a <= b):
            raise ValueError(f"{part!r} is not a range of weekdays from 0 to 7")
        days += [_DAYS[d % 7] for d in range(a, b + 1, int(step or 1))]
    return ",".join(dict.fromkeys(days))


def trigger(cron: str) -> CronTrigger:
    """A five-field cron expression, in UTC. Raises ValueError if it is not one."""
    fields = cron.split()
    if len(fields) != 5:
        raise ValueError(f"{cron!r} does not have the five fields of a cron schedule")
    return CronTrigger.from_crontab(" ".join([*fields[:4], _weekdays(fields[4])]),
                                    timezone=timezone.utc)


def next_check(con, project) -> str | None:
    """When this site is checked next: a check may be waiting for its moment already."""
    now = datetime.now(timezone.utc)
    waiting = con.execute("SELECT MIN(available_at) t FROM job WHERE kind='poll' AND"
                          " project_id=? AND status='queued'", (project["id"],)).fetchone()["t"]
    if waiting and waiting > _iso(now):
        return waiting
    try:
        due = trigger(project["schedule_cron"]).get_next_fire_time(None, now)
    except ValueError:
        return None
    return _iso(due) if due else None


def check_now(con, project_id: int, methodology_id: int | None = None) -> int:
    """Look for new images as soon as the worker is free: for this method, or for all. A check
    that waits already is brought forward, not doubled. One that is running may be past the
    method that has just been switched on, so another one follows it."""
    for job in con.execute("SELECT id, payload_json FROM job WHERE kind='poll' AND project_id=?"
                           " AND status='queued' ORDER BY id", (project_id,)).fetchall():
        if json.loads(job["payload_json"]).get("methodology_id") in (None, methodology_id):
            con.execute("UPDATE job SET available_at=MIN(available_at,?) WHERE id=?",
                        (db.now(), job["id"]))
            return job["id"]
    return db.enqueue(con, "poll", {"project_id": project_id, **(
        {"methodology_id": methodology_id} if methodology_id else {})}, project_id)


def queue_due(con) -> None:
    """Queue a check of every site where one is due. Safe to do twice."""
    for p in con.execute("SELECT id, schedule_cron FROM project WHERE"
                         " status='active'").fetchall():
        try:
            if not _due(con, p):
                continue
        except ValueError as e:         # one bad schedule must not stop all the others
            db.condition(con, "SCHEDULE_INVALID", "error",
                         f"The schedule {p['schedule_cron']!r} cannot be read, so this site is "
                         f"not being checked: {e}.", project_id=p["id"])
            continue
        with db.transaction(con):
            since = _due(con, p)        # the other process may have been faster
            if not since or db.pending(con, "poll", p["id"], methodology_id=None):
                continue
            now = datetime.now(timezone.utc)
            wait = 0 if now - since > LATE else random.randint(
                0, config.get("scheduler.poll_jitter_minutes", 30))
            db.enqueue(con, "poll", {"project_id": p["id"], "scheduled": True}, p["id"],
                       available_at=_iso(now + timedelta(minutes=wait)))


def _due(con, project) -> datetime | None:
    """Since when a check of this site is due. None if the last one is recent enough."""
    now = datetime.now(timezone.utc)
    last = con.execute("SELECT MAX(created_at) t FROM job WHERE kind='poll' AND project_id=?"
                       " AND json_extract(payload_json, '$.methodology_id') IS NULL"
                       " AND created_at<=?", (project["id"], _iso(now))).fetchone()["t"]
    due = trigger(project["schedule_cron"]).get_next_fire_time(
        None, datetime.fromisoformat(last) + timedelta(seconds=1)
        if last else now - timedelta(days=366))
    return due if due and due <= now else None


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")
