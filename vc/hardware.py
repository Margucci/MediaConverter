"""Detect which encoders actually work on this machine."""
from __future__ import annotations

import shutil
import subprocess
import threading

from .encoders import SPECS, VENDOR_PRIORITY, Candidate, video_args
from .probe import MediaInfo
from .tools import FFMPEG, FFMPEG_VMAF, ToolError, run

_lock = threading.Lock()
_cache: dict[str, dict] | None = None


def _test(encoder: str) -> tuple[bool, str]:
    info = MediaInfo(path="", size=0, duration=1, container="", fps=24)
    va = video_args(Candidate(encoder, "probe"), SPECS[encoder].q_start, info)
    vf = ",".join(va.filters)
    cmd = [FFMPEG, "-hide_banner", "-v", "error", *va.pre_input,
           "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=1"]
    if vf:
        cmd += ["-vf", vf]
    cmd += [*va.codec, "-f", "null", "-"]
    try:
        run(cmd, timeout=90)
        return True, ""
    except ToolError as exc:
        return False, (exc.stderr.splitlines() or [str(exc)])[-1]
    except Exception as exc:  # timeout, missing binary
        return False, str(exc)


def detect(force: bool = False) -> dict[str, dict]:
    """Return {encoder: {available, error, codec, vendor, label}} by running a test encode."""
    global _cache
    with _lock:
        if _cache is not None and not force:
            return _cache
        result = {}
        for name, spec in SPECS.items():
            ok, err = _test(name)
            result[name] = {"available": ok, "error": err, "codec": spec.codec,
                            "vendor": spec.vendor, "label": spec.label}
        _cache = result
        return result


def pick_encoders(codec: str, preference: str = "auto") -> list[str]:
    """Working encoders for a codec, hardware first. CPU encoder is always last."""
    found = detect()
    names = [n for n, d in found.items() if d["available"] and d["codec"] == codec]
    if preference != "auto":
        chosen = [n for n in names if SPECS[n].vendor == preference]
        names = chosen + [n for n in names if SPECS[n].vendor == "cpu" and n not in chosen]
    return sorted(names, key=lambda n: VENDOR_PRIORITY.index(SPECS[n].vendor))


def has_libvmaf() -> bool:
    try:
        out = run([FFMPEG_VMAF, "-hide_banner", "-filters"], timeout=30).stdout
        return " libvmaf " in out
    except Exception:
        return False


def gpu_stats() -> list[dict]:
    """Live GPU load. Only NVIDIA reports here; other vendors return an empty list."""
    if not shutil.which("nvidia-smi"):
        return []
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,utilization.encoder,memory.used,memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    gpus = []
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 6:
            continue
        num = lambda v: float(v) if v.replace(".", "", 1).isdigit() else None
        gpus.append({"name": p[0], "load": num(p[1]), "encoder_load": num(p[2]),
                     "mem_used_mb": num(p[3]), "mem_total_mb": num(p[4]), "temp_c": num(p[5])})
    return gpus
