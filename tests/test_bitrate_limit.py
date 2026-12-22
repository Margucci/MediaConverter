"""The bitrate maximum and level stated to NVIDIA's encoder, and how quality levels are written.

Why it exists: with no maximum stated, the encoder caps the bitrate by itself (about 20 Mb/s
at 2160p24 on the RTX 3050 this was measured on) and stops answering to the quality level.
What each test checks is stated in its first line.
"""
from vc.encoders import MEASURING_MAX_MBPS, candidates, fmt_q, rate_limit, sane_fps, video_args
from vc.probe import MediaInfo


def info(width, height, fps, **more):
    return MediaInfo(path="", size=0, duration=600, container="", width=width, height=height, fps=fps, **more)


def option(args, name):
    return args[args.index(name) + 1] if name in args else None


def test_the_level_and_maximum_follow_picture_size_and_frame_rate():
    """What it tests: 1080p and smaller get level 4.1 and 50 Mb/s, larger pictures 5.1 and 160 Mb/s, more only when needed."""
    cases = {(1920, 1080, 23.976): ("4.1", 50), (1920, 1080, 60): ("4.1", 50), (840, 656, 25): ("4.1", 50), (320, 240, 15): ("4.1", 50),
             (1920, 1080, 120): ("5.1", 160), (3840, 1608, 24): ("5.1", 160), (2880, 1632, 59.9): ("5.1", 160), (3840, 2160, 59.94): ("5.1", 160),
             (3840, 2160, 120): ("5.2", 240), (7680, 4320, 30): ("6.1", 480)}
    for (width, height, fps), (level, mbps) in cases.items():
        assert rate_limit(info(width, height, fps)) == {"level": level, "max_mbps": mbps}, (width, height, fps)


def test_a_frame_rate_no_video_has_does_not_raise_the_level():
    """What it tests: a header that states 1000 or 60000 frames per second is not believed."""
    assert sane_fps(info(840, 656, 1000.0)) == 30.0
    assert sane_fps(info(840, 656, 60000.0, frames=15000)) == 25.0, "the frame count and duration give the real rate when they are there"
    assert rate_limit(info(1920, 1080, 60000.0))["level"] == "4.1"
    assert option(video_args(candidates("hevc_nvenc", "fast", False)[0], 26, info(1280, 720, 1000.0)).codec, "-g") == "300"


def test_nvenc_is_told_the_maximum_the_buffer_and_the_level():
    """What it tests: the arguments that lift the encoder's own cap are present, and the level is never left to the encoder."""
    args = video_args(candidates("hevc_nvenc", "fast", False)[0], 23, info(3840, 2160, 24)).codec
    assert (option(args, "-maxrate"), option(args, "-bufsize"), option(args, "-level"), option(args, "-tier")) == ("160M", "320M", "5.1", "high")
    assert option(args, "-rc") == "vbr" and option(args, "-cq") == "23" and option(args, "-b:v") == "0", "still the same quality mode"
    av1 = video_args(candidates("av1_nvenc", "fast", False)[0], 30, info(1920, 1080, 24)).codec
    assert option(av1, "-maxrate") == "50M" and "-level" not in av1 and "-tier" not in av1, "HEVC levels are not given to the AV1 encoder"


def test_test_bench_encodes_get_a_maximum_too_high_to_matter():
    """What it tests: measuring runs state 300 Mb/s and leave the level to the encoder, so the bitrate a file needs can be read off."""
    args = video_args(candidates("hevc_nvenc", "fast", False)[0], 23, info(3840, 2160, 24), measuring=True).codec
    assert option(args, "-maxrate") == f"{MEASURING_MAX_MBPS}M" == "300M" and option(args, "-bufsize") == "600M" and "-level" not in args
    assert rate_limit(info(1920, 1080, 24), measuring=True) == {"level": "auto", "max_mbps": 300, "measuring": True}


def test_quality_levels_are_written_without_a_needless_decimal():
    """What it tests: 23 stays "23", half a step is "23.5", and encoders that take whole numbers get whole numbers."""
    assert (fmt_q(23), fmt_q(23.0), fmt_q(23.5)) == ("23", "23", "23.5")
    assert option(video_args(candidates("hevc_nvenc", "fast", False)[0], 23.5, info(1920, 1080, 24)).codec, "-cq") == "23.5"
    assert option(video_args(candidates("libx265", "fast", False)[0], 21.5, info(1920, 1080, 24)).codec, "-crf") == "21.5"
    assert option(video_args(candidates("libsvtav1", "fast", False)[0], 30.0, info(1920, 1080, 24)).codec, "-crf") == "30"


def test_the_preset_can_be_set_for_a_comparison():
    """What it tests: the Test bench comparison changes the NVENC preset and nothing else."""
    normal = video_args(candidates("hevc_nvenc", "fast", False)[0], 23, info(1920, 1080, 24)).codec
    faster = video_args(candidates("hevc_nvenc", "fast", False, "p5")[0], 23, info(1920, 1080, 24)).codec
    assert option(normal, "-preset") == "p7" and option(faster, "-preset") == "p5"
    assert [a for a in normal if a != "p7"] == [a for a in faster if a != "p5"]
    assert candidates("libx265", "fast", False, "p5")[0].preset == "", "a CPU encoder has presets of its own"


def test_joined_samples_start_each_with_a_keyframe():
    """What it tests: when several samples are encoded as one stream, every join is forced to be a self-contained start."""
    args = video_args(candidates("hevc_nvenc", "fast", False)[0], 23, info(1920, 1080, 24), keyframes=[144, 288]).codec
    assert option(args, "-force_key_frames") == "expr:eq(n,144)+eq(n,288)" and option(args, "-forced-idr") == "1"
    assert "-force_key_frames" not in video_args(candidates("hevc_nvenc", "fast", False)[0], 23, info(1920, 1080, 24)).codec
