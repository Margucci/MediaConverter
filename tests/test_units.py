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


def test_balanced_depth_on_nvenc_covers_b_frames_and_none():
    for animation in (True, False):
        labels = [c.label for c in candidates("hevc_nvenc", "balanced", animation)]
        assert labels == ["3 B-frames, middle reference", "no B-frames"]


def test_nvenc_hevc_is_not_held_to_the_main_tier_bitrate_limit():
    args = video_args(candidates("hevc_nvenc", "fast", False)[0], 24, info()).codec
    assert args[args.index("-tier") + 1] == "high"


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


def test_a_hinted_search_reaches_the_same_answer_in_fewer_trials(monkeypatch, tmp_path):
    last_q = [0]

    def encode(src, dst, cand, q, info, cancel=None):
        last_q[0] = q
        open(dst, "w").close()
        return 4000 - 100 * q
    monkeypatch.setattr(quality, "encode_video_only", encode)
    monkeypatch.setattr(quality, "vmaf_frames", lambda *a, **k: [100.0 - last_q[0]] * 200)
    cand = candidates("libx265", "fast", False)[0]          # q range 12 to 30
    plain = quality.search(["s"], cand, info(), str(tmp_path), 85.0, 0.0)
    assert plain.q == 15
    # Whatever the hint, right, near, far or outside the range, the answer is the one the plain search finds.
    for hint in range(5, 40):
        hinted = quality.search(["s"], cand, info(), str(tmp_path), 85.0, 0.0, hint=hint)
        assert hinted.q == 15, hint
        if abs(hint - 15) <= 1:
            assert len(hinted.trials) <= 3 < len(plain.trials), (hint, len(hinted.trials))
        if abs(hint - 15) <= 2:
            assert len(hinted.trials) <= len(plain.trials) + 1, (hint, len(hinted.trials))
    # The extremes still resolve: nothing passes, or everything does.
    assert not quality.search(["s"], cand, info(), str(tmp_path), 99.0, 0.0, hint=20).reached
    assert quality.search(["s"], cand, info(), str(tmp_path), 10.0, 0.0, hint=20).q == cand.spec.q_max


def _finished(n, q, **over):
    job = {"id": n, "kind": "convert", "status": "done", "message": "Verified, 50% smaller", "root": "/media/TV", "finished": 1_800_000_000 + n,
           "source_size": 4_000_000_000, "output_size": 2_000_000_000,
           "detail": {"source": {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "fps": 23.976, "duration": 1440.0, "video_bitrate": 8_000_000},
                      "content": "live_action", "search": [{"trials": [1, 2, 3, 4, 5]}],
                      "prediction": {"encoder": "hevc_nvenc", "config": "5 B-frames", "q": q, "sample_vmaf": 97.0, "sample_p1": 93.5},
                      "attempts": [{"vmaf": {"mean": 96.8, "p1": 92.4}}],
                      "result": {"encoder": "hevc_nvenc", "config": "5 B-frames", "q": q, "vmaf_mean": 96.8, "vmaf_p1": 92.4},
                      "timing": {"search_seconds": 60, "encode_seconds": 300, "verify_seconds": 240, "encode_fps": 115.0}}}
    job.update(over)
    if job["status"] != "done":  # in these examples the file was turned away before any search
        for key in ("prediction", "result", "attempts", "search"):
            del job["detail"][key]
    return job


