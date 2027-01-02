"""The read-only monitoring answers only to its key, the key opens nothing else, and nothing gives the key away.

What is tested: vc/monitor.py lets an outside program read the queue's state (/api/monitor) and the
redacted log data of a period (/api/monitor/logs). It is off until an Admin makes a key in Settings.
These tests hold the door itself:

  * off by default; every refusal (off, no key, a wrong key, the key that was replaced, an expired key)
    is, byte for byte, the answer any route gives without a session
  * the key opens no other route of the app, sent as its header, as a bearer token, as the session
    cookie or in the address; and no session, also not an Admin's, opens the two addresses
  * only GET is answered; nothing is changed by any request, except the key's own note of its use
  * crafted addresses do not reach the two answers
  * a period that is not plain seconds, or too long, is refused with 400 and does no work
  * the answers are limited in how often they come, counted only for the right key
  * the key and its hash are in no log, export, backup or answer; only Admins reach the card's routes;
    a reset of the built-in account and a factory reset turn the monitoring off

What the answers contain is held by test_the_monitoring_answers_hold_no_name_no_address_and_no_account.py.
Every name is made up. What each test checks is stated in its first line.
"""
import hashlib
import io
import json
import os
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN_NAME, sign_in
from test_auth import api_routes, member
from vc import api, auth, log, monitor

STATE, LOGS = monitor.PATHS
CARD = "/api/settings/monitor-key"
# The card of an installation without a key. Since 0.22.0 it also says that the key may not pause the queue, and carries the
# limits its directions state (held by test_the_monitoring_key_may_pause_the_queue_only_when_allowed_and_nothing_more.py).
OFF = {"on": False, "may_pause": False, "may_requeue": False, "lifetime_days": 90, "limits": monitor._limits()}


@pytest.fixture(autouse=True)
def fresh_counters(monkeypatch):
    monkeypatch.setattr(monitor, "limits", monitor.Limits())
    monkeypatch.setattr(monitor, "_refused", 0)
    monkeypatch.setattr(monitor, "_refused_logged", 0.0)
    monkeypatch.setattr(monitor, "_used_logged_day", "")


def make_key(c) -> str:
    res = c.post(CARD)
    assert res.status_code == 200, res.text
    return res.json()["key"]


def outside(c) -> TestClient:
    """The outside program: a client with no session of any kind."""
    return TestClient(c.app)


def read(who, url, key=None, **more):
    """One request with the limits out of the way: they have a test of their own."""
    monitor.limits = monitor.Limits()
    return who.get(url, headers={"X-Monitor-Key": key} if key else {}, **more)


def refusal(res) -> tuple:
    """Everything of an answer a caller can tell apart, but the time it was sent."""
    return (res.status_code, res.content, sorted((k.lower(), v) for k, v in res.headers.items() if k.lower() != "date"))


