"""Sign-in, sessions, roles, user management and the two admin resets."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN_NAME, ADMIN_PASSWORD, sign_in
from vc import auth, config, monitor


def other(c):
    """A second browser: same application, its own cookies."""
    return TestClient(c.app)


def member(c, name, role, password="a long enough password"):
    """Create a user as the admin and return a client signed in as them, first password already replaced."""
    assert c.post("/api/users", json={"username": name, "password": "temporary pass 1", "role": role}).status_code == 200
    who = other(c)
    assert sign_in(who, name, "temporary pass 1").json()["must_change"] is True
    assert who.post("/api/auth/password", json={"current": "temporary pass 1", "new": password}).status_code == 200
    return who


def api_routes(app):
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/"):
            for method in sorted(getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}):
                yield method, path.replace("{job_id}", "1").replace("{watch_id}", "1").replace("{user_id}", "1")


def test_passwords_are_hashed_and_checked():
    stored = auth.hash_password("correct horse")
    assert stored.startswith("scrypt$") and "correct horse" not in stored
    assert auth.verify_password("correct horse", stored) and not auth.verify_password("correct horsf", stored)
    assert auth.hash_password("correct horse") != stored, "every hash has its own salt"
    for broken in ("", "plain", "scrypt$1$2", "md5$1$1$1$AAAA$AAAA", "scrypt$x$8$1$AAAA$AAAA"):
        assert not auth.verify_password("anything", broken)
    for bad in ("short", auth.DEFAULT_PASSWORD, "x" * 300):
        with pytest.raises(auth.AuthError):
            auth.check_new_password(bad)
    with pytest.raises(auth.AuthError):
        auth.check_new_password("Lighthouse", "lighthouse")


def test_nothing_is_served_without_signing_in(fresh):
    c, _ = fresh
    seen = 0
    for method, path in api_routes(c.app):
        if (method, path) in auth.OPEN:
            continue
        res = c.request(method, path, json={})
        assert res.status_code == 401 and res.json()["code"] == "signed_out", (method, path, res.status_code)
        seen += 1
    assert seen >= 35, "the walk covered the API"
    assert c.get("/api/health").json() == {"ok": True}
    assert c.get("/").status_code == 200, "the page itself loads so it can show the sign-in form"
    for hidden in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(hidden).status_code == 404
    assert c.get("/api/jobs", cookies={auth.COOKIE: "made-up-token"}).status_code == 401


def test_the_default_account_must_choose_a_name_and_password_first(fresh):
    """What it tests: the built-in account is a stand-in. Nothing works until it has a user name and a password of its own."""
    c, _ = fresh
    res = sign_in(c, password=auth.DEFAULT_PASSWORD)
    assert res.status_code == 200 and res.json() == {**res.json(), "username": "username", "role": "admin", "must_change": True, "needs_username": True}
    cookie = res.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    # Until the step is done only the account's own routes answer.
    for method, path in api_routes(c.app):
        if (method, path) in auth.OPEN | auth.OWN:
            continue
        res = c.request(method, path, json={})
        if path in monitor.PATHS or path in monitor.WRITES:
            # The monitoring addresses (0.21.0, and the two that change something since 0.22.0) answer to their key alone: a session, this one too, gets the plain 401.
            assert res.status_code == 401 and res.json()["code"] == "signed_out", (method, path)
            continue
        assert res.status_code == 403 and res.json()["code"] == "password_change_required", (method, path)
    assert c.get("/api/auth/me").json()["must_change"] is True
    change = lambda current, new, name=ADMIN_NAME: c.post("/api/auth/password", json={"current": current, "new": new, "username": name})
    assert change("wrong", ADMIN_PASSWORD).status_code == 403
    assert change(auth.DEFAULT_PASSWORD, "short").status_code == 400
    assert change(auth.DEFAULT_PASSWORD, auth.DEFAULT_PASSWORD).status_code == 400
    # A name is required, and it cannot stay "username" in any spelling.
    missing = c.post("/api/auth/password", json={"current": auth.DEFAULT_PASSWORD, "new": ADMIN_PASSWORD})
    assert missing.status_code == 400 and missing.json()["code"] == "username_required"
    for name in ("username", "Username", " USERNAME ", "two words", ""):
        assert change(auth.DEFAULT_PASSWORD, ADMIN_PASSWORD, name).status_code == 400, name
    assert change(auth.DEFAULT_PASSWORD, ADMIN_NAME).status_code == 400, "the password must not be the new user name"
    assert c.get("/api/jobs").status_code == 403, "none of the refused attempts let anything through"
    done = change(auth.DEFAULT_PASSWORD, ADMIN_PASSWORD)
    assert done.status_code == 200 and done.json()["user"]["username"] == ADMIN_NAME
    me = c.get("/api/auth/me").json()
    assert (me["username"], me["role"], me["must_change"], me["needs_username"]) == (ADMIN_NAME, "admin", False, False)
    assert c.get("/api/jobs").status_code == 200, "the same session carries on under the new name"
    assert [u["username"] for u in c.get("/api/users").json()["users"]] == [ADMIN_NAME], "the stand-in was renamed, not copied"
    assert sign_in(other(c), auth.DEFAULT_USER, auth.DEFAULT_PASSWORD).status_code == 401, "the default name and password no longer work"
    assert sign_in(other(c), auth.DEFAULT_USER, ADMIN_PASSWORD).status_code == 401
    assert sign_in(other(c)).status_code == 200


def test_the_database_holds_no_password_and_no_usable_token(client):
    c, _ = client
    token = c.cookies.get(auth.COOKIE)
    assert token
    raw = sqlite3.connect(f"{config.DATA_DIR}/mediaconverter.db")
    dump = json.dumps([list(r) for t in ("users", "sessions", "settings") for r in raw.execute(f"SELECT * FROM {t}")])
    assert ADMIN_PASSWORD not in dump and token not in dump and "scrypt$" in dump
    # Exports carry settings and logs, never accounts.
    for path in ("/api/export/settings", "/api/tests/export"):
        assert "scrypt$" not in c.get(path).text and token not in c.get(path).text


def test_repeated_failed_sign_ins_are_slowed(fresh):
    c, _ = fresh
    for _ in range(auth.Throttle.FREE):
        res = sign_in(c, auth.DEFAULT_USER, "guess")
        assert res.status_code == 401 and res.json()["detail"] == "Wrong user name or password."
    blocked = sign_in(c, password=auth.DEFAULT_PASSWORD)
    assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) >= 1, "even the right password waits now"
    # An unknown name gets the same answer as a wrong password, and is slowed the same way.
    assert sign_in(c, "nobody", "guess").json()["detail"] == "Wrong user name or password."


def test_the_wait_grows_and_is_counted_per_address_and_name():
    t = auth.Throttle()
    for _ in range(t.FREE - 1):
        t.failed("10.0.0.5", "Reader", now=1000.0)
    assert t.wait("10.0.0.5", "reader", now=1000.0) == 0
    t.failed("10.0.0.5", "reader", now=1000.0)
    assert t.wait("10.0.0.5", "READER", now=1000.0) == t.FIRST_WAIT, "names are compared without case"
    assert t.wait("10.0.0.9", "reader", now=1000.0) == 0, "another machine is not locked out by this one's guesses"
    t.failed("10.0.0.5", "reader", now=1000.0)
    assert t.wait("10.0.0.5", "reader", now=1000.0) == 2 * t.FIRST_WAIT
    for _ in range(20):
        t.failed("10.0.0.5", "reader", now=1000.0)
    assert t.wait("10.0.0.5", "reader", now=1000.0) == t.LIMIT, "the wait is capped"
    assert t.wait("10.0.0.5", "someone-else", now=1000.0) > 0, "many failures from one machine slow every name from it"
    t.succeeded("10.0.0.9", "reader")
    assert t.wait("10.0.0.5", "reader", now=1000.0 + t.LIMIT + 1) == 0, "and it ends"


def test_roles_limit_what_each_user_can_do(client):
    c, media = client
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    folder = {"paths": [str(media / "Night Train")]}

    # Viewer: reads everything except the user list, changes nothing.
    for path in ("/api/status", "/api/jobs", "/api/settings", "/api/statistics", "/api/about", "/api/watch", "/api/tests", "/api/export/settings"):
        assert viewer.get(path).status_code == 200, path
    assert viewer.get("/api/users").status_code == 403
    for method, path in api_routes(c.app):
        if method == "GET" or (method, path) in auth.OPEN | auth.OWN:
            continue
        res = viewer.request(method, path, json={})
        if path in monitor.WRITES:
            # The two addresses that change something for the monitoring key (0.22.0) know no session: a Viewer gets the plain 401 there.
            assert res.status_code == 401 and res.json()["code"] == "signed_out", (method, path, res.status_code)
            continue
        assert res.status_code == 403 and res.json()["code"] == "forbidden", (method, path, res.status_code)
    # The side-by-side player starts video work, so a viewer is refused on its reading routes as well.
    for route in ("start", "stream", "still"):
        res = viewer.get(f"/api/compare/1/{route}")
        assert res.status_code == 403 and res.json()["code"] == "forbidden", route

    # Operator: queues and runs work.
    assert operator.post("/api/jobs", json=folder).status_code == 200
    assert operator.post("/api/checks", json=folder).status_code == 200
    assert operator.post("/api/jobs/clear?which=queued").status_code == 200
    assert operator.put("/api/settings", json={"paused": False}).status_code == 200, "pausing and resuming is running work"
    for what in ("pause", "resume"):   # one file's own pause: allowed, and refused only because that file is not running
        assert operator.post(f"/api/jobs/1/{what}").status_code == 409, what
    # ...but not settings, watch folders, records, logs or users.
    assert operator.put("/api/settings", json={"vmaf_target": 80}).status_code == 403
    assert operator.put("/api/settings", json={"paused": True, "vmaf_target": 80}).status_code == 403
    assert c.get("/api/settings").json()["vmaf_target"] == config.DEFAULTS["vmaf_target"]
    for method, path, body in (("POST", "/api/watch", {"path": str(media / "Night Train")}), ("DELETE", "/api/watch/1", None),
                               ("POST", "/api/ledger/clear", None), ("POST", "/api/statistics/reset", None),
                               ("GET", "/api/users", None), ("POST", "/api/users", {"username": "x", "password": "long enough 1", "role": "admin"}),
                               ("PUT", "/api/users/1", {"role": "viewer"}), ("DELETE", "/api/users/1", None)):
        assert operator.request(method, path, json=body).status_code == 403, (method, path)

    # Admin: all of it.
    assert c.put("/api/settings", json={"vmaf_target": 95}).status_code == 200
    assert c.post("/api/watch", json={"path": str(media / "Night Train")}).status_code == 200
    assert len(c.get("/api/users").json()["users"]) == 3


def test_every_changing_route_has_a_role_rule():
    """A new route is admin-only or operator-level by its path; this pins the ones that must be admin-only."""
    for method, path in (("PUT", "/api/users/3"), ("POST", "/api/users"), ("DELETE", "/api/watch/2"), ("POST", "/api/ledger/clear"),
                         ("POST", "/api/statistics/reset"), ("POST", "/api/logs/purge"), ("POST", "/api/import/settings"),
                         ("GET", "/api/users"), ("GET", "/api/backup"), ("POST", "/api/backup/restore"), ("GET", "/api/backup/file/x")):
        assert auth.required_role(method, path) == "admin", (method, path)
    assert auth.required_role("POST", "/api/watch/2/scan") == "operator"
    assert auth.required_role("POST", "/api/jobs") == "operator" and auth.required_role("GET", "/api/jobs") == "viewer"
    assert auth.required_role("POST", "/api/jobs/7/pause") == "operator" and auth.required_role("POST", "/api/jobs/7/resume") == "operator"
    assert auth.required_role("PUT", "/api/settings") == "admin"
    for method, route in (("POST", "open"), ("GET", "start"), ("GET", "stream"), ("GET", "still")):
        assert auth.required_role(method, f"/api/compare/7/{route}") == "operator", "the player is not for viewers, also where it only reads"


def test_user_management_keeps_an_admin_and_ends_sessions(client):
    c, _ = client
    me = c.get("/api/auth/me").json()
    # The only admin cannot be removed or demoted.
    assert c.delete(f"/api/users/{me['id']}").status_code == 409
    assert c.put(f"/api/users/{me['id']}", json={"role": "viewer"}).status_code == 409
    assert c.post("/api/users", json={"username": ADMIN_NAME.upper(), "password": "long enough 1", "role": "viewer"}).status_code == 409, "names are unique without case"
    assert c.post("/api/users", json={"username": "Username", "password": "long enough 1", "role": "viewer"}).status_code == 400, "the built-in name is reserved"
    assert c.post("/api/users", json={"username": "helper", "password": "short", "role": "viewer"}).status_code == 400
    assert c.post("/api/users", json={"username": "helper", "password": "long enough 1", "role": "owner"}).status_code == 400
    assert c.post("/api/users", json={"username": "two words", "password": "long enough 1", "role": "viewer"}).status_code == 400

    helper = member(c, "helper", "operator")
    kim_id = helper.get("/api/auth/me").json()["id"]
    # A role change takes effect at once: the open session ends.
    assert c.put(f"/api/users/{kim_id}", json={"role": "viewer"}).json()["role"] == "viewer"
    assert helper.get("/api/jobs").status_code == 401
    assert sign_in(helper, "helper", "a long enough password").json()["role"] == "viewer"
    # A password set by the admin signs the user out and must be replaced at next sign-in.
    assert c.put(f"/api/users/{kim_id}", json={"password": "set by the admin 1"}).json()["must_change"] is True
    assert helper.get("/api/jobs").status_code == 401 and sign_in(helper, "helper", "a long enough password").status_code == 401
    assert sign_in(helper, "helper", "set by the admin 1").json()["must_change"] is True
    assert helper.get("/api/jobs").json()["code"] == "password_change_required"
    # Deleting a user ends their session; the name can then be used again.
    assert c.delete(f"/api/users/{kim_id}").status_code == 200
    assert helper.get("/api/auth/me").status_code == 401 and sign_in(helper, "helper", "set by the admin 1").status_code == 401
    # With a second admin, the first can be demoted.
    second = member(c, "second", "admin")
    assert second.put(f"/api/users/{me['id']}", json={"role": "operator"}).status_code == 200
    assert c.get("/api/users").status_code == 401, "the demoted admin's session ended with the role change"


def test_changing_a_password_ends_the_other_sessions(client):
    c, _ = client
    elsewhere = other(c)
    assert sign_in(elsewhere).status_code == 200 and elsewhere.get("/api/jobs").status_code == 200
    assert c.post("/api/auth/password", json={"current": ADMIN_PASSWORD, "new": "another long password"}).status_code == 200
    assert c.get("/api/jobs").status_code == 200, "the session that made the change stays signed in"
    assert elsewhere.get("/api/jobs").status_code == 401
    # Signing out ends the session on the server, not only in the browser.
    token = c.cookies.get(auth.COOKIE)
    assert c.post("/api/auth/logout").status_code == 200
    assert other(c).get("/api/jobs", cookies={auth.COOKIE: token}).status_code == 401


def test_requests_from_another_site_are_refused(client):
    c, _ = client
    assert c.put("/api/settings", json={"paused": True}, headers={"Origin": "http://testserver"}).status_code == 200
    res = c.put("/api/settings", json={"paused": False}, headers={"Origin": "http://evil.example"})
    assert res.status_code == 403 and c.get("/api/settings").json()["paused"] is True
    assert c.post("/api/auth/login", json={"username": "a", "password": "b"}, headers={"Origin": "http://evil.example"}).status_code == 403


def test_the_admin_reset_command(client, capsys):
    c, _ = client
    assert auth.main(["reset-admin"]) == 0 and "password" in capsys.readouterr().out
    assert sign_in(c).status_code == 200, "a reset adds the built-in account; it takes nothing away from the others"
    assert sign_in(c, password=auth.DEFAULT_PASSWORD).json()["must_change"] is True
    assert auth.main(["list"]) == 0 and "username\tadmin\tmust change password" in capsys.readouterr().out
    assert auth.main(["something-else"]) == 2


def test_the_reset_variable_acts_once_per_value(client):
    c, _ = client
    from vc import api
    accounts = api.accounts
    assert accounts.apply_reset_request("") is False and accounts.apply_reset_request(None) is False
    assert accounts.apply_reset_request("2026-12-21") is True
    assert sign_in(c, password=auth.DEFAULT_PASSWORD).json()["must_change"] is True
    taken = c.post("/api/auth/password", json={"current": auth.DEFAULT_PASSWORD, "new": "a password after the reset", "username": ADMIN_NAME})
    assert taken.status_code == 200 and taken.json()["user"]["username"] == ADMIN_NAME
    default = lambda: sign_in(other(c), password=auth.DEFAULT_PASSWORD).status_code
    # The same value on the next start does nothing, so the line can stay in the compose file.
    assert accounts.apply_reset_request("2026-12-21") is False and default() == 401
    assert accounts.apply_reset_request("2026-12-22") is True and default() == 200


def test_a_reset_restores_the_default_account_even_when_it_was_removed_or_demoted(client):
    c, _ = client
    from vc import api
    boss = member(c, "boss", "admin")
    me = c.get("/api/auth/me").json()
    assert boss.delete(f"/api/users/{me['id']}").status_code == 200
    api.accounts.reset_admin()
    users = {u["username"]: u for u in boss.get("/api/users").json()["users"]}
    assert users["username"]["role"] == "admin" and users["username"]["must_change"] and users["boss"]["role"] == "admin"


def test_a_crafted_host_header_does_not_open_a_route(fresh):
    """What it tests: who gets in is decided by the path the router matches, never by the Host header.

    Older Starlette versions built request.url from the Host header, so "Host: x/api/health?" made a
    request for any route look like the open health probe.
    """
    c, _ = fresh
    for host in ("x/api/health?", "x/api/auth/login?", "x/api/health#", "x/api/health?a=", "x\\@y/api/health?"):
        assert c.get("/api/settings", headers={"host": host}).status_code == 401, host
        assert c.get("/api/users", headers={"host": host}).status_code == 401, host
        assert c.post("/api/users", json={"username": "intruder", "password": "long enough 1", "role": "admin"},
                      headers={"host": host}).status_code in (401, 403), host
    assert c.get("/api/health").status_code == 200
    for path in ("/api/health/../settings", "/api/health%2f..%2fsettings", "/api//settings", "/API/settings", "/api/settings/", "/api/%73ettings"):
        assert c.get(path, follow_redirects=False).status_code in (401, 404, 307), path


def test_an_operator_cannot_rewrite_the_rules_through_job_options(client):
    """What it tests: per-job options are limited to a short list and checked, for every role."""
    from vc import api
    c, media = client
    (media / "Night Train" / "a.mkv").write_bytes(b"0" * 2048)
    assert c.post("/api/users", json={"username": "runner", "password": "temporary pass 2", "role": "operator"}).status_code == 200
    c.post("/api/auth/logout")
    assert sign_in(c, "runner", "temporary pass 2").status_code == 200
    assert c.post("/api/auth/password", json={"current": "temporary pass 2", "new": "operator pass 3"}).status_code == 200
    res = c.post("/api/jobs", json={"paths": [str(media)], "options": {
        "codec": "av1", "output_mode": "replace", "output_dir": "/etc", "backup_dir": "/tmp", "vmaf_target": 10, "min_savings_pct": -50,
        "nvenc_preset": "p7", "cpu_fallback": True, "skip_same_codec": False, "paused": False}})
    assert res.status_code == 200 and res.json()["added"] == 1
    assert api.db.list_jobs(None, 10, 0)[0]["options"] == {"codec": "av1"}, "only what a job may override is kept"
    assert c.post("/api/jobs", json={"paths": [str(media)], "options": {"codec": "h266"}}).status_code == 400
    assert c.post("/api/jobs", json={"paths": [str(media)], "options": {"search_depth": ["x"]}}).status_code == 400
    assert c.post("/api/tests/plan", json={"count": 5, "options": {"output_dir": "/etc", "codec": "hevc"}}).status_code == 200
    assert c.put("/api/settings", json={"output_mode": "replace"}).status_code == 403
    assert c.put("/api/settings", json={"paused": True, "output_mode": "replace"}).status_code == 403
    assert c.get("/api/export/logs").status_code == 403, "the log bundle is for admins"
    assert c.get("/api/export/settings").status_code == 200


def test_requests_are_bounded_and_answers_carry_security_headers(client):
    """What it tests: oversized or unsized request bodies are refused unread; every answer carries the security headers."""
    from vc import api
    c, _ = client
    big = "x" * (api.MAX_BODY + 1)
    assert c.post("/api/import/settings", content=big, headers={"content-type": "application/json"}).status_code == 413
    assert c.post("/api/auth/login", content=big, headers={"content-type": "application/json"}).status_code == 413
    assert c.post("/api/jobs", content=iter([b'{"paths":', b"[]}"]), headers={"content-type": "application/json"}).status_code == 411
    for path in ("/", "/app.js", "/api/health", "/api/settings", "/api/nothing-here"):
        headers = c.get(path).headers
        assert headers["x-content-type-options"] == "nosniff" and headers["x-frame-options"] == "DENY", path
        assert "frame-ancestors 'none'" in headers["content-security-policy"] and "default-src 'self'" in headers["content-security-policy"], path
    c.post("/api/auth/logout")
    assert c.get("/api/settings").headers["x-frame-options"] == "DENY", "refusals carry them too"


def test_guessing_the_current_password_from_a_session_is_slowed(client):
    """What it tests: the password change form cannot be used to guess the current password quickly."""
    c, _ = client
    for _ in range(auth.Throttle.FREE):
        assert c.post("/api/auth/password", json={"current": "wrong guess", "new": "another pass 9"}).status_code == 403
    slowed = c.post("/api/auth/password", json={"current": ADMIN_PASSWORD, "new": "another pass 9"})
    assert slowed.status_code == 429 and int(slowed.headers["retry-after"]) > 0
    assert c.get("/api/auth/me").status_code == 200, "the session itself keeps working"


def test_watch_folder_values_are_checked(client):
    """What it tests: a watch folder's interval and options are validated like settings."""
    c, media = client
    folder = str(media / "Night Train")
    assert c.post("/api/watch", json={"path": folder, "interval_minutes": 0}).status_code == 400
    assert c.post("/api/watch", json={"path": folder, "interval_minutes": 60, "options": {"codec": "h266"}}).status_code == 400
    made = c.post("/api/watch", json={"path": folder, "interval_minutes": 60, "options": {"codec": "av1", "nonsense": 1}})
    assert made.status_code == 200 and c.get("/api/watch").json()[0]["options"] == {"codec": "av1"}
    watch_id = made.json()["id"]
    assert c.put(f"/api/watch/{watch_id}", json={"interval_minutes": -5}).status_code == 400
    assert c.put(f"/api/watch/{watch_id}", json={"interval_minutes": "5; DROP TABLE watch"}).status_code == 400
    assert c.put(f"/api/watch/{watch_id}", json={"options": {"vmaf_target": 1000}}).status_code == 400
    assert c.put(f"/api/watch/{watch_id}", json={"interval_minutes": 30}).status_code == 200
    assert c.get("/api/watch").json()[0]["interval_minutes"] == 30


