"""The side-by-side player: the original beside the optimized file, frame for frame.

A finished job names two files. `pair` says whether both can still be played, and why not.
While playing, one ffmpeg process joins the two into one H.264 stream (original in the upper
half, optimized in the lower, each at most 1920x1080); the page draws the halves over each
other with a divider. Paused, the page asks for the exact picture of each file as a PNG at
full resolution.

What makes the pairs right (each of these was a wrong frame or a wrong position before it was
found; tests/test_player_pairing.py holds them in place):
  * Each file is cut on its own clock (-copyts and trim), counted from its own first picture.
    The two files start at different times, and Matroska rounds times to a millisecond.
  * The cut lies between two pictures (`back` before the picture wanted), never on a picture.
  * ffprobe's "%+seconds" counts from the keyframe it lands on: an absolute end is given.
  * -avoid_negative_ts disabled, or the AAC start delay moves every picture but the first.
  * A transport stream has no index and a seek can land late: it is entered 12 seconds early.

Only one player runs at a time for the whole app: opening a second takes the first one's place.
The processes run under their own tools.Work, inside the CPU limit, and belong to no job.
"""
from __future__ import annotations

import math
import os
import secrets
import stat
import subprocess
import tempfile
import threading
import time

from . import config, cpu, hardware, log, tools
from .encoders import GPU_FRAMES
from .probe import probe
from .tools import FFMPEG, FFPROBE

TS = (".ts", ".m2ts", ".mpg", ".mpeg")     # no index: a seek can land after the asked time
EARLY = 12.0                               # seconds such a file is entered early
IDLE = 60.0                                # seconds a stream may go unread before it is stopped
STILL_TIMEOUT = 120.0
APART = 0.003                              # seconds the gaps between pictures may differ before the page is told
CPU_CODEC = ("-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency")
GPU_CODEC = ("-c:v", "h264_nvenc", "-preset", "p4", "-tune", "ll", "-bf", "0")
MATRICES = {"bt709": "bt709", "smpte170m": "bt601", "bt470bg": "bt601", "bt2020nc": "bt2020", "bt2020c": "bt2020"}
TAGS = {"bt709": "bt709", "bt601": "smpte170m", "bt2020": "bt2020nc"}   # what the stream is labelled, so play and pause agree

NOT_KEPT = "The original was not kept when this file was converted."
DELETED = "The original was deleted from the backup folder, so there is nothing left to compare with."
RESTORED = "The original was put back in the library and the converted file removed, so there is nothing left to compare."
NO_ENCODE = "No full encode exists for this test, so there is nothing to play."
TEST_DELETED = "Tests delete their output unless the list was imported with 'keep the finished files'."
OVERTAKEN = "Overtaken by a newer request."
KEPT = "Nothing was converted, so there is one file to play."
HDR_FLAT = "It is an HDR file and the player does not convert HDR, so its colours look flat here."
OLDER = "The original was replaced, and the version that converted this file did not record where a backup went."


class Refused(Exception):
    def __init__(self, status: int, message: str, code: str = ""):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


# which files ----------------------------------------------------------------------------------------
def _inside(path: str, folder: str) -> bool:
    if not folder:
        return False
    real, base = os.path.realpath(path), os.path.realpath(folder)
    return real == base or real.startswith(base.rstrip("/") + "/")


def _file(path: str, size: int, folders: list[str], what: str) -> str:
    """"" when `path` is a regular file of `size` bytes inside the folders the app works in, else what is wrong with it."""
    try:
        st = os.stat(path)
    except OSError:
        return f"The {what} is no longer where it was."
    if not stat.S_ISREG(st.st_mode) or not any(_inside(path, f) for f in folders):
        return f"The {what} is outside the folders this app works in."
    if size and st.st_size != size:
        return f"The {what} has changed since this job ran."
    return ""


