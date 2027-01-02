"""Detect which encoders actually work on this machine."""
from __future__ import annotations

import shutil
import subprocess
import threading

import logging

from .encoders import FRACTIONAL, GPU_DECODE, GPU_FRAME_FILTER, GPU_FRAMES, SPECS, VENDOR_PRIORITY, Candidate, video_args
from .probe import MediaInfo
from .tools import FFMPEG, FFMPEG_VMAF, ToolError, run

_log = logging.getLogger("mediaconverter")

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


def test_encoder(encoder: str) -> tuple[bool, str]:
    """One test encode now, whatever `detect` found at the start: (whether it worked, the encoder's last line)."""
    return _test(encoder)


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
_decode_run = threading.Lock()
_checks = 0   # self-test runs under way (start_checks); the pages say "GPU checks running" meanwhile


def _picture_hash(binary: str, pre: list[str], clip: str) -> str:
    """MD5 of every decoded frame of a clip, in one fixed pixel format."""
    return run([binary, "-hide_banner", "-v", "error", *pre, "-i", clip, "-map", "0:v:0", "-pix_fmt", "yuv420p10le",
                "-f", "md5", "-"], timeout=120).stdout.strip()


def _filtered_hash(binary: str, pre: list[str], clip: str, filters: str) -> str:
    """One hash over the pictures a filter chain lets through, as 10-bit 4:2:0."""
    return run([binary, "-hide_banner", "-v", "error", *pre, "-i", clip, "-map", "0:v:0", "-vf", filters, "-fps_mode", "passthrough",
                "-f", "md5", "-"], timeout=120).stdout.strip()


def _last_line(exc: Exception) -> str:
    return ((getattr(exc, "stderr", "") or str(exc)).strip().splitlines() or [str(exc)])[-1][:200]


def gpu_decode(force: bool = False) -> dict:
    """Whether decoding on the NVIDIA GPU works here, tested once.

    A test clip is decoded on the CPU and on the GPU by each ffmpeg build, and the pictures
    must be identical bit for bit before GPU decoding is used for encodes ("available") or
    for quality measurement ("measure"). Any failure leaves the CPU decoder in use.

    Two more uses are tested the same way, each only where the plain test passed:
      "select"  frames of a spaced quality check are dropped while still on the GPU, so only the
                kept ones are copied to memory. The kept pictures must equal those selected
                after decoding.
      "frames"  the full encode keeps its frames on the GPU from decoder to encoder. Per source
                bit depth ({8: bool, 10: bool}): the pictures the encoder is handed must equal
                those of the present path, where they pass through memory, and an encode that
                way must run. Sample trials always take the present path, so this has to be exact
                or the search would have tuned for other pictures than the encode gets.
    """
    import os
    import tempfile
    with _lock:
        if _decode is not None and not force:
            return _decode
    with _decode_run:   # one test at a time: a caller that arrives while it runs waits for its answer
        with _lock:
            if _decode is not None and not force:
                return _decode
        return _test_gpu_decode(os, tempfile)


