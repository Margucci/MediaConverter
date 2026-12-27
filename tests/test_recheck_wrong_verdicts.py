"""Files an earlier version judged wrongly go back in line once, at the first start of this version.

What is tested: versions to 0.13.1 kept healthy files as "Damaged" and failed right conversions on
"frame times" (see test_health_notice_is_not_damage.py and test_frame_times_opening_pictures.py). The
owner should not have to find those files again. vc/recheck.py queues each such job that is still in
History again, as its Retry button would, forgets it in the record of files already processed and closes
the entry it left on the Issues page. It touches nothing else: a file with any real damage line, a file
kept for another reason, a failure with another failed check or with pictures sharing a time, a file that
is gone, and a file already in line all stay as they are. It runs once. No ffmpeg is needed.
What each test checks is stated in its first line.
"""
import inspect

import pytest

from vc import config, recheck, worker

NOTICE = "Consider increasing the value for the 'analyzeduration' (0) and 'probesize' (5000000) options"
KEPT = "Source is damaged; original kept so the damage is not encoded into a new file. 2 errors in the file's data. It cannot be repaired from this file; replace it"
FAILED = "Verification failed: frame times (pictures are up to 40 ms from their time in the source (limit 3 ms))"


def damaged(*lines):
    return {"health": {"depth": "quick", "verdict": "damaged", "damage": [{"message": m, "count": 2, "near": None} for m in lines], "timestamps": [], "notes": []}}


def times(shared=0, *also):
    checks = [{"name": "duration", "ok": True, "detail": ""}, {"name": "frame times", "ok": False, "detail": ""}, *[{"name": n, "ok": False, "detail": ""} for n in also]]
    return {"checks": checks, "frame_times": {"measured": True, "worst_ms": 40.0, "shared": shared, "frames": 1000}}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    from vc.db import Database
    return Database()


@pytest.fixture()
def history(db, tmp_path):
    """Jobs as an earlier version left them. Returns add(name, status, message, detail) -> job id."""
    folder = tmp_path / "media" / "Films"
    folder.mkdir(parents=True)

    def add(name, status, message, detail, outcome=None):
        path = folder / name
        path.write_bytes(b"x" * 64)
        job_id = db.add_job(str(path), root=str(tmp_path / "media"), force=True)
        db.update_job(job_id, status=status, message=message, detail=detail, finished=1.0)
        if outcome:
            db.ledger_put(str(path), outcome, message, "0.13.0")
        return job_id
    return add


def test_a_file_kept_for_the_notice_alone_is_queued_again(db, history):
    """What it tests: the job is queued with its old result cleared, and the file is no longer in the record of processed files."""
    job_id = history("Night Train.mkv", "skipped", KEPT, damaged(NOTICE), "kept")
    path = db.get_job(job_id)["path"]
    assert db.ledger_row(path) is not None
    assert recheck.run(db) == {"damaged": 1}
    job = db.get_job(job_id)
    assert (job["status"], job["message"], job["detail"], job["finished"]) == ("queued", "", {}, None)
    assert db.ledger_row(path) is None


def test_the_wrong_result_leaves_statistics_and_other_results_stay(db, history):
    """What it tests: the file's latest "kept" result is taken out of the results Statistics counts; its earlier results and other files' stay."""
    job_id = history("Night Train.mkv", "skipped", KEPT, damaged(NOTICE), "kept")
    path = db.get_job(job_id)["path"]
    other = history("Episode 01.mkv", "skipped", "Shorter than 20 seconds", {}, "kept")
    db.add_outcome(finished=10.0, kind="convert", status="failed", category="Encoder error", path=path)
    db.add_outcome(finished=20.0, kind="convert", status="skipped", category="Damaged source", path=path)
    db.add_outcome(finished=30.0, kind="convert", status="skipped", category="Too short", path=db.get_job(other)["path"])
    assert recheck.run(db) == {"damaged": 1}
    assert [(o["category"], o["status"]) for o in db.outcomes()] == [("Encoder error", "failed"), ("Too short", "skipped")]


def test_a_file_kept_for_the_copys_own_timing_complaint_is_queued_again(db, history):
    """What it tests: "pts (42) < dts (123)" as the only damage line is the other wrong verdict."""
    job_id = history("Harbour Lights.mkv", "skipped", KEPT, damaged("[null] pts (42) < dts (123) in stream 0"), "kept")
    assert recheck.run(db) == {"damaged": 1} and db.get_job(job_id)["status"] == "queued"


