"""Quality measurement (VMAF) and the per-file quality search."""
from __future__ import annotations

import json
import os
import statistics
import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

from .encoders import GPU_DECODE, Candidate, video_args
from .probe import MediaInfo
from .tools import FFMPEG_VMAF, FFPROBE, run, run_ffmpeg

THREADS = max(1, (os.cpu_count() or 2))


@dataclass
class Score:
    mean: float
    p1: float       # 1st percentile: the level the worst 1% of frames fall below
    minimum: float
    frames: int

    def passes(self, target: float, floor: float) -> bool:
        return self.mean >= target and self.p1 >= floor

    def to_dict(self) -> dict:
        return {k: round(v, 2) if isinstance(v, float) else v for k, v in asdict(self).items()}


DRIFT_PERIOD = 97  # prime, so it shares no factor with any encoder frame pattern


def frames_fed(total: int, subsample: int) -> int:
    """Frames that reach libvmaf out of `total` once the drift drop is applied."""
    return total - total // DRIFT_PERIOD if subsample > 1 else total


def pool(frame_scores: list[float]) -> Score:
    if not frame_scores:
        raise ValueError("no frames were scored")
    ordered = sorted(frame_scores)
    p1 = ordered[max(0, int(len(ordered) * 0.01) - 1)] if len(ordered) >= 100 else ordered[0]
    return Score(statistics.fmean(ordered), p1, ordered[0], len(ordered))


def vmaf_frames(distorted: str, reference: str, info: MediaInfo, workdir: str,
                subsample: int = 1, on_progress=None, cancel=None, duration: float = 0.0,
                ref_stream: str = "v:0", ref_start: float = 0.0) -> list[float]:
    """Per-frame VMAF of `distorted` against `reference` (both decoded from frame 0).

    `ref_start` drops reference frames before that time (seconds, by timestamp), for a
    distorted file encoded from the same reference with the same trim (see Sample).
    """
    log = os.path.join(workdir, f"vmaf_{os.getpid()}_{abs(hash((distorted, reference))) % 10**8}.json")
    model = ":model=version=vmaf_4k_v0.6.1" if info.height >= 1800 or info.width >= 3200 else ""
    opts = f"log_fmt=json:log_path={_esc(log)}:n_threads={THREADS}:n_subsample={max(1, subsample)}{model}"
    # Frames are paired by index, not by timestamp: container timestamp rounding
    # (Matroska stores milliseconds) would otherwise pair neighbouring frames.
    retime = "settb=AVTB,setpts=N*40000"
    if subsample > 1:
        # libvmaf scores frame indexes that are multiples of n_subsample. Encoders repeat
        # a short frame pattern (5 B-frames is a 6-frame pattern), so a fixed stride can
        # land on the same, better-coded, frame types every time and read high. Dropping
        # one frame in every DRIFT_PERIOD from both inputs moves the stride along by one
        # each time, so every position in the pattern is sampled equally. (Keeping every
        # Nth frame with a select filter instead is wrong: libvmaf would measure motion
        # between frames N apart and score several points high.)
        retime = f"select='not(eq(mod(n\\,{DRIFT_PERIOD})\\,{DRIFT_PERIOD - 1}))'," + retime
    graph = (
        f"[0:v:0]{retime},format=yuv420p10le[d];"
        f"[1:{ref_stream}]{trim_filter(ref_start) + ',' if ref_start else ''}{retime},format=yuv420p10le[r];"
        f"[d][r]libvmaf={opts}"
    )
    try:
        decode = GPU_DECODE if info.gpu_measure else []  # decoders are exact, so the scores do not depend on where they run
        run_ffmpeg([*decode, "-i", distorted, *decode, "-i", reference, "-lavfi", graph, "-f", "null", "-"],
                   duration=duration, on_progress=on_progress, cancel=cancel, binary=FFMPEG_VMAF)
        with open(log) as fh:
            data = json.load(fh)
    finally:
        if os.path.exists(log):
            os.remove(log)
    return [f["metrics"]["vmaf"] for f in data.get("frames", []) if "vmaf" in f.get("metrics", {})]


def _esc(path: str) -> str:
    """Escape a path for use inside an ffmpeg filter option."""
    return path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")


