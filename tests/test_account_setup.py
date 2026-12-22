"""The built-in account's first step, recovery after a reset, the per-name sign-in limit,
the cross-site check and the versioned page.

What each test checks is stated in its first line.
"""
import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN_NAME, ADMIN_PASSWORD, sign_in
from vc import __version__, auth


def other(c):
    return TestClient(c.app)


def reset_and_sign_in(c):
    from vc import api
    api.accounts.reset_admin()
    fresh = other(c)
    assert sign_in(fresh, password=auth.DEFAULT_PASSWORD).json()["needs_username"] is True
    return fresh


def test_after_a_reset_the_name_of_an_existing_account_takes_that_account_back(client):
    """What it tests: a locked-out admin resets, signs in as the built-in account, enters their own name and has their account again."""
    c, _ = client
    c.post("/api/users", json={"username": "helper", "password": "temporary pass 1", "role": "viewer"})
    back = reset_and_sign_in(c)
    taken = back.post("/api/auth/password", json={"current": auth.DEFAULT_PASSWORD, "new": "found my way back in", "username": ADMIN_NAME.upper()})
    assert taken.status_code == 200 and taken.json()["user"]["username"] == ADMIN_NAME and taken.json()["user"]["role"] == "admin"
    assert back.get("/api/users").status_code == 200, "the session that did the step is now that account's"
    names = sorted(u["username"] for u in back.get("/api/users").json()["users"])
    assert names == ["helper", ADMIN_NAME], "the temporary account is gone and no second admin was left behind"
    assert c.get("/api/jobs").status_code == 401, "sessions the account had before the reset are ended"
    assert sign_in(other(c)).status_code == 401, "its old password no longer works"
    assert sign_in(other(c), ADMIN_NAME, "found my way back in").status_code == 200
    assert sign_in(other(c), auth.DEFAULT_USER, auth.DEFAULT_PASSWORD).status_code == 401


def test_after_a_reset_the_name_of_a_lesser_account_makes_it_an_admin(client):
    """What it tests: the reset is the proof of control, so the account named at the step becomes an admin whatever it was."""
    c, _ = client
    c.post("/api/users", json={"username": "helper", "password": "temporary pass 1", "role": "viewer"})
    back = reset_and_sign_in(c)
    taken = back.post("/api/auth/password", json={"current": auth.DEFAULT_PASSWORD, "new": "found my way back in", "username": "helper"})
    assert taken.json()["user"] == {**taken.json()["user"], "username": "helper", "role": "admin", "must_change": False}


def test_after_a_reset_a_new_name_renames_the_temporary_account(client):
    """What it tests: a name nobody has simply becomes the built-in account's name; the other accounts are untouched."""
    c, _ = client
    back = reset_and_sign_in(c)
    assert back.post("/api/auth/password", json={"current": auth.DEFAULT_PASSWORD, "new": "found my way back in", "username": "second-admin"}).status_code == 200
    assert sorted(u["username"] for u in back.get("/api/users").json()["users"]) == sorted([ADMIN_NAME, "second-admin"])
    assert c.get("/api/jobs").status_code == 200 and sign_in(other(c)).status_code == 200, "the existing admin still signs in as before"


def test_an_account_still_called_username_from_an_earlier_version_only_chooses_a_name(client):
    """What it tests: an installation upgraded from 0.5.0, where the admin kept the built-in name with a password of their own."""
    c, _ = client
    from vc import api
    api.accounts.create(auth.DEFAULT_USER, "set back in version five", "admin", must_change=False, default_ok=True)
    old = other(c)
    me = sign_in(old, auth.DEFAULT_USER, "set back in version five").json()
    assert me["must_change"] is False and me["needs_username"] is True
    assert old.get("/api/jobs").json()["code"] == "password_change_required", "nothing works until it has a name"
    assert old.post("/api/auth/password", json={"current": "wrong", "username": "owner"}).status_code == 403
    done = old.post("/api/auth/password", json={"current": "set back in version five", "username": "owner"})
    assert done.status_code == 200 and done.json()["user"]["username"] == "owner"
    assert old.get("/api/jobs").status_code == 200
    assert sign_in(other(c), "owner", "set back in version five").status_code == 200, "the password stayed as it was"


def test_a_demoted_account_called_username_cannot_take_an_admin_over(client):
    """What it tests: only an admin stand-in may take an account over, so a lesser one cannot climb by naming an admin."""
    c, _ = client
    from vc import api
    api.accounts.create(auth.DEFAULT_USER, "set back in version five", "viewer", must_change=False, default_ok=True)
    low = other(c)
    assert sign_in(low, auth.DEFAULT_USER, "set back in version five").status_code == 200
    grab = low.post("/api/auth/password", json={"current": "set back in version five", "new": "a new long password", "username": ADMIN_NAME})
    assert grab.status_code == 409
    assert sign_in(other(c)).status_code == 200, "the admin's password is unchanged"
    renamed = low.post("/api/auth/password", json={"current": "set back in version five", "username": "watcher"})
    assert renamed.status_code == 200 and renamed.json()["user"]["role"] == "viewer", "taking a free name does not raise its role"