def test_links_do_not_lead_outside_the_media_folders(client, tmp_path):
    """What it tests: a link inside the library that points elsewhere is not listed, queued or converted; a broken link does not break browsing."""
    import os
    from vc import scanner
    c, media = client
    outside = tmp_path / "private"
    outside.mkdir()
    (outside / "secret.mkv").write_bytes(b"0" * 2048)
    (media / "Night Train" / "real.mkv").write_bytes(b"0" * 2048)
    os.symlink(outside / "secret.mkv", media / "Night Train" / "link.mkv")
    os.symlink(outside, media / "Night Train" / "linked-folder")
    os.symlink(media / "Night Train" / "gone.mkv", media / "Night Train" / "broken.mkv")
    os.symlink(media / "Night Train" / "real.mkv", media / "Night Train" / "inside-link.mkv")
    listing = c.get("/api/browse", params={"path": str(media / "Night Train")})
    assert listing.status_code == 200
    assert sorted(e["name"] for e in listing.json()["entries"]) == ["inside-link.mkv", "real.mkv"]
    found = sorted(os.path.basename(f) for f in scanner.video_files(str(media)))
    assert found == ["inside-link.mkv", "real.mkv"], found
    for path in (media / "Night Train" / "link.mkv", media / "Night Train" / "linked-folder", outside / "secret.mkv",
                 str(media) + "/../private/secret.mkv", "/etc/passwd", str(media) + "/\x00", "/etc/passwd\x00.mkv", str(media) + "/" + "a" * 5000):
        assert c.post("/api/jobs", json={"paths": [str(path)]}).status_code == 400, path
        assert c.get("/api/browse", params={"path": str(path)}).status_code == 400, path
        assert c.post("/api/analyze", json={"path": str(path)}).status_code == 400, path
        assert c.post("/api/checks", json={"paths": [str(path)]}).status_code == 400, path
        assert c.post("/api/tests/scan", json={"paths": [str(path)]}).status_code == 400, path
        assert c.post("/api/watch", json={"path": str(path)}).status_code == 400, path



