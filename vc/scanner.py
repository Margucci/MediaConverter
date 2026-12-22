"""Find video files to queue, for manual adds and watch folders."""
from __future__ import annotations

import os
import time

from . import config
from .log import log
from .redact import quote

MIN_AGE_SECONDS = 300  # watch folders ignore files still being written


def video_files(path: str, min_age: float = 0.0):
    """Yield video files under path (or path itself when it is a file)."""
    now = time.time()
    if os.path.isfile(path):
        if os.path.splitext(path)[1].lower() in config.VIDEO_EXTENSIONS:
            yield path
        return
    for folder, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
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


def enqueue(db, path: str, options: dict | None = None, min_age: float = 0.0, force: bool = False, kind: str = "convert") -> dict:
    """Queue every eligible file under path. Files already queued or handled are not added again."""
    root = path if os.path.isdir(path) else os.path.dirname(path)
    found = added = 0
    for file in video_files(path, min_age):
        found += 1
        if db.add_job(file, root=root, options=options, force=force, kind=kind) is not None:
            added += 1
    return {"found": found, "added": added}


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
