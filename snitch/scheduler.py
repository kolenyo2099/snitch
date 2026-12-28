"""APScheduler in the api process. It only ever enqueues jobs.

Nothing about it is stored: the project table says what to check and when, and the job
table says when that last happened. Together they also show which checks were missed while
the computer was off, and those are made up for at the next start."""
import random
import re
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from . import config, db, watchdog
from .log import log

_sched: BackgroundScheduler | None = None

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


def _enqueue_poll(project_id: int, delay_minutes: int | None = None):
    if delay_minutes is None:
        delay_minutes = random.randint(
            0, config.get("scheduler.poll_jitter_minutes", 30))
    at = datetime.now(timezone.utc) + timedelta(minutes=delay_minutes)
    con = db.connect()
    try:
        if not db.pending(con, "poll", project_id):
            db.enqueue(con, "poll", {"project_id": project_id, "scheduled": True},
                       project_id, available_at=at.isoformat(timespec="seconds"))
    finally:
        con.close()


def _tick():
    con = db.connect()
    try:
        watchdog.tick(con, "api")
    finally:
        con.close()


def _missed(con, project_id: int, cron: str) -> bool:
    """Was a check due since the last one that happened?"""
    last = con.execute("SELECT MAX(created_at) t FROM job WHERE kind='poll'"
                       " AND project_id=?", (project_id,)).fetchone()["t"]
    if last is None:
        return True
    due = trigger(cron).get_next_fire_time(
        None, datetime.fromisoformat(last) + timedelta(seconds=1))
    return due is not None and due <= datetime.now(timezone.utc)


def start() -> BackgroundScheduler:
    global _sched
    if _sched:
        return _sched
    # A check that comes late is still worth making: a laptop asleep at 03:23 would
    # otherwise never check at all.
    _sched = BackgroundScheduler(timezone=timezone.utc, job_defaults={
        "coalesce": True, "misfire_grace_time": None})
    con = db.connect()
    try:
        for row in con.execute("SELECT id, uuid, schedule_cron FROM project"
                               " WHERE status='active'").fetchall():
            try:
                schedule(row["id"], row["uuid"], row["schedule_cron"])
                if _missed(con, row["id"], row["schedule_cron"]):
                    _enqueue_poll(row["id"], delay_minutes=0)
            except ValueError as e:     # one bad schedule must not stop all the others
                db.condition(con, "SCHEDULE_INVALID", "error",
                             f"The schedule {row['schedule_cron']!r} cannot be read, so "
                             f"this site is not being checked: {e}.", project_id=row["id"])
    finally:
        con.close()
    _sched.add_job(_tick, "interval", minutes=1, id="watchdog",
                   next_run_time=datetime.now(timezone.utc))
    _sched.start()
    log.info("scheduler started")
    return _sched


def shutdown():
    """Stop the scheduler thread so the process can exit (and free the port) instead of
    lingering after uvicorn stops serving."""
    global _sched
    if _sched:
        _sched.shutdown(wait=False)
        _sched = None
        log.info("scheduler stopped")


def schedule(project_id: int, project_uuid: str, cron: str):
    start().add_job(_enqueue_poll, trigger(cron), args=[project_id],
                    id=f"poll:{project_uuid}", replace_existing=True)


def unschedule(project_uuid: str):
    try:
        start().remove_job(f"poll:{project_uuid}")
    except Exception:
        pass


def next_poll(project_uuid: str) -> str | None:
    job = start().get_job(f"poll:{project_uuid}")
    return job.next_run_time.isoformat() if job and job.next_run_time else None