def pair(job: dict, settings: dict) -> dict:
    """The two files of a finished job, or why they cannot be played.

    state "ready" (with "original" and "optimized"), "unavailable" (with "reason": the button is
    shown greyed out) or "none" (no button: nothing was converted). Paths come from the job
    record only, and are checked again on every request.

    When a conversion's original cannot be played any more (it was not kept, was deleted from the
    backup folder, or is no longer the file the job read) while the converted file can, the answer
    is "ready" with "single": the converted file is played by itself, through the same player,
    and "why" says what became of the original. Both paths then name the converted file.

    A kept original (status "skipped") is "ready" with "single" and "kept": the original is played
    by itself while it is still the file the job read, and "none" once it is not.
    """
    detail, options = job.get("detail") or {}, job.get("options") or {}
    if job.get("status") == "skipped" and job.get("kind") == "convert":
        # A kept original: the file itself, by itself, while it is still the file the job read. No button once it is gone or changed.
        if _file(job.get("path") or "", job.get("source_size") or 0, list(config.MEDIA_ROOTS), "original"):
            return {"state": "none"}
        real = os.path.realpath(job["path"])
        flat = (detail.get("source") or {}).get("hdr") not in (None, "", "sdr")
        return {"state": "ready", "single": True, "kept": True, "why": KEPT + (" " + HDR_FLAT if flat else ""), "original": real, "optimized": real}
    if job.get("status") != "done" or job.get("kind") not in ("convert", "test") or "result" not in detail:
        return {"state": "none"}
    no = lambda reason: {"state": "unavailable", "reason": reason}  # noqa: E731
    optimized = job.get("output_path") or ""
    library = list(config.MEDIA_ROOTS)

    def alone(why: str) -> dict:
        """The converted file by itself, when it is still the file the job wrote; else what is wrong with it."""
        wrong = _file(optimized, job.get("output_size") or 0, [*library, settings.get("output_dir") or ""], "optimized file")
        if wrong:
            return no(wrong)
        real = os.path.realpath(optimized)
        return {"state": "ready", "single": True, "why": why, "original": real, "optimized": real}
    if job["kind"] == "test":
        if options.get("test_depth") != "full":
            return no(NO_ENCODE)
        if not optimized:
            return no(TEST_DELETED)
        original = job["path"]
    else:
        if not optimized:
            return {"state": "none"}
        placed = detail.get("original")
        if placed is None:  # converted before the player existed: the original is found only where it always was
            if os.path.realpath(job["path"]) == os.path.realpath(optimized) or not os.path.exists(job["path"]):
                return alone(OLDER)
            original = job["path"]
        elif placed.get("restored"):
            return no(RESTORED)
        elif placed.get("deleted"):
            return alone(DELETED)
        elif not placed.get("path"):
            return alone(NOT_KEPT)
        else:
            original = placed["path"]
    gone = _file(original, job.get("source_size") or 0, [*library, settings.get("backup_dir") or ""], "original")
    if not gone and os.path.realpath(original) == os.path.realpath(optimized):
        gone = NOT_KEPT
    if gone and job["kind"] == "convert":
        return alone(gone)
    wrong = gone or _file(optimized, job.get("output_size") or 0, [*library, settings.get("output_dir") or ""], "optimized file")
    if wrong:
        return no(wrong)
    return {"state": "ready", "original": os.path.realpath(original), "optimized": os.path.realpath(optimized)}


def availability(job: dict, settings: dict) -> dict:
    """`pair` without the paths: what the details window needs to show, grey out or leave out the button."""
    found = pair(job, settings)
    return {"state": found["state"], **({"reason": found["reason"]} if "reason" in found else {}),
            **({"single": True, "why": found["why"]} if found.get("single") else {}), **({"kept": True} if found.get("kept") else {})}


# the method: picture times, the cut, the two commands ---------------------------------------------------
def _times(path: str, start: float | None = None, end: float | None = None) -> list[float]:
    """Sorted picture times (the file's own clock): the first 60, or those from the keyframe before `start` to `end`."""
    # An absolute end. "%+seconds" would count from the keyframe ffprobe lands on, which can be long before `start`.
    span = ["-read_intervals", "%+#60" if start is None else f"{max(0.0, start):.3f}%{end:.3f}"]
    out = tools.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                     "-of", "csv=p=0", *span, path], timeout=120, check=False).stdout
    return sorted({float(x.strip(",")) for x in out.split() if x.strip(",") not in ("", "N/A")})


