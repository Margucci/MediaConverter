"""Quality measurement (VMAF) and the per-file quality search."""
from __future__ import annotations

import json
import os
import statistics
import math
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace

from .encoders import FRACTIONAL, GPU_DECODE, GPU_FRAMES, NVENC_PRESET, Candidate, as_limited, even_picture, full_range_8bit, in_memory_only, relabel, video_args
from .learn import large_picture
from .probe import MediaInfo
from .tools import (FFMPEG_VMAF, FFPROBE, Cancelled, Stalled, ToolError, carried, named_reason, out_of_video_memory, run, run_encode_into_score, run_ffmpeg,
                    scoring_threads)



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

# Long files are scored on fewer frames: the widest of these spacings that still scores MIN_SCORED
# frames (pipeline._coverage). At 6 and 12 the unscored frames are not even prepared: only groups
# of three neighbouring frames are kept, and the middle one of each group is scored, so the frame
# before and the frame after it are its real neighbours (libvmaf's motion measure needs both).
# Measured on an RTX 3050 with a 4K 59.94 fps HEVC film under a 28-thread limit: every 12th frame
# this way took 17.7 s for 40 s of film against 60.6 s for every 3rd frame the old way, and each
# of the 218 frames scored got the same score as in an every-frame run (docs/tuning.md).
SPACINGS = (12, 6, 3)
# 5,000 since 0.11.0 (10,000 before). Held against every frame on an RTX 3050 with 5,100 to 6,500
# frames scored at every 6th or 12th frame: the 1% low read +0.110, +0.054 and -0.076 (three files).
# A result within pipeline.WIDE_PASS_MARGIN of a limit is still scored again at every 3rd frame.
MIN_SCORED = 5_000
# A result at every 3rd frame is final when it scored this many frames (pipeline._verify). This is
# its own number: it was confirmed with 13,000 frames and more, and does not follow MIN_SCORED down.
FINAL_SCORED = 10_000
# Groups per period at each grouped spacing. A period is groups x spacing + 1 frames = DRIFT_PERIOD,
# so the scored frames move along by one frame every period and land on every position of an
# encoder's frame pattern equally often, as the drift drop does for every 3rd frame.
GROUPS = {6: 16, 12: 8}


def spacing_for(frames: int) -> int:
    """The widest spacing that still scores MIN_SCORED frames of a file this long; 3 when none does."""
    return next((n for n in SPACINGS if scored_count(frames, n) >= MIN_SCORED), SPACINGS[-1])


def scored_count(total: int, spacing: int) -> int:
    """How many frames a pass at this spacing scores out of `total` (a little fewer than total / spacing: see GROUPS)."""
    return len(scored_frames(total, spacing))


def group_select(spacing: int) -> str:
    """The select expression that keeps the groups of three for a grouped spacing.

    Within a period of M x N + 1 frames (r counts from 0): frames r = kN and kN + 1 for k < M
    (a middle frame and the frame after it), frames r = kN - 1 for 0 < k < M (the frame before
    a middle frame) and the period's last frame r = MN (the frame before the next period's
    first middle frame). That is 3M frames a period, in the order middle, after, before-the-next,
    so libvmaf's n_subsample=3 scores exactly the middle frames and each has both neighbours.
    """
    n, m = spacing, GROUPS[spacing]
    r = f"mod(n\\,{m * n + 1})"
    return (f"lt(mod({r}\\,{n})\\,2)*lt({r}\\,{m * n})+eq(mod({r}\\,{n})\\,{n - 1})*lt({r}\\,{m * n - 1})+eq({r}\\,{m * n})")


def _in_group(frame: int, spacing: int) -> bool:
    """group_select in Python: whether a frame number is kept."""
    n, m = spacing, GROUPS[spacing]
    r = frame % (m * n + 1)
    return (r % n < 2 and r < m * n) or (r % n == n - 1 and r < m * n - 1) or r == m * n


def scored_frames(total: int, spacing: int) -> list[int]:
    """The frame numbers, out of `total`, that a pass at this spacing scores."""
    if spacing <= 1:
        return list(range(total))
    if spacing in GROUPS:
        kept = [n for n in range(total) if _in_group(n, spacing)]
    else:
        kept = [n for n in range(total) if n % DRIFT_PERIOD != DRIFT_PERIOD - 1]   # the drift drop
        return kept[::spacing]
    return kept[::3]


def as_spaced(frames: list[float], spacing: int) -> list[float]:
    """What a pass at this spacing would have scored, taken from the scores of every frame.

    The same selection of frames as the real pass makes, with the scores of the every-frame
    run: not a second measurement, but what the wider spacing would have decided.
    """
    return [frames[n] for n in scored_frames(len(frames), spacing)]


def lowest_moments(scores: list[float], total: int, spacing: int, fps: float, count: int = 3, apart: float = 10.0) -> list[dict]:
    """The lowest-scoring frames of a scoring pass, each at least `apart` seconds from the others.

    `scores` are the pass's scores in order, `total` the frames of the file and `spacing` the
    pass's spacing, which together say which frame of the file each score belongs to. The time
    is the frame number over `fps`: exact for a constant frame rate, approximate otherwise.
    """
    if not scores or fps <= 0:
        return []
    numbers = scored_frames(max(total, len(scores)), spacing) if spacing > 1 else range(len(scores))
    picked: list[dict] = []
    for value, frame in sorted(zip(scores, numbers)):
        seconds = frame / fps
        if all(abs(seconds - p["seconds"]) >= apart for p in picked):
            picked.append({"seconds": round(seconds, 2), "frame": frame, "vmaf": round(value, 2)})
            if len(picked) == count:
                break
    return sorted(picked, key=lambda p: p["vmaf"])


