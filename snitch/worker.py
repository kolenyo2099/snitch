"""Job runner. Leases one job at a time from SQLite and dispatches it."""
from __future__ import annotations
import json, signal, threading, time, traceback

from . import db
from .log import log

HANDLERS: dict[str, callable] = {}


class StopWorker(BaseException):
    """Raised in the main thread by SIGTERM/SIGINT. Python delivers it at the next
    bytecode boundary, so a job in flight is abandoned between scenes or requests
    instead of holding the container until SIGKILL — and it is re-queued, not
    failed, so the next worker picks it up from the queue rather than the retry
    budget paying for a deploy.

    Not an ``Exception``: the long jobs catch those per scene and carry on, which would
    turn "please stop" into "that scene failed"."""


class Reported(RuntimeError):
    """The cause is already on record as a diagnostic its reader can act on. The job still
    fails and is retried, but a second message saying that a job failed would only bury
    the first."""


class NobodyAsks(Exception):
    """The site has been deleted while this job was at work for it. That ends it, and nothing has
    failed."""


def _keep_alive(job_id: int, kind: str, stop: threading.Event,
                interval: float = db.LEASE_SECONDS / 5) -> None:
    """Keep a running job's lease fresh. A lease that expires while its job is still
    executing gets reclaimed by the next worker and run a second time — duplicated
    backtests, alerts and notifications. Handlers that report progress already extend
    the lease through db.progress(); this covers the stretches that do not."""
    while not stop.wait(interval):
        try:
            con = db.connect()
            try:
                con.execute("UPDATE job SET lease_expires_at=? WHERE id=?"
                            " AND status='leased'", (db._lease_expires(), job_id))
                db.beat(con, "worker", kind)
            finally:
                con.close()
        except Exception:  # noqa: BLE001
            log.warning("lease renewal failed", extra={"extra": {"job": job_id}})


def handler(kind: str):
    def deco(fn):
        HANDLERS[kind] = fn
        return fn
    return deco


@handler("noop")
def _noop(con, job, payload):
    """Shows that the queue works, without any imagery."""
    return {"echo": payload}


def _load_handlers():
    from . import notify, photographs, pipeline
    HANDLERS.update({
        "poll": pipeline.poll,
        "baseline": pipeline.fit_baseline,
        "run": pipeline.run_scene,
        "backtest": pipeline.backtest,
        "reanalyse": pipeline.reanalyse,
        "notify": notify.deliver,
        "photographs": photographs.find,
    })


def run_one(con, kinds: tuple[str, ...] | None = None, within=None) -> bool:
    """Lease and execute a single job. Returns False when nothing is due. ``within`` is the job
    that lets others through."""
    job = db.lease(con, kinds=kinds, within=within)
    if job is None:
        return False
    payload = json.loads(job["payload_json"])
    fn = HANDLERS.get(job["kind"])
    if fn is None:
        _load_handlers()  # safe for callers that use run_one() without main()
        fn = HANDLERS.get(job["kind"])
    done = threading.Event()
    threading.Thread(target=_keep_alive, args=(job["id"], job["kind"], done),
                     daemon=True).start()
    about = {"job": job["id"], "kind": job["kind"]}
    try:
        if fn is None:
            raise KeyError(f"no handler for job kind {job['kind']!r}")
        fn(con, job, payload)
        db.finish(con, job["id"])
        db.resolve(con, job["project_id"], "RUN_FAILED",
                   key=db.work_key(job["kind"], payload))
        log.info("job done", extra={"extra": about})
    except StopWorker:
        _rollback(con)              # never leave a half-open transaction behind
        db.requeue(con, job["id"])
        log.info("job requeued for shutdown", extra={"extra": about})
        raise
    except NobodyAsks:
        _rollback(con)
        db.finish(con, job["id"])
        log.info("job dropped, its site is gone", extra={"extra": about})
    except Exception as e:
        _rollback(con)
        err = traceback.format_exc()
        status = db.finish(con, job["id"], error=err)
        log.error("job failed", extra={"extra": {**about, "error": str(e)}})
        # A check is made again until it works. That it has not for an hour is worth saying.
        if (status == "failed" or job["attempts"] > len(db.PAUSES)) \
                and not isinstance(e, Reported):
            by_hand = {"remedy": "Nothing to do. Snitch tries again with the next check of this "
                                 "site, and goes on with what it learned before until then."} \
                if payload.get("relearn") else \
                {"remedy": "Start it again in the settings of this site."} \
                if job["kind"] in ("backtest", "reanalyse") else {}
            db.gave_up(con, job, f"{doing(job['kind'], payload)} failed: {in_a_line(err)}",
                       {"traceback": err, **by_hand})
    finally:
        done.set()
    return True


def in_a_line(trouble: str) -> str:
    """What a traceback comes to. What Snitch raises itself is a sentence. Anything else needs
    its name, too: "KeyError: 'B04'" says more than "'B04'"."""
    return trouble.strip().splitlines()[-1].removeprefix("RuntimeError: ").removeprefix(
        "ValueError: ").removeprefix(f"{__name__}.Reported: ")


def doing(kind: str, payload: dict) -> str:
    """The job in the words its reader would use."""
    if kind == "run":
        at = payload.get("item", {}).get("properties", {}).get("datetime", "")[:10]
        return f"Scoring the image of {at}" if at else "Scoring an image"
    return {"poll": "Checking for new images", "baseline": "Learning what is normal",
            "backtest": "Looking back at past images",
            "reanalyse": "Scoring past images again",
            "photographs": "Looking for photographs",
            "notify": "Sending a notification"}.get(kind, f"Job {kind}")


def _rollback(con) -> None:
    try:
        con.rollback()
    except Exception:  # noqa: BLE001
        pass


def main(poll_seconds: float = 2.0):
    from . import notify, watchdog
    _load_handlers()
    con = db.connect()

    def _stop(signum, _frame):
        raise StopWorker(f"signal {signum}")
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    log.info("worker started", extra={"extra": {"handlers": sorted(HANDLERS)}})
    notify.hurry(con)                   # whoever corrects a password in a file restarts it
    due = 0.0
    while True:
        try:
            if time.monotonic() >= due:         # and if that fails, the work goes on
                due = time.monotonic() + watchdog.EVERY
                watchdog.tick(con, "worker")
            if not run_one(con):
                time.sleep(poll_seconds)
        except StopWorker:
            break
        except Exception:
            _rollback(con)
            log.error("worker loop error", exc_info=True)
            time.sleep(poll_seconds)
    log.info("worker stopped")


if __name__ == "__main__":
    # ``python -m`` runs this file as ``__main__`` while every other module imports it as
    # ``snitch.worker``: two copies, with two sets of handlers and two StopWorker classes
    # that do not recognise each other. Run the shared one.
    from snitch.worker import main as run
    run()
