"""The monitoring key may pause the queue only when an Admin allows it, and it can do nothing more than that.

What is tested: the one address of the monitoring that changes something, POST /api/monitor/pause
(vc/monitor.py, vc/api.py), and the switch on the Remote monitoring card that permits it. The owner asked
that the remote agent be allowed to pause the queue by its own judgement, off unless switched on, and
independent of the app's own pause at a serious error. These tests hold the door:

  * off by default: with the right key the address answers 403 and nothing changes
  * without the key in force every request gets, byte for byte, the answer any route gives without a
    session, whether the permission is on or off; no session opens the address, also not an Admin's
  * only POST is answered; crafted addresses reach neither the pause nor another route
  * allowed: the queue is paused, with the reason kept, shown in the status and written to the log; a
    second request changes nothing and the first reason stands
  * it cannot resume, and it takes nothing but one text: every other body is refused with 400 and does
    nothing; the refusal never repeats what was sent
  * the reason is the sender's text and is kept as one plain line of at most 200 characters
  * a body with no stated length or a long one is refused unread; requests come only so often, and a
    stranger cannot use that up
  * the key with the permission on still opens no other route
  * the switch is an Admin's; it needs a key; a replaced key keeps it, a removed key ends it, and so do
    a reset of the built-in account and a factory reset; it is in no backup
  * the two pauses do not depend on each other
  * the card hands an agent the addresses, header names and limits, and never the key

Every name is made up. What each test checks is stated in its first line.
"""
import json
import os
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from test_auth import api_routes, member
from vc import api, auth, monitor, serious

STATE, LOGS = monitor.PATHS
PAUSE = monitor.PAUSE
CARD = "/api/settings/monitor-key"
PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed to run the page's functions")


@pytest.fixture(autouse=True)
def fresh_counters(monkeypatch):
    monkeypatch.setattr(monitor, "limits", monitor.Limits())
    monkeypatch.setattr(monitor, "_refused", 0)
    monkeypatch.setattr(monitor, "_refused_logged", 0.0)
    monkeypatch.setattr(monitor, "_used_logged_day", "")


@pytest.fixture()
def running(client):
    """An installation whose queue runs."""
    c, media = client
    api.db.update_settings({"paused": False})
    return c, media


def make_key(c, may_pause=False) -> str:
    res = c.post(CARD)
    assert res.status_code == 200, res.text
    if may_pause:
        assert c.put(CARD + "/pause", json={"on": True}).json()["may_pause"] is True
    return res.json()["key"]


def outside(c) -> TestClient:
    """The outside program: a client with no session of any kind."""
    return TestClient(c.app)


def ask(who, key=None, body={"reason": "three files failed alike"}, url=PAUSE, method="POST", **more):
    """One request to pause, with the limits out of the way: they have a test of their own."""
    monitor.limits = monitor.Limits()
    headers = {"X-Monitor-Key": key} if key else {}
    if isinstance(body, (bytes, str)):
        return who.request(method, url, headers={**headers, "Content-Type": "application/json"}, content=body, **more)
    return who.request(method, url, headers=headers, json=body, **more)


def refusal(res) -> tuple:
    """Everything of an answer a caller can tell apart, but the time it was sent."""
    return (res.status_code, res.content, sorted((k.lower(), v) for k, v in res.headers.items() if k.lower() != "date"))