def frames_fed(total: int, subsample: int) -> int:
    """Frames that reach libvmaf out of `total` at this spacing: every frame, all but the drift drop, or the kept groups.

    It is also the number of frames the scoring run writes, which is what its progress is counted in.
    """
    if subsample in GROUPS:
        period = GROUPS[subsample] * subsample + 1
        return total // period * 3 * GROUPS[subsample] + sum(1 for n in range(total % period) if _in_group(n, subsample))
    return total - total // DRIFT_PERIOD if subsample > 1 else total


def pool(frame_scores: list[float]) -> Score:
    if not frame_scores:
        raise ValueError("no frames were scored")
    ordered = sorted(frame_scores)
    p1 = ordered[max(0, int(len(ordered) * 0.01) - 1)] if len(ordered) >= 100 else ordered[0]
    return Score(statistics.fmean(ordered), p1, ordered[0], len(ordered))


def model_arg(info: MediaInfo) -> str:
    """The libvmaf option that names the quality model for this picture: the 4K model for the 2160p class, else nothing.

    The 4K model assumes a larger screen seen from closer and reads several points higher on the same
    pictures, so which model scores a file decides how hard it is compressed. The class goes by the picture
    whichever way up it is (`learn.resolution`): a portrait 1080x1920 has the pixels of 1080p and is scored as 1080p.
    """
    return ":model=version=vmaf_4k_v0.6.1" if large_picture(info.width, info.height) else ""


def vmaf_frames(distorted: str, reference: str, info: MediaInfo, workdir: str,
                subsample: int = 1, on_progress=None, cancel=None, duration: float = 0.0,
                ref_stream: str = "v:0", ref_start: float = 0.0, note: dict | None = None, frames: int = 0,
                colour: dict | None = None) -> list[float]:
    """Per-frame VMAF of `distorted` against `reference` (both decoded from frame 0).

    `subsample` is the spacing of the scored frames: 1 every frame, 3 every 3rd, 6 and 12 the
    grouped spacings (see SPACINGS). `ref_start` drops reference frames before that time
    (seconds, by timestamp), for a distorted file encoded from the same reference with the same
    trim (see Sample). `note`, when given, is told where the frames of a grouped pass were
    selected ("selected": "on the GPU" or "after decoding") and why the GPU was not used.
    `frames` is the number of frames both files hold, when known: progress is then counted in
    frames. The scoring clock gives every frame 40 ms whatever the file's frame rate, and a
    spaced pass writes only the frames it keeps, so time over `duration` reads 100% early for a
    30 fps file and stops near a quarter at every 12th frame.
    `colour`, when given, is filled with how far the two colour planes of the scored frames are from the
    reference's (`colour_figures`). VMAF reads brightness only, so a wrong tint does not move it. The
    figures come from the same run (libvmaf's PSNR feature) and leave the VMAF values as they are.
    """
    log = os.path.join(workdir, f"vmaf_{os.getpid()}_{abs(hash((distorted, reference))) % 10**8}.json")
    model = model_arg(info)
    grouped = subsample in GROUPS
    step = 3 if grouped else max(1, subsample)
    # Frames are paired by index, not by timestamp: container timestamp rounding
    # (Matroska stores milliseconds) would otherwise pair neighbouring frames.
    retime = "settb=AVTB,setpts=N*40000"
    cut = trim_filter(ref_start) + "," if ref_start else ""
    # An odd-sized source was encoded without its last column or row: the reference is compared without it too.
    even = "".join(f + "," for f in even_picture(info))
    # Ordinary video whose header calls it RGB: the reference says its real matrix first, as the encode did (encoders.relabel).
    marks = "".join(f + "," for f in relabel(info))
    # 8-bit full-range video: the reference goes to 10 bits the way the encode did (encoders.ten_bit), read as limited
    # range for that step. The encode is then read as limited range too, or libvmaf's two inputs would be brought
    # to one range by a conversion of one of them.
    level, same = "".join(f + "," for f in as_limited(info)), "setparams=range=tv," if full_range_8bit(info) else ""

    def graph(select: str, get_d: str = "", get_r: str = "") -> str:
        # n_threads is read here, when the run starts: it is this job's share of the scoring CPUs at that moment.
        opts = f"log_fmt=json:log_path={_esc(log)}:n_threads={scoring_threads()}:n_subsample={step}{model}{COLOUR_FEATURE if colour is not None else ''}"
        return (f"[0:v:0]{select}{get_d}{retime},{same}format=yuv420p10le[d];"
                f"[1:{ref_stream}]{marks}{cut}{select}{get_r}{even}{level}{retime},format=yuv420p10le[r];"
                f"[d][r]libvmaf={opts}")

    def score(decode: list[str], lavfi: str) -> None:
        run_ffmpeg([*decode, "-i", distorted, *decode, "-i", reference, "-lavfi", lavfi, "-f", "null", "-"],
                   duration=duration, on_progress=on_progress, cancel=cancel, binary=FFMPEG_VMAF, scoring=True,
                   frames=frames_fed(frames, subsample) if frames > 0 else 0)

    # decoders are exact, so the scores do not depend on where they run; an odd-sized picture is decoded on the
    # CPU all the same: the GPU decoder hands back a picture of the next even size
    decode = GPU_DECODE if info.gpu_measure and not in_memory_only(info) else []
    try:
        if grouped:
            select = f"select='{group_select(subsample)}',"
            # Not for a file with a display matrix: frames that stay on the GPU are not turned, so a source
            # stored on its side would be compared as stored, and an output that lost the turn would pass.
            on_gpu = (info.gpu_select and info.gpu_measure and not ref_start and not info.display_matrix and not in_memory_only(info)
                      and not full_range_8bit(info))   # its reference is selected after decoding: the graph below has not run with the step above
            if on_gpu:
                # The frames stay on the GPU until the unwanted ones are dropped, so only one frame in
                # spacing / 3 is copied to memory and converted. The output is always 10-bit; the
                # source is downloaded in its own depth. A source the GPU cannot decode, or one in a
                # layout this chain does not expect, fails at once and is then selected after decoding.
                source_format = "p010le" if info.bit_depth >= 10 else "nv12"
                try:
                    score(GPU_FRAMES, graph(select, "hwdownload,format=p010le,", f"hwdownload,format={source_format},"))
                except (Cancelled, Stalled):
                    raise
                except ToolError as exc:
                    on_gpu = False
                    why = ((exc.stderr or "").strip().splitlines() or [str(exc)])[-1][:200]
                    if note is not None:
                        note["fallback"] = why
                    if os.path.exists(log):
                        os.remove(log)
                    score(decode, graph(select))
            else:
                score(decode, graph(select))
            if note is not None:
                note["selected"] = "on the GPU" if on_gpu else "after decoding"
        elif subsample > 1:
            # libvmaf scores frame indexes that are multiples of n_subsample. Encoders repeat
            # a short frame pattern (5 B-frames is a 6-frame pattern), so a fixed stride can
            # land on the same, better-coded, frame types every time and read high. Dropping
            # one frame in every DRIFT_PERIOD from both inputs moves the stride along by one
            # each time, so every position in the pattern is sampled equally. (Keeping single
            # frames N apart with a select filter instead is wrong: libvmaf would measure motion
            # between frames N apart and score several points high. The grouped spacings keep
            # each scored frame's real neighbours for that reason.)
            score(decode, graph(f"select='not(eq(mod(n\\,{DRIFT_PERIOD})\\,{DRIFT_PERIOD - 1}))',"))
        else:
            score(decode, graph(""))
        with open(log) as fh:
            data = json.load(fh)
    finally:
        if os.path.exists(log):
            os.remove(log)
    if colour is not None:
        colour.update(colour_figures(data.get("frames", [])))
    return [f["metrics"]["vmaf"] for f in data.get("frames", []) if "vmaf" in f.get("metrics", {})]


