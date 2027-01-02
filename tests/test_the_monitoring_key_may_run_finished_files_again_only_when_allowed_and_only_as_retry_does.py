"""The monitoring key may put finished files back in line only when an Admin allows it, and only as the Retry button would.

What is tested: the second address of the monitoring that changes something, POST /api/monitor/requeue
(vc/monitor.py, vc/api.py), and the switch on the Remote monitoring card that permits it. The owner asked
for an option, off by default, that lets the monitoring agent queue files again, so that it can run the
files a fix concerns once an update is installed. These tests hold the door:

  * off by default and apart from the permission to pause: neither switch opens the other's address
  * without the key in force every request gets, byte for byte, the answer any route gives without a
    session, whether the permission is on or off; no session opens the address, also not an Admin's
  * only POST is answered; crafted addresses reach neither the requeue nor another route
  * allowed: each named finished file is queued as by Retry (it runs next, its Issues entries are
    cleared), marked as the agent's, and logged with the reason
  * it is refused what Retry is refused, through the very same function: a finished conversion that took
    its original's place is never run again; a file in work, an unknown number and a file that is gone
    are refused with a fixed word
  * it takes job numbers and one text and nothing else: no path, no setting; every other body is
    refused with 400 and does nothing, and the refusal never repeats what was sent
  * at most 20 numbers a request and 100 files in 24 hours, which a replaced key does not reset
  * a body with no stated length or a long one is refused unread; requests come only so often
  * the key with the permission on still opens no other route: it cannot add, cancel or delete a file
  * the switch is an Admin's; it needs a key; a removed key ends it
  * the card's text for an agent names the address and its limits only when it is permitted

Every name is made up. What each test checks is stated in its first line.
"""
import inspect
import json
import os
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from test_auth import api_routes, member
from test_move_to_top_or_bottom_of_queue import films
from test_the_monitoring_key_may_pause_the_queue_only_when_allowed_and_nothing_more import everything, outside, refusal
from vc import api, auth, monitor, serious

STATE, LOGS = monitor.PATHS
REQUEUE = monitor.REQUEUE
CARD = "/api/settings/monitor-key"
PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed to run the page's functions")
WHY = "fixed in the version now installed"


@pytest.fixture(autouse=True)
def fresh_counters(monkeypatch):
    monkeypatch.setattr(monitor, "limits", monitor.Limits())
    monkeypatch.setattr(monitor, "_refused", 0)
    monkeypatch.setattr(monitor, "_refused_logged", 0.0)
    monkeypatch.setattr(monitor, "_used_logged_day", "")


def make_key(c, may_requeue=False) -> str:
    res = c.post(CARD)
    assert res.status_code == 200, res.text
    if may_requeue:
        assert c.put(CARD + "/requeue", json={"on": True}).json()["may_requeue"] is True
    return res.json()["key"]


def ask(who, key=None, body=None, url=REQUEUE, method="POST", **more):
    """One request to requeue, with the limits out of the way: they have a test of their own."""
    monitor.limits = monitor.Limits()
    body = {"jobs": [1], "reason": WHY} if body is None else body
    headers = {"X-Monitor-Key": key} if key else {}
    if isinstance(body, (bytes, str)):
        return who.request(method, url, headers={**headers, "Content-Type": "application/json"}, content=body, **more)
    return who.request(method, url, headers=headers, json=body, **more)


def failed(c, media, count=1) -> list[int]:
    """Files that ran and failed: what an agent would want to run again."""
    jobs = films(c, media, count)
    for job in jobs:
        api.db.update_job(job, status="failed", message="Verification failed: duration (61.20s vs 60.60s)", finished=time.time())
    return jobs


def states(jobs) -> list[str]:
    return [api.db.get_job(job)["status"] for job in jobs]


