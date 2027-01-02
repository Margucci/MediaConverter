"""Background workers that run queued jobs."""
from __future__ import annotations

import datetime as dt
import os
import threading
import time

from . import appbackup, catalog, config, eta, learn, locations, recheck, scanner, serious, storage, update
from .log import log
from .pipeline import Failed, HealthCheck, Pipeline, Skip, check_supported, purge_leftovers
from .probe import probe
from .redact import quote
from .tools import Cancelled, Work

# How many analyzed files may wait for the encoder, and how many finished encodes may wait for
# verification. One file encodes and one is verified at a time; a stage pauses when the line after
# it is full. Set by the owner on 2026-12-23 ("5 in each queue").
ENCODE_QUEUE = 5
CLEAN_EVERY = 3600        # seconds between two clean-ups of old backups (only when the setting is on)
VERIFY_QUEUE = 5

# Settings that decide whether a waiting file would be skipped outright. A change makes the queue look again.
ESTIMATE_BASIS = ("codec", "skip_same_codec")
OTHER_WORK_WAIT = 2 * 3600.0   # seconds a trial that ran out of video memory waits for another file's step to end
FINISH_EVERY = 60.0            # seconds between two workings-out of when the queue will be done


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
            "bpp": round(learn.bits_per_pixel(info.video_bitrate, info.width, info.height, info.fps), 5), "fps": round(float(info.fps or 0), 3)}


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
        self._works: dict[int, Work] = {}               # job id -> its processes, for pause and resume
        # Where each running job is: "search" (analysis and the sample search), "encode_wait", "encode",
        # "verify_wait" or "verify". A job is in "search" until it asks for the encoder.
        self._stage: dict[int, str] = {}
        self._memory_waits: set[int] = set()   # jobs whose sample trial waits for video memory (wait_for_other_work)
        self._frame_rates_done = False
        self._full_range_done = False
        self.finish: dict | None = None                # when the queue will be done (eta.estimate), worked out by the estimate loop
        self._finish_at = self._finish_logged = 0.0
        self._encode_line: list[int] = []               # jobs waiting for the encoder, first in line first
        self._verify_line: list[int] = []               # finished encodes waiting to be verified
        self._thread: threading.Thread | None = None
        self.low_space: dict | None = None              # the place that is below the free space limit, while no new file starts
        self.missing: dict | None = None                # a library folder that is not there (not mounted), while no new file starts
        self.player_files = lambda: ()                  # set by the app: the files open in the side-by-side player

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
        try:
            refiled = self.db.refile_catalog(learn.resolution)
            if refiled:
                log.info("Startup: %d scanned file(s) with a portrait picture filed under the size class of the same picture "
                         "lying on its side", refiled)
        except Exception:
            log.exception("The size classes of scanned files could not be brought up to date")
        try:
            noted = self.db.backfill_backups()
            if noted:
                log.info("Startup: noted %d original(s) that earlier versions moved to the backup folder", noted)
        except Exception:
            log.exception("Earlier backups could not be noted")
        self.db.requeue_interrupted()
        try:
            recheck.run(self.db)
        except Exception:  # a pass over old results must never stop the app from starting
            log.exception("Files judged wrongly by an earlier version could not be queued again")
        try:
            update.ended_by_start(self.db)   # a restart is what "Prepare for update" was waiting for
        except Exception:
            log.exception("Prepare for update could not be ended")
        self._thread = threading.Thread(target=self._loop, name="vc-manager", daemon=True)
        self._thread.start()
        threading.Thread(target=self._estimate_loop, name="vc-estimates", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            for event in self._running.values():
                event.set()
            works = list(self._works.values())
        for work in works:
            work.resume()   # a stopped process cannot end; let it run so it can be stopped for good

    def cancel(self, job_id: int) -> bool:
        with self._lock:
            event, work = self._running.get(job_id), self._works.get(job_id)
        if event:
            event.set()
            if work:
                work.resume()   # a paused job is let go first, or its processes could not act on the cancel
            return True
        job = self.db.get_job(job_id)
        if job and job["status"] == "queued":
            self.db.update_job(job_id, status="cancelled", message="Cancelled", finished=time.time())
            return True
        return False

    def pause(self, job_id: int) -> bool:
        """Stop this file's processes where they are. It keeps its place, so files behind it at the same step wait.

        False when the file is not running. Nothing is written anywhere: a restart forgets the pause,
        as it forgets the work in progress.
        """
        with self._lock:
            work = self._works.get(job_id)
        if work is None:
            return False
        if work.pause():
            log.info("Job %d paused", job_id)
        return True

    def resume(self, job_id: int) -> bool:
        with self._lock:
            work = self._works.get(job_id)
        if work is None:
            return False
        if work.resume():
            log.info("Job %d resumed after %.0f s paused in total", job_id, work.paused_seconds())
        return True

    def paused_ids(self) -> list[int]:
        with self._lock:
            return [job_id for job_id, work in self._works.items() if work.paused]

    def running_ids(self) -> list[int]:
        with self._lock:
            return list(self._running)

    def _loop(self) -> None:
        last_watch = last_clean = 0.0
        while not self._stop.is_set():
            try:
                if time.time() - last_clean > CLEAN_EVERY:
                    last_clean = time.time()
                    self._clean_backups()
                if time.time() - last_watch > 30:
                    last_watch = time.time()
                    scanner.scan_due_watches(self.db)
                    if catalog.due(self.db):   # the library is listed once a day for the Statistics page
                        catalog.start_scan(self.db)
                    daily = self.db.settings()
                    if appbackup.due(self.db, daily):   # the app's own data, once a day; it runs beside files in work
                        appbackup.runner.start(self.db, daily, "daily")
                settings = self.db.settings()
                serious.follow(self.db, settings)   # a queue that goes on again forgets why it stood
                if self._short_of_space(settings):
                    self._stop.wait(1.0)
                    continue
                if self._location_away():
                    self._stop.wait(5.0)
                    continue
                if update.due(self.db, settings):
                    update.check_soon(self.db)
                # The queue takes files while it is not paused and the schedule allows. A file somebody pressed
                # Start on runs regardless of both. While an update is prepared, nothing new starts at all.
                open_queue = not settings["paused"] and in_schedule(settings)
                if self._room(settings) and not update.preparing(self.db):
                    job = self.db.claim_next(settings["queue_order"], started_only=not open_queue)
                    if job:
                        cancel = threading.Event()
                        with self._lock:
                            self._running[job["id"]] = cancel
                        threading.Thread(target=self._run_job, args=(job, settings, cancel), name=f"vc-job-{job['id']}", daemon=True).start()
                        continue
            except Exception as exc:  # keep the manager alive whatever a single pass does
                log.exception("Queue manager error: %r", exc)
            self._stop.wait(1.0)

    def _clean_backups(self) -> None:
        try:
            settings = self.db.settings()
            if settings["backup_days"] > 0:
                storage.clean_up(self.db, settings, locations.listing(self.db, settings), self.player_files())
        except Exception:
            log.exception("Backup clean-up failed")

    def _short_of_space(self, settings: dict) -> bool:
        """Whether a place the app writes to is below the free space limit. No new file starts while it is."""
        short = storage.low_space(settings)
        was = self.low_space
        self.low_space = short
        if short and not was:
            log.warning("Low space: %s has %.1f GB free, below the limit of %.0f GB. No new file starts until space is free again.",
                        short["path"], short["free"] / storage.GIB, short["limit"] / storage.GIB)
        elif was and not short:
            log.info("Low space: there is room again; the queue goes on")
        return bool(short)

    def location_missing(self, root: str) -> None:
        """Told by a job whose source was not there because its whole library folder is missing or empty."""
        if not self.missing:
            self.missing = {"path": root, "since": time.time()}

    def _location_away(self) -> bool:
        """Whether a library folder that went missing is still away. No file starts while it is; the queue goes on by itself."""
        away = self.missing
        if away and not locations.missing_root(os.path.join(away["path"], "x")):
            log.info("Library folder %s is back; the queue goes on", quote(away["path"]))
            self.missing = away = None
        return bool(away)

    def _count(self, *stages: str) -> int:
        return sum(1 for job_id in self._running if self._stage.get(job_id, "search") in stages)

    def stages(self) -> dict[int, str]:
        with self._lock:
            return {job_id: self._stage.get(job_id, "search") for job_id in self._running}

    def _room(self, settings: dict) -> bool:
        """Whether another file may start its analysis.

        Analysis and the sample search run ahead of the encoder: as many files at once as the
        setting allows, until ENCODE_QUEUE analyzed files wait for the encoder. Files that are
        encoding, waiting for verification or being verified do not hold a new file back.
        """
        limit = max(1, int(settings["concurrency"]))
        with self._lock:
            searching = self._count("search")
            return searching < limit and searching + self._count("encode_wait") < ENCODE_QUEUE

    def _wait_turn(self, job_id: int, cancel: threading.Event, line: list[int], ready, waiting, front: bool = False) -> float:
        """Stand in `line` until `ready()` lets this job through. Returns the seconds waited.

        `ready()` is called with the lock held, for the job at the head of the line only, and returns
        "" to let it through or the reason it has to wait. `waiting(reason)` is told each new reason.
        """
        started, told = time.time(), None
        with self._lock:
            if job_id not in line:
                line.insert(0, job_id) if front else line.append(job_id)
        try:
            while True:
                with self._lock:
                    reason = ready() if line and line[0] == job_id else "other files are ahead in line"
                    if not reason:
                        line.remove(job_id)
                        return time.time() - started
                if cancel.is_set() or self._stop.is_set():
                    raise Cancelled()
                if reason != told:
                    told = reason
                    waiting(reason)
                time.sleep(0.5)
        finally:
            with self._lock:
                if job_id in line:
                    line.remove(job_id)

    def enter_encode(self, job_id: int, cancel: threading.Event, waiting, space=None, front: bool = False) -> float:
        """Block until this job may encode: the encoder is free, the verification line has room and the
        output folder has space. `space()` returns "" or what is missing; it is not held against a job
        when no other output is waiting, because then nothing will free any. Returns the seconds waited."""
        with self._lock:
            self._stage[job_id] = "encode_wait"

        def ready() -> str:
            if self._count("encode"):
                return "another file is encoding"
            if self._count("verify_wait") >= VERIFY_QUEUE:
                return f"{VERIFY_QUEUE} encoded files are already waiting to be verified"
            short = space() if space else ""
            if short and self._count("verify_wait", "verify"):
                return short
            self._stage[job_id] = "encode"
            return ""

        return self._wait_turn(job_id, cancel, self._encode_line, ready, waiting, front)

    def leave_encode(self, job_id: int) -> None:
        """The encode is finished and its output now waits to be verified."""
        with self._lock:
            self._stage[job_id] = "verify_wait"

    def enter_verify(self, job_id: int, cancel: threading.Event, waiting) -> float:
        def ready() -> str:
            if self._count("verify"):
                return "another file is being verified"
            self._stage[job_id] = "verify"
            return ""

        return self._wait_turn(job_id, cancel, self._verify_line, ready, waiting)

    def wait_for_other_work(self, job_id: int, cancel: threading.Event, limit: float = OTHER_WORK_WAIT) -> float | None:
        """Block until a step of another file that was running when this was called has ended. Returns the seconds waited.

        For a sample trial that ran out of video memory: the files that search, encode or are verified beside it
        hold the rest of the card, and one of them leaving its step frees some. None when no other file is at
        such a step (waiting would free nothing) or when `limit` seconds pass without one ending.

        A file that is itself waiting here holds nothing on the card: its trial has ended. It is not waited
        for, or two searching files would wait on each other until the limit. When such files are all there
        is beside this one, the answer is 0.0: the card is as free as it gets, so the trial runs again at once.
        """
        busy = ("search", "encode", "verify")
        with self._lock:
            beside = {other: self._stage.get(other, "search") for other in self._running if other != job_id}
            beside = {other: stage for other, stage in beside.items() if stage in busy}
            idle = [other for other in beside if other in self._memory_waits]
            beside = {other: stage for other, stage in beside.items() if other not in idle}
            if not beside:
                return 0.0 if idle else None
            self._memory_waits.add(job_id)
        started = time.time()
        try:
            while time.time() - started < limit:
                if cancel.is_set() or self._stop.is_set():
                    raise Cancelled()
                with self._lock:
                    if any(other not in self._running or self._stage.get(other, "search") != stage for other, stage in beside.items()):
                        return time.time() - started
                time.sleep(0.5)
            return None
        finally:
            with self._lock:
                self._memory_waits.discard(job_id)

    def leave_verify(self, job_id: int) -> None:
        """Verification is over. The job either ends or goes back for the encoder (a retry)."""
        with self._lock:
            self._stage[job_id] = "finish"

    def _estimate_loop(self) -> None:
        """Keeps the possible savings on every waiting file, in either queue order.

        The Rundown shows the figure whichever way the queue is ordered; only the order "savings" ranks by it
        (Database.QUEUE_ORDER). Each waiting file's header is read once for it, twenty files a pass.
        """
        outcomes_seen, basis = None, None
        table, table_of = None, None
        while not self._stop.is_set():
            try:
                settings = self.db.settings()
                self._finish_estimate(settings)
                self._frame_rates_once()
                self._full_range_part()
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
                made_from = (count, settings["min_savings_pct"], self.db.meta("learning_since", 0.0), self.db.meta("outcome_fps_filled", False))
                if table is None or made_from != table_of:   # every earlier result is read for it: only when there is a new one
                    table, table_of = learn.saving_table(self.db, settings), made_from
                # New history changes what every waiting file is expected to save, not only the new ones.
                jobs = self.db.waiting(looked_at=True) if count != outcomes_seen else fresh
                outcomes_seen = count
                changes = {}
                for job in jobs:
                    estimate = learn.expected_saving(table, job["facts"], job["source_size"], os.path.dirname(job["path"]))
                    if estimate != job.get("estimate"):
                        changes[job["id"]] = estimate
                if changes:
                    self.db.set_estimates(changes)
                if not fresh:
                    self._stop.wait(2.0)
            except Exception:
                log.exception("Queue estimates could not be updated")
                self._stop.wait(10.0)

    def _frame_rates_once(self) -> None:
        """Once after the update that began to weigh earlier files by frame rate: earlier results get theirs from
        History, and the waiting files' headers are read again for it. Each keeps its figure until then. The note
        of it is the installation's, not the statistics': results restored later from a backup of an older
        version keep no frame rate and count as 24 pictures a second."""
        if self._frame_rates_done or self.db.meta("outcome_fps_filled", False):
            self._frame_rates_done = True
            return
        filled = self.db.fill_outcome_fps()
        again = self.db.read_headers_again()
        self.db.set_meta("outcome_fps_filled", True)
        self._frame_rates_done = True
        if filled or again:
            log.info("Possible savings: %d earlier results were given their frame rate; the headers of %d waiting files are read again", filled, again)

    def _full_range_part(self) -> None:
        """Once after the update that scores full-range video rightly: the files earlier versions kept after a sample
        search have their headers read, twenty a turn of this loop, and the full-range ones run again (recheck.full_range).
        Here and not at startup: it reads files, and the app must not wait for that."""
        if self._full_range_done:
            return
        try:
            self._full_range_done = recheck.full_range(self.db, stop=self._stop)
        except Exception:   # a pass over old results: it must never hold up the figures this loop keeps, nor be tried for ever
            log.exception("Files kept by an earlier version could not be looked at again")
            self._full_range_done = True

    def _finish_estimate(self, settings: dict) -> None:
        """Works out anew, at most once a minute, when the queue will be done (vc/eta.py). Here, not in a request: it reads every waiting row."""
        now = time.time()
        if now - self._finish_at < FINISH_EVERY:
            return
        self._finish_at = now
        try:
            self.finish = eta.estimate(self.db, settings, now)
        except Exception:   # a figure for the page: it must never hold up the possible savings this loop keeps
            log.exception("The queue's finish time could not be estimated")
            self.finish = None
        if self.finish and now - self._finish_logged >= 3600:   # once an hour in the log, so the figure can be held against what happened
            self._finish_logged = now
            steps = self.finish["steps"]
            log.info("Queue finish estimate: %d waiting, %.1f h of search, %.1f h of encode, %.1f h of verification, done in %.1f h (from %d finished files)",
                     self.finish["waiting"], steps["search"] / 3600, steps["encode"] / 3600, steps["verify"] / 3600, self.finish["seconds"] / 3600, self.finish["from"])

    def queue_finish(self, settings: dict) -> dict | None:
        """The estimate the pages show. While the queue is paused the page draws the time that is left and no date:
        nothing says when the queue goes on."""
        found = self.finish
        return None if found is None else {"seconds": found["seconds"], "at": found["at"]}

    def _run_job(self, job: dict, settings: dict, cancel: threading.Event) -> None:
        try:
            runner = (HealthCheck if job.get("kind") == "check" else Pipeline)(self.db, job, settings, cancel, stages=self)
            with self._lock:
                self._works[job["id"]] = runner.work
            runner.run()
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
                self._works.pop(job["id"], None)
                self._stage.pop(job["id"], None)
            if not self._stop.is_set():
                try:
                    # A failure the next file would meet too pauses the queue (the setting "pause_on_serious_error").
                    serious.after(self.db, job["id"], wait=self._stop.wait)
                except Exception:   # a safeguard must never take the queue down with it
                    log.exception("The check after job %d could not be made", job["id"])
