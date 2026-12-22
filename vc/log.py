"""Application log: files in the data folder, mirrored to the container log.

The current file is `mediaconverter.log`. It is closed and renamed with a time stamp
when it reaches CHUNK_BYTES or the day changes, and closed files are deleted once
they are older than the day limit or the total passes the size limit, oldest first.
Both limits are settings (0 switches a limit off).
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time

from . import config

log = logging.getLogger("mediaconverter")
FILE_NAME = "mediaconverter.log"
CHUNK_BYTES = 5 * 1024 * 1024     # one file; also the least the size limit can hold
DEFAULT_MAX_MB, DEFAULT_MAX_DAYS = 100, 30
_FORMAT = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S%z")
_limits = {"bytes": DEFAULT_MAX_MB * 1024 * 1024, "days": DEFAULT_MAX_DAYS}


def log_dir() -> str:
    return os.path.join(config.DATA_DIR, "logs")


class LimitedFileHandler(logging.Handler):
    """Writes the current file, closes it by size or at a new day, and keeps the closed files within the limits."""

    def __init__(self, path: str):
        super().__init__()
        self.baseFilename = os.path.abspath(path)
        self._guard = threading.RLock()
        self._stream = None
        self._open()

    def _open(self) -> None:
        self._stream = open(self.baseFilename, "a", encoding="utf-8")
        try:
            started = os.path.getmtime(self.baseFilename) if os.path.getsize(self.baseFilename) else time.time()
        except OSError:
            started = time.time()
        self._day = time.strftime("%Y%m%d", time.localtime(started))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record) + "\n"
            with self._guard:
                if self._stream is None:
                    self._open()
                if self._stream.tell() and (self._stream.tell() + len(line) > CHUNK_BYTES or time.strftime("%Y%m%d") != self._day):
                    self._roll()
                self._stream.write(line)
                self._stream.flush()
        except Exception:
            self.handleError(record)

    def _roll(self) -> None:
        self._stream.close()
        self._stream = None
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target, n = f"{self.baseFilename}.{stamp}", 1
        while os.path.exists(target):
            target, n = f"{self.baseFilename}.{stamp}-{n}", n + 1
        try:
            os.replace(self.baseFilename, target)
        except OSError:
            pass
        self._open()
        prune()

    def purge(self) -> None:
        """Empty the current file. The closed files are removed by the caller."""
        with self._guard:
            if self._stream is not None:
                self._stream.close()
            open(self.baseFilename, "w", encoding="utf-8").close()
            self._open()

    def close(self) -> None:
        with self._guard:
            if self._stream is not None:
                self._stream.close()
                self._stream = None
        super().close()


def _handler() -> LimitedFileHandler | None:
    return next((x for x in log.handlers if isinstance(x, LimitedFileHandler)), None)


def setup() -> None:
    """Attach the handlers. Safe to call again; a changed data folder moves the file handler."""
    log.setLevel(logging.INFO)
    log.propagate = False
    path = os.path.join(log_dir(), FILE_NAME)
    current = _handler()
    if current is not None:
        if current.baseFilename == os.path.abspath(path):
            return
        log.removeHandler(current)
        current.close()
    if not any(type(x) is logging.StreamHandler for x in log.handlers):
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(_FORMAT)
        log.addHandler(stream)
    try:
        os.makedirs(log_dir(), exist_ok=True)
        file = LimitedFileHandler(path)
    except OSError as exc:  # a read-only data folder must not stop the app
        log.warning("log file unavailable, logging to the container log only: %s", exc)
        return
    file.setFormatter(_FORMAT)
    log.addHandler(file)


def configure(max_mb: float, max_days: float) -> None:
    """Set the limits (0 = no limit) and apply them now."""
    _limits["bytes"] = int(max(0.0, float(max_mb)) * 1024 * 1024)
    _limits["days"] = max(0.0, float(max_days))
    prune()


def files() -> list[str]:
    """Log files on disk, newest first: the current file, then the closed ones."""
    folder = log_dir()
    try:
        names = [n for n in os.listdir(folder) if n.startswith(FILE_NAME)]
    except OSError:
        return []

    def age(name: str):
        try:
            return (name != FILE_NAME, -os.path.getmtime(os.path.join(folder, name)))
        except OSError:
            return (True, 0.0)
    return [os.path.join(folder, n) for n in sorted(names, key=age)]


def prune(now: float | None = None) -> int:
    """Delete closed files beyond the limits, oldest first. Returns how many were deleted."""
    now = time.time() if now is None else now
    closed = []
    for path in files():
        if os.path.basename(path) == FILE_NAME:
            continue
        try:
            closed.append((os.path.getmtime(path), os.path.getsize(path), path))
        except OSError:
            continue
    closed.sort(reverse=True)  # newest first
    try:
        total = os.path.getsize(os.path.join(log_dir(), FILE_NAME))
    except OSError:
        total = 0
    deleted = 0
    for mtime, size, path in closed:
        total += size
        too_old = _limits["days"] and now - mtime > _limits["days"] * 86400
        too_much = _limits["bytes"] and total > max(_limits["bytes"], CHUNK_BYTES)
        if too_old or too_much:
            try:
                os.remove(path)
                deleted += 1
            except OSError:
                pass
    return deleted


def usage() -> dict:
    """Size of the log on disk and how far back it goes."""
    paths = files()
    sizes = []
    for path in paths:
        try:
            sizes.append(os.path.getsize(path))
        except OSError:
            sizes.append(0)
    oldest = None
    for path in reversed(paths):  # oldest file first
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                first = f.readline()[:24]
            oldest = time.mktime(time.strptime(first[:19], "%Y-%m-%d %H:%M:%S"))
            break
        except (OSError, ValueError):
            continue
    return {"bytes": sum(sizes), "files": len(paths), "oldest": oldest,
            "max_bytes": _limits["bytes"], "max_days": _limits["days"]}


def purge() -> dict:
    """Delete every log file's contents. Returns what was removed."""
    before = usage()
    handler = _handler()
    for path in files():
        if os.path.basename(path) == FILE_NAME and handler is not None:
            continue
        try:
            os.remove(path)
        except OSError:
            pass
    if handler is not None:
        handler.purge()
    return {"bytes": before["bytes"], "files": before["files"]}