def test_it_is_off_until_an_admin_switches_it_on_and_apart_from_the_pause(client):
    """What it tests: a new key may not requeue (403 with its own code, nothing changes); the permission to pause does not open it, and its own permission does not open the pause."""
    c, media = client
    (job,) = failed(c, media)
    key = make_key(c)
    assert c.get(CARD).json()["may_requeue"] is False
    before = everything(api.db)
    res = ask(outside(c), key, {"jobs": [job], "reason": WHY})
    assert res.status_code == 403 and res.json()["code"] == "requeue_not_allowed" and "Settings" in res.json()["detail"]
    assert everything(api.db) == before and states([job]) == ["failed"]
    assert c.put(CARD + "/pause", json={"on": True}).json() | {} and c.get(CARD).json()["may_requeue"] is False
    assert ask(outside(c), key, {"jobs": [job], "reason": WHY}).status_code == 403, "the permission to pause is not this one"
    assert c.put(CARD + "/pause", json={"on": False}).json()["may_pause"] is False
    assert c.put(CARD + "/requeue", json={"on": True}).json()["may_requeue"] is True and c.get(CARD).json()["may_pause"] is False
    monitor.limits = monitor.Limits()
    paused = outside(c).post(monitor.PAUSE, headers={"X-Monitor-Key": key}, json={"reason": "x"})
    assert paused.status_code == 403 and paused.json()["code"] == "pause_not_allowed" and api.db.meta(serious.NOTE) is None
    seen = outside(c).get(STATE, headers={"X-Monitor-Key": key}).json()
    assert seen["may_requeue"] is True and seen["may_pause"] is False and seen["requeue_left"] == 100


@pytest.mark.parametrize("allowed", [False, True])
def test_without_the_key_in_force_the_refusal_is_that_of_any_route(client, allowed):
    """What it tests: no key, a wrong key, the key that was replaced, an expired key and a removed key get the very answer of a route without a session, with the permission on and off, and no file is queued."""
    c, media = client
    (job,) = failed(c, media)
    body = {"jobs": [job], "reason": WHY}
    stranger = outside(c)
    usual = refusal(stranger.post("/api/jobs/clear", json={}))
    assert usual[0] == 401
    assert refusal(ask(stranger, None, body)) == usual, "no key exists"
    old = make_key(c, allowed)
    key = make_key(c)
    assert c.get(CARD).json()["may_requeue"] is allowed, "a replaced key keeps the switch as the card shows it"
    for wrong in (None, "", "x", old, key[:-1], key + "x", key.upper(), " " + key, "vcm_" + "A" * 43, "y" * 5000):
        try:
            res = ask(stranger, wrong, body)
        except Exception:
            continue   # a client cannot even send it
        assert refusal(res) == usual, wrong
    note = api.db.meta(monitor.NOTE)
    api.db.set_meta(monitor.NOTE, {**note, "expires": time.time() - 1})
    assert refusal(ask(stranger, key, body)) == usual, "an expired key"
    api.db.set_meta(monitor.NOTE, note)
    c.delete(CARD)
    assert refusal(ask(stranger, key, body)) == usual, "turned off"
    assert states([job]) == ["failed"]


def test_no_session_opens_it(client):
    """What it tests: an Admin, an Operator and a Viewer, each signed in, get the refusal of an unknown caller, with the permission on; the Operator's own Retry works as before and is marked as a person's."""
    c, media = client
    (job,) = failed(c, media)
    make_key(c, may_requeue=True)
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    usual = refusal(outside(c).post("/api/jobs/clear", json={}))
    for who in (c, operator, viewer):
        assert who.get("/api/jobs").status_code == 200, "the session is good"
        assert refusal(ask(who, None, {"jobs": [job], "reason": WHY})) == usual
    assert states([job]) == ["failed"]
    assert operator.post(f"/api/jobs/{job}/retry").status_code == 200 and api.db.get_job(job)["again"] == "retry"


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
def test_only_post_is_answered(client, method):
    """What it tests: any other method is refused like a request without a session, with the key and the permission on, and changes nothing."""
    c, media = client
    (job,) = failed(c, media)
    key = make_key(c, may_requeue=True)
    before = everything(api.db)
    for who in (outside(c), c):
        monitor.limits = monitor.Limits()
        res = who.request(method, REQUEUE, headers={"X-Monitor-Key": key}, **({} if method in ("GET", "HEAD", "OPTIONS") else {"json": {"jobs": [job], "reason": WHY}}))
        assert res.status_code == 401, method
        assert method == "HEAD" or res.json()["code"] == "signed_out"
    assert everything(api.db) == before


