"""Audio handling plans.

Modes
  copy         every track is copied bit for bit (default)
  auto         decided per file: the transparent plan is applied when it saves at
               least the configured share of the file, otherwise every track is copied
  lossless     PCM tracks are packed as FLAC (bit-exact), everything else copied
  transparent  lossless tracks without object audio are encoded to high-bitrate Opus

Rules that keep features intact: tracks carrying Atmos or DTS:X are always
copied, already-lossy tracks are always copied, and channel layouts and
sample rates that Opus cannot represent exactly are copied.
"""
from __future__ import annotations

from .probe import AudioStream, MediaInfo
from .tools import FFPROBE, ToolError, run

OPUS_BITRATE = {1: 96_000, 2: 160_000, 6: 384_000, 8: 512_000}
OPUS_LAYOUT = {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}
FLAC_FROM_PCM_RATIO = 0.60  # typical FLAC size relative to PCM; estimate only


def _bitrate(a: AudioStream, info: MediaInfo) -> int:
    if a.bitrate:
        return a.bitrate
    if a.codec.startswith("pcm_"):
        bits = 24 if "24" in a.codec else 32 if "32" in a.codec else 16
        return a.sample_rate * a.channels * bits
    return 0


def plan(info: MediaInfo, mode: str) -> list[dict]:
    """Per-track action with estimated bytes saved."""
    actions = []
    for pos, a in enumerate(info.audio):
        src_rate = _bitrate(a, info)
        act = {"position": pos, "codec": a.codec, "title": a.title, "language": a.language,
               "channels": a.channels, "action": "copy", "reason": "", "saved_bytes": 0, "args": ["copy"],
               # what the track takes in the file, as far as its bitrate is known (0 = unknown)
               "source_bytes": int(src_rate / 8 * info.duration)}
        is_pcm = a.codec.startswith("pcm_")
        float_pcm = is_pcm and ("f32" in a.codec or "f64" in a.codec)
        if a.object_audio:
            act["reason"] = "object audio (Atmos or DTS:X) is always copied"
        elif not a.lossless:
            act["reason"] = "already lossy"
        elif mode == "transparent" and a.channels in OPUS_BITRATE and a.sample_rate in (44100, 48000):
            target = OPUS_BITRATE[a.channels]
            if src_rate and src_rate <= target * 1.25:
                act["reason"] = "source bitrate already low"
            else:
                act.update(action="opus", reason=f"lossless to Opus {target // 1000} kb/s",
                           args=["libopus", str(target), OPUS_LAYOUT[a.channels]],
                           saved_bytes=int(max(0, src_rate - target) / 8 * info.duration))
        elif mode in ("lossless", "transparent") and is_pcm and not float_pcm and a.channels <= 8:
            act.update(action="flac", reason="PCM to FLAC, bit-exact", args=["flac"],
                       saved_bytes=int(src_rate * (1 - FLAC_FROM_PCM_RATIO) / 8 * info.duration))
        elif mode == "copy":
            act["reason"] = "audio mode is copy"
        else:
            act["reason"] = "no exact representation in the target codec"
        actions.append(act)
    return actions


def _windows(duration: float, count: int = 3) -> tuple[str, float]:
    """ffprobe read intervals spread over a file, and the seconds they cover."""
    if duration < 90:
        return "0%+60", min(60.0, max(duration, 0.0))
    places = (0.15, 0.5, 0.8) if count == 3 else [(i + 0.5) / count for i in range(count)]
    return ",".join(f"{duration * f:.0f}%+20" for f in places), 20.0 * len(places)


def _measured_seconds(packets: list[tuple[float | None, float | None]]) -> float:
    """The time a track's listed packets cover: their durations, or, where a packet states none, the time from
    the first to the last packet of each window (TrueHD in Matroska: 1,200 packets a second, none with a duration)."""
    stated = [d for _, d in packets if d]
    if len(stated) >= 0.9 * len(packets):
        return sum(stated)
    times = sorted(t for t, _ in packets if t is not None)
    runs, start, last = 0.0, None, None
    for t in times:
        if start is None or t - last > 5:   # a new window
            runs += (last - start) if start is not None else 0.0
            start = t
        last = t
    if start is not None:
        runs += last - start
    # the last packet of each window is counted in the bytes and not in the time: a thousandth of the total
    return runs


