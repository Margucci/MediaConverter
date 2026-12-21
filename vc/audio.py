"""Audio handling plans.

Modes
  copy         every track is copied bit for bit (default)
  lossless     PCM tracks are packed as FLAC (bit-exact), everything else copied
  transparent  lossless tracks without object audio are encoded to high-bitrate Opus

Rules that keep features intact: tracks carrying Atmos or DTS:X are always
copied, already-lossy tracks are always copied, and channel layouts and
sample rates that Opus cannot represent exactly are copied.
"""
from __future__ import annotations

from .probe import AudioStream, MediaInfo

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
               "channels": a.channels, "action": "copy", "reason": "", "saved_bytes": 0, "args": ["copy"]}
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