def facts(path: str) -> dict:
    """First picture time and container start time. Constant per file: kept for the whole viewing."""
    start = tools.run([FFPROBE, "-v", "error", "-show_entries", "format=start_time", "-of", "csv=p=0", path],
                      timeout=120, check=False).stdout.strip().strip(",")
    try:
        begins = float(start or 0)
    except ValueError:
        begins = 0.0
    return {"path": path, "first": _times(path)[0], "start": begins}


def _early(f: dict) -> float:
    return EARLY if f["path"].lower().endswith(TS) else 3.0


def _near(f: dict, t: float) -> list[float]:
    """Picture times around t (seconds after the file's first picture), on the file's own clock."""
    absolute = f["first"] + max(0.0, t)
    return _times(f["path"], absolute - _early(f), absolute + 1)


def snap(src: dict, t: float) -> dict:
    """The last picture at or before t: its time (seconds after the first picture), half the gap before it,
    and the times of the pictures before and after it (None at either end of the file)."""
    absolute = src["first"] + max(0.0, t)
    near = _near(src, t) or [absolute]
    i = max((k for k, x in enumerate(near) if x <= absolute + 0.0015), default=0)
    gap = near[i] - near[i - 1] if i else (near[1] - near[0] if len(near) > 1 else 0.04)
    return {"t": near[i] - src["first"], "back": max(0.002, min(gap / 2, 0.02)),
            "previous": near[i - 1] - src["first"] if i else None,
            "next": near[i + 1] - src["first"] if i + 1 < len(near) else None}


def gaps_differ(src: dict, out: dict, t: float) -> bool:
    """Whether the two files space their pictures differently around t.

    An output made from a variable frame rate source by a version before 0.10.0 has its picture
    times rounded to a grid, so the picture paired with an original can be the one beside it.
    """
    def spaces(f):
        near = [x - f["first"] for x in _near(f, t)]
        return [round(b - a, 4) for a, b in zip(near, near[1:]) if t - 1 <= a <= t + 0.5]
    a, b = spaces(src), spaces(out)
    return len(a) != len(b) or any(abs(x - y) > APART for x, y in zip(a, b))


def _input(f: dict, t: float, back: float, decode: tuple = ()) -> tuple[list[str], str]:
    """Input options and the filter that starts this file exactly at the picture at time t, which becomes time 0."""
    cut = f["first"] + t - back            # between two pictures, so rounding to milliseconds cannot matter
    early = EARLY if f["path"].lower().endswith(TS) else 0.0
    seek = max(0.0, cut - f["start"] - early)   # -ss counts from the container's start, trim uses the file's clock
    # Ordinary video whose header calls it RGB says its real matrix first, or every filter after converts it through RGB (encoders.relabel).
    label = f"setparams=colorspace={f['relabel']}," if f.get("relabel") else ""
    return [*decode, "-ss", f"{seek:.6f}", "-i", f["path"]], f"{label}settb=1/90000,trim=start={cut:.6f},setpts=PTS-{f['first'] + t:.6f}/TB"


