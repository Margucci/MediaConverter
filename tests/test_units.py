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


def test_test_set_is_balanced_even_when_one_codec_dominates():
    import random
    from collections import Counter
    from vc import testbench
    rng = random.Random(7)
    # A library that is nine tenths HEVC in more than fifty varieties, like a real one. The old
    # selection served the varieties holding the most data first and never reached the rest.
    infos = []
    for n in range(900):
        infos.append(info(path=f"/media/hevc_{n}.mkv", codec="hevc", size=rng.randint(5, 60) * 10**9,
                          height=rng.choice([2160, 1080, 720]), width=rng.choice([3840, 1920, 1280]),
                          video_bitrate=rng.choice([2, 8, 20, 60]) * 10**6, hdr=rng.choice(["sdr", "hdr10", "hdr10plus", "dv"]),
                          video_encoder=rng.choice(["", "Lavc60 hevc_nvenc"]),
                          audio=[track(rng.choice(["truehd", "eac3", "flac"]), 6)]))
    infos += [info(path=f"/media/h264_{n}.mkv", codec="h264", size=10**9, height=1080, width=1920, video_bitrate=8_000_000, audio=[track("aac")]) for n in range(80)]
    infos += [info(path=f"/media/xvid_{n}.avi", codec="mpeg4", size=7 * 10**8, height=480, width=720, video_bitrate=1_200_000, audio=[track("mp3")]) for n in range(20)]
    picked = testbench.choose(infos, 50, random.Random(1))
    codecs = Counter(group.split(" · ")[0] for _, group in picked)
    assert len(picked) == 50 and len({i.path for i, _ in picked}) == 50
    assert set(codecs) == {"HEVC", "H.264", "MPEG-4"} and min(codecs.values()) >= 8, codecs
    labels = " | ".join(group for _, group in picked)
    for wanted in ("2160p", "1080p", "720p", "SD", "SDR", "HDR10", "HDR10+", "Dolby Vision", "transcode", "original",
                   "high bitrate", "low bitrate", "lossless audio", "lossy audio"):
        assert wanted in labels, wanted
    assert testbench.choose(infos[:3], 10, random.Random(1)).__len__() == 3, "never more than there is"


def test_automatic_audio_applies_only_above_the_threshold():
    big = info(audio=[track("flac", 6, 3_000_000), track("truehd", 8, 4_000_000, "Dolby TrueHD + Dolby Atmos")])
    plan, note = audio.resolve(big, "auto", 5.0)      # 5.1 FLAC to Opus saves about 23% of this file
    assert [a["action"] for a in plan] == ["opus", "copy"] and "re-encoded" in note
    small = info(audio=[track("flac", 2, 700_000)])   # about 5% possible, below a 10% threshold
    plan, note = audio.resolve(small, "auto", 10.0)
    assert [a["action"] for a in plan] == ["copy"] and "below" in note
    assert audio.ffmpeg_args(plan) == ["-c:a:0", "copy"]
    assert audio.resolve(big, "copy", 5.0)[1] == ""


def test_subsampled_verification_accounts_for_the_drift_drop():
    assert quality.frames_fed(970, 1) == 970
    assert quality.frames_fed(970, 3) == 960


def test_close_calls_and_retries_are_verified_on_every_frame():
    from types import SimpleNamespace as NS
    from vc.pipeline import Pipeline
    p = Pipeline.__new__(Pipeline)
    p.s = {"verify_subsample": 3, "vmaf_floor": 92.0}
    best = lambda p1: NS(score=NS(p1=p1))
    assert p._coverage(best(95.0), 1) == (3, "every 3rd frame")
    assert p._coverage(best(92.47), 1)[0] == 1, "sample 1% low within a point of the floor"
    assert p._coverage(best(95.0), 2)[0] == 1, "a retry follows a failed check"
    p.s["verify_subsample"] = 1
    assert p._coverage(best(95.0), 1) == (1, "every frame")


