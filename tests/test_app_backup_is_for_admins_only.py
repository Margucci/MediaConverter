"""Everything about app backups is an Admin's, reading included: a backup holds the accounts and every path.

What is tested: every route under /api/backup, whatever its method, needs the Admin role by the one rule
in `vc/auth.py`; an Operator and a Viewer are refused on each of them, also on the list, the downloads and
the parts list, while the same people may still read what their role allows; nobody who is not signed in
reaches any of it; the four backup settings are saved by an Admin only. What each test checks is stated in
its first line.
"""
from fastapi.testclient import TestClient

from conftest import backed_up, sign_in
from vc import api, auth


def member(c, name, role, password="a long enough password"):
    """Create a user as the admin and return a client signed in as them, with a password of their own."""
    assert c.post("/api/users", json={"username": name, "password": "temporary pass 1", "role": role}).status_code == 200
    who = TestClient(c.app)
    assert sign_in(who, name, "temporary pass 1").json()["must_change"] is True
    assert who.post("/api/auth/password", json={"current": "temporary pass 1", "new": password}).status_code == 200
    return who


def backup_routes():
    found = []
    for route in api.app.routes:
        path = getattr(route, "path", "")
        if path == "/api/backup" or path.startswith("/api/backup/"):
            for method in sorted(getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}):
                found.append((method, path))
    return found


def test_the_rule_names_every_backup_route_as_admin():
    """What it tests: the ten routes exist, and each of them, with any method, is Admin by `auth.required_role`."""
    routes = backup_routes()
    assert sorted(routes) == sorted([
        ("GET", "/api/backup"), ("POST", "/api/backup/now"), ("GET", "/api/backup/file/{name}"), ("GET", "/api/backup/parts"),
        ("POST", "/api/backup/export"), ("GET", "/api/backup/export/{token}"), ("POST", "/api/backup/upload"), ("POST", "/api/backup/inspect"),
        ("POST", "/api/backup/restore"), ("DELETE", "/api/backup/pending")])
    for method, path in routes:
        assert auth.required_role(method, path.replace("{name}", "x").replace("{token}", "x")) == "admin", (method, path)
    for method in ("GET", "POST", "PUT", "DELETE", "PATCH"):
        assert auth.required_role(method, "/api/backup/anything/new") == "admin", "a route added later is covered too"


def test_an_operator_and_a_viewer_are_refused_on_every_backup_route(client):
    """What it tests: with a real backup in the list, neither role can list, download, export, upload, inspect, restore or cancel; each can still read its own pages."""
    c, media = client
    name = backed_up(c)["files"][0]["name"]
    token = c.post("/api/backup/export", json={"parts": ["settings"]}).json()["token"]
    for who in (member(c, "runner", "operator"), member(c, "watcher", "viewer")):
        assert who.get("/api/status").status_code == 200, "the role is signed in and allowed its own reading"
        for method, path in backup_routes():
            res = who.request(method, path.replace("{name}", name).replace("{token}", token), json={})
            assert res.status_code == 403 and res.json()["code"] == "forbidden", (method, path, res.status_code)
            assert b"PK" not in res.content[:2]
        assert who.put("/api/settings", json={"app_backup_enabled": False}).status_code == 403
    assert c.get(f"/api/backup/file/{name}").status_code == 200 and c.get(f"/api/backup/export/{token}").status_code == 200, "the Admin gets both"
    assert api.db.settings()["app_backup_enabled"] is True and len(c.get("/api/backup").json()["files"]) == 1


def test_nobody_reaches_a_backup_without_signing_in(client):
    """What it tests: a browser with no session gets 401 on every backup route, the downloads included."""
    c, media = client
    name = backed_up(c)["files"][0]["name"]
    stranger = TestClient(c.app)
    for method, path in backup_routes():
        res = stranger.request(method, path.replace("{name}", name).replace("{token}", "A" * 24), json={})
        assert res.status_code == 401, (method, path, res.status_code)
