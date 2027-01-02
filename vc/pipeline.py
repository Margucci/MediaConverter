"""The per-file conversion pipeline: analyze, sample, encode, verify, finalize."""
from __future__ import annotations

import hashlib
import itertools
import math
import os
import re
import shutil
import sqlite3
import subprocess   # only for the name of its timeout; every process is started through vc.tools
import time
from contextlib import contextmanager
from dataclasses import replace

from . import (__version__, audio, audiocheck, catalog, classify, config, cpu, filedates, folders, hardware, health, issues, learn, locations, mpeg4,
               quality, telemetry, testprofile)
from .db import ACTIVE
from .encoders import SPECS, Candidate, candidates, even_size, fmt_q, frames_on_gpu, full_range_8bit, odd_sized, rate_limit, video_args
from .log import log
from .redact import quote
from .probe import RGB_LABEL, TAG_MARKER, MediaInfo, disposition_args, probe, stores_rgb, unlabelled_wide_colour, use_picture_colours
from .quality import whole
from .tools import (FFMPEG, FFPROBE, Cancelled, ErrorLines, Stalled, ToolError, Work, encoding, named_reason, out_of_video_memory, run, run_ffmpeg,
                    working)

CODEC_NAMES = {"hevc": "hevc", "av1": "av1"}


def spaced(spacing: int) -> str:
    """A scoring spacing in words: "every frame", "every 3rd frame", "every 12th frame"."""
    return "every frame" if spacing <= 1 else f"every {spacing}{'rd' if spacing == 3 else 'th'} frame"
STALE_TAGS = ("BPS", "NUMBER_OF_BYTES", "NUMBER_OF_FRAMES", "DURATION", "_STATISTICS_WRITING_APP",
              "_STATISTICS_WRITING_DATE_UTC", "_STATISTICS_TAGS")


# The whole-file quality check. With verification coverage on "Automatic", a file of ten minutes or
# more is first scored at the widest spacing (every 12th, 6th or 3rd frame) that still scores
# quality.MIN_SCORED frames (quality.spacing_for). A result at every 6th or 12th frame that is within WIDE_PASS_MARGIN of
# a limit is followed by every 3rd frame, which scores other frames. A result at every 3rd frame
# stands when it scored quality.FINAL_SCORED frames or more; with fewer, one within FIRST_PASS_MARGIN
# of a limit is settled by every frame. A result that is clear of both limits, or clearly below one,
# stands. Shorter files keep every frame: it is cheap there, and on a 66-second file every 3rd frame
# read the 1% low 0.89 and 1.44 lower than every frame.
# What the numbers rest on (docs/tuning.md): five whole files scored on every frame with NVENC on an
# RTX 3050 (1080p and 2160p, 39,000 to 179,000 frames). The 1% low at every 3rd frame was within
# 0.034 of every frame, and within 0.017 on the four files where every 3rd frame scored 20,000 frames
# or more; at every 6th within 0.110 and at every 12th within 0.114. The mean was within 0.027 at
# every spacing, and pass or fail was the same at every spacing on all five. Hence 0.2 after a wide
# pass (it was 0.3, set from one public film; of 40 whole-file results so far 9 fall within 0.3 of a
# limit and 4 within 0.2), and no every-frame pass on a long file: on a 124-minute 2160p film that
# pass took about two hours to move the 1% low from 92.136 to 92.119. The cost: a file within about
# 0.1 of a limit can be judged the other way.
FIRST_PASS_SUBSAMPLE = 3
FIRST_PASS_MARGIN = 0.2
WIDE_PASS_MARGIN = 0.2
FIRST_PASS_MIN_SECONDS = 600

# The lowest-scoring moments recorded for each verified file, and how far apart they must be to count
# as different moments (seconds).
LOWEST_MOMENTS, LOWEST_APART = 3, 10.0
# Before a file at least this long is encoded with a sample 1% low less than EXTRA_SAMPLE_MARGIN
# above the floor, EXTRA_SAMPLES other samples are scored at the chosen setting and the setting is
# lowered if they miss. A missed full encode of a long file costs far more than the few minutes this
# takes (two 2160p films lost about 2 hours each). The margin was 1.0 until 0.8.0. In the 0.7.0 run
# the samples read the 1% low up to 2.12 above the whole file, a film with 1.86 of margin missed the
# floor by 0.26, and files 2.3 and 3.1 above the floor passed without the step, hence 2.0. Rests on
# four files with extra samples and a whole-file result (docs/tuning.md).
LONG_FILE_SECONDS = 1800
EXTRA_SAMPLE_MARGIN = 2.0
EXTRA_SAMPLES = 25
# How often the setting is lowered and the further samples scored again. Three until 0.19.0: of the owner's
# files that went through this step, most ended after one or two rounds, a few after three, and one ran out
# a few hundredths under the target while the setting it had reached still promised to save over half of the
# file (docs/tuning.md). A conversion cannot go on in vain: a round that misses at a setting whose predicted
# saving is below the minimum ends the step (see _extra_samples).
EXTRA_ROUNDS = 6
# Free space asked for in the output folder before an encode starts while other outputs wait there:
# the predicted output and a little more.
SPACE_FACTOR, SPACE_RESERVE = 1.1, 512 * 1024 * 1024


class Skip(Exception):
    """The file is left as it is, for a stated reason. Not an error."""


class Failed(Exception):
    """The conversion could not be completed. The original is untouched.

    `issue` names the kind of entry this failure leaves on the Issues list (see issues.KINDS),
    for failures that a change to the program could remove.
    """

    def __init__(self, message: str, issue: str = "", data: dict | None = None, remember: bool = True):
        super().__init__(message)
        self.issue, self.data = issue, data or {}
        # False for a fault of the setup and not of the file (a folder that is missing): the record
        # of analyzed files is not written, so the file is taken up again once the fault is gone.
        self.remember = remember


# Shares of the "sampling" stage: cutting the samples, then the search.
EXTRACT_SHARE = 0.04
# How far a configuration's bar has moved after x trials: 38% after one, 62% after two, 76% after
# three. The number of trials is not known in advance, so the bar slows instead of stopping.
TRIAL_DECAY = 0.62
# Sample scores must beat the chosen setting's by the whole-file miss plus this much before
# another sampled setting is taken as covering the miss.
COVER_MEAN, COVER_P1 = 0.15, 0.2
MAX_RETRY_STEPS = 4.0
SIZE_PER_Q = 0.11  # share by which the output grows per step of quality, when the file's own trials do not say


HDR_NAMES = {"hdr10": "HDR10", "hdr10plus": "HDR10+", "hlg": "HLG", "dv": "Dolby Vision"}


GONE = "Source file no longer exists: it was deleted, moved or renamed before or during its turn"


class Gone(Failed):
    """The source is not there any more. Not a fault of the file or of the program: nothing is listed under Issues
    and nothing is remembered about the file."""

    def __init__(self):
        super().__init__(GONE, remember=False)


def check_supported(info: MediaInfo, s: dict, test: bool = False) -> None:
    """Raise Skip (or Failed) when this file is not converted under these settings. The file itself is not read."""
    codec = s["codec"]
    if info.width <= 0 or info.height <= 0:
        raise Skip(f"The picture size could not be read from the file (it states {info.width}x{info.height}), so it cannot be converted; original kept")
    if info.converted_by and not test:
        raise Skip(f"Already converted by MediaConverter {info.converted_by}")
    if stores_rgb(info):
        # Not ordinary video with a wrong label (probe.mislabelled_rgb, which is converted): the planes are red, green and blue.
        raise Skip(f"The video stores its pictures as RGB ({info.pix_fmt}), not as the brightness and colour planes a video normally has. "
                   "A conversion would have to change every colour value, so the original is kept")
    if info.hdr != "sdr":
        # Not a setting: the quality measure (VMAF) is built on SDR, so an HDR result could not be trusted.
        raise Skip(f"{HDR_NAMES.get(info.hdr, 'HDR')} source; HDR is not converted, because the quality measure is not proven for HDR. Original kept")
    if unlabelled_wide_colour(info):
        raise Skip("10-bit 2160p video labelled BT.2020 without a transfer label: it may be HDR that is not labelled, "
                   "and HDR is not converted. Original kept")
    if info.interlaced:
        raise Skip("Interlaced video is not supported yet")
    if info.bit_depth > 10:
        raise Skip(f"{info.bit_depth}-bit video is not supported")
    if info.codec == "av1" and codec == "hevc":
        raise Skip("Source is AV1, which is already more efficient than HEVC")
    if info.extra_video:
        raise Skip("File has more than one video stream; original kept so none is dropped")
    if info.codec == CODEC_NAMES[codec] and s["skip_same_codec"]:
        raise Skip(f"Source is already {codec.upper()}")
    if info.duration < 20:
        raise Skip("Shorter than 20 seconds")
    if info.video_bitrate <= 0:
        raise Failed("could not determine the source video bitrate")


FRAME_TIME_LIMIT = 0.003   # seconds a picture's time in the output may differ from the source's
# The listing of the source's picture times is written by a stream copy, and a stream copy puts packets in
# order by a decode time. Matroska stores none, so ffmpeg makes one up, and for a file that opens with a
# keyframe stored ahead of pictures shown before it (web downloads cut at such a keyframe) its made-up
# ladder overtakes the true time of an opening picture. ffmpeg then "corrects" that picture's time in what
# it writes (measured: 42 ms listed as 82, on files whose pictures are all where they belong). The listing
# needs no decode time, so each packet gets its number as one: nothing is out of order, nothing is rewritten.
# The picture time is named as well, because without it the filter sets it from the decode time.
# Pictures of the source that may be absent from the output before verification fails: a decoder may
# rightly give nothing for the last packet or two of a file that ends mid-picture, and for the pictures
# stored after an open keyframe at the very start of a cut stream (they are built on pictures that are
# not in the file, so no player shows them either).
PICTURES_ALLOWED, LEADING_ALLOWED = 2, 16
MISSING_LISTED = 20        # times of missing pictures kept in a job's details
STEPS_LISTED = 5           # places where a source's picture times step back that a reason names
SOURCE_LISTING_ORDER = "setts=pts=PTS:dts=N-1000000000000"


COPY_BELOW = 0.05   # the video is copied, not encoded, when encoding would make it less than this much smaller
COPY_CHECKS = ("video copy", "video packets", "frame times", "duration", "video codec", "resolution")


def _differences(pairs: list[tuple]) -> str:
    """Which properties of a track differ between source and output, named with both values: "marks: none in the source, default in the output"."""
    said = lambda value: "none" if value in ("", None) else str(value)
    return "; ".join(f"{name}: {said(a)} in the source, {said(b)} in the output" for name, a, b in pairs if a != b)



# A film has hundreds of thousands of video packets, and these two read a line for each inside the web
# process. Each list is grown in place. A list that is copied for every packet costs time by the square of
# the film's length: minutes for a film, during which every page waits for the interpreter.

def packet_listing(path: str) -> tuple[list[tuple[int, str]], list[float] | None]:
    """A framecrc listing as (size, checksum) of every packet in the order stored, and the times in seconds (None when one has none)."""
    packets: list[tuple[int, str]] = []
    times: list[float] | None = []
    base = 0.0
    with open(path, errors="replace") as fh:
        for line in fh:  # "stream, dts, pts, duration, size, checksum"; lines beginning "#" describe the stream
            if line.startswith("#tb"):
                num, _, den = line.split(":", 1)[1].strip().partition("/")
                base = int(num) / int(den)
            parts = [x.strip() for x in line.split(",")]
            if len(parts) < 6 or line.startswith("#"):
                continue
            packets.append((int(parts[4]), parts[5]))
            if times is not None:
                try:
                    pts = int(parts[2])
                except ValueError:
                    pts = 2 ** 63
                if abs(pts) > 2 ** 62:  # a packet without a time
                    times = None
                else:
                    times.append(pts * base)
    return packets, times


def source_listing(path: str) -> tuple[int, list[int], list[int] | None, float]:
    """A framecrc listing of the source's video as (bytes in all, each packet's size, each packet's time in the
    stream's own unit or None when one has none, that unit in seconds or 0.0 when it is not stated)."""
    total, base = 0, 0.0
    sizes: list[int] = []
    times: list[int] | None = []
    with open(path, errors="replace") as fh:
        for line in fh:  # "stream, dts, pts, duration, size, checksum"; lines beginning "#" describe the stream
            parts = line.split(",")
            if line.startswith("#tb"):  # "#tb 0: 1/1000": the unit of the times below
                try:
                    num, _, den = line.split(":", 1)[1].strip().partition("/")
                    base = int(num) / int(den)
                except (ValueError, IndexError, ZeroDivisionError):
                    base = 0.0
            if len(parts) < 6 or line.startswith("#"):
                continue
            try:
                size = int(parts[4])
            except ValueError:
                continue
            total += size
            sizes.append(size)
            if times is not None:
                try:
                    pts = int(parts[2])
                except ValueError:
                    pts = 2 ** 63
                if abs(pts) > 2 ** 62:  # a packet without a time
                    times = None
                else:
                    times.append(pts)
    return total, sizes, times, base


