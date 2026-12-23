"""How a search that cannot finish is reported: a bitrate ceiling, an encoder that fails every
time, a file that cannot be converted at all.

The search itself is replaced by a stand-in where the outcome is the subject. Needs ffmpeg on
PATH to make the small sources. What each test checks is stated in its first line.
"""
import os
import subprocess
import threading

import pytest

from vc import config, quality
from vc.encoders import candidates
from vc.quality import Score, SearchResult, Trial
from vc.tools import FFMPEG, ToolError


@pytest.fixture()
def env(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Show", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path / "out"


def source(media, name="Episode 01.mkv", video=("-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M"), audio=("-c:a", "ac3")):
    path = media / name
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=24", "-f", "lavfi", "-i", "sine=f=440:d=24",
                    *video, *audio, str(path)], check=True)
    return path


def run_job(src, out, kind="convert", **settings):
    from vc.db import Database
    from vc.pipeline import Pipeline
    db = Database()
    db.update_settings({"search_depth": "extended", "sample_seconds": 3, "hardware": "cpu", "cpu_fallback": True, "output_dir": str(out), **settings})
    job_id = db.add_job(str(src), root=os.path.dirname(os.path.dirname(str(src))), kind=kind)
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    return db, db.get_job(job_id)


def trial(q, mean, p1, size, passed):
    return Trial(q, Score(mean, p1, p1 - 5, 400), size, passed)


def test_a_bitrate_ceiling_ends_the_search_and_asks_for_a_program_change(env, monkeypatch):
    """What it tests: after the first configuration meets a ceiling no other is searched, the failure says what to do, and it is listed."""
    media, out = env
    searched = []

    def search(samples, cand, info, workdir, target, floor, **more):
        searched.append(cand.label)
        trials = [trial(26, 95.1, 91.0, 2_000_000, False), trial(22, 95.6, 91.2, 2_050_000, False), trial(17, 95.6, 91.2, 2_050_000, False)]
        return SearchResult(cand, None, None, 0, trials, ceiling=True)

    monkeypatch.setattr(quality, "search", search)
    db, job = run_job(source(media), out)
    assert searched == [candidates("libx265", "extended", False)[0].label], "one configuration, not all of them"
    assert job["status"] == "failed" and job["detail"]["needs_program_change"] is True
    assert "bitrate ceiling" in job["message"] and "From q 22 to q 17" in job["message"] and "take it back to Claude" in job["message"]
    assert job["detail"]["ceiling"]["q"] == 17 and job["detail"]["ceiling"]["mbps"] > 0
    issue = db.issues()[0]
    assert issue["kind"] == "ceiling" and issue["job"] == job["id"] and issue["data"]["config"] == searched[0] and db.issue_count() == 1


def test_a_ceiling_after_a_passing_setting_uses_that_setting_and_still_reports_the_ceiling(env, monkeypatch):
    """What it tests: a setting that passed before the ceiling is kept, the job goes on, and the ceiling is a warning on it."""
    media, out = env
    real = quality.search
    calls = []

    def search(samples, cand, info, workdir, target, floor, **more):
        calls.append(cand.label)
        found = real(samples, cand, info, workdir, target, floor, **more)
        return SearchResult(cand, found.q, found.score, found.sample_bytes, found.trials + [trial(found.q - 1, 90.0, 80.0, found.trials[0].bytes, False)],
                            ceiling=True, step=found.step, method=found.method)

    monkeypatch.setattr(quality, "search", search)
    db, job = run_job(source(media), out, kind="test", search_depth="balanced")
    assert len(calls) == 1 and job["status"] == "done", job["message"]
    assert [w["kind"] for w in job["detail"]["warnings"]] == ["ceiling"] and db.issues()[0]["kind"] == "ceiling"


