"""Locations of external binaries and a small subprocess helper."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

FFMPEG = os.environ.get("VC_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("VC_FFPROBE", "ffprobe")
# Quality measurement may use a different ffmpeg build: the hardware-enabled
# build in the image has no libvmaf, so a second static build provides it.
FFMPEG_VMAF = os.environ.get("VC_FFMPEG_VMAF", FFMPEG)
# Dolby Vision and HDR10+ metadata is carried across an encode with these. All optional:
# without them such sources are left alone.
DOVI_TOOL = os.environ.get("VC_DOVI_TOOL", "dovi_tool")
HDR10PLUS_TOOL = os.environ.get("VC_HDR10PLUS_TOOL", "hdr10plus_tool")
MKVMERGE = os.environ.get("VC_MKVMERGE", "mkvmerge")
MKVEXTRACT = os.environ.get("VC_MKVEXTRACT", "mkvextract")
MKVPROPEDIT = os.environ.get("VC_MKVPROPEDIT", "mkvpropedit")


def installed(binary: str) -> bool:
    return shutil.which(binary) is not None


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


def _tail(stream) -> str:
    stream.seek(0)
    # Progress bars redraw one line with carriage returns; keep what a terminal would show last.
    lines = [line.split("\r")[-1] for line in stream.read().strip().splitlines()]
    return "\n".join(line for line in lines if line.strip())[-4000:].strip()


def _wait(procs: list[subprocess.Popen], cancel) -> None:
    """Wait for every process, stopping them all when cancel is set."""
    try:
        while any(p.poll() is None for p in procs):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            try:
                procs[-1].wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                pass
            if procs[-1].poll() is not None:  # the reader is gone; a writer still running is blocked on the pipe
                for p in procs[:-1]:
                    try:
                        p.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        p.terminate()
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()


def run_tool(cmd: list[str], cancel=None, ok: tuple[int, ...] = (0,)) -> str:
    """Run a long command that can be cancelled. Returns what it printed."""
    with tempfile.TemporaryFile(mode="w+", errors="replace") as out:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
        _wait([proc], cancel)
        text = _tail(out)
        if proc.returncode not in ok:
            raise ToolError(f"{os.path.basename(cmd[0])} exited with code {proc.returncode}", "\n".join(text.splitlines()[-15:]))
        return text


def run_piped(producer: list[str], consumer: list[str], cancel=None) -> str:
    """producer | consumer, without a shell. Returns what the consumer printed."""
    with tempfile.TemporaryFile(mode="w+", errors="replace") as err, tempfile.TemporaryFile(mode="w+", errors="replace") as out:
        first = subprocess.Popen(producer, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err)
        try:
            second = subprocess.Popen(consumer, stdin=first.stdout, stdout=out, stderr=subprocess.STDOUT)
        except OSError:
            first.kill()
            first.wait()
            raise
        first.stdout.close()  # type: ignore[union-attr]  # the consumer holds the only read end now
        _wait([first, second], cancel)
        text = _tail(out)
        if second.returncode != 0:
            raise ToolError(f"{os.path.basename(consumer[0])} exited with code {second.returncode}", "\n".join(text.splitlines()[-15:]))
        if first.returncode != 0:
            raise ToolError(f"{os.path.basename(producer[0])} exited with code {first.returncode}", "\n".join(_tail(err).splitlines()[-15:]))
        return text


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
