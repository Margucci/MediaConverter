"""End-to-end run with the CPU encoder. Needs ffmpeg with libx265 and libvmaf on PATH."""
import os
import subprocess
import threading

import pytest

from vc import config, hardware
from vc.tools import FFMPEG

pytestmark = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    media, out, cfg = tmp_path / "media" / "Show", tmp_path / "out", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    (tmp_path / "s.srt").write_text("1\n00:00:01,000 --> 00:00:04,000\nHello\n")
    (tmp_path / "font.ttf").write_text("not a real font")
    src = media / "Episode 01.mkv"
    subprocess.run([
        FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=24",
        "-f", "lavfi", "-i", "sine=f=440:d=24", "-f", "lavfi", "-i", "sine=f=880:d=24", "-i", str(tmp_path / "s.srt"),
        "-map", "0", "-map", "1", "-map", "2", "-map", "3", "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M",
        "-c:a:0", "flac", "-compression_level:a:0", "0", "-c:a:1", "ac3", "-c:s", "srt", "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=jpn",
        "-attach", str(tmp_path / "font.ttf"), "-metadata:s:t", "mimetype=application/x-truetype-font", str(src),
    ], check=True)
    return src, out, cfg


def run_job(src, settings):
    from vc.db import Database
    from vc.pipeline import Pipeline
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", **settings})
    job_id = db.add_job(str(src), root=os.path.dirname(os.path.dirname(str(src))))
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    return db, db.get_job(job_id)


def test_converts_verifies_and_keeps_every_track(env):
    src, out, _ = env
    db, job = run_job(src, {"output_dir": str(out)})
    assert job["status"] == "done", job["message"]
    assert job["output_path"] == str(out / "Show" / "Episode 01.mkv") and os.path.exists(job["output_path"])
    assert src.exists(), "directory mode must leave the source in place"
    assert 0 < job["output_size"] < job["source_size"]
    assert all(c["ok"] for c in job["detail"]["checks"])
    assert job["detail"]["result"]["vmaf_mean"] >= 96
    # Neither the output nor the untouched source is queued again, even after history is cleared.
    db.delete_jobs(("done",))
    assert db.add_job(job["output_path"]) is None and db.add_job(str(src)) is None
    assert db.ledger_stats() == {"converted": 2}
    stats = db.stats()  # savings survive a cleared history
    assert stats["converted"] == 1 and stats["saved_bytes"] == job["source_size"] - job["output_size"]
    assert db.savings_report()["by_root"][0]["files"] == 1
    # Forcing it through still ends in a skip, because the file carries this app's tag.
    second = db.add_job(job["output_path"], force=True)
    from vc.pipeline import Pipeline
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    assert db.get_job(second)["status"] == "skipped"


def test_replace_mode_swaps_the_original(env):
    src, _, _ = env
    before = src.stat().st_size
    _, job = run_job(src, {"output_mode": "replace"})
    assert job["status"] == "done", job["message"]
    assert src.exists() and src.stat().st_size == job["output_size"] < before
    assert not [p for p in os.listdir(src.parent) if p.endswith(".vcpart")]


def test_unreachable_target_keeps_the_original(env):
    src, out, _ = env
    before = src.stat().st_size
    _, job = run_job(src, {"output_dir": str(out), "vmaf_target": 100.0, "sample_margin": 5.0})
    assert job["status"] == "failed" and "Original kept" in job["message"]
    assert src.stat().st_size == before and not out.exists()
    from vc.db import Database
    db = Database()
    assert db.add_job(str(src)) is None, "a failed file is remembered and not retried on every scan"
    assert db.ledger_clear("failed") == 1 and db.add_job(str(src)) is not None


def test_test_jobs_measure_without_touching_anything(env):
    src, out, _ = env
    from vc.db import Database
    from vc.pipeline import Pipeline
    before = (src.stat().st_size, src.stat().st_mtime)
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "output_dir": str(out)})
    for depth in ("samples", "full"):
        job_id = db.add_job(str(src), options={"test_depth": depth}, kind="test")
        Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
        job = db.get_job(job_id)
        assert job["status"] == "done", job["message"]
        assert job["detail"]["prediction"]["predicted_saving_pct"] > 0
        assert ("result" in job["detail"]) == (depth == "full")
    assert (src.stat().st_size, src.stat().st_mtime) == before and not out.exists()
    assert db.ledger_stats() == {} and db.stats()["converted"] == 0
    assert db.add_job(str(src)) is not None, "a tested file is still eligible for conversion"
    assert len(db.list_jobs(kind="test")) == 2


