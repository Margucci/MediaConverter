"""Is a source file intact, and can a fault be repaired?

Three places use this:

  * Every conversion. Error lines the decoder printed while the whole source was read
    are kept and classified. A re-encode hides damaged picture or sound data for good:
    the decoder conceals it, the result is encoded into the new file, and the quality
    check passes because it compares against the same damaged source.
  * The quick check. Every packet is read without decoding. Finds truncated files and
    faults in the container.
  * The thorough check. Video and audio are decoded in full on the CPU. Finds damaged
    data inside the streams. Hardware decoders conceal damage without reporting it, so
    this check never uses one.

Faults fall in two groups. Timestamp and index faults live in the container: writing the
same streams into a new file repairs them, and nothing is re-encoded. Damaged or missing
data cannot be repaired from the file itself; such a file is reported so it can be replaced.
"""
from __future__ import annotations

import os
import re
import time

from . import mpeg4
from .probe import MediaInfo, disposition_args, probe
from .tools import FFPROBE, ErrorLines, ToolError, run, run_ffmpeg

# Faults a new container fixes.
TIMESTAMPS = re.compile(
    r"non[- ]monoton|DTS \S+ .*out of order|invalid dts|invalid pts|pts has no value|Timestamps are unset|"
    r"timestamp discontinuity|Invalid timestamps|Packet with invalid duration|Unknown-sized element|"
    r"pts \(\S+\) < dts \(\S+\)", re.I)
# Messages decoders also print for streams that play correctly: a recording that starts in the
# middle of a group of pictures, or an encoder that broke a rule decoders tolerate.
MINOR = re.compile(
    r"mmco: unref short failure|co located POCs unavailable|number of reference frames|"
    r"reference picture missing during reorder|Missing reference picture|illegal short term buffer state|"
    r"Could not find ref with POC|Increasing reorder buffer|unknown SEI|SEI type \d+|"
    r"Skipping invalid undecodable NALU|Application provided duration|Last message repeated|"
    # A track ffmpeg could not size up in its opening read: a picture subtitle track whose first picture comes
    # later in the file. The second pattern is that same notice's second line, which carries no level of its own.
    r"Could not find codec parameters for stream|Consider increasing the value for the 'analyzeduration'", re.I)
# While a file is being converted the same stream of messages also carries the encoder's and
# the muxer's. Only lines that come from reading or decoding the source count.
FROM_SOURCE = re.compile(
    r"^\[(in#|[vas]ist#|dec:|(h264|hevc|mpeg4|mpeg2video|mpeg1video|vc1|av1|libdav1d|vp9|vp8|ac3|eac3|aac|dca|truehd|mlp|"
    r"mp3|mp3float|mp2|vorbis|wmv\d|wmav\d|msmpeg4\w*|matroska,webm|mov,mp4,m4a,3gp,3g2,mj2|avi|mpegts|mpeg|asf|flv|ogg|NULL) @)|"
    r"Truncating packet|Error while decoding|corrupt|Invalid data found|File ended prematurely|"
    r"Error submitting packet to decoder|Decoding error", re.I)
ADDRESS = re.compile(r" @ 0x[0-9a-f]+")
LEVEL = re.compile(r"\[(error|warning|fatal|panic)\] ")
CORRUPT = re.compile(r"corrupt", re.I)
# The checks ask ffmpeg for warnings too, with each line's level shown: timestamp faults and
# packets the container flags as corrupt are only warnings when nothing is being decoded.
VERBOSITY = ["-v", "level+warning"]
# Matroska stores one time for each picture, the time it is shown. The decode time a copy needs is made up
# by ffmpeg, and for a file that opens with a keyframe stored ahead of pictures shown before it the made-up
# ladder overtakes the true time of an opening picture: the copy then reports "non monotonically increasing
# dts" or "pts < dts" for a file whose pictures are all where they belong. So in such containers the check
# numbers the video packets itself instead; sound and subtitle packets keep their stored times.
NO_DECODE_TIMES = ("matroska", "webm")
VIDEO_ORDER = ["-bsf:v", "setts=pts=PTS:dts=N-1000000000000"]
# TrueHD and MLP hold 1,200 packets a second and Matroska stores whole milliseconds, so two packets in a row
# carry the same time. The discarded output calls every such pair a fault ("non monotonically increasing dts
# ... 7 >= 7": hundreds of "timestamp faults", over a million lines and several times the run time on a film). The
# copy doubles these tracks' time unit and puts the second packet of a pair half a step later: equal times
# pass, a time that really falls back is still reported.
PACKED_AUDIO = ("truehd", "mlp")
EQUAL_TIMES_APART = "setts=time_base=1/2000:pts=PTS*2+eq(DTS\\,PREV_INDTS):dts=DTS*2+eq(DTS\\,PREV_INDTS)"
# What earlier versions (to 0.13.1) counted as damage and is none: the second line of the notice above, and
# a timing complaint of the copy's own making. A verdict that rests on these alone was wrong.
NOT_DAMAGE = re.compile(r"Consider increasing the value for the 'analyzeduration'|pts \(\S+\) < dts \(\S+\)", re.I)
NUMBERS = re.compile(r"\b(0x[0-9a-f]+|\d+)\b")
VERDICTS = {"healthy": "Healthy", "repairable": "Repairable", "repaired": "Repaired", "damaged": "Damaged", "unreadable": "Unreadable"}


