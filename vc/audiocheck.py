"""Verification of re-encoded audio tracks.

FLAC is lossless, so the decoded samples of the output must be identical to the
decoded samples of the source. Both are decoded to PCM and their MD5 compared.

Opus is lossy, so it is measured. Short windows spread through the track are decoded
from the source and from the output and compared channel by channel:

  perceptual  Zimtohrli (github.com/google/zimtohrli), a psychoacoustic distance built
              to detect just-noticeable differences, mapped by the library to an
              approximate mean opinion score from 1 to 5.
  level       RMS difference in dB. The perceptual score ignores a plain gain change.
  sync        offset found by cross-correlation in every window, so both a constant
              offset and drift along the track are caught. The perceptual score is
              tolerant of a small delay, so it is checked separately.

Thresholds (constants below) were set from measurements on a synthetic stereo signal
(tones, sweeps and modulated pink noise), not from listening tests: Opus at 160 kb/s
scored 4.91, 96 kb/s 4.75 to 4.82, 48 kb/s 4.37 to 4.49, 24 kb/s 2.9 to 3.2, and a
left/right swap 1.83. A track that fails is never kept: the caller puts the original
track back.
"""
from __future__ import annotations

import subprocess

from .quality import sample_points
from .tools import FFMPEG_VMAF, ToolError

WINDOWS = 6
WINDOW_SECONDS = 8.0
RATE = 48000
MOS_MIN_MEAN = 4.5      # per channel, averaged over the windows
MOS_MIN_WINDOW = 4.0    # per channel, worst single window
LEVEL_MAX_DB = 1.0
SYNC_MAX_MS = 2.0       # measured to one sample (0.02 ms); Matroska stores timestamps in whole milliseconds
SILENCE = 10 ** (-70 / 20)  # windows quieter than -70 dBFS carry nothing to compare


def available() -> bool:
    try:
        import numpy  # noqa: F401
        import zimtohrli  # noqa: F401
    except Exception:
        return False
    return True


def _decode(args: list[str], timeout: float = 900) -> bytes:
    # The measurement build is used on purpose, see _windows().
    proc = subprocess.run([FFMPEG_VMAF, "-hide_banner", "-nostdin", "-v", "error", *args], capture_output=True, timeout=timeout)
    if proc.returncode != 0:
        raise ToolError("ffmpeg could not decode the audio track", proc.stderr.decode(errors="replace")[-600:])
    return proc.stdout


def _spec(pos: int, stream: str | None) -> str:
    """The track to read: `stream` when the caller names it ("0:3", "0:a:0"), otherwise audio track `pos`."""
    return stream or f"0:a:{pos}"


def _md5(path: str, stream: str) -> str:
    out = _decode(["-i", path, "-map", stream, "-c:a", "pcm_s32le", "-f", "md5", "-"])
    return out.decode(errors="replace").strip()


def check_flac(source: str, output: str, pos: int, source_stream: str | None = None, output_stream: str | None = None) -> dict:
    """Bit-exact comparison of the decoded audio."""
    try:
        same = _md5(source, _spec(pos, source_stream)) == _md5(output, _spec(pos, output_stream))
    except (ToolError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "detail": f"could not be compared ({exc})"}
    return {"ok": same, "detail": "bit-exact, decoded MD5 matches" if same else "decoded audio differs from the source"}


def _windows(path: str, stream: str, starts: list[float], channels: int) -> list:
    """Decode the given windows of one track in a single pass, trimmed by timestamp.

    Trimming by timestamp (rather than seeking, or counting samples) respects a track
    that starts late or has gaps, so a constant offset and drift both show up as lag.
    It relies on the decoder labelling Opus frames correctly: ffmpeg 6.1 presents Opus
    from Matroska 312 samples (6.5 ms, the codec's pre-skip) late after the first frame,
    which would read as a sync error that the file does not have. Current builds do not,
    which is why the measurement build (the one that also carries libvmaf) decodes here.
    """
    import numpy as np

    n = len(starts)
    graph = f"[{stream}]aresample={RATE},asplit={n}" + "".join(f"[s{i}]" for i in range(n)) + ";"
    graph += "".join(f"[s{i}]atrim=start={t:.6f}:duration={WINDOW_SECONDS:.6f},asetpts=PTS-STARTPTS[w{i}];" for i, t in enumerate(starts))
    graph += "".join(f"[w{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[o]"
    raw = _decode(["-i", path, "-filter_complex", graph, "-map", "[o]", "-f", "f32le", "-"], timeout=3600)
    data = np.frombuffer(raw, dtype=np.float32)
    data = data[: len(data) - len(data) % channels].reshape(-1, channels)
    size = int(round(WINDOW_SECONDS * RATE))
    return [data[i * size:(i + 1) * size] for i in range(n)]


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
               source_stream: str | None = None, output_stream: str | None = None) -> dict:
    """Perceptual, level and sync comparison on sampled windows."""
    try:
        import numpy as np
        import zimtohrli
    except Exception as exc:
        return {"ok": False, "detail": f"perceptual metric unavailable ({exc.__class__.__name__})"}

    metric = zimtohrli.Pyohrli()
    mos: list[list[float]] = [[] for _ in range(channels)]
    level_diff = 0.0
    lags: list[float] = []
    try:
        starts = sample_points(duration, WINDOWS, WINDOW_SECONDS)
        for ref, out in zip(_windows(source, _spec(pos, source_stream), starts, channels),
                            _windows(output, _spec(pos, output_stream), starts, channels)):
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
    lags.sort()
    offset = lags[len(lags) // 2] if lags else 0.0
    problems = []
    if mean < MOS_MIN_MEAN:
        problems.append(f"score {mean:.2f} is below {MOS_MIN_MEAN:g}")
    if worst < MOS_MIN_WINDOW:
        problems.append(f"worst window {worst:.2f} is below {MOS_MIN_WINDOW:g}")
    if level_diff > LEVEL_MAX_DB:
        problems.append(f"level differs by {level_diff:.1f} dB")
    if abs(offset) > SYNC_MAX_MS:
        problems.append(f"offset {offset:.2f} ms exceeds {SYNC_MAX_MS:g} ms")
    summary = f"score {mean:.2f} (worst window {worst:.2f}), level within {level_diff:.1f} dB, offset {offset:.2f} ms"
    return {"ok": not problems, "detail": "; ".join(problems) if problems else summary,
            "mos_mean": round(mean, 3), "mos_worst": round(worst, 3), "level_db": round(level_diff, 2), "offset_ms": round(offset, 2)}


def check(action: str, source: str, output: str, pos: int, channels: int, duration: float,
          source_stream: str | None = None, output_stream: str | None = None, decoded_lossy: bool = False) -> dict:
    """Measure one re-encoded track against the source track.

    `source_stream` and `output_stream` name the tracks when they are not audio track `pos` of
    both files (a track encoded on its own, or a source that had tracks left out).
    `decoded_lossy`: the source track is a lossy one that was decoded and packed as FLAC because
    it cannot be copied. A lossy decoder's output is not whole numbers, so the FLAC can differ
    from it in the last bits; when it is not bit-exact it is measured like a lossy track instead.
    """
    if action == "flac":
        result = check_flac(source, output, pos, source_stream, output_stream)
        if result["ok"] or not decoded_lossy:
            return result
    return check_opus(source, output, pos, channels, duration, source_stream, output_stream)
