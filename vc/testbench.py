"""Test bench: pick a representative set of library files and queue them as test jobs.

A test job runs the same analysis as a conversion but writes nothing to the
library. Results are kept so settings can be tuned against real content.

The set is built in two steps. A scan reads the header of every video file in the
chosen folders and keeps what it found in the database, so the next scan only reads
files that are new or changed. The selection then groups the files the current
settings would convert by combination of traits, takes one file from every
combination while the set has room, and fills the rest in proportion to how common
each combination is.
"""
from __future__ import annotations

import math
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import config, learn, scanner
from .classify import PATH_HINT
from .probe import MediaInfo, previously_transcoded, probe

_state_lock = threading.Lock()
_state: dict = {"running": False, "message": "", "probed": 0, "pool": 0, "files": 0, "scanned_at": 0.0}


def state() -> dict:
    with _state_lock:
        return dict(_state)


def _set(**changes) -> None:
    with _state_lock:
        _state.update(changes)


def _n(count: int, noun: str) -> str:
    return f"{count:,} {noun}" if count == 1 else f"{count:,} {noun}s"


CODEC_LABELS = {"h264": "H.264", "hevc": "HEVC", "av1": "AV1", "vp9": "VP9", "vp8": "VP8", "mpeg2video": "MPEG-2", "vc1": "VC-1",
                "mpeg4": "MPEG-4", "msmpeg4v3": "MPEG-4", "msmpeg4v2": "MPEG-4", "wmv3": "WMV", "mpeg1video": "MPEG-1"}
RANGE_LABELS = {"sdr": "SDR", "hdr10": "HDR10", "hdr10plus": "HDR10+", "hlg": "HLG", "dv": "Dolby Vision"}
CONTAINER_LABELS = {".mkv": "MKV", ".mp4": "MP4", ".m4v": "MP4", ".mov": "MOV", ".avi": "AVI", ".ts": "TS", ".m2ts": "TS",
                    ".mpg": "MPEG", ".mpeg": "MPEG", ".wmv": "WMV", ".webm": "WebM", ".flv": "FLV"}
AUDIO_LABELS = {"truehd": "TrueHD", "flac": "FLAC", "eac3": "E-AC-3", "ac3": "AC-3", "aac": "AAC", "opus": "Opus", "mp3": "MP3",
                "mp2": "MP2", "vorbis": "Vorbis", "alac": "ALAC", "wmav2": "WMA", "wmapro": "WMA"}
IMAGE_SUBTITLES = ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub")

# A combination is one value of each of these. They decide which conversion a file tests and how
# hard it is: every combination gets a test before any combination gets a second one.
COMBINATION = ("codec", "resolution", "range", "bitrate", "container", "origin", "audio")
# Balanced inside the set, but not part of a combination, or nearly every file would be its own.
ALSO_BALANCED = ("audio_format", "channels", "bit_depth", "frame_rate", "subtitles", "duration", "hint")
TRAIT_NAMES = {"codec": "Source codec", "resolution": "Resolution", "range": "Dynamic range", "bitrate": "Bitrate tier",
               "container": "Container", "origin": "Origin", "audio": "Audio kind", "audio_format": "Audio format",
               "channels": "Audio channels", "bit_depth": "Bit depth", "frame_rate": "Frame rate",
               "subtitles": "Subtitles", "duration": "Length", "hint": "Folder name"}
# How much each trait counts when choosing which combination, and which file in it, comes next.
# Source codec decides which conversion is being tested, so it counts most.
WEIGHTS = {"codec": 4.0, "resolution": 2.0, "range": 2.0, "bitrate": 1.5, "container": 1.5, "origin": 1.5, "audio": 1.0,
           "audio_format": 1.0, "channels": 0.5, "bit_depth": 1.0, "frame_rate": 1.0, "subtitles": 0.5, "duration": 0.5, "hint": 1.0}
# What the support check reads. Kept with each scanned file so a later change of settings is
# applied without reading the file again.
CHECK_FIELDS = ("duration", "codec", "width", "height", "bit_depth", "fps", "interlaced", "video_bitrate", "hdr", "dv_profile",
                "dv_compat", "dv_el", "hdr10plus", "extra_video", "video_encoder", "converted_by",
                "color_transfer", "color_primaries", "color_space")   # the last three since 0.8.0: files scanned before are read again


