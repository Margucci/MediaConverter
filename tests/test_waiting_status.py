"""A file standing in line says so in every list.

What is tested: a job that waits for the encoder keeps the status and progress of the step it
finished last (a file whose first encode missed the quality target waits as "verifying, 100%"),
so the list views must be told that it waits. The job summary used by the Queue, History and
Test bench lists carries `waiting`; the waiting state and its message are written to the job's
record; a file that waits for another attempt says which attempt; and the state is gone once
the file has its turn. No ffmpeg is needed.
"""
import threading
import time

import pytest

from vc import api, config
from vc.pipeline import Pipeline
from vc.worker import Manager


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    db = Database()
    return db, Manager(db), tmp_path


def pipeline(db, manager, folder, name):
    path = folder / f"{name}.mkv"
    path.write_bytes(b"stand-in for a video file")
    db.add_job(str(path))
    job = db.claim_next()
    manager._running[job["id"]] = threading.Event()
    return Pipeline(db, job, db.settings(), manager._running[job["id"]], stages=manager)


def in_background(call):
    thread = threading.Thread(target=call, daemon=True)
    thread.start()
    return thread


def wait_for(check, seconds=3.0):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def test_the_list_summary_keeps_the_waiting_state():
    job = {"id": 7, "status": "verifying", "progress": 1.0, "detail": {"waiting": "encode", "waiting_attempt": 2, "attempts": [{"q": 30}]}}
    slim = api.summary(job)
    assert slim["detail"]["waiting"] == "encode" and slim["detail"]["waiting_attempt"] == 2
    assert "attempts" not in slim["detail"], "the bulky parts are still left out"
    assert "waiting" not in api.summary({"id": 8, "status": "encoding", "detail": {}})["detail"]


def test_a_file_waiting_for_its_first_encode_is_recorded_as_waiting(setup):
    db, manager, folder = setup
    first, second = pipeline(db, manager, folder, "Episode 01"), pipeline(db, manager, folder, "Episode 02")
    first._take_encode_place()
    second.report("sampling", 0.2, "Measuring samples")
    waiting = in_background(second._take_encode_place)
    assert wait_for(lambda: db.get_job(second.job["id"])["detail"].get("waiting") == "encode")
    stored = db.get_job(second.job["id"])
    assert (stored["status"], stored["progress"]) == ("sampling", 0.2), "the last step's status and progress stay on the record"
    assert stored["message"] == "Waiting to encode: another file is encoding"
    assert "waiting_attempt" not in stored["detail"]
    listed = api.summary(stored)
    assert listed["detail"]["waiting"] == "encode", "the Queue page's list sees that the file waits"

    manager.leave_encode(first.job["id"])
    waiting.join(3)
    assert not waiting.is_alive() and "waiting" not in second.detail
    second.report("encoding", 0, "Encoding")
    assert "waiting" not in db.get_job(second.job["id"])["detail"]


def test_a_file_waiting_for_another_attempt_says_which(setup):
    db, manager, folder = setup
    first, retry = pipeline(db, manager, folder, "Episode 01"), pipeline(db, manager, folder, "Episode 02")
    first._take_encode_place()
    retry.report("verifying", 1, "Verified")
    waiting = in_background(lambda: retry._take_encode_place(2))
    assert wait_for(lambda: db.get_job(retry.job["id"])["detail"].get("waiting_attempt") == 2)
    stored = db.get_job(retry.job["id"])
    assert (stored["status"], stored["progress"]) == ("verifying", 1.0)
    assert stored["message"] == "Waiting to encode again (attempt 2, after a quality miss): another file is encoding"
    assert api.summary(stored)["detail"] == {"waiting": "encode", "waiting_attempt": 2}

    manager.leave_encode(first.job["id"])
    waiting.join(3)
    assert not waiting.is_alive()
    assert "waiting" not in retry.detail and "waiting_attempt" not in retry.detail


def test_a_file_waiting_to_be_verified_is_recorded_as_waiting(setup):
    db, manager, folder = setup
    first, second = pipeline(db, manager, folder, "Episode 01"), pipeline(db, manager, folder, "Episode 02")
    first._take_encode_place()
    first._take_verify_place()
    second._take_encode_place()
    second.report("encoding", 1, "Encoded")
    waiting = in_background(second._take_verify_place)
    assert wait_for(lambda: db.get_job(second.job["id"])["detail"].get("waiting") == "verify")
    stored = db.get_job(second.job["id"])
    assert stored["message"] == "Encoded, waiting to be verified: another file is being verified"
    assert api.summary(stored)["detail"]["waiting"] == "verify"

    first._leave_verify()
    waiting.join(3)
    assert not waiting.is_alive() and "waiting" not in second.detail
