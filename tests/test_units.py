import datetime as dt

from vc import audio, quality
from vc.encoders import SPECS, candidates, video_args
from vc.probe import AudioStream, MediaInfo
from vc.worker import in_schedule


def info(**kw):
    base = dict(path="/media/x.mkv", size=2_000_000_000, duration=1440.0, container="matroska", fps=23.976,
                width=1920, height=1080, color_range="tv", color_space="bt709")
    return MediaInfo(**{**base, **kw})


def track(codec, channels=2, bitrate=0, profile="", rate=48000):
    return AudioStream(0, codec, profile, channels, "", rate, bitrate, "eng", "")


def test_pool_uses_first_percentile():
    score = quality.pool([100.0] * 990 + [50.0] * 10)
    assert score.minimum == 50.0 and score.p1 == 50.0 and 99 < score.mean < 100
    assert not score.passes(96, 92) and quality.pool([97.0] * 200).passes(96, 92)


def test_sample_points_stay_inside_the_file():
    points = quality.sample_points(1440, 6, 6)
    assert len(points) == 6 and points == sorted(points)
    assert points[0] >= 1440 * 0.05 and points[-1] + 6 <= 1440 * 0.95


def test_every_encoder_builds_ten_bit_arguments():
    for name in SPECS:
        for depth, count in (("fast", 1), ("balanced", 2)):
            cands = candidates(name, depth, animation=True)
            assert 1 <= len(cands) <= count
        args = video_args(candidates(name, "fast", False)[0], SPECS[name].q_start, info())
        joined = " ".join(args.codec + args.filters)
        assert name in joined and ("p010" in joined or "yuv420p10le" in joined)
        assert "-colorspace bt709" in joined


def test_animation_prefers_more_b_frames_on_nvenc():
    assert "5 B-frames" in candidates("hevc_nvenc", "fast", True)[0].label
    assert "3 B-frames" in candidates("hevc_nvenc", "fast", False)[0].label


def test_audio_copy_mode_changes_nothing():
    i = info(audio=[track("flac", bitrate=800_000), track("ac3", 6, 640_000)])
    assert [a["action"] for a in audio.plan(i, "copy")] == ["copy", "copy"]
    assert audio.ffmpeg_args(audio.plan(i, "copy")) == ["-c:a:0", "copy", "-c:a:1", "copy"]


def test_audio_transparent_mode_protects_features():
    i = info(audio=[
        track("flac", 2, 800_000),                                   # lossless stereo: Opus
        track("truehd", 8, 4_000_000, "Dolby TrueHD + Dolby Atmos"),  # object audio: copy
        track("eac3", 6, 768_000),                                   # lossy: copy
        track("pcm_s24le", 2, 2_304_000),                            # PCM: Opus in transparent mode
        track("flac", 2, 1_500_000, rate=96000),                     # 96 kHz cannot be kept by Opus: copy
    ])
    assert [a["action"] for a in audio.plan(i, "transparent")] == ["opus", "copy", "copy", "opus", "copy"]
    assert [a["action"] for a in audio.plan(i, "lossless")] == ["copy", "copy", "copy", "flac", "copy"]
    est = audio.estimate(i)
    assert est["transparent"]["saved_bytes"] > est["lossless"]["saved_bytes"] > 0


def test_schedule_window_can_cross_midnight():
    s = {"schedule_enabled": True, "schedule_start": "22:00", "schedule_end": "06:00"}
    assert in_schedule(s, dt.datetime(2026, 1, 1, 23, 0)) and in_schedule(s, dt.datetime(2026, 1, 1, 5, 0))
    assert not in_schedule(s, dt.datetime(2026, 1, 1, 12, 0))
    assert in_schedule({**s, "schedule_enabled": False}, dt.datetime(2026, 1, 1, 12, 0))


def test_earlier_transcodes_are_recognised():
    from vc.probe import previously_transcoded
    assert previously_transcoded("Lavc60.31.102 hevc_nvenc") and previously_transcoded("Lavc58 libx265")
    assert not previously_transcoded("") and not previously_transcoded("mkvmerge v58.0.0")


def test_test_set_covers_every_kind_before_repeating():
    import random
    from vc import testbench
    kinds = [dict(codec="h264", height=1080, width=1920, video_bitrate=8_000_000),
             dict(codec="hevc", height=2160, width=3840, video_bitrate=50_000_000, hdr="hdr10"),
             dict(codec="hevc", height=1080, width=1920, video_bitrate=7_000_000, video_encoder="Lavc60 hevc_nvenc")]
    infos = [info(path=f"/media/{k}_{n}.mkv", **kind) for k, kind in enumerate(kinds) for n in range(20)]
    picked = testbench.choose(infos, 6, random.Random(1))
    groups = [group for _, group in picked]
    assert len(picked) == 6 and len(set(groups[:3])) == 3 and len(set(groups)) == 3
    assert any("transcode" in g for g in groups) and any("2160p · HDR10 · high bitrate" in g for g in groups)