def clock(seconds: float) -> str:
    seconds = int(max(0, seconds))
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def classify(errors: ErrorLines, source_only: bool = False, timed: bool = True) -> dict:
    """Sort collected error lines into damage, timestamp faults and minor notes.

    Lines that differ only in numbers are counted as one finding, with the first time seen.
    """
    groups: dict[str, dict[str, dict]] = {"damage": {}, "timestamps": {}, "notes": {}}
    carried = None   # the level of the message a line without one belongs to
    for position, raw in errors.lines:
        found = LEVEL.search(raw)
        # ffmpeg writes a message of several lines with one call: only its first line carries the level.
        # A line without one, after a line that had one, is the rest of that message and has its level.
        level = carried = found.group(1) if found else carried
        if source_only and not FROM_SOURCE.search(raw):
            continue
        line = LEVEL.sub("", ADDRESS.sub("", raw)).strip()
        kind = "notes" if MINOR.search(line) else "timestamps" if TIMESTAMPS.search(line) else "damage"
        if level == "warning" and (kind == "notes" or (kind == "damage" and not CORRUPT.search(line))):
            continue  # other warnings are routine
        entry = groups[kind].setdefault(NUMBERS.sub("#", line), {"message": line, "count": 0, "near": round(position, 1) if timed and position > 0 else None})
        entry["count"] += 1
    result = {kind: sorted(found.values(), key=lambda e: (e["near"] is None, e["near"] or 0))[:25] for kind, found in groups.items()}
    result["lines"] = errors.total
    return result


def wrongly_damaged(report: dict | None) -> bool:
    """True for a stored "damaged" verdict that rests only on lines that are no damage (see NOT_DAMAGE)."""
    damage = (report or {}).get("damage") or []
    return bool(report) and report.get("verdict") == "damaged" and bool(damage) and all(NOT_DAMAGE.search(e.get("message", "")) for e in damage)


def verdict(findings: dict) -> str:
    return "damaged" if findings["damage"] else "repairable" if findings["timestamps"] else "healthy"


def describe(report: dict) -> str:
    """One line for the job list."""
    count = lambda kind: sum(e["count"] for e in report.get(kind, []))
    plural = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"
    first = next((e for e in report.get("damage", []) if e.get("near") is not None), None)
    where = f", first near {clock(first['near'])}" if first else ""
    return {
        "healthy": "Healthy: no faults found" + (f" ({plural(count('notes'), 'minor note')})" if report.get("notes") else ""),
        "repairable": f"Repairable: {plural(count('timestamps'), 'timestamp fault')}, no damaged data",
        "repaired": "Repaired: rewritten without re-encoding, every track and packet accounted for",
        "damaged": f"Damaged: {plural(count('damage'), 'error')} in the file's data{where}. It cannot be repaired from this file; replace it",
        "unreadable": "Unreadable: " + unreadable_why(report),
    }[report["verdict"]]


def unreadable_why(report: dict) -> str:
    """Why a file could not be opened, in the tool's own words, without the tool's path or the file's."""
    said = next((str(e.get("message") or "") for e in report.get("damage", [])), "").strip()
    exited = re.search(r"exited with code (-?\d+)", said)
    if exited:   # "<path to ffprobe> exited with code 1": the tool refused the file and said no more
        return f"the file could not be opened (the reading tool ended with code {exited.group(1)})"
    return said[:160] if said else "the file could not be opened"


# Codecs that store pictures which are never shown as packets of their own.
HIDDEN_PICTURES = ("vp8",)


def pictures_short(packets: int, pictures: int, info: MediaInfo) -> int:
    """How many more video packets a file holds than pictures came of them, 0 when its storage explains the difference.

    One packet is one picture in nearly every file. Field-coded video stores a picture as two packets, and
    some codecs store pictures that are only built on; such a file is held to twice the count, or to the
    length and frame rate its header states, instead. A difference of a packet or two is not counted.
    """
    short = packets - pictures
    if short <= 2:
        return 0
    if info.interlaced or info.codec in HIDDEN_PICTURES or packets >= 1.5 * pictures:
        expected = info.duration * info.fps
        if abs(packets - 2 * pictures) <= max(4, 0.002 * packets) or (expected > 0 and abs(pictures - expected) <= max(2, 0.002 * expected)):
            return 0
    return short