COLOUR_FEATURE = ":feature=name=psnr"   # libvmaf then also writes psnr_y, psnr_cb and psnr_cr for every scored frame


def colour_figures(frames: list[dict]) -> dict:
    """How close the colour planes of the scored frames are to the reference's, in dB (higher is closer), from libvmaf's
    per-frame PSNR: the mean of each plane, and the lowest hundredth of the frames by their worse colour plane. Empty when
    the run wrote no such figures. Recorded only: no limit is held against them yet."""
    rows = [f["metrics"] for f in frames if "psnr_cb" in f.get("metrics", {}) and "psnr_cr" in f.get("metrics", {})]
    if not rows:
        return {}
    worse = sorted(min(r["psnr_cb"], r["psnr_cr"]) for r in rows)
    low = worse[:max(1, len(worse) // 100)]
    mean = lambda key: round(sum(r[key] for r in rows) / len(rows), 2)   # noqa: E731
    out = {"blue_db": mean("psnr_cb"), "red_db": mean("psnr_cr"), "low_db": round(sum(low) / len(low), 2), "frames": len(rows)}
    if all("psnr_y" in r for r in rows):
        out["brightness_db"] = mean("psnr_y")
    return out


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
    frames: int = 0      # pictures in the asked span, counted from the excerpt's packets (0 = not counted)
    at: float = 0.0      # seconds into the source where the asked span begins
    length: float = 0.0  # seconds asked for
    empty: bool = False  # decodes to no picture at all, wherever it was cut: left out of every trial
    shift: float = 0.0   # the excerpt's own start time: ffmpeg takes it off every picture time (see `starts_at`)

    @property
    def cut_at(self) -> float:
        """Where a filter in ffmpeg has to cut for the asked span: `start` as ffmpeg counts time in this file. 0 = no cut.

        `start` is a time as the file stores it, which is what ffprobe lists. ffmpeg counts from the file's
        start time, so its filters see every picture `shift` earlier. An excerpt mostly starts at 0 and the
        two agree; where it does not, a cut at `start` would drop the span's first pictures on both sides
        of a trial, and the count would be short without any picture being lost.
        """
        return max(self.start - self.shift, 0.000001) if self.start else 0.0


def trim_filter(start: float) -> str:
    return f"trim=start={start:.6f}"


def starts_at(path: str) -> float:
    """The start time an excerpt states for itself, in seconds: what ffmpeg takes off its picture times. 0 when unknown.

    A stream copy that opens with a keyframe followed by pictures shown before it (an open group of pictures)
    can start a few pictures above 0: the keyframe is the first packet and sets the start, the earlier ones
    are dropped by the decoder.
    """
    try:
        out = run([FFPROBE, "-v", "error", "-show_entries", "format=start_time", "-of", "csv=p=0", path], timeout=120).stdout
        return max(0.0, float(out.strip().split(",")[0]))
    except Exception:
        return 0.0


def _span(path: str, length: float, held: bool = False) -> tuple[float, int, int]:
    """Where the last `length` seconds of an excerpt begin, the source bytes from there and the pictures in it.

    `held`: the excerpt may end in a picture that the source holds for long (a sample moved to the edge of a
    hold). The time it is held then does not count: the span ends one picture's time after that picture
    appears, so it reaches back over the pictures before it.
    """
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
        return 0.0, os.path.getsize(path), 0
    packets.sort()
    end = packets[-1][0] + (min([p[1] for p in packets if p[1] > 0] or [0.0]) if held else packets[-1][1])
    start = max(0.0, end - length)
    if start <= packets[0][0] + 0.001:
        return 0.0, sum(p[2] for p in packets), len(packets)
    span = [p for p in packets if p[0] >= start - 0.0005]
    key = packets[0][2] if packets[0][3] else 0  # the encoded span opens with a keyframe of its own
    return start, sum(p[2] for p in span) + key, len(span)


BEFORE_HOLD = 1.0               # seconds between the end of a sample moved to before a hold and the picture that is held
PICTURE_SEARCH_PACKETS = 2000   # packets read at first when looking for the next stored picture; eight times more twice over if needed


def _picture_times(info: MediaInfo, interval: str) -> list[float]:
    """The times of the source's stored video pictures in one read interval of ffprobe, in the order stored."""
    out = run([FFPROBE, "-v", "error", "-select_streams", str(info.v_index), "-read_intervals", interval,
               "-show_entries", "packet=pts_time,dts_time", "-of", "csv=p=0", info.path], timeout=120).stdout
    times = []
    for line in out.splitlines():
        for part in line.split(","):   # the picture time, or the decode time where the file stores no other
            try:
                times.append(float(part))
                break
            except ValueError:
                continue
    return times


def nearest_pictures(info: MediaInfo, at: float, length: float, taken: list[float]) -> tuple[float | None, bool]:
    """Where to cut a sample instead, when the source stores no picture in its span: the nearest place that has some.

    A file with a variable frame rate can hold one picture for a minute and store nothing meanwhile. A sample
    cut there has nothing to encode or to score. The source is asked for its next stored picture after `at`
    and the sample starts there; when the file ends first, or that place would overlap another sample
    (`taken`: the starts of the others), it ends a second before the picture that is held. Returns (place, here):
    `place` is None when there is no such place; `here` says that pictures are stored inside the asked span
    itself, so the sample was not in a hold after all.
    """
    def free(place: float) -> bool:
        return place >= 0 and all(abs(place - other) >= length for other in taken)

    times, count = [], PICTURE_SEARCH_PACKETS
    for _ in range(3):   # the read starts at the keyframe before `at`; a long run of pictures before it needs a longer read
        times = _picture_times(info, f"{at:.3f}%+#{count}")
        if len(times) < count or any(t >= at for t in times):
            break
        count *= 8
    after = [t for t in times if t >= at - 0.0005]
    if any(t < at + length for t in after):
        return None, True
    if after and free(min(after)):
        return min(after), False
    before = [t for t in times if t < at]
    back = length * 4
    while not before:   # the read began after the hold: look back, further each time, for the picture that is held
        begin = max(0.0, at - back)
        before = [t for t in _picture_times(info, f"{begin:.3f}%{at:.3f}") if t < at]
        if begin <= 0:
            break
        back *= 4
    if before:
        # A second clear of the held picture: a stream copy is cut by decode time, and the first pictures after
        # the hold are stored with decode times right behind it, so a cut up to the held picture takes them along.
        place = max(0.0, max(before) - length - BEFORE_HOLD)
        if free(place):
            return place, False
    return None, False


class Samples(list):
    """The samples of one cut, with what was moved: `moved` lists {"at": asked place, "to": new place, or None when left out}."""
    moved: list


def extract_samples(info: MediaInfo, workdir: str, count: int, length: float, cancel=None, on_sample=None,
                    prefix: str = "sample") -> Samples:
    """Cut short stream-copied excerpts of the primary video stream. `on_sample(done, count)` follows the work.

    The excerpts are spread evenly, so another `count` gives other places in the file: 25 never
    coincides with the 4, 6, 8 or 10 of the search depths. `prefix` keeps the two sets apart on disk.

    A sample whose span stores no picture (the source holds one picture there) is cut again at the nearest
    place that has pictures, clear of the other samples, and is left out only when there is none.
    The list returned names those in `moved`.
    """
    if info.duration <= length * count * 1.5:
        count = max(1, int(info.duration // (length * 2)))
    samples = Samples()
    moved = samples.moved = []
    points = sample_points(info.duration, count, length)
    places = list(points)   # where each sample is, for keeping a moved one clear of the others
    for i, start in enumerate(points):
        if on_sample:
            on_sample(i, len(points))
        out = os.path.join(workdir, f"{prefix}_{i:02d}.mkv")
        _cut(info, out, start, length, cancel)
        if os.path.getsize(out) <= 0:
            continue
        sample = Sample(out, *_span(out, length), at=start, length=length, shift=starts_at(out))
        if not sample.frames:
            sample = _moved_to_pictures(sample, info, [p for n, p in enumerate(places) if n != i], cancel, moved)
            if sample is None:
                continue
            places[i] = sample.at
        samples.append(sample)
    if not samples:
        raise RuntimeError("could not extract any sample from the source" if not moved
                           else "no sample of the source holds a picture: it stores none where the samples are cut, nor nearby")
    return samples


def _moved_to_pictures(sample: Sample, info: MediaInfo, taken: list[float], cancel, moved: list) -> Sample | None:
    """A sample without a picture in its span, cut again where the source has pictures. None when it is left out.

    When the source cannot be asked, or it does store pictures in the span (so the count is what failed, not
    the place), the sample is returned as it was: uncounted, and scored on its own as before.
    """
    try:
        place, here = nearest_pictures(info, sample.at, sample.length, taken)
    except Cancelled:
        raise
    except Exception:   # the tool failed or took too long: nothing is known, so nothing is changed
        return sample
    if here:
        return sample
    note = {"at": round(sample.at, 1), "to": None}
    if place is not None:
        other = f"{sample.path}.moved.mkv"
        try:
            _cut(info, other, place, sample.length, cancel)
            begin, size, count = _span(other, sample.length, held=True) if os.path.getsize(other) > 0 else (0.0, 0, 0)
        except ToolError:
            count = 0
        if count > 0:
            os.replace(other, sample.path)
            note["to"] = round(place, 1)
            sample = Sample(sample.path, begin, size, count, at=place, length=sample.length, shift=starts_at(sample.path))
        elif os.path.exists(other):
            os.remove(other)
    moved.append(note)
    if note["to"] is None:
        if os.path.exists(sample.path):
            os.remove(sample.path)
        return None
    return sample


def _cut(info: MediaInfo, out: str, start: float, length: float, cancel=None, lead: float = 0.0) -> None:
    """Stream-copy `length` seconds of the video from `start`, opening `lead` seconds earlier (at the keyframe before that)."""
    lead = min(lead, start)
    # +genpts: AVI and other sources without presentation timestamps cannot be written to
    # Matroska as they are ("Can't write packet with unknown timestamp").
    run_ffmpeg(["-fflags", "+genpts", "-ss", f"{start - lead:.3f}", "-i", info.path, "-t", f"{length + lead:.3f}",
                "-map", f"0:{info.v_index}", "-c", "copy", "-an", "-sn", "-dn", out], cancel=cancel)


SHORT_ALLOWED = 2    # pictures a sample may decode short of its packets and simply be scored as it is
RECUT_LEAD = 10.0    # seconds earlier a short sample is opened, so that it decodes from an earlier keyframe


def _decoded_in_span(path: str, start: float) -> int | None:
    """How many pictures of an excerpt's asked span the software decoder gives. None when that could not be counted."""
    try:
        out = run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time,best_effort_timestamp_time",
                   "-of", "csv=p=1", path], timeout=600).stdout
    except Exception:
        return None
    count = 0
    for line in out.splitlines():
        if not line.startswith("frame,"):
            continue
        for part in line.split(",")[1:]:
            try:
                count += float(part) >= start - 0.0005
                break
            except ValueError:
                continue
    return count


def recount_samples(samples: list[Sample], info: MediaInfo, cancel=None, state: dict | None = None) -> bool:
    """Set each sample's picture count to what it really decodes to. True when a count changed.

    Called after a trial whose counts did not agree: a sample gave fewer pictures than it has packets. Both
    sides of a trial decode the same excerpt, so they lose the same pictures and the rest still pair one for
    one; the trial only has to expect the right number. A sample short by SHORT_ALLOWED pictures or fewer
    stands as it is. One that is short by more is cut again from an earlier keyframe (a wrong keyframe mark
    where it was cut makes the decoder drop what follows), then from another place nearby; the best cut is
    kept, with the shortfall noted in `state["short"]`. A sample that decodes to nothing wherever it is cut
    is marked empty and left out of every trial. A sample whose pictures were never counted (0) is counted
    here like the others, so one that gives no picture is found and not handed to an encoder again. Files whose storage explains the difference (two packets a
    picture, entries without a picture) are counted and nothing more.
    """
    changed = False
    for sample in samples:
        if sample.empty:
            continue
        got = _decoded_in_span(sample.path, sample.start)
        if got is None or (got == sample.frames and got > 0):
            continue   # (a sample that was never counted and decodes to nothing goes on to be cut again)
        changed = True
        packets, short = sample.frames, sample.frames - got
        explained = info.codec == "mpeg4" or info.interlaced or (got > 0 and abs(packets - 2 * got) <= SHORT_ALLOWED)
        if got > 0 and (short <= SHORT_ALLOWED or explained or not sample.length):
            sample.frames = got
            continue
        best = (got, None)   # (pictures, file of another cut)
        shift = sample.length * 2
        moved = sample.at + shift if sample.at + shift + sample.length < info.duration else max(0.0, sample.at - shift)
        for number, (at, lead) in enumerate(((sample.at, RECUT_LEAD), (moved, 0.0), (moved, RECUT_LEAD))):
            other = f"{sample.path}.cut{number}.mkv"
            try:
                _cut(info, other, at, sample.length, cancel, lead)
                begin, size, count = _span(other, sample.length)
                decoded = _decoded_in_span(other, begin) if os.path.getsize(other) > 0 else 0
            except ToolError:
                decoded = 0
            if decoded and decoded > best[0]:
                if best[1] and os.path.exists(best[1][0]):
                    os.remove(best[1][0])
                best = (decoded, (other, at, begin, size, count))
            elif os.path.exists(other):
                os.remove(other)
            if decoded and count - decoded <= SHORT_ALLOWED:
                break
        if best[1]:
            other, at, begin, size, packets = best[1]
            os.replace(other, sample.path)
            sample.start, sample.bytes, sample.at, sample.shift = begin, size, at, starts_at(sample.path)
        sample.frames = best[0]
        if best[0] <= 0:
            sample.empty = True
        elif packets - best[0] > SHORT_ALLOWED and state is not None:
            state.setdefault("short", {})[sample.path] = {"at": round(sample.at, 1), "packets": packets, "scored": best[0]}
    if all(s.empty for s in samples):
        raise RuntimeError("no sample of the source decodes to a picture")
    return changed


def _as_sample(s) -> Sample:
    return s if isinstance(s, Sample) else Sample(s, 0.0, 0)


def encode_video_only(src: str, dst: str, cand: Candidate, q: float, info: MediaInfo, cancel=None,
                      start: float = 0.0, measuring: bool = False) -> int:
    # A sample trial never keeps its frames on the GPU: the excerpt is cut by timestamp first.
    va = video_args(cand, q, replace(info, gpu_frames=False), measuring=measuring)
    cmd = [*va.pre_input, "-i", src, "-map", "0:v:0"]
    filters = ([trim_filter(start)] if start else []) + va.filters
    if filters:
        cmd += ["-vf", ",".join(filters)]
    cmd += [*va.codec, "-fps_mode", "passthrough", "-an", "-sn", dst]
    run_ffmpeg(cmd, cancel=cancel, scoring=True)   # a sample trial: kept off the CPUs reserved for the full encode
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


def predict_q(q: float, score: Score, target: float, floor: float,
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


def whole(q):
    """23 for 23.0, 23.5 unchanged: quality levels are shown and stored without a needless decimal."""
    return int(q) if float(q).is_integer() else float(q)


def bitrate_profile(path: str) -> dict:
    """Average and highest one-second video bitrate of a file, in Mb/s, from its packets. Empty when unreadable."""
    try:
        out = run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,size",
                   "-of", "csv=p=0", path], timeout=1800).stdout
    except Exception:
        return {}
    return _profile(_packet_rows(out))


def _packet_rows(text: str):
    for line in text.splitlines():
        parts = line.split(",")
        try:
            yield float(parts[0]), int(parts[1])
        except (ValueError, IndexError):
            continue


def _profile(rows) -> dict:
    """Average and highest one-second bitrate from (time in seconds, bytes) pairs."""
    seconds: dict[int, int] = {}
    total, first, last = 0, None, None
    for pts, size in rows:
        seconds[int(pts)] = seconds.get(int(pts), 0) + size
        total += size
        first = pts if first is None else min(first, pts)
        last = pts if last is None else max(last, pts)
    if not seconds or last is None or last <= first:
        return {}
    span = last - first
    # The first and last second are usually partial, so they only count when nothing else does.
    full = [v for k, v in seconds.items() if int(first) < k < int(last)] or list(seconds.values())
    return {"avg_mbps": round(total * 8 / span / 1e6, 2), "peak_mbps": round(max(full) * 8 / 1e6, 2), "seconds": round(span, 1)}


@dataclass
class Trial:
    q: float
    score: Score
    bytes: int
    passed: bool
    peak_mbps: float | None = None   # highest one-second bitrate of the sample output (Test bench only)
    avg_mbps: float | None = None

    def to_dict(self) -> dict:
        d = {"q": whole(self.q), "vmaf": round(self.score.mean, 2), "p1": round(self.score.p1, 2), "bytes": self.bytes, "passed": self.passed}
        if self.peak_mbps is not None:
            d.update(peak_mbps=self.peak_mbps, avg_mbps=self.avg_mbps)
        return d


@dataclass
class SearchResult:
    candidate: Candidate
    q: float | None         # None when no value in range met the target
    score: Score | None
    sample_bytes: int
    trials: list[Trial]
    no_saving: bool = False  # stopped early: already too large at a quality that is still too low
    ceiling: bool = False    # stopped early: the encoder no longer spends more bits when asked for more quality
    encode_seconds: float = 0.0  # time spent encoding samples
    score_seconds: float = 0.0   # time spent measuring them
    seconds: float = 0.0         # time the search took on the clock
    step: float = 1.0            # smallest change of q that was tried
    method: str = ""             # how samples were encoded and scored: "combined" or "separate"

    @property
    def reached(self) -> bool:
        return self.q is not None

    def to_dict(self) -> dict:
        return {"encoder": self.candidate.encoder, "config": self.candidate.label, "q": None if self.q is None else whole(self.q),
                "reached_target": self.reached, "no_saving": self.no_saving, "ceiling": self.ceiling,
                "encode_seconds": round(self.encode_seconds, 1), "score_seconds": round(self.score_seconds, 1),
                "seconds": round(self.seconds, 1), "step": self.step, "method": self.method,
                **({"preset": self.candidate.preset or NVENC_PRESET} if self.candidate.spec.vendor == "nvidia" else {}),
                "score": self.score.to_dict() if self.score else None, "sample_bytes": self.sample_bytes,
                "trials": [t.to_dict() for t in self.trials]}


def search(samples: list[str], cand: Candidate, info: MediaInfo, workdir: str,
           target: float, floor: float, q_lo: int | None = None, q_hi: int | None = None,
           q_start: int | None = None, on_trial=None, on_step=None, cancel=None,
           max_bytes: float | None = None, hint: int | None = None, predict: bool = True,
           half_steps: bool = False, state: dict | None = None, measuring: bool = False) -> SearchResult:
    """Search for the highest q (smallest output) whose samples meet the target.

    The result has q None when even the best quality in range misses the target.
    `on_step(cand, q, done, count)` is called as a trial advances (`done` of `count`
    units: frames, or half-samples), so callers can show progress inside a trial.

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

    With `half_steps` (and an encoder that takes a fraction), the whole-number search is
    followed by one more trial half a step above its answer, but only when the passing
    trial and the failing trial one step above it, read as a straight line, say the half
    step passes. Half a step moves the mean by about 0.15, so anything finer is noise.

    `state` is shared by the searches of one job: {"method": "combined" | "separate"} and
    what happened ("fallback": why the combined method was given up). See run_trial.
    """
    samples = [_as_sample(x) for x in samples]
    spec = cand.spec
    state = state if state is not None else {}
    low = spec.q_min if q_lo is None else max(spec.q_min, q_lo)
    high = spec.q_max if q_hi is None else min(spec.q_max, q_hi)
    q = min(high, max(low, hint if hint is not None else spec.q_start if q_start is None else q_start))
    striding, strides, first_passed = hint is not None, 0, None
    trials: list[Trial] = []
    best: Trial | None = None
    spent = {"encode": 0.0, "score": 0.0}
    began = time.monotonic()
    fine = half_steps and cand.encoder in FRACTIONAL

    def result(q_found, score, size, **flags) -> SearchResult:
        return SearchResult(cand, q_found, score, size, trials, encode_seconds=spent["encode"], score_seconds=spent["score"],
                            seconds=time.monotonic() - began, step=0.5 if fine else 1.0, method=state.get("method", "separate"), **flags)

    def attempt(at) -> Trial:
        frames, total, rates = run_trial(samples, cand, at, info, workdir, spent, on_step, cancel, state=state, measuring=measuring)
        score = pool(frames)
        trial = Trial(at, score, total, score.passes(target, floor), rates.get("peak_mbps"), rates.get("avg_mbps"))
        trials.append(trial)
        if on_trial:
            on_trial(cand, trial)
        return trial

    while low <= high:
        trial = attempt(q)
        score, total = trial.score, trial.bytes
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
    above = next((t for t in trials if t.q == best.q + 1 and not t.passed), None)
    if fine and above is not None and half_step_likely(best, above, target, floor):
        half = attempt(best.q + 0.5)
        if half.passed and half.bytes < best.bytes:
            best = half
    return result(best.q, best.score, best.bytes)


def half_step_likely(passed: Trial, failed: Trial, target: float, floor: float) -> bool:
    """Whether the setting midway between a passing and a failing trial should pass, reading the two as a straight line."""
    return (passed.score.mean + failed.score.mean) / 2 >= target and (passed.score.p1 + failed.score.p1) / 2 >= floor


class PairingError(RuntimeError):
    """The pictures that were scored are not the pictures that were encoded, one for one."""


MEMORY_RETRIES = 3   # times one trial is run again after the graphics card ran out of memory


def run_trial(samples: list[Sample], cand: Candidate, q: float, info: MediaInfo, workdir: str, spent: dict,
              on_step=None, cancel=None, state: dict | None = None, measuring: bool = False) -> tuple[list[float], int, dict]:
    """One trial (see `_trial`), run again when the graphics card had no memory left for it.

    Several files use one card at a time: a search, a full encode and a verification. A trial that starts
    while the other two hold most of the video memory ends with "out of memory", which says nothing about the
    file or the configuration. `state["on_memory"](attempt, error)` is then asked to wait until other work
    has ended; when it returns True the same trial runs again, at most MEMORY_RETRIES times. Without that
    function, or when it returns False, the error is raised as before. It is never taken as a reason to
    give up the one-process method.
    """
    state = state if state is not None else {}
    attempt = 0
    while True:
        try:
            return _trial(samples, cand, q, info, workdir, spent, on_step, cancel, state, measuring)
        except ToolError as exc:
            wait = state.get("on_memory")
            attempt += 1
            if not (out_of_video_memory(exc) and wait and attempt <= MEMORY_RETRIES and wait(attempt, exc)):
                raise


def _trial(samples: list[Sample], cand: Candidate, q: float, info: MediaInfo, workdir: str, spent: dict,
           on_step=None, cancel=None, state: dict | None = None, measuring: bool = False) -> tuple[list[float], int, dict]:
    """Encode and score every sample at q. Returns the frame scores, the output bytes and, when measuring, the bitrates.

    Two methods give the same kind of answer:

      combined  One encoder process takes every sample in turn and writes one stream, which one
                scoring process reads while it is produced. Two process starts per trial.
      separate  One encoder process and one scoring process per sample, the next sample encoded
                while the previous one is scored. Two process starts per sample.

    The combined method is used when `state["method"]` asks for it and every sample's picture
    count is known. Its result is only accepted when the pictures encoded, the pictures scored and
    the pictures expected are the same number; otherwise, and after any tool error or stall, the
    job goes back to the separate method for good and `state["fallback"]` says why.
    """
    state = state if state is not None else {}
    samples = [s for s in samples if not s.empty] or samples
    if state.get("method") == "combined" and all(s.frames > 0 for s in samples):
        try:
            try:
                return _trial_combined(samples, cand, q, info, workdir, spent, on_step, cancel, measuring)
            except PairingError:
                # The counts did not agree: count what each sample really decodes to, once, and go again with those.
                done = state.setdefault("recounted", set())   # one set of samples is counted once
                if samples[0].path in done or not recount_samples(samples, info, cancel, state):
                    raise
                done.add(samples[0].path)
                samples = [s for s in samples if not s.empty]
                return _trial_combined(samples, cand, q, info, workdir, spent, on_step, cancel, measuring)
        except Cancelled:
            raise
        except (PairingError, ToolError, OSError, ValueError) as exc:
            if out_of_video_memory(exc):
                raise   # the card was full: nothing is wrong with the method, and the other one needs more of the card
            why = said_why(exc, tuple(p for p in (*(s.path for s in samples), getattr(info, "path", "")) if p))
            state["method"] = "separate"
            state["fallback"] = f"{exc}" + (f" ({why})" if why else "")
            if state.get("on_fallback"):
                state["on_fallback"](state["fallback"])
    else:
        state["method"] = "separate"
    try:
        return _trial_separate(samples, cand, q, info, workdir, spent, on_step, cancel, measuring, state)
    except ToolError as exc:
        if out_of_video_memory(exc):
            raise   # the card was full: the samples are not the cause
        # A sample that gives no picture at all ends its encode with an error. Count once what each sample
        # decodes to; when that changes anything (a sample cut again, or left out as empty), go again.
        done = state.setdefault("recounted", set())
        if samples[0].path in done or not recount_samples(samples, info, cancel, state):
            raise
        done.add(samples[0].path)
        return _trial_separate([s for s in samples if not s.empty], cand, q, info, workdir, spent, on_step, cancel, measuring, state)


def said_why(exc: BaseException, paths: tuple = ()) -> str:
    """The line of a failed tool's output that names the reason, for the note that the sample method was given up. "" when it said nothing.

    libvmaf's first complaint is the cause and everything after it is what followed from it, so that line
    is taken when there is one; otherwise the last line that is not one ffmpeg closes every failed run
    with (`tools.named_reason`). A path in it says nothing and is taken out.
    """
    said = (getattr(exc, "stderr", "") or "").strip()
    if not said:
        return ""
    own = next((line for line in said.splitlines() if line.strip().startswith("libvmaf ERROR")), None)
    return named_reason(own or said, "", paths)


def _segments(first_input: int, samples: list[Sample], first: list[str] | tuple = ()) -> str:
    """Filter chains that cut each sample to its span and join them into one picture sequence, ending in an open pad.

    `first`: filters every sample passes before anything else (encoders.relabel: a sample is a copy of
    the source's stream and carries its labels).
    """
    lead = "".join(f + "," for f in first)
    chains = [f"[{first_input + i}:v:0]{lead}{trim_filter(s.cut_at) + ',' if s.cut_at else ''}setpts=PTS-STARTPTS[s{i}]" for i, s in enumerate(samples)]
    return ";".join(chains) + ";" + "".join(f"[s{i}]" for i in range(len(samples))) + f"concat=n={len(samples)}:v=1:a=0"


def _trial_combined(samples: list[Sample], cand: Candidate, q: float, info: MediaInfo, workdir: str, spent: dict,
                    on_step, cancel, measuring: bool) -> tuple[list[float], int, dict]:
    expected = sum(s.frames for s in samples)
    joins, at = [], 0
    for s in samples[:-1]:
        at += s.frames
        joins.append(at)
    # Every sample is an input of its own, decoded on the CPU: one GPU decoder per input would
    # not fit in the video memory of a small card.
    va = video_args(cand, q, replace(info, gpu_decode=False), measuring=measuring, keyframes=joins)
    encode = list(va.pre_input)
    for s in samples:
        encode += ["-i", s.path]
    encode += ["-filter_complex", _segments(0, samples, relabel(info)) + "".join("," + f for f in va.filters) + "[v]", "-map", "[v]",
               *va.codec, "-fps_mode", "passthrough", "-an", "-sn", "-f", "matroska", "pipe:1"]

    log = os.path.join(workdir, f"vmaf_{os.getpid()}_{abs(hash((cand.label, q, samples[0].path))) % 10**8}.json")
    model = model_arg(info)
    retime = "settb=AVTB,setpts=N*40000,format=yuv420p10le"
    # shortest: scoring ends with the shorter side, so a missing picture on either side shows in the count
    even = "".join(f + "," for f in even_picture(info))   # the reference without the column or row the encode left out
    # 8-bit full-range video: both sides as in vmaf_frames (encoders.ten_bit)
    level, same = "".join(f + "," for f in as_limited(info)), "setparams=range=tv," if full_range_8bit(info) else ""
    graph = (f"[0:v:0]{same}{retime}[d];{_segments(1, samples, relabel(info))},{even}{level}{retime}[r];"
             f"[d][r]libvmaf=log_fmt=json:log_path={_esc(log)}:n_threads={scoring_threads()}:n_subsample=1{model}:shortest=1")
    score = [*(GPU_DECODE if info.gpu_measure and not in_memory_only(info) else []), "-f", "matroska", "-i", "pipe:0"]
    for s in samples:
        score += ["-i", s.path]
    score += ["-lavfi", graph, "-f", "null", "-"]

    keep = os.path.join(workdir, "trial_stream.mkv") if measuring else None
    progress = (lambda fraction: on_step(cand, q, int(fraction * expected), expected)) if on_step else None
    began = time.monotonic()
    try:
        if on_step:
            on_step(cand, q, 0, expected)
        ran = run_encode_into_score(encode, score, expected, progress, cancel, keep)
        with open(log) as fh:
            data = json.load(fh)
        rates = bitrate_profile(keep) if keep else {}
    finally:
        for path in (log, keep):
            if path and os.path.exists(path):
                os.remove(path)
    took = time.monotonic() - began
    spent["encode"] += took   # the two run together, so each took the whole trial
    spent["score"] += took
    frames = [f["metrics"]["vmaf"] for f in data.get("frames", []) if "vmaf" in f.get("metrics", {})]
    if not (ran["encoded"] == len(frames) == expected):
        raise PairingError(f"{ran['encoded']} pictures were encoded and {len(frames)} scored where {expected} were expected")
    return frames, ran["bytes"], rates


def _trial_separate(samples: list[Sample], cand: Candidate, q: float, info: MediaInfo, workdir: str, spent: dict,
                    on_step, cancel, measuring: bool, state: dict | None = None) -> tuple[list[float], int, dict]:
    """Sample i+1 is encoded while sample i is scored. `spent` collects the time each side
    took; the two overlap, so together they exceed the time the trial took.

    A sample that gives fewer scores than it has packets is noted in `state["short"]`, by its file: where
    it is in the source, the pictures its packets count and the pictures scored. That is where the
    decoder gave no picture, which the one-process method only reports as a total.
    """
    n = len(samples)
    outs = [os.path.join(workdir, f"trial_{i:02d}.mkv") for i in range(n)]

    def encode(i: int) -> tuple[int, float]:
        t0 = time.monotonic()
        size = encode_video_only(samples[i].path, outs[i], cand, q, info, cancel=cancel, start=samples[i].cut_at,
                                 **({"measuring": True} if measuring else {}))
        return size, time.monotonic() - t0

    frames: list[float] = []
    total = 0
    peaks, seconds = [], 0.0
    with ThreadPoolExecutor(max_workers=1) as ahead:
        encode = carried(encode)   # the helper thread works for the same job: same CPUs, same pause
        pending = ahead.submit(encode, 0)
        try:
            for i in range(n):
                if on_step and not pending.done():
                    on_step(cand, q, 2 * i, 2 * n)
                size, took = pending.result()
                total += size
                spent["encode"] += took
                pending = ahead.submit(encode, i + 1) if i + 1 < n else None
                if on_step:
                    on_step(cand, q, 2 * i + 1, 2 * n)
                t1 = time.monotonic()
                got = vmaf_frames(outs[i], samples[i].path, info, workdir, cancel=cancel, ref_start=samples[i].cut_at)
                frames += got
                spent["score"] += time.monotonic() - t1
                if state is not None and samples[i].frames and len(got) != samples[i].frames:
                    state.setdefault("short", {})[samples[i].path] = {"at": round(samples[i].at, 1), "packets": samples[i].frames, "scored": len(got)}
                if measuring:
                    rates = bitrate_profile(outs[i])
                    if rates:
                        peaks.append(rates["peak_mbps"])
                        seconds += rates["seconds"]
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
    rates = {"peak_mbps": max(peaks), "avg_mbps": round(total * 8 / seconds / 1e6, 2)} if peaks and seconds else {}
    return frames, total, rates