def test_the_search_start_is_learned_from_similar_files_and_statistics_can_be_reset(tmp_path, monkeypatch):
    from vc import config, learn
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    db = Database()
    settings = db.settings()
    new_file = info(codec="h264", video_bitrate=8_500_000)
    assert learn.predict(db, new_file, "live_action", "hevc_nvenc", settings) is None, "no history: the fixed start is used"
    for n, q in enumerate([22, 23, 23]):
        learn.record(db, _finished(n, q), settings)
    learn.record(db, _finished(9, 27, kind="test", status="done"), settings)  # a Test bench result counts too
    start = learn.predict(db, new_file, "live_action", "hevc_nvenc", settings)
    assert start == {"q": 23, "based_on": 3, "lowest": 22, "highest": 23}, "the three that agree decide; the outlier at 27 does not"
    # Not similar: another encoder, another codec, another resolution, HDR, a far lower bitrate, or other quality demands.
    assert learn.predict(db, new_file, "live_action", "libx265", settings) is None
    assert learn.predict(db, info(codec="hevc", video_bitrate=8_500_000), "live_action", "hevc_nvenc", settings) is None
    assert learn.predict(db, info(codec="h264", width=3840, height=2160, video_bitrate=34_000_000), "live_action", "hevc_nvenc", settings) is None
    assert learn.predict(db, info(codec="h264", video_bitrate=8_500_000, hdr="hdr10"), "live_action", "hevc_nvenc", settings) is None
    assert learn.predict(db, info(codec="h264", video_bitrate=2_000_000), "live_action", "hevc_nvenc", settings) is None
    assert learn.predict(db, new_file, "live_action", "hevc_nvenc", {**settings, "vmaf_target": 94.0}) is None
    assert learn.predict(db, new_file, "live_action", "hevc_nvenc", {**settings, "learned_start": False}) is None
    # Files of the same content type decide when there are enough of them.
    for n, q in enumerate([18, 18, 19]):
        job = _finished(20 + n, q)
        job["detail"]["content"] = "animation"
        learn.record(db, job, settings)
    assert learn.predict(db, new_file, "animation", "hevc_nvenc", settings)["q"] == 18
    assert learn.predict(db, new_file, "live_action", "hevc_nvenc", settings)["q"] == 23

    learn.record(db, _finished(30, 0, status="skipped", message="Predicted saving 4.0% is below the 10% threshold; original kept", output_size=0), settings)
    learn.record(db, _finished(31, 0, status="failed", message="Verification failed: duration (1s vs 2s)", output_size=0), settings)
    learn.record(db, _finished(32, 0, status="cancelled"), settings)
    stats = learn.statistics(db)
    totals = stats["totals"]
    assert (totals["processed"], totals["converted"], totals["kept"], totals["failed"]) == (8, 6, 1, 1), "tests and cancelled jobs are not counted"
    assert totals["saved_bytes"] == 6 * 2_000_000_000 and totals["saved_pct"] == 50.0 and totals["vmaf_mean"] == 96.8
    assert stats["by_codec"][0]["name"] == "h264" and stats["by_resolution"][0]["name"] == "1080p" and stats["by_root"][0]["name"] == "/media/TV"
    assert {(r["status"], r["category"]) for r in stats["reasons"]} == {("skipped", "Saving below the minimum"), ("failed", "Verification failed")}
    assert stats["encoders"][0] == {"name": "hevc_nvenc · 5 B-frames", "files": 6, "median_q": 20.5, "fps": 115.0, "saved_bytes": 12_000_000_000}
    group = stats["learned"]["groups"][0]
    assert stats["learned"]["files"] == 7 and stats["learned"]["from_tests"] == 1 and group["usable"] and group["p1_gap"] == 1.1

    # Resetting the counters empties the statistics and the dashboard total, and leaves the learned data alone.
    db.record_saving("/media/TV/a.mkv", "/media/TV", 4_000_000_000, 2_000_000_000)
    assert db.stats()["saved_bytes"] == 2_000_000_000
    db.set_meta("stats_since", 1_900_000_000)
    assert learn.statistics(db)["totals"]["processed"] == 0 and learn.statistics(db)["learned"]["files"] == 7
    assert learn.predict(db, new_file, "live_action", "hevc_nvenc", settings)["q"] == 23
    # Resetting the learned data is separate.
    db.set_meta("learning_since", 1_900_000_000)
    assert learn.predict(db, new_file, "live_action", "hevc_nvenc", settings) is None and learn.statistics(db)["learned"]["files"] == 0
    # Similar files that needed very different levels give no start: a wrong start costs more trials than it saves.
    for n, q in enumerate([14, 20, 26, 31]):
        learn.record(db, _finished(40 + n, q, finished=1_900_000_100 + n), settings)
    assert learn.predict(db, new_file, "live_action", "hevc_nvenc", settings) is None


