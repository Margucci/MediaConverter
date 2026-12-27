"""Start runs one waiting file while the queue is paused, and leaves the rest of the line where it is.

What is tested: the request was "when the queue is paused, beside the cancel button on what is in the rundown
there should also be an option to unpause an individual file". A started file is the only one the paused
queue takes; several started files take turns; the mark is gone when the file is queued again; viewers may
not start files; health checks can be started like conversions. No encoder runs: the manager's own loop is
watched taking jobs.
"""
import time

from vc import api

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


def taken(monkeypatch):
    """The ids the manager's loop hands to a worker, in order; each is finished at once so the next can follow."""
    started = []

    def run(job, settings, cancel):
        started.append(job["id"])
        api.db.update_job(job["id"], status="done", progress=1, finished=time.time())
        with api.manager._lock:
            api.manager._running.pop(job["id"], None)
    monkeypatch.setattr(api.manager, "_run_job", run)
    return started


def wait_for(found, seconds=5.0):
    until = time.time() + seconds
    while time.time() < until and not found():
        time.sleep(0.05)
    return found()


def test_only_the_started_file_runs_while_paused(client, monkeypatch):
    """What it tests: with four files waiting and the queue paused, pressing Start on the third runs that one and no other."""
    c, media = client
    ids = films(c, media)
    started = taken(monkeypatch)
    time.sleep(1.5)
    assert started == [], "a paused queue takes nothing"
    assert c.post(f"/api/jobs/{ids[2]}/start").status_code == 200
    assert wait_for(lambda: started == [ids[2]])
    time.sleep(1.5)
    assert started == [ids[2]] and [j["id"] for j in waiting(c)["items"]] == [ids[0], ids[1], ids[3]]


def test_started_files_take_turns_and_the_rest_follows_when_the_queue_runs(client, monkeypatch):
    """What it tests: two started files both run while paused; once the queue is resumed the others run in their own order."""
    c, media = client
    ids = films(c, media)
    started = taken(monkeypatch)
    for job_id in (ids[3], ids[1]):
        assert c.post(f"/api/jobs/{job_id}/start").status_code == 200
    assert wait_for(lambda: len(started) == 2) and sorted(started) == sorted([ids[1], ids[3]])
    assert c.put("/api/settings", json={"paused": False}).status_code == 200
    assert wait_for(lambda: len(started) == 4) and started[2:] == [ids[0], ids[2]]


def test_start_is_refused_for_a_file_that_is_not_waiting_and_for_viewers(client):
    """What it tests: a finished file cannot be started, a viewer gets 403, an operator may start."""
    c, media = client
    ids = films(c, media, 2)
    api.db.update_job(ids[0], status="done")
    assert c.post(f"/api/jobs/{ids[0]}/start").status_code == 409
    assert member(c, "watcher", "viewer").post(f"/api/jobs/{ids[1]}/start").status_code == 403
    assert member(c, "runner", "operator").post(f"/api/jobs/{ids[1]}/start").status_code == 200
    assert api.db.get_job(ids[1])["start_now"] == 1


def test_the_mark_is_gone_when_a_file_is_queued_again(client):
    """What it tests: Retry on a file that had been started puts it back in line without the mark, so a paused queue does not run it."""
    c, media = client
    ids = films(c, media, 1)
    assert c.post(f"/api/jobs/{ids[0]}/start").status_code == 200
    api.db.update_job(ids[0], status="failed", finished=time.time())
    assert c.post(f"/api/jobs/{ids[0]}/retry").status_code == 200
    job = api.db.get_job(ids[0])
    assert job["status"] == "queued" and job["start_now"] == 0 and api.db.claim_next(started_only=True) is None


def test_a_health_check_can_be_started_the_same_way(client, monkeypatch):
    """What it tests: a queued health check behind conversions is the one that runs when Start is pressed on it."""
    c, media = client
    ids = films(c, media, 2)
    other = media / "Night Train" / "Episode 09.mkv"   # a file with no conversion waiting: one file is in line once
    other.write_bytes(b"v" * 90)
    check = api.db.add_job(str(other), root=str(media), kind="check", force=True)
    started = taken(monkeypatch)
    assert c.post(f"/api/jobs/{check}/start").status_code == 200
    assert wait_for(lambda: started == [check])
    assert [j["id"] for j in waiting(c)["items"]] == ids