def _test_gpu_decode(os, tempfile) -> dict:
    global _decode
    nvidia = [n for n, d in detect().items() if d["available"] and SPECS[n].vendor == "nvidia"]
    # "applicable" is False on a system without an NVIDIA encoder, where the setting simply does nothing.
    result = {"applicable": bool(nvidia), "available": False, "measure": False, "select": False, "frames": {8: False, 10: False}, "detail": ""}
    if not nvidia:
        result["detail"] = "no working NVIDIA encoder on this system"
    else:
        try:
            with tempfile.TemporaryDirectory(prefix="vc-decode-") as folder:
                clips = []
                for name, codec in (("h264.mkv", ["-c:v", "libx264", "-pix_fmt", "yuv420p"]),
                                    ("hevc10.mkv", ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error"])):
                    clip = os.path.join(folder, name)
                    # 5 seconds, so the selection test crosses a period of the grouped spacings (97 frames)
                    run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=5",
                         *codec, clip], timeout=120)
                    clips.append(clip)
                depths = (8, 10)   # of the two clips, in order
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
                        notes.append(f"{'encode' if key == 'available' else 'measurement'} build: {_last_line(exc)}")
                if result["measure"]:
                    from .quality import group_select
                    try:
                        keep = f"select='{group_select(12)}'"
                        same = all(_filtered_hash(FFMPEG_VMAF, GPU_FRAMES, c, f"{keep},hwdownload,format={'p010le' if depth == 10 else 'nv12'},format=yuv420p10le")
                                   == _filtered_hash(FFMPEG_VMAF, [], c, f"{keep},format=yuv420p10le") for c, depth in zip(clips, depths))
                        result["select"] = same
                        if not same:
                            notes.append("frames selected on the GPU differ from those selected after decoding, so they are selected after decoding")
                    except Exception as exc:
                        notes.append(f"selecting frames on the GPU: {_last_line(exc)}")
                if result["available"]:
                    for clip, depth in zip(clips, depths):
                        try:
                            same = (_filtered_hash(FFMPEG, GPU_FRAMES, clip, f"{GPU_FRAME_FILTER},hwdownload,format=p010le")
                                    == _filtered_hash(FFMPEG, GPU_DECODE, clip, "format=p010le"))
                            if same:  # and the encode itself, that way
                                info = MediaInfo(path="", size=0, duration=2, container="", fps=24, gpu_decode=True, gpu_frames=True, bit_depth=depth)
                                va = video_args(Candidate(nvidia[0], "probe"), SPECS[nvidia[0]].q_start, info)
                                run([FFMPEG, "-hide_banner", "-v", "error", *va.pre_input, "-i", clip, "-vf", ",".join(va.filters), *va.codec,
                                     "-f", "null", "-"], timeout=120)
                            result["frames"][depth] = same
                            if not same:
                                notes.append(f"{depth}-bit sources: frames kept on the GPU reach the encoder with other values than through memory, "
                                             "so they go through memory")
                        except Exception as exc:
                            notes.append(f"keeping {depth}-bit frames on the GPU: {_last_line(exc)}")
                result["detail"] = "; ".join(notes) or ("GPU and CPU decoding give identical pictures in both ffmpeg builds; frames can be selected "
                                                         "on the GPU and kept there for the encode")
        except Exception as exc:
            result["detail"] = f"self-test could not run: {exc}"
    if result["applicable"]:
        _log.info("GPU decode self-test: encode %s, measurement %s, selecting frames on the GPU %s, frames kept on the GPU for the encode: "
                  "8-bit %s, 10-bit %s. %s", *("yes" if x else "no" for x in (result["available"], result["measure"], result["select"],
                                                                             result["frames"][8], result["frames"][10])), result["detail"])
    with _lock:
        _decode = result
    return result


_half: dict[str, dict] = {}
HALF_STEP_Q = 26  # the three test encodes are made at this level, half a step above it and one step above it


def _probe_size(encoder: str, q: float, clip: str, folder: str) -> int:
    import os
    info = MediaInfo(path="", size=0, duration=2, container="", fps=24, width=1280, height=720)
    va = video_args(Candidate(encoder, "probe"), q, info)
    out = os.path.join(folder, f"q{q:g}.mkv")
    cmd = [FFMPEG, "-hide_banner", "-v", "error", "-y", *va.pre_input, "-i", clip]
    if va.filters:
        cmd += ["-vf", ",".join(va.filters)]
    run([*cmd, *va.codec, "-an", out], timeout=180)
    return os.path.getsize(out)


