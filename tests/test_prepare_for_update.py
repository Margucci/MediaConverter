"""Prepare for update: no new file starts, the files in work finish, and a restart ends it.

What is tested: the accepted design. "Finishes the files being worked on now and starts no new ones. When it's
safe to update, you'll see a message here with the install steps. Nothing is installed automatically, and you
can cancel at any time." The queue resumes by itself after the update unless it had been paused before. The
state is the app's own, beside the queue's pause; only Admins turn it on or off.
"""
import time

from vc import api, update

def member(c, name, role, password="a long enough password"):
    """Another signed-in person with the given role, in a client of their own."""
    from fastapi.testclient import TestClient
    from vc import api
    assert c.post("/api/users", json={"username": name, "password": "temporary pass 1", "role": role}).status_code == 200
    other = TestClient(api.app)
    assert other.post("/api/auth/login", json={"username": name, "password": "temporary pass 1"}).status_code == 200
    assert other.post("/api/auth/password", json={"current": "temporary pass 1", "new": password}).status_code == 200
    return other


def films(c, media, count=4):
    """`count` made-up files queued in order; returns their job ids."""
    from vc import api
    paths = []
    for n in range(1, count + 1):
        film = media / "Night Train" / f"Episode {n:02d}.mkv"
        film.write_bytes(b"v" * (100 + n))
        paths.append(str(film))
    assert c.post("/api/jobs", json={"paths": paths}).json()["added"] == count
    return [j["id"] for j in api.db.list_jobs(["queued"])]


def waiting(c):
    return c.get("/api/jobs?view=waiting&paged=true").json()


def test_nothing_new_starts_while_preparing_and_cancel_lets_the_queue_go_on(client, monkeypatch):
    """What it tests: with the queue running and files waiting, none is taken while an update is prepared; after Cancel they run."""
    c, media = client
    ids = films(c, media, 2)
    started = []
    monkeypatch.setattr(api.manager, "_run_job", lambda job, settings, cancel: started.append(job["id"]))
    assert c.post("/api/update/prepare").status_code == 200
    assert c.put("/api/settings", json={"paused": False}).status_code == 200
    time.sleep(2.5)
    assert started == [] and api.db.settings()["paused"] is False, "the owner's own pause setting is not touched"
    assert c.post("/api/update/cancel").status_code == 200
    until = time.time() + 5
    while time.time() < until and not started:
        time.sleep(0.05)
    assert started[:1] == [ids[0]]


def test_the_pages_are_told_how_many_files_are_in_work_and_when_it_is_safe(client, monkeypatch):
    """What it tests: the status says who turned it on, counts the files in work, and says ready once there are none."""
    c, _ = client
    assert c.get("/api/status").json()["update"]["preparing"] is None
    c.post("/api/update/prepare")
    monkeypatch.setattr(api.manager, "running_ids", lambda: [3, 4])
    state = c.get("/api/status").json()["update"]["preparing"]
    assert (state["by"], state["in_work"], state["ready"]) == ("keeper", 2, False)
    monkeypatch.setattr(api.manager, "running_ids", lambda: [])
    state = c.get("/api/status").json()["update"]
    assert state["preparing"]["ready"] is True and state["image"].startswith("ghcr.io/")


def test_start_is_refused_while_preparing(client):
    """What it tests: Start on a waiting file answers 409 with the reason while an update is prepared."""
    c, media = client
    ids = films(c, media, 1)
    c.post("/api/update/prepare")
    refused = c.post(f"/api/jobs/{ids[0]}/start")
    assert refused.status_code == 409 and "Prepare for update" in refused.json()["detail"]


def test_only_admins_prepare_and_cancel(client):
    """What it tests: an operator and a viewer get 403 for both routes."""
    c, _ = client
    for name, role in (("runner", "operator"), ("watcher", "viewer")):
        other = member(c, name, role)
        assert other.post("/api/update/prepare").status_code == 403 and other.post("/api/update/cancel").status_code == 403


def test_a_restart_ends_it_and_keeps_the_owners_own_pause(client):
    """What it tests: at the next start the state is gone; a queue that was paused stays paused, one that was running runs."""
    c, _ = client
    c.post("/api/update/prepare")
    assert update.ended_by_start(api.db) is True and update.preparing(api.db) is None
    assert api.db.settings()["paused"] is True, "the fixture's pause is the owner's own and stays"
    assert update.ended_by_start(api.db) is False
