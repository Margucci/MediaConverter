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
from . import config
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


CODEC_LABELS = {"h264": "H.264", "hevc": "HEVC", "av1": "AV1", "vp9": "VP9", "mpeg2video": "MPEG-2", "vc1": "VC-1",
                "mpeg4": "MPEG-4", "msmpeg4v3": "MPEG-4", "msmpeg4v2": "MPEG-4", "wmv3": "WMV"}
RANGE_LABELS = {"sdr": "SDR", "hdr10": "HDR10", "hdr10plus": "HDR10+", "hlg": "HLG", "dv": "Dolby Vision"}
# What a file is described by, and how much each trait counts when balancing a test set.
# Source codec decides which conversion is being tested, so it counts most.
TRAITS = (("codec", 4.0), ("resolution", 2.0), ("range", 2.0), ("bitrate", 1.5), ("origin", 1.5), ("audio", 1.0))


def traits(info: MediaInfo) -> dict[str, str]:
    """Characteristics that decide how a file is converted."""
    height = info.height if info.width <= info.height * 2.5 else round(info.width * 9 / 16)  # letterboxed scope titles
    pixels = info.width * info.height * (info.fps or 24)
    bpp = info.video_bitrate / pixels if pixels else 0
    return {
        "codec": CODEC_LABELS.get(info.codec, info.codec.upper() or "unknown"),
        "resolution": "2160p" if height >= 1800 else "1080p" if height >= 900 else "720p" if height >= 650 else "SD",
        "range": RANGE_LABELS.get(info.hdr, info.hdr.upper()) + (" with HDR10+" if info.hdr == "dv" and info.hdr10plus else ""),
        "bitrate": "high bitrate" if bpp >= 0.16 else "medium bitrate" if bpp >= 0.08 else "low bitrate",
        "origin": "transcode" if previously_transcoded(info.video_encoder) else "original",
        "audio": ("no audio" if not info.audio else "object audio" if any(a.object_audio for a in info.audio)
                  else "lossless audio" if any(a.lossless for a in info.audio) else "lossy audio"),
    }


def describe(info: MediaInfo) -> str:
    return " · ".join(traits(info).values())


def choose(infos: list[MediaInfo], count: int, rng: random.Random) -> list[tuple[MediaInfo, str]]:
    """Pick a set that is balanced on every trait at once.

    Each pick is the file whose traits are least represented so far. A library that is
    nine tenths one codec therefore still yields a set spread across its codecs, and
    within those across resolutions, dynamic range, bitrate, origin and audio.
    """
    pool = [(info, traits(info)) for info in infos]
    rng.shuffle(pool)  # ties fall to chance, not to file order
    seen: dict[str, dict[str, int]] = {name: {} for name, _ in TRAITS}
    picked: list[tuple[MediaInfo, str]] = []
    while pool and len(picked) < count:
        best = max(range(len(pool)), key=lambda i: sum(weight / (1 + seen[name].get(pool[i][1][name], 0)) for name, weight in TRAITS))
        info, found = pool.pop(best)
        for name, _ in TRAITS:
            seen[name][found[name]] = seen[name].get(found[name], 0) + 1
        picked.append((info, " · ".join(found.values())))
    return picked


def _tally(labels: list[str]) -> str:
    counts: dict[str, int] = {}
    for label in labels:
        counts[label] = counts.get(label, 0) + 1
    return ", ".join(f"{label} {n}" for label, n in sorted(counts.items(), key=lambda kv: -kv[1]))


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
        # A file the current settings skip outright teaches nothing as a test, so it does not take a place in the set.
        from .pipeline import Failed, Skip, check_supported
        settings = {**db.settings(), **{k: v for k, v in (options or {}).items() if k in config.DEFAULTS}}
        usable, left_out = [], []
        for info in infos:
            try:
                check_supported(info, settings, test=True)
                usable.append(info)
            except (Skip, Failed):
                left_out.append(traits(info)["range"] if info.hdr in ("dv", "hdr10plus") else "other unsupported")
        picked = choose(usable, count, rng)
        queued = 0
        for info, group in picked:
            root = next((p for p in paths if info.path.startswith(p.rstrip("/") + "/")), os.path.dirname(info.path))
            job_options = {**(options or {}), "test_depth": depth, "test_group": group}
            if db.add_job(info.path, root=root, options=job_options, kind="test") is not None:
                queued += 1
        distinct = sorted({group for _, group in picked})
        message = (f"Queued {_n(queued, 'test file')} from {_n(len(infos), 'file')} read. "
                   f"By source codec: {_tally([group.split(' · ')[0] for _, group in picked]) or 'none'}.")
        if left_out:
            message += f" Left out {_n(len(left_out), 'file')} the current settings skip ({_tally(left_out)})."
        _set(queued=queued, groups=distinct, message=message)
    except Exception as exc:
        _set(message=f"Selection failed: {exc!r}")
    finally:
        _set(running=False)