def frame_times(output: list[float] | None, source: list[float] | None) -> dict:
    """How far the output's picture times are from the source's, each counted from its file's first picture.

    Both lists are sorted by time first: a listing is in the order the pictures are stored, which is
    not the order they are shown in. "measured" is False, with the reason, when a listing is missing,
    a packet carries no time, or the two do not hold the same number of entries (a source whose
    packets are not one picture each; a real difference in pictures is the frame count check's to find).
    """
    if not output or not source:
        return {"measured": False, "why": "no listing of picture times was written for this encode"}
    if len(output) != len(source):
        return {"measured": False, "why": f"the listings hold {len(output)} and {len(source)} entries, so times cannot be paired"}
    a, b = sorted(output), sorted(source)
    apart = [abs((x - a[0]) - (y - b[0])) for x, y in zip(a, b)]
    worst = max(apart)
    shared = sum(1 for x, y in zip(a, a[1:]) if y - x < 1e-6) - sum(1 for x, y in zip(b, b[1:]) if y - x < 1e-6)
    found = {"measured": True, "worst_ms": round(worst * 1000, 2), "shared": max(0, shared), "frames": len(a)}
    if worst > FRAME_TIME_LIMIT:
        # How many and where, so a report tells one moved picture from a file that is off throughout. Counted
        # against the distance most pictures have, not against the first picture: when the first one is the
        # picture that moved, every other is off by as much when counted from it.
        gaps = [x - y for x, y in zip(a, b)]
        usual = sorted(gaps)[len(gaps) // 2]
        beyond = [i for i, g in enumerate(gaps) if abs(g - usual) > FRAME_TIME_LIMIT]
        if beyond:
            found.update(beyond=len(beyond), first_at=round(b[beyond[0]] - b[0], 3), last_at=round(b[beyond[-1]] - b[0], 3))
    return found


def outside_presentation(path: str, v_index: int, expect: int | None) -> list[int] | None:
    """Which of the source's video packets, by their place in the order stored, the file itself leaves out of what it presents.

    An MP4 or MOV can store pictures before or after the part its edit list presents: a clip trimmed on a
    phone keeps every picture from the keyframe before the cut, and its edit list starts the film later. The
    file's own reader marks those packets "discard", every decoder drops their pictures and no player shows
    them, so they are not pictures a conversion can lose. The packet listing of the encode holds them all
    the same. Returns None when the packets cannot be listed or are not the `expect` the listing holds,
    so a count is never corrected by a listing of something else (`expect` None: nothing to hold it against).
    """
    try:
        out = run([FFPROBE, "-v", "error", "-select_streams", str(v_index), "-show_entries", "packet=flags",
                   "-of", "csv=p=0", path], timeout=600).stdout
    except (ToolError, subprocess.TimeoutExpired, OSError):
        return None
    flags = [line for line in out.splitlines() if line.strip()]
    if expect is not None and len(flags) != expect:
        return None
    return [i for i, flag in enumerate(flags) if "D" in flag]


# A track may begin this much before the file does and be left as it is: what a sound encoder stores ahead of its
# first sample (up to 0.1 s at the sample rates seen) is no sound from before a cut. The same figure is the
# most the output's first picture may come later than the source's (the check "start").
BEFORE_START = 0.1


def stored_before_start(path: str) -> dict[int, float] | None:
    """How many seconds each stream of an MP4 or MOV stores before what the file presents, by stream number.

    A clip trimmed by copying keeps the sound from the keyframe before the cut, and its edit list starts
    every track later (see outside_presentation for the pictures). A decoder drops what the file marks
    "discard", so an encoded track begins where the file does. A copied track takes the marked packets
    along, and Matroska has no edit list: the output then begins with sound the source never plays and
    shows its first picture that much later. Only the beginning is read: a track's hidden packets are its
    first ones. Streams that store nothing before the start are left out. None when the packets cannot be listed.
    """
    try:
        out = run([FFPROBE, "-v", "error", "-read_intervals", "%+5", "-show_entries", "packet=stream_index,pts_time,flags",
                   "-of", "csv=p=0", path], timeout=300).stdout
    except (ToolError, subprocess.TimeoutExpired, OSError):
        return None
    found: dict[int, float] = {}
    for line in out.splitlines():
        parts = line.split(",")
        try:
            stream, at = int(parts[0]), float(parts[1])
        except (ValueError, IndexError):
            continue
        if at < 0 and "D" in parts[2]:
            found[stream] = max(found.get(stream, 0.0), -at)
    return found


def first_shown(path: str, v_index: int) -> float | None:
    """The time of the first picture a decoder shows, in the file's own seconds. None when that cannot be found.

    A stream's stated start is its first packet's time. A recording that begins between two keyframes
    stores packets there that no decoder can turn into pictures, so its first picture comes later than
    the stream says. Decoding stops at the first picture. The times are the file's own (-copyts): left to
    itself ffmpeg counts from the start of the streams it reads, which for a recording is the video's own.
    """
    try:
        out = run([FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-copyts", "-i", path, "-map", f"0:{v_index}", "-frames:v", "1",
                   "-vf", "scale=16:16", "-fps_mode", "passthrough", "-enc_time_base:v", "demux", "-f", "framecrc", "-"], timeout=600).stdout
    except (ToolError, subprocess.TimeoutExpired, OSError):
        return None
    base = 0.0
    for line in out.splitlines():
        if line.startswith("#tb"):
            try:
                num, _, den = line.split(":", 1)[1].strip().partition("/")
                base = int(num) / int(den)
            except (ValueError, IndexError, ZeroDivisionError):
                return None
        elif line and not line.startswith("#"):
            try:
                return int(line.split(",")[2]) * base if base > 0 else None
            except (ValueError, IndexError):
                return None
    return None


def starts_late(info: MediaInfo, out: MediaInfo) -> tuple[bool, str] | None:
    """The check "start": the output shows its first picture as soon after its beginning as the source does.

    The length of a long film can hide a second of sound carried in from before a cut (the check "duration"
    allows a thousandth of the length), and the frame times are counted from each file's first picture, so
    neither sees a whole file that begins late. Returns (passed, the row's text), or None when one of the
    two files does not state when it begins.
    """
    if info.v_start is None or out.v_start is None:
        return None
    wait = lambda m: max(0.0, m.v_start - (m.v_start if m.start is None else m.start))
    shown, was = wait(out), wait(info)
    if shown - was > BEFORE_START:
        # the source's first packets may hold nothing a decoder can show: then its first picture comes later than stated
        decoded = first_shown(info.path, info.v_index)
        if decoded is not None and info.start is not None:
            was = max(was, decoded - info.start)
    late = shown - was
    said = f"the first picture {shown:.2f}s after the file begins, {was:.2f}s in the source"
    if late > BEFORE_START:
        return False, f"{said}: {late:.2f}s late. Something stored before the source's beginning was carried into the output"
    return True, said


def backward_steps(path: str, v_index: int) -> list[float] | None:
    """Where the source's own picture times step back at a keyframe, in seconds from its first picture. None when unreadable.

    Every picture stored before a keyframe is shown before it, so a keyframe timed earlier than a picture
    stored before it is a place where the file's times run backwards: what a recording joined from two
    takes can hold. ffmpeg's decoder stops trusting a file's picture times at the first such place and
    takes the decode times from there on, which moves the pictures of a variable frame rate file. No
    conversion can keep times that run backwards. Pictures the file hides itself (`outside_presentation`)
    are left out. The packets are listed without decoding; a Matroska file is read whole for it, so this
    is asked only once a file's frame times have failed, never for every file.
    """
    try:
        out = run([FFPROBE, "-v", "error", "-select_streams", str(v_index), "-show_entries", "packet=pts_time,flags",
                   "-of", "csv=p=0", path], timeout=600).stdout
    except (ToolError, subprocess.TimeoutExpired, OSError):
        return None
    top, first, found = None, None, []
    for line in out.splitlines():
        stamp, _, flags = line.strip().partition(",")
        if "D" in flags:
            continue
        try:
            at = float(stamp)
        except ValueError:
            continue   # a packet without a time
        if "K" in flags and top is not None and at < top - 1e-6:
            found.append(at)
        top = at if top is None else max(top, at)
        first = at if first is None else min(first, at)
    return [round(at - first, 3) for at in found]


# Input option for a source in which two pictures stored next to each other carry one time: the second is moved by
# one tick of the file's own clock (a 30,000th of a second in a common phone recording), so the decoder keeps trusting
# the file's picture times. A picture that does not share its time with the one stored before it is not touched.
# Not covered: three such pictures in a row, and equal times that are not next to each other in the file.
RETIME = ["-bsf:v", "setts=pts=if(eq(PTS\\,PREV_INPTS)\\,PTS+1\\,PTS)"]


def retimable(info: MediaInfo) -> bool:
    """Whether equal picture times in this file mislead the decoder: MP4 and MOV. A Matroska file with the same times decodes as it should."""
    return bool({"mp4", "mov"} & set((info.container or "").split(",")))


def equal_times(path: str, v_index: int) -> list[float] | None:
    """Where a picture carries the very time of the picture stored before it, in seconds from the first picture. None when unreadable.

    Two pictures cannot be shown at one time, so this is a fault of the file. ffmpeg's decoder takes it as one:
    from the first such place it stops trusting the file's picture times and goes by the decode times, to the
    end of the file. In a variable frame rate MP4 those run about a picture behind, and every later picture of
    the output is moved. `backward_steps` does not see it, since no time is lower than one before it. Pictures
    the file hides itself are left out. Listed without decoding and, like `backward_steps`, only once a file's
    frame times have failed.
    """
    try:
        out = run([FFPROBE, "-v", "error", "-select_streams", str(v_index), "-show_entries", "packet=pts,pts_time,flags",
                   "-of", "csv=p=0", path], timeout=600).stdout
    except (ToolError, subprocess.TimeoutExpired, OSError):
        return None
    before, first, found = None, None, []
    for line in out.splitlines():
        parts = line.strip().split(",")
        if len(parts) < 3 or "D" in parts[2]:
            continue
        try:
            tick, at = int(parts[0]), float(parts[1])
        except ValueError:
            before = None   # a packet without a time: the next one has nothing to be compared with
            continue
        if before is not None and tick == before:
            found.append(at)
        before = tick
        first = at if first is None else min(first, at)
    return [round(at - first, 3) for at in found]


def stepped_back(steps: list[float]) -> str:
    """The reason a file whose own picture times step back is kept, with the places."""
    places = ", ".join(health.clock(at) for at in steps[:STEPS_LISTED]) + (" and more" if len(steps) > STEPS_LISTED else "")
    return (f"The source's own picture times step back at {len(steps)} place{'s' if len(steps) != 1 else ''} ({places}), as where a recording "
            "was joined. A conversion cannot keep every picture at its time in such a file, so the original is kept")


def missing_pictures(output: list[float] | None, source: list[float] | None) -> dict | None:
    """Which of the source's pictures have no picture in the output, found by their times. None without both listings.

    The frame count check holds the output against what the source DECODED to, so a picture the decoder
    never gave is missing on both sides of that check. The source's packet listing has it. Both lists are
    paired in time order, each entry at most once and within half the usual distance between pictures;
    a source entry left over is a missing picture. "leading" counts those that come before the first picture
    the output has: a stream cut at an open keyframe stores pictures there that no decoder can build.
    """
    if not output or not source:
        return None
    a, b = sorted(output), sorted(source)
    gaps = sorted(y - x for x, y in zip(b, b[1:]) if y - x > 1e-6)
    reach = max(0.001, (gaps[len(gaps) // 2] if gaps else 0.04) / 2)

    def pair(shift: float) -> list[int]:
        lost, i, j = [], 0, 0
        while i < len(b) and j < len(a):
            apart = b[i] - (a[j] - shift)
            if abs(apart) <= reach:
                i, j = i + 1, j + 1
            elif apart < 0:
                lost.append(i)
                i += 1
            else:
                j += 1   # an output picture with no source packet: the frame count check's to find
        return lost + list(range(i, len(b)))

    # The two listings come from one run and share its clock. A listing that starts at nothing of its own
    # accord is covered by pairing the first entries, or the last ones, and taking what pairs most.
    lost = min((pair(shift) for shift in (0.0, a[0] - b[0], a[-1] - b[-1])), key=len)
    gone = set(lost)
    kept_first = next((i for i in range(len(b)) if i not in gone), len(b))   # the first source picture the output has
    inside = [i for i in lost if i > kept_first]
    found = {"source": len(b), "output": len(a), "missing": len(lost), "leading": len(lost) - len(inside)}
    if inside:
        found.update(first_at=round(b[inside[0]] - b[0], 3), last_at=round(b[inside[-1]] - b[0], 3),
                     at=[round(b[i] - b[0], 3) for i in inside[:MISSING_LISTED]])
    return found


def _missing_where(found: dict) -> str:
    """Where the missing pictures are: ", at 0:00:02" or ", between 0:12:01 and 0:47:13"; nothing when that is not known."""
    if "first_at" not in found:
        return ""
    first, last = health.clock(found["first_at"]), health.clock(found["last_at"])
    return f", at {first}" if first == last else f", between {first} and {last}"


def _where(times: dict) -> str:
    """How many pictures are beyond the limit and where, when that was counted: ": 1 of 34,560, at 0:00:00"."""
    if not times.get("beyond"):
        return ""
    first, last = health.clock(times["first_at"]), health.clock(times["last_at"])
    return f": {times['beyond']:,} of {times['frames']:,}, " + (f"at {first}" if first == last else f"between {first} and {last}")


def temp_name(dest: str, job_id: int | str = "") -> str:
    """Where an output is written until it has passed verification.

    The job's number is part of the name, so two files that would get the same output name can
    never write into one temp file while both are on their way.
    """
    folder, name = os.path.split(dest)
    return os.path.join(folder, f".{name}.{job_id}.vcpart" if job_id != "" else f".{name}.vcpart")


def purge_leftovers(db) -> int:
    """Delete what an interrupted run left behind. Call at startup, before any job runs.

    A job normally removes its own work folder and unfinished output when it ends. A
    container restart or crash in the middle of a job skips that, so the next start does it:
    every work folder under the temp folder, and the unfinished output of each job that was
    running, with the audio file beside it. Returns the number of items removed.
    """
    removed = 0
    try:
        names = os.listdir(config.TEMP_DIR)
    except OSError:
        names = []
    for name in names:
        if name.startswith("job_"):
            shutil.rmtree(os.path.join(config.TEMP_DIR, name), ignore_errors=True)
            removed += 1
    settings = db.settings()
    for job in db.list_jobs(list(ACTIVE), 1000, 0):
        if job.get("kind") == "test" and not job["options"].get("test_keep"):
            continue  # test output lives in the work folder, already gone (a kept test writes beside its destination)
        try:
            temp = temp_name(Pipeline(db, job, settings, None)._destination(), job["id"])
        except Exception:
            continue
        for path in (temp, temp + ".audio"):
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
    if removed:
        log.info("Startup: removed %d leftover temp item(s) from an interrupted run", removed)
    return removed


def shown_alike(info: MediaInfo, out: MediaInfo, copied: bool) -> tuple[bool, str]:
    """Whether the output is shown turned the same way as a source that is stored turned (check "rotation").

    An encode gets the pictures already turned upright, so its file must state no turn of its own: one
    more would turn them twice. A copied video stream holds the stored pictures, so it must state the
    source's turn. The size as shown is held by the check "resolution".
    """
    turned = f"{out.rotation} degrees" if out.display_matrix else "none"
    if copied:
        ok = (out.display_matrix, out.rotation) == (info.display_matrix, info.rotation)
        return ok, f"{turned} stated, as in the source" if ok else f"{turned} stated, the source states {info.rotation} degrees"
    if out.display_matrix:
        return False, f"{turned} stated, though the pictures were already turned upright ({info.rotation} degrees in the source)"
    return True, f"none stated: the source's {info.rotation} degrees are applied to the pictures, stored {out.width}x{out.height}"


def source_facts(info: MediaInfo) -> dict:
    return {
        "codec": info.codec, "width": info.width, "height": info.height, "bit_depth": info.bit_depth, "pix_fmt": info.pix_fmt,
        "fps": round(info.fps, 3), "duration": round(info.duration, 2), "video_bitrate": info.video_bitrate,
        "hdr": info.hdr, "encoder_tag": info.video_encoder, "audio_tracks": len(info.audio), "subtitle_tracks": len(info.subtitles),
        "attachments": info.attachments, "chapters": info.chapters,
        # A picture stored turned (phone clips): width and height above are as shown.
        **({"rotation": info.rotation, "stored_width": info.stored_width, "stored_height": info.stored_height} if info.display_matrix else {}),
        # Set when the file stated a bitrate its size cannot hold, and the size was used instead.
        **({"video_bitrate_stated": info.video_bitrate_stated} if info.video_bitrate_derived else {}),
    }


class Pipeline:
    _unmeasured: tuple | list = ()   # encoder configurations a search gave up for lack of video memory; none before a search
    _retime = False   # True for the encode after equal picture times in the source misled the decoder
    _prior: tuple | list = ()   # output options that leave out sound the source stores before its beginning (see _sound_before_start)

    def __init__(self, db, job: dict, settings: dict, cancel, stages=None):
        self.db = db
        # The job manager's lines for the encoder and for verification (worker.Manager): one file encodes
        # and one is verified at a time, and a file analyzed ahead waits its turn. None when nothing limits them.
        self.stages = stages
        self._holding = ""   # "encode" or "verify" while this job has that place
        self._marked = ""
        self.job = job
        self.s = {**settings, **{k: v for k, v in job["options"].items() if k in config.DEFAULTS}}
        self.cancel = cancel
        # The CPU limit in Settings is the ceiling for every job: a job's own value (a test profile's run, a
        # watch folder) may lower it and never raise it, whatever was saved when the job was queued.
        total = len(cpu.available())
        saved = int(settings.get("cpu_limit_pct", 0) or 0)
        if cpu.threads_for(int(self.s.get("cpu_limit_pct", 0) or 0), total) > cpu.threads_for(saved, total):
            self.s["cpu_limit_pct"] = saved
        # This job's processes: the CPUs they may use under its settings, and the handle a pause stops them by (tools.Work).
        self.work = Work(cpu.limits(self.s), f"job {job['id']}")
        self._rate_mark: tuple[float, float, float] | None = None   # see _stage_progress
        # Test jobs measure and report. They never write to the library, the ledger or the savings totals.
        self.test = job.get("kind") == "test"
        self.test_full = self.test and job["options"].get("test_depth") == "full"
        # An import list: a full test whose verified output is kept in the output folder to be looked at. It is
        # encoded as a conversion would encode it (the real bitrate maximum), not in the Test bench's measuring mode.
        self.keep = self.test_full and bool(job["options"].get("test_keep"))
        # Only conversions are remembered in the record of analyzed files. Tests and health checks leave it alone.
        self.remember = job.get("kind", "convert") == "convert"
        self.detail: dict = {"test": {"depth": "full" if self.test_full else "samples"}} if self.test else {}
        self.workdir = os.path.join(config.TEMP_DIR, f"job_{job['id']}")
        self.temp_out = ""
        self._last_write = 0.0
        self._results: list[quality.SearchResult] = []   # every search of this job, for choosing a retry
        self._decoded_frames = 0                         # pictures the last full encode was given: what the source decodes to
        self._encoded_packets = 0                        # video frames in the last full encode's output, from its packet listing
        self._out_rates: dict = {}                       # average and peak bitrate of the last full encode's video
        self._extra_stats = True                         # write per-packet figures during a full encode (switched off if the tool refuses)
        self._frame_times: dict | None = None            # how far the output's picture times are from the source's (see _read_packet_stats)
        self._held_back: list[tuple] = []                # handled warnings: listed as issues only if the job does not finish
        self._audio_rows: list[dict] = []                # verification rows of the converted audio tracks
        self._audio_stats: dict[int, str] = {}           # packet listing of each converted audio track from the last full encode
        self._convert_audio: set[int] = set()            # audio tracks that cannot be copied and are packed as FLAC instead
        self._trial_state = {"method": "combined", "on_fallback": self._sampling_fell_back, "on_memory": self._wait_for_video_memory}
        self._unmeasured: list[str] = []                 # configurations given up because the video memory stayed full

    # issues and warnings ------------------------------------------------------
    def issue(self, kind: str, message: str, data: dict | None = None, severity: str = "error") -> None:
        """List the file under Issues: as an error when the job fails with this, which is every direct call here."""
        issues.record(self.db, self.job, kind, message, data, severity)

    def warn(self, kind: str, text: str, data: dict | None = None) -> None:
        """A warning shown on the job (queue row and Details).

        It also goes on the Issues list, unless the app has dealt with the matter itself
        (issues.HANDLED): those are listed only when the job does not finish, so that the count
        on the Issues page means a change to the program is needed. The owner's own choices
        (issues.JOB_ONLY) are never listed.
        """
        warnings = self.detail.setdefault("warnings", [])
        warnings[:] = [w for w in warnings if w["kind"] != kind] + [{"kind": kind, "label": issues.KINDS[kind], "text": text,
                                                                    **({"data": data} if data else {})}]
        log.warning("Job %d warning (%s): %s", self.job["id"], issues.KINDS[kind], text)
        if kind in issues.JOB_ONLY:
            return
        if kind in issues.HANDLED:
            self._held_back = [h for h in self._held_back if h[0] != kind] + [(kind, text, data)]
            return
        self.issue(kind, text, data, severity="warning")   # the job goes on

    @contextmanager
    def _step(self, name: str, **facts):
        """Time one step of the job and record the host's average load while it ran.

        Steps of different files overlap, so the load is the whole machine's; the start and end
        times say which steps ran side by side.
        """
        start, paused_before = time.time(), self.work.paused_seconds()
        entry = {"step": name, "start": round(start, 1), **facts}
        try:
            yield entry
        finally:
            end, paused = time.time(), self.work.paused_seconds() - paused_before
            # Time the job stood paused is not time the step took. The load averages still cover the
            # whole span, so a paused step says how long it was paused.
            entry.update(end=round(end, 1), seconds=round(max(0.0, end - start - paused), 1), **telemetry.average(start, end))
            if paused >= 0.05:
                entry["paused_seconds"] = round(paused, 1)
            self.detail.setdefault("timing", {}).setdefault("steps", []).append(entry)

    def _wait_for_video_memory(self, attempt: int, exc: Exception) -> bool:
        """A sample trial found the graphics card full. Wait for another file's step to end; True when the trial should run again.

        False when this file is alone on the card: then nothing will free any memory and the error stands.
        """
        wait = getattr(self.stages, "wait_for_other_work", None)
        note = self.detail.setdefault("video_memory", {"times": 0, "waited_seconds": 0.0})
        note["times"] += 1
        if wait is None:
            return False
        log.warning("Job %d: a sample trial ran out of video memory (time %d); waiting for another file's step on the card to end", self.job["id"], attempt)
        self.report(force=True, message="Video memory full: waiting for another file's encode or verification to end, then this trial runs again")
        waited = wait(self.job["id"], self.cancel)
        if waited is None:
            log.warning("Job %d: no other file's step ended that could free video memory", self.job["id"])
            return False
        note["waited_seconds"] = round(note["waited_seconds"] + waited, 1)
        if waited:
            log.info("Job %d: another file's step ended after %.0f s; the trial runs again", self.job["id"], waited)
        else:   # the only other file on the card waits for memory itself and holds none of it
            log.info("Job %d: the other file on the card is waiting for video memory too; the trial runs again at once", self.job["id"])
        return True

    def _kept_for_saving(self, text: str) -> Exception:
        """The verdict that this file cannot be made enough smaller: kept, and not tried again.

        Not given while a configuration went unmeasured because the video memory stayed full: the one that was
        not measured may be the one that saves enough. The job then fails instead, so that it can be retried.
        """
        if not self._unmeasured:
            return Skip(text)
        names = ", ".join(self._unmeasured)
        return Failed(f"Original kept: {len(self._unmeasured)} encoder configuration{'s' if len(self._unmeasured) > 1 else ''} could not be measured "
                      f"because the video memory was full ({names}), also after waiting for other files' work on the card to end. Whether a "
                      "setting saves enough is therefore not known. Retry the file; if it happens again, lower \"Files analyzed at once\" "
                      f"or take this back to Claude. Without that configuration the result would have been: {text}",
                      issue="gpu_memory", data={"configs": list(self._unmeasured)})

    def _sampling_fell_back(self, reason: str) -> None:
        self.detail["sampling_fallback"] = reason
        self.warn("sampling_fallback", "The one-process sample method was given up for this file and each sample was encoded "
                  f"and scored on its own instead: {reason}", {"reason": reason})

    def _note_moved_samples(self, samples: list) -> None:
        """Keep, and log, the samples that were cut at another place because the source stores no picture where they
        were asked (it holds one picture there), and those left out because no place nearby has pictures."""
        moved = getattr(samples, "moved", None)
        if not moved:
            return
        self.detail["samples_moved"] = sorted([*self.detail.get("samples_moved", []), *moved], key=lambda e: e["at"])
        log.info("Job %d: the source stores no picture at %d sample place(s), so they were cut at the nearest place with pictures: %s",
                 self.job["id"], len(moved), "; ".join(f"{health.clock(e['at'])} " + (f"moved to {health.clock(e['to'])}" if e["to"] is not None else "left out")
                                                       for e in moved[:30]))

    def _note_short_samples(self) -> None:
        """Keep, and log once, which samples gave fewer pictures than they have packets, and where in the file they are."""
        short = sorted((self._trial_state.get("short") or {}).values(), key=lambda e: e["at"])
        if not short or short == self.detail.get("samples_short"):
            return
        self.detail["samples_short"] = short
        log.warning("Job %d: %d sample(s) gave fewer pictures than they have packets: %s", self.job["id"], len(short),
                    "; ".join(f"at {health.clock(e['at'])} {e['scored']} of {e['packets']}" for e in short[:30]))

    # reporting ------------------------------------------------------------
    keep = False   # set per job in __init__; a pipeline is an ordinary one until then
    _frame_times: dict | None = None
    _pictures: dict | None = None   # the source's video packets against the output's pictures, from the last full encode

    @property
    def measuring(self) -> bool:
        """The Test bench's measuring mode: a bitrate maximum too high to matter. Not for a kept test, whose output is looked at."""
        return self.test and not self.keep

    def report(self, status: str | None = None, progress: float | None = None, message: str | None = None, force: bool = True):
        now = time.time()
        if not force and now - self._last_write < 1.0:
            return
        self._last_write = now
        fields: dict = {"detail": self.detail}
        if status is not None:
            fields["status"] = status
            if status != self._marked:  # one mark per stage on the dashboard timeline
                self._marked = status
                telemetry.mark(status.capitalize(), self.job["id"])
            log.info("Job %d %s: %s", self.job["id"], status, message or "")
        if progress is not None:
            fields["progress"] = round(progress, 4)
        if message is not None:
            fields["message"] = message
        self.db.update_job(self.job["id"], **fields)

    def _stage_progress(self, fraction: float, fps: float, speed: float):
        paused, now = self.work.paused_seconds(), time.monotonic()
        mark = self._rate_mark
        if mark is None or fraction < mark[2]:      # a new ffmpeg run starts its averages again
            mark = (now, paused, fraction)
        self._rate_mark = (mark[0], mark[1], fraction)
        stood = paused - mark[1]
        if stood > 0:
            # ffmpeg averages over its whole run, the time it stood paused included. Take that time out,
            # or the speed and the time left would stay wrong long after a resume.
            ran = now - mark[0]
            if ran - stood > 1:
                fps, speed = fps * ran / (ran - stood), speed * ran / (ran - stood)
        self.detail["live"] = {"fps": round(fps, 1), "speed": round(speed, 2)}
        self.report(progress=fraction, force=False)

    # entry point ------------------------------------------------------------
    def run(self) -> None:
        job_id = self.job["id"]
        log.info("Job %d started%s: %s", job_id, " (test)" if self.test else "", quote(self.job["path"]))
        try:
            os.makedirs(self.workdir, exist_ok=True)
            with working(self.work):
                self._run()
        except Skip as exc:
            if self._ended_gone():
                return
            if self.remember:
                self.db.ledger_put(self.job["path"], "kept", str(exc), __version__)
            self.db.update_job(job_id, status="skipped", message=str(exc), detail=self.detail, finished=time.time(), progress=1)
        except Cancelled:
            self.db.update_job(job_id, status="cancelled", message="Cancelled", detail=self.detail, finished=time.time())
        except (Failed, ToolError, OSError, ValueError, RuntimeError) as exc:
            if self._ended_gone():   # whatever tool said it and however: the cause is that the file is not there
                return
            text = str(exc)
            if isinstance(exc, ToolError) and exc.stderr:
                self.detail["error_output"] = exc.stderr
                log.error("Job %d tool output:\n%s", job_id, exc.stderr)
            if isinstance(exc, Failed) and exc.issue:
                self.detail["needs_program_change"] = True
                self.issue(exc.issue, text, exc.data)
            elif isinstance(exc, Stalled):
                text = f"Original kept: {text}. {issues.ADVICE}"
                self.detail["needs_program_change"] = True
                self.issue("stall", text, {"output": (exc.stderr or "").splitlines()[-5:]})
            elif isinstance(exc, ToolError):
                self.issue("tool_error", text, {"output": (exc.stderr or "").splitlines()[-15:]})
            if self.remember and getattr(exc, "remember", True):
                self.db.ledger_put(self.job["path"], "failed", text, __version__)
            self.db.update_job(job_id, status="failed", message=text, detail=self.detail, finished=time.time())
            self.db.issues_of_failed_job(job_id)   # what this job had only warned about stands with a failed job now
        finally:
            self.detail.pop("live", None)
            shutil.rmtree(self.workdir, ignore_errors=True)
            if self.temp_out and os.path.exists(self.temp_out):
                os.remove(self.temp_out)
            done = self.db.get_job(job_id) or {}
            if done.get("status") == "done":
                try:  # this file ran clean: close what earlier runs of it recorded
                    self.db.resolve_issues(self.job["path"], job_id)
                except Exception:
                    log.exception("Job %d: earlier issues could not be closed", job_id)
            elif done.get("status") != "cancelled":
                for kind, text, data in self._held_back:  # the job did not finish: what it had worked around may be why
                    self.issue(kind, text, data, severity="error" if done.get("status") == "failed" else "warning")
            try:
                if not self._gone:   # a file that went away has no outcome to learn from
                    learn.record(self.db, done, self.s)
            except Exception:  # bookkeeping must never change a job's result
                log.exception("Job %d: the outcome could not be recorded", job_id)
            if done.get("status") == "done" and done.get("kind") == "convert" and done.get("output_path"):
                # The Statistics page counts the library by what the header scan stored: this file has changed.
                catalog.refresh_file(self.db, done["output_path"], done.get("path", ""))
            telemetry.mark({"done": "Finished", "skipped": "Kept", "failed": "Failed", "cancelled": "Cancelled"}.get(done.get("status"), "Ended"), job_id)
            level = log.error if done.get("status") == "failed" and not self._gone else log.info
            level("Job %d finished, %s: %s", job_id, done.get("status", "unknown"), done.get("message", ""))

    _gone = False   # the job ended because its source was not there
    _placing = False   # the output is being put in place, which in replace mode takes the original away

    def _still_there(self) -> None:
        """Stop at once when the source is gone, before another way of reading it is tried."""
        if not os.path.exists(self.job["path"]):
            raise Gone()

    def _ended_gone(self) -> bool:
        """Whether the job ended because its source is no longer there; if so, write that as its result.

        One deleted file ends as "Source file no longer exists": not listed under Issues, not remembered. When the
        whole library folder it lay in is missing or empty (a dataset that is not mounted), nothing was deleted:
        the file goes back in line and the queue waits for the folder (worker.Manager.location_missing).
        """
        path, job_id = self.job["path"], self.job["id"]
        if self._placing or os.path.exists(path):
            return False
        self._gone, self._held_back = True, []
        self.detail.pop("error_output", None)
        root = locations.missing_root(path)
        if root and self.stages is not None:
            log.warning("Job %d: its library folder %s is missing or empty; the file goes back in line and no file starts until the folder is back",
                        job_id, quote(root))
            self.db.update_job(job_id, status="queued", progress=0, message="", detail={}, finished=None)
            self.stages.location_missing(root)
            return True
        self.db.update_job(job_id, status="failed", message=GONE, detail=self.detail, finished=time.time())
        return True

    def _run(self) -> None:
        s, path = self.s, self.job["path"]
        codec = s["codec"]
        self.report("analyzing", 0, "Reading source")
        self._still_there()
        info = probe(path)
        self.detail["source"] = source_facts(info)
        self._check_supported(info, codec)
        self._check_container(info)
        self._check_places()
        if self.keep:  # before any work: the folder may have changed since the list was imported
            problem = testprofile.folder_problem(s["output_dir"])
            if problem:
                raise Failed(problem + " The output of this test was to be kept there.")
        # After the checks above, which judge the file by its header as before: only what the encode asks for changes.
        relabelled = use_picture_colours(info)
        if relabelled:
            self.detail["colour_labels"] = {name: {"header": header, "pictures": pictures} for name, (header, pictures) in relabelled.items()}
            log.info("Job %d: the header and the pictures state different colour labels (%s); the encode asks for the pictures', so nothing is converted",
                     self.job["id"], ", ".join(f"{name}: header {header}, pictures {pictures}" for name, (header, pictures) in relabelled.items()))
        self._prior = self._sound_before_start(info)
        # decoding on the GPU is decided by its self-test alone (the switch was removed in 0.14.0)
        tested = hardware.gpu_decode()
        info.gpu_decode, info.gpu_measure = tested["available"], tested["measure"]
        info.gpu_select = tested["measure"] and tested.get("select", False)
        info.gpu_frames = tested["available"] and bool(tested.get("frames", {}).get(10 if info.bit_depth >= 10 else 8))
        if info.display_matrix:
            # A picture stored turned: only frames in memory are turned upright, so nothing stays on the GPU.
            info.gpu_frames = info.gpu_select = False
            log.info("Job %d: the picture is stored turned (%d degrees, stored %dx%d, shown %dx%d); it is decoded into memory so that "
                     "every step sees it as shown, and the output is stored upright", self.job["id"], info.rotation,
                     info.stored_width, info.stored_height, info.width, info.height)
        if odd_sized(info):
            # The encoders take even sizes only: the last column or row is left out (encoders.even_picture), in
            # memory, and the picture is decoded on the CPU so that the encode and every score see the same one.
            info.gpu_decode = info.gpu_measure = info.gpu_frames = info.gpu_select = False
            width, height = even_size(info)
            self.detail["even_picture"] = {"source": f"{info.width}x{info.height}", "output": f"{width}x{height}"}
            log.info("Job %d: the picture is %dx%d, and an encoder takes even sizes only; a conversion leaves out its last %s "
                     "(%dx%d) and the quality is scored without it too. Decoded on the CPU", self.job["id"], info.width, info.height,
                     " and ".join(part for part, odd in (("column", info.width % 2), ("row", info.height % 2)) if odd), width, height)
        if info.relabelled:
            # Ordinary video whose header calls its colours RGB (probe.mislabelled_rgb). The label is set right by a
            # filter on frames in memory (encoders.relabel), so nothing of this file is decoded on or kept on the GPU.
            info.gpu_decode = info.gpu_measure = info.gpu_frames = info.gpu_select = False
            self.detail["rgb_label"] = {"header": RGB_LABEL, "used": info.relabelled, "pix_fmt": info.pix_fmt}
            log.info("Job %d: the header calls the colours RGB (%s), but the pictures are stored as ordinary video (%s). They are read and "
                     "stored as %s, the standard for this picture size; no colour value is changed. Decoded on the CPU",
                     self.job["id"], RGB_LABEL, info.pix_fmt, info.relabelled)
        if full_range_8bit(info):
            # 8-bit video that uses the full range of values: its step to 10 bits is made the same way for the encode
            # and for every score (encoders.ten_bit), by filters on frames in memory. Decoding on the GPU stays.
            info.gpu_frames = info.gpu_select = False
            self.detail["full_range"] = {"pix_fmt": info.pix_fmt, "color_range": info.color_range}
            log.info("Job %d: 8-bit full-range video (%s); the encode and the quality scores bring it to 10 bits by the same "
                     "step, so nothing stays on the GPU between decoder and encoder", self.job["id"], info.pix_fmt)
        if tested["applicable"]:
            self.detail["decode"] = {"encode": "GPU" if info.gpu_decode else "CPU", "measure": "GPU" if info.gpu_measure else "CPU",
                                     "select_on_gpu": info.gpu_select, "encode_frames": "kept on the GPU" if info.gpu_frames else "through memory",
                                     "self_test": tested["detail"]}
        if s["source_check"] in ("quick", "thorough") and not self.test:
            self.report("analyzing", 0, "Checking the source for damage" + (" (full decode)" if s["source_check"] == "thorough" else ""))
            report = health.check(info, s["source_check"], self.cancel, self._stage_progress)
            self.detail["health"] = report
            if report["verdict"] == "damaged" and s["damaged_sources"] != "convert":
                raise Skip("Source is damaged; original kept so the damage is not encoded into a new file. " + report["summary"].split(": ", 1)[1])

        content = s.get("content_override") or "auto"   # a choice made for this job when it was queued; no app-wide setting since 0.14.0
        if content == "auto":
            result = classify.classify(info)
            content = result["content"]
            self.detail["classification"] = result
        self.detail["content"] = content
        animation = content == "animation"

        audio.measure_missing_bitrates(info)
        plan, audio_note = audio.resolve(info, s["audio_mode"], float(s["audio_offer_pct"]))
        if any(a["action"] == "opus" for a in plan) and not audiocheck.available():
            # An Opus track that cannot be measured is not written at all.
            for a in plan:
                if a["action"] == "opus":
                    a.update(action="copy", args=["copy"], saved_bytes=0, reason="copied: the audio quality metric is not available")
            audio_note = "Audio copied: the perceptual audio metric is not installed, so Opus output could not be verified"
        for pos in self._convert_audio:  # a track that cannot be copied into the output: packed as FLAC, whatever the audio mode
            plan[pos].update(action="flac", args=["flac"], fix=True, saved_bytes=0,
                             reason="cannot be copied into a Matroska file as it is: decoded and packed as FLAC")
        if audio_note:
            self.detail["audio_note"] = audio_note
        # What the plan sets out to re-encode for a saving, so the Audio line can be corrected when a check undoes it.
        self._audio_wanted = {a["position"] for a in plan if a["action"] != "copy" and not a.get("fix")}
        self._audio_size = info.size
        self._audio_hoped = 100.0 * sum(int(a.get("saved_bytes") or 0) for a in plan if a["position"] in self._audio_wanted) / max(1, info.size)
        est = audio.estimate(info)
        self.detail["audio_estimate"] = est
        self.detail["audio_offer"] = s["audio_mode"] == "copy" and est["transparent"]["saved_pct"] >= s["audio_offer_pct"]
        self._show_audio_plan(plan)
        # Converted audio is encoded and measured now, so a rejected track is known before the search
        # and the long encode rest on its saving.
        self._precheck_audio(info, plan)
        audio_saved = sum(a["saved_bytes"] for a in plan)

        self.report("sampling", 0, "Extracting samples")
        started = time.time()
        search_step = self._step("search")
        search_step.__enter__()
        samples = quality.extract_samples(
            info, self.workdir, config.SEARCH_SAMPLES.get(s["search_depth"], 6), float(s["sample_seconds"]), cancel=self.cancel,
            on_sample=lambda done, count: self.report(progress=EXTRACT_SHARE * done / count, message=f"Extracting sample {done + 1} of {count}"))
        self._note_moved_samples(samples)
        sample_bytes = sum(x.bytes for x in samples)  # the source bytes of the spans that are scored

        encoders = hardware.pick_encoders(codec, s["hardware"])
        if not s["cpu_fallback"] and len(encoders) > 1:
            encoders = [e for e in encoders if SPECS[e].vendor != "cpu"]
        if not encoders:
            raise Failed(f"no working {codec.upper()} encoder was found on this system")

        self.detail["search"] = []
        self.detail["attempts"] = []
        last_reason = "no encoder configuration reached the quality target on the samples"
        src_video_bytes = self._src_video_bytes = info.video_bitrate / 8 * info.duration
        # Largest sample output that still predicts the minimum saving for the whole file.
        # Tests measure regardless, so they search without a budget.
        budget = None
        if not self.test:
            budget = sample_bytes * (src_video_bytes + audio_saved - info.size * s["min_savings_pct"] / 100) / src_video_bytes
        self._no_saving = False
        self._ceiling: dict | None = None
        self._encoder_errors: list[tuple[str, str]] = []
        self._unmeasured = []
        self._search_runs = 0
        self._margin_missed = None
        for number, encoder in enumerate(encoders):
            start = learn.predict(self.db, info, content, encoder, s)
            if start:
                self.detail["learned_start"] = {"encoder": encoder, **start}
            if search_step is None:  # a second encoder after the first one's full encodes: a search step of its own
                search_step = self._step("search")
                search_step.__enter__()
            try:
                best = self._search(encoder, samples, info, animation, budget, start["q"] if start else None, (number, len(encoders)))
            finally:
                search_step.__exit__(None, None, None)
                search_step = None
                self._note_short_samples()
            self.detail.setdefault("timing", {})["search_seconds"] = round(time.time() - started, 1)
            if best is None:
                continue
            sample_bytes = sum(x.bytes for x in samples if not x.empty)   # a sample that was cut again has another size
            predicted_video = src_video_bytes * best.sample_bytes / sample_bytes
            predicted_total = max(0.0, info.size - src_video_bytes + predicted_video - audio_saved)
            saving = 100 * (1 - predicted_total / info.size)
            self.detail["prediction"] = {"encoder": encoder, "config": best.candidate.label, "q": whole(best.q),
                                         "predicted_size": int(predicted_total), "predicted_saving_pct": round(saving, 1),
                                         "sample_vmaf": round(best.score.mean, 2), "sample_p1": round(best.score.p1, 2)}
            chosen = next((t for t in best.trials if t.q == best.q and t.peak_mbps is not None), None)
            if chosen:  # Test bench: the bitrate this file needs at the chosen setting, measured with no limit in the way
                self.detail["bitrate_need"] = {"from": "samples", "avg_mbps": chosen.avg_mbps, "peak_mbps": chosen.peak_mbps}
            if self.test and not self.test_full:
                self.db.update_job(self.job["id"], status="done", progress=1, detail=self.detail, finished=time.time(),
                                   message=f"Test (samples): predicted {saving:.0f}% saving at q {fmt_q(best.q)}, VMAF {best.score.mean:.1f}")
                return
            # An encode that makes the video hardly smaller takes the picture through a lossy step for nothing.
            if self._copy_instead(info, plan, predicted_video):
                return
            if saving < s["min_savings_pct"] and not self.test:
                raise self._kept_for_saving(f"Predicted saving {saving:.1f}% is below the {s['min_savings_pct']:g}% threshold; original kept")
            def saving_when(grown: float) -> tuple[float, float]:
                """Predicted size and saving when the video comes out `grown` times the first prediction."""
                total = max(0.0, info.size - src_video_bytes + predicted_video * grown - audio_saved)
                return total, 100 * (1 - total / info.size)

            try:
                checked = self._extra_samples(info, best, saving_when)
            except Skip:
                # Every setting that could pass saves too little. Where the audio alone saves enough, that is the output.
                if self._copy_instead(info, plan, None):
                    return
                raise
            self._note_short_samples()
            if checked is None:
                last_reason = (f"{SPECS[encoder].label} did not reach the quality target on {EXTRA_SAMPLES} further samples, "
                               "so the long encode was not started")
                continue
            if checked.q != best.q:
                # The setting was lowered: the output grows by what the further samples grew.
                grown = checked.sample_bytes / max(1, best.sample_bytes)
                predicted_total, saving = saving_when(grown)
                self.detail["prediction"].update(q=whole(checked.q), predicted_size=int(predicted_total), predicted_saving_pct=round(saving, 1))
                if self._copy_instead(info, plan, predicted_video * grown):   # the same question, with the larger video
                    return
                if saving < s["min_savings_pct"] and not self.test:
                    raise self._kept_for_saving(f"More samples showed that q {fmt_q(best.q)} would miss the quality target. The setting that meets it "
                               f"(q {fmt_q(checked.q)}) is predicted to save {saving:.1f}%, below the {s['min_savings_pct']:g}% threshold; original kept")
                best = checked
            outcome = self._encode_and_verify(info, best, plan)
            if outcome is True:
                return
            last_reason = outcome
        if self._no_saving and last_reason.startswith("no encoder configuration"):
            if self._copy_instead(info, plan, None):   # no setting makes the video small enough: the audio alone may still save enough
                return
            raise self._kept_for_saving(f"No setting that meets the quality target would save {s['min_savings_pct']:g}% or more; original kept")
        if self._unmeasured and last_reason.startswith("no encoder configuration"):
            # No configuration passed, and at least one was never measured for lack of video memory: not a verdict on the file.
            raise self._kept_for_saving(last_reason)
        if self._ceiling and last_reason.startswith("no encoder configuration"):
            c = self._ceiling
            raise Failed(f"Original kept: the encoder reached a bitrate ceiling before the samples met the quality target. From q {fmt_q(c['q_above'])} "
                         f"to q {fmt_q(c['q'])} the output stayed at about {c['mbps']:g} Mb/s although more quality was asked for "
                         f"(stated maximum {c['limit_mbps']} Mb/s), so the search was ended early. {issues.ADVICE}", issue="ceiling", data=c)
        if self._encoder_errors and self._search_runs == len(self._encoder_errors) and last_reason.startswith("no encoder configuration"):
            label, output = self._encoder_errors[-1]
            self.detail["error_output"] = output
            line = (output.strip().splitlines() or ["no output"])[-1][:300]
            raise Failed(f"Original kept: the encoder failed on every configuration, so nothing could be measured. This is an encoder error, "
                         f"not a quality result. Last message: {line}. {issues.ADVICE}", issue="encoder_error",
                         data={"config": label, "output": output.splitlines()[-15:]})
        if "full file" in last_reason:
            self.issue("full_file_miss", f"Original kept: {last_reason}", {"attempts": self.detail.get("attempts", [])[-(int(s["max_attempts"]) + int(self._retime)):]})
        raise Failed(f"Original kept: {last_reason}")

    def _wait_note(self, what: str, attempt: int = 1):
        """Tell the queue that this job is standing in line, and for what.

        The job keeps the status and progress of the step it finished last (a file whose first encode
        missed the quality target stands in the encoder's line as "verifying, 100%"), so every list
        must go by `detail.waiting` first: `api.summary` carries it for that reason.
        """
        def waiting(reason: str) -> None:
            self.detail["waiting"] = what
            self.detail.pop("waiting_attempt", None)
            if what == "encode" and attempt > 1:
                self.detail["waiting_attempt"] = attempt
            self.detail.pop("live", None)
            if what != "encode":
                said = "Encoded, waiting to be verified"
            elif attempt > 1:
                said = f"Waiting to encode again (attempt {attempt}, after a quality miss)"
            else:
                said = "Waiting to encode"
            self.report(message=f"{said}: {reason}")
        return waiting

    def _stop_waiting(self) -> None:
        self.detail.pop("waiting", None)
        self.detail.pop("waiting_attempt", None)

    def _take_encode_place(self, attempt: int = 1) -> None:
        """Wait for the encoder. A file that failed verification goes to the head of the line for its next attempt."""
        if self.stages is None or self._holding == "encode":
            return
        self._leave_verify()
        waited = self.stages.enter_encode(self.job["id"], self.cancel, self._wait_note("encode", attempt), space=self._space_short,
                                          front=attempt > 1)
        self._holding = "encode"
        self._stop_waiting()
        if waited >= 1:
            timing = self.detail.setdefault("timing", {})
            timing["wait_seconds"] = round(timing.get("wait_seconds", 0) + waited, 1)

    def _take_verify_place(self) -> None:
        """Give up the encoder and wait for verification: the next file encodes meanwhile."""
        if self.stages is None or self._holding != "encode":
            return
        self.stages.leave_encode(self.job["id"])
        self._holding = ""
        waited = self.stages.enter_verify(self.job["id"], self.cancel, self._wait_note("verify"))
        self._holding = "verify"
        self._stop_waiting()
        if waited >= 1:
            timing = self.detail.setdefault("timing", {})
            timing["verify_wait_seconds"] = round(timing.get("verify_wait_seconds", 0) + waited, 1)

    def _leave_verify(self) -> None:
        if self.stages is not None and self._holding == "verify":
            self.stages.leave_verify(self.job["id"])
            self._holding = ""

    def _space_short(self) -> str:
        """"" when the output folder has room for this file's output, otherwise what is missing.

        Asked before an encode starts. Up to seven outputs can exist at once (one encoding, five
        waiting, one being verified), so an encode waits while the folder is short of space and
        other outputs are still to be verified and moved into place.
        """
        need = int((self.detail.get("prediction") or {}).get("predicted_size") or 0)
        if need <= 0:
            return ""
        folder = os.path.dirname(self._destination())
        while folder and not os.path.isdir(folder):
            folder = os.path.dirname(folder)
        try:
            free = shutil.disk_usage(folder or "/").free
        except OSError:
            return ""
        wanted = int(need * SPACE_FACTOR) + SPACE_RESERVE
        if free >= wanted:
            return ""
        return (f"the output folder has {free / 1e9:.1f} GB free and this file needs about {wanted / 1e9:.1f} GB; "
                "encoding goes on when the files waiting to be verified are done")

    # stages -----------------------------------------------------------------
    def _check_supported(self, info: MediaInfo, codec: str) -> None:
        check_supported(info, {**self.s, "codec": codec}, self.test)

    def _copy_test(self, info: MediaInfo, maps: list[str], subtitles: list[dict]) -> str:
        """Copy two seconds of the mapped streams into a scratch Matroska file. Returns "" or why it failed."""
        cmd = ["-t", "2", "-i", info.path, *maps, "-ignore_unknown", "-c", "copy"]
        for pos, sub in enumerate(subtitles):
            if sub["codec"] == "mov_text":
                cmd += [f"-c:s:{pos}", "srt"]
        scratch = os.path.join(self.workdir, "container_check.mkv")
        cmd += ["-max_muxing_queue_size", "4096", "-f", "matroska", scratch]
        try:
            run_ffmpeg(cmd, cancel=self.cancel)
            return ""
        except Stalled:
            raise
        except ToolError as exc:
            # The reason is usually on the line before the last ("No wav codec tag found for codec ..."),
            # so the last two are shown, without ffmpeg's "[muxer @ address]" prefixes.
            lines = [re.sub(r"^\[[^\]]*\]\s*", "", ln.strip()) for ln in (exc.stderr or "").strip().splitlines() if ln.strip()] or [str(exc)]
            self.detail["error_output"] = exc.stderr
            return "; ".join(dict.fromkeys(lines[-2:]))[:300]
        finally:
            if os.path.exists(scratch):
                os.remove(scratch)

    def _check_container(self, info: MediaInfo) -> None:
        """Deal, before any measuring, with tracks that cannot be written to a Matroska file as they are.

        Two seconds of every audio, subtitle and attachment stream are copied into a scratch file,
        the way the conversion will copy them. When that fails, each track is tried on its own so
        the one in the way can be named. What happens then is the owner's setting:

          skip     the file is left alone (the default), with the track named
          convert  an audio track is decoded and packed as FLAC, which is measured like any
                   converted track; other kinds of track cannot be converted, so the file is skipped
          drop     the track is left out of the output

        Nothing is ever left out unless "drop" was chosen.
        """
        if not (info.audio or info.subtitles or info.attachments):
            return
        reason = self._copy_test(info, ["-map", "0:a?", "-map", "0:s?", "-map", "0:t?"], info.subtitles)
        if not reason:
            return
        tracks = [("audio", pos, f"0:{a.index}", f"audio track {pos + 1} ({a.codec.upper()}{', ' + a.language if a.language else ''})")
                  for pos, a in enumerate(info.audio)]
        tracks += [("subtitle", pos, f"0:{sub['index']}", f"subtitle track {pos + 1} ({sub['codec']}{', ' + sub['language'] if sub.get('language') else ''})")
                   for pos, sub in enumerate(info.subtitles)]
        tracks += [("attachment", pos, f"0:t:{pos}", f"attachment {pos + 1}") for pos in range(info.attachments)]
        blocked = []
        for kind, pos, spec, name in tracks:
            why = self._copy_test(info, ["-map", spec], [info.subtitles[pos]] if kind == "subtitle" else [])
            if why:
                blocked.append({"kind": kind, "position": pos, "stream": spec, "name": name, "reason": why})
        self.detail.pop("error_output", None)
        if not blocked:
            raise Skip(f"An audio, subtitle or attachment track of this file cannot be written to a Matroska file as it is ({reason}), "
                       "and no single track could be named as the cause; original kept")
        self.detail["blocked_tracks"] = [{k: b[k] for k in ("kind", "name", "reason")} for b in blocked]
        named = "; ".join(f"{b['name']}: {b['reason']}" for b in blocked)
        log.info("Job %d: tracks a Matroska file cannot hold: %s", self.job["id"], named)
        mode = self.s.get("unsupported_tracks", "skip")
        if mode == "skip":
            raise Skip(f"Cannot be written to a Matroska file as it is: {named}. Original kept. "
                       "Settings has a choice to convert such audio tracks or to leave such tracks out")
        if mode == "convert":
            other = [b for b in blocked if b["kind"] != "audio"]
            if other:
                raise Skip(f"Cannot be written to a Matroska file as it is: {named}. Only audio tracks can be converted, so "
                           f"{', '.join(b['name'] for b in other)} can only be left out (a choice in Settings). Original kept")
            self._convert_audio = {b["position"] for b in blocked}
            self.detail["converted_tracks"] = [b["name"] for b in blocked]
            self.warn("track_converted", f"Cannot be copied into a Matroska file and will be decoded and packed as FLAC instead: {named}")
            left = ["-map", "0:a?", "-map", "0:s?", "-map", "0:t?", *[x for b in blocked for x in ("-map", "-" + b["stream"])]]
        else:
            # Left out on the owner's choice. From here on the file is treated as if it never had these tracks.
            info.excluded = [b["stream"] for b in blocked]
            gone = {(b["kind"], b["position"]) for b in blocked}
            info.audio = [a for pos, a in enumerate(info.audio) if ("audio", pos) not in gone]
            info.subtitles = [x for pos, x in enumerate(info.subtitles) if ("subtitle", pos) not in gone]
            info.attachments -= sum(1 for b in blocked if b["kind"] == "attachment")
            self.detail["dropped_tracks"] = [b["name"] for b in blocked]
            self.detail["source"].update(audio_tracks=len(info.audio), subtitle_tracks=len(info.subtitles), attachments=info.attachments)
            self.warn("track_dropped", f"Left out of the output because a Matroska file cannot hold it (your setting): {named}")
            left = ["-map", "0:a?", "-map", "0:s?", "-map", "0:t?", *[x for spec in info.excluded for x in ("-map", "-" + spec)]]
        copied = len(info.audio) - len(self._convert_audio) + len(info.subtitles) + info.attachments
        if copied > 0:
            still = self._copy_test(info, left, info.subtitles)
            if still:
                raise Skip(f"The remaining tracks still cannot be written to a Matroska file together ({still}); original kept")
        self.detail.pop("error_output", None)

    # audio --------------------------------------------------------------------
    def _show_audio_plan(self, plan: list[dict]) -> None:
        self.detail["audio_plan"] = [{k: a.get(k) for k in ("position", "codec", "title", "action", "reason", "saved_bytes", "check")}
                                     for a in plan]
        # The Audio line says what was done. It was written when the plan was made; a track that a check
        # turned back to a copy since then must not stay in it as re-encoded with its saving.
        wanted = getattr(self, "_audio_wanted", None)
        if not wanted:
            return
        done = [a for a in plan if a["position"] in wanted and a["action"] != "copy"]
        if len(done) == len(wanted):
            return
        n, size = len(wanted), max(1, getattr(self, "_audio_size", 0))
        lead = "Automatic: " if str(self.detail.get("audio_note", "")).startswith("Automatic") else ""
        if not done:
            which = "it was" if n == 1 else "both were" if n == 2 else f"all {n} were"
            self.detail["audio_note"] = (f"{lead}{n} lossless track{'' if n == 1 else 's'} {'was' if n == 1 else 'were'} to be re-encoded "
                                         f"(about {self._audio_hoped:.1f}% of the file), but {which} turned down by the audio check. "
                                         f"The original track{'' if n == 1 else 's'} {'was' if n == 1 else 'were'} kept and nothing was saved on audio.")
        else:
            pct = 100.0 * sum(int(a.get("saved_bytes") or 0) for a in done) / size
            left = n - len(done)
            self.detail["audio_note"] = (f"{lead}{len(done)} of {n} lossless tracks re-encoded, saving about {pct:.1f}% of the file. "
                                         f"{left} {'was' if left == 1 else 'were'} turned down by the audio check and kept the original track.")

    @staticmethod
    def _audio_label(act: dict) -> str:
        return "FLAC" if act["action"] == "flac" else "Opus"

    def _reject_audio(self, info: MediaInfo, act: dict, detail: str) -> None:
        """A converted track that did not pass is not written: the original track is copied instead."""
        label, pos = self._audio_label(act), act["position"]
        if act.get("fix"):
            raise Skip(f"Audio track {pos + 1} cannot be copied into a Matroska file, and its FLAC version did not pass the check "
                       f"({detail}); original kept")
        self._audio_rows.append({"name": f"audio track {pos + 1} {label}", "ok": True, "detail": f"rejected ({detail}); original track kept"})
        act.update(action="copy", args=["copy"], saved_bytes=0, reason=f"{label} rejected: {detail}")
        act.pop("packets", None)

    def _precheck_audio(self, info: MediaInfo, plan: list[dict]) -> None:
        """Encode each track that is to be converted on its own and measure it, before the search and the encode.

        A rejected track goes back to "copy" here, so the predicted saving no longer counts on it and
        no long encode is spent on a plan that will be undone. An accepted track's real size replaces
        the estimate. The track is encoded again inside the full encode with the same settings; the
        size and time of every packet are listed both times, and after the encode the two lists must
        be identical (see _confirm_audio). The plan is changed in place.
        """
        self._audio_rows = []
        changed = [a for a in plan if a["action"] != "copy"]
        if not changed:
            return
        with self._step("audio_check", tracks=len(changed), when="before the encode"):
            for number, act in enumerate(changed):
                pos, label = act["position"], self._audio_label(act)
                stream = info.audio[pos]
                self.report("analyzing", number / len(changed), f"Checking the {label} version of audio track {pos + 1} before anything is encoded")
                alone = os.path.join(self.workdir, f"audio_{pos}.mka")
                listing = alone + ".packets"

                def command(stats: bool) -> list[str]:
                    cmd = ["-i", info.path, "-map", f"0:{stream.index}", "-vn", "-sn", "-dn", *audio.ffmpeg_args([{**act, "position": 0}])]
                    if stats:
                        cmd += ["-stats_mux_pre:a:0", listing, "-stats_mux_pre_fmt:a:0", "{pts} {size}"]
                    return cmd + ["-default_mode", "passthrough", "-f", "matroska", alone]

                progress = lambda fraction, fps, speed: self.report(progress=(number + 0.6 * fraction) / len(changed), force=False)
                try:
                    try:
                        if not self._extra_stats:
                            raise ToolError("packet figures are switched off")
                        run_ffmpeg(command(True), duration=info.duration, on_progress=progress, cancel=self.cancel)
                    except Stalled:
                        raise
                    except ToolError:
                        run_ffmpeg(command(False), duration=info.duration, on_progress=progress, cancel=self.cancel)
                    # The comparison reads both versions to the end: the second part of this track's share of the bar.
                    self.detail.pop("live", None)   # the encode's last speed is not the comparison's
                    self.report("analyzing", (number + 0.6) / len(changed),
                                f"Comparing the {label} version of audio track {pos + 1} with the original")
                    result = audiocheck.check(act["action"], info.path, alone, pos, stream.channels, info.duration,
                                              source_stream=f"0:{stream.index}", output_stream="0:a:0", decoded_lossy=bool(act.get("fix")),
                                              on_progress=lambda part: self.report(progress=(number + 0.6 + 0.4 * part) / len(changed), force=False))
                    size = os.path.getsize(alone)
                    packets = self._digest(listing)
                except Stalled:
                    raise
                except ToolError as exc:
                    result = {"ok": False, "detail": "could not be encoded (" + ((exc.stderr or str(exc)).strip().splitlines() or [str(exc)])[-1][:200] + ")"}
                    size, packets = 0, ""
                finally:
                    for path in (alone, listing):
                        if os.path.exists(path):
                            os.remove(path)
                act["check"] = {k: v for k, v in result.items() if k != "ok"}
                self._log_audio_check(pos, label, result)
                if not result["ok"]:
                    self._reject_audio(info, act, result["detail"])
                    continue
                known = int(act.get("source_bytes") or 0)
                if known and not act.get("fix") and size >= known:
                    act["check"]["detail"] = f"passed, but at {size / 1e6:.1f} MB it is no smaller than the track itself"
                    self._audio_rows.append({"name": f"audio track {pos + 1} {label}", "ok": True,
                                             "detail": f"not used: the {label} version is no smaller than the track; original track kept"})
                    act.update(action="copy", args=["copy"], saved_bytes=0, reason=f"copied: the {label} version would not be smaller")
                    continue
                if known:
                    act["saved_bytes"] = known - size if act.get("fix") else max(0, known - size)
                act["packets"] = packets          # "" when the listing could not be written: measured again after the encode
                act["checked"] = result["detail"]
        self._show_audio_plan(plan)

    @staticmethod
    def _digest(path: str) -> str:
        """A fingerprint of a packet listing: the number of packets and a hash of their sizes and times. "" when there is none."""
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            return ""
        lines = data.count(b"\n")
        return f"{lines}:{hashlib.sha256(data).hexdigest()}" if lines else ""

    def _confirm_audio(self, info: MediaInfo, plan: list[dict]) -> float:
        """After a full encode: make sure each converted track in the output is the one measured beforehand.

        The same encoder with the same settings produces the same packets, so the listing written
        during the full encode must equal the one from the check, packet for packet, sizes and
        times. A track whose listing differs, or has none, is measured on the output as before
        (and the original put back if it fails). Returns the seconds this took.
        """
        began = time.time()
        self._audio_rows = [r for r in self._audio_rows if "kept" in r["detail"]]
        again, late = [], []
        for act in [a for a in plan if a["action"] != "copy"]:
            pos, label = act["position"], self._audio_label(act)
            seen = self._digest(self._audio_stats.get(pos, ""))
            if act.get("packets") and seen == act["packets"]:
                moved = self._audio_start_moved(info, act)
                if moved:
                    self._reject_audio(info, act, moved)
                    late.append(act)
                    continue
                count = int(seen.split(":", 1)[0])
                self._audio_rows.append({"name": f"audio track {pos + 1} {label}", "ok": True,
                                         "detail": f"{act.get('checked', 'passed')}; measured before the encode, and the track in the output "
                                                   f"is the same {count:,} packets"})
            else:
                again.append(act)
        for path in self._audio_stats.values():
            if os.path.exists(path):
                os.remove(path)
        if late:
            self._show_audio_plan(plan)
            self._restore_audio(info, {a["position"] for a in late}, len(plan))
        if again:
            with self._step("audio_check", tracks=len(again), when="after the encode"):
                self._check_audio(info, plan, again)
        return time.time() - began

    def _log_audio_check(self, pos: int, label: str, result: dict) -> None:
        """Every reading of an audio check goes to the log, so an export can explain a track that was turned down."""
        if "offsets_ms" in result:
            log.info("Job %d: audio track %d %s check %s: %s. Sound by sample count %s ms; time labels %s ms (start difference of %s ms taken out)",
                     self.job["id"], pos + 1, label, "passed" if result["ok"] else "FAILED", result["detail"],
                     result["offsets_ms"], result["labels_ms"], result["label_shift_ms"])
        else:
            log.info("Job %d: audio track %d %s check %s: %s", self.job["id"], pos + 1, label, "passed" if result["ok"] else "FAILED", result["detail"])

    def _audio_start_moved(self, info: MediaInfo, act: dict) -> str:
        """Where a converted track starts in the finished file, against where it started in the source. "" when it is in place.

        The check before the encode compares the sound of a track encoded alone. Only the finished file can say
        whether the track still starts where it did against the picture.
        """
        pos = act["position"]
        ms = audiocheck.start_moved(info.path, f"0:{info.audio[pos].index}", self.temp_out, f"0:a:{pos}")
        if ms is None:
            return ""
        if isinstance(act.get("check"), dict):
            act["check"]["start_ms"] = round(ms, 2)
        if abs(ms) > audiocheck.START_MAX_MS:
            return f"the track starts {abs(ms):.1f} ms {'later' if ms > 0 else 'earlier'} in the finished file, more than {audiocheck.START_MAX_MS:g} ms"
        return ""

    def _search(self, encoder: str, samples: list[quality.Sample], info: MediaInfo, animation: bool, budget: float | None = None,
                hint: int | None = None, place: tuple[int, int] = (0, 1)):
        s = self.s
        target, floor = s["vmaf_target"] + s["sample_margin"], s["vmaf_floor"]
        cands = candidates(encoder, s["search_depth"], animation, s.get("nvenc_preset", ""))
        label = SPECS[encoder].label
        tested = hardware.half_steps(encoder)   # decided by a test at start-up, per encoder
        fine = tested["usable"]
        self.detail["quality_step"] = {"encoder": encoder, "step": 0.5 if fine else 1, "test": tested["detail"]}
        log.info("Job %d: quality steps of %s with %s (%s)", self.job["id"], "0.5" if fine else "1", label, tested["detail"])
        limit = rate_limit(info, self.measuring) if SPECS[encoder].vendor == "nvidia" else None
        if limit:
            self.detail["rate_limit"] = limit
        span = sum(x.frames for x in samples) / max(1.0, info.fps or 24.0)  # seconds of video in one trial
        position = {"config": 0, "trials": 0}   # where the search is: configuration index, trials finished in it

        def progress(within: float = 0.0) -> float:
            """Share of the sampling stage that is done: encoders, then configurations, then trials inside one."""
            inside = 1 - TRIAL_DECAY ** (position["trials"] + max(0.0, min(1.0, within)))
            searched = (place[0] + (position["config"] + inside) / len(cands)) / place[1]
            return EXTRACT_SHARE + (1 - EXTRACT_SHARE) * min(0.995, searched)

        def where(cand: Candidate) -> str:
            return f"{label}, configuration {position['config'] + 1} of {len(cands)} ({cand.label})"

        def on_trial(cand: Candidate, trial):
            position["trials"] += 1
            self.report(progress=progress(), message=f"{where(cand)}: q {fmt_q(trial.q)} scored VMAF {trial.score.mean:.1f}, "
                                                     f"1% low {trial.score.p1:.1f}, {'passed' if trial.passed else 'missed'}")

        def on_step(cand: Candidate, q: float, done: int, count: int):
            within = done / count if count else 0.0
            self.report(progress=progress(within), force=done == 0,
                        message=f"{where(cand)}: trial {position['trials'] + 1} at q {fmt_q(q)}, {within:.0%} encoded and scored")

        best = first = None
        found: list[quality.SearchResult] = []
        for index, cand in enumerate(cands):
            position.update(config=index, trials=0)
            self.report(progress=progress(), message=f"{where(cand)}: starting")
            self._search_runs += 1
            try:
                common = dict(on_trial=on_trial, on_step=on_step, cancel=self.cancel, max_bytes=budget, half_steps=fine,
                              state=self._trial_state, measuring=self.measuring)
                if first is None:
                    result = quality.search(samples, cand, info, self.workdir, target, floor, hint=hint, **common)
                else:  # later candidates only need the neighbourhood of the first answer
                    near = math.floor(first.q)
                    result = quality.search(samples, cand, info, self.workdir, target, floor, q_lo=near - 3, q_hi=near + 4, hint=near, **common)
            except Stalled:
                raise
            except ToolError as exc:
                output = exc.stderr or str(exc)
                self._encoder_errors.append((cand.label, output))
                if out_of_video_memory(exc):
                    self._unmeasured.append(cand.label)
                log.error("Job %d: %s failed with %s:\n%s", self.job["id"], cand.label, label, output)
                self.detail["search"].append({"encoder": encoder, "config": cand.label, "error": output.splitlines()[-15:]})
                continue
            self._results.append(result)
            found.append(result)
            self.detail["search"].append(result.to_dict())
            timing = self.detail.setdefault("timing", {})  # where the search time goes: the encoder or the measurement
            timing["search_encode_seconds"] = round(timing.get("search_encode_seconds", 0) + result.encode_seconds, 1)
            timing["search_measure_seconds"] = round(timing.get("search_measure_seconds", 0) + result.score_seconds, 1)
            timing["sample_method"] = result.method
            if result.no_saving:
                self._no_saving = True
            if result.reached:
                first = first or result
                if best is None or result.sample_bytes < best.sample_bytes:
                    best = result
            if result.ceiling:
                # Asking for more quality stopped producing more bits. Other configurations meet the same
                # limit, so the search ends here with whatever has passed so far.
                last = result.trials[-1]
                above = min((t for t in result.trials[:-1] if t.q > last.q), key=lambda t: t.q)
                self._ceiling = {"encoder": encoder, "config": cand.label, "q": whole(last.q), "q_above": whole(above.q),
                                 "mbps": round(last.bytes * 8 / span / 1e6, 1) if span else 0,
                                 "limit_mbps": (limit or {}).get("max_mbps", 0), "vmaf": round(last.score.mean, 2), "p1": round(last.score.p1, 2)}
                self.detail["ceiling"] = self._ceiling
                log.warning("Job %d: bitrate ceiling with %s, %s: %s", self.job["id"], label, cand.label, self._ceiling)
                if best is not None:  # the job goes on with a setting that passed, but the ceiling is still worth knowing about
                    self.warn("ceiling", f"The encoder reached a bitrate ceiling during the search (about {self._ceiling['mbps']:g} Mb/s at "
                              f"q {fmt_q(last.q)}); the search was ended early and a setting that had passed was used.", self._ceiling)
                break
        if best is None:
            best = self._without_margin(encoder, found, budget)
        return best

    def _without_margin(self, encoder: str, found: list, budget: float | None):
        """When no setting met the target plus the sample margin: the smallest one that met the target itself.

        The margin is there because samples do not predict the whole file exactly. A file whose
        samples reach the target but not the margin used to be given up; now it is encoded and the
        whole-file check decides (one test of the 0.6.0 run: samples at 96.1 to 96.2 against a
        target of 96, kept as the original for the sake of 0.3). The floor on the 1% low has no
        margin and must still hold.
        """
        s = self.s
        target, floor, margin = float(s["vmaf_target"]), float(s["vmaf_floor"]), float(s["sample_margin"])
        if margin <= 0:
            return None
        options = [(t.bytes, r, t) for r in found for t in r.trials
                   if t.bytes > 0 and t.score.passes(target, floor) and (budget is None or t.bytes <= budget)]
        if not options:
            return None
        _, result, trial = min(options, key=lambda o: o[0])
        self._margin_missed = {"encoder": encoder, "config": result.candidate.label, "q": whole(trial.q),
                               "sample_vmaf": round(trial.score.mean, 2), "sample_p1": round(trial.score.p1, 2), "margin": margin}
        self.detail["margin_missed"] = self._margin_missed
        log.info("Job %d: no setting reached the target plus the %.2g sample margin; q %s reached the target itself (VMAF %.2f, 1%% low %.2f), "
                 "so the whole file decides", self.job["id"], margin, fmt_q(trial.q), trial.score.mean, trial.score.p1)
        return replace(result, q=trial.q, score=trial.score, sample_bytes=trial.bytes)

    def _temp_path(self, dest: str) -> str:
        folders.make(os.path.dirname(dest), os.path.dirname(self.job["path"]))
        return temp_name(dest, self.job["id"])

    def _destination(self) -> str:
        src = self.job["path"]
        stem = os.path.splitext(os.path.basename(src))[0] + ".mkv"
        if self.keep:  # a folder of its own in the output folder, with the library's folders below it. Never the source's folder
            root = self.job["root"]
            rel_dir = os.path.relpath(os.path.dirname(src), root) if root and src.startswith(root.rstrip("/") + "/") else ""
            options = self.job["options"]
            return os.path.normpath(os.path.join(testprofile.kept_folder(self.s["output_dir"], options.get("test_profile", ""),
                                                                         options.get("test_run", "")), rel_dir, stem))
        if self.test:  # scratch space only; removed when the test ends
            return os.path.join(self.workdir, "output", stem)
        if self.s["output_mode"] == "replace":
            return os.path.join(os.path.dirname(src), stem)
        # Below the output folder as below the media folder, not as below the folder that was queued:
        # two seasons queued one by one must not write "Episode 01.mkv" into the same place.
        return os.path.normpath(os.path.join(self.s["output_dir"], os.path.dirname(self._below(src)), stem))

    def _below(self, src: str) -> str:
        """The source's path below its media folder; below the queued folder for a file outside every media folder."""
        root = self.job["root"]
        return folders.below_media(src) or (os.path.relpath(src, root) if root and src.startswith(root.rstrip("/") + "/")
                                            else os.path.basename(src))

    def _check_places(self) -> None:
        """Before any work, and again before the file is moved: the places this job writes to are usable and free.

        The output is always named after the source with ".mkv". A different file of that name is
        never overwritten: the job fails, the original stays, and the file is listed on the Issues
        page, because only the owner can say which of the two should keep the name.
        """
        if self.test:
            return
        s, src, dest = self.s, self.job["path"], self._destination()
        if s["output_mode"] == "replace":
            if s["backup_dir"]:
                problem = folders.problem(s["backup_dir"], "backup folder")
                if problem:
                    raise Failed(f"{problem} The original was not replaced, because it could not be backed up first. "
                                 "Correct the folder in Settings, then queue the file again.", remember=False)
        else:
            problem = folders.problem(s["output_dir"], "output folder", create=True)
            if problem:
                raise Failed(f"{problem} Nothing was written. Correct the folder in Settings, then queue the file again.", remember=False)
        taken = ""
        if os.path.lexists(dest) and not (os.path.exists(src) and os.path.samefile(dest, src)):
            earlier = self.db.ledger_row(src) if s["output_mode"] != "replace" else None
            if not (earlier and earlier["reason"] == f"output at {dest}"):  # its own earlier output may be written again
                taken = "another file with that name is already there"
        if not taken:
            folder, stem = os.path.dirname(src), os.path.splitext(os.path.basename(src))[0]
            for other in self.db.earlier_twins(self.job["id"], folder, stem):  # the earlier job keeps the name
                if Pipeline(self.db, other, s, None)._destination() == dest:
                    taken = f"another file in work now gets the same name ({os.path.basename(other['path'])})"
                    break
        if taken:
            name = os.path.basename(dest)
            text = (f'The output of this file would be named "{name}", and {taken}. Nothing was overwritten and the original is '
                    "untouched. Rename one of the two files, then queue this one again (tick \"Include files that were already "
                    "analyzed\" if it kept its name).")
            self.issue("name_conflict", text, {"output_name": name})
            raise Failed(text)

    def _encode_and_verify(self, info: MediaInfo, best, plan: list[dict]):
        """Full encodes until one verifies. Returns True, or the reason the encoder failed.

        Each attempt waits for the encoder, encodes, gives the encoder up and waits to be verified,
        so the next file encodes while this one is checked. A file that misses goes to the head of
        the encoder's line for its next attempt.
        """
        s, cand = self.s, best.candidate
        dest = self._destination()
        self.temp_out = self._temp_path(dest)
        log.info("Job %d writing to %s", self.job["id"], quote(dest))
        q = best.q
        tried: set[tuple[str, float]] = set()
        planned = None   # the size the retry in work was sized with
        # "Attempts per file" are tries at the quality target. The one encode that repeats a setting to put right the
        # source's own picture times (`_retime`) is not such a try, so it raises the number of encodes allowed by one.
        allowed = int(s["max_attempts"])
        for attempt in itertools.count(1):
            if attempt > allowed:
                break
            spec = cand.spec
            tried.add((cand.label, float(q)))
            self.detail.pop("encoded", None)   # the size of an attempt that missed says nothing about the one starting now
            self._take_encode_place(attempt)
            self.report("encoding", 0, f"Encoding with {spec.label}, {cand.label}, q {fmt_q(q)} (attempt {attempt})")
            with self._step("encode", attempt=attempt) as encoded:
                self._encode_full(info, cand, q, plan)
            took_audio = self._confirm_audio(info, plan)
            low = self._real_saving(info, attempt, planned)
            self.report("encoding", 1, "Encoded")
            if low and not self.test:
                # The output is known to save too little: verifying it would spend minutes on a file that is not kept.
                took_encode = encoded["seconds"]
                timing = self.detail.setdefault("timing", {})
                for key, took in (("encode_seconds", took_encode), ("audio_check_seconds", round(took_audio, 1))):
                    timing[key] = round(timing.get(key, 0) + took, 1)
                self.detail["attempts"].append({
                    "encoder": cand.encoder, "config": cand.label, "q": whole(q), "size": self.detail["encoded"]["size"], "vmaf": None,
                    "checks": [], "encode_seconds": took_encode, "verify_seconds": 0, "score_seconds": 0,
                    "audio_check_seconds": round(took_audio, 1), "passes": [], "then": "Not verified: " + low})
                log.info("Job %d: %s", self.job["id"], low)
                # Where the audio alone saves enough, the encoded video is what took the saving away: copy the video instead.
                noted = dict(self.detail["encoded"])
                others = info.size - self._src_video_bytes - sum(int(a.get("saved_bytes") or 0) for a in plan)
                if self._copy_instead(info, plan, noted["size"] - others, encoded=True):
                    return True
                self.detail["encoded"] = noted   # a copy that was tried and not used has left its own figures here
                raise self._kept_for_saving(low + "; original kept")
            self._take_verify_place()
            t3 = time.time()
            checks, score, passes = self._verify(info, plan, best, attempt)
            self._leave_verify()
            timing = self.detail.setdefault("timing", {})
            took_encode, took_verify = encoded["seconds"], round(time.time() - t3, 1)
            took_score = round(sum(p["seconds"] for p in passes), 1)
            # The totals cover every attempt; each attempt also keeps its own. Time spent waiting in line is in neither.
            for key, took in (("encode_seconds", took_encode), ("verify_seconds", took_verify), ("score_seconds", took_score),
                              ("audio_check_seconds", round(took_audio, 1))):
                timing[key] = round(timing.get(key, 0) + took, 1)
            frames = self._decoded_frames or info.frames
            if frames and took_encode > 0:
                timing["encode_fps"] = round(frames / took_encode, 1)
            out_size = os.path.getsize(self.temp_out)
            entry = {"encoder": cand.encoder, "config": cand.label, "q": whole(q), "size": out_size,
                     "vmaf": score.to_dict() if score else None, "checks": checks,
                     "encode_seconds": took_encode, "verify_seconds": took_verify, "score_seconds": took_score,
                     "audio_check_seconds": round(took_audio, 1), "passes": passes}
            if self._out_rates:
                entry["bitrate"] = self._out_rates
                if self.measuring:
                    self.detail["bitrate_need"] = {"from": "full encode", **self._out_rates}
            self.detail["attempts"].append(entry)
            self.detail["checks"] = checks
            failed = [c for c in checks if not c["ok"]]
            structural = [c for c in failed if c["name"] != "quality"]
            if [c["name"] for c in structural] == ["frame times"]:
                # A fault of the file, not of the encode: its own times run backwards, and nothing can be converted to match them.
                steps = backward_steps(info.path, info.v_index)
                if steps:
                    self.detail["time_steps"] = {"places": len(steps), "at": steps[:STEPS_LISTED]}
                    log.info("Job %d: the source's picture times step back at %d place(s), first at %s; the encode's frame times "
                             "could not match them", self.job["id"], len(steps), health.clock(steps[0]))
                    raise Skip(stepped_back(steps))
                # Also a fault of the file, and one that can be put right: two pictures stored next to each other carry one
                # time, and the decoder went by the decode times from there on. Encode once more with the second moved by a tick.
                shared = equal_times(info.path, info.v_index) if retimable(info) and not self._retime else None
                if shared:
                    self.detail["equal_times"] = {"places": len(shared), "at": shared[:STEPS_LISTED], "moved": True}
                    self._retime = True
                    allowed += 1   # once a file: `_retime` is set, so this is not reached again
                    entry["then"] = (f"The source has {len(shared)} place{'s' if len(shared) != 1 else ''} where two pictures carry one time "
                                     f"(first at {health.clock(shared[0])}), which is why the pictures after it were moved. Encoding again at the "
                                     "same setting with the second picture of each pair one tick later; this encode is not counted as an attempt")
                    log.info("Job %d: %s", self.job["id"], entry["then"])
                    continue
            if structural:
                raise Failed("Verification failed: " + "; ".join(f"{c['name']} ({c['detail']})" for c in structural),
                             issue="verification", data={"checks": structural})
            if not failed:
                if attempt > 1:
                    # The search's first choice stays in detail.prediction; this is the setting that made the output.
                    self.detail["used"] = self._settings_used(cand, q, attempt, planned, info.size)
                if self.test:
                    self._finish_test(info, out_size, cand, q, score)
                    return True
                if out_size >= info.size:   # held before verification already (_real_saving); kept as the last line of defence
                    raise self._kept_for_saving("Output that meets the quality target is not smaller than the source; original kept")
                self._finalize(info, dest, out_size, cand, q, score)
                return True
            step = self._next_attempt(cand, q, score, out_size, best.step, tried)
            if step is None:
                break
            entry["then"] = step["why"]
            planned = step["size"]
            log.info("Job %d: %s", self.job["id"], step["why"])
            saving = 100 * (1 - step["size"] / info.size)
            # Before another long encode: is the video, at the setting that should now pass, still worth encoding?
            others = info.size - self._src_video_bytes - sum(int(a.get("saved_bytes") or 0) for a in plan)
            if attempt < allowed and self._copy_instead(info, plan, step["size"] - others):
                return True
            if not self.test and attempt < allowed and saving < s["min_savings_pct"]:
                raise self._kept_for_saving(f"The whole file missed the quality target at q {fmt_q(q)}, and the setting that should meet it is predicted to "
                           f"save {saving:.1f}%, below the {s['min_savings_pct']:g}% threshold; original kept")
            cand, q = step["cand"], step["q"]
        return f"{cand.spec.label} did not reach the quality target on the full file"

    def _real_saving(self, info: MediaInfo, attempt: int, planned: float | None = None, copied: bool = False) -> str:
        """Note the size of the file just written (detail.encoded). "" when it saves enough, otherwise why it does not.

        The minimum saving used to be held against predictions only. A prediction rests on a few samples,
        and a file whose samples compress better than the rest came out well under it: such an output was
        verified for minutes and then replaced its original with less saved than the owner's minimum. The
        size is known the moment the encode ends, so it is held then, before the verification. The pages
        show this figure instead of the prediction from here on.
        """
        out_size, minimum = os.path.getsize(self.temp_out), float(self.s["min_savings_pct"])
        saving = 100 * (1 - out_size / max(1, info.size))
        self.detail["encoded"] = {"attempt": attempt, "size": out_size, "saving_pct": round(saving, 1)}
        if copied:
            self.detail["encoded"]["video"] = "copied"
        made = "With the video copied and the audio converted the file" if copied else "The encoded file"
        if out_size >= info.size:
            return f"{made} is not smaller than the source ({out_size / 1e6:.1f} MB against {info.size / 1e6:.1f} MB)"
        if (info.size - out_size) * 100 >= minimum * info.size:   # in whole bytes: 10% of a file is 10%, whatever a division makes of it
            return ""
        said = ""
        if not copied:
            first = self.detail.get("prediction") or {}
            predicted = 100 * (1 - planned / max(1, info.size)) if planned else first.get("predicted_saving_pct")
            if predicted is not None:
                self.detail["encoded"]["predicted_saving_pct"] = round(predicted, 1)
                said = f"; {predicted:.1f}% was predicted from the samples"
        shown = round(saving, 1)
        if shown >= minimum:   # never rounded up to the threshold it is under
            shown = ((info.size - out_size) * 1000 // info.size) / 10
        return f"{made} saves {shown:.1f}%, below the {minimum:g}% threshold ({out_size / 1e6:.1f} MB against {info.size / 1e6:.1f} MB{said})"

    def _settings_used(self, cand: Candidate, q: float, attempt: int, predicted_size: int | None, source_size: int) -> dict:
        """The setting of a later attempt that made the output, in the shape of detail.prediction.

        The sample scores are given only when this very setting was measured on the samples; a
        setting worked out from the miss has none. The predicted size is the one the retry was sized with.
        """
        used = {"encoder": cand.encoder, "config": cand.label, "q": whole(q), "attempt": attempt}
        if predicted_size:
            used.update(predicted_size=int(predicted_size), predicted_saving_pct=round(100 * (1 - predicted_size / max(1, source_size)), 1))
        sampled = next((t for r in self._results if r.candidate == cand for t in r.trials if t.q == q), None)
        if sampled is not None:
            used.update(sample_vmaf=round(sampled.score.mean, 2), sample_p1=round(sampled.score.p1, 2))
        return used

    def _file_slopes(self, cand: Candidate, q: float) -> tuple[float, float, float]:
        """What one step of q changes on this file, from its own sample trials near q: mean, 1% low, and size (as a share)."""
        trials = sorted((t for r in self._results if r.candidate == cand for t in r.trials if abs(t.q - q) <= 3), key=lambda t: t.q)
        lo, hi = (trials[0], trials[-1]) if len(trials) >= 2 else (None, None)
        if lo is None or hi.q == lo.q:
            return quality.MEAN_PER_Q, quality.P1_PER_Q, SIZE_PER_Q
        steps = hi.q - lo.q
        mean = (lo.score.mean - hi.score.mean) / steps
        p1 = (lo.score.p1 - hi.score.p1) / steps
        size = math.log(lo.bytes / hi.bytes) / steps if lo.bytes > 0 and hi.bytes > 0 else SIZE_PER_Q
        return (min(1.5, mean) if mean >= 0.1 else quality.MEAN_PER_Q, min(3.0, p1) if p1 >= 0.15 else quality.P1_PER_Q,
                min(0.4, size) if size >= 0.02 else SIZE_PER_Q)

    def _next_attempt(self, cand: Candidate, q: float, score, out_size: int, unit: float, tried: set) -> dict | None:
        """The setting to try after the whole file missed the target, sized to the miss. None when nothing is left.

        Two ways to make up the shortfall are costed and the smaller predicted output wins:
          * a setting that was already tried on the samples, in any configuration, whose sample
            scores beat the failed setting's by the shortfall and a little more;
          * the same configuration, lowered by the shortfall divided by what a step moved the
            scores on this file's own samples, rounded up to a whole unit (half a step where
            the encoder takes one).
        """
        s = self.s
        miss_mean, miss_p1 = max(0.0, s["vmaf_target"] - score.mean), max(0.0, s["vmaf_floor"] - score.p1)
        missed = " and ".join(part for part in (f"the mean by {miss_mean:.2f}" if miss_mean else "", f"the 1% low by {miss_p1:.2f}" if miss_p1 else "") if part)
        options = []
        sampled = next((t for r in self._results if r.candidate == cand for t in r.trials if t.q == q), None)
        if sampled is not None and sampled.bytes > 0:
            need_mean = sampled.score.mean + miss_mean + (COVER_MEAN if miss_mean else 0.0)
            need_p1 = sampled.score.p1 + miss_p1 + (COVER_P1 if miss_p1 else 0.0)
            for r in self._results:
                for t in r.trials:
                    if (r.candidate.label, float(t.q)) not in tried and t.bytes > 0 and t.score.mean >= need_mean and t.score.p1 >= need_p1:
                        options.append({"cand": r.candidate, "q": t.q, "size": int(out_size * t.bytes / sampled.bytes),
                                        "how": f"its samples scored {t.score.mean:.2f} and {t.score.p1:.2f}, enough to cover the miss"})
        mean_per_q, p1_per_q, size_per_q = self._file_slopes(cand, q)
        steps = max(miss_mean / mean_per_q, miss_p1 / p1_per_q)
        steps = min(MAX_RETRY_STEPS, max(unit, math.ceil(steps / unit - 1e-9) * unit))
        lower = q - steps
        if lower >= cand.spec.q_min and (cand.label, float(lower)) not in tried:
            options.append({"cand": cand, "q": lower, "size": int(out_size * math.exp(size_per_q * steps)),
                            "how": ("half a step" if steps == 0.5 else f"{steps:g} step{'s' if steps != 1 else ''}")
                                   + " lower, from the miss and this file's own samples"})
        if not options:
            return None
        pick = min(options, key=lambda o: o["size"])
        pick["why"] = (f"q {fmt_q(q)} missed {missed} on the whole file. Next: {pick['cand'].label} at q {fmt_q(pick['q'])} ({pick['how']}), "
                       f"predicted size {pick['size'] / 1e9:.2f} GB")
        return pick

    def _check_audio(self, info: MediaInfo, plan: list[dict], tracks: list[dict]) -> None:
        """Measure the given re-encoded tracks on the output and put the original back where one fails.

        The plan is changed in place, so a later attempt copies those tracks from the start.
        """
        self.report(message="Verifying audio")
        failed = []
        for act in tracks:
            pos, label = act["position"], self._audio_label(act)
            stream = info.audio[pos]
            result = audiocheck.check(act["action"], info.path, self.temp_out, pos, stream.channels, info.duration,
                                      source_stream=f"0:{stream.index}", decoded_lossy=bool(act.get("fix")))
            act["check"] = {k: v for k, v in result.items() if k != "ok"}
            self._log_audio_check(pos, label, result)
            moved = self._audio_start_moved(info, act) if result["ok"] else ""
            if result["ok"] and not moved:
                self._audio_rows.append({"name": f"audio track {pos + 1} {label}", "ok": True, "detail": result["detail"]})
            else:
                self._reject_audio(info, act, moved or result["detail"])
                failed.append(act)
        self._show_audio_plan(plan)
        if failed:
            self._restore_audio(info, {a["position"] for a in failed}, len(plan))

    def _sound_before_start(self, info: MediaInfo) -> list[str]:
        """The output options for a source that stores sound before what it presents: a copied track is written without it.

        Only for a file that hides more than a sound encoder's own lead-in (BEFORE_START), so every other
        file is written as before: the option also takes the lead-in packet away. It names audio alone.
        The video is encoded from what the decoder shows, and a subtitle that begins before the file does
        may still be on screen when it begins, so it is not dropped: the check "start" then decides.
        """
        if not any(name in info.container for name in ("mov", "mp4")):
            return []
        stored = stored_before_start(info.path)
        if stored is None:
            log.warning("Job %d: the first packets of %s could not be listed, so it is not known whether it stores sound before "
                        "what it presents; the check \"start\" of the verification decides", self.job["id"], quote(info.path))
            return []
        tracks = {a.index for a in info.audio}
        sound = {index: seconds for index, seconds in stored.items() if index in tracks and seconds > BEFORE_START}
        if not sound:
            return []
        self.detail["before_start"] = {"seconds": round(max(sound.values()), 3), "tracks": len(sound)}
        log.info("Job %d: %d audio track(s) store up to %.2f s of sound before what the file presents (its edit list leaves it out: "
                 "a clip cut by copying). A copied track is written without it, so the output begins where the source does",
                 self.job["id"], len(sound), max(sound.values()))
        return ["-copypriorss:a", "0"]

    def _restore_audio(self, info: MediaInfo, positions: set[int], tracks: int) -> None:
        """Rebuild the output with the source's own audio in the given track positions. Nothing is re-encoded."""
        fixed = self.temp_out + ".audio"
        cmd = ["-i", self.temp_out, "-i", info.path, "-map", "0:v:0"]
        for pos in range(tracks):
            cmd += ["-map", f"1:{info.audio[pos].index}" if pos in positions else f"0:a:{pos}"]
        cmd += ["-map", "0:s?", "-map", "0:t?", "-map_metadata", "0", "-map_chapters", "0", "-c", "copy", *self._prior, *disposition_args(info),
                "-max_muxing_queue_size", "4096", "-default_mode", "passthrough", "-f", "matroska", fixed]
        try:
            run_ffmpeg(cmd, cancel=self.cancel)
            os.replace(fixed, self.temp_out)
        finally:
            if os.path.exists(fixed):
                os.remove(fixed)

    def _extra_samples(self, info: MediaInfo, best, saving_when=None):
        """Before a long encode of a file at risk: score more samples at the chosen setting and lower it if they miss.

        Returns the result to encode with (the same one when the samples agree, or nothing was
        checked), or None when no setting within reach met the target on the further samples.

        A conversion stops (Skip) when a round misses at a setting whose predicted saving is already
        below the minimum: every setting that could still pass is larger, so the file would be kept
        anyway. `saving_when(grown)` gives the predicted size and saving for a video `grown` times the
        first prediction. Tests go on, because a test encodes whatever the saving.
        """
        s = self.s
        target, floor = float(s["vmaf_target"]), float(s["vmaf_floor"])
        close = best.score.p1 - floor < EXTRA_SAMPLE_MARGIN
        if info.duration < LONG_FILE_SECONDS or not (close or self._margin_missed):
            return best
        why = (f"the sample 1% low ({best.score.p1:.2f}) is less than {EXTRA_SAMPLE_MARGIN:g} above the floor" if close
               else "the samples reached the target without its margin")
        cand, q = best.candidate, best.q
        record = {"reason": why, "samples": 0, "rounds": []}
        self.detail["extra_samples"] = record
        with self._step("extra_samples"):
            self.report("sampling", 0, f"A long file at risk ({why}): cutting {EXTRA_SAMPLES} more samples before the encode")
            more = quality.extract_samples(info, self.workdir, EXTRA_SAMPLES, float(s["sample_seconds"]), cancel=self.cancel, prefix="extra",
                                           on_sample=lambda done, count: self.report(progress=0.2 * done / count, force=False))
            self._note_moved_samples(more)
            record["samples"] = len(more)
            spent = {"encode": 0.0, "score": 0.0}
            try:
                for number in range(EXTRA_ROUNDS):
                    # Most files end in the first or second round, so the bar moves by what a round is of the rounds likely
                    # to come (half, then half of the rest), not by a sixth: it never stands near the start of a step that is almost over.
                    self.report(progress=0.2 + 0.8 * (1 - 0.5 ** number),
                                message=f"Scoring {len(more)} more samples at q {fmt_q(q)} before the long encode" + (f" (round {number + 1} of up to {EXTRA_ROUNDS})" if number else ""))
                    frames, size, _ = quality.run_trial(more, cand, q, info, self.workdir, spent, None, self.cancel,
                                                        state=self._trial_state, measuring=self.measuring)
                    score = quality.pool(frames)
                    passed = score.passes(target, floor)
                    record["rounds"].append({"q": whole(q), "vmaf": round(score.mean, 2), "p1": round(score.p1, 2), "bytes": size, "passed": passed})
                    log.info("Job %d: %d more samples at q %s scored VMAF %.2f, 1%% low %.2f (%s)", self.job["id"], len(more), fmt_q(q),
                             score.mean, score.p1, "passed" if passed else "missed")
                    if number == 0:
                        first_size = size
                    if passed:
                        record["q"] = whole(q)
                        if q == best.q:
                            return best
                        # Same samples as the search, scaled by how much the further samples grew.
                        return replace(best, q=q, score=score, sample_bytes=int(best.sample_bytes * size / max(1, first_size)))
                    if saving_when is not None and not self.test:
                        _, saving = saving_when(size / max(1, first_size))
                        minimum = float(s["min_savings_pct"])
                        if saving < minimum:
                            record["q"] = None
                            record["stopped"] = {"q": whole(q), "predicted_saving_pct": round(saving, 1), "minimum_pct": minimum}
                            log.info("Job %d: no further samples: q %s still misses and would save %.1f%%, below the %g%% threshold",
                                     self.job["id"], fmt_q(q), saving, minimum)
                            raise self._kept_for_saving(f"More samples showed that q {fmt_q(best.q)} would miss the quality target. At q {fmt_q(q)}, which still "
                                       f"misses it, the predicted saving is already {saving:.1f}%, below the {minimum:g}% threshold, and every "
                                       "setting that could pass is larger; original kept")
                    mean_per_q, p1_per_q, _ = self._file_slopes(cand, q)
                    steps = max(max(0.0, target - score.mean) / mean_per_q, max(0.0, floor - score.p1) / p1_per_q)
                    steps = min(MAX_RETRY_STEPS, max(best.step, math.ceil(steps / best.step - 1e-9) * best.step))
                    if q - steps < cand.spec.q_min:
                        break
                    q -= steps
            finally:
                for sample in more:
                    if os.path.exists(sample.path):
                        os.remove(sample.path)
        record["q"] = None
        return None

    def _coverage(self, info: MediaInfo) -> tuple[int, str]:
        """The spacing of the first whole-file scoring pass, and the reason in words.

        A setting of every frame is always every frame, and so is a file under ten minutes. Any
        other file starts at the widest spacing that still scores quality.MIN_SCORED frames; a
        result near a limit is then scored again more densely (see _verify).
        """
        if int(self.s["verify_subsample"]) == 1:
            return 1, "every frame (your setting)"
        if info.duration < FIRST_PASS_MIN_SECONDS:
            return 1, f"every frame: the file is under {FIRST_PASS_MIN_SECONDS // 60} minutes"
        count = self._decoded_frames or info.frames
        spacing = quality.spacing_for(count)
        if quality.scored_count(count, spacing) >= quality.MIN_SCORED:
            return spacing, f"{spaced(spacing)} first: the widest spacing that still scores {quality.MIN_SCORED:,} of the file's {count:,} frames"
        return spacing, f"{spaced(spacing)} first: the file has {count:,} frames"

    def _verify(self, info: MediaInfo, plan: list[dict], best, attempt: int = 1):
        """Structural checks, then the whole-file quality check. Returns the checks, the score and the scoring passes."""
        s = self.s
        checks: list[dict] = []
        passes: list[dict] = []
        sub, coverage = self._coverage(info)
        self.report("verifying", 0, f"Verifying output, {coverage.split(':')[0].split(' (')[0]}")

        def check(name: str, ok: bool, detail: str):
            checks.append({"name": name, "ok": bool(ok), "detail": detail})

        out = probe(self.temp_out)
        tol = max(0.5, info.duration * 0.001)
        check("duration", abs(out.duration - info.duration) <= tol, f"{out.duration:.2f}s vs {info.duration:.2f}s")
        late = starts_late(info, out)
        if late:
            check("start", *late)
        check("video codec", out.codec == CODEC_NAMES[s["codec"]], out.codec)
        # an encode of an odd-sized picture is the source without its last column or row, and nothing else
        check("resolution", (out.width, out.height) == even_size(info),
              f"{out.width}x{out.height}" + (f" (the source's {info.width}x{info.height} without its last column or row)" if odd_sized(info) else ""))
        if info.display_matrix or out.display_matrix:
            check("rotation", *shown_alike(info, out, copied=False))
        # The frame rate and the frame count are held against what the source decodes to: the pictures the
        # encoder was given. A header can state a rate or a count the file does not have.
        decoded = self._decoded_frames
        measured_fps = decoded / info.duration if decoded and info.duration > 0 else 0.0
        near = lambda a, b: abs(a - b) <= 0.01 * max(1.0, b)
        header_fps_ok = near(out.fps, info.fps)
        nominal = info.fps_nominal or info.fps
        if not near(nominal, info.fps) and (not measured_fps or near(info.fps, measured_fps)):
            # Variable frame rate: the stream is labelled with one rate and averages another. The output's
            # header carries the label, so comparing rates says nothing. Every picture is passed through
            # one for one, so the frame count (checked below, after scoring) and the duration (above) decide.
            check("frame rate", True, f"variable: labelled {nominal:.3f}, averages {info.fps:.3f}; the output states {out.fps:.3f}. "
                                      "Held to the frame count and the duration instead")
        elif measured_fps and not near(info.fps, measured_fps):
            check("frame rate", header_fps_ok or near(out.fps, measured_fps) or near(out.fps, nominal),
                  f"{out.fps:.3f} vs {measured_fps:.3f} measured ({decoded} frames in {info.duration:.2f}s); the header states {info.fps:.3f}")
            self.warn("frame_mismatch", f"The file's header states {info.fps:.3f} frames per second, but it decodes to {decoded} frames in "
                      f"{info.duration:.2f} seconds ({measured_fps:.3f} per second). The decoded figures were used.",
                      {"stated_fps": round(info.fps, 3), "measured_fps": round(measured_fps, 3), "decoded_frames": decoded})
        else:
            check("frame rate", header_fps_ok, f"{out.fps:.3f} vs {info.fps:.3f}")
        # Every picture at the time it has in the source: what "-enc_time_base demux" is there for (see _encode_full).
        times = self._frame_times or {"measured": False, "why": "no listing of picture times was written for this encode"}
        if times["measured"]:
            self.detail["frame_times"] = times
            fine = times["worst_ms"] <= FRAME_TIME_LIMIT * 1000   # shared times are told, the distance decides
            check("frame times", fine, f"every picture within {times['worst_ms']:g} ms of its time in the source" if fine else
                  f"pictures are up to {times['worst_ms']:g} ms from their time in the source (limit {FRAME_TIME_LIMIT * 1000:g} ms){_where(times)}"
                  + (f"; {times['shared']} share a time with the picture before, which they do not in the source" if times["shared"] else ""))
        else:
            check("frame times", True, f"not measured: {times['why']}")
        self._check_pictures(info, check)
        check("bit depth", out.bit_depth == 10, f"{out.bit_depth}-bit")
        self._check_tracks(info, out, plan, checks)

        score = None
        if all(c["ok"] for c in checks):  # only spend the time on a full comparison when the structure is right
            target, floor = float(s["vmaf_target"]), float(s["vmaf_floor"])
            count = decoded or info.frames

            def scored(step: int) -> tuple[list[float], quality.Score]:
                note: dict = {}
                colour: dict = {}
                with self._step("score", attempt=attempt, frames=spaced(step)) as took:
                    frames = quality.vmaf_frames(self.temp_out, info.path, info, self.workdir, subsample=step,
                                                 on_progress=self._stage_progress, cancel=self.cancel,
                                                 duration=info.duration, ref_stream=str(info.v_index), note=note, frames=count, colour=colour)
                    result = quality.pool(frames)
                if colour:
                    # How close the colours are to the source's, which the quality score does not read. Recorded only
                    # (the owner's pick): no file is failed or kept for it until a limit is set from real results.
                    self.detail["colour"] = {"attempt": attempt, "subsample": step, **colour}
                    took.update(vmaf=round(result.mean, 2), p1=round(result.p1, 2), frames_scored=len(frames), **note)
                if note.get("fallback"):
                    log.info("Job %d: frames could not be selected on the GPU for this file (%s); they were selected after decoding",
                             self.job["id"], note["fallback"])
                passes.append({"subsample": step, "vmaf": round(result.mean, 2), "p1": round(result.p1, 2), "seconds": took["seconds"],
                               "frames_scored": len(frames), **note})
                return frames, result

            def near(result: quality.Score, margin: float) -> bool:
                """Too close to a limit for this spacing to decide: not clear of both, and not clearly below one."""
                clear_pass = result.mean >= target + margin and result.p1 >= floor + margin
                clear_miss = result.mean < target - margin or result.p1 < floor - margin
                return not (clear_pass or clear_miss)

            frames, score = scored(sub)
            # Each denser pass follows only when the one before it could not decide.
            for margin, wide, denser in ((WIDE_PASS_MARGIN, True, FIRST_PASS_SUBSAMPLE), (FIRST_PASS_MARGIN, False, 1)):
                if sub == 1 or (sub > FIRST_PASS_SUBSAMPLE) != wide:
                    continue
                if not wide and len(frames) >= quality.FINAL_SCORED:
                    # Every 3rd frame of a long file reads like every frame (see the figures above), so it decides.
                    coverage += (f". That result stands: {spaced(sub)} scored {len(frames):,} frames, and a pass that scores "
                                 f"{quality.FINAL_SCORED:,} or more is not repeated on every frame")
                    break
                if not near(score, margin):
                    coverage += (f". That result stood: mean {score.mean:.2f} and 1% low {score.p1:.2f}, "
                                 + (f"both at least {margin:g} above their limits" if score.passes(target, floor)
                                    else f"one of them more than {margin:g} below its limit"))
                    break
                before, was = score, sub
                self.report("verifying", 0, f"Verifying output, {spaced(denser)}: {spaced(was)} gave mean {before.mean:.2f} and 1% low "
                                            f"{before.p1:.2f}, within {margin:g} of a limit")
                sub = denser
                frames, score = scored(denser)
                coverage += (f". Then {spaced(denser)}: the result at {spaced(was)} (mean {before.mean:.2f}, 1% low {before.p1:.2f}) "
                             f"was within {margin:g} of a limit")
            if sub == 1 and len(frames) >= 300:
                # Free with every frame scored: what each spacing would have said, to hold the rule above against real files.
                record = {"attempt": attempt, "every_frame": {"vmaf": round(score.mean, 3), "p1": round(score.p1, 3)}}
                for spacing, name in ((3, "every_3rd"), (6, "every_6th"), (12, "every_12th")):
                    kept = quality.as_spaced(frames, spacing)
                    if kept:
                        pooled = quality.pool(kept)
                        record[name] = {"vmaf": round(pooled.mean, 3), "p1": round(pooled.p1, 3), "frames": len(kept), "from": "the every-frame scores"}
                if len(passes) > 1:
                    record["first_pass"] = passes[0]
                    record["earlier_passes"] = passes[:-1]
                self.detail.setdefault("coverage_check", []).append(record)
            # Where to look first when the output is checked by eye: the lowest-scoring frames of the pass
            # that decided, each at least LOWEST_APART seconds from the others so they are different moments.
            self.detail["lowest_moments"] = {
                "attempt": attempt, "of": "every frame" if sub == 1 else f"the frames scored ({spaced(sub)})", "apart_seconds": LOWEST_APART,
                "moments": quality.lowest_moments(frames, count or len(frames), sub, measured_fps or info.fps, LOWEST_MOMENTS, LOWEST_APART)}
            if count:
                # The scored frames are held against the number this spacing scores of a file with as many
                # frames as the encoder was given: a picture missing on either side ends the scoring early.
                got, expected = len(frames), quality.scored_count(count, sub)
                shown = got if sub == 1 else f"{got} of the {expected} that {spaced(sub)} scores"
                ok = abs(got - expected) <= max(2, expected * 0.002)
                said = f"{shown} scored vs {count} {'decoded from the source' if decoded else 'stated by the source'}"
                if self._encoded_packets:
                    # And the encode's own figures, which do not depend on how many frames were scored.
                    ok = ok and abs(self._encoded_packets - count) <= max(2, count * 0.002)
                    said += f"; the output holds {self._encoded_packets} video frames"
                check("frame count", ok, said)
                # Pictures the file itself leaves out of what it presents (a trimmed clip) are counted by the header and
                # never decoded. Where they explain the whole difference there is nothing to warn about.
                hidden = (self._pictures or {}).get("unshown", 0)
                if decoded and info.frames and not info.frames_derived and abs(info.frames - hidden - decoded) > max(2, decoded * 0.002):
                    self.warn("frame_mismatch", f"The file's header states {info.frames} frames, but it decodes to {decoded}"
                              + (f" ({hidden} of the difference are pictures the file itself leaves out of what it presents)" if hidden else "")
                              + ". The decoded count was used.",
                              {"stated_frames": info.frames, "decoded_frames": decoded, **({"hidden": hidden} if hidden else {})})
            check("quality coverage", True, coverage)
            check("quality", score.passes(target, floor),
                  f"VMAF mean {score.mean:.2f} (target {s['vmaf_target']:g}), 1% low {score.p1:.2f} (floor {s['vmaf_floor']:g})")
        return checks, score, passes

    def _check_tracks(self, info: MediaInfo, out: MediaInfo, plan: list[dict], checks: list[dict]) -> None:
        """Every track beside the video is in the output as the plan says: audio, subtitles, attachments, chapters."""
        def check(name: str, ok: bool, detail: str):
            checks.append({"name": name, "ok": bool(ok), "detail": detail})

        check("audio tracks", len(out.audio) == len(info.audio), f"{len(out.audio)} of {len(info.audio)}")
        if len(out.audio) == len(info.audio):
            for act, a_in, a_out in zip(plan, info.audio, out.audio):
                pairs = [("channels", a_in.channels, a_out.channels), ("language", a_in.language, a_out.language),
                         ("title", a_in.title, a_out.title), ("marks", a_in.flags, a_out.flags)]
                if act["action"] == "copy":
                    pairs += [("codec", a_in.codec, a_out.codec), ("profile", a_in.profile, a_out.profile)]
                differs = _differences(pairs)
                check(f"audio track {act['position'] + 1}", not differs,
                      f"{a_out.codec} {a_out.channels}ch {a_out.language}" + (f"; {differs}" if differs else ""))
        checks.extend(self._audio_rows)
        check("subtitle tracks", len(out.subtitles) == len(info.subtitles), f"{len(out.subtitles)} of {len(info.subtitles)}")
        if out.subtitles and len(out.subtitles) == len(info.subtitles):
            wrong = []
            for pos, (s_in, s_out) in enumerate(zip(info.subtitles, out.subtitles)):
                differs = _differences([(key, s_in.get(key, ""), s_out.get(key, "")) for key in ("language", "title", "flags")])
                if differs:
                    wrong.append(f"track {pos + 1} {differs.replace('flags', 'marks')}")
            check("subtitle marks", not wrong, "; ".join(wrong[:6]) + (f" and {len(wrong) - 6} more" if len(wrong) > 6 else "") if wrong
                  else "language, title and marks of every track as in the source")
        check("attachments", out.attachments == info.attachments, f"{out.attachments} of {info.attachments}")
        check("chapters", out.chapters == info.chapters, f"{out.chapters} of {info.chapters}")
        if info.excluded:
            check("tracks left out", True, "; ".join(self.detail.get("dropped_tracks", [])) + " (your setting for tracks a Matroska file cannot hold)")

    # video copied, audio converted ------------------------------------------------
    # The checks of a copied video that speak of the copy itself. Any other failed check is about a track beside the video.

    def _video_listing(self, path: str, v_index: int) -> tuple[list[tuple[int, str]], list[float] | None]:
        """Size and checksum of every video packet in the order stored, and the pictures' times in seconds (None when one has none)."""
        listing = os.path.join(self.workdir, f"video_packets_{'out' if path == self.temp_out else 'src'}.txt")
        try:
            run_ffmpeg(["-i", path, "-map", f"0:{v_index}", "-c", "copy", "-bsf:v", SOURCE_LISTING_ORDER, "-f", "framecrc", listing], cancel=self.cancel)
            return packet_listing(listing)
        finally:
            if os.path.exists(listing):
                os.remove(listing)

    _src_video_bytes = 0.0
    _copy_tried = False
    _copy_after_encode = False   # the copy in work was asked for by a finished encode's real size, not by a prediction

    def _copy_instead(self, info: MediaInfo, plan: list[dict], predicted_video: float | None, encoded: bool = False) -> bool:
        """Copy the video and convert only the audio when that is the better output. True when it was verified and placed.

        Asked wherever the size of the encoded video is predicted anew: after the search, after further samples
        lowered the setting, before a retry after a quality miss, and when no setting would save enough
        (`predicted_video` None). Asked once more with the real size (`encoded`) when a finished encode saves
        less than the minimum. The answer is yes when the video's own saving would be under COPY_BELOW of the
        video while the audio alone reaches the minimum saving. Asked until it was tried once: a copy that
        could not be verified is not tried again.
        """
        src, saved = self._src_video_bytes, sum(int(a.get("saved_bytes") or 0) for a in plan)
        if self.test or self._copy_tried or src <= 0 or saved <= 0 or 100 * saved / info.size < self.s["min_savings_pct"]:
            return False
        if predicted_video is not None and predicted_video <= (1 - COPY_BELOW) * src:
            return False
        self._copy_tried, self._copy_after_encode = True, encoded
        return self._convert_audio_only(info, plan, None if predicted_video is None else predicted_video / src)

    def _convert_audio_only(self, info: MediaInfo, plan: list[dict], grown: float | None) -> bool:
        """Write the output with the video copied as it is and only the audio converted. True when it was verified and placed.

        For a file whose video would not get smaller at the quality target while its audio alone saves enough
        (seen: the video slightly larger after a long encode, the whole saving from a lossless track). The
        copy is the picture itself, so nothing is scored: the output's video packets must be the source's, one
        for one, by size and checksum, at the same times. When that cannot be shown (a container that stores
        the stream differently, a time ffmpeg moved while copying), False is returned, the copy is thrown
        away and the file is encoded as before.
        """
        # A file that stores pictures outside what it presents (an edit list hides them: a trimmed MP4 or MOV) is
        # not copied. The output has no edit list, so a copy would show pictures the source does not, and both
        # packet listings would still agree. Only those two containers can hide pictures this way.
        if any(name in info.container for name in ("mov", "mp4")):
            hidden = outside_presentation(info.path, info.v_index, None)
            if hidden is None or hidden:
                why = ("the source's packets could not be listed, so it is not known whether it stores pictures it does not present" if hidden is None else
                       f"the source stores {len(hidden):,} picture{'' if len(hidden) == 1 else 's'} outside what it presents (its edit list leaves them out), and a copy would show them")
                log.info("Job %d: the video is not copied: %s; encoding the video instead", self.job["id"], why)
                self.detail["video_copy"] = {"used": False, "tried": False, "why": why, "checks": []}
                return False
        dest = self._destination()
        self.temp_out = self._temp_path(dest)
        predicted = ("no setting that meets the quality target makes the video small enough" if grown is None else
                     f"the encoded video came out {grown:.2f} times its size" if self._copy_after_encode else
                     f"the video was predicted to come out {grown:.2f} times its size at the quality target")
        log.info("Job %d: %s, and the audio alone saves enough: copying the video, converting the audio, writing to %s",
                 self.job["id"], predicted, quote(dest))
        if os.path.exists(self.temp_out):   # an attempt that missed the quality target
            os.remove(self.temp_out)
        self._audio_stats = {a["position"]: os.path.join(self.workdir, f"audio_{a['position']}_encoded.packets")
                             for a in plan if a["action"] != "copy" and a.get("packets")}
        cmd = ["-i", info.path, "-map", f"0:{info.v_index}", "-map", "0:a?", "-map", "0:s?", "-map", "0:t?",
               *[x for spec_ in info.excluded for x in ("-map", "-" + spec_)],
               "-map_metadata", "0", "-map_chapters", "0", "-ignore_unknown", *self._prior, "-c:v", "copy", *audio.ffmpeg_args(plan), "-c:s", "copy"]
        for pos, sub in enumerate(info.subtitles):
            if sub["codec"] == "mov_text":
                cmd += [f"-c:s:{pos}", "srt"]
        cmd += ["-c:t", "copy", *disposition_args(info), "-metadata", f"{TAG_MARKER}={__version__}"]
        for a in plan:
            if a["action"] != "copy":
                for tag in STALE_TAGS:
                    cmd += [f"-metadata:s:a:{a['position']}", f"{tag}="]
        for pos, path in self._audio_stats.items():
            cmd += [f"-stats_mux_pre:a:{pos}", path, f"-stats_mux_pre_fmt:a:{pos}", "{pts} {size}"]
        cmd += ["-max_muxing_queue_size", "4096", "-default_mode", "passthrough", "-f", "matroska", self.temp_out]
        self._take_encode_place(1)
        self.report("encoding", 0, "Copying the video and converting the audio (the video would not get smaller)")
        try:
            with self._step("encode", attempt=1, video="copied") as copied:
                run_ffmpeg(cmd, duration=info.duration, on_progress=self._stage_progress, cancel=self.cancel,
                           frames=info.frames or 0, rate=info.fps or 0.0)
            took_audio = self._confirm_audio(info, plan)
            low = self._real_saving(info, 1, copied=True)
            self.report("encoding", 1, "Copied")
            if low:
                # Not worth its verification. The file is judged as it would have been without this path.
                log.info("Job %d: %s; the copy is not used", self.job["id"], low)
                timing = self.detail.setdefault("timing", {})
                for key, took in (("encode_seconds", copied["seconds"]), ("audio_check_seconds", round(took_audio, 1))):
                    timing[key] = round(timing.get(key, 0) + took, 1)
                self.detail["video_copy"] = {"used": False, "why": low, "checks": []}
                self.detail.pop("encoded", None)
                os.remove(self.temp_out)
                self._audio_rows = [r for r in self._audio_rows if "kept" in r["detail"]]
                return False
            self._take_verify_place()
            began = time.time()
            self.report("verifying", 0, "Verifying output: every video packet against the source")
            checks: list[dict] = []

            def check(name: str, ok: bool, detail: str):
                checks.append({"name": name, "ok": bool(ok), "detail": detail})

            out = probe(self.temp_out)
            tol = max(0.5, info.duration * 0.001)
            check("duration", abs(out.duration - info.duration) <= tol, f"{out.duration:.2f}s vs {info.duration:.2f}s")
            late = starts_late(info, out)
            if late:
                check("start", *late)
            check("video codec", (out.codec, out.pix_fmt) == (info.codec, info.pix_fmt), f"{out.codec} {out.pix_fmt}, copied")
            check("resolution", (out.width, out.height) == (info.width, info.height), f"{out.width}x{out.height}")
            if info.display_matrix or out.display_matrix:
                check("rotation", *shown_alike(info, out, copied=True))
            before, src_times = self._video_listing(info.path, info.v_index)
            self.report(progress=0.5)
            after, out_times = self._video_listing(self.temp_out, out.v_index)
            check("video packets", bool(before) and before == after,
                  f"all {len(before):,} are the source's own, by size and checksum" if before and before == after else
                  f"the output's {len(after):,} are not the source's {len(before):,}, one for one")
            times = frame_times(out_times, src_times)
            if times["measured"]:
                self.detail["frame_times"] = times
                fine = times["worst_ms"] <= FRAME_TIME_LIMIT * 1000
                check("frame times", fine, f"every picture within {times['worst_ms']:g} ms of its time in the source" if fine else
                      f"pictures are up to {times['worst_ms']:g} ms from their time in the source (limit {FRAME_TIME_LIMIT * 1000:g} ms){_where(times)}")
            else:
                check("frame times", False, f"not measured: {times['why']}")
            self._check_tracks(info, out, plan, checks)
            self._leave_verify()
        except (ToolError, OSError, ValueError) as exc:
            self._leave_verify()
            self._still_there()
            checks = [{"name": "video copy", "ok": False, "detail": ((getattr(exc, "stderr", "") or "").strip().splitlines() or [str(exc)])[-1][:300]}]
            began, took_audio, copied = time.time(), 0.0, {"seconds": 0.0}
        failed = [c for c in checks if not c["ok"]]
        tracks = [c for c in failed if c["name"] not in COPY_CHECKS]
        if tracks:
            # A track beside the video is not as the source has it. An encode writes those tracks the same way and
            # would fail on the same check after its whole length: end here.
            self.detail["checks"] = checks
            raise Failed("Verification failed: " + "; ".join(f"{c['name']} ({c['detail']})" for c in tracks),
                         issue="verification", data={"checks": tracks})
        if failed:
            # Not this file's fault and not a result: the video is encoded as it would have been without this path.
            why = "; ".join(f"{c['name']} ({c['detail']})" for c in failed)
            log.warning("Job %d: the copy of the video could not be verified (%s); encoding the video instead", self.job["id"], why)
            self.detail["video_copy"] = {"used": False, "why": why, "checks": failed}
            if os.path.exists(self.temp_out):
                os.remove(self.temp_out)
            self._audio_rows = [r for r in self._audio_rows if "kept" in r["detail"]]
            return False
        out_size = os.path.getsize(self.temp_out)
        timing = self.detail.setdefault("timing", {})
        for key, took in (("encode_seconds", copied["seconds"]), ("verify_seconds", round(time.time() - began, 1)),
                          ("audio_check_seconds", round(took_audio, 1))):
            timing[key] = round(timing.get(key, 0) + took, 1)
        self.detail["checks"] = checks
        self.detail["video_copy"] = {"used": True, "predicted_growth": None if grown is None else round(grown, 3), "why": predicted}
        if self._copy_after_encode:
            self.detail["video_copy"]["after_encode"] = True
        if out_size >= info.size:   # held before the verification already (_real_saving); kept as the last line of defence
            raise Skip("With the video copied and the audio converted the output is not smaller than the source; original kept")
        self.report("finalizing", 0, "Moving output into place")
        self._place(info.path, dest)
        self.db.ledger_put(dest, "converted", "", __version__)
        if os.path.exists(info.path) and os.path.abspath(info.path) != os.path.abspath(dest):
            self.db.ledger_put(info.path, "converted", f"output at {dest}", __version__)
        self.db.record_saving(dest, self.job["root"], info.size, out_size)
        saving = 100 * (1 - out_size / info.size)
        self.detail["result"] = {"encoder": "", "config": "video copied", "video": "copied", "saving_pct": round(saving, 1)}
        self.db.update_job(self.job["id"], status="done", progress=1, output_size=out_size, output_path=dest, detail=self.detail,
                           message=f"Verified, {saving:.0f}% smaller (video copied, audio converted)", finished=time.time())
        return True

    def _check_pictures(self, info: MediaInfo, check) -> None:
        """Every picture the source stores is in the output: the source's video packets against the output's pictures.

        The frame count check cannot see a picture the decoder never gave: it holds the output against what
        the source decoded to, and a GPU decoder says nothing when it gives no picture. Without this check
        such an output passed, and in replace mode its original was deleted. No row is written when the
        encode ran without its packet listings (an ffmpeg build that refuses them).
        """
        found = self._pictures
        if not found:
            return
        packets, pictures = found["source"], found["output"]
        short = health.pictures_short(packets, pictures, info)
        if packets - pictures <= PICTURES_ALLOWED:
            check("pictures", True, f"{pictures:,} in the output for the source's {packets:,}" + (
                f" ({found['empty']:,} more entries of the source hold no picture: \"show the last picture again\")" if found.get("empty") else "") + (
                f" ({found['unshown']:,} more are stored in the source outside what it presents: its edit list leaves them out, so no player shows them)"
                if found.get("unshown") else ""))
            if found.get("empty") or found.get("unshown"):
                self.detail["pictures"] = found
            return
        self.detail["pictures"] = found
        if not short:
            check("pictures", True, f"{pictures:,} in the output; the source stores them in {packets:,} packets, more than one for a picture, "
                                    "so the count is held to its length and frame rate instead")
            return
        missing = found.get("missing", short)
        leading = min(found.get("leading", 0), LEADING_ALLOWED)
        said = f"{missing:,} of the source's {packets:,} pictures are not in the output{_missing_where(found)}"
        if leading:
            said += f" ({found['leading']:,} of them before the first picture that can be shown)"
        if missing - leading <= PICTURES_ALLOWED:
            check("pictures", True, said + "; no player can show those")
        elif self.s["damaged_sources"] == "convert" and not self.test:
            check("pictures", True, said + ": the decoder gave no picture for them. Converted all the same, on your setting for damaged sources")
        else:
            check("pictures", False, said + ": the decoder gave no picture for them, so the output would be the file without them. "
                                            "A Thorough health check of the file counts them and names damaged data where it finds any")

    def _finish_test(self, info: MediaInfo, out_size: int, cand: Candidate, q: float, score) -> None:
        """Record what a full test encode achieved, then discard the output, or keep it when the test is from an import list."""
        saving = 100 * (1 - out_size / info.size)
        self.detail["result"] = {"encoder": cand.encoder, "config": cand.label, "q": whole(q),
                                 "vmaf_mean": round(score.mean, 2), "vmaf_p1": round(score.p1, 2), "saving_pct": round(saving, 1),
                                 "target": self.s.get("vmaf_target"), "floor": self.s.get("vmaf_floor")}
        dest, fate = "", "Output discarded"
        if self.keep:
            dest = self._destination()
            self.report("finalizing", 0, "Moving the output into the output folder")
            self._keep_output(info.path, dest)
            # A test does not stop where a conversion would have left the file alone: say so, since the output is looked at.
            minimum = float(self.s["min_savings_pct"])
            would = ("kept the original: the output is not smaller than the source" if out_size >= info.size
                     else f"skipped this file: the saving is below the {minimum:g}% minimum" if saving < minimum else "")
            self.detail["result"]["kept"] = dest
            fate = "Output kept"
            if would:
                self.detail["result"]["a_conversion_would_have"] = would
                fate += f"; a conversion would have {would}"
        else:
            os.remove(self.temp_out)
            self.temp_out = ""
        self.db.update_job(self.job["id"], status="done", progress=1, output_size=out_size, output_path=dest, detail=self.detail,
                           finished=time.time(),
                           message=f"Test (full): verified, {saving:.0f}% saving at q {fmt_q(q)}, VMAF {score.mean:.1f}. {fate}")

    def _keep_output(self, src: str, dest: str) -> None:
        """Move a kept test's verified output to its place in the output folder. The source is never moved, replaced or deleted."""
        try:
            st = os.stat(src)
        except OSError as exc:
            raise Failed(f"source disappeared during the test: {exc}")
        if st.st_size != self.job["source_size"] or abs(st.st_mtime - self.job["source_mtime"]) > 2:
            raise Failed("source changed during the test; output discarded")
        inside = os.path.realpath(self.s["output_dir"]).rstrip("/") + "/"
        if not os.path.realpath(dest).startswith(inside) or (os.path.exists(dest) and os.path.samefile(dest, src)):
            # Never outside the output folder and never over the source, whatever the profile and its runs are called.
            raise Failed("the kept output's place is outside the output folder or is the source itself; output discarded")
        try:  # ownership and permissions of the original, as a conversion's output has
            os.chmod(self.temp_out, st.st_mode & 0o7777)
            os.chown(self.temp_out, st.st_uid, st.st_gid)
        except OSError:
            pass
        os.replace(self.temp_out, dest)
        self.temp_out = ""

    def _encode_full(self, info: MediaInfo, cand: Candidate, q: float, plan: list[dict]) -> None:
        out_stats, src_stats = os.path.join(self.workdir, "encoded_packets.txt"), os.path.join(self.workdir, "source_packets.txt")

        def command(stats: bool, va) -> list[str]:
            # RETIME only on the encode after one whose frame times failed on equal picture times in the source (see equal_times)
            cmd = [*va.pre_input, *(RETIME if self._retime else []), "-i", info.path, "-map", f"0:{info.v_index}", "-map", "0:a?", "-map", "0:s?", "-map", "0:t?",
                   *[x for spec_ in info.excluded for x in ("-map", "-" + spec_)],  # tracks left out on the owner's choice
                   "-map_metadata", "0", "-map_chapters", "0", "-ignore_unknown", *self._prior]
            if va.filters:
                cmd += ["-vf", ",".join(va.filters)]
            # passthrough hands the encoder every picture with its own time. demux keeps those times in the source's
            # own time base: without it they are rounded to the grid of the labelled frame rate, which moves pictures
            # of a variable frame rate file by up to a frame (measured: 21 ms, and frames sharing one time).
            cmd += [*va.codec, "-fps_mode", "passthrough", "-enc_time_base:v", "demux"]
            cmd += audio.ffmpeg_args(plan) if plan else []
            cmd += ["-c:s", "copy"]
            for pos, sub in enumerate(info.subtitles):
                if sub["codec"] == "mov_text":  # MP4 timed text has no Matroska form
                    cmd += [f"-c:s:{pos}", "srt"]
            # each track's own marks, stated: left to itself ffmpeg marks a first track default that the source did not mark
            cmd += ["-c:t", "copy", *disposition_args(info), "-metadata", f"{TAG_MARKER}={__version__}"]
            retagged = [("v:0", True)] + [(f"a:{a['position']}", a["action"] != "copy") for a in plan]
            for spec_, changed in retagged:
                if changed:
                    for tag in STALE_TAGS:
                        cmd += [f"-metadata:s:{spec_}", f"{tag}="]
            if stats:  # size and time of every encoded video packet, for the output's average and peak bitrate
                cmd += ["-stats_mux_pre:v:0", out_stats, "-stats_mux_pre_fmt:v:0", "{t} {size} {pts} {tb}"]
                for pos, path in self._audio_stats.items():  # and of every converted audio packet, to match against the checked track
                    cmd += [f"-stats_mux_pre:a:{pos}", path, f"-stats_mux_pre_fmt:a:{pos}", "{pts} {size}"]
            # passthrough: a track is marked default only when the source marked it, instead of the muxer guessing
            cmd += ["-max_muxing_queue_size", "4096", "-default_mode", "passthrough", "-f", "matroska", self.temp_out]
            if stats:
                # A second output that only counts: the source's video packets, copied to nowhere. Their sizes
                # add up to what the video stream really takes in the file, whatever its header says.
                # (The packet figures above exist only for encoded streams, so this one is a packet listing.)
                cmd += ["-map", f"0:{info.v_index}", "-c", "copy", "-bsf:v", SOURCE_LISTING_ORDER, "-f", "framecrc", src_stats]
            return cmd

        self._out_rates, self._encoded_packets, self._frame_times, self._pictures = {}, 0, None, None
        self._audio_stats = {a["position"]: os.path.join(self.workdir, f"audio_{a['position']}_encoded.packets")
                             for a in plan if a["action"] != "copy" and a.get("packets")}

        # The bar, the time left and "how far did it get" count the pictures written, not ffmpeg's clock: that
        # clock follows the track furthest behind, and a subtitle track with no line yet holds it at nothing.
        count = dict(frames=self._decoded_frames or info.frames or 0, rate=info.fps or 0.0)

        def encode(va) -> tuple[dict, ErrorLines]:
            errors = ErrorLines()
            try:
                return run_ffmpeg(command(self._extra_stats, va), duration=info.duration, on_progress=self._stage_progress,
                                  cancel=self.cancel, errors=errors, **count), errors
            except Stalled:
                raise
            except ToolError as exc:
                self._still_there()
                if not self._extra_stats or errors.position > 0 or errors.frames > 0 or info.gpu_frames:
                    raise
                # It failed before the first picture: perhaps this ffmpeg build refuses the extra figures. Once more without them.
                log.warning("Job %d: the encode failed at once with the bitrate figures switched on (%s); trying without them",
                            self.job["id"], ((exc.stderr or "").strip().splitlines() or [str(exc)])[-1][:200])
                self._extra_stats = False
                errors = ErrorLines()
                return run_ffmpeg(command(False, va), duration=info.duration, on_progress=self._stage_progress,
                                  cancel=self.cancel, errors=errors, **count), errors

        va = video_args(cand, q, info, measuring=self.measuring)
        try:
            with encoding(on_cpu=not frames_on_gpu(cand, info)):
                ran, errors = encode(va)
        except Stalled:
            raise
        except ToolError as exc:
            self._still_there()
            if not info.gpu_frames:
                raise
            # Frames kept on the GPU: a source this card cannot decode, or one that changes on the way, fails
            # there. The path through memory handles those, and hands the encoder the same pictures.
            why = named_reason(exc.stderr, str(exc), (info.path,))
            log.warning("Job %d: the encode with its frames kept on the GPU failed (%s); encoding again with the frames passed through memory",
                        self.job["id"], why)
            info.gpu_frames = False
            self.detail.setdefault("decode", {})["encode_frames"] = f"through memory, after the encode on the GPU's own frames failed: {why}"
            va = video_args(cand, q, info, measuring=self.measuring)
            with encoding(on_cpu=True):
                ran, errors = encode(va)
        self._decoded_frames = int(ran.get("frames") or 0)
        if ran.get("stalls"):
            self.warn("stall", "The full encode stopped making progress once and was started again; the second run finished.")
        if self._extra_stats:
            self._read_packet_stats(info, out_stats, src_stats)
        self._source_read(errors, hardware_decode="-hwaccel" in va.pre_input)

    def _read_packet_stats(self, info: MediaInfo, out_stats: str, src_stats: str) -> None:
        """Turn the per-packet figures of a full encode into the output's bitrates and the source's real video bitrate."""
        try:
            with open(out_stats, errors="replace") as fh:
                rows = []
                out_times: list[float] | None = []
                for line in fh:
                    parts = line.split()
                    try:
                        rows.append((float(parts[0]), int(parts[1])))
                    except (ValueError, IndexError):
                        continue
                    try:  # the exact time: "{t}" is printed with six digits, too coarse late in a long file
                        num, _, den = parts[3].partition("/")
                        out_times.append(int(parts[2]) * int(num) / int(den))
                    except (ValueError, IndexError, ZeroDivisionError, AttributeError):
                        out_times = None
            self._out_rates = quality._profile(rows)
            self._encoded_packets = len(rows)
            source_bytes, sizes, src_times, base = source_listing(src_stats)
            source_packets = len(sizes)
            src_seconds = [t * base for t in src_times] if src_times and base > 0 else None
            empty = 0
            if info.codec == "mpeg4" and source_packets - len(rows) > PICTURES_ALLOWED:
                # Entries that say "show the last picture again" hold no picture. The pictures the stream really
                # holds are counted from the stream itself; when that cannot be done the packets stay the measure.
                held = mpeg4.coded_pictures(info.path, info.v_index, sizes, self.cancel)
                if held and held.count(0):
                    empty = held.count(0)
                    if src_seconds and len(src_seconds) == len(held):
                        # An empty entry has a time and no picture. Where two pictures share a packet the empty entry
                        # after it carries the second one's time, so there every time stays.
                        src_seconds = src_seconds if max(held) > 1 else [t for t, n in zip(src_seconds, held) if n]
                    source_packets = sum(held)
                    log.info("Job %d: %d of the source's %d video entries hold no picture (\"show the last picture again\"); "
                             "it holds %d pictures", self.job["id"], empty, len(held), source_packets)
            unshown = 0
            if not empty and source_packets - len(rows) > PICTURES_ALLOWED:
                # Packets the file itself leaves out of what it presents (an edit list that starts after stored
                # pictures) are no pictures to lose: they are taken out of the count and of the times.
                outside = outside_presentation(info.path, info.v_index, source_packets)
                if outside:
                    unshown, gone = len(outside), set(outside)
                    if src_seconds and len(src_seconds) == source_packets:
                        src_seconds = [t for i, t in enumerate(src_seconds) if i not in gone]
                    source_packets -= unshown
                    log.info("Job %d: %d of the source's %d video packets lie outside what the file presents (its edit list leaves "
                             "them out); it presents %d pictures", self.job["id"], unshown, source_packets + unshown, source_packets)
            self._frame_times = frame_times(out_times, src_seconds)
            if source_packets:
                self._pictures = {"source": source_packets, "output": len(rows)}
                if empty:
                    self._pictures["empty"] = empty
                if unshown:
                    self._pictures["unshown"] = unshown
                if source_packets - len(rows) > PICTURES_ALLOWED:
                    self._pictures.update(missing_pictures(out_times, src_seconds) or {})
        except OSError:
            return
        finally:
            for path in (out_stats, src_stats):
                if os.path.exists(path):
                    os.remove(path)
        if source_bytes <= 0 or info.duration <= 0:
            return
        measured = int(source_bytes * 8 / info.duration)
        self.detail["source"]["video_bitrate_measured"] = measured
        assumed = info.video_bitrate
        if assumed and abs(measured - assumed) > 0.10 * measured:
            basis = "worked out from the file's size" if info.video_bitrate_derived else "stated in the file's header"
            self.warn("bitrate_mismatch", f"The app worked with a video bitrate of {assumed / 1e6:.2f} Mb/s ({basis}); reading the whole file "
                      f"measured {measured / 1e6:.2f} Mb/s. Size and saving predictions for this file were off by that much.",
                      {"assumed": assumed, "measured": measured, "stated": info.video_bitrate_stated or None, "derived": info.video_bitrate_derived})

    def _source_read(self, errors: ErrorLines, hardware_decode: bool) -> None:
        """Act on what the decoder reported while the whole source was read for the encode."""
        if hardware_decode:
            # A hardware decoder conceals damage without reporting it, and what it does print is
            # about the hardware. Its silence proves nothing and its messages are not about the file.
            self.detail["source_health"] = {"depth": "conversion", "decoder": "hardware", "verdict": "unknown", "damage": [], "timestamps": [],
                                            "notes": [], "summary": "Not checked during the encode: the GPU decoder does not report damaged data"}
            return
        report = health.during_conversion(errors, "software")
        self.detail["source_health"] = report or {"depth": "conversion", "decoder": "software", "verdict": "healthy", "damage": [], "timestamps": [],
                                                  "notes": [], "summary": "Healthy: the decoder reported nothing while reading the whole file"}
        if report and report["verdict"] == "damaged":
            log.warning("Job %d source is damaged: %s", self.job["id"], report["summary"])
            if self.s["damaged_sources"] != "convert" and not self.test:
                raise Skip("Source is damaged; original kept so the damage is not encoded into a new file. "
                           + report["summary"].split(": ", 1)[1])

    def _finalize(self, info: MediaInfo, dest: str, out_size: int, cand: Candidate, q: float, score) -> None:
        self.report("finalizing", 0, "Moving output into place")
        self._place(info.path, dest)
        src = info.path
        # Record both names so neither the output nor (in folder mode) the untouched source is analyzed again.
        self.db.ledger_put(dest, "converted", "", __version__)
        if os.path.exists(src) and os.path.abspath(src) != os.path.abspath(dest):
            self.db.ledger_put(src, "converted", f"output at {dest}", __version__)
        self.db.record_saving(dest, self.job["root"], info.size, out_size)
        self.detail["result"] = {"encoder": cand.encoder, "config": cand.label, "q": whole(q),
                                 "vmaf_mean": round(score.mean, 2), "vmaf_p1": round(score.p1, 2),
                                 "saving_pct": round(100 * (1 - out_size / info.size), 1),
                                 # what the scores were held to, so the details can say so after the settings change
                                 "target": self.s.get("vmaf_target"), "floor": self.s.get("vmaf_floor")}
        self.db.update_job(self.job["id"], status="done", progress=1, output_size=out_size, output_path=dest,
                           message=f"Verified, {100 * (1 - out_size / info.size):.0f}% smaller", detail=self.detail,
                           finished=time.time())

    def _backup_as_set_now(self) -> None:
        """Use the backup folder as Settings has it at this moment, not as it was when this file started.

        A job copies the settings when it starts and can run for hours. A backup folder chosen in that time
        must be used, or the original is deleted although a folder is set. Of the two values a named folder
        always wins: the folder set now, otherwise the one the job started with.
        """
        if self.test or self.s["output_mode"] != "replace":
            return
        try:
            now = str(self.db.settings().get("backup_dir") or "").strip()
        except Exception:
            return
        if now and now != self.s["backup_dir"]:
            log.info("Job %s: the backup folder was changed while the file was in work; using the folder set now", self.job["id"])
            self.s["backup_dir"] = now

    def _place(self, src: str, dest: str) -> None:
        """Move the finished temp file to its destination: the output folder, or over the original."""
        try:
            st = os.stat(src)
        except OSError as exc:
            raise Failed(f"source disappeared during conversion: {exc}")
        if st.st_size != self.job["source_size"] or abs(st.st_mtime - self.job["source_mtime"]) > 2:
            raise Failed("source changed during conversion; output discarded")
        try:  # keep ownership and permissions of the original
            os.chmod(self.temp_out, st.st_mode & 0o7777)
            os.chown(self.temp_out, st.st_uid, st.st_gid)
        except OSError:
            pass
        # The original's date plus one minute (vc/filedates.py), set while the file still has its temporary name:
        # the record of processed files is written from the file in place and so holds this date.
        dated = filedates.stamp(self.temp_out, st)
        self.detail["file_date"] = {"set": dated, "source": st.st_mtime} if dated else {"left": "failed"}
        self._backup_as_set_now()
        self._check_places()  # again, now: the folder may have gone or the name been taken while this file was in work
        self._placing = True   # from here on the app itself moves the original: its absence is no longer "the file is gone"
        # Where the original is afterwards, for the side-by-side player (compare.pair): "" when it was not kept.
        if self.s["output_mode"] == "replace":
            backup = self.s["backup_dir"]
            if backup:
                # Below the backup folder as below the media folder, and never over a backup that is already there.
                target = folders.free_name(os.path.join(backup, self._below(src)))
                folders.make(os.path.dirname(target), os.path.dirname(src))
                try:
                    shutil.move(src, target)
                except OSError as exc:
                    if os.path.exists(src) and os.path.lexists(target):  # a copy to other storage that broke off
                        try:
                            os.remove(target)
                        except OSError:
                            pass
                    raise Failed(f"The original could not be moved to the backup folder ({exc.strerror or exc}). It was not replaced.", remember=False)
                try:
                    os.replace(self.temp_out, dest)
                except OSError:
                    shutil.move(target, src)  # the new file could not take its place: the original goes back
                    raise
                self.detail["original"] = {"replaced": True, "path": target}
                # The record of what the app itself backed up: only these are ever cleaned up by age (vc/storage.py).
                # The files are in place by now, so a record that cannot be written must not fail the job:
                # without it the backup is simply never cleaned up by age.
                try:
                    self.db.backup_put(target, src, dest, self.job["id"])
                except sqlite3.Error as exc:
                    log.warning("Job %d: the backup %s could not be noted for the automatic clean-up (%s); it is kept until deleted by hand",
                                self.job["id"], quote(target), exc)
            else:
                os.replace(self.temp_out, dest)  # atomic when the name is unchanged
                if os.path.abspath(dest) != os.path.abspath(src):
                    os.remove(src)
                self.detail["original"] = {"replaced": True, "path": ""}
        else:
            os.replace(self.temp_out, dest)
            self.detail["original"] = {"replaced": False, "path": src}
        self.temp_out = ""


class HealthCheck(Pipeline):
    """A health check job: read or decode the whole file, report, and repair container faults when asked to."""

    def _run(self) -> None:
        options, path = self.job["options"], self.job["path"]
        depth = "thorough" if options.get("check_depth") == "thorough" else "quick"
        self.report("analyzing", 0, "Reading source")
        self._still_there()
        try:
            info = probe(path)
        except Exception as exc:
            self._still_there()
            # The tool's own last words say why, where it gave any ("Invalid data found when processing input"); without the file's path.
            said = ((getattr(exc, "stderr", "") or "").strip().splitlines() or [""])[-1].replace(path, "").strip(" :")
            report = {"depth": depth, "verdict": "unreadable", "damage": [{"message": (said or str(exc))[:300], "count": 1, "near": None}],
                      "timestamps": [], "notes": []}
            report["summary"] = health.describe(report)
            self.detail["health"] = report
            self.db.update_job(self.job["id"], status="done", progress=1, message=report["summary"], detail=self.detail, finished=time.time())
            return
        self.detail["source"] = source_facts(info)
        self._take_encode_place()  # a full decode is as heavy as an encode; one at a time
        self.report("verifying", 0, "Decoding the whole file" if depth == "thorough" else "Reading every packet")
        report = health.check(info, depth, self.cancel, self._stage_progress)
        self.detail["health"] = report
        dest, size = "", 0
        if report["verdict"] == "repairable" and options.get("check_repair"):
            dest = self._destination()
            self._check_places()
            self.temp_out = self._temp_path(dest)
            self.report("finalizing", 0, "Rewriting the file without re-encoding")
            rows = health.repair(info, self.temp_out, depth, self.cancel, self._stage_progress)
            self.detail["checks"] = rows
            if all(r["ok"] for r in rows):
                size = os.path.getsize(self.temp_out)
                self._place(path, dest)
                report["verdict"] = "repaired"
                report["summary"] = health.describe(report)
            else:
                failed = ", ".join(r["name"] for r in rows if not r["ok"])
                report["summary"] += f". A repair was written but did not pass its checks ({failed}); original kept"
                dest = ""
        self.db.update_job(self.job["id"], status="done", progress=1, message=report["summary"], detail=self.detail,
                           output_path=dest, output_size=size, finished=time.time())