def test_every_skip_and_failure_message_has_a_category():
    from vc import learn
    for status, needle, label in learn.CATEGORIES:
        assert learn.categorize(status, f"x {needle} y") in {label, *[l for s, n, l in learn.CATEGORIES if s == status]}
    assert learn.categorize("skipped", "Dolby Vision and HDR10+ source; original kept so the dynamic metadata is not lost.") == "Dolby Vision or HDR10+ left untouched"
    assert learn.categorize("skipped", "Source is already HEVC at 0.050 bits per pixel, below the 0.18 floor; little to gain") == "Below the bitrate floor (by setting)"
    assert learn.categorize("failed", "Original kept: hevc_nvenc did not reach the quality target on the full file") == "Quality target not reached"
    assert learn.categorize("failed", "ffmpeg exited with code 1") == "Error" and learn.categorize("done", "") == "Converted"


def test_the_queue_can_run_the_biggest_expected_saving_first(tmp_path, monkeypatch):
    from vc import config, learn
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    db = Database()
    settings = db.settings()
    h264 = {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "bpp": 0.16, "skip": ""}
    hevc = {"codec": "hevc", "width": 3840, "height": 2160, "hdr": "hdr10", "bpp": 0.04, "skip": ""}
    files = {"small h264": (1_000_000, h264), "large hevc": (3_000_000, hevc), "mid h264": (2_000_000, h264),
             "untouched": (9_000_000, {**hevc, "skip": "Dolby Vision source; original kept"}), "not looked at": (8_000_000, None)}
    ids = {}
    for name, (size, facts) in files.items():
        path = tmp_path / f"{name}.mkv"
        with open(path, "wb") as f:
            f.truncate(size)
        ids[name] = db.add_job(str(path))
        if facts:
            db.update_job(ids[name], facts=facts)

    def rank():
        table = learn.saving_table(db, settings)
        db.set_estimates({j["id"]: learn.expected_saving(table, j["facts"], j["source_size"]) for j in db.waiting(looked_at=True)})
        return [next(n for n, i in ids.items() if i == j["id"]) for j in db.list_jobs(["queued"], order="savings")]

    assert [j["id"] for j in db.list_jobs(["queued"])] == sorted(ids.values()), "the default is the order added"
    assert rank() == ["large hevc", "mid h264", "small h264", "untouched", "not looked at"], "no history: by size, untouched files last"
    # History: H.264 at this bitrate halves; low-bitrate 2160p HEVC is kept as it is.
    for n in range(3):
        learn.record(db, _finished(n, 23), settings)
        learn.record(db, _finished(10 + n, 0, status="skipped", message="Predicted saving 2.0% is below the 10% threshold; original kept",
                                   detail={"source": {"codec": "hevc", "width": 3840, "height": 2160, "hdr": "hdr10", "fps": 23.976,
                                                      "duration": 7200.0, "video_bitrate": 8_000_000},
                                           "content": "live_action", "prediction": {"predicted_size": 3_900_000_000},
                                           "result": {}, "attempts": [], "search": []}), settings)
    assert rank() == ["mid h264", "small h264", "large hevc", "untouched", "not looked at"], "history outranks size"
    assert db.get_job(ids["mid h264"])["estimate"] == 1_000_000 and db.get_job(ids["large hevc"])["estimate"] == 0
    assert db.claim_next("savings")["id"] == ids["mid h264"] and db.claim_next("added")["id"] == ids["small h264"]
    db.forget_estimates()
    assert all(j["estimate"] is None and j["facts"] is None for j in db.list_jobs(["queued"]))


