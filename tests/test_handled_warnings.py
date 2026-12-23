"""Which warnings reach the Issues list.

What is tested: a warning the app has dealt with itself (a header that disagrees with the file,
a stall the second run got past) stays on the job when that job finishes and is listed only when
the job does not finish; a warning that means the program fell short is listed at once; the
owner's own choice to convert or leave out a track is never listed. No ffmpeg is needed.
"""
import pytest

from vc import config, issues
from vc.pipeline import Failed, Pipeline, Skip


@pytest.fixture()
def run(tmp_path, monkeypatch):
    """Run a job whose work is replaced by `body(pipeline)`. Returns the database and the finished job."""
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    source = tmp_path / "film.mkv"
    source.write_bytes(b"0" * 1000)

    def go(body):
        db = Database()
        job_id = db.add_job(str(source), root=str(tmp_path))
        p = Pipeline(db, db.claim_next(), db.settings(), None)
        p._run = lambda: body(p)
        p.run()
        return db, db.get_job(job_id)
    return go


def finish(p):
    p.db.update_job(p.job["id"], status="done", progress=1, detail=p.detail)


def test_the_handled_kinds_are_named_in_one_place():
    assert set(issues.HANDLED) == {"frame_mismatch", "bitrate_mismatch", "stall"}
    assert set(issues.JOB_ONLY) == {"track_converted", "track_dropped"}
    assert all(kind in issues.KINDS for kind in issues.HANDLED + issues.JOB_ONLY)


@pytest.mark.parametrize("kind", issues.HANDLED)
def test_a_handled_warning_on_a_finished_job_stays_on_the_job(run, kind):
    def body(p):
        p.warn(kind, "The header states 43,199 frames, but the file decodes to 30,711.")
        finish(p)
    db, job = run(body)
    assert job["status"] == "done" and [w["kind"] for w in job["detail"]["warnings"]] == [kind]
    assert db.issue_count() == 0


@pytest.mark.parametrize("ending", [Failed("Verification failed: frame count", issue="verification"), Skip("Output is not smaller"), RuntimeError("boom")])
def test_a_handled_warning_is_listed_when_the_job_does_not_finish(run, ending):
    def body(p):
        p.warn("frame_mismatch", "The header states 43,199 frames, but the file decodes to 30,711.")
        raise ending
    db, job = run(body)
    assert job["status"] in ("failed", "skipped")
    assert "frame_mismatch" in [i["kind"] for i in db.issues()], "what the job worked around may be why it did not finish"


def test_a_warning_that_means_the_program_fell_short_is_listed_at_once(run):
    def body(p):
        p.warn("ceiling", "The encoder reached a bitrate ceiling; a setting that had passed was used.")
        p.warn("sampling_fallback", "The one-process sample method was given up for this file.")
        finish(p)
    db, job = run(body)
    assert job["status"] == "done" and sorted(i["kind"] for i in db.issues()) == ["ceiling", "sampling_fallback"]


def test_a_track_the_owner_chose_to_convert_or_leave_out_is_never_listed(run):
    def body(p):
        p.warn("track_dropped", "Left out of the output: audio track 2 (NELLYMOSER).")
        p.warn("track_converted", "Decoded and packed as FLAC: audio track 1 (AAC).")
        raise Failed("something else went wrong")
    db, job = run(body)
    assert job["status"] == "failed" and len(job["detail"]["warnings"]) == 2 and db.issue_count() == 0


def test_a_clean_finish_still_closes_what_earlier_runs_listed(run):
    def body(p):
        issues.record(p.db, {"path": p.job["path"], "id": 0}, "verification", "an earlier run failed")
        p.warn("stall", "The full encode stopped once and was started again.")
        finish(p)
    db, job = run(body)
    assert db.issue_count() == 0
