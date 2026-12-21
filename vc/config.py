"""Runtime configuration: environment for paths, database for user settings."""
from __future__ import annotations

import os

DATA_DIR = os.environ.get("VC_DATA_DIR", "/config")
MEDIA_ROOTS = [p for p in os.environ.get("VC_MEDIA_ROOTS", "/media").split(":") if p]
TEMP_DIR = os.environ.get("VC_TEMP_DIR", os.path.join(DATA_DIR, "tmp"))
PORT = int(os.environ.get("VC_PORT", "7645"))

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".wmv", ".mpg", ".mpeg", ".webm", ".flv"}

DEFAULTS: dict = {
    "codec": "hevc",                 # hevc | av1
    "hardware": "auto",              # auto | nvidia | intel | vaapi | cpu
    "cpu_fallback": False,           # use the CPU encoder when the GPU cannot reach the target
    "vmaf_target": 96.0,             # mean VMAF the output must reach
    "vmaf_floor": 92.0,              # 1st percentile VMAF the output must reach
    "sample_margin": 0.5,            # extra VMAF demanded of samples, absorbs sampling error
    "search_depth": "balanced",      # fast | balanced | extended | thorough
    "learned_start": True,           # begin the quality search where similar earlier files ended
    "sample_seconds": 6,
    "damaged_sources": "keep",       # keep | convert: what to do when the source's own data is damaged
    "min_savings_pct": 10.0,         # skip files whose predicted saving is below this
    "verify_subsample": 1,           # score every Nth frame in the full-file check
    "max_attempts": 3,               # full encodes per file before giving up
    "output_mode": "directory",      # directory | replace
    "output_dir": "/output",
    "backup_dir": "",                # replace mode: move originals here instead of deleting
    "hw_decode": True,               # decode on the NVIDIA GPU for encodes and quality measurement (used only if its self-test passes)
    "source_check": "off",           # off | quick | thorough: health check before a file is converted
    "concurrency": 1,
    "lookahead": True,               # analyze the next file while the current one encodes and verifies
    "queue_order": "added",          # added | savings (biggest expected saving first)
    "audio_mode": "copy",            # copy | auto | lossless | transparent
    "audio_offer_pct": 5.0,          # share of the file audio re-encoding must save: applied in auto mode, offered in copy mode
    "dynamic_hdr": "skip",           # skip | carry: Dolby Vision and HDR10+ sources are left alone, or converted with the metadata carried across
    "content_override": "auto",      # auto | animation | live_action
    "skip_same_codec": False,        # skip every source already in the target codec
    "skip_transcoded": False,        # skip sources that an earlier lossy transcode produced (ENCODER tag)
    "same_codec_min_bpp": 0.0,       # same-codec sources below this many bits per pixel are skipped (0 = no floor)
    "schedule_enabled": False,
    "schedule_start": "00:00",
    "schedule_end": "23:59",
    "paused": False,
    "theme": "system",               # system | dark | light
}

SEARCH_SAMPLES = {"fast": 4, "balanced": 6, "extended": 8, "thorough": 10}


def in_media_roots(path: str) -> bool:
    real = os.path.realpath(path)
    return any(real == r or real.startswith(os.path.realpath(r).rstrip("/") + "/") for r in MEDIA_ROOTS)