def stream(src: dict, out: dict, t: float, back: float, audio: int | None = 0, gpu: bool = False, matrix: str = "") -> list[str]:
    """One fragmented MP4: original in the upper half, optimized in the lower half, sound from input `audio` (None: silent).

    The first picture has time 0, so the picture on screen is the one at t + mediaTime
    (requestVideoFrameCallback) after the file's first picture. With `gpu` both files are decoded and
    scaled on the NVIDIA GPU and encoded with NVENC; the halves are still joined in memory.
    """
    decode = tuple(GPU_FRAMES) if gpu else ()
    ia, fa = _input(src, t, back, decode)
    ib, fb = _input(out, t, back, decode)
    box = "w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
    fit = (f"scale_cuda={box}:format=nv12,hwdownload,format=nv12,format=yuv420p" if gpu
           else f"scale={box}:flags=bicubic,format=yuv420p")
    # overlay, not vstack: it emits one picture per picture of the original. The optimized side is placed
    # 1 ms early so that a time rounded up by the container cannot miss its partner. eof_action=repeat: the
    # optimized side ends that 1 ms before the original's last picture, which must still get its partner.
    graph = (f"[0:v:0]{fa},setpts=PTS-STARTPTS,{fit},pad=iw:2*ih[a];[1:v:0]{fb},setpts=PTS-0.001/TB,{fit}[b];"
             f"[a][b]overlay=0:H/2:eof_action=repeat:format=yuv420[v]")
    sound: list[str] = []
    if audio is not None:
        begins = (src, out)[audio]["first"] + t
        graph += f";[{audio}:a:0]atrim=start={begins:.6f},asetpts=PTS-{begins:.6f}/TB[s]"
        sound = ["-map", "[s]", "-c:a", "aac", "-ac", "2", "-b:a", "192k"]
    label = ["-colorspace", TAGS[matrix]] if matrix in TAGS else []
    return [FFMPEG, "-v", "error", "-copyts", *ia, *ib, "-filter_complex", graph, "-map", "[v]", *sound[:2],
            *(GPU_CODEC if gpu else CPU_CODEC), "-g", "48", "-b:v", "20M", "-maxrate", "30M", "-bufsize", "30M", *label,
            "-fps_mode", "passthrough", "-enc_time_base:v", "1:90000", *sound[2:],
            "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-frag_duration", "250000", "-avoid_negative_ts", "disabled", "-f", "mp4", "pipe:1"]


