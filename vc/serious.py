"""Pauses the queue when something is wrong that the next file would meet too, and keeps why the queue stands.

A single failed file never pauses anything: its original stays and the queue goes on. The queue is paused,
with the setting `pause_on_serious_error` (on unless switched off), when a file has failed and one of these is
found afterwards:

  storage   a place the app writes to is missing or cannot be written to: the output folder, the backup
            folder for originals, the folder for temporary files, or (Replace original) the folder of the
            file that just failed. Low space and a library folder that is not mounted are not pauses: the
            queue waits for those and goes on by itself (vc/worker.py).
  encoder   the graphics card's encoder, which worked when the app started, fails a test encode GPU_TRIES
            times in a row, or no working encoder is left at all
  repeat    the last IN_A_ROW files that ended all failed, for the same reason

A pause is the "Pause queue" of the page and nothing more: files in work go on, no new one starts, and a person
resumes it. Why the queue stands is kept in the note NOTE, shown on the Queue page, and forgotten when the queue
goes on. The same note carries a pause asked for from outside (vc/monitor.py, `by` = "monitor"), which is a
permission of its own and has nothing to do with the setting here: either works without the other.
"""
from __future__ import annotations

import os
import re
import time

from . import config, folders, hardware, learn
from .encoders import SPECS
from .log import log
from .redact import quote

NOTE = "queue_pause"       # {"by": "app" | "monitor", "kind": ..., "text": ..., "at": seconds}
SINCE = "serious_since"    # files that ended before this time are not counted as "in a row": set when the queue goes on
IN_A_ROW = 3
GPU_TRIES = 3              # test encodes that must all fail before the encoder counts as gone
GPU_WAIT = 15.0            # seconds between two of them: a card that is only full for a moment passes the next one
# Reasons that say something about the one file and come in runs without anything being wrong with the app or the
# machine: a folder deleted while its files waited fails each of them this way.
NOT_COUNTED = frozenset({"Source file gone", "Source changed during conversion"})
KINDS = {"storage": "Storage missing or not writable", "encoder": "The encoder no longer works", "repeat": "The same failure several times in a row",
         "remote": "Asked for by the monitoring agent"}


def _folder(path: str, what: str) -> tuple[str, str] | None:
    """(what is wrong, the path) for a folder that must exist and take files; None when it does."""
    if not os.path.isdir(path):
        return f"The {what} is missing: {path}", path
    if not os.access(path, os.W_OK | os.X_OK):
        return f"The {what} cannot be written to: {path}", path
    return None


def storage_problem(settings: dict, job: dict | None = None) -> tuple[str, str] | None:
    """(text, path) of the first place the app writes to that the next file could not use; None when all are usable."""
    if settings["output_mode"] == "replace":
        backup = str(settings.get("backup_dir") or "").strip()
        if backup:
            problem = folders.problem(backup, "backup folder")
            if problem:
                return problem, backup
        # The new file is written beside the original. A folder that is gone is not judged here: the file then
        # counts as gone, and a library folder that is not mounted holds the queue by itself.
        home = os.path.dirname(job["path"]) if job and job.get("kind") != "test" else ""
        if home and os.path.isdir(home) and not os.access(home, os.W_OK | os.X_OK):
            return f"The library folder cannot be written to: {home}", home
    else:
        output = str(settings.get("output_dir") or "").strip()
        problem = folders.problem(output, "output folder", create=True)
        if problem:
            return problem, output
    return _folder(config.TEMP_DIR, "folder for temporary files")


def encoder_problem(settings: dict, wait=time.sleep) -> str:
    """Why the encoders this queue uses cannot encode any more; "" when one of them can.

    Held against what worked at the start (hardware.detect): a graphics card's encoder that worked then is
    tested again now, up to GPU_TRIES times. An installation that encodes on the CPU has nothing to test.
    """
    names = hardware.pick_encoders(settings["codec"], settings["hardware"])
    if not names:
        return f"No working {settings['codec'].upper()} encoder is left on this system."
    cards = [name for name in names if SPECS[name].vendor != "cpu"]
    if not cards:
        return ""
    error = ""
    for attempt in range(GPU_TRIES):
        if attempt:
            wait(GPU_WAIT)
        for name in cards:
            ok, error = hardware.test_encoder(name)
            if ok:
                return ""
    return f"The graphics card's encoder ({SPECS[cards[-1]].label}) worked when the app started and now fails its test encode {GPU_TRIES} times in a row: {error[:200]}"


