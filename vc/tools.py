"""Locations of external binaries and a small subprocess helper."""
from __future__ import annotations

import os
import subprocess

FFMPEG = os.environ.get("VC_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("VC_FFPROBE", "ffprobe")
# Quality measurement may use a different ffmpeg build: the hardware-enabled
# build in the image has no libvmaf, so a second static build provides it.
FFMPEG_VMAF = os.environ.get("VC_FFMPEG_VMAF", FFMPEG)


class ToolError(RuntimeError):
    def __init__(self, message: str, stderr: str = ""):
        super().__init__(message)
        self.stderr = stderr


def run(cmd: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    """Run a command, raising ToolError with the tail of stderr on failure."""
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise ToolError(f"{cmd[0]} exited with code {proc.returncode}", tail)
    return proc


class Cancelled(Exception):
    pass


def run_ffmpeg(args: list[str], duration: float = 0.0, on_progress=None, cancel=None, binary: str | None = None) -> None:
    """Run ffmpeg with machine-readable progress.

    on_progress(fraction, fps, speed) is called about once a second.
    cancel is a threading.Event; when set the process is terminated and Cancelled raised.
    """
    import tempfile

    cmd = [binary or FFMPEG, "-hide_banner", "-nostdin", "-y", "-v", "error", "-nostats", "-progress", "pipe:1", *args]
    with tempfile.TemporaryFile(mode="w+", errors="replace") as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True, errors="replace")
        fps = speed = 0.0
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                if cancel is not None and cancel.is_set():
                    proc.terminate()
                    break
                key, _, value = line.strip().partition("=")
                if key == "fps":
                    fps = _float(value)
                elif key == "speed":
                    speed = _float(value.rstrip("x"))
                elif key in ("out_time_us", "out_time_ms") and on_progress and duration > 0:
                    seconds = _float(value) / 1_000_000
                    on_progress(max(0.0, min(1.0, seconds / duration)), fps, speed)
        finally:
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if proc.returncode != 0:
            err.seek(0)
            tail = "\n".join(err.read().strip().splitlines()[-15:])
            raise ToolError(f"ffmpeg exited with code {proc.returncode}", tail)


def _float(value: str) -> float:
    try:
        return float(value)
    except ValueError:
        return 0.0
