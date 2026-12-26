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
    "nvenc_preset": "p5",            # p5 | p6 | p7: speed against size on NVIDIA. p5 encodes 1.7 times as fast as p7 for about 2% more size (docs/tuning.md)
    "damaged_sources": "keep",       # keep | convert: what to do when the source's own data is damaged
    "min_savings_pct": 10.0,         # skip files whose predicted saving is below this
    "verify_subsample": 0,           # frames the full-file check scores: 0 = automatic (by the file's length), 1 = every frame
    "max_attempts": 3,               # full encodes per file before giving up
    "output_mode": "directory",      # directory | replace
    "output_dir": "/output",
    "backup_dir": "",                # replace mode: move originals here instead of deleting
    "backup_days": 0,                # delete an original this many days after the app backed it up; 0 = never (vc/storage.py)
    "min_free_gb": 0,                # no new file starts while a place the app writes to has less free space than this (GiB); 0 = no limit
    "hw_decode": True,               # decode on the NVIDIA GPU for encodes and quality measurement (used only if its self-test passes)
    "source_check": "quick",         # off | quick | thorough: health check before a file is converted
    "cpu_limit_pct": 0,              # share of the container's CPU threads video work may use, 1 to 100; 0 = no limit (vc/cpu.py)
    "cpu_scoring_reserve": 4,        # CPUs of that share kept free of scoring and sample trials, for the encoder. Not offered in the
                                     # UI. 8 at least while an encode handles its frames on the CPU (vc/cpu.py, docs/tuning.md)
    "concurrency": 1,                # files analyzed (and their settings searched) at once. One file encodes and one is verified at a time
    "unsupported_tracks": "skip",    # skip | convert | drop: an audio, subtitle or attachment track a Matroska file cannot hold as it is
    "queue_order": "added",          # added | savings (biggest expected saving first)
    "audio_mode": "copy",            # copy | auto | lossless | transparent
    "audio_offer_pct": 5.0,          # share of the file audio re-encoding must save: applied in auto mode, offered in copy mode
    "content_override": "auto",      # auto | animation | live_action
    "skip_same_codec": False,        # skip every source already in the target codec
    "skip_transcoded": False,        # skip sources that an earlier lossy transcode produced (ENCODER tag)
    "same_codec_min_bpp": 0.0,       # same-codec sources below this many bits per pixel are skipped (0 = no floor)
    "schedule_enabled": False,
    "schedule_start": "00:00",
    "schedule_end": "23:59",
    "paused": False,
    "theme": "system",               # system | dark | light
    "dev_mode": False,               # Development mode: shows the Test bench tab and the Library's Import list button
    "log_max_mb": 100,               # total size of the application log on disk; 0 = no size limit
    "log_max_days": 30,              # log files older than this are deleted; 0 = no age limit
}

# What a setting may be: the allowed values, or the lowest and highest number. Applied to every
# change, whether typed in Settings, sent to the API or read from an imported file.
CHOICES: dict = {
    "codec": ("hevc", "av1"), "hardware": ("auto", "nvidia", "intel", "vaapi", "cpu"),
    "search_depth": ("fast", "balanced", "extended", "thorough"), "damaged_sources": ("keep", "convert"),
    "nvenc_preset": ("p5", "p6", "p7"),
    "unsupported_tracks": ("skip", "convert", "drop"),
    "output_mode": ("directory", "replace"), "source_check": ("off", "quick", "thorough"),
    "queue_order": ("added", "savings"), "audio_mode": ("copy", "auto", "lossless", "transparent"),
    "content_override": ("auto", "animation", "live_action"), "theme": ("system", "dark", "light"),
}
RANGES: dict = {
    "vmaf_target": (0, 100), "vmaf_floor": (0, 100), "sample_margin": (0, 10), "sample_seconds": (1, 60),
    "min_savings_pct": (0, 100), "verify_subsample": (0, 30), "max_attempts": (1, 10), "concurrency": (1, 16),
    "audio_offer_pct": (0, 100), "same_codec_min_bpp": (0, 10), "cpu_limit_pct": (0, 100), "cpu_scoring_reserve": (0, 64), "log_max_mb": (0, 100000), "log_max_days": (0, 3650),
    "backup_days": (0, 3650), "min_free_gb": (0, 1000000),
}
TIMES = ("schedule_start", "schedule_end")


# Settings a single job or test may override when it is queued. Anything else (where output goes,
# quality targets, what is skipped) is decided by an admin in Settings and cannot be set per job,
# or a role that may only queue work could rewrite the rules for its own jobs.
JOB_OPTIONS = ("codec", "search_depth", "content_override", "audio_mode")


def job_options(options: dict, admin: bool = False) -> dict:
    """The per-job overrides in a request, checked. ValueError when a value is not acceptable.

    Names outside JOB_OPTIONS are dropped; with `admin` (watch folders, which only an admin
    sets up) any setting may be overridden. Every value is checked like a setting.
    """
    if not isinstance(options, dict):
        raise ValueError("options must be an object")
    keep = DEFAULTS if admin else JOB_OPTIONS
    return {key: clean_setting(key, value) for key, value in options.items() if key in keep}


def deletes_originals(settings: dict) -> bool:
    """Whether these settings delete each original once its new file has passed: replace mode with no backup folder."""
    return settings.get("output_mode") == "replace" and not str(settings.get("backup_dir") or "").strip()


def carried_over(key: str, value):
    """A value stored or exported by an older version, as this version understands it.

    Verification coverage used to be a spacing (1, 3 or 5). The spacing now follows the file's
    length, so every choice other than "every frame" becomes "automatic".
    """
    if key == "verify_subsample" and value not in (0, 1):
        return 0
    return value


def clean_setting(key: str, value):
    """The value in the setting's own type, or ValueError saying what is wrong with it. KeyError for an unknown setting."""
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if isinstance(value, str):
            if value.strip().lower() not in ("true", "false", "1", "0"):
                raise ValueError(f"{key} must be true or false")
            return value.strip().lower() in ("true", "1")
        if not isinstance(value, (bool, int, float)):
            raise ValueError(f"{key} must be true or false")
        return bool(value)
    if isinstance(default, (int, float)):
        if isinstance(value, bool):
            raise ValueError(f"{key} must be a number")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a number") from None
        if number != number or number in (float("inf"), float("-inf")):
            raise ValueError(f"{key} must be a number")
        low, high = RANGES.get(key, (float("-inf"), float("inf")))
        if not low <= number <= high:
            raise ValueError(f"{key} must be between {low:g} and {high:g}")
        if isinstance(default, int):
            if number != int(number):
                raise ValueError(f"{key} must be a whole number")
            return carried_over(key, int(number))
        return number
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    if key in CHOICES and value not in CHOICES[key]:
        raise ValueError(f"{key} must be one of: {', '.join(CHOICES[key])}")
    if key in TIMES:
        hours, _, minutes = value.partition(":")
        if not (len(value) == 5 and hours.isdigit() and minutes.isdigit() and int(hours) < 24 and int(minutes) < 60):
            raise ValueError(f"{key} must be a time such as 23:30")
    if len(value) > 1024 or any(ord(c) < 32 for c in value):
        raise ValueError(f"{key} is too long or contains control characters")
    return value

SEARCH_SAMPLES = {"fast": 4, "balanced": 6, "extended": 8, "thorough": 10}


def in_media_roots(path: str) -> bool:
    real = os.path.realpath(path)
    return any(real == r or real.startswith(os.path.realpath(r).rstrip("/") + "/") for r in MEDIA_ROOTS)
