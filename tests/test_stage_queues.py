"""The encoder's line and the verification line (worker.Manager).

What is tested: analysis runs ahead of the encoder, one file encodes and one is verified at a
time, at most five analyzed files wait to encode and at most five encoded files wait to be
verified, the encoder pauses when the verification line is full or the output folder is short
of space, and a file that failed verification goes to the head of the encoder's line.
No ffmpeg is needed.
"""
import threading
import time

import pytest

from vc import config
from vc.tools import Cancelled
from vc.worker import ENCODE_QUEUE, VERIFY_QUEUE, Manager


@pytest.fixture()
def manager(tmp_path, monkeypatch):
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    return Manager(Database())


def start(manager, job_id):
    manager._running[job_id] = threading.Event()
    return manager._running[job_id]


def in_background(call):
    """Run a blocking call on a thread. Returns the thread and the list its result lands in."""
    result = []
    thread = threading.Thread(target=lambda: result.append(call()), daemon=True)
    thread.start()
    return thread, result


def test_five_in_each_line_is_what_the_owner_set():
    assert (ENCODE_QUEUE, VERIFY_QUEUE) == (5, 5)


def test_analysis_runs_ahead_until_five_files_wait_to_encode(manager):
    one = {"concurrency": 1}
    assert manager._room(one)
    start(manager, 1)
    assert not manager._room(one), "one file is analyzed at a time with the setting at 1"
    assert manager.enter_encode(1, manager._running[1], lambda reason: None) < 1
    assert manager._room(one), "the first file encodes: the next one may be analyzed"
    for job_id in range(2, 2 + ENCODE_QUEUE):
        assert manager._room(one)
        start(manager, job_id)
        manager._stage[job_id] = "encode_wait"
    assert not manager._room(one), "five analyzed files wait: no sixth is analyzed"
    assert manager.stages()[1] == "encode" and manager.stages()[2] == "encode_wait"


def test_the_setting_allows_more_files_to_be_analyzed_at_once(manager):
    start(manager, 1)
    assert not manager._room({"concurrency": 1}) and manager._room({"concurrency": 2})


def test_one_file_encodes_at_a_time_and_the_line_is_served_in_order(manager):
    for job_id in (1, 2, 3):
        start(manager, job_id)
    manager.enter_encode(1, manager._running[1], lambda reason: None)
    notes = []
    second, got2 = in_background(lambda: manager.enter_encode(2, manager._running[2], notes.append))
    time.sleep(0.2)
    third, got3 = in_background(lambda: manager.enter_encode(3, manager._running[3], notes.append))
    time.sleep(0.8)
    assert second.is_alive() and third.is_alive()
    assert "another file is encoding" in notes and "other files are ahead in line" in notes
    manager.leave_encode(1)                      # file 1 now waits to be verified
    second.join(3)
    assert got2 and manager.stages()[2] == "encode" and third.is_alive(), "the file that came first encodes next"
    manager.leave_encode(2)
    third.join(3)
    assert got3 and manager.stages() == {1: "verify_wait", 2: "verify_wait", 3: "encode"}


def test_one_file_is_verified_at_a_time(manager):
    for job_id in (1, 2):
        start(manager, job_id)
        manager.enter_encode(job_id, manager._running[job_id], lambda reason: None)
        manager.leave_encode(job_id)
    manager.enter_verify(1, manager._running[1], lambda reason: None)
    notes = []
    waiting, got = in_background(lambda: manager.enter_verify(2, manager._running[2], notes.append))
    time.sleep(0.8)
    assert waiting.is_alive() and notes == ["another file is being verified"]
    manager.leave_verify(1)
    waiting.join(3)
    assert got and got[0] >= 0.5 and manager.stages()[2] == "verify"


def test_the_encoder_pauses_when_five_encoded_files_wait_to_be_verified(manager):
    for job_id in range(1, VERIFY_QUEUE + 1):
        start(manager, job_id)
        manager._stage[job_id] = "verify_wait"
    start(manager, 9)
    notes = []
    waiting, got = in_background(lambda: manager.enter_encode(9, manager._running[9], notes.append))
    time.sleep(0.8)
    assert waiting.is_alive() and notes == [f"{VERIFY_QUEUE} encoded files are already waiting to be verified"]
    manager._stage[1] = "verify"                 # one of them is taken for verification
    waiting.join(3)
    assert got and manager.stages()[9] == "encode"


def test_encoding_waits_for_space_only_while_other_outputs_are_waiting(manager):
    short = "the output folder has 1.0 GB free and this file needs about 4.0 GB"
    start(manager, 1)
    assert manager.enter_encode(1, manager._running[1], lambda reason: None, space=lambda: short) < 1, \
        "nothing else holds an output, so waiting would free nothing: the file goes ahead"
    manager.leave_encode(1)
    start(manager, 2)
    notes, room = [], [short]
    waiting, got = in_background(lambda: manager.enter_encode(2, manager._running[2], notes.append, space=lambda: room[0]))
    time.sleep(0.8)
    assert waiting.is_alive() and notes == [short], "another output waits to be verified: the encode holds back"
    room[0] = ""                                 # that output was verified and moved into place
    waiting.join(3)
    assert got and manager.stages()[2] == "encode"


def test_a_file_that_failed_verification_goes_to_the_head_of_the_line(manager):
    for job_id in (1, 2, 3):
        start(manager, job_id)
    manager.enter_encode(1, manager._running[1], lambda reason: None)
    fresh, got_fresh = in_background(lambda: manager.enter_encode(2, manager._running[2], lambda reason: None))
    time.sleep(0.3)
    retry, got_retry = in_background(lambda: manager.enter_encode(3, manager._running[3], lambda reason: None, front=True))
    time.sleep(0.3)
    manager.leave_encode(1)
    retry.join(3)
    assert got_retry and not got_fresh and manager.stages()[3] == "encode"


def test_cancelling_a_waiting_file_takes_it_out_of_the_line(manager):
    start(manager, 1)
    manager.enter_encode(1, manager._running[1], lambda reason: None)
    cancel = start(manager, 2)
    caught = []

    def wait():
        try:
            manager.enter_encode(2, cancel, lambda reason: None)
        except Cancelled:
            caught.append(True)
    thread = threading.Thread(target=wait, daemon=True)
    thread.start()
    time.sleep(0.3)
    cancel.set()
    thread.join(3)
    assert caught and manager._encode_line == []