def test_automatic_audio_and_partial_verification(env, monkeypatch):
    """What it tests: a whole conversion whose verification scores a spaced pass (groups of three, every 12th frame)
    on real video, together with automatic audio. The clip is short, so the limits that keep short files on every
    frame are lowered for this test; the rule itself is tested in test_verification_passes.py."""
    src, out, _ = env
    from vc import pipeline, quality
    from vc.probe import probe
    monkeypatch.setattr(pipeline, "FIRST_PASS_MIN_SECONDS", 0)
    monkeypatch.setattr(quality, "MIN_SCORED", 30)
    # The low floor leaves a wide margin, so the first pass stands and no denser pass follows.
    _, job = run_job(src, {"output_dir": str(out), "audio_mode": "auto", "audio_offer_pct": 0.01,
                           "verify_subsample": 0, "vmaf_floor": 60.0})
    assert job["status"] == "done", job["message"]
    checks = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in checks.values()), checks
    assert checks["quality coverage"]["detail"].startswith("every 12th frame"), checks["quality coverage"]
    assert "the output holds" in checks["frame count"]["detail"], "the frame count covers the whole file whatever was scored"
    # The FLAC track's bitrate is not stated in the file, so it had to be measured to plan anything.
    assert [a["action"] for a in job["detail"]["audio_plan"]] == ["opus", "copy"]
    assert "re-encoded" in job["detail"]["audio_note"]
    assert [a.codec for a in probe(job["output_path"]).audio] == ["opus", "ac3"]
    assert "score" in checks["audio track 1 Opus"]["detail"] and "offset 0.0" in checks["audio track 1 Opus"]["detail"]
    # With the default threshold the same file is left alone: the saving is far below 5% of it.
    from vc import audio
    info = probe(str(src))
    assert info.audio[0].bitrate == 0
    audio.measure_missing_bitrates(info)
    assert info.audio[0].bitrate > 0
    plan, note = audio.resolve(info, "auto", 5.0)
    assert [a["action"] for a in plan] == ["copy", "copy"] and "below" in note


def test_rejected_audio_is_replaced_with_the_original_track(env, monkeypatch):
    src, out, _ = env
    from vc import audiocheck
    from vc.probe import probe
    monkeypatch.setattr(audiocheck, "MOS_MIN_MEAN", 5.1)  # no lossy track can reach this
    _, job = run_job(src, {"output_dir": str(out), "audio_mode": "transparent", "vmaf_floor": 60.0})
    assert job["status"] == "done", job["message"]
    checks = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in checks.values()), checks
    assert "original track kept" in checks["audio track 1 Opus"]["detail"]
    source, result = probe(str(src)), probe(job["output_path"])
    assert [a.codec for a in result.audio] == ["flac", "ac3"]
    assert [(a.language, a.flags) for a in result.audio] == [(a.language, a.flags) for a in source.audio]
    assert (len(result.subtitles), result.attachments) == (len(source.subtitles), source.attachments)
    assert job["detail"]["audio_plan"][0]["action"] == "copy"


def test_the_second_file_is_analyzed_during_the_first_encode_and_encodes_after_it(env, monkeypatch):
    import shutil
    import time
    from vc.db import Database
    from vc.pipeline import Pipeline
    from vc.worker import Manager
    src, out, _ = env
    second = src.with_name("Episode 02.mkv")
    shutil.copy(src, second)
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "output_dir": str(out)})
    first_id, second_id = db.add_job(str(src)), db.add_job(str(second))

    inside, most, lock, real = [0], [0], threading.Lock(), Pipeline._encode_and_verify

    def watched(self, *args):
        with lock:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        try:
            time.sleep(2)  # long enough for the manager to start the next file
            return real(self, *args)
        finally:
            with lock:
                inside[0] -= 1
    monkeypatch.setattr(Pipeline, "_encode_and_verify", watched)

    manager = Manager(db)
    manager.start()
    try:
        deadline = time.time() + 240
        while time.time() < deadline and not all(db.get_job(i)["status"] in ("done", "skipped", "failed") for i in (first_id, second_id)):
            time.sleep(0.2)
    finally:
        manager.stop()
    first, later = db.get_job(first_id), db.get_job(second_id)
    assert first["status"] == "done" and later["status"] == "done", (first["message"], later["message"])
    assert later["started"] < first["finished"], "the second file started while the first was still encoding"
    assert most[0] == 1, "two files were never in the encode stage together"


def test_an_mp4_source_without_track_languages_converts_and_verifies(tmp_path, monkeypatch):
    # MP4 reports an unset language as "und", Matroska as nothing: the same track must not read as changed.
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    src = media / "clip.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=24", "-f", "lavfi", "-i", "sine=f=440:d=24",
                    "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M", "-c:a", "aac", str(src)], check=True)
    _, job = run_job(src, {"output_dir": str(tmp_path / "out")})
    assert job["status"] == "done", job["message"]
    assert all(c["ok"] for c in job["detail"]["checks"]), [c for c in job["detail"]["checks"] if not c["ok"]]