@pytest.mark.parametrize("address", ["/api/monitor/requeue/", "/api/monitor/requeue//", "/api/monitor//requeue", "//api/monitor/requeue", "/api/monitor/requeue/..",
                                     "/api/monitor/requeue/1", "/api/monitor/requeue%2f", "/api/monitor/requeue;x", "/API/MONITOR/REQUEUE", "/api/monitor/Requeue",
                                     "/api/monitor/requeuex", "/api/monitor/requeue.json", "/api/monitor/requeue%00", "/api/monitor/requeue/../../jobs",
                                     "/api/monitor/retry", "/api/monitor/queue", "/api/monitor/add", "/api/monitor/cancel", "/api/monitor/delete", "/api/monitor/jobs",
                                     "/api/monitor\\requeue"])
def test_crafted_addresses_reach_neither_the_requeue_nor_another_route(client, address):
    """What it tests: with the key and the permission on, an address that is not exactly the one queues nothing and changes nothing, whatever body it carries; there is no address that adds, cancels or deletes."""
    c, media = client
    (job,) = failed(c, media)
    key = make_key(c, may_requeue=True)
    before = everything(api.db)
    for body in ({"jobs": [job], "reason": WHY}, {"paths": ["/media"]}, {}):
        try:
            res = ask(outside(c), key, body, url=address, follow_redirects=False)
        except Exception:
            continue   # the client refuses to send such an address
        assert res.status_code in (307, 401, 404, 405), (address, res.status_code)
        assert b'"requeued"' not in res.content
    assert everything(api.db) == before and states([job]) == ["failed"]


def test_an_encoded_slash_is_the_same_address_behind_the_same_gate(client):
    """What it tests: "%2f" is read as the slash it stands for, in the gate and in the router alike, so such an address is the requeue address itself under every rule of it: no key, 401; the key without the permission, 403."""
    c, media = client
    (job,) = failed(c, media)
    body = {"jobs": [job], "reason": WHY}
    usual = refusal(outside(c).post("/api/jobs/clear", json={}))
    assert refusal(ask(outside(c), None, body, url="/api/monitor%2frequeue")) == usual
    key = make_key(c)
    assert ask(outside(c), key, body, url="/api/monitor%2Frequeue").status_code == 403 and states([job]) == ["failed"]
    assert ask(c, None, body, url="/api/monitor%2frequeue").status_code == 401, "an Admin's session does not open it this way either"


def test_allowed_it_queues_the_files_as_retry_does_and_marks_them_as_the_agents(client, caplog):
    """What it tests: the named failed files are queued to run next, ahead of a file that waited, with "agent" as how they came back; their Issues entries are cleared; the answer names them; the log holds the numbers and the reason as one plain line."""
    c, media = client
    a, b, waits = films(c, media, 3)
    for job in (a, b):
        api.db.update_job(job, status="failed", message="Verification failed: duration (61.20s vs 60.60s)", finished=time.time())
    api.db.add_issue(api.db.get_job(a)["path"], "verification", "Verification failed", job=a)
    assert api.db.issue_counts()["error"] == 1
    key = make_key(c, may_requeue=True)
    with caplog.at_level("INFO", logger="mediaconverter"):
        res = ask(outside(c), key, {"jobs": [b, a], "reason": "fixed in the new version\nJob 1: made up line"})
    assert res.status_code == 200 and res.json() == {"requeued": [b, a], "refused": [], "left_today": 98}
    assert res.headers["cache-control"] == "no-store"
    assert states([a, b, waits]) == ["queued"] * 3
    assert [api.db.get_job(job)["again"] for job in (a, b, waits)] == ["agent", "agent", None]
    order = [job["id"] for job in c.get("/api/jobs", params={"status": "queued"}).json()]
    assert order == [b, a, waits], "they run next, in the order they were named, as retried files do"
    assert api.db.issue_counts()["error"] == 0, "a file that is run again leaves the Issues list"
    said = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Remote monitoring: 2 file(s) put back in line")]
    assert len(said) == 1 and f"(jobs {b}, {a}); 0 refused" in said[0] and '"fixed in the new version Job 1: made up line"' in said[0]
    assert "\n" not in said[0]
    own = [r.getMessage() for r in caplog.records if "run again from outside with the monitoring key" in r.getMessage()]
    assert len(own) == 2 and own[0].startswith(f"Job {b}: ")
    assert c.get(CARD).json()["requeued_24h"] == 2
    listed = {job["id"]: job for job in c.get("/api/jobs", params={"status": "queued"}).json()}
    assert listed[a]["again"] == "agent", "the queue's list carries the mark for the page"