def test_odd_input_is_refused_not_crashed_on(client):
    """What it tests: numbers no record could have and passwords that are only the default words get a plain refusal."""
    c, _ = client
    for path in ("/api/jobs/99999999999999999999999", "/api/jobs?limit=99999999999999999999999", "/api/savings?days=99999999999999999999999"):
        assert c.get(path).status_code in (200, 400, 404, 422), path
    assert c.delete("/api/users/99999999999999999999999").status_code in (400, 404)
    assert c.post("/api/jobs/99999999999999999999999/cancel").status_code in (400, 404, 409)
    assert c.post("/api/jobs/99999999999999999999999/pause").status_code in (400, 404, 409)
    assert c.post("/api/jobs/99999999999999999999999/resume").status_code in (400, 404, 409)
    for password in ("password", "PASSWORD", "username", "Username", "newuser1"):
        assert c.post("/api/users", json={"username": "newuser1", "password": password, "role": "viewer"}).status_code == 400, password
    # A user name is matched whole: nothing after a NUL or another control character is ignored.
    c.post("/api/auth/logout")
    for name in (ADMIN_NAME + "\x00", ADMIN_NAME + "\x00x", ADMIN_NAME + "\x01", "\x00" + ADMIN_NAME):
        assert sign_in(c, name, ADMIN_PASSWORD).status_code == 401, repr(name)
    assert sign_in(c, ADMIN_NAME.upper() + " ", ADMIN_PASSWORD).status_code == 200, "case and outer spaces do not matter"