def sample_points(duration: float, count: int, length: float) -> list[float]:
    """Evenly spread start times, avoiding the first and last 5% (logos, credits)."""
    usable_start, usable_end = duration * 0.05, duration * 0.95 - length
    if usable_end <= usable_start:
        return [0.0]
    step = (usable_end - usable_start) / count
    return [usable_start + step * (i + 0.5) for i in range(count)]


@dataclass
class Sample:
    """A stream-copied excerpt of the source and the part of it that is scored.

    A stream copy has to start at a keyframe, so the excerpt begins up to a few seconds
    before the asked start (1.48 times the asked length on average in the Test bench data).
    Only the asked span is encoded and scored: frames before `start` are decoded and
    dropped by timestamp on both sides, so the pictures compared stay bit-exact.
    """
    path: str
    start: float = 0.0   # seconds into the excerpt where the asked span begins
    bytes: int = 0       # source bytes of the asked span, plus the keyframe it decodes from


def trim_filter(start: float) -> str:
    return f"trim=start={start:.6f}"


def _span(path: str, length: float) -> tuple[float, int]:
    """Where the last `length` seconds of an excerpt begin, and the source bytes from there."""
    out = run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,duration_time,size,flags",
               "-of", "csv=p=0", path], timeout=120).stdout
    packets = []
    for line in out.splitlines():
        parts = line.split(",")
        try:
            pts, size = float(parts[0]), int(parts[2])
        except (ValueError, IndexError):
            continue  # no timestamp: a packet the decoder discards
        try:
            dur = float(parts[1])
        except ValueError:
            dur = 0.0
        packets.append((pts, dur, size, "K" in (parts[3] if len(parts) > 3 else "")))
    if not packets:
        return 0.0, os.path.getsize(path)
    packets.sort()
    end = packets[-1][0] + packets[-1][1]
    start = max(0.0, end - length)
    if start <= packets[0][0] + 0.001:
        return 0.0, sum(p[2] for p in packets)
    kept = sum(p[2] for p in packets if p[0] >= start - 0.0005)
    key = packets[0][2] if packets[0][3] else 0  # the encoded span opens with a keyframe of its own
    return start, kept + key


