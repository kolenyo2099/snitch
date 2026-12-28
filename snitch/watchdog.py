"""Who watches the monitor. A worker that died and a site where nothing happens look the
same from outside, so the two processes keep an eye on each other: the API notices a dead
worker, the worker notices that nobody is scheduling checks any more."""
from __future__ import annotations
import json
import shutil
import time
from datetime import datetime, timedelta, timezone

from . import config, db, notify, worker

#: Neither process is ever silent this long while it works.
SILENT = timedelta(minutes=10)
#: Every long job reports its progress scene by scene. This long without a word is a hang.
STUCK = timedelta(hours=3)
#: Below this, new images can no longer be stored.
MIN_FREE_BYTES = 1_000_000_000
#: Finished jobs are of no interest after this; what they did is in the history.
KEEP_JOBS = timedelta(days=30)

_started = time.monotonic()

_OTHER = {
    "api": ("worker", "WORKER_DOWN", "The background worker is not running, so new images "
                                     "are not being looked at and no alert can be sent."),
    "worker": ("api", "SCHEDULER_DOWN", "The Snitch server is not running, so nothing is "
                                        "checking for new images."),
}


def tick(con, me: str) -> None:
    """Called every minute or so by both processes. Every step is safe to do twice."""
    before = _beat_of(con, me)
    db.beat(con, me)
    other, code, message = _OTHER[me]
    if _silence(con, other, before) > SILENT:
        db.condition(con, code, "error", message)
    else:
        db.resolve(con, None, code)
    _check_stuck(con)
    db.reap(con)
    _check_disk(con)
    con.execute("DELETE FROM job WHERE status='done' AND updated_at<?",
                (_iso(_now() - KEEP_JOBS),))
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
    free = shutil.disk_usage(config.data_dir()).free
    if free < MIN_FREE_BYTES:
        db.condition(con, "DISK_LOW", "error",
                     f"Only {free / 1e9:.1f} GB of disk space is left where Snitch keeps "
                     "its data.")
    else:
        db.resolve(con, None, "DISK_LOW")


def _beat_of(con, name: str) -> datetime | None:
    row = con.execute("SELECT at FROM heartbeat WHERE name=?", (name,)).fetchone()
    return datetime.fromisoformat(row["at"]) if row else None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")