def test_search_stops_when_no_passing_setting_could_save_space(monkeypatch, tmp_path):
    # A stand-in encoder: size and score both fall as q rises, like a real one.
    last_q = [0]

    def encode(src, dst, cand, q, info, cancel=None):
        last_q[0] = q
        open(dst, "w").close()
        return 4000 - 100 * q
    monkeypatch.setattr(quality, "encode_video_only", encode)
    monkeypatch.setattr(quality, "vmaf_frames", lambda *a, **k: [100.0 - last_q[0]] * 200)
    cand = candidates("libx265", "fast", False)[0]          # q range 12 to 30, first trial at 20
    # Target 85 needs q <= 15 (2500 bytes). A budget of 1500 can never be met at passing quality.
    stopped = quality.search(["s"], cand, info(), str(tmp_path), 85.0, 0.0, max_bytes=1500)
    assert stopped.no_saving and not stopped.reached and len(stopped.trials) == 1
    # Without a budget the same search runs to the end and finds q 15.
    full = quality.search(["s"], cand, info(), str(tmp_path), 85.0, 0.0)
    assert full.q == 15 and not full.no_saving and len(full.trials) > 1
    # A budget that passing settings can meet changes nothing.
    assert quality.search(["s"], cand, info(), str(tmp_path), 85.0, 0.0, max_bytes=3000).q == 15


def test_extended_depth_sits_between_balanced_and_thorough():
    counts = [len(candidates("hevc_nvenc", d, False)) for d in ("fast", "balanced", "extended", "thorough")]
    assert counts == [1, 2, 3, 5]


def test_dynamic_hdr_support_is_limited_to_what_can_be_proven(monkeypatch):
    from vc import dynamic
    monkeypatch.setattr(dynamic, "installed", lambda tool: True)
    hdr = dict(codec="hevc", color_transfer="smpte2084")
    p81 = info(hdr="dv", dv_profile=8, dv_compat=1, **hdr)
    assert dynamic.present(p81) and dynamic.unsupported(p81, "hevc") is None
    assert dynamic.unsupported(info(hdr="hdr10plus", hdr10plus=True, **hdr), "hevc") is None
    assert dynamic.describe(info(hdr="dv", dv_profile=8, dv_compat=1, hdr10plus=True, **hdr)) == "Dolby Vision and HDR10+"
    assert "AV1" in dynamic.unsupported(p81, "av1")
    assert "profile 7" in dynamic.unsupported(info(hdr="dv", dv_profile=7, dv_compat=6, dv_el=True, **hdr), "hevc")
    assert "profile 5" in dynamic.unsupported(info(hdr="dv", dv_profile=5, **hdr), "hevc")
    assert "8.4" in dynamic.unsupported(info(hdr="dv", dv_profile=8, dv_compat=4, **hdr), "hevc")
    assert not dynamic.present(info(hdr="hdr10", **hdr))
    monkeypatch.setattr(dynamic, "installed", lambda tool: "dovi" not in tool)
    assert "dovi_tool" in dynamic.unsupported(p81, "hevc") and dynamic.unsupported(info(hdr="hdr10plus", hdr10plus=True, **hdr), "hevc") is None


def test_startup_removes_what_an_interrupted_job_left_behind(tmp_path, monkeypatch):
    from vc import config
    from vc.db import Database
    from vc.pipeline import purge_leftovers
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    media, out = tmp_path / "media" / "Show", tmp_path / "out" / "Show"
    media.mkdir(parents=True), out.mkdir(parents=True)
    (media / "Episode 01.mp4").write_bytes(b"source")
    (media / "Episode 02.mp4").write_bytes(b"source")
    db = Database()
    db.update_settings({"output_dir": str(tmp_path / "out")})
    running = db.add_job(str(media / "Episode 01.mp4"), root=str(tmp_path / "media"))
    db.add_job(str(media / "Episode 02.mp4"), root=str(tmp_path / "media"))  # still queued: nothing of its own to remove
    db.update_job(running, status="encoding")
    work = tmp_path / "cfg" / "tmp" / f"job_{running}"
    (work / "samples").mkdir(parents=True)
    (work / "samples" / "s0.mkv").write_bytes(b"x")
    partial = out / ".Episode 01.mkv.vcpart"
    partial.write_bytes(b"half an encode")
    (out / ".Episode 01.mkv.vcpart.dyn").mkdir()
    (out / ".Episode 01.mkv.vcpart.dyn" / "video.hevc").write_bytes(b"x")
    finished = out / "Episode 00.mkv"
    finished.write_bytes(b"a finished output")
    assert purge_leftovers(db) == 3
    assert not work.exists() and not partial.exists() and not (out / ".Episode 01.mkv.vcpart.dyn").exists()
    assert finished.exists() and (media / "Episode 01.mp4").exists() and (media / "Episode 02.mp4").exists()
    assert purge_leftovers(db) == 0