def test_it_is_refused_what_retry_is_refused_by_the_same_function(client):
    """What it tests: a conversion that replaced its original, a file in work, an unknown number and a file that is gone are each refused with a fixed word while a good one beside them is queued; the page's Retry refuses the same ones; both routes go through one function."""
    c, media = client
    converted, running, gone, good = films(c, media, 4)
    api.db.update_job(converted, status="done", finished=time.time(), detail={"original": {"replaced": True}})
    api.db.update_job(running, status="encoding")
    api.db.update_job(gone, status="failed", message="what happened", finished=time.time())
    os.remove(api.db.get_job(gone)["path"])
    api.db.update_job(good, status="skipped", message="kept", finished=time.time())
    key = make_key(c, may_requeue=True)
    before = {job: api.db.get_job(job) for job in (converted, running, gone)}
    res = ask(outside(c), key, {"jobs": [converted, running, 987654, gone, good], "reason": WHY})
    assert res.status_code == 200
    assert res.json() == {"requeued": [good], "left_today": 99,
                          "refused": [{"job": converted, "why": "converted"}, {"job": running, "why": "not_finished"},
                                      {"job": 987654, "why": "not_found"}, {"job": gone, "why": "source_gone"}]}
    assert {job: api.db.get_job(job) for job in (converted, running, gone)} == before, "a refused job is not touched"
    assert api.db.get_job(good)["again"] == "agent"
    assert [c.post(f"/api/jobs/{job}/retry").status_code for job in (converted, running, 987654, gone)] == [409, 409, 409, 404]
    assert "run_again(job_id)" in inspect.getsource(api.retry) and "run_again(job_id, by_agent=True)" in inspect.getsource(api.monitor_requeue)
    assert "retry_job" not in inspect.getsource(api.monitor_requeue), "the requeue writes nothing by itself"
    api.db.update_job(good, status="done", finished=time.time(), detail={"original": {"replaced": True, "restored": True}})
    assert ask(outside(c), key, {"jobs": [good], "reason": WHY}).json()["requeued"] == [good], "as Retry: once the original is back, the file may run again"


BAD = [b"", b"{", b"null", b"[]", b"[1]", b'"1"', b"12", b"{}", b'{"jobs": [1]}', b'{"reason": "x"}', b'{"jobs": 1, "reason": "x"}',
       b'{"jobs": "1", "reason": "x"}', b'{"jobs": [], "reason": "x"}', b'{"jobs": ["1"], "reason": "x"}', b'{"jobs": [1.0], "reason": "x"}',
       b'{"jobs": [1.5], "reason": "x"}', b'{"jobs": [true], "reason": "x"}', b'{"jobs": [null], "reason": "x"}', b'{"jobs": [[1]], "reason": "x"}',
       b'{"jobs": [0], "reason": "x"}', b'{"jobs": [-1], "reason": "x"}', b'{"jobs": [1, 1], "reason": "x"}', b'{"jobs": [1e400], "reason": "x"}',
       b'{"jobs": [99999999999999999999999], "reason": "x"}', b'{"jobs": [1], "reason": ""}', b'{"jobs": [1], "reason": " \\n\\t "}',
       b'{"jobs": [1], "reason": 5}', b'{"jobs": [1], "reason": "x", "all": true}', b'{"jobs": [1], "reason": "x", "paths": ["/media"]}',
       b'{"jobs": [1], "reason": "x", "paused": false}', b'{"jobs": {"1": 1}, "reason": "x"}', b'{"job": 1, "reason": "x"}',
       b'{"jobs": [1], "reason": "x", "status": "failed"}', b"\xff\xfe", b'{"jobs": [1], "reason": "x"} trailing']