def test_an_encoder_that_fails_every_time_is_an_encoder_error_not_a_quality_result(env, monkeypatch):
    """What it tests: when every configuration errors, the job says so, keeps the encoder's output and is listed; it does not claim the target was missed."""
    media, out = env
    output = "\n".join(f"encoder line {n}" for n in range(1, 31)) + "\nError opening output files: Invalid argument"

    def search(samples, cand, info, workdir, target, floor, **more):
        raise ToolError("ffmpeg exited with code 234", output)

    monkeypatch.setattr(quality, "search", search)
    db, job = run_job(source(media), out, cpu_fallback=False)
    assert job["status"] == "failed" and "the encoder failed on every configuration" in job["message"]
    assert "Error opening output files: Invalid argument" in job["message"] and "quality target" not in job["message"]
    assert job["detail"]["error_output"] == output, "all of what the tool said, not only its last line"
    assert all(len(s["error"]) == 15 and s["error"][-1].startswith("Error opening") for s in job["detail"]["search"])
    assert [i["kind"] for i in db.issues()] == ["encoder_error"] and job["detail"]["needs_program_change"] is True


def test_one_failing_configuration_does_not_fail_the_file(env, monkeypatch):
    """What it tests: an error in one configuration is recorded and the others decide the result."""
    media, out = env
    real = quality.search
    first = candidates("libx265", "balanced", False)[0].label

    def search(samples, cand, info, workdir, target, floor, **more):
        if cand.label == first:
            raise ToolError("ffmpeg exited with code 1", "this configuration is not supported")
        return real(samples, cand, info, workdir, target, floor, **more)

    monkeypatch.setattr(quality, "search", search)
    db, job = run_job(source(media), out, kind="test", search_depth="balanced")
    assert job["status"] == "done", job["message"]
    assert job["detail"]["search"][0]["error"] == ["this configuration is not supported"] and job["detail"]["prediction"]["config"] != first
    assert db.issue_count() == 0


def test_audio_that_matroska_cannot_hold_is_refused_before_any_measuring(env, monkeypatch):
    """What it tests: a track the output container cannot take is found in the first second, with the reason, and is not an issue."""
    media, out = env
    monkeypatch.setattr(quality, "extract_samples", lambda *a, **k: pytest.fail("the search must not start"))
    src = source(media, "clip.flv", video=("-c:v", "flv"), audio=("-c:a", "nellymoser", "-ar", "22050", "-ac", "1"))
    db, job = run_job(src, out)
    assert job["status"] == "skipped", job["message"]
    assert "Cannot be written to a Matroska file" in job["message"] and "nellymoser" in job["message"]
    assert "audio track 1 (NELLYMOSER)" in job["message"], "since 0.7.0 the track in the way is named"
    assert db.issue_count() == 0, "an unsupported file is not something the program should be changed for"


def test_a_file_with_no_readable_picture_size_is_refused_at_analysis():
    """What it tests: a header that states 0x0 is refused with a plain reason before anything else is looked at."""
    from vc.pipeline import Skip, check_supported
    from vc.probe import MediaInfo
    info = MediaInfo(path="x.avi", size=10**9, duration=600, container="avi", codec="mpeg4", width=0, height=0, fps=25, video_bitrate=10**6)
    for test in (False, True):
        with pytest.raises(Skip, match="picture size could not be read.*0x0"):
            check_supported(info, {**config.DEFAULTS}, test=test)


def test_a_stalled_step_fails_the_job_with_advice_and_is_listed(env, monkeypatch):
    """What it tests: a step that stalled twice ends the job with a clear message, and the Issues list holds it."""
    from vc import tools
    media, out = env

    def stalls(*a, **k):
        raise tools.Stalled("ffmpeg stopped making progress twice (10 minutes each time) and was stopped", "last line")

    monkeypatch.setattr(quality, "extract_samples", stalls)
    db, job = run_job(source(media), out)
    assert job["status"] == "failed" and "stopped making progress twice" in job["message"] and "take it back to Claude" in job["message"]
    assert [i["kind"] for i in db.issues()] == ["stall"]
