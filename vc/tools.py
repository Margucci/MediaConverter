"""Locations of external binaries and a small subprocess helper."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import time

_log = logging.getLogger("mediaconverter")
TAIL_LINES = 40  # lines of a failed tool's output that are kept for the job and the log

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
        tail = "\n".join(proc.stderr.strip().splitlines()[-TAIL_LINES:])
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
            raise ToolError(f"{os.path.basename(cmd[0])} exited with code {proc.returncode}", "\n".join(text.splitlines()[-TAIL_LINES:]))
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
            raise ToolError(f"{os.path.basename(consumer[0])} exited with code {second.returncode}", "\n".join(text.splitlines()[-TAIL_LINES:]))
        if first.returncode != 0:
            raise ToolError(f"{os.path.basename(producer[0])} exited with code {first.returncode}", "\n".join(_tail(err).splitlines()[-TAIL_LINES:]))
        return text


class ErrorLines:
    """What ffmpeg printed at error level during a run, each line with the media time the run had reached.

    A run that succeeds can still print here: a decoder that meets damaged data reports it,
    conceals it and carries on. Without this the report is thrown away with the exit code.
    """

    def __init__(self, keep: int = 400):
        self.lines: list[tuple[float, str]] = []
        self.total = 0
        self.position = 0.0   # media seconds reached, from ffmpeg's progress
        self._keep = keep
        self._tail: list[str] = []

    def add(self, line: str) -> None:
        line = line.rstrip()
        if not line:
            return
        self.total += 1
        if len(self.lines) < self._keep:
            self.lines.append((self.position, line))
        self._tail = (self._tail + [line])[-TAIL_LINES:]

    def tail(self) -> str:
        return "\n".join(self._tail)

    def reset(self) -> None:
        """Forget everything, before the same command is run again."""
        self.lines, self.total, self.position, self._tail = [], 0, 0.0, []


# A step that reports no new frame, time or byte for this long is taken to be hung. It is stopped
# and run once more; a second stall fails the job. (ffmpeg prints its progress twice a second
# whether or not anything moved, so silence alone is not the test: the numbers have to change.)
STALL_SECONDS = float(os.environ.get("VC_STALL_SECONDS", "600"))
_MOVING = ("frame", "out_time_us", "out_time_ms", "total_size")
_PROGRESS_KEYS = set(_MOVING) | {"fps", "bitrate", "out_time", "dup_frames", "drop_frames", "speed", "progress"}


class Stalled(ToolError):
    """A tool stopped making progress and was stopped."""


def _stall_text() -> str:
    minutes = STALL_SECONDS / 60
    return f"{minutes:g} minute{'' if minutes == 1 else 's'}" if minutes >= 1 else f"{STALL_SECONDS:g} seconds"


class _Watch:
    """Stops processes when the job is cancelled or when nothing has moved for STALL_SECONDS."""

    def __init__(self, procs: list[subprocess.Popen], cancel):
        import threading
        self.procs, self.cancel = procs, cancel
        self.last = time.monotonic()
        self.stalled = False
        self._seen: dict = {}
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def moved(self, key, value) -> None:
        """Note a progress value; the clock restarts when it differs from the last one seen."""
        if self._seen.get(key) != value:
            self._seen[key] = value
            self.last = time.monotonic()

    def _run(self) -> None:
        while not self._done.wait(0.25):
            if all(p.poll() is not None for p in self.procs):
                return
            cancelled = self.cancel is not None and self.cancel.is_set()
            if not cancelled and time.monotonic() - self.last <= STALL_SECONDS:
                continue
            self.stalled = not cancelled
            for p in self.procs:
                if p.poll() is None:
                    p.terminate() if cancelled else p.kill()
            return

    def close(self) -> None:
        self._done.set()
        self._thread.join(timeout=5)


def run_ffmpeg(args: list[str], duration: float = 0.0, on_progress=None, cancel=None, binary: str | None = None,
               errors: ErrorLines | None = None) -> dict:
    """Run ffmpeg with machine-readable progress. Returns {"frames": frames written, "stalls": times it was restarted}.

    on_progress(fraction, fps, speed) is called about once a second.
    cancel is a threading.Event; when set the process is terminated and Cancelled raised.
    errors, when given, collects every error-level line, also from a run that succeeds.
    A run that makes no progress for STALL_SECONDS is stopped and started once more; if that
    one stalls too, Stalled is raised.
    """
    for attempt in (1, 2):
        try:
            result = _ffmpeg_once(args, duration, on_progress, cancel, binary, errors)
            result["stalls"] = attempt - 1
            return result
        except Stalled as exc:
            if attempt == 2:
                raise Stalled(f"ffmpeg stopped making progress twice ({_stall_text()} each time) and was stopped", exc.stderr) from None
            _log.warning("ffmpeg made no progress for %s and was stopped; running the step once more", _stall_text())
            if errors is not None:
                errors.reset()
    raise AssertionError("unreachable")


def _ffmpeg_once(args: list[str], duration: float, on_progress, cancel, binary: str | None, errors: ErrorLines | None) -> dict:
    import threading

    cmd = [binary or FFMPEG, "-hide_banner", "-nostdin", "-y", "-v", "error", "-nostats", "-progress", "pipe:1", *args]
    with tempfile.TemporaryFile(mode="w+", errors="replace") as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE if errors is not None else err,
                                text=True, errors="replace")
        watch = _Watch([proc], cancel)
        reader = None
        if errors is not None:  # read as it arrives, so each line can be given the time the run had reached
            def drain():
                for line in proc.stderr:  # type: ignore[union-attr]
                    errors.add(line)
            reader = threading.Thread(target=drain, daemon=True)
            reader.start()
        fps = speed = 0.0
        frames = 0
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                key, _, value = line.strip().partition("=")
                if key in _MOVING:
                    watch.moved(key, value)
                if key == "fps":
                    fps = _float(value)
                elif key == "speed":
                    speed = _float(value.rstrip("x"))
                elif key == "frame":
                    frames = int(_float(value))
                elif key in ("out_time_us", "out_time_ms"):
                    seconds = _float(value) / 1_000_000
                    if errors is not None and seconds > 0:
                        errors.position = seconds
                    if on_progress and duration > 0:
                        on_progress(max(0.0, min(1.0, seconds / duration)), fps, speed)
        finally:
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            watch.close()
            if reader is not None:
                reader.join(timeout=10)
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if errors is not None:
            tail = errors.tail()
        else:
            err.seek(0)
            tail = "\n".join(err.read().strip().splitlines()[-TAIL_LINES:])
        if watch.stalled:
            raise Stalled(f"ffmpeg made no progress for {_stall_text()} and was stopped", tail)
        if proc.returncode != 0:
            raise ToolError(f"ffmpeg exited with code {proc.returncode}", tail)
        return {"frames": frames}


def run_encode_into_score(encode: list[str], score: list[str], expected_frames: int = 0, on_progress=None, cancel=None,
                          keep: str | None = None) -> dict:
    """Run an encode whose output is scored while it is produced: `FFMPEG encode | FFMPEG_VMAF score`.

    `encode` must write its output to pipe:1 and `score` must read it from pipe:0. The bytes that
    pass between them are counted (the size of the encoded stream) and, with `keep`, also written
    to that file. on_progress(fraction) follows the frames scored out of `expected_frames`.
    Returns {"bytes", "encoded": frames the encoder wrote, "scored": frames the scorer compared}.
    """
    import threading

    producer = subprocess.Popen([FFMPEG, "-hide_banner", "-nostdin", "-y", "-v", "error", "-nostats", "-progress", "pipe:2", *encode],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        consumer = subprocess.Popen([FFMPEG_VMAF, "-hide_banner", "-y", "-v", "error", "-nostats", "-progress", "pipe:1", *score],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError:
        producer.kill()
        producer.wait()
        raise
    watch = _Watch([producer, consumer], cancel)
    state = {"bytes": 0, "encoded": 0, "scored": 0}
    said: dict[str, list[str]] = {"encode": [], "score": []}

    def pump():
        sink = open(keep, "wb") if keep else None
        try:
            while True:
                chunk = producer.stdout.read(1 << 18)  # type: ignore[union-attr]
                if not chunk:
                    break
                state["bytes"] += len(chunk)
                if sink:
                    sink.write(chunk)
                consumer.stdin.write(chunk)  # type: ignore[union-attr]
        except (BrokenPipeError, ValueError, OSError):
            pass  # the scorer went away; its exit code and output say why
        finally:
            if sink:
                sink.close()
            try:
                consumer.stdin.close()  # type: ignore[union-attr]
            except OSError:
                pass

    def encoder_said():
        for raw in producer.stderr:  # type: ignore[union-attr]
            line = raw.decode("utf-8", "replace").strip()
            key, sep, value = line.partition("=")
            if sep and key in _PROGRESS_KEYS:
                if key == "frame":
                    state["encoded"] = int(_float(value))
                    watch.moved("encoded", value)
            elif line:
                said["encode"] = (said["encode"] + [line])[-TAIL_LINES:]

    def scorer_said():
        for raw in consumer.stderr:  # type: ignore[union-attr]
            line = raw.decode("utf-8", "replace").strip()
            if line:
                said["score"] = (said["score"] + [line])[-TAIL_LINES:]

    threads = [threading.Thread(target=f, daemon=True) for f in (pump, encoder_said, scorer_said)]
    for t in threads:
        t.start()
    try:
        for raw in consumer.stdout:  # type: ignore[union-attr]
            key, _, value = raw.decode("utf-8", "replace").strip().partition("=")
            if key == "frame":
                state["scored"] = int(_float(value))
                watch.moved("scored", value)
                if on_progress and expected_frames > 0:
                    on_progress(max(0.0, min(1.0, state["scored"] / expected_frames)))
    finally:
        for proc in (consumer, producer):
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        watch.close()
        for t in threads:
            t.join(timeout=10)
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if watch.stalled:
        raise Stalled(f"the sample encode or its scoring made no progress for {_stall_text()} and was stopped",
                      "\n".join(said["encode"] + said["score"]))
    if producer.returncode != 0:
        raise ToolError(f"ffmpeg exited with code {producer.returncode}", "\n".join(said["encode"]))
    if consumer.returncode != 0:
        raise ToolError(f"ffmpeg (scoring) exited with code {consumer.returncode}", "\n".join(said["score"]))
    return state


def _float(value: str) -> float:
    try:
        return float(value)
    except ValueError:
        return 0.0