@pytest.mark.parametrize("body", BAD)
def test_any_other_body_is_refused_and_does_nothing(client, body):
    """What it tests: a body that is not exactly job numbers and one text gets 400 and queues nothing, also when job 1 exists and could be queued; the refusal is the app's own sentence and repeats nothing that was sent."""
    c, media = client
    jobs = failed(c, media, 2)
    assert 1 in jobs, "the job the bodies name is there"
    key = make_key(c, may_requeue=True)
    before = everything(api.db)
    res = ask(outside(c), key, body)
    assert res.status_code == 400, body
    assert res.json()["detail"] in (monitor.REQUEUE_SHAPE, "Name between 1 and 20 job numbers in one request.",
                                    "A job number is a whole number above nought, and each is named once.",
                                    "Give a reason: a few words on why these files should run again.")
    assert everything(api.db) == before and states(jobs) == ["failed", "failed"]
    assert c.get(CARD).json()["requeued_24h"] == 0


def test_at_most_twenty_numbers_a_request(client):
    """What it tests: 21 numbers are refused whole, 20 are taken; a refused request does not count against the time between two requests."""
    c, media = client
    jobs = failed(c, media, 21)
    key = make_key(c, may_requeue=True)
    stranger = outside(c)
    headers = {"X-Monitor-Key": key}
    assert monitor.MAX_REQUEUE_JOBS == 20
    res = stranger.post(REQUEUE, headers=headers, json={"jobs": jobs, "reason": WHY})
    assert res.status_code == 400 and states(jobs) == ["failed"] * 21
    res = stranger.post(REQUEUE, headers=headers, json={"jobs": jobs[:20], "reason": WHY})
    assert res.status_code == 200 and res.json()["requeued"] == jobs[:20] and states(jobs) == ["queued"] * 20 + ["failed"]


def test_at_most_a_hundred_files_in_a_day_and_a_new_key_does_not_reset_it(client):
    """What it tests: with 98 files queued in the last 24 hours two more are taken and the third is refused with "daily_limit"; at the limit nothing is queued; a replaced key inherits the count; entries older than a day no longer count."""
    c, media = client
    jobs = failed(c, media, 4)
    key = make_key(c, may_requeue=True)
    assert monitor.REQUEUE_PER_DAY == 100
    now = time.time()
    monitor.note_requeued(api.db, 98, now - 3600)
    assert monitor.requeue_room(api.db) == 2
    res = ask(outside(c), key, {"jobs": jobs[:3], "reason": WHY})
    assert res.json() == {"requeued": jobs[:2], "refused": [{"job": jobs[2], "why": "daily_limit"}], "left_today": 0}
    assert states(jobs) == ["queued", "queued", "failed", "failed"]
    res = ask(outside(c), key, {"jobs": jobs[2:], "reason": WHY})
    assert res.status_code == 200 and res.json()["requeued"] == [] and {r["why"] for r in res.json()["refused"]} == {"daily_limit"}
    key = make_key(c)
    assert c.get(CARD).json()["requeued_24h"] == 100 and c.get(CARD).json()["may_requeue"] is True
    assert ask(outside(c), key, {"jobs": jobs[2:], "reason": WHY}).json()["requeued"] == [], "a new key is no way round the limit"
    assert outside(c).get(STATE, headers={"X-Monitor-Key": key}).json()["requeue_left"] == 0
    assert monitor.requeue_room(api.db, now + 86400 - 3000) == 98, "the 98 of an hour ago are over a day old by then"
    assert len(api.db.meta(monitor.NOTE)["requeued"]) == 100, "the note never holds more than the limit"


def test_a_body_with_no_stated_length_or_a_long_one_is_refused_unread(client):
    """What it tests: a body sent in pieces without a length gets 411 and one over 2 KB gets 413, both before anything is read, and neither queues a file; without the key such a request gets the plain 401."""
    c, media = client
    (job,) = failed(c, media)
    key = make_key(c, may_requeue=True)
    stranger = outside(c)
    long = json.dumps({"jobs": [job], "reason": "x" * 3000})
    assert len(long) > monitor.MAX_BODY == 2048
    assert ask(stranger, key, long).status_code == 413 and states([job]) == ["failed"]
    monitor.limits = monitor.Limits()
    pieces = stranger.post(REQUEUE, headers={"X-Monitor-Key": key, "Content-Type": "application/json"}, content=iter([b'{"jobs":[1],', b'"reason":"x"}']))
    assert pieces.status_code == 411 and states([job]) == ["failed"]
    assert ask(stranger, None, long).status_code == 401