def test_the_next_file_is_analyzed_while_the_current_one_encodes(tmp_path, monkeypatch):
    import threading
    import pytest
    from vc import config
    from vc.db import Database
    from vc.tools import Cancelled
    from vc.worker import Manager
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    manager = Manager(Database())
    on, off = {"concurrency": 1, "lookahead": True}, {"concurrency": 1, "lookahead": False}
    assert manager._room(on)
    manager._running[1] = threading.Event()
    assert not manager._room(on), "the first file is still being analyzed"
    assert manager._enter_encode(1, manager._running[1], lambda: None) < 1
    assert manager._room(on) and not manager._room(off), "it reached its encode stage: one more may start, if look-ahead is on"
    manager._running[2] = threading.Event()
    assert not manager._room(on), "one file ahead at most"

    notes, entered = [], []
    waiter = threading.Thread(target=lambda: entered.append(manager._enter_encode(2, manager._running[2], lambda: notes.append("waiting"))))
    waiter.start()
    waiter.join(1.2)
    assert waiter.is_alive() and notes == ["waiting"] and not entered, "the second file waits for the encode stage"
    with manager._lock:  # what the end of the first job does
        manager._running.pop(1)
        manager._encoding.discard(1)
    waiter.join(3)
    assert entered and entered[0] >= 1 and manager._encoding == {2}

    manager._running[3] = threading.Event()
    manager._running[3].set()
    with pytest.raises(Cancelled):
        manager._enter_encode(3, manager._running[3], lambda: None)


def test_results_from_earlier_versions_are_carried_into_statistics_once(tmp_path, monkeypatch):
    from vc import config, learn
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    db = Database()
    settings = db.settings()
    # An earlier version converted one file whose history row was since cleared, and kept another that is still in history.
    db.record_saving("/media/TV/Show/Episode 01.mkv", "/media/TV", 6_000_000_000, 1_300_000_000)
    kept = tmp_path / "Episode 02.mkv"
    kept.write_bytes(b"x")
    job_id = db.add_job(str(kept), root=str(tmp_path))
    db.update_job(job_id, status="skipped", message="Predicted saving 2.0% is below the 10% threshold; original kept", finished=1_700_000_000.0,
                  detail={"source": {"codec": "hevc", "width": 1920, "height": 1080, "hdr": "sdr", "fps": 24, "duration": 60, "video_bitrate": 2_000_000}})
    assert db.stats()["counts"] == {} and db.stats()["saved_bytes"] == 4_700_000_000, "the state the bug showed: a saving with no counts"
    carry = lambda: db.backfill_outcomes(lambda job: learn.record(db, job, {**settings, "vmaf_target": 0, "sample_margin": 0, "vmaf_floor": 0}))
    assert carry() == 2 and carry() == 0
    stats = db.stats()
    assert stats["counts"] == {"done": 1, "skipped": 1} and stats["saved_bytes"] == 4_700_000_000
    totals = learn.statistics(db)["totals"]
    assert (totals["converted"], totals["kept"], totals["saved_bytes"]) == (1, 1, 4_700_000_000)
    db.delete_jobs(("skipped",))
    assert db.stats()["counts"] == {"done": 1, "skipped": 1}, "clearing the history changes neither the counts nor the saving"
    assert learn.predict(db, info(codec="hevc", video_bitrate=2_000_000), "live_action", "hevc_nvenc", settings) is None


def test_memory_is_split_into_this_app_the_zfs_cache_and_everything_else(tmp_path, monkeypatch):
    from vc import telemetry
    gb = 1024 ** 3
    (tmp_path / "meminfo").write_text(f"MemTotal:       {500 * gb // 1024} kB\nMemFree:        {10 * gb // 1024} kB\nMemAvailable:   {45 * gb // 1024} kB\n")
    (tmp_path / "arcstats").write_text(f"13 1 0x01 147 39984 4264767 1068394522\nname                            type data\nhits                            4    123\nsize                            4    {398 * gb}\n")
    (tmp_path / "memory.current").write_text(f"{3 * gb}\n")
    (tmp_path / "memory.stat").write_text(f"anon {gb}\nfile {2 * gb}\ninactive_file {gb}\n")
    monkeypatch.setattr(telemetry, "MEMINFO", str(tmp_path / "meminfo"))
    monkeypatch.setattr(telemetry, "ARCSTATS", str(tmp_path / "arcstats"))
    monkeypatch.setattr(telemetry, "CGROUP", str(tmp_path))
    m = telemetry._memory()
    assert m == {"total": 500 * gb, "used": 455 * gb, "free": 45 * gb, "app": 2 * gb, "zfs_cache": 398 * gb, "other": 55 * gb}
    # No ZFS and no container accounting: the parts are unknown and everything used is "other".
    monkeypatch.setattr(telemetry, "ARCSTATS", str(tmp_path / "absent"))
    monkeypatch.setattr(telemetry, "CGROUP", str(tmp_path / "absent"))
    m = telemetry._memory()
    assert (m["app"], m["zfs_cache"], m["other"], m["free"]) == (None, None, 455 * gb, 45 * gb)


