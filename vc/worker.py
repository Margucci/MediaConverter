"""Background workers that run queued jobs."""
from __future__ import annotations

import datetime as dt
import threading
import time

from . import config, learn, scanner
from .log import log
from .pipeline import Failed, HealthCheck, Pipeline, Skip, check_supported, purge_leftovers
from .probe import probe
from .tools import Cancelled

# Settings that decide whether a waiting file would be skipped outright. A change makes the queue look again.
ESTIMATE_BASIS = ("codec", "dynamic_hdr", "skip_transcoded", "skip_same_codec", "same_codec_min_bpp")


def look(job: dict, settings: dict) -> dict:
    """What the queue needs to know about a waiting file to rank it. Reads the header only."""
    s = {**settings, **{k: v for k, v in job["options"].items() if k in config.DEFAULTS}}
    try:
        info = probe(job["path"])
    except Exception as exc:  # the job itself reports the problem when its turn comes
        return {"error": str(exc)[:200]}
    skip = ""
    try:
        check_supported(info, s, job.get("kind") == "test")
    except (Skip, Failed) as exc:
        skip = str(exc)
    return {"codec": info.codec, "width": info.width, "height": info.height, "hdr": info.hdr, "skip": skip,
            "bpp": round(learn.bits_per_pixel(info.video_bitrate, info.width, info.height, info.fps), 5)}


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
        self._encoding: set[int] = set()                # running jobs that have reached the encode stage
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        try:
            purge_leftovers(self.db)
        except Exception:  # cleanup must never stop the app from starting
            log.exception("Startup cleanup failed")
        try:
            # Files finished by earlier versions count in Statistics. They never steer the learned start:
            # the quality settings they ran under are not known, so they are recorded with none.
            unknown = {**self.db.settings(), "vmaf_target": 0, "sample_margin": 0, "vmaf_floor": 0}
            carried = self.db.backfill_outcomes(lambda job: learn.record(self.db, job, unknown))
            if carried:
                log.info("Startup: carried %d earlier result(s) into Statistics", carried)
        except Exception:
            log.exception("Earlier results could not be carried into Statistics")
        self.db.requeue_interrupted()
        self._thread = threading.Thread(target=self._loop, name="vc-manager", daemon=True)
        self._thread.start()
        threading.Thread(target=self._estimate_loop, name="vc-estimates", daemon=True).start()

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
                if self._room(settings) and not settings["paused"] and in_schedule(settings):
                    job = self.db.claim_next(settings["queue_order"])
                    if job:
                        cancel = threading.Event()
                        with self._lock:
                            self._running[job["id"]] = cancel
                        threading.Thread(target=self._run_job, args=(job, settings, cancel), name=f"vc-job-{job['id']}", daemon=True).start()
                        continue
            except Exception as exc:  # keep the manager alive whatever a single pass does
                log.exception("Queue manager error: %r", exc)
            self._stop.wait(1.0)

    def _room(self, settings: dict) -> bool:
        """Whether another file may start.

        Normally as many files run as the concurrency setting allows. With look-ahead on, one more
        may start once every running file has reached its encode stage: it is analyzed and its
        settings are searched in the meantime, then it waits for the encode stage to have room.
        """
        limit = max(1, int(settings["concurrency"]))
        with self._lock:
            if len(self._running) < limit:
                return True
            return bool(settings["lookahead"]) and len(self._running) == limit and len(self._encoding) == limit

    def _enter_encode(self, job_id: int, cancel: threading.Event, waiting) -> float:
        """Block until the encode stage has room for this job. Returns the seconds waited."""
        started, told = time.time(), False
        while True:
            limit = max(1, int(self.db.settings()["concurrency"]))
            with self._lock:
                if len(self._encoding) < limit:
                    self._encoding.add(job_id)
                    return time.time() - started
            if cancel.is_set() or self._stop.is_set():
                raise Cancelled()
            if not told:
                told = True
                waiting()
            time.sleep(0.5)

    def _estimate_loop(self) -> None:
        """Keeps an expected saving on every waiting file while the queue is ordered by it."""
        outcomes_seen, basis = None, None
        while not self._stop.is_set():
            try:
                settings = self.db.settings()
                if settings["queue_order"] != "savings":
                    outcomes_seen = None
                    self._stop.wait(3.0)
                    continue
                now = tuple(settings[k] for k in ESTIMATE_BASIS)
                if basis not in (None, now):
                    self.db.forget_estimates()
                basis = now
                fresh = self.db.waiting(looked_at=False, limit=20)
                for job in fresh:
                    if self._stop.is_set():
                        return
                    job["facts"] = look(job, settings)
                    self.db.update_job(job["id"], facts=job["facts"])
                count = self.db.outcome_count()
                table = learn.saving_table(self.db, settings)
                # New history changes what every waiting file is expected to save, not only the new ones.
                jobs = self.db.waiting(looked_at=True) if count != outcomes_seen else fresh
                outcomes_seen = count
                changes = {}
                for job in jobs:
                    estimate = learn.expected_saving(table, job["facts"], job["source_size"])
                    if estimate != job.get("estimate"):
                        changes[job["id"]] = estimate
                if changes:
                    self.db.set_estimates(changes)
                if not fresh:
                    self._stop.wait(2.0)
            except Exception:
                log.exception("Queue estimates could not be updated")
                self._stop.wait(10.0)

    def _run_job(self, job: dict, settings: dict, cancel: threading.Event) -> None:
        try:
            runner = HealthCheck if job.get("kind") == "check" else Pipeline
            runner(self.db, job, settings, cancel,
                     enter_encode=lambda waiting: self._enter_encode(job["id"], cancel, waiting)).run()
        except Exception as exc:
            log.exception("Job %d stopped by an internal error", job["id"])
            self.db.update_job(job["id"], status="failed", message=f"internal error: {exc!r}", finished=time.time())
        finally:
            if self._stop.is_set():
                # Stopped by a shutdown, not by the user: the file goes back in line for the next start.
                left = self.db.get_job(job["id"])
                if left and left["status"] == "cancelled":
                    self.db.update_job(job["id"], status="queued", progress=0, message="", finished=None)
            with self._lock:
                self._running.pop(job["id"], None)
                self._encoding.discard(job["id"])