def _audio_format(track) -> str:
    if track.codec == "dts":
        name = "DTS-HD MA" if "MA" in track.profile else "DTS-HD HRA" if "HRA" in track.profile else "DTS"
    elif track.codec.startswith("pcm_"):
        name = "PCM"
    else:
        name = AUDIO_LABELS.get(track.codec, track.codec.upper() or "unknown")
    return name + (" Atmos" if "Atmos" in track.profile else " DTS:X" if "DTS:X" in track.profile else "")


def traits(info: MediaInfo) -> dict[str, str]:
    """What a file is described by. Read from the header only; nothing is decoded."""
    pixels = info.width * info.height * (info.fps or 24)
    bpp = info.video_bitrate / pixels if pixels else 0
    main = info.audio[0] if info.audio else None
    kinds = {"image" if s.get("codec") in IMAGE_SUBTITLES else "text" for s in info.subtitles}
    return {
        "codec": CODEC_LABELS.get(info.codec, info.codec.upper() or "unknown"),
        "resolution": learn.resolution(info.width, info.height),
        "range": RANGE_LABELS.get(info.hdr, info.hdr.upper()) + (" with HDR10+" if info.hdr == "dv" and info.hdr10plus else ""),
        "bitrate": "high bitrate" if bpp >= 0.16 else "medium bitrate" if bpp >= 0.08 else "low bitrate",
        "container": CONTAINER_LABELS.get(os.path.splitext(info.path)[1].lower(), os.path.splitext(info.path)[1].lstrip(".").upper() or "unknown"),
        "origin": "transcode" if previously_transcoded(info.video_encoder) else "original",
        "audio": ("no audio" if not info.audio else "object audio" if any(a.object_audio for a in info.audio)
                  else "lossless audio" if any(a.lossless for a in info.audio) else "lossy audio"),
        "audio_format": _audio_format(main) if main else "none",
        "channels": "none" if not main else "7.1" if main.channels > 6 else "5.1" if main.channels > 2 else "stereo or mono",
        "bit_depth": f"{info.bit_depth}-bit",
        "frame_rate": ("unknown" if not info.fps else "24 or 25 fps" if info.fps < 26 else "30 fps" if info.fps < 35 else "50 fps and up"),
        "subtitles": ("none" if not kinds else "text and image" if len(kinds) == 2 else f"{kinds.pop()} only"),
        "duration": "under 15 min" if info.duration < 900 else "15 to 70 min" if info.duration < 4200 else "over 70 min",
        # A weak signal: the picture is not looked at during a scan. The test itself measures it.
        "hint": "says animation" if PATH_HINT.search(info.path) else "no hint",
    }


def combination(found: dict[str, str]) -> str:
    return " · ".join(found[name] for name in COMBINATION)


def describe(info: MediaInfo) -> str:
    return combination(traits(info))


def left_out(info: MediaInfo, settings: dict) -> str:
    """Why a test of this file would teach nothing under these settings; empty when it is usable."""
    from .pipeline import Failed, Skip, check_supported
    if info.hdr != "sdr":
        return "HDR"
    try:
        check_supported(info, settings, test=True)
    except (Skip, Failed) as exc:
        text = str(exc)
        for marker, label in (("Interlaced", "interlaced"), ("-bit video", "more than 10-bit"), ("more than one video", "several video streams"),
                              ("Shorter", "under 20 seconds"), ("bitrate", "bitrate unknown"), ("Source is AV1", "AV1 source"),
                              ("may be HDR", "possibly HDR without a label")):
            if marker in text:
                return label
        return "skipped by the current settings"
    return ""


def choose(items: list[dict], count: int, rng: random.Random) -> list[dict]:
    """Pick a set that covers every combination of traits before it repeats one.

    `items` carry "path" and "traits". While a combination is still untested, the next pick comes
    from the untested combination that adds the most to the balance of the set, so a set smaller
    than the number of combinations still spreads over every codec, resolution and so on. After
    that, further tests go to combinations in proportion to the square root of their file count:
    common kinds get more tests without crowding out the rest. Inside a combination, the file
    whose other traits are least represented so far is taken.
    """
    groups: dict[str, list[dict]] = {}
    for item in sorted(items, key=lambda i: i["path"]):
        groups.setdefault(combination(item["traits"]), []).append(item)
    for members in groups.values():
        rng.shuffle(members)  # ties fall to chance, not to file order
    sizes = {name: len(members) for name, members in groups.items()}
    seen: dict[str, dict[str, int]] = {name: {} for name in WEIGHTS}
    taken: dict[str, int] = {name: 0 for name in groups}
    picked: list[dict] = []

    def gain(found: dict, names) -> float:
        return sum(WEIGHTS[n] / (1 + seen[n].get(found[n], 0)) for n in names)

    while len(picked) < count:
        open_groups = [name for name, members in groups.items() if members]
        if not open_groups:
            break
        fresh = [name for name in open_groups if not taken[name]]
        if fresh:
            name = max(fresh, key=lambda g: (gain(groups[g][0]["traits"], COMBINATION), sizes[g], g))
        else:
            name = max(open_groups, key=lambda g: (math.sqrt(sizes[g]) / (1 + taken[g]), g))
        members = groups[name]
        nearby = members[:40]  # enough for variety, and it keeps a large library quick
        item = members.pop(max(range(len(nearby)), key=lambda i: gain(nearby[i]["traits"], ALSO_BALANCED)))
        for trait in WEIGHTS:
            seen[trait][item["traits"][trait]] = seen[trait].get(item["traits"][trait], 0) + 1
        taken[name] += 1
        picked.append({**item, "combination": name})
    return picked