def test_utilisation_history_keeps_longer_ranges_as_averages(monkeypatch):
    from vc import telemetry
    clock = [1_000_080.0]  # the start of a twelve-minute span
    monkeypatch.setattr(telemetry.time, "time", lambda: clock[0])
    monkeypatch.setattr(telemetry, "_events", telemetry.deque(maxlen=600))
    sampler = telemetry.Sampler()
    for i in range(300):  # ten minutes of samples, GPU busy in the second half
        clock[0] += 2
        point = {"t": round(clock[0]), "cpu": 20.0, "gpu": 80.0 if i >= 150 else 0.0, "enc": None, "vram": 10.0, "ram": 50.0}
        for series in sampler._series.values():
            series.add(point)
        if i == 150:
            telemetry.mark("Encoding", 7)
    short, quarter, day = sampler.history("2m"), sampler.history("15m"), sampler.history("24h")
    assert len(short["points"]) == 60 and short["seconds"] == 120 and short["events"] == []
    assert 39 <= len(quarter["points"]) <= 41 and quarter["seconds"] == 900
    assert quarter["points"][0]["gpu"] == 0.0 and quarter["points"][-1]["gpu"] == 80.0 and quarter["points"][-1]["enc"] is None
    assert quarter["events"] == [{"t": 1_000_382.0, "label": "Encoding", "job": 7}]
    assert len(day["points"]) == 1 and day["points"][0]["gpu"] == 40.0, "the span still filling is included"
    assert sampler.history("nonsense")["range"] == "2m"


def test_gpu_decoding_is_only_used_where_it_was_asked_for_and_proven(monkeypatch):
    from vc import hardware
    from vc.encoders import Candidate
    plain, on_gpu = info(codec="h264"), info(codec="h264", gpu_decode=True)
    assert video_args(Candidate("hevc_nvenc", "x"), 24, plain).pre_input == []
    assert video_args(Candidate("hevc_nvenc", "x"), 24, on_gpu).pre_input == ["-hwaccel", "cuda"]
    assert video_args(Candidate("libx265", "x"), 24, on_gpu).pre_input == [], "the CPU encoder keeps the CPU decoder"
    # No NVIDIA encoder here: the self-test says so and nothing is switched on.
    monkeypatch.setattr(hardware, "_decode", None)
    monkeypatch.setattr(hardware, "detect", lambda force=False: {"libx265": {"available": True}, "hevc_nvenc": {"available": False}})
    tested = hardware.gpu_decode()
    assert tested == {"applicable": False, "available": False, "measure": False, "detail": "no working NVIDIA encoder on this system"}


def test_the_decode_self_test_compares_pictures_and_refuses_a_mismatch(monkeypatch):
    from vc import hardware
    monkeypatch.setattr(hardware, "_decode", None)
    monkeypatch.setattr(hardware, "detect", lambda force=False: {"hevc_nvenc": {"available": True}})
    calls = []

    class Done:
        stdout = "MD5=same"

    def fake_run(cmd, timeout=0):
        calls.append(cmd)
        out = Done()
        # The measurement build "decodes differently" on the GPU in this scenario.
        if cmd[0] == hardware.FFMPEG_VMAF and "-hwaccel" in cmd and "md5" in cmd:
            out.stdout = "MD5=different"
        return out
    monkeypatch.setattr(hardware, "run", fake_run)
    monkeypatch.setattr(hardware, "FFMPEG", "/enc/ffmpeg")
    monkeypatch.setattr(hardware, "FFMPEG_VMAF", "/vmaf/ffmpeg")
    tested = hardware.gpu_decode()
    assert tested["available"] is True and tested["measure"] is False and "pictures differ" in tested["detail"]
    assert any(c[0] == "/enc/ffmpeg" and "-hwaccel" in c and "hevc_nvenc" in c for c in calls), "the encode path itself is tried too"