def still(f: dict, t: float, back: float, matrix: str = "bt709") -> list[str]:
    """The exact picture at time t as a PNG. Both sides must be given the same matrix."""
    i, cut = _input(f, t, back)
    return [FFMPEG, "-v", "error", "-copyts", *i, "-map", "0:v:0", "-vf",
            f"{cut},scale=in_color_matrix={matrix}:flags=accurate_rnd+full_chroma_int:sws_dither=none", "-frames:v", "1",
            "-pix_fmt", "rgb24", "-compression_level", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1"]


def _tail(said: bytes | None) -> str:
    """The last lines a tool printed, on one line for the log."""
    lines = [line.strip() for line in (said or b"").decode("utf-8", "replace").splitlines() if line.strip()]
    return " | ".join(lines[-3:])[:500]


def matrix_for(info) -> str:
    """One rule for both files: the source's label, else BT.709 from 720 lines up, else BT.601.

    The lines are counted on the shorter side: a portrait picture of 720x1280 is high definition as 1280x720 is.
    """
    lines = min(info.width, info.height) if info.width > 0 else info.height
    return MATRICES.get(info.color_space) or ("bt709" if lines >= 720 else "bt601")


# the one player ---------------------------------------------------------------------------------------
class Player:
    def __init__(self):
        self._lock = threading.Lock()
        self.session = ""                       # the page that holds the player
        self._view: dict | None = None          # what was read from the two files when that page opened it
        self._stream: subprocess.Popen | None = None
        self._stills: dict[int, subprocess.Popen] = {}
        self._newest: tuple[str, int] = ("", 0)  # the page and the count of its newest stream request
        self._read = 0.0                        # when the stream was last read from
        self._gpu: tuple[bool, str] | None = None
        self._watch: threading.Thread | None = None
        self._closed = threading.Event()

    # processes
    def _work(self, settings: dict) -> tools.Work:
        return tools.Work(cpu.limits(settings), "player")

    @staticmethod
    def _stop(proc: subprocess.Popen | None) -> None:
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        if proc is not None:
            for pipe in (proc.stdout, proc.stderr):
                try:
                    if pipe is not None:
                        pipe.close()
                except OSError:
                    pass
            try:
                proc.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                pass

    def _stop_all(self) -> None:
        with self._lock:
            procs, self._stream, self._stills = [self._stream, *self._stills.values()], None, {}
        for proc in procs:
            self._stop(proc)

    def running(self) -> int:
        """Processes of the player that are alive now."""
        with self._lock:
            return sum(1 for p in (self._stream, *self._stills.values()) if p is not None and p.poll() is None)

    def _watching(self, closed: threading.Event) -> None:
        while not closed.wait(2.0):
            with self._lock:
                proc = self._stream if self._stream is not None and time.monotonic() - self._read > IDLE else None
                if proc is not None:
                    self._stream = None
            if proc is not None:
                log.log.info("Player: the stream was not read for %d seconds and was stopped", IDLE)
                self._stop(proc)

    def close(self) -> None:
        """At shutdown: nothing of the player outlives the app."""
        with self._lock:
            self._closed.set()
            self._closed, self._watch = threading.Event(), None   # a later start (tests start the app many times) gets its own
            self.session, self._view = "", None
        self._stop_all()

    # whether the NVIDIA path may be used
    def gpu(self, settings: dict) -> bool:
        with self._lock:
            known = self._gpu
        if known is None:
            known = self._self_test(settings)
            with self._lock:
                self._gpu = known
            log.log.info("Player: %s", "streams are decoded and encoded on the GPU" if known[0] else f"streams use the CPU ({known[1]})")
        return known[0]

    def _self_test(self, settings: dict) -> tuple[bool, str]:
        """The stream command itself, on the GPU, with an 8-bit H.264 and a 10-bit HEVC clip: it must run and write a stream."""
        try:
            found = hardware.detect()
            if not any(e["available"] and e["vendor"] == "nvidia" for e in found.values()):
                return False, "no NVIDIA encoder is available"
            if not hardware.gpu_decode().get("available"):
                return False, "GPU decoding did not pass its self-test"
            with tools.working(self._work(settings)), tempfile.TemporaryDirectory(prefix="vc-player-") as folder:
                clips = []
                for name, codec in (("a.mkv", ["-c:v", "libx264", "-pix_fmt", "yuv420p"]),
                                    ("b.mkv", ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=error"])):
                    clip = os.path.join(folder, name)
                    tools.run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=2", *codec, clip], timeout=120)
                    clips.append(facts(clip))
                done = tools.run(stream(clips[0], clips[1], 0.5, 0.02, None, gpu=True), timeout=120, text=False)
                if len(done.stdout) < 10_000:
                    return False, "the GPU stream test wrote no video"
            return True, ""
        except Exception as exc:  # any failure leaves the CPU path in use
            return False, f"the GPU stream test failed: {hardware._last_line(exc)}"

    def files(self) -> set[str]:
        """The two files the open page plays: they are not deleted or moved while it holds them."""
        with self._lock:
            view = self._view
        return {view["src"]["path"], view["out"]["path"]} if view else set()

    # the routes' work
    def _ready(self, job: dict, settings: dict) -> dict:
        found = pair(job, settings)
        if found["state"] != "ready":
            raise Refused(409, found.get("reason") or "This job has nothing to play.", "unavailable")
        return found

    def open(self, job: dict, settings: dict) -> dict:
        """Take the player for a new page: whatever another page was playing stops, and its next request is refused."""
        found = self._ready(job, settings)
        self._stop_all()
        with tools.working(self._work(settings)):
            try:
                src_info, out_info = probe(found["original"]), probe(found["optimized"])
                src, out = facts(found["original"]), facts(found["optimized"])
                src["relabel"], out["relabel"] = src_info.relabelled, out_info.relabelled
            except Exception as exc:
                raise Refused(422, f"The files could not be read for playing: {str(exc)[:200]}", "unreadable") from None
        fps = src_info.fps or src_info.fps_nominal or 24.0
        variable = bool(src_info.fps_nominal) and abs(src_info.fps_nominal - src_info.fps) > max(0.01, src_info.fps * 0.001)
        moments = (job["detail"].get("lowest_moments") or {}).get("moments") or []
        duration = max(0.0, min(src_info.duration, out_info.duration))
        view = {
            "job": job["id"], "src": src, "out": out, "duration": duration, "matrix": matrix_for(src_info),
            # A picture stored turned is turned upright only where frames pass through memory (see probe.turn).
            "turned": bool(src_info.display_matrix or out_info.display_matrix),
            "audio": (bool(src_info.audio), bool(out_info.audio)),
        }
        session = secrets.token_urlsafe(18)
        with self._lock:
            self.session, self._view = session, view
            if self._watch is None:
                self._watch = threading.Thread(target=self._watching, args=(self._closed,), name="vc-player-watch", daemon=True)
                self._watch.start()
        log.log.info("Job %d: opened in the %s", job["id"], "player, the kept original by itself" if found.get("kept") else "player, the converted file by itself" if found.get("single") else "side-by-side player")
        return {
            "single": bool(found.get("single")), "kept": bool(found.get("kept")), "why": found.get("why", ""),
            "session": session, "name": os.path.basename(job["path"]), "duration": round(duration, 3), "fps": fps, "variable": variable,
            "frames": src_info.frames, "audio": {"original": view["audio"][0], "optimized": view["audio"][1]},
            "original": {"width": src_info.width, "height": src_info.height, "codec": src_info.codec, "size": src_info.size},
            "optimized": {"width": out_info.width, "height": out_info.height, "codec": out_info.codec, "size": out_info.size},
            # A moment is a frame number of the scoring pass. A quarter of a frame past its time, the last picture at or before it is that frame.
            "moments": [{"t": round(min(duration, m["seconds"] if variable else (m["frame"] + 0.25) / fps), 4), "vmaf": m["vmaf"], "frame": m["frame"]}
                        for m in moments if isinstance(m, dict) and "frame" in m and "seconds" in m][:3],
        }

    def _held(self, job: dict, settings: dict, session: str, t: float) -> dict:
        """The view of the page that asks, if it still holds the player and the two files are as they were."""
        with self._lock:
            view = self._view if session and secrets.compare_digest(session, self.session or "\x00") else None
        if view is None or view["job"] != job["id"]:
            raise Refused(409, "The player was opened in another window, so this one has stopped.", "taken_over")
        found = self._ready(job, settings)
        if found["original"] != view["src"]["path"] or found["optimized"] != view["out"]["path"]:
            raise Refused(409, "The files of this job have changed since the player was opened.", "unavailable")
        if not isinstance(t, (int, float)) or not math.isfinite(t) or t < 0 or t > view["duration"] + 1:
            raise Refused(400, "The position is outside the file.")
        return view

    def start(self, job: dict, settings: dict, session: str, t: float) -> dict:
        """The picture at or before t, with what the page needs to start a stream or ask for stills there."""
        view = self._held(job, settings, session, t)
        with tools.working(self._work(settings)):
            found = snap(view["src"], t)
            found["apart"] = gaps_differ(view["src"], view["out"], found["t"])
        return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in found.items()}

    @staticmethod
    def _back(back: float) -> float:
        return max(0.002, min(back, 0.02)) if isinstance(back, (int, float)) and math.isfinite(back) else 0.02

    def play(self, job: dict, settings: dict, session: str, t: float, back: float, audio: int | None, n: int = 0):
        """Start the stream at the picture at time t and return an iterator over its bytes.

        The fastest way that works for this pair is used: the GPU where its self-test passed, else the
        CPU; and without sound when the sound of the chosen side cannot be decoded. A way that ends
        before it has written anything gives its place to the next, and the reason is logged.

        Quick seeking sends requests faster than a stream starts. Each new one stops the stream
        before it, and the request that was stopped ends there with 409 "overtaken": it is not a
        failed start, so nothing is logged and no other way is tried (trying one would stop the
        newer stream in turn). `n` is the page's count of its requests: one that arrives behind a
        newer one is turned away before it can stop that one.
        """
        view = self._held(job, settings, session, t)
        if audio is not None and (audio not in (0, 1) or not view["audio"][audio]):
            audio = None
        # Not for a source whose colour label is set right by a filter in memory (encoders.relabel): unproven on frames kept on the GPU.
        on_gpu = self.gpu(settings) and not view.get("turned") and not view["src"].get("relabel")
        ways = [(gpu, sound) for gpu in ((True, False) if on_gpu else (False,)) for sound in dict.fromkeys((audio, None))]
        work = self._work(settings)
        for gpu, sound in ways:
            cmd = stream(view["src"], view["out"], t, self._back(back), sound, gpu, view["matrix"])
            with tools.working(work):
                proc = tools.spawn(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
            with self._lock:
                late = False
                if self.session != session:   # taken over while this one started
                    old = None
                elif n and n < self._newest[1] and self._newest[0] == session:
                    old, late = None, True    # a newer request of the same page is already playing or starting
                else:
                    old, self._stream, self._read = self._stream, proc, time.monotonic()
                    if n:
                        self._newest = (session, n)
            if self.session != session:
                self._stop(proc)
                raise Refused(409, "The player was opened in another window, so this one has stopped.", "taken_over")
            if late:
                self._stop(proc)
                raise Refused(409, OVERTAKEN, "overtaken")
            self._stop(old)
            try:
                first = proc.stdout.read(65536)
            except (OSError, ValueError):     # stopped from elsewhere while it was read: its pipe is closed
                first = b""
            with self._lock:
                mine = self._stream is proc
            if first and mine:
                return self._bytes(proc, first)
            if not mine:                      # a newer request, or the closing page, stopped this one
                self._stop(proc)
                raise Refused(409, OVERTAKEN, "overtaken")
            said = b""
            try:
                said = proc.stderr.read(4000) if proc.stderr is not None else b""
            except (OSError, ValueError):
                pass
            self._stop(proc)
            with self._lock:
                if self._stream is proc:
                    self._stream = None
            reason = _tail(said) or "it wrote nothing"
            # "Job N" first: the tool's own words can name the files, and a redacted log export replaces a job's file names in its records.
            log.log.warning("Job %d: the side-by-side stream did not start %s%s: %s", job["id"], "on the GPU" if gpu else "on the CPU",
                            "" if sound is None else " with sound", reason)
        raise Refused(500, "The stream could not be started for these files. The log has the reason.")

    async def _bytes(self, proc: subprocess.Popen, first: bytes):
        """The stream's bytes as the page takes them. The process ends with the connection."""
        import asyncio
        loop = asyncio.get_running_loop()
        try:
            chunk = first
            while chunk:
                with self._lock:
                    if self._stream is proc:
                        self._read = time.monotonic()
                yield chunk
                try:
                    chunk = await loop.run_in_executor(None, proc.stdout.read, 65536)
                except (OSError, ValueError):   # stopped from elsewhere: its pipe is closed
                    break
        finally:
            with self._lock:
                if self._stream is proc:
                    self._stream = None
            self._stop(proc)

    def picture(self, job: dict, settings: dict, session: str, side: int, t: float, back: float) -> bytes:
        """The exact picture of one file at time t as a PNG, at the file's full resolution."""
        view = self._held(job, settings, session, t)
        if side not in (0, 1):
            raise Refused(400, "side must be 0 (original) or 1 (optimized)")
        cmd = still((view["src"], view["out"])[side], t, self._back(back), view["matrix"])
        with tools.working(self._work(settings)):
            proc = tools.spawn(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with self._lock:
            old, self._stills[side] = self._stills.get(side), proc   # a newer request for this side overtakes the one before
        self._stop(old)
        try:
            data, said = proc.communicate(timeout=STILL_TIMEOUT)
        except subprocess.TimeoutExpired:
            self._stop(proc)
            raise Refused(504, "The picture took too long to make.") from None
        except (OSError, ValueError):         # stopped by a newer request while it was read: its pipes are closed
            data, said = b"", b""
        finally:
            with self._lock:
                mine = self._stills.get(side) is proc
                if mine:
                    del self._stills[side]
        # Asked by who holds the place, not by the exit code: a request that is overtaken while its pipes are read
        # can come back before the process has been reaped, and is then no failure either.
        if not mine or (proc.returncode and proc.returncode < 0):
            raise Refused(409, OVERTAKEN, "overtaken")
        if proc.returncode or not data.startswith(b"\x89PNG"):
            log.log.warning("Job %d: the side-by-side player got no picture at %.3f s: %s", job["id"], t,
                            _tail(said) or "nothing was written")
            raise Refused(500, "The picture could not be made. The log has the reason.")
        return data


player = Player()