def test_requests_come_only_so_often_and_a_stranger_cannot_use_that_up(client):
    """What it tests: a second request with the key within 30 seconds gets 429 with Retry-After; requests without the key are not counted; the pause and the reading addresses keep counts of their own."""
    c, media = client
    a, b = failed(c, media, 2)
    key = make_key(c, may_requeue=True)
    c.put(CARD + "/pause", json={"on": True})
    stranger = outside(c)
    headers = {"X-Monitor-Key": key}
    for _ in range(20):
        assert stranger.post(REQUEUE, json={"jobs": [a], "reason": WHY}).status_code == 401
    assert stranger.post(REQUEUE, headers=headers, json={"jobs": [a], "reason": WHY}).json()["requeued"] == [a]
    again = stranger.post(REQUEUE, headers=headers, json={"jobs": [b], "reason": WHY})
    assert again.status_code == 429 and 1 <= int(again.headers["retry-after"]) <= monitor.REQUEUE_EVERY + 1 == 31
    assert states([b]) == ["failed"]
    assert stranger.get(STATE, headers=headers).status_code == 200, "reading is counted apart"
    assert stranger.post(monitor.PAUSE, headers=headers, json={"reason": "x"}).status_code == 200, "and so is the pause"


def test_the_key_with_both_permissions_on_opens_no_other_route(client):
    """What it tests: on every other route of the app the key is still worth nothing for any method, so it cannot add, start, move, cancel or delete a file or change a setting; the requeue address takes it in its header only."""
    c, media = client
    jobs = failed(c, media, 2)
    key = make_key(c, may_requeue=True)
    c.put(CARD + "/pause", json={"on": True})
    before = everything(api.db)
    seen = 0
    ways = ({"headers": {"X-Monitor-Key": key}}, {"headers": {"Authorization": f"Bearer {key}"}}, {"cookies": {auth.COOKIE: key}},
            {"params": {"key": key, "monitor_key": key, "x-monitor-key": key}})
    for method, path in api_routes(c.app):
        if (method, path) in auth.OPEN or path in monitor.PATHS or path in monitor.WRITES:
            continue
        for way in ways:
            res = TestClient(c.app).request(method, path.replace("{job_id}", str(jobs[0])), json={"jobs": jobs, "reason": WHY, "paths": [str(media)]}, **way)
            assert res.status_code == 401 and res.json()["code"] == "signed_out", (method, path, list(way))
        seen += 1
    assert seen >= 90, "the walk covered the API"
    for way in ways[1:]:
        monitor.limits = monitor.Limits()
        assert TestClient(c.app).post(REQUEUE, json={"jobs": jobs, "reason": WHY}, **way).status_code == 401, list(way)
    assert everything(api.db) == before and states(jobs) == ["failed", "failed"]
    assert sorted(path for _, path in api_routes(c.app) if path.startswith("/api/monitor")) == ["/api/monitor", "/api/monitor/logs", "/api/monitor/pause", "/api/monitor/requeue"]


