"""The date of a converted file: the original's date plus one minute.

A converted file used to carry the moment of its conversion, so a library sorted by date showed every
converted file as new. Now `Pipeline._place` gives the finished file the date of its original plus
OFFSET seconds (`stamp`): the file still sorts where the original did, and a media server that goes
by a file's date sees that the file is another one than before.

Version 0.21.0 alone also held a repair that gave files converted by earlier versions that date
afterwards, from the source's date every job keeps. It was removed once it had run; the version's tag
holds it for anyone who needs it again.
"""
from __future__ import annotations

import os
import time

OFFSET = 60.0          # seconds after the original's date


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