def extremes(items: list[dict]) -> list[dict]:
    """The largest file and the highest-bitrate file of every resolution class.

    These are where an encoder needs the most bits, so they show what bitrate maximum a
    resolution really calls for. They join every test set, whatever its size.
    """
    found: dict[str, dict] = {}
    for item in sorted(items, key=lambda i: i["path"]):
        resolution = item["traits"]["resolution"]
        for label, value in ((f"largest {resolution} file", item["size"]),
                             (f"highest-bitrate {resolution} file", item["facts"].get("video_bitrate", 0))):
            if value and (label not in found or value > found[label]["_value"]):
                found[label] = {**item, "_value": value}
    picked: dict[str, dict] = {}
    for label, item in sorted(found.items()):
        entry = picked.setdefault(item["path"], {k: v for k, v in item.items() if k != "_value"})
        entry["extreme"] = f"{entry['extreme']} and {label}" if entry.get("extreme") else label
        entry["combination"] = combination(entry["traits"])
    return list(picked.values())


def _probe_safely(path: str) -> MediaInfo | None:
    try:
        return probe(path)
    except Exception:
        return None


def _row(path: str, size: int, mtime: float, info: MediaInfo | None) -> dict:
    if info is None:
        return {"path": path, "size": size, "mtime": mtime, "traits": {}, "facts": {}}
    return {"path": path, "size": size, "mtime": mtime, "traits": traits(info),
            "facts": {name: getattr(info, name) for name in CHECK_FIELDS}}


def scan(db, paths: list[str]) -> None:
    """Background task. Reads the header of every new or changed video file under the folders."""
    if state()["running"]:
        return
    _set(running=True, message="Listing files", probed=0, pool=0, files=0)
    try:
        known = {row["path"]: row for row in db.catalog(paths)}
        todo, present = [], set()
        for path in (f for p in paths for f in scanner.video_files(p, leave_out=scanner.kept_out(db))):
            try:
                stat = os.stat(path)
            except OSError:
                continue
            present.add(path)
            old = known.get(path)
            if (old is None or old["size"] != stat.st_size or abs(old["mtime"] - stat.st_mtime) > 1
                    or (old["facts"] and any(name not in old["facts"] for name in CHECK_FIELDS))):
                todo.append((path, stat.st_size, stat.st_mtime))
        db.catalog_forget([path for path in known if path not in present])
        _set(files=len(present), pool=len(todo),
             message=f"Reading {_n(len(todo), 'new or changed file')} of {len(present):,}" if todo else "")
        batch: list[dict] = []
        with ThreadPoolExecutor(max_workers=8) as executor:
            for (path, size, mtime), info in zip(todo, executor.map(_probe_safely, [t[0] for t in todo])):
                batch.append(_row(path, size, mtime, info))
                if len(batch) >= 200:
                    db.catalog_put(batch)
                    batch = []
                _set(probed=state()["probed"] + 1)
        db.catalog_put(batch)
        _set(scanned_at=time.time(),
             message=f"Scan finished: {_n(len(present), 'video file')}, {len(todo):,} read now, {len(present) - len(todo):,} known from an earlier scan."
             if present else "No video files were found.")
    except Exception as exc:
        _set(message=f"Scan failed: {exc!r}")
    finally:
        _set(running=False)


def _tally(counter: dict[str, list[int]], value: str, picked: bool) -> None:
    entry = counter.setdefault(value, [0, 0])
    entry[0] += 1
    entry[1] += picked


