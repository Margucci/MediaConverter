"""The date of a converted file: the original's date plus one minute.

A converted file used to carry the moment of its conversion, so a library sorted by date showed every
converted file as new. Now `Pipeline._place` gives the finished file the date of its original plus
OFFSET seconds (`stamp`): the file still sorts where the original did, and a media server that goes
by a file's date sees that the file is another one than before.

Files converted by earlier versions can be given that date afterwards (`set_one`, `run`), since every
job keeps its source's date. That repair never starts by itself: an Admin tries it on one file and
then runs it on the rest (Settings > Quality and files). It touches only a file that is still exactly as the app
left it (the record of processed files knows its size and date), that no job waits for or works on,
and it brings the app's own records of the file (the record of processed files, the library scan) in
step in the same moment, so the app does not take its own file for a changed one.

Nothing here reads a file's content, and nothing loops over files inside a web request: `run` works in
a thread of its own and `state` gives its progress.
"""
from __future__ import annotations

import os
import stat as stat_module
import threading
import time

from .log import log
from .redact import quote

OFFSET = 60.0          # seconds after the original's date
NEAR = 2.0             # two dates this close are the same (file systems round)
NOTE = "file_dates"    # meta: what the repair did last
SAVE_EVERY = 25        # the running repair notes its progress after this many files

_lock = threading.Lock()
_running: dict = {}    # the repair that runs now: {"total", "seen", "set", "left": {...}, "started", "by"}
_stop = threading.Event()


def target(source_mtime: float, now: float | None = None) -> float | None:
    """The date a converted file gets. Never in the future: the folder scan leaves a file alone that looks as if it were still being written."""
    if not source_mtime or source_mtime <= 0:
        return None
    return min(source_mtime + OFFSET, time.time() if now is None else now)


def stamp(path: str, source) -> float | None:
    """Give the finished file (still under its temporary name) the date of its original plus one minute.
    `source`: the original's os.stat result. Returns the date set, or None when the file system refused (the file keeps today's date)."""
    to = target(source.st_mtime)
    if to is None:
        return None
    try:
        os.utime(path, (source.st_atime, to))
    except OSError:
        return None
    return to


# ---- files converted by earlier versions -----------------------------------------------------------

def _origin(db, job: dict) -> float:
    """The date of the original this job's output goes back to. A file converted a second time (Convert again)
    had a converted file as its source: then the first conversion's source is the original."""
    found, seen = job, 0
    while seen < 5:
        earlier = db.conversion_into(found["path"], found["id"])
        if not earlier:
            break
        found, seen = earlier, seen + 1
    return found.get("source_mtime") or 0.0


def look(db, job: dict, now: float | None = None) -> dict:
    """What the repair would do with this job's file: {"job", "state", "from", "to"}. States: "open" (the date can be set),
    "right" (it has the date already), "gone", "changed" (not as the app left it), "busy" (a job waits for it or works on it),
    "unknown" (no output or no date on record)."""
    out = {"job": job["id"], "state": "unknown", "from": None, "to": None}
    path = job.get("output_path") or ""
    if job.get("kind") != "convert" or job.get("status") != "done" or not path:
        return out
    try:
        st = os.stat(path)
    except OSError:
        return {**out, "state": "gone"}
    if not stat_module.S_ISREG(st.st_mode):
        return {**out, "state": "gone"}
    out["from"] = st.st_mtime
    to = target(_origin(db, job), now)
    if to is None:
        return out
    out["to"] = to
    if abs(st.st_mtime - to) < NEAR:
        return {**out, "state": "right"}
    row = db.ledger_seen(path, st.st_size, st.st_mtime)
    if not row or row.get("outcome") != "converted":
        return {**out, "state": "changed"}
    if db.job_in_line(path):
        return {**out, "state": "busy"}
    return {**out, "state": "open"}


