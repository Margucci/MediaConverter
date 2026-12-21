"""Test bench: pick a varied set of library files and queue them as test jobs.

A test job runs the same analysis as a conversion but writes nothing to the
library. Results are kept so settings can be tuned against real content.
"""
from __future__ import annotations

import os
import random
import threading
from concurrent.futures import ThreadPoolExecutor

from . import scanner
from .probe import MediaInfo, previously_transcoded, probe

_state_lock = threading.Lock()
_state: dict = {"running": False, "message": "", "probed": 0, "pool": 0, "queued": 0, "groups": []}


def state() -> dict:
    with _state_lock:
        return dict(_state)


def _set(**changes) -> None:
    with _state_lock:
        _state.update(changes)


def _n(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def describe(info: MediaInfo) -> tuple[str, str, str, str, str]:
    """Characteristics that decide how a file encodes: one group per combination."""
    height = info.height if info.width <= info.height * 2.5 else round(info.width * 9 / 16)  # letterboxed scope titles
    res = "2160p" if height >= 1800 else "1080p" if height >= 900 else "720p" if height >= 650 else "SD"
    pixels = info.width * info.height * (info.fps or 24)
    bpp = info.video_bitrate / pixels if pixels else 0
    tier = "high bitrate" if bpp >= 0.16 else "medium bitrate" if bpp >= 0.08 else "low bitrate"
    origin = "transcode" if previously_transcoded(info.video_encoder) else "original"
    return info.codec, res, info.hdr.upper(), tier, origin


def choose(infos: list[MediaInfo], count: int, rng: random.Random) -> list[tuple[MediaInfo, str]]:
    """Round-robin across groups so every kind of file is represented before any repeats."""
    groups: dict[tuple, list[MediaInfo]] = {}
    for info in infos:
        groups.setdefault(describe(info), []).append(info)
    for members in groups.values():
        rng.shuffle(members)
    # Groups holding the most bytes first: they matter most for savings.
    ordered = sorted(groups.items(), key=lambda kv: -sum(i.size for i in kv[1]))
    picked: list[tuple[MediaInfo, str]] = []
    while len(picked) < count and any(members for _, members in ordered):
        for key, members in ordered:
            if members and len(picked) < count:
                picked.append((members.pop(), " · ".join(key)))
    return picked


def _probe_safely(path: str) -> MediaInfo | None:
    try:
        return probe(path)
    except Exception:
        return None


def select_and_queue(db, paths: list[str], count: int = 12, pool: int = 300, depth: str = "samples",
                     options: dict | None = None, seed: int | None = None) -> None:
    """Background task. Probes a random pool of files, picks a varied set, queues test jobs."""
    if state()["running"]:
        return
    _set(running=True, message="Listing files", probed=0, pool=0, queued=0, groups=[])
    try:
        rng = random.Random(seed)
        files = [f for p in paths for f in scanner.video_files(p)]
        if not files:
            _set(message="No video files were found.")
            return
        candidates = rng.sample(files, min(pool, len(files)))
        _set(pool=len(candidates), message=f"Reading {len(candidates)} of {len(files)} files")
        infos: list[MediaInfo] = []
        with ThreadPoolExecutor(max_workers=4) as executor:
            for info in executor.map(_probe_safely, candidates):
                if info is not None:
                    infos.append(info)
                _set(probed=state()["probed"] + 1)
        picked = choose(infos, count, rng)
        queued = 0
        for info, group in picked:
            root = next((p for p in paths if info.path.startswith(p.rstrip("/") + "/")), os.path.dirname(info.path))
            job_options = {**(options or {}), "test_depth": depth, "test_group": group}
            if db.add_job(info.path, root=root, options=job_options, kind="test") is not None:
                queued += 1
        distinct = sorted({group for _, group in picked})
        _set(queued=queued, groups=distinct,
             message=(f"Queued {_n(queued, 'test file')} covering "
                      f"{_n(len(distinct), 'kind')} of source, from {_n(len(infos), 'file')} read."))
    except Exception as exc:
        _set(message=f"Selection failed: {exc!r}")
    finally:
        _set(running=False)
