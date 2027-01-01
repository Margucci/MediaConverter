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
"""
from __future__ import annotations

import os

from . import health
from .log import log

DONE = "recheck_0_13_2"   # note in the database: this has run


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
        db.update_job(job["id"], status="queued", place=None, front=None, start_now=0, progress=0, message="", detail={}, output_size=0, output_path="",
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