def test_the_switch_is_an_admins_needs_a_key_and_ends_with_it(client, caplog):
    """What it tests: only an Admin changes the switch; without a key there is nothing to switch (409); it takes true or false alone; each change is logged once with who made it; turning the monitoring off ends it and the next key starts without it; it is no setting."""
    c, media = client
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    assert c.put(CARD + "/requeue", json={"on": True}).status_code == 409
    make_key(c)
    for who in (viewer, operator, outside(c)):
        assert who.put(CARD + "/requeue", json={"on": True}).status_code in (401, 403)
    assert c.get(CARD).json()["may_requeue"] is False
    for bad in ({}, {"on": "perhaps"}, {"on": None}, {"may_requeue": True}):
        assert c.put(CARD + "/requeue", json=bad).status_code == 422 and c.get(CARD).json()["may_requeue"] is False, bad
    with caplog.at_level("INFO", logger="mediaconverter"):
        assert c.put(CARD + "/requeue", json={"on": True}).json()["may_requeue"] is True
        assert c.put(CARD + "/requeue", json={"on": True}).json()["may_requeue"] is True
        assert c.put(CARD + "/requeue", json={"on": False}).json()["may_requeue"] is False
    lines = [r.getMessage() for r in caplog.records if "back in line from outside was switched" in r.getMessage()]
    assert [line.split(" was switched ")[1].split(".")[0] for line in lines] == ["on by keeper", "off by keeper"]
    assert auth.required_role("PUT", CARD + "/requeue") == "admin"
    c.put(CARD + "/requeue", json={"on": True})
    assert api.db.meta(monitor.NOTE)["may_requeue"] is True and "may_requeue" not in json.dumps(api.db.settings())
    assert not any("requeue" in name for name in api.config.DEFAULTS)
    c.delete(CARD)
    assert c.get(CARD).json()["may_requeue"] is False
    key = make_key(c)
    assert c.get(CARD).json()["may_requeue"] is False and ask(outside(c), key).status_code == 403


def test_the_card_states_the_limits_the_code_holds(client):
    """What it tests: the card's state carries the three limits of the requeue from the module's own values."""
    c, _ = client
    make_key(c, may_requeue=True)
    limits = c.get(CARD).json()["limits"]
    assert (limits["requeue_every"], limits["max_requeue_jobs"], limits["requeue_per_day"]) == (30, 20, 100)
    assert (monitor.REQUEUE_EVERY, monitor.MAX_REQUEUE_JOBS, monitor.REQUEUE_PER_DAY) == (30, 20, 100)


@node
@pytest.mark.parametrize("may_pause, may_requeue", [(False, False), (False, True), (True, False), (True, True)])
def test_the_text_for_an_agent_names_the_requeue_only_when_it_is_permitted(may_pause, may_requeue):
    """What it tests: the page's own function, run with Node.js, names the requeue address, its body, its limits and its refusal words only with the permission on, says "read only" only with both off, and never holds a key."""
    start = PAGE.index("function agentText(m) {")
    function = PAGE[start:PAGE.index("\n}\n", start) + 3]
    card = {"on": True, "may_pause": may_pause, "may_requeue": may_requeue, "expires": 1800000000, "lifetime_days": 90, "limits": monitor._limits()}
    script = f"const location = {{ origin: 'https://converter.example' }};\n{function}\nprocess.stdout.write(agentText({json.dumps(card)}));"
    ran = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stderr
    text = ran.stdout
    assert "vcm_" not in text and "undefined" not in text and "NaN" not in text
    assert ("You can read only." in text) is (not may_pause and not may_requeue)
    assert ("You cannot add, cancel or delete a file, resume the queue or change a setting." in text) is (may_pause or may_requeue)
    assert ("/api/monitor/pause" in text) is may_pause
    if may_requeue:
        assert 'POST https://converter.example/api/monitor/requeue with the JSON body {"jobs": [1, 2], "reason": "a few words"}' in text
        assert "at most 20 numbers a request" in text and "every 30 seconds" in text and "at most 100 files in 24 hours" in text
        for word in ("not_found", "not_finished", "converted", "source_gone", "daily_limit"):
            assert word in text, word
        assert "Tell me which files you queued again." in text
    else:
        assert "/api/monitor/requeue" not in text


def test_the_card_and_the_queue_carry_the_switch_and_the_mark():
    """What it tests: the Remote monitoring card has the second switch with its own id, saved when changed, and says what it cannot do; the directions name both switches; the queue's tag knows a job the agent queued."""
    panel = PAGE.split("function monitorPanel() {")[1].split("\nfunction usersPanel")[0]
    assert 'id: "monitor-may-requeue"' in panel and 'api("/settings/monitor-key/requeue", "PUT", { on })' in panel
    assert "a finished conversion is never run again" in panel and "It cannot add, cancel or delete a file" in panel
    assert "It does not depend on the permission to pause" in panel
    setup = PAGE.split("function monitorSetup(m) {")[1].split("\n}\n")[0]
    assert "Let the outside program run finished files again" in setup and "neither needs the other" in setup
    assert 'agent: ["Agent retry", "Queued again from outside with the monitoring key"]' in PAGE
