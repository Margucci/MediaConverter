"""The stall guard: a tool that stops making progress is stopped, run once more, and then failed clearly.

Uses stand-in programs in place of ffmpeg, so no video is involved. What each test checks is
stated in its first line.
"""
import os
import stat
import threading
import time

import pytest

from vc import tools


def program(tmp_path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


STUCK = 'while true; do echo "frame=5"; echo "out_time_us=100000"; echo "progress=continue"; sleep 0.1; done\n'


def test_a_run_that_reports_the_same_frame_for_too_long_is_stopped_twice_and_then_fails(tmp_path, monkeypatch):
    """What it tests: progress lines that never change count as no progress; the step is retried once, then fails with a clear message."""
    monkeypatch.setattr(tools, "STALL_SECONDS", 1.0)
    began = time.monotonic()
    with pytest.raises(tools.Stalled) as failure:
        tools.run_ffmpeg([], binary=program(tmp_path, "stuck", STUCK))
    assert "stopped making progress twice" in str(failure.value)
    assert 2.0 <= time.monotonic() - began < 15.0, "two waits of the limit, not more"
    assert isinstance(failure.value, tools.ToolError), "callers that handle tool failures handle this one too"


def test_a_run_that_stalls_once_and_then_works_is_reported_as_restarted(tmp_path, monkeypatch):
    """What it tests: the second run's result is used, and the caller is told that a restart happened."""
    monkeypatch.setattr(tools, "STALL_SECONDS", 1.0)
    flag = tmp_path / "ran-before"
    body = (f'if [ -e "{flag}" ]; then echo "frame=48"; echo "out_time_us=2000000"; echo "progress=end"; exit 0; fi\n'
            f'touch "{flag}"\n' + STUCK)
    result = tools.run_ffmpeg([], binary=program(tmp_path, "once", body))
    assert result == {"frames": 48, "stalls": 1}


def test_a_run_that_keeps_moving_is_left_alone(tmp_path, monkeypatch):
    """What it tests: slow is not stalled. Frames that keep rising, however slowly, never trip the guard."""
    monkeypatch.setattr(tools, "STALL_SECONDS", 1.0)
    body = 'n=0; while [ $n -lt 6 ]; do n=$((n+1)); echo "frame=$n"; echo "out_time_us=${n}00000"; sleep 0.5; done; echo "progress=end"\n'
    assert tools.run_ffmpeg([], binary=program(tmp_path, "slow", body)) == {"frames": 6, "stalls": 0}


def test_cancelling_stops_a_silent_run_at_once(tmp_path):
    """What it tests: a cancel does not wait for the tool's next progress line."""
    cancel = threading.Event()
    threading.Timer(0.4, cancel.set).start()
    began = time.monotonic()
    with pytest.raises(tools.Cancelled):
        tools.run_ffmpeg([], cancel=cancel, binary=program(tmp_path, "silent", "exec sleep 30\n"))
    assert time.monotonic() - began < 5.0


def test_a_failed_run_keeps_forty_lines_of_what_the_tool_said(tmp_path):
    """What it tests: an encoder error is reported with enough of its output to read, not only its last line."""
    body = 'n=0; while [ $n -lt 60 ]; do n=$((n+1)); echo "line $n" >&2; done; exit 3\n'
    with pytest.raises(tools.ToolError) as failure:
        tools.run_ffmpeg([], binary=program(tmp_path, "fails", body))
    lines = failure.value.stderr.splitlines()
    assert len(lines) == tools.TAIL_LINES == 40 and lines[0] == "line 21" and lines[-1] == "line 60"
    assert not isinstance(failure.value, tools.Stalled)
