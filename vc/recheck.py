"""Files an earlier version judged wrongly go back in line, once, at the first start of this version.

Two faults of the program (to 0.13.1) ended conversions of files that had nothing wrong with them:

  * "Source is damaged": the quick check read the second line of a harmless ffmpeg notice as damage,
    and a timing complaint of ffmpeg's own making as damage (health.NOT_DAMAGE). The file was kept.
  * "Verification failed: frame times": the listing of the source's picture times had an opening
    picture's time rewritten by ffmpeg (pipeline.SOURCE_LISTING_ORDER). The finished encode was thrown away.

Nobody should have to find those files again. At the first start after the update each such job still in
History is queued again, exactly as its Retry button would do; its entry in the record of files already
processed, its wrong result in Statistics and its entry on the Issues page are removed. Only verdicts that rest on nothing but those faults are touched: a file with any
other damage line, or with another failed check, stays as it is. It runs once (a note in the database),
never raises, and starts nothing by itself: a paused queue stays paused.

A second pass of the same kind (`full_range`): versions to 0.20.0 scored the samples of 8-bit full-range video
against pictures a hair off their own (encoders.ten_bit), so some of those files were kept although a setting
would have passed. The history of such a file does not say how its values were stored, so the header of every
file that was kept after a sample search is read once, in the background and in parts, and those that are
8-bit full range run again, next in line like a Retry. A file this app converted is never among them: the pass
takes only files that ended as a kept original, that are unchanged since (size and time), that got no job
after it, that the record of processed files does not call converted, and that carry no mark of this app.
"""
from __future__ import annotations

import os
import time

from . import health
from .encoders import full_range_8bit
from .log import log
from .probe import probe

DONE = "recheck_0_13_2"   # note in the database: this has run
FULL_RANGE = "recheck_full_range"   # note in the database: where the second pass stands, and what it queued


def wrongly_judged(job: dict) -> str:
    """Why this finished conversion was judged wrongly by an earlier version: "damaged", "frame times" or ""."""
    if job.get("kind", "convert") != "convert":
        return ""
    detail = job.get("detail") or {}
    if job.get("status") == "skipped" and (job.get("message") or "").startswith("Source is damaged") and health.wrongly_damaged(detail.get("health")):
        return "damaged"
    if job.get("status") == "failed":
        failed = [c.get("name") for c in detail.get("checks") or [] if not c.get("ok")]
        times = detail.get("frame_times") or {}
        # Pictures sharing a time are the other, real fault this check finds (times rounded to a grid).
        if failed == ["frame times"] and not times.get("shared"):
            return "frame times"
    return ""


def run(db) -> dict:
    """Queue the wrongly judged files again. Returns how many, by reason; empty when it has run before."""
    if db.meta(DONE):
        return {}
    counts = {"damaged": 0, "frame times": 0}
    busy = db.busy_paths()
    for job in db.finished_conversions(("skipped", "failed")):
        why = wrongly_judged(job)
        if not why or job["path"] in busy:
            continue
        try:
            st = os.stat(job["path"])
        except OSError:
            continue   # moved or deleted since: nothing to check again
        db.forget_last_outcome(job["path"], job["status"])   # Statistics must not go on counting a verdict that was wrong
        db.update_job(job["id"], status="queued", place=None, front=None, again="app", start_now=0, progress=0, message="", detail={}, output_size=0, output_path="",
                      source_size=st.st_size, source_mtime=st.st_mtime, started=None, finished=None)
        db.ledger_forget(job["path"])
        db.resolve_job_issues(job["id"])
        busy.add(job["path"])
        counts[why] += 1
    db.set_meta(DONE, True)
    if counts["damaged"] or counts["frame times"]:
        log.warning("Startup: %d file(s) an earlier version kept as damaged and %d that failed the frame times check were judged "
                    "wrongly by the program. They are queued again.", counts["damaged"], counts["frame times"])
    return {k: v for k, v in counts.items() if v}


def _full_range_again(db, job: dict, busy: set) -> bool:
    """Queue this kept file again if it is 8-bit full-range video the app has not converted. False when it stays as it is."""
    path = job["path"]
    if path in busy or db.later_job(path, job["id"]):
        return False
    try:
        st = os.stat(path)
    except OSError:
        return False   # moved or deleted since
    if st.st_size != job.get("source_size") or abs(st.st_mtime - (job.get("source_mtime") or 0)) > 2:
        return False   # not the file that was judged: it may be a conversion, or anything else
    if (db.ledger_row(path) or {}).get("outcome") == "converted":
        return False
    try:
        info = probe(path)
    except Exception:
        return False   # unreadable now: nothing to gain from another run
    if info.converted_by or not full_range_8bit(info):
        return False
    if not db.retry_job(job["id"], st.st_size, st.st_mtime, by_app=True):   # next in line, in the order found; starts nothing while the queue is paused
        return False
    db.clear_issues_of(path)
    busy.add(path)
    return True


def full_range(db, limit: int = 20, stop=None) -> bool:
    """One part of the pass over files kept after a sample search: reads up to `limit` headers and queues the
    8-bit full-range files among them again. True when the pass is over (now or earlier), False when more is to do.

    Only results from before the first call count, so a file the fixed version kept is not run a second time.
    Where it stands is noted after every part; a restart goes on from there.
    """
    state = db.meta(FULL_RANGE) or {"before": time.time(), "after": 0, "read": 0, "queued": []}
    if state.get("done"):
        return True
    read, busy, over = 0, db.busy_paths(), False
    try:
        while read < limit and not over:
            rows = db.kept_conversions(state["after"], state["before"], 200)
            over = not rows
            for job in rows:
                if read >= limit or (stop is not None and stop.is_set()):
                    return False
                state["after"] = job["id"]
                if not (job.get("detail") or {}).get("search"):
                    continue   # kept before any sample was scored: the fault had no part in it
                read += 1
                state["read"] += 1
                if _full_range_again(db, job, busy):
                    state["queued"].append(job["id"])
        if not over:
            return False
        state["done"] = True
        if state["queued"]:
            log.warning("Full-range video: %d of %d file(s) that earlier versions kept after a sample search are 8-bit full-range video, "
                        "whose samples were scored too low. They run again, next in line: job%s %s",
                        len(state["queued"]), state["read"], "" if len(state["queued"]) == 1 else "s", ", ".join(str(j) for j in state["queued"]))
        elif state["read"]:
            log.info("Full-range video: none of the %d file(s) that earlier versions kept after a sample search is 8-bit full-range video. Nothing is run again.", state["read"])
        return True
    finally:
        db.set_meta(FULL_RANGE, state)