def test_an_ordinary_account_cannot_rename_itself_at_the_password_step(client):
    """What it tests: choosing a name there is for the built-in account only."""
    c, _ = client
    res = c.post("/api/auth/password", json={"current": ADMIN_PASSWORD, "new": "another long password", "username": "someone-else"})
    assert res.status_code == 400 and c.get("/api/auth/me").json()["username"] == ADMIN_NAME
    assert sign_in(other(c)).status_code == 200, "and the refused request changed no password"


def test_failed_sign_ins_on_one_name_are_slowed_from_every_address(client, monkeypatch):
    """What it tests: ten wrong passwords in a row for one name make every further attempt wait, wherever it comes from,
    without locking the account, ending its sessions or forgetting the count at a restart."""
    c, _ = client
    from vc import api
    accounts = api.accounts
    for attempt in range(auth.ACCOUNT_FREE):
        with pytest.raises(auth.AuthError) as refused:
            accounts.login(ADMIN_NAME.upper(), "a wrong guess", f"203.0.113.{attempt}")   # a new address every time
        assert refused.value.status == 401
    with pytest.raises(auth.AuthError) as slowed:
        accounts.login(ADMIN_NAME, ADMIN_PASSWORD, "198.51.100.7")
    assert slowed.value.status == 429 and 1 <= int(slowed.value.code) <= auth.Throttle.FIRST_WAIT + 1, "even the right password waits"
    assert c.get("/api/jobs").status_code == 200, "a session that is already signed in is not affected"
    with pytest.raises(auth.AuthError) as again:
        auth.Accounts(api.db).login(ADMIN_NAME, ADMIN_PASSWORD, "198.51.100.8")
    assert again.value.status == 429, "the count is in the database, so a restart does not clear it"
    # A name that matches no account is counted the same way, so the answer does not show which names exist.
    for attempt in range(auth.ACCOUNT_FREE):
        with pytest.raises(auth.AuthError):
            accounts.login("nobody-here", "a wrong guess", f"203.0.113.{100 + attempt}")
    with pytest.raises(auth.AuthError) as unknown:
        accounts.login("nobody-here", "a wrong guess", "198.51.100.9")
    assert unknown.value.status == 429
    # It is a wait, not a lock: once it has passed, the right password signs in and the count starts over.
    real = auth.time.time
    monkeypatch.setattr(auth.time, "time", lambda: real() + auth.Throttle.FIRST_WAIT + 1)
    token, user = accounts.login(ADMIN_NAME, ADMIN_PASSWORD, "198.51.100.7")
    assert token and user["username"] == ADMIN_NAME
    assert api.db._exec("SELECT COUNT(*) AS n FROM signin_failures WHERE username=?", (ADMIN_NAME,)).fetchone()["n"] == 0


def test_the_wait_per_name_doubles_and_the_table_stays_small(client, monkeypatch):
    """What it tests: the wait doubles up to the cap, and trying thousands of names cannot grow the table without limit."""
    c, _ = client
    from vc import api
    accounts = api.accounts
    now = 1_000_000.0
    for _ in range(auth.ACCOUNT_FREE):
        accounts._name_failed("target", now)
    assert accounts._name_wait("target", now) == auth.Throttle.FIRST_WAIT
    accounts._name_failed("target", now)
    assert accounts._name_wait("TARGET", now) == 2 * auth.Throttle.FIRST_WAIT
    for _ in range(20):
        accounts._name_failed("target", now)
    assert accounts._name_wait("target", now) == auth.Throttle.LIMIT
    monkeypatch.setattr(auth, "ACCOUNT_ROWS", 50)
    for i in range(120):
        accounts._name_failed(f"name-{i}", now + i)
    assert api.db._exec("SELECT COUNT(*) AS n FROM signin_failures").fetchone()["n"] <= 50


def test_a_forwarding_header_cannot_vouch_for_another_site(client, monkeypatch):
    """What it tests: the origin of a changing request is held against the Host header only, plus hosts named by the installer."""
    c, _ = client
    from vc import api
    forged = {"Origin": "https://other.example", "X-Forwarded-Host": "other.example"}
    assert c.put("/api/settings", json={"paused": False}, headers=forged).status_code == 403
    assert c.get("/api/settings").json()["paused"] is True
    assert c.put("/api/settings", json={"paused": True}, headers={"Origin": "http://TestServer"}).status_code == 200, "host names compare without case"
    monkeypatch.setattr(api, "PUBLIC_HOSTS", {"media.example.net"})
    assert c.put("/api/settings", json={"paused": False}, headers={"Origin": "https://media.example.net"}).status_code == 200
    assert c.put("/api/settings", json={"paused": True}, headers={"Origin": "https://media.example.net.other.example"}).status_code == 403


def test_the_page_names_its_files_by_version_and_is_rechecked_every_time(fresh):
    """What it tests: after an upgrade the page asks for script and style addresses nothing has cached yet."""
    c, _ = fresh
    for path in ("/", "/index.html"):
        page = c.get(path)
        assert page.status_code == 200 and page.headers["cache-control"] == "no-cache", path
        assert f'src="app.js?v={__version__}"' in page.text and f'href="app.css?v={__version__}"' in page.text
    assert c.get(f"/app.js?v={__version__}").status_code == 200 and c.get(f"/app.css?v={__version__}").status_code == 200