@pytest.mark.parametrize("message, detail", [
    (KEPT, damaged(NOTICE, "[matroska,webm] Invalid data found when processing input")),
    (KEPT, damaged("The file could not be read to the end (ffmpeg exited with code 1)")),
    ("Shorter than 20 seconds", {}),
    ("Source is already HEVC at 0.020 bits per pixel, below the 0.05 floor; little to gain", damaged(NOTICE)),
])
def test_a_file_kept_for_any_other_reason_stays(db, history, message, detail):
    """What it tests: real damage beside the notice, damage of another kind and other reasons to keep a file are left alone, with their record."""
    job_id = history("Episode 01.mkv", "skipped", message, detail, "kept")
    assert recheck.run(db) == {}
    assert db.get_job(job_id)["status"] == "skipped" and db.ledger_row(db.get_job(job_id)["path"]) is not None


def test_a_conversion_that_failed_on_frame_times_alone_is_queued_again_and_its_issue_closed(db, history):
    """What it tests: the job is queued, its record forgotten and its Issues entry closed; another file's entry stays open."""
    job_id = history("Night Train.mkv", "failed", FAILED, times(), "failed")
    other = history("Episode 01.mkv", "failed", "Verification failed: duration", {"checks": [{"name": "duration", "ok": False, "detail": ""}]}, "failed")
    path = db.get_job(job_id)["path"]
    db.add_issue(path, "verification", FAILED, {}, job_id, "0.13.0")
    db.add_issue(db.get_job(other)["path"], "verification", "Verification failed: duration", {}, other, "0.13.0")
    assert db.issue_count() == 2
    assert recheck.run(db) == {"frame times": 1}
    assert db.get_job(job_id)["status"] == "queued" and db.ledger_row(path) is None
    assert db.get_job(other)["status"] == "failed"
    assert [i["job"] for i in db.issues()] == [other]


@pytest.mark.parametrize("detail", [times(3), times(0, "duration"), {"checks": [{"name": "frame count", "ok": False, "detail": ""}]}])
def test_other_failures_stay(db, history, detail):
    """What it tests: pictures sharing a time (the fault the check is there for), a second failed check, and other failures are not retried."""
    job_id = history("Episode 01.mkv", "failed", FAILED, detail, "failed")
    assert recheck.run(db) == {} and db.get_job(job_id)["status"] == "failed"


def test_a_file_that_is_gone_or_already_in_line_stays(db, history, tmp_path):
    """What it tests: a file deleted since is not queued, and a file that has another job in line gets no second one."""
    import os
    gone = history("Night Train.mkv", "skipped", KEPT, damaged(NOTICE), "kept")
    os.remove(db.get_job(gone)["path"])
    twice = history("Harbour Lights.mkv", "skipped", KEPT, damaged(NOTICE), "kept")
    again = db.add_job(db.get_job(twice)["path"], root=str(tmp_path / "media"), force=True)
    assert again and db.get_job(again)["status"] == "queued"
    assert recheck.run(db) == {}
    assert db.get_job(gone)["status"] == "skipped" and db.get_job(twice)["status"] == "skipped"


def test_finished_conversions_and_other_kinds_of_job_are_never_touched(db, history, tmp_path):
    """What it tests: a converted file and a health check with the same lines in their details stay as they are."""
    done = history("Night Train.mkv", "done", "Verified, 35% smaller", damaged(NOTICE), "converted")
    path = tmp_path / "media" / "Films" / "Episode 01.mkv"
    path.write_bytes(b"x" * 64)
    check = db.add_job(str(path), root=str(tmp_path / "media"), force=True, kind="check")
    db.update_job(check, status="skipped", message=KEPT, detail=damaged(NOTICE), finished=1.0)
    assert recheck.run(db) == {}
    assert db.get_job(done)["status"] == "done" and db.get_job(check)["status"] == "skipped"


def test_it_runs_once(db, history):
    """What it tests: after the first pass a file that is kept as damaged again (by this version, for whatever it finds) is not queued a second time."""
    first = history("Night Train.mkv", "skipped", KEPT, damaged(NOTICE), "kept")
    assert recheck.run(db) == {"damaged": 1}
    db.update_job(first, status="skipped", message=KEPT, detail=damaged(NOTICE), finished=2.0)
    assert recheck.run(db) == {} and db.get_job(first)["status"] == "skipped"


def test_a_new_installation_has_nothing_to_do_and_notes_that_it_ran(db):
    """What it tests: with an empty History the pass returns nothing and leaves its note, so later results are never swept up."""
    assert recheck.run(db) == {} and db.meta(recheck.DONE) is True


def test_the_app_runs_the_pass_when_it_starts():
    """What it tests: the worker's start calls the pass, inside a guard, after interrupted jobs are put back in line."""
    start = inspect.getsource(worker.Manager.start) if hasattr(worker, "Manager") else inspect.getsource(worker)
    assert "recheck.run(self.db)" in start and start.index("requeue_interrupted") < start.index("recheck.run(self.db)")
