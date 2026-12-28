"""Verification of re-encoded audio tracks.

FLAC is lossless, so the decoded samples of the output must be identical to the
decoded samples of the source. Both are decoded to PCM and their MD5 compared.

Opus is lossy, so it is measured. Short windows spread through the track are decoded
from the source and from the output and compared channel by channel:

  perceptual  Zimtohrli (github.com/google/zimtohrli), a psychoacoustic distance built
              to detect just-noticeable differences, mapped by the library to an
              approximate mean opinion score from 1 to 5.
  level       RMS difference in dB. The perceptual score ignores a plain gain change.
  sync        offset found by cross-correlation in every window. The windows are cut by
              sample count, so this is the sound itself: a shift, a wrong pre-skip, and
              samples dropped or added along the track all show. The perceptual score is
              tolerant of a small delay, so it is checked separately.
  labels      the same comparison with the windows cut by the container's time labels.
              Labels are not the sound: a block of several packed frames carries one time,
              each reader works out the others, and two builds of ffmpeg place the same
              untouched track up to 2 ms apart (measured). So the labels get a wider limit,
              and the start of the track against the picture is compared in the finished
              file (start_moved).

Thresholds (constants below) were set from measurements on a synthetic stereo signal
(tones, sweeps and modulated pink noise), not from listening tests: Opus at 160 kb/s
scored 4.91, 96 kb/s 4.75 to 4.82, 48 kb/s 4.37 to 4.49, 24 kb/s 2.9 to 3.2, and a
left/right swap 1.83. A track that fails is never kept: the caller puts the original
track back.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading

from .quality import sample_points
from .tools import FFMPEG_VMAF, FFPROBE, ToolError, run

WINDOWS = 6
WINDOW_SECONDS = 8.0
RATE = 48000
MOS_MIN_MEAN = 4.5      # per channel, averaged over the windows
MOS_MIN_WINDOW = 4.0    # per channel, worst single window
LEVEL_MAX_DB = 1.0
SYNC_MAX_MS = 2.0       # of the sound, by sample count, measured to one sample (0.02 ms); a correct encode reads 0.00
LABEL_MAX_MS = 10.0     # of the time labels: a quarter of one picture at 24 fps; labels alone wander by 2 to 4 ms
START_MAX_MS = 2.0      # start of a track against the picture, finished file against source; Matroska stores whole milliseconds
SILENCE = 10 ** (-70 / 20)  # windows quieter than -70 dBFS carry nothing to compare


def available() -> bool:
    try:
        import numpy  # noqa: F401
        import zimtohrli  # noqa: F401
    except Exception:
        return False
    return True


def _decode(args: list[str], timeout: float = 900, on_progress=None, expected: float = 0.0) -> bytes:
    """Run a decode and return what it wrote. `on_progress(fraction)` follows it when `expected`, the seconds of
    sound it will write, is known: ffmpeg notes how far its output is in a file of its own, read here once a second."""
    # The measurement build is used on purpose, see _windows().
    note, stop = "", threading.Event()
    if on_progress and expected > 0:
        handle, note = tempfile.mkstemp(prefix="vc_audio_progress_", suffix=".txt")
        os.close(handle)
        args = ["-progress", note, "-stats_period", "1", *args]

        def follow():
            while not stop.wait(1.0):
                try:
                    with open(note, "rb") as fh:
                        fh.seek(max(0, os.path.getsize(note) - 2000))
                        found = re.findall(rb"out_time_us=(\d+)", fh.read())
                    if found:
                        on_progress(min(1.0, int(found[-1]) / 1e6 / expected))
                except (OSError, ValueError):
                    pass

        threading.Thread(target=follow, name="vc-audio-progress", daemon=True).start()
    try:
        proc = run([FFMPEG_VMAF, "-hide_banner", "-nostdin", "-v", "error", *args], timeout=timeout, text=False, check=False)
    finally:
        stop.set()
        if note and os.path.exists(note):
            os.remove(note)
    if note and proc.returncode == 0:
        on_progress(1.0)
    if proc.returncode != 0:
        raise ToolError("ffmpeg could not decode the audio track", proc.stderr.decode(errors="replace")[-600:])
    return proc.stdout


def _spec(pos: int, stream: str | None) -> str:
    """The track to read: `stream` when the caller names it ("0:3", "0:a:0"), otherwise audio track `pos`."""
    return stream or f"0:a:{pos}"


def _md5(path: str, stream: str, on_progress=None, duration: float = 0.0) -> str:
    out = _decode(["-i", path, "-map", stream, "-c:a", "pcm_s32le", "-f", "md5", "-"], on_progress=on_progress, expected=duration)
    return out.decode(errors="replace").strip()


def _part(on_progress, start: float, share: float):
    """A progress callback for one part of a comparison: its own 0 to 1 mapped onto `share` of the whole from `start`."""
    return (lambda fraction: on_progress(start + share * fraction)) if on_progress else None


def check_flac(source: str, output: str, pos: int, source_stream: str | None = None, output_stream: str | None = None,
               on_progress=None, duration: float = 0.0) -> dict:
    """Bit-exact comparison of the decoded audio."""
    try:
        same = (_md5(source, _spec(pos, source_stream), _part(on_progress, 0.0, 0.5), duration)
                == _md5(output, _spec(pos, output_stream), _part(on_progress, 0.5, 0.5), duration))
    except (ToolError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "detail": f"could not be compared ({exc})"}
    return {"ok": same, "detail": "bit-exact, decoded MD5 matches" if same else "decoded audio differs from the source"}


def _windows(path: str, stream: str, starts: list[float], channels: int, on_progress=None, duration: float = 0.0) -> tuple[list, list]:
    """Decode the given windows of one track in a single pass, twice over: cut by sample count and cut by time label.

    By sample count, a window starts at the same sample of the track in the source and in the
    copy, whatever times the two files give that sample. That compares the sound. By time label,
    a window starts where the container says that moment is, which respects a track that starts
    late or has gaps, but also reads every difference in labelling as an offset. Both are needed
    (see the module text), and one decode gives both. Every window is filled to its full length,
    so a track that ends early cannot move the windows behind it.

    The label cut relies on the decoder labelling Opus frames correctly: ffmpeg 6.1 presents Opus
    from Matroska 312 samples (6.5 ms, the codec's pre-skip) late after the first frame. Current
    builds do not, which is why the measurement build (the one that also carries libvmaf) decodes here.
    """
    import numpy as np

    n, size = len(starts), int(round(WINDOW_SECONDS * RATE))
    cuts = [f"atrim=start_sample={int(round(t * RATE))}:end_sample={int(round(t * RATE)) + size}" for t in starts]
    cuts += [f"atrim=start={t:.6f}:duration={WINDOW_SECONDS:.6f}" for t in starts]
    # With progress asked for, the whole decoded track also goes to an output that is thrown away: ffmpeg reports
    # how far its furthest output is, and the windows alone would move that figure only once per window.
    follow = bool(on_progress) and duration > 0
    graph = f"[{stream}]aresample={RATE},asplit={2 * n + follow}" + "".join(f"[s{i}]" for i in range(2 * n)) + ("[all]" if follow else "") + ";"
    graph += "".join(f"[s{i}]{cut},asetpts=PTS-STARTPTS,apad=whole_len={size}[w{i}];" for i, cut in enumerate(cuts))
    graph += "".join(f"[w{i}]" for i in range(2 * n)) + f"concat=n={2 * n}:v=0:a=1[o]"
    raw = _decode(["-i", path, "-filter_complex", graph, "-map", "[o]", "-f", "f32le", "-",
                   *(["-map", "[all]", "-f", "null", os.devnull] if follow else [])], timeout=3600,
                  on_progress=on_progress if follow else None, expected=duration)
    data = np.frombuffer(raw, dtype=np.float32)
    data = data[: len(data) - len(data) % channels].reshape(-1, channels)
    cut = [data[i * size:(i + 1) * size] for i in range(2 * n)]
    return cut[:n], cut[n:]


def _starts(path: str, stream: str) -> tuple[float, float, float] | None:
    """(start of the track, start of the first video track, start of the file) in seconds, as the container states them."""
    try:
        import json
        proc = run([FFPROBE, "-v", "error", "-show_entries", "format=start_time:stream=index,codec_type,start_time", "-of", "json", path],
                   timeout=120, check=False)
        facts = json.loads(proc.stdout or "{}")
        streams = facts.get("streams") or []
        kind, _, number = stream.split(":", 1)[1].partition(":")   # "0:3" names stream 3, "0:a:1" the second audio track
        if number:
            track = [x for x in streams if x.get("codec_type") == {"a": "audio", "v": "video", "s": "subtitle"}.get(kind)][int(number)]
        else:
            track = next(x for x in streams if int(x.get("index", -1)) == int(kind))
        whole = float((facts.get("format") or {}).get("start_time") or 0.0)
        video = next((float(x["start_time"]) for x in streams if x.get("codec_type") == "video" and x.get("start_time") not in (None, "N/A")), whole)
        return float(track["start_time"]), video, whole
    except Exception:
        return None


def start_moved(source: str, source_stream: str, output: str, output_stream: str) -> float | None:
    """Milliseconds by which a track starts later in `output` than it did in `source`. None when the files do not say.

    Two readings, and the smaller one counts. Against the picture: the track's start minus the video's,
    in both files. Against the file: the track's start in the output minus its start after the file's own
    start in the source, which is where one ffmpeg run puts it. A real shift of the track shows in both.
    A video track that itself starts elsewhere in the output (leading pictures dropped) moves only the
    first, and an output whose every track was moved together moves only the second.
    """
    a, b = _starts(source, source_stream), _starts(output, output_stream)
    if a is None or b is None:
        return None
    picture = (b[0] - b[1]) - (a[0] - a[1])
    file = (b[0] - b[2]) - (a[0] - a[2])
    return round(1000.0 * min(picture, file, key=abs), 3)   # containers state milliseconds; no float dust beside a limit


def _lag(a, b, limit: int) -> int:
    """Samples by which b trails a (negative when it leads), searched within +/- limit."""
    import numpy as np

    n = 1 << (len(a) + len(b)).bit_length()
    corr = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)
    window = np.concatenate([corr[-limit:], corr[: limit + 1]])
    best = int(np.argmax(window)) - limit
    # A steady tone correlates almost as well one cycle away. Zero is the answer unless another lag is clearly better.
    return 0 if corr[0] >= 0.98 * window[best + limit] else best


def check_opus(source: str, output: str, pos: int, channels: int, duration: float,
               source_stream: str | None = None, output_stream: str | None = None, on_progress=None) -> dict:
    """Perceptual, level and sync comparison on sampled windows."""
    try:
        import numpy as np
        import zimtohrli
    except Exception as exc:
        return {"ok": False, "detail": f"perceptual metric unavailable ({exc.__class__.__name__})"}

    metric = zimtohrli.Pyohrli()
    mos: list[list[float]] = [[] for _ in range(channels)]
    level_diff = 0.0
    lags: list[float] = []      # of the sound: windows cut by sample count
    labels: list[float] = []    # of the time labels: windows cut by time
    src, dst = _spec(pos, source_stream), _spec(pos, output_stream)
    try:
        starts = sample_points(duration, WINDOWS, WINDOW_SECONDS)
        ref_count, ref_time = _windows(source, src, starts, channels, _part(on_progress, 0.0, 0.45), duration)
        out_count, out_time = _windows(output, dst, starts, channels, _part(on_progress, 0.45, 0.45), duration)
        if on_progress:
            on_progress(0.9)
        for ref, out in zip(ref_time, out_time):
            mix_ref, mix_out = ref.mean(axis=1), out.mean(axis=1)
            if len(mix_ref) == len(mix_out) and float(np.sqrt(np.mean(mix_ref ** 2))) > SILENCE:
                labels.append(1000.0 * _lag(mix_ref, mix_out, RATE // 10) / RATE)
        for ref, out in zip(ref_count, out_count):
            n = min(len(ref), len(out))
            if n < RATE:  # less than a second in common: nothing meaningful to score
                continue
            ref, out = ref[:n], out[:n]
            mix_ref, mix_out = ref.mean(axis=1), out.mean(axis=1)
            if float(np.sqrt(np.mean(mix_ref ** 2))) > SILENCE:
                lag = _lag(mix_ref, mix_out, RATE // 10)
                lags.append(1000.0 * lag / RATE)
                if 0 < abs(lag) <= RATE * SYNC_MAX_MS / 1000:  # score the content, not a tolerated offset
                    ref, out = (ref[: n - lag], out[lag:]) if lag > 0 else (ref[-lag:], out[: n + lag])
            for c in range(channels):
                r, o = np.ascontiguousarray(ref[:, c]), np.ascontiguousarray(out[:, c])
                rms_r, rms_o = float(np.sqrt(np.mean(r ** 2))), float(np.sqrt(np.mean(o ** 2)))
                if rms_r < SILENCE and rms_o < SILENCE:
                    continue
                if rms_r > SILENCE * 10 and rms_o > 0:
                    level_diff = max(level_diff, abs(20 * float(np.log10(rms_o / rms_r))))
                mos[c].append(float(zimtohrli.mos_from_zimtohrli(metric.distance(r, o))))
    except (ToolError, subprocess.TimeoutExpired, ValueError) as exc:
        return {"ok": False, "detail": f"could not be compared ({exc})"}

    scored = [m for m in mos if m]
    if not scored:
        return {"ok": True, "detail": "silent in every sampled window; nothing to compare", "mos_mean": None}
    mean = min(sum(m) / len(m) for m in scored)   # the weakest channel decides
    worst = min(min(m) for m in scored)
    # The window furthest from zero decides: samples dropped or added late in a track move only the windows behind them.
    offset = max(lags, key=abs) if lags else 0.0
    # A track that starts later in its file than the copy does in its own (a copy made alone starts at its
    # file's start) reads as shifted by that much in every label window. That is not an offset: take it out.
    a, b = _starts(source, src), _starts(output, dst)
    moved = 1000.0 * ((a[0] - a[2]) - (b[0] - b[2])) if a and b else 0.0
    labels = sorted(x + moved for x in labels)
    label = labels[len(labels) // 2] if labels else 0.0
    problems = []
    if mean < MOS_MIN_MEAN:
        problems.append(f"score {mean:.2f} is below {MOS_MIN_MEAN:g}")
    if worst < MOS_MIN_WINDOW:
        problems.append(f"worst window {worst:.2f} is below {MOS_MIN_WINDOW:g}")
    if level_diff > LEVEL_MAX_DB:
        problems.append(f"level differs by {level_diff:.1f} dB")
    if abs(offset) > SYNC_MAX_MS:
        problems.append(f"offset {offset:.2f} ms exceeds {SYNC_MAX_MS:g} ms")
    if abs(label) > LABEL_MAX_MS:
        problems.append(f"time labels differ by {label:.2f} ms, more than {LABEL_MAX_MS:g} ms")
    summary = (f"score {mean:.2f} (worst window {worst:.2f}), level within {level_diff:.1f} dB, offset {offset:.2f} ms"
               + (f", time labels within {abs(label):.1f} ms" if labels else ""))
    return {"ok": not problems, "detail": "; ".join(problems) if problems else summary,
            "mos_mean": round(mean, 3), "mos_worst": round(worst, 3), "level_db": round(level_diff, 2), "offset_ms": round(offset, 2),
            "offsets_ms": [round(x, 2) for x in lags], "label_ms": round(label, 2), "labels_ms": [round(x, 2) for x in labels],
            "label_shift_ms": round(moved, 2)}


def check(action: str, source: str, output: str, pos: int, channels: int, duration: float,
          source_stream: str | None = None, output_stream: str | None = None, decoded_lossy: bool = False, on_progress=None) -> dict:
    """Measure one re-encoded track against the source track.

    `source_stream` and `output_stream` name the tracks when they are not audio track `pos` of
    both files (a track encoded on its own, or a source that had tracks left out).
    `decoded_lossy`: the source track is a lossy one that was decoded and packed as FLAC because
    it cannot be copied. A lossy decoder's output is not whole numbers, so the FLAC can differ
    from it in the last bits; when it is not bit-exact it is measured like a lossy track instead.
    `on_progress(fraction)` follows the comparison, which reads both versions to the end.
    """
    if action == "flac":
        result = check_flac(source, output, pos, source_stream, output_stream, on_progress, duration)
        if result["ok"] or not decoded_lossy:
            return result
    return check_opus(source, output, pos, channels, duration, source_stream, output_stream, on_progress)
