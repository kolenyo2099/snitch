"""Who watches the monitor. A worker that died and a site where nothing happens look the
same from outside, so the two processes keep an eye on each other. Both do the rounds once a
minute: queue the checks that are due, see whether everything goes on, and say so if not."""
from __future__ import annotations
import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

from . import artifacts, db, notify, scheduler, worker
from .log import log

#: Seconds between two rounds.
EVERY = 60
#: Neither process is ever silent this long while it works.
SILENT = timedelta(minutes=10)
#: Every long job reports its progress scene by scene. This long without a word is a hang.
STUCK = timedelta(hours=3)
#: Finished jobs are of no interest after this; what they did is in the history.
KEEP_JOBS = timedelta(days=30)

_started = time.monotonic()

_OTHER = {
    "api": ("worker", "WORKER_DOWN", "The background worker is not running, so new images "
                                     "are not being looked at and no alert can be sent."),
    "worker": ("api", "SERVER_DOWN", "The Snitch server is not running, so its pages cannot be "
                                     "opened. The sites are still being watched, and alerts "
                                     "still go out."),
}

_stop: threading.Event | None = None
#: Since when nothing could be written down for want of space.
_full_since: float | None = None


def start() -> None:
    """Do the server's rounds for as long as it runs."""
    global _stop
    if _stop is None:
        _stop = threading.Event()
        threading.Thread(target=_rounds, args=(_stop,), name="watchdog", daemon=True).start()


def stop() -> None:
    global _stop
    if _stop is not None:
        _stop.set()
        _stop = None


def _rounds(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            con = db.connect()
            try:
                tick(con, "api")
            finally:
                con.close()
        except Exception:  # noqa: BLE001 - the next round may go better
            log.error("watchdog error", exc_info=True)
        stop.wait(EVERY)


def tick(con, me: str) -> None:
    """One round, by the ``api`` or the ``worker``. Every step is safe to do twice."""
    global _full_since
    try:
        _look_after(con, me)
        _full_since = None
    except sqlite3.OperationalError:
        message = artifacts.too_little_room()
        if message and me == "worker":      # not even that can be written down
            _full_since = _full_since or time.monotonic()
            if time.monotonic() - _full_since >= notify.PROBLEM_AFTER.total_seconds():
                notify.off_the_record("DISK_LOW", message)
        raise


def _look_after(con, me: str) -> None:
    before = _beat_of(con, me)
    db.beat(con, me)
    scheduler.queue_due(con)
    other, code, message = _OTHER[me]
    if _silence(con, other, before) > SILENT:
        db.condition(con, code, "error", message)
    else:
        db.resolve(con, None, code)
    db.resolve(con, None, _OTHER[other][1])     # whoever says this is alive
    _check_stuck(con)
    db.reap(con)
    _check_disk(con)
    # The last check of a site says when the next one is due.
    con.execute("DELETE FROM job WHERE status='done' AND updated_at<? AND NOT (kind='poll' AND"
                " id IN (SELECT MAX(id) FROM job WHERE kind='poll' AND status='done'"
                "        GROUP BY project_id, json_extract(payload_json, '$.methodology_id')"
                " IS NULL))", (_iso(_now() - KEEP_JOBS),))
    notify.problems(con)
    notify.sign_of_life(con)


def _silence(con, other: str, my_last_beat: datetime | None) -> timedelta:
    """How long the other had been quiet when this process last looked. Measured from
    there and not from now, because after a laptop wakes up both have been quiet for
    hours and neither is broken."""
    theirs = _beat_of(con, other)
    if theirs is None:
        return timedelta(seconds=time.monotonic() - _started)
    return (my_last_beat or theirs) - theirs


def _check_stuck(con) -> None:
    job = con.execute("SELECT kind, payload_json, updated_at FROM job WHERE status='leased'"
                      " AND lease_expires_at>=? AND updated_at<? ORDER BY updated_at",
                      (db.now(), _iso(_now() - STUCK))).fetchone()
    if job:
        db.condition(con, "WORKER_STUCK", "error",
                     "The background worker has not got any further since "
                     f"{job['updated_at'][:16].replace('T', ' ')} UTC, so everything else is "
                     f"waiting. It is busy with this: "
                     f"{worker.doing(job['kind'], json.loads(job['payload_json']))}.")
    else:
        db.resolve(con, None, "WORKER_STUCK")


def _check_disk(con) -> None:
    message = artifacts.too_little_room()
    if message:
        db.condition(con, "DISK_LOW", "error", message)
    else:
        db.resolve(con, None, "DISK_LOW")


def _beat_of(con, name: str) -> datetime | None:
    row = con.execute("SELECT at FROM heartbeat WHERE name=?", (name,)).fetchone()
    return datetime.fromisoformat(row["at"]) if row else None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")
