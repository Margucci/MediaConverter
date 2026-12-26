"""Converted audio is measured before the video is encoded.

What is tested: a track that is to be re-encoded is encoded on its own and checked before the
sample search; after the full encode the track in the output is confirmed to be the same packets
instead of being measured again; a rejected track goes back to "copy" before the encode, so no
remux is needed afterwards; when the packet listing cannot be compared, the track is measured on
the output as it was before 0.7.0. Needs ffmpeg with libx265, libvmaf and libopus on PATH.
"""
import os
import subprocess
import threading

import pytest

from vc import audiocheck, config, hardware
from vc.tools import FFMPEG

pytestmark = pytest.mark.skipif(not (hardware.has_libvmaf() and audiocheck.available()), reason="ffmpeg with libvmaf and the audio measure are required")

SETTINGS = {"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "vmaf_floor": 60.0}


@pytest.fixture()
def source(tmp_path, monkeypatch):
    """24 seconds of video with a lossless track (worth converting) and an AC-3 track (left alone).

    The lossless tone is written at FLAC compression level 0, about 143 kb/s. At the default level one
    ffmpeg build writes it at 126 kb/s and another at 99, either side of the 120 kb/s below which a
    track counts as already small and is left alone.
    """
    media, cfg = tmp_path / "media" / "Show", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    src = media / "Episode 01.mkv"
    subprocess.run([
        FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=24",
        "-f", "lavfi", "-i", "sine=f=440:d=24", "-f", "lavfi", "-i", "sine=f=880:d=24",
        "-map", "0", "-map", "1", "-map", "2", "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M",
        "-c:a:0", "flac", "-compression_level:a:0", "0", "-c:a:1", "ac3", str(src),
    ], check=True)
    return src, tmp_path / "out"


def convert(src, out, **settings):
    from vc.db import Database
    from vc.pipeline import Pipeline
    db = Database()
    db.update_settings({**SETTINGS, "output_dir": str(out), **settings})
    job_id = db.add_job(str(src), root=os.path.dirname(os.path.dirname(str(src))))
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    return db.get_job(job_id)


def steps(job, name):
    return [s for s in job["detail"]["timing"]["steps"] if s["step"] == name]


def test_an_accepted_track_is_measured_once_before_the_encode(source):
    src, out = source
    from vc.probe import probe
    job = convert(src, out, audio_mode="transparent")
    assert job["status"] == "done", job["message"]
    checks = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in checks.values()), checks
    row = checks["audio track 1 Opus"]["detail"]
    assert "measured before the encode" in row and "is the same" in row and "packets" in row and "score" in row
    assert [a.codec for a in probe(job["output_path"]).audio] == ["opus", "ac3"]
    order = [s["step"] for s in job["detail"]["timing"]["steps"]]
    assert order.index("audio_check") < order.index("search") < order.index("encode"), order
    assert [s["when"] for s in steps(job, "audio_check")] == ["before the encode"], "it was not measured a second time"
    plan = job["detail"]["audio_plan"][0]
    assert plan["action"] == "opus" and plan["saved_bytes"] > 0 and "score" in plan["check"]["detail"]
    attempt = job["detail"]["attempts"][0]
    assert {"encode_seconds", "verify_seconds", "score_seconds", "audio_check_seconds"} <= set(attempt)
    assert not [f for f in os.listdir(config.TEMP_DIR) if f.startswith("job_")], "the work folder with the trial audio file is gone"


def test_a_rejected_track_is_set_back_to_copy_before_anything_is_encoded(source, monkeypatch):
    src, out = source
    from vc.pipeline import Pipeline
    from vc.probe import probe
    monkeypatch.setattr(audiocheck, "MOS_MIN_MEAN", 5.1)  # no lossy track can reach this
    plans, real = [], Pipeline._encode_full

    def watched(self, info, cand, q, plan):
        plans.append([a["action"] for a in plan])
        return real(self, info, cand, q, plan)
    monkeypatch.setattr(Pipeline, "_encode_full", watched)
    monkeypatch.setattr(Pipeline, "_restore_audio", lambda *a, **k: pytest.fail("nothing is left to put back after the encode"))
    job = convert(src, out, audio_mode="transparent")
    assert job["status"] == "done", job["message"]
    assert plans == [["copy", "copy"]], "the encode already copied the original track"
    checks = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in checks.values()), checks
    assert "original track kept" in checks["audio track 1 Opus"]["detail"]
    assert [a.codec for a in probe(job["output_path"]).audio] == ["flac", "ac3"]
    assert job["detail"]["audio_plan"][0]["action"] == "copy" and not job["detail"]["audio_plan"][0]["saved_bytes"]
    video_only = job["output_size"] / job["source_size"]
    predicted = 1 - job["detail"]["prediction"]["predicted_saving_pct"] / 100
    assert abs(predicted - video_only) < 0.15, "the predicted saving no longer counts on the rejected track"


def test_a_track_whose_packets_cannot_be_compared_is_measured_on_the_output(source, monkeypatch):
    src, out = source
    from vc.pipeline import Pipeline
    monkeypatch.setattr(Pipeline, "_digest", staticmethod(lambda path: ""))
    job = convert(src, out, audio_mode="transparent")
    assert job["status"] == "done", job["message"]
    checks = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in checks.values()), checks
    assert "score" in checks["audio track 1 Opus"]["detail"] and "measured before the encode" not in checks["audio track 1 Opus"]["detail"]
    assert [s["when"] for s in steps(job, "audio_check")] == ["before the encode", "after the encode"]


def test_a_track_that_changed_during_the_encode_is_caught(source, monkeypatch):
    src, out = source
    from vc.pipeline import Pipeline
    real, calls = Pipeline._digest, [0]

    def altered(path):
        calls[0] += 1
        found = real(path)
        return found + "x" if calls[0] > 1 and found else found   # the listing of the full encode reads differently
    monkeypatch.setattr(Pipeline, "_digest", staticmethod(altered))
    job = convert(src, out, audio_mode="transparent")
    assert job["status"] == "done", job["message"]
    assert [s["when"] for s in steps(job, "audio_check")] == ["before the encode", "after the encode"], "a different listing is not trusted"