def half_steps(encoder: str, force: bool = False) -> dict:
    """Whether this encoder acts on half a step of its quality level here, tested once and written to the log.

    ffmpeg accepts a fraction for some encoders, but that does not show that the hardware uses
    it. So the same noisy test clip is encoded at a whole level, half a step above it and a whole
    step above it. Half steps are used only when the middle output's size lies strictly between
    the other two. {"usable", "detail", "sizes"}; any failure means whole steps.
    """
    import os
    import tempfile
    with _lock:
        if encoder in _half and not force:
            return _half[encoder]
    label = SPECS[encoder].label
    result = {"usable": False, "detail": "", "sizes": {}}
    if encoder not in FRACTIONAL:
        result["detail"] = f"{label} takes whole quality levels only"
        _log.info("Half steps: not possible with %s (it takes whole quality levels only). Whole steps are used.", label)
    else:
        try:
            with tempfile.TemporaryDirectory(prefix="vc-half-") as folder:
                clip = os.path.join(folder, "clip.mkv")
                # Noise over moving shapes: the size then follows the quality level closely.
                run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                     "testsrc2=size=1280x720:rate=24:duration=2,noise=alls=14:allf=t", "-c:v", "libx264", "-preset", "ultrafast",
                     "-qp", "8", "-pix_fmt", "yuv420p", clip], timeout=120)
                sizes = {q: _probe_size(encoder, q, clip, folder) for q in (HALF_STEP_Q, HALF_STEP_Q + 0.5, HALF_STEP_Q + 1)}
            low, mid, high = (sizes[q] for q in sorted(sizes))
            result["sizes"] = {f"{q:g}": size for q, size in sizes.items()}
            shown = ", ".join(f"q {q:g} gave {size:,} bytes" for q, size in sorted(sizes.items()))
            if low > mid > high:
                result["usable"] = True
                result["detail"] = f"{label} acts on half a step ({shown})"
                _log.info("Half steps: possible with %s. Test clip: %s. The quality search and retries use steps of 0.5.", label, shown)
            else:
                why = ("the half step gave the same size as a whole step" if mid in (low, high)
                       else "a whole step did not change the size" if low == high else "the half step's size was not between the whole steps")
                result["detail"] = f"{label} does not act on half a step: {why} ({shown})"
                _log.warning("Half steps: NOT possible with %s: %s. Test clip: %s. Whole steps are used.", label, why, shown)
        except Exception as exc:
            reason = (getattr(exc, "stderr", "") or str(exc)).strip().splitlines()[-1:] or ["unknown error"]
            result["detail"] = f"the half-step test could not run with {label}: {reason[0][:200]}"
            _log.warning("Half steps: NOT possible with %s: the test could not run (%s). Whole steps are used.", label, reason[0][:200])
    with _lock:
        _half[encoder] = result
    return result


def half_step_report(force: bool = False) -> dict[str, dict]:
    """The half-step test results so far. Hardware encoders are tested here if they have not been;
    a CPU encoder's test takes several seconds, so it appears once a job has used that encoder."""
    for name, d in detect().items():
        if d["available"] and d["vendor"] != "cpu":
            half_steps(name, force)
    with _lock:
        return dict(_half)


def run_checks(force: bool = False) -> None:
    """The GPU self-tests (decoding, half steps of the quality level), one after the other. They take some
    twenty seconds on a GPU, so they run on a thread of their own after a start (`start_checks`) and no page waits."""
    global _checks
    try:
        gpu_decode(force)
        half_step_report(force)
    except Exception as exc:   # each test reports its own failure; this is only what nobody expected
        _log.warning("GPU checks: stopped by %s: %s", type(exc).__name__, exc)
    finally:
        with _lock:
            _checks -= 1


def start_checks(force: bool = False) -> bool:
    """Start the self-tests in the background unless a run is under way. True when a run was started."""
    global _checks
    with _lock:
        if _checks:
            return False
        _checks += 1
    threading.Thread(target=run_checks, args=(force,), name="vc-gpu-checks", daemon=True).start()
    return True


def checks_known() -> dict:
    """What the self-tests have found so far, without running any, for a page that must answer at once.
    "checking" is true while a run is under way or the decoding test has no result yet."""
    with _lock:
        return {"gpu_decode": _decode, "half_steps": dict(_half), "checking": bool(_checks) or _decode is None}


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