def extract_samples(info: MediaInfo, workdir: str, count: int, length: float, cancel=None) -> list[Sample]:
    """Cut short stream-copied excerpts of the primary video stream."""
    if info.duration <= length * count * 1.5:
        count = max(1, int(info.duration // (length * 2)))
    samples = []
    for i, start in enumerate(sample_points(info.duration, count, length)):
        out = os.path.join(workdir, f"sample_{i:02d}.mkv")
        # +genpts: AVI and other sources without presentation timestamps cannot be written to
        # Matroska as they are ("Can't write packet with unknown timestamp").
        run_ffmpeg(["-fflags", "+genpts", "-ss", f"{start:.3f}", "-i", info.path, "-t", f"{length:.3f}",
                    "-map", f"0:{info.v_index}", "-c", "copy", "-an", "-sn", "-dn", out], cancel=cancel)
        if os.path.getsize(out) > 0:
            begin, span_bytes = _span(out, length)
            samples.append(Sample(out, begin, span_bytes))
    if not samples:
        raise RuntimeError("could not extract any sample from the source")
    return samples


def _as_sample(s) -> Sample:
    return s if isinstance(s, Sample) else Sample(s, 0.0, 0)


def encode_video_only(src: str, dst: str, cand: Candidate, q: int, info: MediaInfo, cancel=None,
                      start: float = 0.0) -> int:
    va = video_args(cand, q, info)
    cmd = [*va.pre_input, "-i", src, "-map", "0:v:0"]
    filters = ([trim_filter(start)] if start else []) + va.filters
    if filters:
        cmd += ["-vf", ",".join(filters)]
    cmd += [*va.codec, "-fps_mode", "passthrough", "-an", "-sn", dst]
    run_ffmpeg(cmd, cancel=cancel)
    return os.path.getsize(dst)


CEILING_TOLERANCE = 0.01  # outputs within 1% of each other count as the same size

# How much one step of q moves the scores (medians over 429 adjacent-q pairs from two
# Test bench runs, hevc_nvenc, 2026-12). After the first trial the search jumps to the q these
# slopes predict; after two it uses the slopes the file itself shows. The next trial always
# lies inside the range not yet ruled out, so a wrong slope (other encoders have other q
# scales) costs trials, never the result. On the measured data the first prediction was
# the final q on 18 of 42 files and within one step on 39 of 42.
MEAN_PER_Q = 0.31
P1_PER_Q = 0.67


def predict_q(q: int, score: Score, target: float, floor: float,
              mean_per_q: float = MEAN_PER_Q, p1_per_q: float = P1_PER_Q) -> int:
    """The highest q that a trial's scores suggest will still pass."""
    return q + math.floor(min((score.mean - target) / mean_per_q, (score.p1 - floor) / p1_per_q))


def _slopes(trials: list) -> tuple[float, float]:
    """Score change per step of q, from the last two trials when they differ in q."""
    a, b = trials[-2:] if len(trials) >= 2 else (None, None)
    if a is None or a.q == b.q:
        return MEAN_PER_Q, P1_PER_Q
    steps = b.q - a.q
    mean = (a.score.mean - b.score.mean) / steps
    p1 = (a.score.p1 - b.score.p1) / steps
    # Scores are noisy: a flat or rising pair says nothing about the slope, so keep the measured one.
    return (min(1.5, mean) if mean >= 0.1 else MEAN_PER_Q), (min(3.0, p1) if p1 >= 0.15 else P1_PER_Q)


@dataclass
class Trial:
    q: int
    score: Score
    bytes: int
    passed: bool


@dataclass
class SearchResult:
    candidate: Candidate
    q: int | None           # None when no value in range met the target
    score: Score | None
    sample_bytes: int
    trials: list[Trial]
    no_saving: bool = False  # stopped early: already too large at a quality that is still too low
    ceiling: bool = False    # stopped early: the encoder no longer spends more bits when asked for more quality
    encode_seconds: float = 0.0  # time spent encoding samples
    score_seconds: float = 0.0   # time spent measuring them

    @property
    def reached(self) -> bool:
        return self.q is not None

    def to_dict(self) -> dict:
        return {"encoder": self.candidate.encoder, "config": self.candidate.label, "q": self.q,
                "reached_target": self.reached, "no_saving": self.no_saving, "ceiling": self.ceiling,
                "encode_seconds": round(self.encode_seconds, 1), "score_seconds": round(self.score_seconds, 1),
                "score": self.score.to_dict() if self.score else None, "sample_bytes": self.sample_bytes,
                "trials": [{"q": t.q, "vmaf": round(t.score.mean, 2), "p1": round(t.score.p1, 2),
                            "bytes": t.bytes, "passed": t.passed} for t in self.trials]}


def search(samples: list[str], cand: Candidate, info: MediaInfo, workdir: str,
           target: float, floor: float, q_lo: int | None = None, q_hi: int | None = None,
           q_start: int | None = None, on_trial=None, on_step=None, cancel=None,
           max_bytes: float | None = None, hint: int | None = None, predict: bool = True) -> SearchResult:
    """Search for the highest q (smallest output) whose samples meet the target.

    The result has q None when even the best quality in range misses the target.
    `on_step(cand, q, phase, index, count)` is called before each sample is encoded
    ("encode") and before it is scored ("score"), so callers can show progress
    inside a trial.

    `max_bytes` is the largest sample output that would still be worth keeping. A trial
    that misses the target while already above it ends the search: every setting with
    more quality is larger still, so none can pass and save space.

    A trial that misses the target with an output no larger than an earlier, lower-quality
    trial's (within 1%) also ends the search: the encoder has reached a bitrate ceiling, so
    asking for still more quality changes nothing.

    `hint` is a likely answer. Without one the range is halved from a fixed start. With
    one the search begins there and steps away in growing strides (1, 1, 2, 4) until a pass
    and a miss bracket the answer, then halves the bracket. Both end on the same value;
    a hint within one step of the answer gets there in two or three trials instead of five.

    With `predict` (the default), each next trial goes to the q the latest scores predict
    (see predict_q), inside the range not yet ruled out; from the fourth trial on the rest
    is halved. Without it, the search halves or strides as described above.

    Within a trial the next sample is encoded while the previous one is scored, so the
    encoder (usually the GPU) and the measurement (the CPU) run at the same time.
    """
    samples = [_as_sample(x) for x in samples]
    spec = cand.spec
    low = spec.q_min if q_lo is None else max(spec.q_min, q_lo)
    high = spec.q_max if q_hi is None else min(spec.q_max, q_hi)
    q = min(high, max(low, hint if hint is not None else spec.q_start if q_start is None else q_start))
    striding, strides, first_passed = hint is not None, 0, None
    trials: list[Trial] = []
    best: Trial | None = None
    spent = {"encode": 0.0, "score": 0.0}

    def result(q_found, score, size, **flags) -> SearchResult:
        return SearchResult(cand, q_found, score, size, trials, encode_seconds=spent["encode"], score_seconds=spent["score"], **flags)

    while low <= high:
        frames, total = run_trial(samples, cand, q, info, workdir, spent, on_step, cancel)
        score = pool(frames)
        trial = Trial(q, score, total, score.passes(target, floor))
        trials.append(trial)
        if on_trial:
            on_trial(cand, trial)
        if not trial.passed and max_bytes is not None and total > max_bytes:
            return result(None, None, 0, no_saving=True)
        if not trial.passed and any(t.q > q and t.bytes >= total * (1 - CEILING_TOLERANCE) for t in trials[:-1]):
            # More quality was asked for than in an earlier trial and no more bits came out.
            return result(best.q, best.score, best.bytes, ceiling=True) if best else result(None, None, 0, ceiling=True)
        if trial.passed:
            best, low = trial, q + 1
        else:
            high = q - 1
        if predict:
            if len(trials) >= 4:
                q = (low + high) // 2  # the predictions are not closing in: halve what is left
            else:
                q = min(high, max(low, predict_q(q, score, target, floor, *_slopes(trials))))
            continue
        if striding and first_passed in (None, trial.passed):
            first_passed = trial.passed  # every trial so far went the same way: keep stepping that way
            stride = 1 if strides < 2 else 2 ** (strides - 1)
            q = min(high, max(low, q + stride if trial.passed else q - stride))
            strides += 1
        else:
            striding = False
            q = (low + high) // 2
    if best is None:
        return result(None, None, 0)
    return result(best.q, best.score, best.bytes)


def run_trial(samples: list[Sample], cand: Candidate, q: int, info: MediaInfo, workdir: str, spent: dict,
              on_step=None, cancel=None) -> tuple[list[float], int]:
    """Encode and score every sample at q. Returns the frame scores and the output bytes.

    Sample i+1 is encoded while sample i is scored. `spent` collects the time each side
    took; the two overlap, so together they exceed the time the trial took.
    """
    n = len(samples)
    outs = [os.path.join(workdir, f"trial_{i:02d}.mkv") for i in range(n)]

    def encode(i: int) -> tuple[int, float]:
        t0 = time.monotonic()
        size = encode_video_only(samples[i].path, outs[i], cand, q, info, cancel=cancel, start=samples[i].start)
        return size, time.monotonic() - t0

    frames: list[float] = []
    total = 0
    with ThreadPoolExecutor(max_workers=1) as ahead:
        pending = ahead.submit(encode, 0)
        try:
            for i in range(n):
                if on_step and not pending.done():
                    on_step(cand, q, "encode", i, n)
                size, took = pending.result()
                total += size
                spent["encode"] += took
                pending = ahead.submit(encode, i + 1) if i + 1 < n else None
                if on_step:
                    on_step(cand, q, "score", i, n)
                t1 = time.monotonic()
                frames += vmaf_frames(outs[i], samples[i].path, info, workdir, cancel=cancel, ref_start=samples[i].start)
                spent["score"] += time.monotonic() - t1
                os.remove(outs[i])
        finally:
            if pending is not None:
                try:
                    pending.result()
                except Exception:
                    pass  # the error that matters is already on its way out
            for out in outs:
                if os.path.exists(out):
                    os.remove(out)
    return frames, total
