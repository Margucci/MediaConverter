"""The system details answer at once after a start: no page waits for the GPU self-tests.

What is tested: the self-tests of GPU decoding take some twenty seconds on a GPU. Up to 0.15.2 the first
request for the system details after a start ran them itself, so Settings hung for that long. Now they run
on a thread of their own from the start of the app, the route answers with what is known and says
`checking`, and the page shows "GPU checks running" and asks again. Here the decoding test is replaced by
one that waits until the test lets it go (no GPU is needed): the route answers while it still runs; the
result arrives by itself afterwards; one run at a time, and a job that needs the answer waits for the run
under way instead of starting a second test; "Re-test encoders" does not wait either; the app starts the
checks when it starts; the page has the line and the repeat. What each test checks is stated in its first line.
"""
import pathlib
import threading
import time

import pytest

from vc import hardware

ROOT = pathlib.Path(__file__).parent.parent
APP = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
API = (ROOT / "vc" / "api.py").read_text(encoding="utf-8")
RESULT = {"applicable": True, "available": True, "measure": True, "select": True, "frames": {8: True, 10: True}, "detail": "made up for the test"}


@pytest.fixture()
def slow_checks(client, monkeypatch):
    """The app as started, with a decoding test that runs until `release` is set. Gives (client, release, calls)."""
    c, _ = client
    deadline = time.time() + 20
    while hardware.checks_known()["checking"] and time.time() < deadline:   # the run the app's own start began
        time.sleep(0.05)
    release, calls = threading.Event(), []

    def waits(os_, tempfile_):
        calls.append(time.time())
        release.wait(20)
        hardware._decode = dict(RESULT)
        return hardware._decode
    monkeypatch.setattr(hardware, "_test_gpu_decode", waits)
    monkeypatch.setattr(hardware, "_decode", None)
    yield c, release, calls
    release.set()
    deadline = time.time() + 20
    while hardware._checks and time.time() < deadline:   # no thread of this test outlives it
        time.sleep(0.05)


def wait_until_done(c) -> dict:
    deadline = time.time() + 20
    while time.time() < deadline:
        answer = c.get("/api/system").json()
        if not answer["checking"]:
            return answer
        time.sleep(0.05)
    raise AssertionError("the checks did not end")


def test_the_route_answers_while_the_checks_still_run(slow_checks):
    """What it tests: with the decoding test still running the answer comes within a second, says `checking`, and carries everything else."""
    c, release, calls = slow_checks
    began = time.time()
    answer = c.get("/api/system").json()
    assert time.time() - began < 1.5 and answer["checking"] is True and answer["gpu_decode"] is None
    assert answer["version"] and answer["encoders"] and "cpu" in answer and isinstance(answer["half_steps"], dict)
    again = c.get("/api/system").json()
    assert again["checking"] is True and len(calls) == 1, "asking again starts no second test"


def test_the_result_arrives_by_itself_once_the_checks_are_done(slow_checks):
    """What it tests: after the test ends the same route gives its result and no longer says `checking`."""
    c, release, calls = slow_checks
    assert c.get("/api/system").json()["checking"] is True
    release.set()
    answer = wait_until_done(c)
    assert answer["gpu_decode"]["detail"] == "made up for the test" and answer["gpu_decode"]["available"] is True
    assert len(calls) == 1


def test_a_job_that_needs_the_answer_waits_for_the_run_under_way(slow_checks):
    """What it tests: a caller of gpu_decode() during the run gets that run's result; the test itself ran once."""
    c, release, calls = slow_checks
    assert hardware.start_checks() is True and hardware.start_checks() is False, "one run at a time"
    got = []
    job = threading.Thread(target=lambda: got.append(hardware.gpu_decode()))
    job.start()
    time.sleep(0.3)
    assert not got, "the caller waits while the test runs"
    release.set()
    job.join(20)
    assert got and got[0]["detail"] == "made up for the test" and len(calls) == 1


def test_a_retest_does_not_wait_either(slow_checks):
    """What it tests: with a result known, "Re-test encoders" answers at once, says `checking`, and the new result follows."""
    c, release, calls = slow_checks
    release.set()
    wait_until_done(c)
    release.clear()
    began = time.time()
    answer = c.get("/api/system?refresh=true").json()
    assert answer["checking"] is True and answer["gpu_decode"]["detail"] == "made up for the test", "the earlier result is shown meanwhile"
    assert time.time() - began < 15, "only the encoder tests are waited for"
    release.set()
    assert wait_until_done(c)["checking"] is False and len(calls) == 2


def test_the_app_starts_the_checks_when_it_starts():
    """What it tests: the start of the app starts the checks on their own thread, before the queue, and the route runs no test itself."""
    start = API[API.index("async def lifespan"):API.index("    yield\n")]
    assert "hardware.start_checks()" in start and start.index("hardware.start_checks()") < start.index("manager.start()")
    route = API[API.index('@app.get("/api/system")'):API.index('@app.get("/api/status")')]
    assert "hardware.gpu_decode(" not in route and "half_step_report(" not in route and "checks_known()" in route


def test_the_page_says_gpu_checks_running_and_asks_again():
    """What it tests: the System panel has the line, the page asks again every two seconds while `checking`, one request at a time."""
    assert 'sys && sys.checking ? h("div", { class: "msg", id: "gpu-checks-running", role: "status"' in APP
    assert "GPU checks running." in APP
    load = APP[APP.index("function loadSystem() {"):APP.index("function viewSettings() {")]
    assert "if (state.systemLoading) return;" in load
    assert "if (state.system && state.system.checking) state.systemTimer = setTimeout(loadSystem, 2000);" in load
    assert "if (!state.system) loadSystem();" in APP
    panel = APP[APP.index("function systemPanel(st, sys) {"):APP.index("function viewSettings() {")]
    assert 'api("/system?refresh=true"); render(); followChecks();' in panel
