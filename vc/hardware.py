"""Detect which encoders actually work on this machine."""
from __future__ import annotations

import shutil
import subprocess
import threading

from .encoders import GPU_DECODE, SPECS, VENDOR_PRIORITY, Candidate, video_args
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


_decode: dict | None = None


def _picture_hash(binary: str, pre: list[str], clip: str) -> str:
    """MD5 of every decoded frame of a clip, in one fixed pixel format."""
    return run([binary, "-hide_banner", "-v", "error", *pre, "-i", clip, "-map", "0:v:0", "-pix_fmt", "yuv420p10le",
                "-f", "md5", "-"], timeout=120).stdout.strip()


def gpu_decode(force: bool = False) -> dict:
    """Whether decoding on the NVIDIA GPU works here, tested once.

    A test clip is decoded on the CPU and on the GPU by each ffmpeg build, and the pictures
    must be identical bit for bit before GPU decoding is used for encodes ("available") or
    for quality measurement ("measure"). Any failure leaves the CPU decoder in use.
    """
    global _decode
    import os
    import tempfile
    with _lock:
        if _decode is not None and not force:
            return _decode
    nvidia = [n for n, d in detect().items() if d["available"] and SPECS[n].vendor == "nvidia"]
    # "applicable" is False on a system without an NVIDIA encoder, where the setting simply does nothing.
    result = {"applicable": bool(nvidia), "available": False, "measure": False, "detail": ""}
    if not nvidia:
        result["detail"] = "no working NVIDIA encoder on this system"
    else:
        try:
            with tempfile.TemporaryDirectory(prefix="vc-decode-") as folder:
                clips = []
                for name, codec in (("h264.mkv", ["-c:v", "libx264", "-pix_fmt", "yuv420p"]),
                                    ("hevc10.mkv", ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error"])):
                    clip = os.path.join(folder, name)
                    run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=2",
                         *codec, clip], timeout=120)
                    clips.append(clip)
                notes = []
                for key, binary in (("available", FFMPEG), ("measure", FFMPEG_VMAF)):
                    try:
                        same = all(_picture_hash(binary, GPU_DECODE, c) == _picture_hash(binary, [], c) for c in clips)
                        if same and key == "available":  # and the whole path an encode uses
                            info = MediaInfo(path="", size=0, duration=2, container="", fps=24, gpu_decode=True)
                            va = video_args(Candidate(nvidia[0], "probe"), SPECS[nvidia[0]].q_start, info)
                            run([FFMPEG, "-hide_banner", "-v", "error", *va.pre_input, "-i", clips[0], *va.codec, "-f", "null", "-"], timeout=120)
                        result[key] = same
                        if not same:
                            notes.append(f"{'encode' if key == 'available' else 'measurement'} build: GPU and CPU pictures differ")
                    except Exception as exc:
                        notes.append(f"{'encode' if key == 'available' else 'measurement'} build: {(getattr(exc, 'stderr', '') or str(exc)).strip().splitlines()[-1][:200]}")
                result["detail"] = "; ".join(notes) or "GPU and CPU decoding give identical pictures in both ffmpeg builds"
        except Exception as exc:
            result["detail"] = f"self-test could not run: {exc}"
    with _lock:
        _decode = result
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
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,utilization.encoder,utilization.decoder,memory.used,memory.total,temperature.gpu",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    gpus = []
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 7:
            continue
        num = lambda v: float(v) if v.replace(".", "", 1).isdigit() else None
        gpus.append({"name": p[0], "load": num(p[1]), "encoder_load": num(p[2]), "decoder_load": num(p[3]),
                     "mem_used_mb": num(p[4]), "mem_total_mb": num(p[5]), "temp_c": num(p[6])})
    return gpus