def set_one(db, job: dict, by: str = "", quiet: bool = False) -> dict:
    """Set the date on one converted file, if `look` says it is open. Returns look's answer, with state "set" or "failed" (and "error")."""
    found = look(db, job)
    if found["state"] != "open":
        return found
    path = job["output_path"]
    try:
        st = os.stat(path)
        os.utime(path, (st.st_atime, found["to"]))
        after = os.stat(path)
    except OSError as exc:
        return {**found, "state": "failed", "error": exc.strerror or str(exc)}
    # The app's own records of the file follow in the same moment: without this the folder scan would take
    # the file for a changed one and queue it, and the library scan would read its header again.
    db.file_redated(path, st.st_size, st.st_mtime, after.st_mtime)
    detail = dict(job.get("detail") or {})
    detail["file_date"] = {"set": after.st_mtime, "was": st.st_mtime, "repaired": time.time()}
    db.update_job(job["id"], detail=detail)
    if not quiet:
        log.info("File dates: job %d, %s got the date of its original plus one minute (%s, was %s), asked by %s", job["id"], quote(path),
                 _day(after.st_mtime), _day(st.st_mtime), by)
    return {**found, "state": "set", "to": after.st_mtime}


def _day(at: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(at))


def state(db) -> dict:
    """For the panel: how many converted files have no date on record yet, what runs now and what was done last. Reads no file."""
    with _lock:
        running = dict(_running) if _running else None
    return {"offset": OFFSET, "open": db.conversions_without_date(count=True), "running": running, "last": db.meta(NOTE)}


def try_one(db, by: str, job_id: int | None = None) -> dict:
    """The first step: one file. Without a job number the newest conversion whose date can be set is taken."""
    if job_id is not None:
        job = db.get_job(job_id)
        if not job:
            return {"job": job_id, "state": "unknown"}
        done = set_one(db, job, by)
    else:
        done = {"job": None, "state": "none"}
        for found in reversed(db.conversions_without_date()):   # newest first
            job = db.get_job(found)
            done = set_one(db, job, by) if job else done
            if done["state"] in ("set", "failed"):
                break
            if job and done["state"] in ("right", "gone", "changed", "unknown"):
                _settle(db, job, done)
    if done["state"] == "set":
        note = dict(db.meta(NOTE) or {})
        note["tried"] = {"job": done["job"], "from": done["from"], "to": done["to"], "at": time.time(), "by": by}
        db.set_meta(NOTE, note)
    return done


def _settle(db, job: dict, found: dict) -> None:
    """Note on the job that its file needs no date or cannot get one, so it is not counted as open again."""
    detail = dict(job.get("detail") or {})
    detail["file_date"] = {"left": found["state"], "looked": time.time()}
    db.update_job(job["id"], detail=detail)


def run(db, by: str) -> bool:
    """The second step: every other converted file, in a thread of its own. False when a repair runs already."""
    with _lock:
        if _running:
            return False
        _running.update({"total": 0, "seen": 0, "set": 0, "left": {}, "started": time.time(), "by": by})
    _stop.clear()
    threading.Thread(target=_work, args=(db, by), name="file-dates", daemon=True).start()
    return True


def stop() -> None:
    _stop.set()


def _work(db, by: str) -> None:
    try:
        ids = db.conversions_without_date()
        with _lock:
            _running["total"] = len(ids)
        for job_id in ids:
            if _stop.is_set():
                break
            job = db.get_job(job_id)
            done = set_one(db, job, by, quiet=True) if job else {"state": "unknown"}
            if job and done["state"] in ("right", "gone", "changed", "unknown"):
                _settle(db, job, done)
            with _lock:
                _running["seen"] += 1
                if done["state"] == "set":
                    _running["set"] += 1
                else:
                    _running["left"][done["state"]] = _running["left"].get(done["state"], 0) + 1
    except Exception:
        log.exception("File dates: the repair stopped")
    finally:
        with _lock:
            result = dict(_running)
            _running.clear()
        result["finished"] = time.time()
        result["stopped"] = _stop.is_set()
        note = dict(db.meta(NOTE) or {})
        note["run"] = result
        try:
            db.set_meta(NOTE, note)
        except Exception:
            pass
        left = ", ".join(f"{n} {WHY.get(k, k)}" for k, n in sorted(result["left"].items())) or "none"
        log.info("File dates: %d of %d converted file(s) got the date of their original plus one minute, asked by %s. Left as they are: %s%s",
                 result["set"], result["total"], by, left, ". Stopped before the end" if result["stopped"] else "")


WHY = {"right": "had the date already", "gone": "no longer there", "changed": "changed since the app made them",
       "busy": "waiting for a job or in work", "unknown": "without a date on record", "failed": "refused by the file system"}
