"""Quick repeated seeking in the side-by-side player.

What is tested: seeking faster than a stream starts sends requests that overtake each other.
The request that is stopped by a newer one ends with 409 "overtaken": it is not logged as a
failed start and it does not try its next way (which used to stop the newer stream, so that
playback ended with "The stream stopped"). A request that arrives behind a newer one is turned
away without touching it. A start that really fails is still logged and still tries the next way.
Stand-in processes take the place of ffmpeg, so no video tools are needed.
What each test checks is stated in its first line.
"""
import logging
import sys
import threading
import time

import pytest

from vc import compare, config

SLOW = [sys.executable, "-c", "import sys,time; time.sleep(1.2); sys.stdout.buffer.write(b'v'*70000); sys.stdout.flush(); time.sleep(60)"]
DEAD = [sys.executable, "-c", "import sys; sys.stderr.write('no such filter'); sys.exit(1)"]
SLOW_PNG = [sys.executable, "-c", "import sys,time; time.sleep(1.0); sys.stdout.buffer.write(b'\\x89PNG stand-in')"]
JOB = {"id": 7}


@pytest.fixture()
def player(monkeypatch):
    p = compare.Player()
    p.session = "page"
    view = {"src": {}, "out": {}, "audio": [False, False], "matrix": "bt709"}
    monkeypatch.setattr(p, "_held", lambda job, settings, session, t: view)
    monkeypatch.setattr(p, "gpu", lambda settings: True)   # two ways to start: on the GPU, then on the CPU
    started = []
    monkeypatch.setattr(compare, "stream", lambda *a, **k: started.append(a[2]) or list(SLOW))
    monkeypatch.setattr(compare, "still", lambda *a, **k: list(SLOW_PNG))
    yield p, started
    p._stop_all()


def seek(p, results, t, n):
    try:
        results[n] = p.play(JOB, dict(config.DEFAULTS), "page", t, 0.02, None, n)
    except compare.Refused as exc:
        results[n] = exc


def test_three_quick_seeks_leave_the_newest_stream_playing(player, caplog):
    """What it tests: seeks 0.25 s apart against a stream that needs 1.2 s to start: two end "overtaken", the third plays, nothing is logged, no second way is tried."""
    p, started = player
    results, threads = {}, []
    with caplog.at_level(logging.WARNING, logger="mediaconverter"):
        for n, t in ((1, 10.0), (2, 20.0), (3, 30.0)):
            threads.append(threading.Thread(target=seek, args=(p, results, t, n)))
            threads[-1].start()
            time.sleep(0.25)
        for thread in threads:
            thread.join(timeout=15)
    for n in (1, 2):
        assert isinstance(results[n], compare.Refused) and (results[n].status, results[n].code) == (409, "overtaken"), results[n]
    assert not isinstance(results[3], Exception), "the newest request gets its stream"
    assert started == [10.0, 20.0, 30.0], "each request started one process and none went on to another way"
    assert p.running() == 1
    assert not [r for r in caplog.records if "did not start" in r.getMessage()]


def test_a_request_that_arrives_behind_a_newer_one_is_turned_away(player):
    """What it tests: request 5 is starting when request 4 comes in late: 4 ends "overtaken" and 5 still plays."""
    p, started = player
    results = {}
    newer = threading.Thread(target=seek, args=(p, results, 50.0, 5))
    newer.start()
    time.sleep(0.3)
    seek(p, results, 40.0, 4)
    newer.join(timeout=15)
    assert isinstance(results[4], compare.Refused) and results[4].code == "overtaken"
    assert not isinstance(results[5], Exception) and p.running() == 1


def test_a_new_page_starts_counting_again(player):
    """What it tests: the count belongs to one page: after another page took the player, its request 1 is not behind the old page's 9."""
    p, _ = player
    results = {}
    seek(p, results, 10.0, 9)
    assert not isinstance(results[9], Exception)
    p.session = "another page"
    try:
        body = p.play(JOB, dict(config.DEFAULTS), "another page", 5.0, 0.02, None, 1)
    except compare.Refused as exc:
        body = exc
    assert not isinstance(body, Exception)


def test_an_overtaken_still_is_not_reported_as_a_failure(player, caplog):
    """What it tests: two picture requests for the same side: the first ends "overtaken" without a log line, the second returns its picture."""
    p, _ = player
    results = {}

    def picture(key):
        try:
            results[key] = p.picture(JOB, dict(config.DEFAULTS), "page", 0, 12.0, 0.02)
        except compare.Refused as exc:
            results[key] = exc
    with caplog.at_level(logging.WARNING, logger="mediaconverter"):
        first = threading.Thread(target=picture, args=("first",))
        first.start()
        time.sleep(0.3)
        picture("second")
        first.join(timeout=15)
    assert isinstance(results["first"], compare.Refused) and results["first"].code == "overtaken"
    assert results["second"].startswith(b"\x89PNG")
    assert not [r for r in caplog.records if "got no picture" in r.getMessage()]


def test_a_start_that_really_fails_is_still_logged_and_the_next_way_is_tried(player, monkeypatch, caplog):
    """What it tests: a process that ends with an error before writing anything: both ways are tried, both are logged with the tool's words, and the request ends with 500."""
    p, _ = player
    tried = []
    monkeypatch.setattr(compare, "stream", lambda *a, **k: tried.append(a[5]) or list(DEAD))
    with caplog.at_level(logging.WARNING, logger="mediaconverter"):
        with pytest.raises(compare.Refused) as caught:
            p.play(JOB, dict(config.DEFAULTS), "page", 10.0, 0.02, None, 1)
    assert caught.value.status == 500 and tried == [True, False]
    said = [r.getMessage() for r in caplog.records if "did not start" in r.getMessage()]
    assert len(said) == 2 and all("Job 7" in line and "no such filter" in line for line in said)