def test_the_search_stops_at_the_encoders_bitrate_ceiling(tmp_path, monkeypatch):
    last_q = [0]

    def capped(src, dst, cand, q, info, cancel=None):
        last_q[0] = q
        open(dst, "w").close()
        return min(4000 - 100 * q, 1900)   # the encoder never spends more than 1900 bytes

    monkeypatch.setattr(quality, "encode_video_only", capped)
    monkeypatch.setattr(quality, "vmaf_frames", lambda *a, **k: [80.0] * 200)   # the target is never met
    cand = candidates("libx265", "fast", False)[0]          # q range 12 to 30, first trial at 20
    found = quality.search(["s"], cand, info(), str(tmp_path), 85.0, 0.0)
    # q 20 gives 1900 bytes; the next trial asks for more quality and gets the same size, so it ends there.
    assert found.ceiling and not found.reached and [t.q for t in found.trials] == [20, 15]
    assert found.to_dict()["ceiling"] is True

    def free(src, dst, cand, q, info, cancel=None):
        last_q[0] = q
        open(dst, "w").close()
        return 4000 - 100 * q

    monkeypatch.setattr(quality, "encode_video_only", free)
    unbounded = quality.search(["s"], cand, info(), str(tmp_path), 85.0, 0.0)
    assert not unbounded.ceiling and len(unbounded.trials) > 2, "an output that keeps growing is searched to the end"


def test_the_search_reports_where_its_time_went(tmp_path, monkeypatch):
    import time as clock

    def encode(src, dst, cand, q, info, cancel=None):
        clock.sleep(0.02)
        open(dst, "w").close()
        return 4000 - 100 * q

    def score(*a, **k):
        clock.sleep(0.01)
        return [90.0] * 50

    monkeypatch.setattr(quality, "encode_video_only", encode)
    monkeypatch.setattr(quality, "vmaf_frames", score)
    found = quality.search(["a", "b"], candidates("libx265", "fast", False)[0], info(), str(tmp_path), 85.0, 0.0)
    runs = 2 * len(found.trials)
    assert found.encode_seconds >= 0.02 * runs * 0.9 and found.score_seconds >= 0.01 * runs * 0.9
    assert found.encode_seconds > found.score_seconds
    shown = found.to_dict()
    assert shown["encode_seconds"] > 0 and shown["score_seconds"] > 0


def test_every_changelog_version_has_highlights():
    import pathlib
    import re
    text = (pathlib.Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text()
    entries = re.split(r"^## \[", text, flags=re.M)[1:]
    assert len(entries) >= 4
    for entry in entries:
        version = entry.split("]")[0]
        section = re.search(r"^### Highlights\n(.*?)(?=^### )", entry, flags=re.M | re.S)
        assert section, f"version {version} has no Highlights section"
        bullets = [line for line in section.group(1).splitlines() if line.startswith("- ")]
        assert 2 <= len(bullets) <= 6, f"version {version}: highlights are meant to be a few lines"


def test_gpu_decoding_is_on_by_default_and_silent_without_an_nvidia_encoder(monkeypatch):
    from vc import config, hardware
    assert config.DEFAULTS["hw_decode"] is True
    monkeypatch.setattr(hardware, "_decode", None)
    monkeypatch.setattr(hardware, "detect", lambda force=False: {"libx265": {"available": True}})
    tested = hardware.gpu_decode()
    assert tested["applicable"] is False and tested["available"] is False and tested["measure"] is False


def test_nvidia_readings_include_the_decoder(monkeypatch):
    import subprocess
    import types
    from vc import hardware
    asked = []

    def run(cmd, **kwargs):
        asked.append(cmd)
        return types.SimpleNamespace(stdout="NVIDIA GeForce RTX 3050, 23, 96, 41, 410, 6144, 47\nbroken line\n")

    monkeypatch.setattr(hardware.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(subprocess, "run", run)
    gpus = hardware.gpu_stats()
    assert "utilization.decoder" in asked[0][1]
    assert gpus == [{"name": "NVIDIA GeForce RTX 3050", "load": 23.0, "encoder_load": 96.0, "decoder_load": 41.0,
                     "mem_used_mb": 410.0, "mem_total_mb": 6144.0, "temp_c": 47.0}]
    from vc import telemetry
    assert "dec" in telemetry.METRICS