def measure_missing_bitrates(info: MediaInfo) -> None:
    """Fill in the bitrate of the audio and subtitle tracks the container does not state.

    Many files carry no per-track bitrate (no stream field, no BPS tag). Packet sizes are read from
    20-second windows, which takes about a second and is close enough to decide whether re-encoding
    the audio is worthwhile and how much of the file its video really is. Lossless audio is read on its
    own, as before. Subtitle tracks and other audio are read only when the video bitrate was worked out
    from the file's size: everything not known to be something else had been counted as video there
    (dozens of picture subtitle tracks made a film's video look about a fifth larger than it was).
    """
    windows, _ = _windows(info.duration)
    for pos, a in enumerate(info.audio):
        if a.bitrate or a.codec.startswith("pcm_") or not (a.lossless or info.video_bitrate_derived):
            continue
        try:
            out = run([FFPROBE, "-v", "error", "-select_streams", str(a.index), "-read_intervals", windows,
                       "-show_entries", "packet=pts_time,duration_time,size", "-of", "csv=p=0", info.path], timeout=120).stdout
        except (ToolError, OSError, TimeoutError):
            continue
        size, packets = 0.0, []
        for line in out.splitlines():
            parts = line.split(",")   # pts_time, duration_time, size: ffprobe's own order
            try:
                size += float(parts[2])
            except (IndexError, ValueError):
                continue
            number = lambda text: float(text) if text.replace(".", "", 1).replace("-", "", 1).isdigit() else None
            packets.append((number(parts[0]), number(parts[1])))
        seconds = _measured_seconds(packets)
        if seconds > 1:
            a.bitrate = int(size * 8 / seconds)
            if info.video_bitrate_derived:  # that estimate had counted this track as video
                info.video_bitrate = max(0, info.video_bitrate - a.bitrate)
    if info.video_bitrate_derived and info.subtitles_unsized:
        # Subtitles come now and then, so more windows are read, all tracks in one pass. A window ends at the
        # first packet past it, and only these tracks' packets are looked at.
        windows, seconds = _windows(info.duration, 6)
        try:
            out = run([FFPROBE, "-v", "error", "-select_streams", "s", "-read_intervals", windows,
                       "-show_entries", "packet=stream_index,size", "-of", "csv=p=0", info.path], timeout=300).stdout
        except (ToolError, OSError, TimeoutError):
            return
        size = 0.0
        for line in out.splitlines():
            parts = line.split(",")
            try:
                if int(parts[0]) in info.subtitles_unsized:
                    size += float(parts[1])
            except (IndexError, ValueError):
                continue
        if seconds > 1:
            measured = int(size * 8 / seconds)
            info.subtitle_bitrate += measured
            info.subtitles_unsized = []
            info.video_bitrate = max(0, info.video_bitrate - measured)


def resolve(info: MediaInfo, mode: str, threshold_pct: float) -> tuple[list[dict], str]:
    """The plan to apply to this file, and a one-line note when the mode decided per file."""
    if mode != "auto":
        return plan(info, mode), ""
    wanted = plan(info, "transparent")
    saved = sum(a["saved_bytes"] for a in wanted)
    pct = 100 * saved / info.size if info.size else 0.0
    if saved and pct >= threshold_pct:
        return wanted, f"Automatic: lossless tracks re-encoded, saving about {pct:.1f}% of the file (threshold {threshold_pct:g}%)"
    kept = plan(info, "copy")
    for act in kept:
        if act["reason"] == "audio mode is copy":
            act["reason"] = "saving is below the automatic threshold"
    return kept, f"Automatic: audio copied, the possible saving of {pct:.1f}% is below the {threshold_pct:g}% threshold"


def estimate(info: MediaInfo) -> dict:
    """Savings each mode would give, as bytes and as a share of the file."""
    out = {}
    for mode in ("lossless", "transparent"):
        saved = sum(a["saved_bytes"] for a in plan(info, mode))
        out[mode] = {"saved_bytes": saved, "saved_pct": round(100 * saved / info.size, 1) if info.size else 0.0}
    return out


def ffmpeg_args(actions: list[dict]) -> list[str]:
    args: list[str] = []
    for act in actions:
        i = act["position"]
        kind = act["args"][0]
        if kind == "copy":
            args += [f"-c:a:{i}", "copy"]
        elif kind == "flac":
            args += [f"-c:a:{i}", "flac", f"-compression_level:a:{i}", "8"]
        elif kind == "libopus":
            _, rate, layout = act["args"]
            args += [f"-c:a:{i}", "libopus", f"-b:a:{i}", rate, f"-filter:a:{i}", f"aformat=channel_layouts={layout}"]
    return args
