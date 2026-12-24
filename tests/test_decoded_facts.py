"""Facts taken from the file as it decodes instead of from its header: frame count, frame rate and
video bitrate. Also how progress is reported while the search runs.

End-to-end with the CPU encoder; needs ffmpeg with libx265 and libvmaf on PATH. One conversion is
run per source and every test reads its record. What each test checks is stated in its first line.
"""
import os
import subprocess
import threading

import pytest

from vc import config, hardware, pipeline
from vc.tools import FFMPEG

pytestmark = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
SECONDS, FPS = 24, 24


def convert(folder, monkeypatch_target=None, header=None, stated_frames=None):
    """Make a source, convert it, and return (database, job, progress reports)."""
    media, out, cfg = folder / "media" / "Show", folder / "out", folder / "cfg"
    media.mkdir(parents=True)
    config.DATA_DIR, config.TEMP_DIR, config.MEDIA_ROOTS = str(cfg), str(cfg / "tmp"), [str(folder / "media")]
    src = media / "Episode 01.mkv"
    tags = ["-metadata:s:v:0", f"NUMBER_OF_FRAMES={stated_frames}"] if stated_frames else []
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={FPS}:d={SECONDS}",
                    "-f", "lavfi", "-i", f"sine=f=440:d={SECONDS}", "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M",
                    "-c:a", "ac3", *tags, str(src)], check=True)
    from vc.db import Database
    db = Database()
    db.update_settings({"search_depth": "balanced", "sample_seconds": 3, "hardware": "cpu", "output_dir": str(out)})
    job_id = db.add_job(str(src), root=str(folder / "media"))
    reports = []
    update = db.update_job

    def recording(job, **fields):
        if "progress" in fields or "message" in fields:
            reports.append((fields.get("status"), fields.get("progress"), fields.get("message")))
        return update(job, **fields)

    db.update_job = recording
    real_probe = pipeline.probe
    if header:
        def doctored(path):
            info = real_probe(path)
            if path == str(src):
                for name, value in header.items():
                    setattr(info, name, value)
            return info
        pipeline.probe = doctored
    try:
        pipeline.Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    finally:
        pipeline.probe = real_probe
    return db, db.get_job(job_id), reports


@pytest.fixture(scope="module")
def saved_config():
    keep = (config.DATA_DIR, config.TEMP_DIR, config.MEDIA_ROOTS)
    yield
    config.DATA_DIR, config.TEMP_DIR, config.MEDIA_ROOTS = keep


@pytest.fixture(scope="module")
def plain(tmp_path_factory, saved_config):
    """A source whose header is right."""
    return convert(tmp_path_factory.mktemp("plain"))


@pytest.fixture(scope="module")
def wrong_count(tmp_path_factory, saved_config):
    """A source whose header states 999 frames; it really holds 576."""
    return convert(tmp_path_factory.mktemp("count"), stated_frames=999)


@pytest.fixture(scope="module")
def wrong_rate(tmp_path_factory, saved_config):
    """A source read as 30 frames per second with no frame count; it really runs at 24."""
    return convert(tmp_path_factory.mktemp("rate"), header={"fps": 30.0, "frames": 720, "frames_derived": True})


def checks(job):
    return {c["name"]: c for c in job["detail"]["checks"]}


def test_a_correct_header_converts_without_warnings_or_issues(plain):
    """What it tests: the ordinary case stays clean: every check passes, nothing is warned about, nothing is listed."""
    db, job, _ = plain
    assert job["status"] == "done", job["message"]
    assert all(c["ok"] for c in job["detail"]["checks"]) and "warnings" not in job["detail"]
    assert checks(job)["frame count"]["detail"] == (f"{SECONDS * FPS} scored vs {SECONDS * FPS} decoded from the source; "
                                                    f"the output holds {SECONDS * FPS} video frames")
    assert db.issue_count() == 0


def test_the_source_video_bitrate_is_measured_while_the_file_is_encoded(plain):
    """What it tests: the real size of the video stream is counted during the encode, and the output's average and peak bitrate are recorded."""
    _, job, _ = plain
    src = job["detail"]["source"]
    assert abs(src["video_bitrate_measured"] - src["video_bitrate"]) <= 0.10 * src["video_bitrate_measured"], src
    attempt = job["detail"]["attempts"][-1]
    assert attempt["bitrate"]["peak_mbps"] >= attempt["bitrate"]["avg_mbps"] > 0
    out_video = attempt["bitrate"]["avg_mbps"] * 1e6 / 8 * SECONDS
    assert out_video < job["output_size"] and out_video > 0.5 * (job["output_size"] - 384_000 / 8 * SECONDS), "it is the video's share of the output"
    assert attempt["encode_seconds"] > 0 and attempt["verify_seconds"] > 0, "each attempt keeps its own timing"
    assert not os.path.exists(os.path.join(config.TEMP_DIR, f"job_{job['id']}")), "the packet figures are scratch files and are gone"


def test_progress_through_the_search_only_moves_forward_and_names_the_configuration(plain):
    """What it tests: the bar for the sampling stage never goes back, is not parked at one value, and says which configuration and trial is running."""
    _, job, reports = plain
    stage, sampling = None, []
    for status, progress, message in reports:
        stage = status or stage
        if stage == "sampling" and progress is not None:
            sampling.append((progress, message or ""))
    values = [p for p, _ in sampling]
    assert values == sorted(values) and values[0] == 0 and 0.5 < values[-1] < 1.0
    assert len(set(values)) >= 8, "it moves in many small steps"
    text = " | ".join(m for _, m in sampling)
    assert "Extracting sample 1 of" in text and "configuration 1 of 2" in text and "configuration 2 of 2" in text and "trial 1 at q" in text
    assert job["detail"]["search"][0]["method"] == "combined" and job["detail"]["timing"]["sample_method"] == "combined"
    assert job["detail"]["quality_step"]["step"] == 0.5 and "acts on half a step" in job["detail"]["quality_step"]["test"]


def test_a_wrong_frame_count_in_the_header_is_a_warning_not_a_failure(wrong_count):
    """What it tests: the count is checked against what the source decodes to; the disagreeing header is shown on the job.

    The app dealt with it, so since 0.7.0 it is not put on the Issues list when the job finishes."""
    db, job, _ = wrong_count
    assert job["status"] == "done", job["message"]
    assert checks(job)["frame count"]["ok"] and "576 decoded from the source" in checks(job)["frame count"]["detail"]
    warning = job["detail"]["warnings"][0]
    assert warning["kind"] == "frame_mismatch" and "states 999 frames, but it decodes to 576" in warning["text"]
    assert db.issues() == [], "a warning the app handled stays on the job only"
    assert warning["data"]["stated_frames"] == 999 and warning["data"]["decoded_frames"] == 576, "the figures stay with the job"


def test_a_wrong_frame_rate_in_the_header_is_a_warning_not_a_failure(wrong_rate):
    """What it tests: the output's frame rate is accepted when it matches the measured rate, and the header's figure is reported."""
    db, job, _ = wrong_rate
    assert job["status"] == "done", job["message"]
    rate = checks(job)["frame rate"]
    assert rate["ok"] and "measured (576 frames" in rate["detail"] and "the header states 30.000" in rate["detail"]
    assert [w["kind"] for w in job["detail"]["warnings"]] == ["frame_mismatch"]
    assert "30.000 frames per second" in job["detail"]["warnings"][0]["text"] and db.issue_count() == 0
