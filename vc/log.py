"""Application log: a rotating file in the data folder, mirrored to the container log."""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from . import config

log = logging.getLogger("mediaconverter")
FILE_NAME = "mediaconverter.log"
MAX_BYTES = 2 * 1024 * 1024
BACKUPS = 4
_FORMAT = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S%z")


def log_dir() -> str:
    return os.path.join(config.DATA_DIR, "logs")


def setup() -> None:
    """Attach the handlers. Safe to call again; a changed data folder moves the file handler."""
    log.setLevel(logging.INFO)
    log.propagate = False
    path = os.path.join(log_dir(), FILE_NAME)
    for handler in list(log.handlers):
        if isinstance(handler, RotatingFileHandler):
            if handler.baseFilename == os.path.abspath(path):
                return
            log.removeHandler(handler)
            handler.close()
    if not any(type(x) is logging.StreamHandler for x in log.handlers):
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(_FORMAT)
        log.addHandler(stream)
    try:
        os.makedirs(log_dir(), exist_ok=True)
        file = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8")
    except OSError as exc:  # a read-only data folder must not stop the app
        log.warning("log file unavailable, logging to the container log only: %s", exc)
        return
    file.setFormatter(_FORMAT)
    log.addHandler(file)


def files() -> list[str]:
    """Log files on disk, newest first."""
    folder = log_dir()
    try:
        names = [n for n in os.listdir(folder) if n.startswith(FILE_NAME)]
    except OSError:
        return []
    return [os.path.join(folder, n) for n in sorted(names, key=lambda n: (len(n), n))]
