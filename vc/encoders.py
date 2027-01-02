"""Encoder definitions and ffmpeg argument construction.

Every encoder is driven in a constant-quality mode with a single integer
quality parameter ("q", lower is better quality). The search in quality.py
finds the highest q that still meets the quality target.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .probe import MediaInfo

VAAPI_DEVICE = "/dev/dri/renderD128"


@dataclass(frozen=True)
class EncoderSpec:
    name: str        # ffmpeg encoder name
    codec: str       # hevc | av1
    vendor: str      # nvidia | intel | vaapi | cpu
    q_min: int       # best quality the search may use
    q_max: int       # worst quality the search may use
    q_start: int     # first value tried
    label: str


SPECS: dict[str, EncoderSpec] = {s.name: s for s in [
    EncoderSpec("hevc_nvenc", "hevc", "nvidia", 14, 38, 26, "NVIDIA NVENC"),
    EncoderSpec("av1_nvenc", "av1", "nvidia", 18, 50, 32, "NVIDIA NVENC"),
    EncoderSpec("hevc_qsv", "hevc", "intel", 14, 36, 24, "Intel Quick Sync"),
    EncoderSpec("av1_qsv", "av1", "intel", 14, 40, 26, "Intel Quick Sync"),
    EncoderSpec("hevc_vaapi", "hevc", "vaapi", 14, 36, 24, "VAAPI (AMD/Intel)"),
    EncoderSpec("av1_vaapi", "av1", "vaapi", 40, 200, 110, "VAAPI (AMD/Intel)"),
    EncoderSpec("libx265", "hevc", "cpu", 12, 30, 20, "CPU x265"),
    EncoderSpec("libsvtav1", "av1", "cpu", 14, 45, 28, "CPU SVT-AV1"),
]}

# Encoders whose quality level may be a fraction. NVENC takes it in steps of 1/256 and x265 as a real
# number (both read from ffmpeg's source); whether a GPU acts on the fraction is tested at start-up
# (hardware.half_steps). The others take whole numbers only.
FRACTIONAL = ("hevc_nvenc", "av1_nvenc", "libx265")

# Order in which hardware is preferred when several encoders work.
VENDOR_PRIORITY = ["nvidia", "intel", "vaapi", "cpu"]


@dataclass(frozen=True)
class Candidate:
    """One encoder configuration that the search evaluates."""
    encoder: str
    label: str
    opts: tuple = field(default_factory=tuple)  # extra ffmpeg args specific to this candidate
    preset: str = ""                            # NVENC preset when it is not the default (used by the Test bench comparison)

    @property
    def spec(self) -> EncoderSpec:
        return SPECS[self.encoder]


NVENC_PRESET = "p5"


def fmt_q(q) -> str:
    """A quality level as text: 23 for a whole step, 23.5 for a half step."""
    return f"{float(q):g}"


# HEVC levels the encoder is told to use, lowest first: (name, largest picture in luma samples, largest
# luma sample rate, High-tier bitrate limit in Mb/s). NVIDIA's encoder caps the bitrate by itself when
# no maximum is stated (about 0.15 bits per pixel: 20 Mb/s at 2160p24, measured on an RTX 3050), and the
# quality level stops having any effect there. Stating a maximum removes the cap; stating the level
# keeps the stream labelled as something players accept (a 300 Mb/s maximum with an automatic level was
# written as level 6.1). Nothing below 4.1 is used: every HEVC player handles it, and it has a High tier.
HEVC_LEVELS = (("4.1", 2_228_224, 133_693_440, 50), ("5.1", 8_912_896, 534_773_760, 160),
               ("5.2", 8_912_896, 1_069_547_520, 240), ("6.1", 35_651_584, 2_139_095_040, 480),
               ("6.2", 35_651_584, 4_278_190_080, 800))
MEASURING_MAX_MBPS = 300  # Test bench: high enough never to interfere, so the bitrate a file needs can be measured


def sane_fps(info: MediaInfo) -> float:
    """The frame rate, ignoring a header value no video has (some files state 1000 or 60000 fps)."""
    fps = info.fps or 0.0
    if 1.0 <= fps <= 300.0:
        return fps
    if info.frames and info.duration > 0 and 1.0 <= info.frames / info.duration <= 300.0:
        return info.frames / info.duration
    return 30.0


def rate_limit(info: MediaInfo, measuring: bool = False) -> dict:
    """The level and the maximum bitrate stated to the encoder for this picture size and frame rate."""
    if measuring:
        return {"level": "auto", "max_mbps": MEASURING_MAX_MBPS, "measuring": True}
    pixels = max(1, info.width * info.height)
    rate = pixels * sane_fps(info)
    for name, max_pixels, max_rate, mbps in HEVC_LEVELS:
        if pixels <= max_pixels and rate <= max_rate:
            return {"level": name, "max_mbps": mbps}
    return {"level": HEVC_LEVELS[-1][0], "max_mbps": HEVC_LEVELS[-1][3]}


def candidates(encoder: str, depth: str, animation: bool, preset: str = "") -> list[Candidate]:
    """Configurations to compare, most likely winner first.

    depth: fast (1 candidate), balanced (2), extended (3), thorough (all).
    """
    c: list[Candidate] = []
    if encoder == "hevc_nvenc":
        aq = ("-spatial-aq", "1", "-temporal-aq", "1", "-aq-strength", "6" if animation else "8")
        look = ("-rc-lookahead", "32")
        # Ordered by measurement on a library test set (14 files, every configuration tried on each):
        # "3 B-frames" plus "no B-frames" came within 1% of the best of all five, and "no B-frames"
        # alone was the smallest on half the files. The 1% floor is often the binding limit, and
        # without B-frames the quality varies less from frame to frame. The same order is used for
        # animation: on the animated files in the set no configuration led consistently.
        # "3 B-frames, no temporal AQ" was dropped after it won on none of 55 files.
        c = [
            Candidate(encoder, "3 B-frames, middle reference", ("-bf", "3", "-b_ref_mode", "middle") + look + aq),
            Candidate(encoder, "no B-frames", ("-bf", "0") + look + aq),
            Candidate(encoder, "4 B-frames, each as reference", ("-bf", "4", "-b_ref_mode", "each") + look + aq),
            Candidate(encoder, "5 B-frames, middle reference", ("-bf", "5", "-b_ref_mode", "middle") + look + aq),
        ]
    elif encoder == "av1_nvenc":
        look = ("-rc-lookahead", "32")
        c = [
            Candidate(encoder, "spatial and temporal AQ", look + ("-spatial-aq", "1", "-temporal-aq", "1")),
            Candidate(encoder, "spatial AQ only", look + ("-spatial-aq", "1")),
            Candidate(encoder, "no AQ", look),
        ]
    elif encoder == "hevc_qsv":
        c = [
            Candidate(encoder, "7 B-frames, pyramid", ("-bf", "7", "-b_strategy", "1", "-refs", "4", "-extbrc", "1", "-look_ahead_depth", "40")),
            Candidate(encoder, "3 B-frames", ("-bf", "3", "-b_strategy", "1", "-refs", "4", "-extbrc", "1", "-look_ahead_depth", "40")),
            Candidate(encoder, "no B-frames", ("-bf", "0", "-refs", "4")),
        ]
    elif encoder == "av1_qsv":
        c = [
            Candidate(encoder, "lookahead 40", ("-extbrc", "1", "-look_ahead_depth", "40")),
            Candidate(encoder, "default", ()),
        ]
    elif encoder == "hevc_vaapi":
        c = [
            Candidate(encoder, "2 B-frames", ("-bf", "2")),
            Candidate(encoder, "no B-frames", ("-bf", "0")),
        ]
    elif encoder == "av1_vaapi":
        c = [Candidate(encoder, "default", ())]
    elif encoder == "libx265":
        tune = ("-tune", "animation") if animation else ()
        c = [
            Candidate(encoder, "preset slow", ("-preset", "slow") + tune),
            Candidate(encoder, "preset slow, 8 B-frames", ("-preset", "slow", "-x265-params", "bframes=8") + tune),
        ]
    elif encoder == "libsvtav1":
        c = [
            Candidate(encoder, "preset 6", ("-preset", "6")),
            Candidate(encoder, "preset 4", ("-preset", "4")),
        ]
    else:
        raise ValueError(f"unknown encoder {encoder}")
    count = {"fast": 1, "balanced": 2, "extended": 3, "thorough": len(c)}.get(depth, 2)
    if preset and preset != NVENC_PRESET and SPECS[encoder].vendor == "nvidia":
        c = [Candidate(x.encoder, x.label, x.opts, preset) for x in c]
    return c[:count]


GPU_DECODE = ["-hwaccel", "cuda"]
# Decoded on the GPU and left there: filters and the encoder then work on GPU frames. Unlike GPU_DECODE,
# a source the GPU cannot decode does not fall back by itself, so every use has its own fallback.
GPU_FRAMES = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
GPU_FRAME_FILTER = "scale_cuda=format=p010le"   # to 10-bit without leaving the GPU


@dataclass
class VideoArgs:
    pre_input: list[str]   # placed before -i
    filters: list[str]     # -vf chain entries
    codec: list[str]       # encoder and its options


def frames_on_gpu(cand: Candidate, info: MediaInfo) -> bool:
    """Whether an encode of this file keeps its frames on the GPU from decoder to encoder (see video_args).

    Where it does not, the CPU decodes or converts every frame, so the encode needs CPU time of its own.
    Never for a file with a display matrix (a picture stored on its side or upside down): ffmpeg turns
    only frames that pass through memory, so on this path the output would be stored unturned and,
    in a Matroska file, without the mark that tells a player to turn it. Never for an odd-sized picture
    either: its last column or row is left out by a filter in memory (`even_picture`), and the GPU
    decoder's handling of an odd size has not been proven to give the same pictures. Nor for 8-bit
    full-range pictures: their step to 10 bits is made by filters in memory (`ten_bit`).
    """
    return (cand.encoder in ("hevc_nvenc", "av1_nvenc") and bool(info.gpu_decode and info.gpu_frames)
            and not info.display_matrix and not in_memory_only(info) and not full_range_8bit(info))


def relabel(info: MediaInfo) -> list[str]:
    """The filter that tells every later filter the real matrix of ordinary video whose header calls it RGB; nothing otherwise.

    It changes no picture data, only what the frames say about themselves, and it must come first
    in every chain that decodes the source or a sample cut from it: the encode, the reference of a
    quality score, the samples of the one-process method. Leaving it out, or only asking the encoder
    for another label, makes ffmpeg convert the pictures through RGB: every value changes and the
    scores fall (measured on a stand-in: a correct encode scored 52 instead of 63).
    """
    return [f"setparams=colorspace={info.relabelled}"] if getattr(info, "relabelled", "") else []


def in_memory_only(info: MediaInfo) -> bool:
    """Whether every picture of this file has to pass through memory: an odd size or a corrected colour label is set right by a filter there."""
    return odd_sized(info) or bool(getattr(info, "relabelled", ""))


def full_range_8bit(info: MediaInfo) -> bool:
    """Whether the source is 8-bit video whose values use the full range (0 to 255), as phone and web clips often do.

    Such pictures are the one case in which ffmpeg's step from 8 to 10 bits does not give the same
    values on every path: one multiplies by 4, another by 1023/255, depending on the layout the
    frames arrive in and the layout asked for (`ten_bit`).
    """
    fmt = getattr(info, "pix_fmt", "") or ""
    if info.bit_depth > 8 or not fmt.startswith("yuv"):
        return False
    return info.color_range == "pc" or (fmt.startswith("yuvj") and info.color_range != "tv")


# Read as limited range while the values are brought to 10 bits: ffmpeg then multiplies by 4 on every path. Only
# what the frames say about themselves changes, no value. `format=yuv420p` comes first because the layout name
# "yuvj420p" itself says full range, whatever the frame's own label says after setparams.
AS_LIMITED = ["format=yuv420p", "setparams=range=tv"]


def as_limited(info: MediaInfo) -> list[str]:
    """The filters a chain that decodes an 8-bit full-range source passes before its step to 10 bits; nothing for other files."""
    return list(AS_LIMITED) if full_range_8bit(info) else []


def ten_bit(info: MediaInfo, layout: str) -> list[str]:
    """For an 8-bit full-range source: the step to 10 bits in `layout`, made the same way on every path; nothing for other files.

    ffmpeg brings full-range 8-bit values to 10 bits by 4 on one path and by 1023/255 on another:
    frames decoded on the CPU (yuvj420p) become p010le by 4 and yuv420p10le by 1023/255, frames handed
    back by the GPU decoder (nv12) the other way round. The encode and the reference of a score take
    different paths, so a correct encode was compared with pictures a hair brighter or darker than its
    own: the samples of such a file read about a point and a half too low and the whole-file check
    about half a point too high (found on the owner's results). Limited-range video is multiplied
    by 4 everywhere, so the values are read as limited range for this one step and called full range
    again after it. The pictures an encoder is handed are then, value for value, those of the same
    video labelled limited range.
    """
    return [*AS_LIMITED, f"format={layout}", "setparams=range=pc"] if full_range_8bit(info) else []


def odd_sized(info: MediaInfo) -> bool:
    """Whether the picture, as shown, has an odd width or height."""
    return bool(info.width % 2 or info.height % 2)


def even_size(info: MediaInfo) -> tuple[int, int]:
    """The size an encode of this file has: the source's, with an odd width or height one less."""
    return info.width // 2 * 2, info.height // 2 * 2


def even_picture(info: MediaInfo) -> list[str]:
    """The filter that brings an odd-sized picture to the even size the encoders need; nothing for an even one.

    The encoders here store colour at half the picture's width and height, so they take even sizes
    only: the software ones refuse an odd size, the NVIDIA one rounds it up and fills the added
    column and row itself. The last column and/or row of the picture is left out instead (the
    owner's pick), and every other pixel stays as it is. The reference of a quality score gets the
    same filter, so both sides of the comparison are the same pictures. Never pad: on an odd input
    the pad filter drops the last column and leaves a black one.
    """
    if not odd_sized(info):
        return []
    width, height = even_size(info)
    return [f"crop={width}:{height}:0:0"]


def video_args(cand: Candidate, q: float, info: MediaInfo, measuring: bool = False, keyframes: list[int] | None = None) -> VideoArgs:
    """ffmpeg arguments for encoding the primary video stream in 10-bit.

    `measuring` (Test bench) states a bitrate maximum too high to matter, so the bitrate the file
    needs can be read off the result. `keyframes` are frame numbers that must start a new,
    self-contained group of pictures: the joins when several samples are encoded as one stream.
    """
    enc = cand.encoder
    gop = str(max(24, min(600, int(round(sane_fps(info) * 10)))))
    pre: list[str] = []
    vf: list[str] = [*relabel(info), *even_picture(info)]   # first: every later filter and the encoder see the right label and the even picture
    a: list[str] = ["-c:v:0", enc]

    if enc in ("hevc_nvenc", "av1_nvenc"):
        on_gpu = frames_on_gpu(cand, info)
        if on_gpu:
            # Decoded on the GPU, made 10-bit there and encoded there: no frame passes through memory,
            # which leaves the CPU to the quality scoring. Used only where a start-up test showed that
            # the encoder is handed the same pictures as on the path below (hardware.gpu_decode), and
            # the caller falls back to that path when a file does not decode on the GPU.
            pre += GPU_FRAMES
            vf += [GPU_FRAME_FILTER]
        elif info.gpu_decode and not in_memory_only(info):
            # Decoded on the GPU and handed back as ordinary frames. A codec or profile the card
            # cannot decode falls back to the CPU decoder by itself, so every source still works.
            pre += GPU_DECODE
        a += ["-preset", cand.preset or NVENC_PRESET, "-tune", "hq", "-rc", "vbr", "-cq", fmt_q(q), "-b:v", "0"]
        if not on_gpu:
            vf += ten_bit(info, "p010le")
            a += ["-pix_fmt", "p010le"]
        limit = rate_limit(info, measuring)
        a += ["-maxrate", f"{limit['max_mbps']}M", "-bufsize", f"{2 * limit['max_mbps']}M"]
        if enc == "hevc_nvenc":
            # The stated maximum is what lifts the encoder's own cap (see HEVC_LEVELS). High tier is what
            # permits it at these levels; the bitrate actually used is still set by the quality level.
            a += ["-profile:v", "main10", "-tier", "high"]
            if limit["level"] != "auto":
                a += ["-level", limit["level"]]
        if keyframes:
            a += ["-forced-idr", "1"]
    elif enc in ("hevc_qsv", "av1_qsv"):
        vf += ten_bit(info, "p010le")
        a += ["-preset", "veryslow", "-global_quality", str(int(q)), "-pix_fmt", "p010le"]
        if enc == "hevc_qsv":
            a += ["-profile:v", "main10"]
    elif enc in ("hevc_vaapi", "av1_vaapi"):
        pre += ["-vaapi_device", VAAPI_DEVICE]
        vf += [*(ten_bit(info, "p010") or ["format=p010"]), "hwupload"]
        a += ["-rc_mode", "CQP", "-qp" if enc == "hevc_vaapi" else "-global_quality", str(int(q))]
        if enc == "hevc_vaapi":
            a += ["-profile:v", "main10"]
    elif enc == "libx265":
        vf += ten_bit(info, "yuv420p10le")
        a += ["-crf", fmt_q(q), "-pix_fmt", "yuv420p10le"]
        if keyframes:
            a += ["-forced-idr", "1"]
    elif enc == "libsvtav1":
        vf += ten_bit(info, "yuv420p10le")
        a += ["-crf", str(int(q)), "-pix_fmt", "yuv420p10le"]

    a += list(cand.opts)
    a += ["-g", gop]
    if keyframes:
        a += ["-force_key_frames", "expr:" + "+".join(f"eq(n,{k})" for k in keyframes)]
    # Carry colour description through unchanged.
    for flag, value in (("-color_range", info.color_range), ("-colorspace", info.color_space),
                        ("-color_trc", info.color_transfer), ("-color_primaries", info.color_primaries)):
        if value and value != "unknown":
            a += [flag, value]
    return VideoArgs(pre, vf, a)