def plan(db, paths: list[str], count: int, full_share: int = 0, options: dict | None = None, seed: int | None = None) -> dict:
    """Which scanned files would be tested, and how well the set covers what is in the folders.

    Nothing is queued. The same seed gives the same set, so what was previewed is what is queued.
    """
    seed = random.randrange(1, 2**31) if seed is None else seed
    settings = {**db.settings(), **{k: v for k, v in (options or {}).items() if k in config.DEFAULTS}}
    rows = db.catalog(paths)
    usable: list[dict] = []
    skipped: dict[str, int] = {}
    for row in rows:
        if not row["facts"]:
            reason = "could not be read"
        else:
            reason = left_out(MediaInfo(path=row["path"], size=row["size"], container="", **row["facts"]), settings)
        if reason:
            skipped[reason] = skipped.get(reason, 0) + 1
        else:
            usable.append(row)
    # The largest and the highest-bitrate file of each resolution are always in the set; the rest of
    # the room goes to the spread over combinations.
    always = extremes(usable)
    held = {item["path"] for item in always}
    picked = choose([row for row in usable if row["path"] not in held], max(0, count - len(always)), random.Random(seed))
    # Full-depth tests go to the first picks, which are one per combination in order of variety,
    # so they spread over kinds of source instead of piling onto the most common one. The extremes
    # come last: they are the biggest files, and their samples already show the bitrate they need.
    picked += always
    full = min(len(picked), round(len(picked) * max(0, min(int(full_share), 100)) / 100))
    for position, item in enumerate(picked):
        item["depth"] = "full" if position < full else "samples"
    chosen = {item["path"]: item for item in picked}
    combos: dict[str, dict] = {}
    by_trait: dict[str, dict[str, list[int]]] = {name: {} for name in WEIGHTS}
    for row in usable:
        name = combination(row["traits"])
        entry = combos.setdefault(name, {"combination": name, "files": 0, "bytes": 0, "picked": 0, "full": 0})
        entry["files"] += 1
        entry["bytes"] += row["size"]
        item = chosen.get(row["path"])
        if item:
            entry["picked"] += 1
            entry["full"] += item["depth"] == "full"
        for trait in WEIGHTS:
            _tally(by_trait[trait], row["traits"][trait], bool(item))
    covered = sum(1 for c in combos.values() if c["picked"])
    return {
        "seed": seed, "files": len(rows), "usable": len(usable), "left_out": dict(sorted(skipped.items(), key=lambda kv: -kv[1])),
        "combinations": sorted(combos.values(), key=lambda c: (-c["files"], c["combination"])),
        "covered": covered, "picked": len(picked), "full": full, "extremes": len(always),
        "covered_files": sum(c["files"] for c in combos.values() if c["picked"]),
        "traits": [{"key": name, "name": TRAIT_NAMES[name], "in_combination": name in COMBINATION,
                    "values": [{"value": v, "files": n[0], "picked": n[1]} for v, n in sorted(by_trait[name].items(), key=lambda kv: -kv[1][0])]}
                   for name in WEIGHTS],
        "selection": picked,
    }


def public(result: dict) -> dict:
    """The plan without the file list: counts only."""
    return {k: v for k, v in result.items() if k != "selection"}


def queue(db, paths: list[str], count: int, full_share: int = 0, options: dict | None = None, seed: int | None = None) -> dict:
    """Queue the planned set as test jobs. Originals are never modified."""
    result = plan(db, paths, count, full_share, options, seed)
    queued = 0
    for item in result["selection"]:
        root = next((p for p in paths if item["path"].startswith(p.rstrip("/") + "/")), os.path.dirname(item["path"]))
        job_options = {**(options or {}), "test_depth": item["depth"], "test_group": item["combination"], "test_traits": item["traits"],
                       **({"test_extreme": item["extreme"]} if item.get("extreme") else {})}
        if db.add_job(item["path"], root=root, options=job_options, kind="test") is not None:
            queued += 1
    summary = public(result)
    message = (f"Queued {_n(queued, 'test file')} covering {result['covered']:,} of {_n(len(result['combinations']), 'combination')}"
               + (f", {result['full']:,} as a full encode" if result["full"] else "") + ".")
    if queued < len(result["selection"]):
        message += f" {_n(len(result['selection']) - queued, 'file')} already in the queue or tested."
    db.set_meta("testbench_coverage", {**summary, "queued": queued, "at": time.time()})
    _set(message=message)
    return {"queued": queued, "message": message, **summary}
