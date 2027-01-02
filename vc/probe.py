"""Source inspection with ffprobe."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from fractions import Fraction

from .tools import FFPROBE, run

LOSSLESS_AUDIO = {"flac", "truehd", "mlp", "alac", "wavpack", "tta"}
TAG_MARKER = "VC_VERSION"  # global tag written to every file this app produces
# Encoder names that mark a stream as the product of an earlier lossy transcode.
TRANSCODE_MARKERS = ("nvenc", "qsv", "vaapi", "_amf", "libx264", "libx265", "libsvtav1", "libaom", "videotoolbox", "handbrake")


def previously_transcoded(encoder_tag: str) -> bool:
    tag = encoder_tag.lower()
    return any(marker in tag for marker in TRANSCODE_MARKERS)


# Track flags a player acts on. All of them must survive a conversion.
AUDIO_FLAGS = ("default", "forced", "original", "comment", "hearing_impaired", "visual_impaired", "dub")
# Every mark ffmpeg can set on a track, by the name ffprobe prints and "-disposition" takes.
MARKS = ("default", "dub", "original", "comment", "lyrics", "karaoke", "forced", "hearing_impaired", "visual_impaired", "clean_effects",
         "non_diegetic", "captions", "descriptions", "metadata", "dependent", "still_image")


@dataclass
class AudioStream:
    index: int
    codec: str
    profile: str
    channels: int
    layout: str
    sample_rate: int
    bitrate: int  # bits per second, 0 when unknown
    language: str
    title: str
    flags: str = ""  # disposition flags that are set, e.g. "default" or "default,forced"
    marks: str = ""  # every mark that is set, as "-disposition" takes it: "default+forced", or "0" for none

    @property
    def lossless(self) -> bool:
        return (
            self.codec in LOSSLESS_AUDIO
            or self.codec.startswith("pcm_")
            or (self.codec == "dts" and "MA" in self.profile)
        )

    @property
    def object_audio(self) -> bool:
        """Atmos or DTS:X. Re-encoding these drops the object metadata."""
        return "Atmos" in self.profile or "DTS:X" in self.profile


@dataclass
class MediaInfo:
    path: str
    size: int
    duration: float
    container: str
    # primary video stream
    v_index: int = -1
    codec: str = ""
    profile: str = ""
    # When the file's first picture, sound or subtitle begins and when its video does, in the file's own seconds
    # (None: not stated). Only their difference says anything: how long after its beginning the file shows a picture.
    start: float | None = None
    v_start: float | None = None
    width: int = 0                       # as shown: a picture stored on its side has these two swapped (see turn)
    height: int = 0
    # The stream's display matrix: how a player must turn the stored picture. ffmpeg applies it by itself
    # to frames in memory and then drops it; frames that stay on the GPU are never turned (see turn).
    rotation: int = 0                    # degrees, 0 to 359; 0 with display_matrix set is a flip or no change
    display_matrix: bool = False
    stored_width: int = 0                # the picture as stored, before the turn
    stored_height: int = 0
    pix_fmt: str = ""
    relabelled: str = ""                 # the matrix used in place of a header that calls ordinary video RGB ("gbr"); "" otherwise
    bit_depth: int = 8
    fps: float = 0.0
    fps_nominal: float = 0.0             # the rate the stream is labelled with (r_frame_rate); differs from fps on variable frame rate
    interlaced: bool = False
    color_range: str = ""
    color_space: str = ""
    color_transfer: str = ""
    color_primaries: str = ""
    video_bitrate: int = 0
    video_bitrate_derived: bool = False  # worked out as file size minus the audio whose bitrate was known
    video_bitrate_stated: int = 0        # what the file claimed, when that was more than the file could hold
    frames: int = 0
    frames_derived: bool = False         # no frame count in the header: worked out from duration and frame rate
    hdr: str = "sdr"  # sdr | hdr10 | hdr10plus | hlg | dv
    dv_profile: int = 0
    dv_compat: int = 0  # base layer compatibility: 1 HDR10, 2 SDR, 4 HLG, 0 none
    dv_el: bool = False  # an enhancement layer is present (profile 7)
    hdr10plus: bool = False  # HDR10+ dynamic metadata present; can accompany Dolby Vision
    has_static_hdr_metadata: bool = False
    audio: list[AudioStream] = field(default_factory=list)
    subtitles: list[dict] = field(default_factory=list)
    subtitle_bitrate: int = 0            # bits per second of the subtitle tracks whose size is known (tag or measured)
    subtitles_unsized: list[int] = field(default_factory=list)   # stream indexes of subtitle tracks that state no size
    attachments: int = 0
    chapters: int = 0
    other_video: int = 0  # cover art carried as a video stream (MP4)
    extra_video: int = 0  # real secondary video streams
    video_encoder: str = ""  # ENCODER tag of the video stream, e.g. "Lavc60.31.102 hevc_nvenc"
    data_streams: int = 0
    converted_by: str = ""  # value of the VC_VERSION tag when present
    # Set per job, not read from the file: decode on the GPU while encoding, and while measuring.
    gpu_decode: bool = False
    gpu_measure: bool = False
    gpu_select: bool = False    # frames of a spaced quality check may be selected on the GPU (hardware.gpu_decode)
    gpu_frames: bool = False    # the full encode may keep its frames on the GPU (hardware.gpu_decode)
    # Stream specifiers ("0:5", "0:t:1") of tracks that are left out of the output on the owner's
    # choice, because a Matroska file cannot hold them. They are no longer in the lists above.
    excluded: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _int(value, default=0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _seconds(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _rate(value: str) -> float:
    try:
        return float(Fraction(value))
    except (ValueError, ZeroDivisionError, TypeError):
        return 0.0


def _tag(tags: dict, *names: str) -> str:
    lowered = {k.lower(): v for k, v in (tags or {}).items()}
    for name in names:
        if name.lower() in lowered:
            return str(lowered[name.lower()])
    return ""


def turn(info: "MediaInfo", stream: dict) -> None:
    """Record a video stream's display matrix, and state the picture size as it is shown.

    A phone clip is often stored on its side with a mark that tells the player to turn it. ffmpeg turns
    such pictures by itself wherever frames pass through memory (and the output then carries no mark),
    so the size every later step meets is the shown one: quarter turns swap width and height, exactly
    as ffmpeg does (within one degree of 90 or 270). Other angles and flips keep the stored size.
    """
    angle = None
    for sd in stream.get("side_data_list", []):
        if "rotation" in sd or "display matrix" in str(sd.get("side_data_type", "")).lower():
            info.display_matrix = True
            try:
                angle = float(sd.get("rotation") or 0)
            except (TypeError, ValueError):
                angle = 0.0
    if angle is None:
        said = _tag(stream.get("tags", {}), "rotate")     # how older builds of ffprobe report it
        if said:
            info.display_matrix = True
            angle = -float(_int(said))
    if angle is None:
        return
    info.rotation = int(round(angle)) % 360
    if abs(angle % 180 - 90) < 1.0:
        info.width, info.height = info.height, info.width


def _language(tags: dict) -> str:
    """Track language, with "undetermined" read as none: MP4 writes "und" where Matroska writes nothing."""
    value = _tag(tags, "language")
    return "" if value.lower() == "und" else value


def probe(path: str) -> MediaInfo:
    out = run([
        FFPROBE, "-v", "error", "-show_format", "-show_streams", "-show_chapters",
        "-of", "json", path,
    ], timeout=120).stdout
    data = json.loads(out)
    fmt = data.get("format", {})
    info = MediaInfo(
        path=path,
        size=_int(fmt.get("size")) or os.path.getsize(path),
        duration=float(fmt.get("duration") or 0.0),
        container=fmt.get("format_name", ""),
        chapters=len(data.get("chapters", [])),
        converted_by=_tag(fmt.get("tags", {}), TAG_MARKER),
    )
    known_audio_bits = 0
    starts = []
    for s in data.get("streams", []):
        kind = s.get("codec_type")
        tags = s.get("tags", {})
        disp = s.get("disposition", {})
        begins = _seconds(s.get("start_time"))
        if begins is not None and kind in ("video", "audio", "subtitle") and not disp.get("attached_pic"):
            starts.append(begins)   # the container's own figure leaves subtitles out, and a subtitle can be a file's first entry
        if kind == "video":
            if disp.get("attached_pic") or s.get("codec_name") in ("mjpeg", "png", "bmp"):
                info.other_video += 1
                continue
            if info.v_index >= 0:
                info.extra_video += 1
                continue
            info.v_index = s["index"]
            info.codec = s.get("codec_name", "")
            info.v_start = _seconds(s.get("start_time"))
            info.profile = s.get("profile", "")
            info.width, info.height = _int(s.get("width")), _int(s.get("height"))
            info.stored_width, info.stored_height = info.width, info.height
            turn(info, s)
            info.pix_fmt = s.get("pix_fmt", "")
            info.bit_depth = _int(s.get("bits_per_raw_sample")) or (10 if "10" in info.pix_fmt else 12 if "12" in info.pix_fmt else 8)
            info.fps = _rate(s.get("avg_frame_rate")) or _rate(s.get("r_frame_rate"))
            info.fps_nominal = _rate(s.get("r_frame_rate")) or info.fps
            info.interlaced = s.get("field_order", "progressive") not in ("progressive", "unknown", "")
            info.color_range = s.get("color_range", "")
            info.color_space = s.get("color_space", "")
            if mislabelled_rgb(info):
                # Ordinary video whose header calls its colours RGB. An encoder refuses that label, and
                # anything that converts such pictures takes them through RGB and changes every value.
                # They get the matrix their size implies (the rule of the compare page), and every step
                # that decodes the file says so to its filters first (encoders.relabel).
                info.color_space = info.relabelled = "bt709" if min(info.width, info.height) >= 720 else "smpte170m"
            info.color_transfer = s.get("color_transfer", "")
            info.color_primaries = s.get("color_primaries", "")
            info.video_bitrate = _int(s.get("bit_rate")) or _int(_tag(tags, "BPS"))
            info.frames = _int(s.get("nb_frames")) or _int(_tag(tags, "NUMBER_OF_FRAMES"))
            info.video_encoder = _tag(tags, "ENCODER")
            for sd in s.get("side_data_list", []):
                if "DOVI" in sd.get("side_data_type", ""):
                    info.hdr, info.dv_profile = "dv", _int(sd.get("dv_profile"))
                    info.dv_compat = _int(sd.get("dv_bl_signal_compatibility_id"))
                    info.dv_el = bool(_int(sd.get("el_present_flag")))
        elif kind == "audio":
            a = AudioStream(
                index=s["index"], codec=s.get("codec_name", ""), profile=s.get("profile", ""),
                channels=_int(s.get("channels")), layout=s.get("channel_layout", ""),
                sample_rate=_int(s.get("sample_rate")),
                bitrate=_int(s.get("bit_rate")) or _int(_tag(tags, "BPS")),
                language=_language(tags), title=_tag(tags, "title"),
                flags=",".join(k for k in AUDIO_FLAGS if disp.get(k)),
                marks="+".join(k for k in MARKS if disp.get(k)) or "0",
            )
            known_audio_bits += a.bitrate
            info.audio.append(a)
        elif kind == "subtitle":
            info.subtitles.append({"index": s["index"], "codec": s.get("codec_name", ""),
                                   "language": _language(tags), "title": _tag(tags, "title"),
                                   "flags": ",".join(k for k in AUDIO_FLAGS if disp.get(k)),
                                   "marks": "+".join(k for k in MARKS if disp.get(k)) or "0"})
            stated = _int(s.get("bit_rate")) or _int(_tag(tags, "BPS"))
            info.subtitle_bitrate += stated
            if not stated:
                info.subtitles_unsized.append(s["index"])
        elif kind == "attachment":
            info.attachments += 1
        else:
            info.data_streams += 1

    if info.v_index < 0:
        raise ValueError("no video stream found")
    if not info.video_bitrate and info.duration > 0:
        total = info.size * 8 / info.duration
        info.video_bitrate = max(0, int(total - known_audio_bits - info.subtitle_bitrate))
        info.video_bitrate_derived = True
    elif info.duration > 0 and info.size > 0 and (info.video_bitrate + known_audio_bits) * info.duration / 8 > info.size * 1.01:
        # The stated video bitrate, with the audio whose bitrate is known, is more than the file
        # holds. Statistics tags copied from another release do this: 536 of 9,572 files in one
        # library, up to 3.3 times the file size. Size and savings estimates would be wrong, so
        # work it out from the size. (A file that really is almost all video is left alone: an
        # earlier rule, "more than 95% of the file", fired on 9 files of 16 where nothing was wrong.)
        total = info.size * 8 / info.duration
        info.video_bitrate_stated = info.video_bitrate
        info.video_bitrate = max(1, int(total - known_audio_bits - info.subtitle_bitrate))
        info.video_bitrate_derived = True
    if not info.frames and info.duration and info.fps:
        info.frames = int(round(info.duration * info.fps))
        info.frames_derived = True

    if info.hdr != "dv":
        if info.color_transfer == "arib-std-b67":
            info.hdr = "hlg"
        elif info.color_transfer == "smpte2084":
            info.hdr = "hdr10"
    if info.color_transfer == "smpte2084":
        _inspect_first_frame(info)
    info.start = min(starts) if starts else None
    return info


UNLABELLED = ("", "unknown", "unspecified", "reserved")
WIDE_COLOUR = ("bt2020", "bt2020nc", "bt2020c")


def unlabelled_wide_colour(info: MediaInfo) -> bool:
    """10-bit 2160p video labelled BT.2020 (primaries or matrix) whose transfer curve is not labelled.

    Wide colour at that size and depth is how HDR is delivered, and the transfer label is the only
    thing that marks a file as HDR here, so such a file is probably HDR with a label missing. A file
    with no colour labels at all is not matched: those were checked by eye in one library (42 files)
    and were SDR. Neither is a file whose transfer is labelled, whatever it says.
    """
    from .learn import resolution
    return (info.hdr == "sdr" and info.bit_depth >= 10 and resolution(info.width, info.height) == "2160p"
            and info.color_transfer in UNLABELLED
            and (info.color_primaries in WIDE_COLOUR or info.color_space in WIDE_COLOUR))


RGB_LABEL = "gbr"   # ffprobe's name for the matrix "identity": the three planes are green, blue and red
RGB_FORMATS = ("gbr", "rgb", "bgr", "argb", "abgr", "0rgb", "0bgr", "rgba", "bgra", "x2rgb", "x2bgr")


def mislabelled_rgb(info: MediaInfo) -> bool:
    """Whether the header calls the colours RGB while the pictures are stored the way ordinary video is (luma and two colour planes)."""
    return info.color_space == RGB_LABEL and info.pix_fmt.startswith("yuv")


def stores_rgb(info: MediaInfo) -> bool:
    """Whether the pictures are really stored as red, green and blue."""
    return info.pix_fmt.startswith(RGB_FORMATS)


PICTURE_LABELS = ("color_range", "color_space")   # the two an encode converts the picture data for
FIRST_PACKETS = 40   # one packet is not enough: H.264 in MP4 gives no picture for "%+#1"


def use_picture_colours(info: MediaInfo) -> dict:
    """Where the file's header and its first decoded picture state a different colour matrix or range, take the picture's.

    An encode that asks for a matrix or range other than the one the decoded pictures carry makes ffmpeg
    convert the picture data: work nobody asked for, a rounding loss, and a filter that cannot be put
    between frames kept on the GPU. The pictures' own label needs no conversion.

    Kept narrow on purpose. Nothing is changed when either side states none, when both agree, or when no
    picture can be read; primaries and transfer are never touched (they change no picture data). Every
    such file gets the encode command it got before. Returns what was changed, for the job's details:
    {"color_space": ("bt709", "smpte170m")}.
    """
    try:
        out = run([
            FFPROBE, "-v", "error", "-select_streams", f"{info.v_index}",
            "-read_intervals", f"%+#{FIRST_PACKETS}", "-show_frames", "-show_entries", "frame=" + ",".join(PICTURE_LABELS),
            "-of", "json", info.path,
        ], timeout=120).stdout
        first = json.loads(out).get("frames", [])[0]
    except Exception:
        return {}
    changed = {}
    for name in PICTURE_LABELS:
        header, picture = getattr(info, name), str(first.get(name) or "")
        if name == "color_space" and info.relabelled:
            continue   # the pictures repeat the header's wrong RGB label: the corrected one stays
        if header not in UNLABELLED and picture not in UNLABELLED and header != picture:
            setattr(info, name, picture)
            changed[name] = (header, picture)
    return changed


def _inspect_first_frame(info: MediaInfo) -> None:
    """HDR10 static metadata and HDR10+ dynamic metadata live in frame side data."""
    try:
        out = run([
            FFPROBE, "-v", "error", "-select_streams", f"{info.v_index}",
            "-read_intervals", "%+#1", "-show_frames", "-show_entries", "frame=side_data_list",
            "-of", "json", info.path,
        ], timeout=120).stdout
        frames = json.loads(out).get("frames", [])
    except Exception:
        return
    for frame in frames:
        for sd in frame.get("side_data_list", []):
            kind = sd.get("side_data_type", "")
            if "Mastering display" in kind or "Content light level" in kind:
                info.has_static_hdr_metadata = True
            if "2094-40" in kind:
                info.hdr10plus = True
                if info.hdr == "hdr10":
                    info.hdr = "hdr10plus"
            if "Dolby Vision" in kind and info.hdr != "dv":
                info.hdr = "dv"


def disposition_args(info: MediaInfo) -> list[str]:
    """Every audio and subtitle track's own marks (default, forced and the rest), stated outright for an output
    that holds the same tracks in the same order.

    Left to itself the ffmpeg program marks the first track of a kind as default when an output has two or
    more of that kind and the source marked none; "-default_mode passthrough" only stops the Matroska writer
    from doing the same. One stated value switches that guess off, so every track is stated.
    """
    args: list[str] = []
    for pos, track in enumerate(info.audio):
        args += [f"-disposition:a:{pos}", track.marks or "0"]
    for pos, sub in enumerate(info.subtitles):
        args += [f"-disposition:s:{pos}", sub.get("marks") or "0"]
    return args