def everything(db) -> dict:
    """Every row of every table, but the key's own note."""
    tables = [r["name"] for r in db._exec("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    found = {t: [tuple(r) for r in db._exec(f'SELECT * FROM "{t}" ORDER BY 1')] for t in tables if t != "sessions"}
    found["settings"] = [row for row in found["settings"] if row[0] != "_" + monitor.NOTE]
    return found


def test_it_is_off_until_an_admin_makes_a_key(client):
    """What it tests: a new installation has no key; both addresses refuse like any route without a session, and the card says off."""
    c, _ = client
    assert c.get(CARD).json() == OFF
    assert api.db.meta(monitor.NOTE) is None
    stranger = outside(c)
    usual = refusal(stranger.get("/api/jobs"))
    assert usual[0] == 401 and json.loads(usual[1])["code"] == "signed_out"
    for url in (STATE, LOGS, LOGS + f"?since={int(time.time()) - 60}"):
        assert refusal(read(stranger, url)) == usual
        assert refusal(read(stranger, url, "vcm_" + "a" * 43)) == usual


def test_the_key_is_made_by_the_app_shown_once_and_kept_as_a_hash(client):
    """What it tests: the key has the app's prefix and 256 random bits, comes in the answer that made it and in no later one, and the database holds its SHA-256 only."""
    c, _ = client
    made = c.post(CARD).json()
    key = made["key"]
    assert key.startswith("vcm_") and len(key) == 47 and key != make_key(c), "a second press makes another key"
    key = make_key(c)
    note = api.db.meta(monitor.NOTE)
    assert note["hash"] == hashlib.sha256(key.encode()).hexdigest() and key not in json.dumps(note)
    assert note["created_by"] == ADMIN_NAME and note["expires"] - note["created"] == 90 * 86400
    shown = c.get(CARD)
    assert shown.json()["on"] is True and shown.json()["expired"] is False
    assert key not in shown.text and note["hash"] not in shown.text and "hash" not in shown.json()
    assert made["on"] is True and set(made) - {"key"} == set(shown.json())


def test_every_refusal_is_the_answer_of_a_route_without_a_session(client):
    """What it tests: with the monitoring on, no key, a wrong key, an over-long key, the replaced key and an expired key all get the very bytes another route gives an unknown caller; the key in force gets its answer."""
    c, _ = client
    stranger = outside(c)
    usual = refusal(stranger.get("/api/jobs"))
    old = make_key(c)
    key = make_key(c)
    since = f"?since={int(time.time()) - 600}"
    for url in (STATE, LOGS + since):
        assert read(stranger, url, key).status_code == 200
        for wrong in (None, "", "x", key[:-1], key + "x", key.upper(), "vcm_" + "b" * 43, old, key + "y" * 300, "é" * 10):
            try:
                res = read(stranger, url, wrong)
            except UnicodeEncodeError:
                continue   # a client cannot even send it
            assert refusal(res) == usual, (url, wrong)
    note = api.db.meta(monitor.NOTE)
    api.db.set_meta(monitor.NOTE, {**note, "expires": time.time() - 1})
    for url in (STATE, LOGS + since):
        assert refusal(read(stranger, url, key)) == usual, "an expired key"
    assert c.get(CARD).json()["expired"] is True
    c.delete(CARD)
    for url in (STATE, LOGS + since):
        assert refusal(read(stranger, url, key)) == usual, "turned off"
    assert c.get(CARD).json() == OFF and api.db.meta(monitor.NOTE) is None


def test_the_key_opens_no_other_route(client):
    """What it tests: on every other route of the app the key is worth nothing, sent as its header, as a bearer token, as the session cookie or in the address; on its own two it works only in its header."""
    c, _ = client
    key = make_key(c)
    seen = 0
    ways = ({"headers": {"X-Monitor-Key": key}}, {"headers": {"Authorization": f"Bearer {key}"}}, {"cookies": {auth.COOKIE: key}},
            {"params": {"key": key, "monitor_key": key, "x-monitor-key": key}})
    for method, path in api_routes(c.app):
        if (method, path) in auth.OPEN or path in monitor.PATHS:
            continue
        if path in monitor.WRITES:
            continue   # the two addresses the key may write to when an Admin allows it (0.22.0): each held by a test file of its own
        for way in ways:
            res = TestClient(c.app).request(method, path, json={}, **way)
            assert res.status_code == 401 and res.json()["code"] == "signed_out", (method, path, list(way))
        seen += 1
    assert seen >= 90, "the walk covered the API"
    for url in (STATE, LOGS + f"?since={int(time.time()) - 60}"):
        for way in ways[1:]:
            monitor.limits = monitor.Limits()
            res = TestClient(c.app).get(url, **way)
            assert res.status_code in (400, 401) and b"schema" not in res.content, (url, list(way))
            assert res.status_code == 401, "no header: refused before the address is read"


def test_no_session_opens_the_two_addresses(client):
    """What it tests: an Admin, an Operator and a Viewer, each signed in and able to read the queue, get the refusal of an unknown caller on both addresses, with the monitoring on and off."""
    c, _ = client
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    usual = refusal(outside(c).get("/api/jobs"))
    for on in (False, True):
        if on:
            make_key(c)
        for who in (c, operator, viewer):
            assert who.get("/api/jobs").status_code == 200, "the session is good"
            for url in (STATE, LOGS + f"?since={int(time.time()) - 60}"):
                assert refusal(read(who, url)) == usual


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
def test_only_get_is_answered(client, method):
    """What it tests: any other method is refused on both addresses, with the key and with an Admin's session, and changes nothing."""
    c, _ = client
    key = make_key(c)
    before = everything(api.db)
    for url in (STATE, LOGS + f"?since={int(time.time()) - 60}"):
        for who in (outside(c), c):
            monitor.limits = monitor.Limits()
            res = who.request(method, url, headers={"X-Monitor-Key": key}, **({} if method in ("HEAD", "OPTIONS") else {"json": {"paused": False}}))
            assert res.status_code == 401, (method, url)
            assert method == "HEAD" or res.json()["code"] == "signed_out"
    assert everything(api.db) == before and api.db.settings()["paused"] is True


@pytest.mark.parametrize("address", ["//api/monitor", "/api/monitor/", "/api/monitor//", "/api/monitor/../settings", "/api/monitor%2flogs", "/api/monitor%2Flogs",
                                     "/api/monitor;x", "/api/monitor;/../jobs", "/API/MONITOR", "/Api/Monitor/Logs", "/api/monitorx", "/api/monitor.json",
                                     "/api/monitor/logs/", "/api/monitor/logs/x", "/api/monitor/logs/../../users", "/api/monitor%00",
                                     "/api/monitor/%2e%2e/users", "/api/monitor\\logs"])
def test_crafted_addresses_reach_neither_answer_nor_another_route(client, address):
    """What it tests: with the key alone, an address that is not exactly one of the two gets no monitoring answer and no other route's data; with an Admin's session alone it never gets a monitoring answer."""
    c, _ = client
    key = make_key(c)
    stranger = outside(c)
    monitor.limits = monitor.Limits()
    res = stranger.get(address, headers={"X-Monitor-Key": key}, follow_redirects=False)
    decoded = "%2f" in address.lower()   # the server reads %2f as a slash: the address is the log address itself, held to the same rules
    assert res.status_code in ((400,) if decoded else (307, 401, 404)), (address, res.status_code)
    assert stranger.get(address, follow_redirects=False).status_code in (307, 401, 404), "and without the key it is refused like any other"
    assert b"schema" not in res.content and b"username" not in res.content and b"vmaf_target" not in res.content
    if res.status_code == 307:
        assert res.headers["location"].split("?")[0].endswith(("/api/monitor", "/api/monitor/logs")), "a redirect only to the plain address, where the key is asked for again"
    monitor.limits = monitor.Limits()
    with_session = c.get(address, follow_redirects=True)
    assert b'"schema"' not in with_session.content and with_session.headers.get("content-type") != "application/zip"


@pytest.mark.parametrize("query", ["since=nan", "since=inf", "since=-1", "since=-inf", "since=1e308", "since=1e3", "since=abc", "since=", "since=0x10", "since=1_000",
                                   "since=12345678901234567890", "since=%s&since=%s", "since=FUTURE", "since=NOW-10&until=NOW-20", "since=NOW-10&until=NOW-10",
                                   "since=NOW-176400", "until=NOW-10", "since=NOW-10&until=FUTURE", "since=NOW-10&until=nan", "since=NOW-10&redact=false",
                                   "since=NOW-10&redact=0", "since=NOW-10&format=full", "since[]=1", "since=NOW-10&until=NOW-5&until=NOW-1", "since=%20%201", "since=1.5.5",
                                   "since=١٢٣"])
def test_a_period_that_cannot_be_used_is_refused_without_work(client, query):
    """What it tests: a time that is not plain seconds, lies in the future, is reversed, repeated, longer than 48 hours or comes with an unknown parameter gets 400 from the log address, never 500; nothing is written, what was sent is not repeated, and the next good request is answered at once."""
    c, _ = client
    key = make_key(c)
    now = int(time.time())
    query = query.replace("FUTURE", str(now + 86400)).replace("NOW-176400", str(now - 176400)).replace("NOW-10", str(now - 10)).replace("NOW-20", str(now - 20))
    query = query.replace("NOW-5", str(now - 5)).replace("NOW-1", str(now - 1)).replace("%s&since=%s", f"{now - 60}&since={now - 30}")
    worked, real = [], monitor.logs
    monitor.logs = lambda *a, **k: worked.append(a)
    stranger = outside(c)
    try:
        res = stranger.get(f"{LOGS}?{query}", headers={"X-Monitor-Key": key})
    finally:
        monitor.logs = real
    assert res.status_code == 400, (query, res.status_code, res.text)
    assert not worked and (not os.path.isdir(monitor.folder()) or not os.listdir(monitor.folder()))
    sent = [part.split("=", 1)[1] for part in query.split("&") if "=" in part and len(part.split("=", 1)[1]) > 3]
    assert not any(value in res.text for value in sent), "the answer does not repeat what was sent"
    assert stranger.get(f"{LOGS}?since={now - 10}", headers={"X-Monitor-Key": key}).status_code == 200, "a refused request did not use up the minute"


def test_the_state_address_takes_since_alone_and_at_most_31_days(client):
    """What it tests: /api/monitor answers without a period (the last 24 hours) and with one up to 31 days back; an older one, a future one, junk and `until` get 400."""
    c, _ = client
    key = make_key(c)
    stranger, now = outside(c), int(time.time())
    plain = read(stranger, STATE, key).json()
    assert abs(plain["time"] - plain["since"] - 86400) < 1 and plain["schema"] == 1
    assert read(stranger, f"{STATE}?since={now - 30 * 86400}", key).json()["since"] == now - 30 * 86400
    for bad in (f"since={now - 32 * 86400}", f"since={now + 3600}", "since=nan", "since=-5", f"since={now - 60}&until={now}", "redact=false", f"since={now - 9}&since={now - 8}"):
        res = read(stranger, f"{STATE}?{bad}", key)
        assert res.status_code == 400, bad


def test_a_hundred_requests_change_nothing_but_the_keys_own_note(client):
    """What it tests: after 100 good and 100 refused requests every table holds the rows it held, apart from the sessions' own times; the note counts the use, and the refused ones were not written one by one."""
    c, _ = client
    key = make_key(c)
    stranger = outside(c)
    before, since = everything(api.db), int(time.time()) - 600
    writes = []
    real = api.db.set_meta
    api.db.set_meta = lambda k, v, **more: (writes.append(k), real(k, v, **more))[1]
    try:
        for n in range(100):
            assert read(stranger, STATE if n % 10 else f"{LOGS}?since={since}", key).status_code == 200
        good = len(writes)
        for n in range(100):
            assert read(stranger, STATE, "vcm_wrong").status_code == 401
        assert len(writes) == good, "a refused request writes nothing: a stranger cannot make the database work"
    finally:
        api.db.set_meta = real
    assert everything(api.db) == before
    note = c.get(CARD).json()
    assert note["used"] == 100 and note["used_24h"] == 100 and note["refused"] == 100 and abs(note["last_used"] - time.time()) < 30
    assert not os.listdir(monitor.folder()), "no file of an answer is left in the temp folder"


def test_the_answers_come_only_so_often_and_a_stranger_cannot_use_them_up(client):
    """What it tests: a second state request within 5 seconds and a second log request within 60 get 429 with the wait; requests with a wrong key in between change neither; each address has its own count."""
    c, _ = client
    key = make_key(c)
    stranger, since = outside(c), f"?since={int(time.time()) - 60}"
    held = {"X-Monitor-Key": key}
    for _ in range(20):
        assert stranger.get(STATE, headers={"X-Monitor-Key": "vcm_wrong"}).status_code == 401
        assert stranger.get(LOGS + since).status_code == 401
    assert stranger.get(STATE, headers=held).status_code == 200
    again = stranger.get(STATE, headers=held)
    assert again.status_code == 429 and 1 <= int(again.headers["retry-after"]) <= 6 and again.json()["code"] == "too_many"
    assert stranger.get(LOGS + since, headers=held).status_code == 200, "the log address has its own count"
    again = stranger.get(LOGS + since, headers=held)
    assert again.status_code == 429 and 50 <= int(again.headers["retry-after"]) <= 61
    monitor.limits._last[STATE] -= 6
    assert stranger.get(STATE, headers=held).status_code == 200, "five seconds later"
    busy = monitor.Limits()
    assert busy.enter(LOGS, now=1000.0) is None and busy.enter(LOGS, now=2000.0) == monitor.LOGS_EVERY, "one log answer is written at a time"
    busy.leave(LOGS)
    assert busy.enter(LOGS, now=2000.0) is None


def test_only_an_admin_reaches_the_cards_routes(client):
    """What it tests: a Viewer and an Operator are refused on reading, making and removing the key (and are allowed their own reading of settings); an unknown caller and a page of another site are refused; the Admin is not."""
    c, _ = client
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    for who in (viewer, operator):
        assert who.get("/api/settings").status_code == 200, "the role may read settings"
        for method in ("GET", "POST", "DELETE"):
            res = who.request(method, CARD)
            assert res.status_code == 403 and res.json()["code"] == "forbidden", method
    assert api.db.meta(monitor.NOTE) is None
    for method in ("GET", "POST", "DELETE"):
        assert outside(c).request(method, CARD).status_code == 401
        assert auth.required_role(method, CARD) == "admin" and auth.required_role(method, CARD + "/x") == "admin"
    assert c.post(CARD, headers={"Origin": "https://elsewhere.example"}).status_code == 403
    assert c.delete(CARD, headers={"Origin": "https://elsewhere.example"}).status_code == 403
    assert api.db.meta(monitor.NOTE) is None
    assert c.post(CARD).status_code == 200 and c.get(CARD).json()["on"] is True and c.delete(CARD).json()["on"] is False


def test_the_key_and_its_hash_are_in_no_log_export_backup_or_answer(client, tmp_path):
    """What it tests: after the key was made, used, refused and replaced, neither key nor either hash is in the log files, the container log lines, the status, the settings, the settings export, both log exports, a full app backup (its database read as bytes) or the card's own reading."""
    c, _ = client
    first = make_key(c)
    key = make_key(c)
    stranger = outside(c)
    assert read(stranger, STATE, key).status_code == 200 and read(stranger, STATE, first).status_code == 401
    assert read(stranger, f"{LOGS}?since={int(time.time()) - 600}", key).status_code == 200
    secrets = [s.encode() for k in (first, key) for s in (k, k[4:], hashlib.sha256(k.encode()).hexdigest())]

    def clean(what: str, data: bytes) -> None:
        for secret in secrets:
            assert secret not in data, f"{what} holds the key or its hash"

    for handler in log.log.handlers:
        handler.flush() if hasattr(handler, "flush") else None
    seen = 0
    for path in log.files():
        with open(path, "rb") as f:
            text = f.read()
        clean("the log", text)
        seen += b"Remote monitoring: key" in text
    assert seen, "the log does say that a key was made"
    for url in ("/api/status", "/api/settings", "/api/export/settings", "/api/system", CARD, "/api/users", "/api/auth/me"):
        res = c.get(url)
        assert res.status_code == 200, url
        clean(url, res.content)
    for redact in ("true", "false"):
        res = c.get(f"/api/export/logs?redact={redact}")
        assert res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(res.content)) as z:
            for name in z.namelist():
                clean(f"the log export ({name})", z.read(name))
    from vc import appbackup
    backup = str(tmp_path / "backup.zip")
    appbackup.make(api.db.path, backup, "manual", list(appbackup.PARTS))
    with zipfile.ZipFile(backup) as z:
        names = z.namelist()
        assert any(name.endswith(".db") for name in names), names
        for name in names:
            clean(f"the app backup ({name})", z.read(name))
    api.db._exec("PRAGMA wal_checkpoint(TRUNCATE)")   # everything written so far is in the one file
    with open(api.db.path, "rb") as f:
        live = f.read()
    for secret in secrets[:3]:
        assert secret not in live, "the replaced key left nothing in the database file"
    assert secrets[5] in live, "the control: the hash of the key in force is what the database holds"


def test_a_reset_of_the_built_in_account_and_a_factory_reset_turn_it_off(client):
    """What it tests: after `reset-admin`, and after a factory reset that keeps the accounts, there is no key and both addresses refuse the old one."""
    c, _ = client
    key = make_key(c)
    stranger = outside(c)
    assert read(stranger, STATE, key).status_code == 200
    api.accounts.reset_admin()
    assert api.db.meta(monitor.NOTE) is None and read(stranger, STATE, key).status_code == 401
    key = make_key(c)
    assert read(stranger, STATE, key).status_code == 200
    assert c.post("/api/factory-reset", json={"confirm": "RESET", "keep_accounts": True, "keep_learned": True}).status_code == 200
    assert api.db.meta(monitor.NOTE) is None and read(stranger, STATE, key).status_code == 401
    assert c.get(CARD).json()["on"] is False


def test_the_gate_decides_the_two_addresses_before_anything_else(client):
    """What it tests: where it is wired. The gate hands the two exact paths to their own check before the session rules, that check reads the key from its header alone, and no other code reads that header."""
    import inspect
    gate, own = inspect.getsource(api.gate), inspect.getsource(api._monitoring)
    assert gate.index("if path in monitor.PATHS") < gate.index('path.startswith("/api/")') < gate.index("accounts.user_for")
    # Since 0.22.0 two more addresses are decided there: the ones that change something, which take POST alone. The two that read take GET alone as before.
    assert "request.headers.get(monitor.HEADER)" in own and "cookies" not in own and 'method != ("POST" if path in monitor.WRITES else "GET")' in own
    source = open(api.__file__, encoding="utf-8").read()
    assert source.count("monitor.HEADER") == 1 and "x-monitor-key" not in source.lower().replace("monitor.header", "")
    assert monitor.PATHS == ("/api/monitor", "/api/monitor/logs") and monitor.HEADER == "x-monitor-key"
    under = sorted(path for _, path in api_routes(api.app) if path.startswith("/api/monitor"))
    assert under == ["/api/monitor", "/api/monitor/logs", "/api/monitor/pause", "/api/monitor/requeue"], "nothing else lives under the monitoring address"
    assert [m for m, path in api_routes(api.app) if path == monitor.PAUSE] == ["POST"] and monitor.PAUSE == "/api/monitor/pause"
    assert [m for m, path in api_routes(api.app) if path == monitor.REQUEUE] == ["POST"] and monitor.WRITES == (monitor.PAUSE, "/api/monitor/requeue")