def check(info: MediaInfo, depth: str = "quick", cancel=None, on_progress=None) -> dict:
    """Read the whole file and report what is wrong with it.

    quick reads every packet without decoding: truncation, container faults and timestamp order.
    thorough does that and then decodes video and audio in full on the CPU.
    """
    started = time.time()
    packets = ErrorLines()
    order = VIDEO_ORDER if info.v_index >= 0 and any(name in NO_DECODE_TIMES for name in (info.container or "").split(",")) else []
    for pos, track in enumerate(info.audio):
        if track.codec in PACKED_AUDIO:
            order = [*order, f"-bsf:a:{pos}", EQUAL_TIMES_APART]
    try:
        # Position and progress by the pictures copied: ffmpeg's clock follows the track furthest behind, and
        # a subtitle track whose last line comes early would end the count there (see run_ffmpeg).
        copied = run_ffmpeg([*VERBOSITY, "-i", info.path, "-map", "0:v?", "-map", "0:a?", "-map", "0:s?", "-c", "copy", *order, "-f", "null", "-"],
                            duration=info.duration, on_progress=on_progress if depth != "thorough" else None, cancel=cancel, errors=packets,
                            frames=info.frames or 0, rate=info.fps or 0.0)
    except ToolError as exc:
        copied = {}
        packets.add(f"[error] The file could not be read to the end ({exc})")   # our own line: it must not take a warning's level
    findings = classify(packets, timed=False)
    if depth == "thorough":
        decoded = ErrorLines()
        video = ["-map", f"0:{info.v_index}"] if info.v_index >= 0 else []
        shown: dict = {}
        try:
            # passthrough: the pictures written are the pictures decoded, none repeated or dropped to fit a frame rate
            shown = run_ffmpeg([*VERBOSITY, "-err_detect", "crccheck", "-i", info.path, *video, "-map", "0:a?", "-fps_mode", "passthrough",
                                "-f", "null", "-"], duration=info.duration, on_progress=on_progress, cancel=cancel, errors=decoded)
        except ToolError as exc:
            decoded.add(f"[error] Decoding error: the file could not be decoded to the end ({exc})")
        # Only what the demuxer and the decoders said. The discarded output has timestamp rules of its own.
        inside = classify(decoded, source_only=True)
        known = {NUMBERS.sub("#", e["message"]) for e in findings["damage"]}
        findings["damage"] = [e for e in inside["damage"] if NUMBERS.sub("#", e["message"]) not in known] + findings["damage"]
        findings["damage"].sort(key=lambda e: (e["near"] is None, e["near"] or 0))
        findings["notes"] += inside["notes"]
        findings["lines"] += inside["lines"]
        # Counted, not judged: a decoder can give no picture for a packet without a word (seen with pictures
        # whose data is labelled as something else). A conversion's verification decides by where they are.
        stored, pictures = int(copied.get("frames") or 0), int(shown.get("frames") or 0)
        unit = "video packets"
        if video and info.codec == "mpeg4" and stored - pictures > 2:
            # Entries that say "show the last picture again" hold no picture: the pictures are counted from the stream itself.
            held = mpeg4.pictures(info.path, info.v_index, cancel)
            if held and held["packets"] == stored and held["empty"]:
                findings["notes"].append({"message": f"{held['empty']:,} of the file's {stored:,} video entries hold no picture of their own "
                                                     "(\"show the last picture again\"), which is normal for this kind of file", "count": 1, "near": None})
                stored = held["pictures"]
                unit = "pictures"
        if video and stored and pictures and (lost := pictures_short(stored, pictures, info)):
            findings["notes"].append({"message": f"{lost:,} of the file's {stored:,} {unit} gave no picture when decoded", "count": 1, "near": None})
            findings["pictures"] = {"packets": stored, "decoded": pictures}
    if info.duration <= 0:
        findings["timestamps"].append({"message": "The file header holds no duration", "count": 1, "near": None})
    elif packets.position and packets.position < info.duration * 0.95 - 2:
        # Reported, not judged: some files declare a duration longer than their streams.
        findings["notes"].append({"message": f"Streams end at {clock(packets.position)}; the header says {clock(info.duration)}", "count": 1, "near": None})
    report = {"depth": depth, "verdict": verdict(findings), **findings, "seconds": round(time.time() - started, 1)}
    report["summary"] = describe(report)
    return report


