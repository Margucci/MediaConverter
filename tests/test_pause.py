"""Pausing one running file: its processes stop where they are and carry on when resumed.

Stand-in programs and one real ffmpeg run. What each test checks is stated in its first line.
"""
import os
import stat
import subprocess
import threading
import time

import pytest

from vc import tools
from vc.db import Database
from vc.worker import Manager


def program(tmp_path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def state(pid: int) -> str:
    """The kernel's one-letter state of a process: T is stopped."""
    with open(f"/proc/{pid}/stat") as fh:
        return fh.read().rsplit(")", 1)[1].split()[0]


def test_a_real_encode_stops_while_paused_and_finishes_after_resume(tmp_path, monkeypatch):
    """What it tests: a paused ffmpeg writes nothing, the stall guard does not take the pause for a stall, and every frame is there at the end."""
    monkeypatch.setattr(tools, "STALL_SECONDS", 1.0)
    out, work, reports = str(tmp_path / "out.mkv"), tools.Work(None, "encode"), []
    args = ["-re", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=5", "-c:v", "libx264", "-preset", "ultrafast", out]
    result = {}

    def encode():
        with tools.working(work):
            result.update(tools.run_ffmpeg(args, duration=5.0, on_progress=lambda *a: reports.append(time.monotonic())))

    thread = threading.Thread(target=encode)
    thread.start()
    time.sleep(1.5)
    assert work.pause() and work.paused
    time.sleep(0.5)                       # anything already in the pipe has arrived by now
    paused_from, size = time.monotonic(), os.path.getsize(out)
    time.sleep(2.5)                       # two and a half times the stall limit
    assert os.path.getsize(out) == size, "nothing is written while paused"
    assert not [t for t in reports if t > paused_from], "and no progress is reported"
    assert thread.is_alive()
    assert work.resume() and not work.paused
    thread.join(timeout=30)
    assert result == {"frames": 125, "stalls": 0}
    assert 2.9 <= work.paused_seconds() <= 4.0


def test_pausing_twice_and_resuming_twice_is_harmless():
    """What it tests: the second press of either button changes nothing, and paused time is only counted once."""
    work = tools.Work(None, "job")
    assert work.pause() and not work.pause()
    time.sleep(0.2)
    assert work.resume() and not work.resume()
    assert 0.15 <= work.paused_seconds() <= 1.0


def test_a_paused_job_starts_nothing_new_until_it_is_resumed(tmp_path):
    """What it tests: the next process of a paused job waits at the gate, so a pause between two steps holds as well."""
    work = tools.Work(None, "job")
    work.pause()
    threading.Timer(1.0, work.resume).start()
    began = time.monotonic()
    with tools.working(work):
        assert tools.run(["echo", "hello"]).stdout.strip() == "hello"
    assert time.monotonic() - began >= 0.9


def test_cancelling_a_paused_job_ends_it(tmp_path):
    """What it tests: a stopped process cannot act on a request to end, so a cancel lets it run first; the job then ends at once."""
    work, cancel = tools.Work(None, "job"), threading.Event()
    failure = []

    def job():
        with tools.working(work):
            try:
                tools.run_ffmpeg([], cancel=cancel, binary=program(tmp_path, "long", "exec sleep 60\n"))
            except BaseException as exc:
                failure.append(exc)

    thread = threading.Thread(target=job)
    thread.start()
    time.sleep(0.5)
    work.pause()
    time.sleep(0.3)
    cancel.set()
    thread.join(timeout=10)
    assert not thread.is_alive() and isinstance(failure[0], tools.Cancelled)
    assert not work.paused


def test_cancelling_a_job_that_waits_at_the_gate_ends_it():
    """What it tests: a paused job that is about to start a process gives up when cancelled, without starting it."""
    work, cancel = tools.Work(None, "job"), threading.Event()
    work.pause()
    threading.Timer(0.4, cancel.set).start()
    with tools.working(work), pytest.raises(tools.Cancelled):
        tools.spawn(["echo", "never"], cancel=cancel)


def test_a_time_limit_does_not_run_while_paused(tmp_path):
    """What it tests: a command with a 2 second limit that stands paused for 2.5 seconds is not stopped for taking too long."""
    work = tools.Work(None, "job")
    body = "n=0; while [ $n -lt 10 ]; do n=$((n+1)); sleep 0.1; done; echo done\n"
    threading.Timer(0.3, work.pause).start()
    threading.Timer(2.8, work.resume).start()
    began = time.monotonic()
    with tools.working(work):
        assert tools.run([program(tmp_path, "counts", body)], timeout=2.0).stdout.strip() == "done"
    assert time.monotonic() - began >= 2.8
    with tools.working(tools.Work(None, "other")), pytest.raises(subprocess.TimeoutExpired):
        tools.run(["sleep", "5"], timeout=0.5)


def test_the_manager_pauses_only_the_file_it_is_asked_to(tmp_path, monkeypatch):
    """What it tests: pause and resume reach one running job by its number; an unknown number is refused; a cancel resumes first."""
    monkeypatch.setattr("vc.config.DATA_DIR", str(tmp_path))
    manager = Manager(Database())
    first, second = tools.Work(None, "job 1"), tools.Work(None, "job 2")
    cancel = threading.Event()
    manager._works.update({1: first, 2: second})
    manager._running[1] = cancel
    assert manager.pause(1) and manager.paused_ids() == [1]
    assert first.paused and not second.paused
    assert not manager.pause(99) and not manager.resume(99)
    assert manager.resume(1) and manager.paused_ids() == []
    manager.pause(1)
    assert manager.cancel(1) and cancel.is_set() and not first.paused


def test_a_stopped_process_really_is_stopped(tmp_path):
    """What it tests: the kernel reports the paused process as stopped (state T) and as running or sleeping again after the resume."""
    work = tools.Work(None, "job")
    with tools.working(work):
        proc = tools.spawn(["sleep", "30"])
    try:
        work.pause()
        time.sleep(0.2)
        assert state(proc.pid) == "T"
        late = subprocess.Popen(["sleep", "30"])       # a process that joins a paused job is stopped as it joins
        work.add(late, scoring=False)
        time.sleep(0.2)
        assert state(late.pid) == "T"
        work.resume()
        time.sleep(0.2)
        assert state(proc.pid) in "RS" and state(late.pid) in "RS"
    finally:
        for p in (proc, late):
            p.kill()
            p.wait()
