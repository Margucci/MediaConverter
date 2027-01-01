"""When the queue will be done: an estimate from what the app has stored about each file.

Nothing is measured for it. Every finished conversion has left a row of results (`outcomes`): its picture
size, its bits per pixel, its size on disk, and the seconds its search, its encode and its verification
took. Every waiting file has the facts of its header (`jobs.facts`, read for the possible savings). The
estimate puts the two together:

  * a file's work is the number of pixels it holds, bytes x 8 / bits per pixel, which needs no duration
    and no frame rate;
  * the seconds a million pixels take are not one figure: a search costs nearly the same for a short
    clip as for a film, so small files take many times longer per pixel than large ones. Files are
    therefore put into bands by the pixels they hold (`BAND_EDGES`), and for each kind of file (size
    class, SDR or HDR) and band the newest finished files give the mean seconds of each step: the
    search, the encode, the verification. Kept originals and failures are included, since a waiting
    file may end either way. All of history is looked at, not only the newest files: under the order
    "biggest saving first" the newest are all large;
  * a waiting file the settings would leave alone costs a few seconds of search; one whose header has
    not been read yet is counted with the mean of all files;
  * one file is searched, one encoded and one verified at a time, each at its own station. So the
    seconds are summed for each step over the whole queue, and the queue is done when the busiest
    station is: the time is the largest of the three sums.

The first version (0.18.1) used one rate per kind from the newest 500 files and divided by "steps at
once". Held against the owner's finished files it came out two to three times too short on small clips;
this method was within about a fifth on most stretches of the same log. It is still a rough figure: the
files ahead may be kept more or less often than the ones behind, a pause is not foreseen, and more than
one file analyzed at a time (the setting `concurrency`) is not taken into account. It follows the queue
as files finish.
"""
from __future__ import annotations

import json
import time
from bisect import bisect_right

from . import learn

MIN_FINISHED = 5      # finished conversions that were worked on; fewer say too little for any figure, or for a band of its own
NEWEST = 100          # the newest results of one band its means are taken from
HISTORY = 20000       # the newest results looked at for that: all of it on any library seen so far
BAND_EDGES = (2_000.0, 6_000.0, 18_000.0, 54_000.0, 162_000.0)   # millions of pixels a file holds: under 2,000, then steps of a factor 3
UNTOUCHED_SECONDS = 3.0   # a file the settings leave alone: its header is read and it is done
STEPS = ("search", "encode", "verify")
ANY = "any"


def megapixels(size: int, bpp: float) -> float:
    """The pixels a file holds, in millions: its bytes x 8 over its bits per pixel. 0 when either is unknown."""
    return size * 8 / bpp / 1e6 if size and bpp and size > 0 and bpp > 0 else 0.0


def kind_of(width: int, height: int, hdr: str) -> tuple[str, str]:
    return learn.resolution(int(width or 0), int(height or 0)), "SDR" if (hdr or "sdr") == "sdr" else "HDR"


def band(held: float) -> int:
    """Which band a file of that many million pixels is in: 0 for the smallest, `len(BAND_EDGES)` for the largest."""
    return bisect_right(BAND_EDGES, held)


def step_seconds(row: dict) -> tuple[float, float, float]:
    return tuple(float(row.get(f"{step}_seconds") or 0) for step in STEPS)


def work_seconds(row: dict) -> float:
    return sum(step_seconds(row))


def means(rows: list[dict]) -> dict | None:
    """Mean seconds of each step for every kind and band, from results given newest first. None while history is thin.

    The keys are (kind, band), (ANY, band) and (ANY, ANY); each holds the means of its newest `NEWEST`
    files and is there only with `MIN_FINISHED` files or more. A file that was never worked on, such as
    one the settings left alone, says nothing about the work of the others and is left out, and so is
    one whose pixels are not known. "files" is the number of results that were used.
    """
    held: dict[tuple, list[tuple[float, float, float]]] = {}
    used = 0
    for r in rows:
        took = step_seconds(r)
        pixels = megapixels(r.get("source_size") or 0, r.get("bpp") or 0)
        if sum(took) <= 0 or pixels <= 0:
            continue
        used += 1
        where = band(pixels)
        for key in ((kind_of(r.get("width"), r.get("height"), r.get("hdr")), where), (ANY, where), (ANY, ANY)):
            got = held.setdefault(key, [])
            if len(got) < NEWEST:
                got.append(took)
    bands = {key: tuple(sum(t[i] for t in got) / len(got) for i in range(3)) for key, got in held.items() if len(got) >= MIN_FINISHED}
    return {"bands": bands, "files": used} if (ANY, ANY) in bands else None


def file_steps(found: dict, size: int, facts: dict | None) -> tuple[float, float, float]:
    """The seconds of search, encode and verification one waiting file is expected to take."""
    facts = facts or {}
    if facts.get("skip"):
        return (UNTOUCHED_SECONDS, 0.0, 0.0)
    pixels = megapixels(size, facts.get("bpp") or 0)
    if pixels > 0:
        where = band(pixels)
        for key in ((kind_of(facts.get("width"), facts.get("height"), facts.get("hdr")), where), (ANY, where)):
            if key in found["bands"]:
                return found["bands"][key]
    return found["bands"][(ANY, ANY)]   # not looked at yet, a header without a bitrate, or a band no file has finished in


def schedule_stretch(settings: dict) -> float:
    """By how much a daily schedule stretches the time: 24 hours over the hours the queue may run in."""
    if not settings.get("schedule_enabled"):
        return 1.0
    try:
        (h1, m1), (h2, m2) = (map(int, str(settings[key]).split(":")[:2]) for key in ("schedule_start", "schedule_end"))
    except (KeyError, ValueError):
        return 1.0
    minutes = ((h2 * 60 + m2) - (h1 * 60 + m1)) % (24 * 60)
    return 24 * 60 / minutes if minutes >= 30 else 1.0


def estimate(db, settings: dict, now: float | None = None) -> dict | None:
    """Seconds until the queue is done, with what it was made from. None while the history is too thin or nothing waits."""
    now = now or time.time()
    found = means(db.recent_outcomes(HISTORY))
    if found is None:
        return None
    waiting, running = db.waiting_sizes(), db.running_sizes()
    if not waiting and not running:
        return None

    def facts(text):
        try:
            return json.loads(text) if text else None
        except ValueError:
            return None
    sums = [0.0, 0.0, 0.0]
    for size, text in waiting:
        for i, took in enumerate(file_steps(found, size, facts(text))):
            sums[i] += took
    for size, text, started in running:   # a file in work: the share of its steps that is left, never below nothing
        steps = file_steps(found, size, facts(text))
        left = max(0.0, 1 - (now - started) / sum(steps)) if started and sum(steps) > 0 else 1.0
        for i, took in enumerate(steps):
            sums[i] += took * left
    seconds = max(sums) * schedule_stretch(settings)
    return {"seconds": int(seconds), "at": now, "waiting": len(waiting), "steps": {step: int(sums[i]) for i, step in enumerate(STEPS)},
            "from": found["files"]}