def everything(db, but=()) -> dict:
    """Every row of every table, but the key's own note and the rows named."""
    tables = [r["name"] for r in db._exec("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    found = {t: [tuple(r) for r in db._exec(f'SELECT * FROM "{t}" ORDER BY 1')] for t in tables if t != "sessions"}
    found["settings"] = [row for row in found["settings"] if row[0] not in ("_" + monitor.NOTE, *but)]
    return found


def standing(db) -> bool:
    return db.settings()["paused"] is True


def test_it_is_off_until_an_admin_switches_it_on(running):
    """What it tests: a new key may not pause. With the right key the address answers 403 with its own code, the queue runs on, nothing is written but the key's note of its use, and the state says so."""
    c, _ = running
    key = make_key(c)
    assert c.get(CARD).json()["may_pause"] is False
    before = everything(api.db)
    res = ask(outside(c), key)
    assert res.status_code == 403 and res.json()["code"] == "pause_not_allowed" and "Settings" in res.json()["detail"]
    assert not standing(api.db) and everything(api.db) == before and api.db.meta(serious.NOTE) is None
    assert outside(c).get(STATE, headers={"X-Monitor-Key": key}).json()["may_pause"] is False


@pytest.mark.parametrize("allowed", [False, True])
def test_without_the_key_in_force_the_refusal_is_that_of_any_route(running, allowed):
    """What it tests: no key, a wrong key, the key that was replaced, an expired key and a removed key get the very answer of a route without a session, with the permission on and off, and the queue runs on."""
    c, _ = running
    stranger = outside(c)
    usual = refusal(stranger.post("/api/jobs/clear", json={}))
    assert usual[0] == 401
    assert refusal(ask(stranger)) == usual, "no key exists"
    old = make_key(c, allowed)
    key = make_key(c)
    assert c.get(CARD).json()["may_pause"] is allowed, "a replaced key keeps the switch as the card shows it"
    for wrong in (None, "", "x", old, key[:-1], key + "x", key.upper(), " " + key, "vcm_" + "A" * 43, "y" * 5000):
        try:
            res = ask(stranger, wrong)
        except Exception:
            continue   # a client cannot even send it
        assert refusal(res) == usual, wrong
    note = api.db.meta(monitor.NOTE)
    api.db.set_meta(monitor.NOTE, {**note, "expires": time.time() - 1})
    assert refusal(ask(stranger, key)) == usual, "an expired key"
    api.db.set_meta(monitor.NOTE, note)
    c.delete(CARD)
    assert refusal(ask(stranger, key)) == usual, "turned off"
    assert not standing(api.db) and api.db.meta(serious.NOTE) is None


def test_no_session_opens_it(running):
    """What it tests: an Admin, an Operator and a Viewer, each signed in, get the refusal of an unknown caller, with the permission on; the Admin's own Pause queue button works as before and leaves no reason."""
    c, _ = running
    make_key(c, may_pause=True)
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    usual = refusal(outside(c).post("/api/jobs/clear", json={}))
    for who in (c, operator, viewer):
        assert who.get("/api/jobs").status_code == 200, "the session is good"
        assert refusal(ask(who)) == usual
    assert not standing(api.db)
    assert operator.put("/api/settings", json={"paused": True}).status_code == 200 and standing(api.db) and api.db.meta(serious.NOTE) is None


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
def test_only_post_is_answered(running, method):
    """What it tests: any other method is refused like a request without a session, with the key and the permission on, and changes nothing."""
    c, _ = running
    key = make_key(c, may_pause=True)
    before = everything(api.db)
    for who in (outside(c), c):
        monitor.limits = monitor.Limits()
        res = who.request(method, PAUSE, headers={"X-Monitor-Key": key}, **({} if method in ("GET", "HEAD", "OPTIONS") else {"json": {"reason": "x"}}))
        assert res.status_code == 401, method
        assert method == "HEAD" or res.json()["code"] == "signed_out"
    assert everything(api.db) == before and not standing(api.db)


@pytest.mark.parametrize("address", ["/api/monitor/pause/", "/api/monitor/pause//", "/api/monitor//pause", "//api/monitor/pause", "/api/monitor/pause/..", "/api/monitor/pause/x",
                                     "/api/monitor/pause%2f", "/api/monitor/pause;x", "/API/MONITOR/PAUSE", "/api/monitor/Pause", "/api/monitor/pausex",
                                     "/api/monitor/pause.json", "/api/monitor/pause%00", "/api/monitor/pause/../../settings", "/api/monitor/resume", "/api/monitor/unpause",
                                     "/api/monitor/start", "/api/monitor/settings", "/api/monitor\\pause"])
def test_crafted_addresses_reach_neither_the_pause_nor_another_route(running, address):
    """What it tests: with the key and the permission on, an address that is not exactly the one pauses nothing and changes nothing, whatever body it carries; there is no address that resumes."""
    c, _ = running
    key = make_key(c, may_pause=True)
    before = everything(api.db)
    for body in ({"reason": "x"}, {"paused": False}, {}):
        try:
            res = ask(outside(c), key, body, url=address, follow_redirects=False)
        except Exception:
            continue   # the client refuses to send such an address
        assert res.status_code in (307, 401, 404, 405), (address, res.status_code)
        assert b'"paused"' not in res.content
    assert everything(api.db) == before and not standing(api.db)


def test_an_encoded_slash_is_the_same_address_behind_the_same_gate(running):
    """What it tests: the server reads "%2f" as the slash it stands for, in the gate and in the router alike, so such an address is the pause address itself and is held to every rule of it: no key, 401; the key without the permission, 403."""
    c, _ = running
    usual = refusal(outside(c).post("/api/jobs/clear", json={}))
    assert refusal(ask(outside(c), None, url="/api/monitor%2fpause")) == usual
    key = make_key(c)
    assert refusal(ask(outside(c), "wrong", url="/api/monitor%2Fpause")) == usual
    assert ask(outside(c), key, url="/api/monitor%2fpause").status_code == 403 and not standing(api.db)
    assert ask(c, None, url="/api/monitor%2fpause").status_code == 401, "an Admin's session does not open it this way either"


def test_allowed_it_pauses_the_queue_and_keeps_the_reason(running, caplog):
    """What it tests: with the permission on, a POST with the key and a reason pauses the queue as the page's button does; the status carries who, when and the reason for the Queue page, the log has one line with the reason, and the monitoring's own state names who paused, and when, without the text."""
    c, media = running
    key = make_key(c, may_pause=True)
    before, at = everything(api.db, but=("paused", "_" + serious.NOTE)), time.time()
    with caplog.at_level("INFO", logger="mediaconverter"):
        res = ask(outside(c), key, {"reason": "Four files in a row lost their audio"})
    assert res.status_code == 200 and res.json() == {"paused": True, "changed": True} and res.headers["cache-control"] == "no-store"
    assert standing(api.db)
    assert everything(api.db, but=("paused", "_" + serious.NOTE)) == before, "nothing else was written"
    told = c.get("/api/status").json()["pause"]
    assert told["by"] == "monitor" and told["kind"] == "remote" and told["text"] == "Four files in a row lost their audio" and told["at"] >= at - 1
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Remote monitoring: the queue was paused from outside")]
    assert len(lines) == 1 and '"Four files in a row lost their audio"' in lines[0] and key not in caplog.text
    monitor.limits = monitor.Limits()
    state = outside(c).get(STATE, headers={"X-Monitor-Key": key}).json()
    assert state["may_pause"] is True and state["queue"]["paused"] is True
    assert state["queue"]["paused_by"] == {"by": "monitor", "kind": "remote", "at": told["at"]} and "lost their audio" not in json.dumps(state)


def test_a_second_request_changes_nothing_and_it_cannot_resume(running):
    """What it tests: while the queue stands, by the agent's first request or by a person, a further request answers that nothing changed and the first reason stays; no body of any shape makes the queue run again."""
    c, _ = running
    key = make_key(c, may_pause=True)
    assert ask(outside(c), key, {"reason": "first"}).json() == {"paused": True, "changed": True}
    assert ask(outside(c), key, {"reason": "second"}).json() == {"paused": True, "changed": False}
    assert api.db.meta(serious.NOTE)["text"] == "first"
    for body in ({"paused": False}, {"reason": "go on", "paused": False}, {"reason": "x", "resume": True}, {"resume": True}, {"on": False}, [False], False, "resume"):
        res = ask(outside(c), key, body)
        assert res.status_code == 400 and standing(api.db), body
    for params in ({"paused": "false"}, {"resume": "1"}, {"on": "false"}):
        assert ask(outside(c), key, {"reason": "x"}, params=params).json()["changed"] is False and standing(api.db)
    # Resuming is a person's: the Admin does it, the reason goes, and the agent's next request pauses anew.
    assert c.put("/api/settings", json={"paused": False}).status_code == 200
    serious.follow(api.db, api.db.settings())
    assert api.db.meta(serious.NOTE) is None and c.get("/api/status").json()["pause"] is None
    assert ask(outside(c), key, {"reason": "third"}).json()["changed"] is True and api.db.meta(serious.NOTE)["text"] == "third"
    # A person's pause is not given a reason by a later request.
    c.put("/api/settings", json={"paused": False})
    serious.follow(api.db, api.db.settings())
    c.put("/api/settings", json={"paused": True})
    assert ask(outside(c), key, {"reason": "fourth"}).json()["changed"] is False and api.db.meta(serious.NOTE) is None


@pytest.mark.parametrize("body", [b"", b"{", b"null", b"[]", b'"pause"', b"12", b"{}", b'{"reason": 5}', b'{"reason": null}', b'{"reason": ["x"]}', b'{"reason": {"a": 1}}',
                                  b'{"reason": ""}', b'{"reason": "   "}', b'{"reason": "\\n\\t\\r"}', b'{"reason": "\\u202e\\u200b"}', b'{"reason": "x", "more": 1}',
                                  b'{"Reason": "x"}', b'{"why": "MARKER-9731"}', b"\xff\xfe{}", b"reason=MARKER-9731", b"[" * 1500])
def test_any_other_body_is_refused_and_does_nothing(running, body):
    """What it tests: a body that is not one JSON object with the text "reason" alone, or whose reason holds no plain character, gets 400 with a text that repeats nothing of what was sent, and the queue runs on."""
    c, _ = running
    key = make_key(c, may_pause=True)
    res = ask(outside(c), key, body)
    assert res.status_code == 400, res.text
    assert b"MARKER" not in res.content and b"\\u202e" not in res.content and "reason" in res.json()["detail"]
    assert not standing(api.db) and api.db.meta(serious.NOTE) is None


def test_the_reason_is_kept_as_one_plain_line_of_limited_length():
    """What it tests: line ends, control characters and invisible formatting characters of the sender's text become spaces, runs of spaces one, markup stays plain text, and the text is cut to 200 characters."""
    clean = lambda text: monitor.reason_text(json.dumps({"reason": text}).encode())
    assert clean("  audio\nlost\r\n in\tfour files  ") == "audio lost in four files"
    assert clean("a\x00b\x1b[31mc\x7f") == "a b [31mc"
    assert clean("safe\u202egnp.exe\u2066\u200b\ufeff") == "safe gnp.exe"
    assert clean("2027-01-02 03:04:05+0000 ERROR   forged\u2028line\u2029") == "2027-01-02 03:04:05+0000 ERROR forged line"
    assert clean("<script>alert(1)</script> & 'x'") == "<script>alert(1)</script> & 'x'"
    assert clean("Quality fell on jobs 41, 42 and 43 (VMAF 91.2): paused by the 2 h check.") == "Quality fell on jobs 41, 42 and 43 (VMAF 91.2): paused by the 2 h check."
    assert clean("Qualité trop basse, 品質") == "Qualité trop basse, 品質"
    long = clean("word " * 400)
    assert len(long) <= monitor.MAX_REASON == 200 and long.startswith("word word") and not long.endswith(" ")
    with pytest.raises(monitor.Bad):   # only the first 800 characters are looked at at all
        clean("\n" * 900 + "late")


def test_a_body_with_no_stated_length_or_a_long_one_is_refused_unread(running):
    """What it tests: a body sent in pieces without a length gets 411 and one over 2 KB gets 413, both before anything is read, and neither pauses; without the key such a request gets the plain 401."""
    c, _ = running
    key = make_key(c, may_pause=True)
    stranger = outside(c)
    long = json.dumps({"reason": "x" * 3000})
    assert len(long) > monitor.MAX_PAUSE_BODY == 2048
    res = ask(stranger, key, long)
    assert res.status_code == 413 and not standing(api.db)
    monitor.limits = monitor.Limits()
    pieces = stranger.post(PAUSE, headers={"X-Monitor-Key": key, "Content-Type": "application/json"}, content=iter([b'{"reason":', b'"x"}']))
    assert pieces.status_code == 411 and not standing(api.db)
    assert ask(stranger, None, long).status_code == 401
    assert ask(stranger, key, json.dumps({"reason": "y" * 1900})).json()["changed"] is True, "a body within the limit is read, and its reason cut"
    assert len(api.db.meta(serious.NOTE)["text"]) == 200


def test_requests_come_only_so_often_and_a_stranger_cannot_use_that_up(running):
    """What it tests: a second request with the key within 30 seconds gets 429 with Retry-After, whatever the first one did; requests without the key are not counted; reading the state has its own count."""
    c, _ = running
    key = make_key(c, may_pause=True)
    stranger = outside(c)
    headers = {"X-Monitor-Key": key}
    for _ in range(20):
        assert stranger.post(PAUSE, json={"reason": "x"}).status_code == 401
    assert stranger.post(PAUSE, headers=headers, json={"reason": "now"}).json()["changed"] is True
    again = stranger.post(PAUSE, headers=headers, json={"reason": "again"})
    assert again.status_code == 429 and 1 <= int(again.headers["retry-after"]) <= monitor.PAUSE_EVERY + 1 == 31
    assert stranger.get(STATE, headers=headers).status_code == 200, "reading is counted apart"
    assert api.db.meta(serious.NOTE)["text"] == "now"


def test_the_key_with_the_permission_on_opens_no_other_route(running):
    """What it tests: on every other route of the app the key is still worth nothing for any method, and the pause address takes it in its header only: not as a bearer token, a cookie or in the address."""
    c, _ = running
    key = make_key(c, may_pause=True)
    seen = 0
    ways = ({"headers": {"X-Monitor-Key": key}}, {"headers": {"Authorization": f"Bearer {key}"}}, {"cookies": {auth.COOKIE: key}},
            {"params": {"key": key, "monitor_key": key, "x-monitor-key": key}})
    for method, path in api_routes(c.app):
        if (method, path) in auth.OPEN or path in monitor.PATHS or path in monitor.WRITES:
            continue   # the other address that writes has a permission and a test file of its own
        for way in ways:
            res = TestClient(c.app).request(method, path, json={"paused": True, "reason": "x"}, **way)
            assert res.status_code == 401 and res.json()["code"] == "signed_out", (method, path, list(way))
        seen += 1
    assert seen >= 90, "the walk covered the API"
    for way in ways[1:]:
        monitor.limits = monitor.Limits()
        assert TestClient(c.app).post(PAUSE, json={"reason": "x"}, **way).status_code == 401, list(way)
    assert not standing(api.db)


def test_the_switch_is_an_admins_and_needs_a_key(running, caplog):
    """What it tests: only an Admin reads or changes the switch; without a key there is nothing to switch (409); it takes true or false alone; each change is logged once with who made it, in the shape the redaction knows."""
    c, _ = running
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    assert c.put(CARD + "/pause", json={"on": True}).status_code == 409
    make_key(c)
    for who in (viewer, operator, outside(c)):
        res = who.put(CARD + "/pause", json={"on": True})
        assert res.status_code in (401, 403), res.text
    assert c.get(CARD).json()["may_pause"] is False
    for bad in ({}, {"on": "perhaps"}, {"on": None}, {"may_pause": True}):
        assert c.put(CARD + "/pause", json=bad).status_code == 422 and c.get(CARD).json()["may_pause"] is False, bad
    with caplog.at_level("INFO", logger="mediaconverter"):
        assert c.put(CARD + "/pause", json={"on": True}).json()["may_pause"] is True
        assert c.put(CARD + "/pause", json={"on": True}).json()["may_pause"] is True
        assert c.put(CARD + "/pause", json={"on": False}).json()["may_pause"] is False
    lines = [r.getMessage() for r in caplog.records if "pausing the queue from outside was switched" in r.getMessage()]
    assert [line.split(" was switched ")[1].split(".")[0] for line in lines] == ["on by keeper", "off by keeper"]
    assert auth.required_role("PUT", CARD + "/pause") == "admin"


def test_the_permission_ends_with_the_key_and_is_in_no_backup(running, tmp_path):
    """What it tests: turning the monitoring off ends the permission, and the next key starts without it; so do a reset of the built-in account and a factory reset; it lives in the key's own note, which no backup carries, and is no setting."""
    c, _ = running
    key = make_key(c, may_pause=True)
    assert api.db.meta(monitor.NOTE)["may_pause"] is True and "may_pause" not in json.dumps(api.db.settings())
    assert not any("pause" in name and "monitor" in name for name in api.config.DEFAULTS)
    c.delete(CARD)
    assert c.get(CARD).json()["may_pause"] is False
    key = make_key(c)
    assert c.get(CARD).json()["may_pause"] is False and ask(outside(c), key).status_code == 403
    assert c.put(CARD + "/pause", json={"on": True}).json()["may_pause"] is True
    api.accounts.reset_admin()
    assert api.db.meta(monitor.NOTE) is None and monitor.may_pause(api.db) is False
    key = make_key(c, may_pause=True)
    assert c.post("/api/factory-reset", json={"confirm": "RESET", "keep_accounts": True, "keep_learned": True}).status_code == 200
    assert monitor.may_pause(api.db) is False and ask(outside(c), key).status_code == 401
    from vc import appbackup
    source = open(appbackup.__file__, encoding="utf-8").read()
    assert "DELETE FROM settings WHERE key='_monitor'" in source, "the note that holds the permission is taken out of every backup"


def test_the_two_pauses_do_not_depend_on_each_other(running):
    """What it tests: with the app's own pause switched off the agent may still pause when permitted, and with the agent's permission off the app still pauses at a serious error; switching one never changes the other."""
    c, media = running
    key = make_key(c, may_pause=True)
    assert c.put("/api/settings", json={"pause_on_serious_error": False}).status_code == 200
    assert c.get(CARD).json()["may_pause"] is True
    assert ask(outside(c), key).json()["changed"] is True
    c.put("/api/settings", json={"paused": False, "pause_on_serious_error": True})
    serious.follow(api.db, api.db.settings())
    assert c.put(CARD + "/pause", json={"on": False}).json()["may_pause"] is False
    assert api.db.settings()["pause_on_serious_error"] is True
    path = media / "Night Train" / "Episode 01.mkv"
    path.write_bytes(b"x" * 100)
    job = api.db.add_job(str(path), root=str(media))
    api.db.update_job(job, status="failed", message="The output folder does not exist.", finished=time.time())
    api.db.update_settings({"output_dir": "not a full path"})
    assert serious.after(api.db, job, wait=lambda s: None) == "storage" and api.db.meta(serious.NOTE)["by"] == "app"
    assert ask(outside(c), key).status_code == 403


def test_the_card_states_the_limits_the_code_holds(running):
    """What it tests: the card's state carries the limits its directions and the text for an agent quote, taken from the module's own values, and never the key or its hash."""
    c, _ = running
    key = make_key(c, may_pause=True)
    card = c.get(CARD).json()
    assert card["limits"] == {"state_every": 5, "logs_every": 60, "pause_every": 30, "max_period_hours": 48, "max_back_days": 31, "max_reason": 200,
                              "requeue_every": 30, "max_requeue_jobs": 20, "requeue_per_day": 100}
    assert card["limits"]["pause_every"] == monitor.PAUSE_EVERY and card["limits"]["max_reason"] == monitor.MAX_REASON
    assert key not in json.dumps(card) and api.db.meta(monitor.NOTE)["hash"] not in json.dumps(card)


@node
@pytest.mark.parametrize("may_pause", [False, True])
def test_the_text_for_an_agent_names_addresses_headers_and_limits_and_never_a_key(may_pause):
    """What it tests: the page's own function, run with Node.js, builds the text from the page's address and the card's state: both reading addresses, the three header names, the limits, and the pause address only when it is permitted; it is built without the key."""
    start = PAGE.index("function agentText(m) {")
    function = PAGE[start:PAGE.index("\n}\n", start) + 3]
    assert "state.monitorKey" not in function and "key" not in function.replace("X-Monitor-Key", "").replace("the key", "").replace("The key", "").lower().replace("monitor-key", "")
    card = {"on": True, "may_pause": may_pause, "expires": 1800000000, "lifetime_days": 90,
            "limits": {"state_every": 5, "logs_every": 60, "pause_every": 30, "max_period_hours": 48, "max_back_days": 31, "max_reason": 200}}
    script = f"const location = {{ origin: 'https://converter.example' }};\n{function}\nprocess.stdout.write(agentText({json.dumps(card)}));"
    ran = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stderr
    text = ran.stdout
    assert "GET https://converter.example/api/monitor?since=<time>" in text and "GET https://converter.example/api/monitor/logs?since=<time>&until=<time>" in text
    for header in ("X-Monitor-Key", "CF-Access-Client-Id", "CF-Access-Client-Secret"):
        assert header in text
    assert "every 5 seconds" in text and "every 60 seconds" in text and "at most 48 hours" in text and "at most 31 days back" in text
    assert "vcm_" not in text and "undefined" not in text and "NaN" not in text
    if may_pause:
        assert 'POST https://converter.example/api/monitor/pause with the JSON body {"reason": "a few words"}' in text and "at most 200 characters" in text
        assert "every 30 seconds" in text and "only I resume the queue" in text and "read only" not in text
    else:
        assert "/api/monitor/pause" not in text and "You can read only." in text


def test_the_card_carries_the_switch_and_directions_for_every_way_in():
    """What it tests: the Remote monitoring card has the switch with its own id, saved when changed, and a fold with step-by-step directions: in the app, without a tunnel, with a Cloudflare tunnel, with another reverse proxy, and for an AI agent, with a button that copies the text; the directions name no real host."""
    panel = PAGE.split("function monitorPanel() {")[1].split("\nfunction usersPanel")[0]
    assert 'id: "monitor-may-pause"' in panel and 'api("/settings/monitor-key/pause", "PUT", { on })' in panel and "monitorSetup(m)" in panel
    assert "It cannot resume the queue or change anything else" in panel and "either works without the other" in panel
    setup = PAGE.split("function monitorSetup(m) {")[1].split("\n}\n")[0]
    assert 'keptFold("monitor-setup", "How to set it up, step by step"' in setup
    for heading in ("1. In this app", "2. The way in from outside", "Without a tunnel: same network or VPN", "With a Cloudflare tunnel", "With another reverse proxy", "3. Connect an AI agent"):
        assert f'"{heading}"' in setup, heading
    for said in ("Service Auth", "Generate token", "the secret is never shown again", "401 Response for Service Auth policies", "api/monitor", "one year",
                 "never send the key over plain http outside your own network", "Never paste it into a chat", "Bearer"):
        assert said in setup, said
    assert 'id: "copy-agent-text"' in setup and 'copyText(text, "The text was copied.")' in setup and 'id: "agent-text"' in setup
    import re
    hosts = set(re.findall(r"https?://[A-Za-z0-9.\-]+", setup))
    assert hosts <= {"http://192.0.2.10"}, "only a documentation address stands in the directions"