def _same(job: dict) -> str:
    """What two failures must share to count as the same: the reason History files them under. A failure no rule
    names is compared by its own text, without its numbers and the names it quotes."""
    reason = learn.reason(job)
    if reason != "Error":
        return reason
    return "Error: " + re.sub(r"\s+", " ", re.sub(r"\"[^\"]*\"|'[^']*'|\d+", "", job.get("message") or ""))[:60].strip()


def repeated(db) -> tuple[str, list[int]] | None:
    """(reason, job numbers) when the last IN_A_ROW files that ended all failed for the same reason; None otherwise."""
    last = db.last_ended(IN_A_ROW, db.meta(SINCE, 0.0))
    if len(last) < IN_A_ROW or any(job["status"] != "failed" for job in last):
        return None
    reasons = {_same(job) for job in last}
    if len(reasons) != 1 or learn.reason(last[0]) in NOT_COUNTED:
        return None
    return learn.reason(last[0]), sorted(job["id"] for job in last)


def pause(db, by: str, kind: str, text: str, now: float | None = None) -> bool:
    """Pause the queue and keep why. False, and nothing changes, when it is paused already: the first reason stands."""
    with db._lock:
        if db.settings()["paused"]:
            return False
        db.update_settings({"paused": True})
        db.set_meta(NOTE, {"by": by, "kind": kind, "text": text, "at": now or time.time()})
    return True


def note(db, settings: dict) -> dict | None:
    """Why the queue stands, for the pages: only while it is paused, and only when the app or the agent paused it."""
    found = db.meta(NOTE) if settings["paused"] else None
    return {**found, "label": KINDS.get(found.get("kind"), "")} if found else None


def follow(db, settings: dict) -> None:
    """Called by the queue's loop: once the queue goes on, the reason of the pause is forgotten and the count of
    failures in a row starts anew."""
    if settings["paused"]:
        return
    found = db.meta(NOTE)
    if found:
        db.forget_meta(NOTE)
        db.set_meta(SINCE, time.time())
        log.info("Queue: it goes on again; the pause of %s is over", time.strftime("%Y-%m-%d %H:%M", time.localtime(found.get("at") or 0)))


def after(db, job_id: int, wait=time.sleep) -> str:
    """Called when a file has ended. Pauses the queue when it failed and something is wrong that the next file
    would meet too. Returns the kind of the pause it made, "" when it made none."""
    settings = db.settings()
    if not settings.get("pause_on_serious_error") or settings["paused"]:
        return ""
    job = db.get_job(job_id)
    if not job or job["status"] != "failed" or job.get("kind") == "test":
        return ""
    found = storage_problem(settings, job)
    if found:
        text, path = found
        if pause(db, "app", "storage", text):
            log.error("Queue paused by the app after job %d failed: %s. No new file starts until someone resumes the queue.",
                      job_id, text.replace(path, quote(path)) if path else text)
            return "storage"
        return ""
    if learn.reason(job) not in NOT_COUNTED:
        problem = encoder_problem(settings, wait)
        if problem:
            if pause(db, "app", "encoder", problem):
                log.error("Queue paused by the app after job %d failed: %s No new file starts until someone resumes the queue.", job_id, problem)
                return "encoder"
            return ""
    again = repeated(db)
    if again:
        reason, ids = again
        text = f"The last {IN_A_ROW} files all failed for the same reason ({reason}): jobs {', '.join(str(i) for i in ids)}."
        if pause(db, "app", "repeat", text):
            log.error("Queue paused by the app: %s No new file starts until someone resumes the queue.", text)
            return "repeat"
    return ""
