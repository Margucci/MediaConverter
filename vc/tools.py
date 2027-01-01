"""Locations of external binaries, and how every process of a job is started, limited, paused and stopped."""
from __future__ import annotations

import contextlib
import contextvars
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import weakref

from . import cpu

_log = logging.getLogger("mediaconverter")
TAIL_LINES = 40  # lines of a failed tool's output that are kept for the job and the log

FFMPEG = os.environ.get("VC_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("VC_FFPROBE", "ffprobe")
# Quality measurement may use a different ffmpeg build: the hardware-enabled
# build in the image has no libvmaf, so a second static build provides it.
FFMPEG_VMAF = os.environ.get("VC_FFMPEG_VMAF", FFMPEG)


def installed(binary: str) -> bool:
    return shutil.which(binary) is not None


class ToolError(RuntimeError):
    def __init__(self, message: str, stderr: str = ""):
        super().__init__(message)
        self.stderr = stderr


class Cancelled(Exception):
    pass


def out_of_video_memory(exc: BaseException) -> bool:
    """Whether a tool ended because the graphics card had no memory left (NVENC and CUDA both say "out of memory").

    The host running out of memory reads "Cannot allocate memory" and is not meant.
    """
    return isinstance(exc, ToolError) and "out of memory" in f"{exc} {exc.stderr or ''}".lower()


# Work: one job's hold on its processes ------------------------------------------------------
#
# Every process started for a job goes through spawn(). That is the one place where the CPU limit
# is applied (the child inherits the CPUs its starting thread is pinned to), where a paused job
# waits before it starts anything new, and where the process is noted so that a pause can stop it
# and a resume can let it go on. Work that belongs to no job (self-tests at start-up, a Test bench
# scan) uses the limits of the saved settings and cannot be paused.

_work: contextvars.ContextVar["Work | None"] = contextvars.ContextVar("vc_work", default=None)
_default_limits: cpu.Limits | None = None
_scoring: "weakref.WeakSet[Work]" = weakref.WeakSet()   # works that have started a scoring process
_scoring_lock = threading.Lock()


def configure(settings: dict) -> cpu.Limits:
    """Take the CPU limit from the saved settings for work that belongs to no job. Called at start-up and on every change."""
    global _default_limits
    _default_limits = cpu.limits(settings)
    return _default_limits


class Work:
    """The processes of one job: which CPUs they may use, and whether they are paused."""

    def __init__(self, limits: cpu.Limits | None = None, label: str = ""):
        self.limits, self.label = limits, label
        self._lock = threading.Lock()
        self._procs: list[tuple[subprocess.Popen, bool]] = []   # (process, is scoring)
        self._go = threading.Event()
        self._go.set()
        self._paused_at: float | None = None
        self._paused_total = 0.0

    @property
    def paused(self) -> bool:
        return not self._go.is_set()

    def paused_seconds(self) -> float:
        """Time spent paused so far, the present pause included. Steps subtract it from their own time."""
        with self._lock:
            return self._paused_total + (time.monotonic() - self._paused_at if self._paused_at is not None else 0.0)

    def _signal(self, sig: int) -> None:
        for proc, _ in self._procs:
            if proc.poll() is None:
                try:
                    os.kill(proc.pid, sig)
                except OSError:
                    pass  # it ended in between

    def pause(self) -> bool:
        """Stop every running process where it is. They keep their memory, their files and their GPU session."""
        with self._lock:
            if self._paused_at is not None:
                return False
            self._paused_at = time.monotonic()
            self._go.clear()
            self._signal(signal.SIGSTOP)
            return True

    def resume(self) -> bool:
        with self._lock:
            if self._paused_at is None:
                return False
            self._paused_total += time.monotonic() - self._paused_at
            self._paused_at = None
            self._signal(signal.SIGCONT)
            self._go.set()
            return True

    def wait_while_paused(self, cancel=None) -> None:
        """Called before a process is started: a paused job starts nothing new. A cancelled one raises."""
        while not self._go.wait(0.25):
            if cancel is not None and cancel.is_set():
                raise Cancelled()

    def add(self, proc: subprocess.Popen, scoring: bool) -> None:
        with self._lock:
            self._procs = [(p, s) for p, s in self._procs if p.poll() is None] + [(proc, scoring)]
            if self._paused_at is not None:  # paused between the wait and the start
                try:
                    os.kill(proc.pid, signal.SIGSTOP)
                except OSError:
                    pass
        if scoring:
            with _scoring_lock:
                _scoring.add(self)

    def scoring_now(self) -> bool:
        with self._lock:
            return any(s and p.poll() is None for p, s in self._procs)


def current() -> "Work | None":
    return _work.get()


@contextlib.contextmanager
def working(work: "Work | None"):
    """Everything started inside belongs to `work` (in this thread, and in threads started through carried()).

    The thread itself is held to the job's CPUs as well, so work done inside the app for the job
    (the audio measure, reading scores) keeps to the limit like the processes it starts.
    """
    token = _work.set(work)
    try:
        with _pinned(work.limits.all if work is not None and work.limits is not None else None):
            yield work
    finally:
        _work.reset(token)


def carried(fn):
    """`fn`, to be run in another thread, with this thread's job."""
    context = contextvars.copy_context()
    return lambda *args, **kwargs: context.run(fn, *args, **kwargs)


def _limits() -> cpu.Limits | None:
    work = _work.get()
    return work.limits if work is not None and work.limits is not None else _default_limits


_cpu_encodes = 0   # full encodes running now whose frames are decoded or converted on the CPU


@contextlib.contextmanager
def encoding(on_cpu: bool):
    """Around a full encode. While one that handles its frames on the CPU runs, scoring that starts leaves it more CPUs."""
    global _cpu_encodes
    if not on_cpu:
        yield
        return
    with _scoring_lock:
        _cpu_encodes += 1
    try:
        yield
    finally:
        with _scoring_lock:
            _cpu_encodes -= 1


def _scoring_cpus(limits: cpu.Limits) -> tuple[int, ...]:
    return (limits.scoring_tight or limits.scoring) if _cpu_encodes else limits.scoring


def scoring_threads() -> int:
    """Threads a scoring process should start now: the scoring CPUs, shared with the other jobs that are scoring.

    The count is fixed when a process starts, so a verification that started alone keeps its
    threads when a search begins beside it. Both stay on the scoring CPUs whatever they start.
    """
    limits, mine = _limits(), _work.get()
    budget = len(_scoring_cpus(limits)) if limits is not None else (os.cpu_count() or 2)
    with _scoring_lock:
        others = sum(1 for work in _scoring if work is not mine and work.scoring_now())
    return max(cpu.MIN_SCORING_THREADS, budget // (others + 1))


@contextlib.contextmanager
def _pinned(cpus):
    """Pin the calling thread for the moment a process is started: the child inherits the CPUs and keeps them."""
    if not cpus or not hasattr(os, "sched_setaffinity"):
        yield
        return
    try:
        before = os.sched_getaffinity(0)
        os.sched_setaffinity(0, cpus)
    except OSError:
        yield  # CPUs this container no longer has: start unpinned
        return
    try:
        yield
    finally:
        try:
            os.sched_setaffinity(0, before)
        except OSError:
            pass


def spawn(cmd: list[str], scoring: bool = False, cancel=None, **options) -> subprocess.Popen:
    """Start a process for the current job. `scoring` marks quality scoring and sample trials, which keep off the reserved CPUs."""
    work, limits = _work.get(), _limits()
    if work is not None:
        work.wait_while_paused(cancel)
    with _pinned((_scoring_cpus(limits) if scoring else limits.all) if limits is not None else None):
        proc = subprocess.Popen(cmd, **options)
    if work is not None:
        work.add(proc, scoring)
    return proc


def run(cmd: list[str], timeout: float | None = None, text: bool = True, check: bool = True) -> subprocess.CompletedProcess:
    """Run a command and return what it printed, raising ToolError with the tail of stderr on failure.

    `timeout` does not run while the job is paused. With check=False a failure is returned, not raised.
    subprocess.TimeoutExpired is raised as usual when the time is up.
    """
    work = _work.get()
    proc = spawn(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                 **({"text": True, "errors": "replace"} if text else {}))
    left = timeout
    while True:
        began = time.monotonic()
        try:
            out, err = proc.communicate(timeout=None if left is None else min(left, 1.0))
            break
        except subprocess.TimeoutExpired:
            if work is not None and work.paused:
                continue
            left -= time.monotonic() - began  # type: ignore[operator]
            if left <= 0:
                proc.kill()
                proc.communicate()
                raise subprocess.TimeoutExpired(cmd, timeout) from None  # type: ignore[arg-type]
    done = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    if check and proc.returncode != 0:
        said = err if text else err.decode("utf-8", "replace")
        raise ToolError(f"{cmd[0]} exited with code {proc.returncode}", "\n".join(said.strip().splitlines()[-TAIL_LINES:]))
    return done


class ErrorLines:
    """What ffmpeg printed at error level during a run, each line with the media time the run had reached.

    A run that succeeds can still print here: a decoder that meets damaged data reports it,
    conceals it and carries on. Without this the report is thrown away with the exit code.
    """

    def __init__(self, keep: int = 400):
        self.lines: list[tuple[float, str]] = []
        self.total = 0
        self.position = 0.0   # media seconds reached, from ffmpeg's progress
        self.frames = 0       # pictures written so far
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
        self.procs, self.cancel = procs, cancel
        self.work = _work.get()   # the watching thread is not the job's thread, so the job is noted here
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
            if self.work is not None and self.work.paused:
                if not cancelled:
                    self.last = time.monotonic()   # a paused job is not a stalled one: the clock starts again on resume
                    continue
                self.work.resume()                 # a stopped process acts on a request to end only once it runs again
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
               errors: ErrorLines | None = None, scoring: bool = False, frames: int = 0, rate: float = 0.0) -> dict:
    """Run ffmpeg with machine-readable progress. Returns {"frames": frames written, "stalls": times it was restarted}.

    on_progress(fraction, fps, speed) is called about once a second. The fraction is the output's
    time over `duration`, or, when `frames` says how many frames the run will write, the frames
    written over that number. Give `frames` whenever the output's clock is not the file's own
    (scoring retimes its frames, and a spaced pass writes only the frames it keeps).
    Give `rate`, the source's frames per second, for a run that writes the source's own pictures
    beside other tracks: the position and the speed are then taken from the pictures written.
    ffmpeg's own clock and speed follow the track that is furthest behind, and a subtitle track
    that has not had a line yet holds them at nothing for the whole run.
    cancel is a threading.Event; when set the process is terminated and Cancelled raised.
    errors, when given, collects every error-level line, also from a run that succeeds.
    scoring marks quality scoring, which stays off the CPUs reserved for the encoder (vc/cpu.py).
    A run that makes no progress for STALL_SECONDS is stopped and started once more; if that
    one stalls too, Stalled is raised.
    """
    for attempt in (1, 2):
        try:
            result = _ffmpeg_once(args, duration, on_progress, cancel, binary, errors, scoring, frames, rate)
            result["stalls"] = attempt - 1
            return result
        except Stalled as exc:
            if attempt == 2:
                raise Stalled(f"ffmpeg stopped making progress twice ({_stall_text()} each time) and was stopped", exc.stderr) from None
            _log.warning("ffmpeg made no progress for %s and was stopped; running the step once more", _stall_text())
            if errors is not None:
                errors.reset()
    raise AssertionError("unreachable")


def _ffmpeg_once(args: list[str], duration: float, on_progress, cancel, binary: str | None, errors: ErrorLines | None,
                 scoring: bool = False, expected: int = 0, rate: float = 0.0) -> dict:
    cmd = [binary or FFMPEG, "-hide_banner", "-nostdin", "-y", "-v", "error", "-nostats", "-progress", "pipe:1", *args]
    with tempfile.TemporaryFile(mode="w+", errors="replace") as err:
        proc = spawn(cmd, scoring=scoring, cancel=cancel, stdout=subprocess.PIPE, stderr=subprocess.PIPE if errors is not None else err,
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
                    if rate > 0:  # by the pictures written, see run_ffmpeg()
                        seconds, speed = frames / rate, fps / rate
                    if errors is not None:
                        errors.frames = frames
                        if seconds > 0:
                            errors.position = seconds
                    if on_progress and expected > 0:
                        on_progress(max(0.0, min(1.0, frames / expected)), fps, speed)
                    elif on_progress and duration > 0:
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
    producer = spawn([FFMPEG, "-hide_banner", "-nostdin", "-y", "-v", "error", "-nostats", "-progress", "pipe:2", *encode],
                     scoring=True, cancel=cancel, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        consumer = spawn([FFMPEG_VMAF, "-hide_banner", "-y", "-v", "error", "-nostats", "-progress", "pipe:1", *score],
                         scoring=True, cancel=cancel, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except (OSError, Cancelled):
        producer.kill()
        producer.wait()
        raise
    watch = _Watch([producer, consumer], cancel)
    state = {"bytes": 0, "encoded": 0, "scored": 0}
    said: dict[str, list[str]] = {"encode": [], "score": []}
    # Set when the scorer went away while the encoder was still writing. Nothing reads the encoder's output
    # from then on, so it would stand still on a full pipe; it is ended here, and what the scorer said is
    # the reason to report. (Up to 0.18.1 the encoder was left to a 30 second wait and then reported, as
    # "ffmpeg exited with code -9", with a line of its progress for a reason.)
    cut = threading.Event()
    unkept: list[OSError] = []

    def end_encoder():
        cut.set()
        if producer.poll() is None:
            producer.kill()

    def pump():
        sink = None
        try:
            sink = open(keep, "wb") if keep else None
            while True:
                chunk = producer.stdout.read(1 << 18)  # type: ignore[union-attr]
                if not chunk:
                    break
                state["bytes"] += len(chunk)
                if sink:
                    sink.write(chunk)
                try:
                    consumer.stdin.write(chunk)  # type: ignore[union-attr]
                except (BrokenPipeError, ValueError, OSError):
                    end_encoder()   # the scorer went away; its exit code and output say why
                    break
        except (ValueError, OSError) as exc:   # the stream could not be kept, or a pipe was closed under the read
            unkept.append(exc if isinstance(exc, OSError) else OSError(str(exc)))
            if producer.poll() is None:
                producer.kill()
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
            if sep and (key in _PROGRESS_KEYS or key.startswith("stream_")):   # "stream_0_0_q=20.0" is progress too, and no reason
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
            if proc is consumer and consumer.returncode != 0 and producer.poll() is None:
                end_encoder()   # the scorer ended with an error: the encoder has nobody to write for
        watch.close()
        for t in threads:
            t.join(timeout=10)
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if watch.stalled:
        raise Stalled(f"the sample encode or its scoring made no progress for {_stall_text()} and was stopped",
                      "\n".join(said["encode"] + said["score"]))
    if cut.is_set():   # the encoder's own exit code is that of being ended here and says nothing
        if consumer.returncode != 0:
            raise ToolError(f"ffmpeg (scoring) exited with code {consumer.returncode}", "\n".join(said["score"]))
        raise ToolError("the scoring ended before the encode had finished", "\n".join(said["score"] or said["encode"]))
    if unkept:
        raise ToolError(f"the encoded stream could not be passed on: {unkept[0]}", "\n".join(said["encode"]))
    if producer.returncode != 0:
        raise ToolError(f"ffmpeg exited with code {producer.returncode}", "\n".join(said["encode"]))
    if consumer.returncode != 0:
        raise ToolError(f"ffmpeg (scoring) exited with code {consumer.returncode}", "\n".join(said["score"]))
    return state


# What ffmpeg prints last when a run ends early. None of it says why: the line before does.
CLOSING_LINES = ("Nothing was written into output file", "Conversion failed", "Error while filtering", "Terminating thread",
                 "Task finished with error", "Error sending frames to consumers", "Could not open encoder before EOF")


def named_reason(stderr: str | None, otherwise: str, paths: tuple = ()) -> str:
    """The last line of a failed ffmpeg run that names the reason, without the lines such a run always closes with.

    `paths` are taken out of the text: a line can name the file, and this goes into the log.
    """
    lines = [re.sub(r"^\[[^\]]*\]\s*", "", line.strip()) for line in (stderr or "").strip().splitlines() if line.strip()]
    telling = [line for line in lines if not any(mark in line for mark in CLOSING_LINES)]
    said = (telling or lines or [otherwise])[-1]
    for path in paths:
        if path:
            said = said.replace(str(path), "the file")
    return said[:300]


def _float(value: str) -> float:
    try:
        return float(value)
    except ValueError:
        return 0.0
