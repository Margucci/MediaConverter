"""Background workers that run queued jobs."""
from __future__ import annotations

import datetime as dt
import threading
import time

from . import scanner
from .log import log
from .pipeline import Pipeline, purge_leftovers


def in_schedule(settings: dict, now: dt.datetime | None = None) -> bool:
    if not settings["schedule_enabled"]:
        return True
    now = now or dt.datetime.now()
    try:
        start = dt.time.fromisoformat(settings["schedule_start"])
        end = dt.time.fromisoformat(settings["schedule_end"])
    except ValueError:
        return True
    t = now.time()
    return start <= t <= end if start <= end else (t >= start or t <= end)


class Manager:
    def __init__(self, db):
        self.db = db
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._running: dict[int, threading.Event] = {}  # job id -> cancel event
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        try:
            purge_leftovers(self.db)
        except Exception:  # cleanup must never stop the app from starting
            log.exception("Startup cleanup failed")
        self.db.requeue_interrupted()
        self._thread = threading.Thread(target=self._loop, name="vc-manager", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            for event in self._running.values():
                event.set()

    def cancel(self, job_id: int) -> bool:
        with self._lock:
            event = self._running.get(job_id)
        if event:
            event.set()
            return True
        job = self.db.get_job(job_id)
        if job and job["status"] == "queued":
            self.db.update_job(job_id, status="cancelled", message="Cancelled", finished=time.time())
            return True
        return False

    def running_ids(self) -> list[int]:
        with self._lock:
            return list(self._running)

    def _loop(self) -> None:
        last_watch = 0.0
        while not self._stop.is_set():
            try:
                if time.time() - last_watch > 30:
                    last_watch = time.time()
                    scanner.scan_due_watches(self.db)
                settings = self.db.settings()
                with self._lock:
                    free = int(settings["concurrency"]) - len(self._running)
                if free > 0 and not settings["paused"] and in_schedule(settings):
                    job = self.db.claim_next()
                    if job:
                        cancel = threading.Event()
                        with self._lock:
                            self._running[job["id"]] = cancel
                        threading.Thread(target=self._run_job, args=(job, settings, cancel), name=f"vc-job-{job['id']}", daemon=True).start()
                        continue
            except Exception as exc:  # keep the manager alive whatever a single pass does
                log.exception("Queue manager error: %r", exc)
            self._stop.wait(1.0)

    def _run_job(self, job: dict, settings: dict, cancel: threading.Event) -> None:
        try:
            Pipeline(self.db, job, settings, cancel).run()
        except Exception as exc:
            log.exception("Job %d stopped by an internal error", job["id"])
            self.db.update_job(job["id"], status="failed", message=f"internal error: {exc!r}", finished=time.time())
        finally:
            with self._lock:
                self._running.pop(job["id"], None)
