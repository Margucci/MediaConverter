"""Find video files to queue, for manual adds and watch folders."""
from __future__ import annotations

import os
import time

from . import config
from .log import log
from .redact import quote

MIN_AGE_SECONDS = 300  # watch folders ignore files still being written


def kept_out(db) -> list[str]:
    """The folders a scan passes over when they lie below the folder it lists: where the app puts its outputs and its backups.

    Without this a backup folder inside a watched folder would have its originals queued again,
    and both would be counted as library files.
    """
    settings = db.settings()
    return sorted({os.path.realpath(f) for f in (settings.get("output_dir", ""), settings.get("backup_dir", "")) if f})


def video_files(path: str, min_age: float = 0.0, leave_out=()):
    """Yield video files under path (or path itself when it is a file).

    Folders named in `leave_out` are passed over when the walk meets them below `path`. A path
    that is such a folder itself, or lies in one, is listed: the owner pointed at it.
    """
    now = time.time()
    leave_out = set(leave_out)
    if os.path.isfile(path):
        if os.path.splitext(path)[1].lower() in config.VIDEO_EXTENSIONS:
            yield path
        return
    for folder, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and not (leave_out and os.path.realpath(os.path.join(folder, d)) in leave_out))
        for name in sorted(files):
            if name.startswith(".") or os.path.splitext(name)[1].lower() not in config.VIDEO_EXTENSIONS:
                continue
            full = os.path.join(folder, name)
            # A link in the library must not lead the converter to a file outside the media folders.
            if os.path.islink(full) and not (config.in_media_roots(full) and os.path.exists(full)):
                continue  # it points elsewhere, or at nothing
            if min_age:
                try:
                    if now - os.path.getmtime(full) < min_age:
                        continue
                except OSError:
                    continue
            yield full


def _processed(db, file: str) -> bool:
    """Whether the file was left out because it was processed before (and not because it is in the queue)."""
    try:
        st = os.stat(file)
    except OSError:
        return False
    return bool(db.ledger_seen(file, st.st_size, st.st_mtime))


def enqueue(db, path: str, options: dict | None = None, min_age: float = 0.0, force: bool = False, kind: str = "convert") -> dict:
    """Queue every eligible file under path. Files already queued or handled are not added again."""
    root = path if os.path.isdir(path) else os.path.dirname(path)
    found = added = processed = 0
    for file in video_files(path, min_age, kept_out(db)):
        found += 1
        if db.add_job(file, root=root, options=options, force=force, kind=kind) is not None:
            added += 1
        elif kind == "convert" and not force and _processed(db, file):
            processed += 1
    return {"found": found, "added": added, "processed": processed}


def scan_due_watches(db) -> None:
    now = time.time()
    for watch in db.watches():
        if not watch["enabled"] or not os.path.isdir(watch["path"]):
            continue
        if watch["last_scan"] and now - watch["last_scan"] < watch["interval_minutes"] * 60:
            continue
        result = enqueue(db, watch["path"], watch["options"], min_age=MIN_AGE_SECONDS)
        if result["added"]:
            log.info("Watch folder %s: %d new file(s) queued", quote(watch["path"]), result["added"])
        db.update_watch(watch["id"], last_scan=now)
