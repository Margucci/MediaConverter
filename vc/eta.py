"""When the queue will be done: an estimate from what the app has stored about each file.

Nothing is measured for it. Every finished conversion has left a row of results (`outcomes`): its picture
size, its bits per pixel, its size on disk, and the seconds its search, its encode and its verification
took. Every waiting file has the facts of its header (`jobs.facts`, read for the possible savings). The
estimate puts the two together:

  * a file's work is the number of pixels it holds, bytes x 8 / bits per pixel, which needs no duration
    and no frame rate;
  * for each kind of file (size class, SDR or HDR) the finished files give the seconds of work a million
    pixels took, kept originals and failures included, since a waiting file of that kind may end either way;
  * a waiting file the settings would leave alone costs a few seconds; one whose header has not been read
    yet is counted by its size alone;
  * a search, an encode and a verification of different files run at the same time, so the seconds of
    work are divided by how many such steps ran at once, measured on the newest finished files: the
    seconds of work they took, over the time in which at least one of them was in work.

It is a rough figure: the files ahead may be kept more or less often than the ones behind, and a pause
is not foreseen. It follows the queue as files finish.
"""
from __future__ import annotations

import json
import time

from . import learn

MIN_FINISHED = 5      # finished conversions that were worked on; fewer say too little for any figure
RECENT = 500          # the newest results the rates are taken from
KIND_MIN = 3          # results of one kind below which the rate of all kinds is used for it
SPANS = 300           # the newest finished jobs from which "steps at once" is measured
UNTOUCHED_SECONDS = 3.0   # a file the settings leave alone: its header is read and it is done
AT_ONCE = (1.0, 3.0)  # bounds of "steps at once": never faster than a search, an encode and a verification side by side


def megapixels(size: int, bpp: float) -> float:
    """The pixels a file holds, in millions: its bytes x 8 over its bits per pixel. 0 when either is unknown."""
    return size * 8 / bpp / 1e6 if size and bpp and size > 0 and bpp > 0 else 0.0


def kind_of(width: int, height: int, hdr: str) -> tuple[str, str]:
    return learn.resolution(int(width or 0), int(height or 0)), "SDR" if (hdr or "sdr") == "sdr" else "HDR"


def work_seconds(row: dict) -> float:
    return float(row.get("search_seconds") or 0) + float(row.get("encode_seconds") or 0) + float(row.get("verify_seconds") or 0)


def rates(rows: list[dict]) -> dict | None:
    """Seconds of work per million pixels for each kind of file, and per byte overall. None while history is thin.

    `rows` are results of conversions (`Database.recent_outcomes`). A file that was never worked on, such as
    one the settings left alone, says nothing about the work of the others and is left out.
    """
    worked = [r for r in rows if work_seconds(r) > 0]
    if len(worked) < MIN_FINISHED:
        return None
    kinds: dict[tuple, list[float]] = {}
    seconds = pixels = sized_seconds = size = 0.0
    for r in worked:
        took, held = work_seconds(r), megapixels(r.get("source_size") or 0, r.get("bpp") or 0)
        sized_seconds += took
        size += float(r.get("source_size") or 0)
        if held > 0:
            seconds += took
            pixels += held
            sums = kinds.setdefault(kind_of(r.get("width"), r.get("height"), r.get("hdr")), [0.0, 0.0, 0])
            sums[0] += took
            sums[1] += held
            sums[2] += 1
    return {"kinds": {kind: took / held for kind, (took, held, n) in kinds.items() if n >= KIND_MIN and held > 0},
            "all": seconds / pixels if pixels > 0 else 0.0, "per_byte": sized_seconds / size if size > 0 else 0.0,
            "per_file": sized_seconds / len(worked), "files": len(worked)}


def file_seconds(found: dict, size: int, facts: dict | None) -> float:
    """The seconds of work one waiting file is expected to take."""
    facts = facts or {}
    if facts.get("skip"):
        return UNTOUCHED_SECONDS
    held = megapixels(size, facts.get("bpp") or 0)
    if held > 0 and found["all"] > 0:
        return held * found["kinds"].get(kind_of(facts.get("width"), facts.get("height"), facts.get("hdr")), found["all"])
    if size and found["per_byte"] > 0:   # not looked at yet, or a header without a bitrate
        return size * found["per_byte"]
    return found["per_file"]


def at_once(spans: list[tuple[float, float]], rows: list[dict]) -> float:
    """How many steps ran at the same time on the newest finished jobs: their seconds of work over the time
    in which at least one of them was in work. 1 while too few jobs are in History to tell."""
    spans = sorted((float(a), float(b)) for a, b in spans if a is not None and b is not None and b > a)
    if len(spans) < MIN_FINISHED:
        return AT_ONCE[0]
    covered, start, end = 0.0, spans[0][0], spans[0][1]
    for a, b in spans[1:]:
        if a > end:
            covered += end - start
            start, end = a, b
        else:
            end = max(end, b)
    covered += end - start
    since = spans[0][0]
    worked = sum(work_seconds(r) for r in rows if (r.get("finished") or 0) >= since)
    return min(AT_ONCE[1], max(AT_ONCE[0], worked / covered)) if covered > 0 else AT_ONCE[0]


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
    rows = db.recent_outcomes(RECENT)
    found = rates(rows)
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
    work = sum(file_seconds(found, size, facts(text)) for size, text in waiting)
    for size, text, started in running:   # a file in work: what is left of its share, never below nothing
        work += max(0.0, file_seconds(found, size, facts(text)) - (now - started if started else 0.0))
    together = at_once(db.recent_spans(SPANS), rows)
    seconds = work / together * schedule_stretch(settings)
    return {"seconds": int(seconds), "at": now, "waiting": len(waiting), "work_seconds": int(work),
            "at_once": round(together, 2), "from": found["files"]}