def during_conversion(errors: ErrorLines, decoder: str) -> dict | None:
    """What a conversion's own read of the source showed. None when nothing was reported."""
    findings = classify(errors, source_only=True)
    if not (findings["damage"] or findings["timestamps"] or findings["notes"]):
        return None
    report = {"depth": "conversion", "decoder": decoder, "verdict": verdict(findings), **findings}
    report["summary"] = describe(report)
    return report


# repair ---------------------------------------------------------------------------

def remux_args(info: MediaInfo, out: str) -> list[str]:
    """The same streams, untouched, in a new Matroska file with timestamps and index written afresh."""
    cmd = ["-fflags", "+genpts", "-i", info.path, "-map", "0:v?", "-map", "0:a?", "-map", "0:s?", "-map", "0:t?",
           "-map_metadata", "0", "-map_chapters", "0", "-ignore_unknown", "-c", "copy"]
    for pos, sub in enumerate(info.subtitles):
        if sub["codec"] == "mov_text":  # MP4 timed text has no Matroska form
            cmd += [f"-c:s:{pos}", "srt"]
    # the tracks' own marks, stated: otherwise ffmpeg marks a first track default that the file did not mark
    return cmd + [*disposition_args(info), "-max_muxing_queue_size", "4096", "-default_mode", "passthrough", "-f", "matroska", out]


def packet_counts(path: str) -> dict[str, int]:
    """Packets per video and audio stream, in stream order within each kind: {"v0": 34560, "a0": 67500, ...}.

    A file with programs (a transport stream) has each stream listed twice by some ffprobe builds,
    once under its program and once on its own: a stream counts once, by its index.
    """
    out = run([FFPROBE, "-v", "error", "-count_packets", "-show_entries", "stream=index,codec_type,nb_read_packets",
               "-of", "csv=p=0", path], timeout=6 * 3600, check=False).stdout
    counts: dict[str, int] = {}
    seen = {"video": 0, "audio": 0}
    listed: set[str] = set()
    for line in out.splitlines():
        parts = [p for p in line.strip().split(",") if p]
        if len(parts) >= 3 and parts[0].isdigit() and parts[1] in seen and parts[-1].isdigit() and parts[0] not in listed:
            listed.add(parts[0])
            counts[f"{parts[1][0]}{seen[parts[1]]}"] = int(parts[-1])
            seen[parts[1]] += 1
    return counts


def compare(source: MediaInfo, output_path: str, depth: str = "quick", cancel=None) -> list[dict]:
    """Checks a repaired file must pass before it may stand in for its source."""
    out = probe(output_path)
    rows = []

    def row(name: str, ok: bool, detail: str):
        rows.append({"name": name, "ok": bool(ok), "detail": detail})

    row("Video", (out.codec, out.width, out.height, out.pix_fmt) == (source.codec, source.width, source.height, source.pix_fmt),
        f"{out.codec} {out.width}x{out.height} {out.pix_fmt}, source {source.codec} {source.width}x{source.height} {source.pix_fmt}")
    tracks = lambda info: [(a.codec, a.channels, "" if a.language in ("", "und") else a.language) for a in info.audio]
    row("Audio tracks", tracks(out) == tracks(source),
        f"{len(out.audio)} of {len(source.audio)}, same codecs, channels and languages")
    row("Subtitle tracks", len(out.subtitles) == len(source.subtitles), f"{len(out.subtitles)} of {len(source.subtitles)}")
    row("Attachments and chapters", (out.attachments, out.chapters) == (source.attachments, source.chapters),
        f"{out.attachments} attachments and {out.chapters} chapters, source {source.attachments} and {source.chapters}")
    before, after = packet_counts(source.path), packet_counts(output_path)
    row("Packets", bool(before) and before == after,
        "every video and audio packet carried over" if before and before == after else f"source {before}, output {after}")
    again = check(out, "quick", cancel)  # timestamp order is a property of the packets, so the packet pass decides
    row("Second check", again["verdict"] == "healthy", again["summary"])
    row("Duration", out.duration > 0 and (source.duration <= 0 or abs(out.duration - source.duration) <= max(2.0, 0.01 * source.duration)),
        f"{clock(out.duration)}" + (f", source {clock(source.duration)}" if source.duration > 0 else ", none in the source header"))
    return rows


def repair(info: MediaInfo, out: str, depth: str = "quick", cancel=None, on_progress=None) -> list[dict]:
    """Write the repaired file to `out` and return the checks it went through. The caller decides what replaces what."""
    os.makedirs(os.path.dirname(out), exist_ok=True)
    # By the pictures copied: ffmpeg's clock stands still while a subtitle track has no line yet (see run_ffmpeg).
    run_ffmpeg(remux_args(info, out), duration=info.duration, on_progress=on_progress, cancel=cancel,
               frames=info.frames or 0, rate=info.fps or 0.0)
    return compare(info, out, depth, cancel)
