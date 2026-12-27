"""A waiting file can be moved to the top or the bottom of the queue, and the worker takes files in the order shown.

What is tested: the request was "also add options to move to the top or bottom of the queue". The list and the
worker read one order, a moved file keeps its place when the queue order is "biggest expected saving first",
the latest move wins, the answer names the first and last file of the whole line, viewers may not move files,
and a file that is no longer waiting cannot be moved.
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


def order(c):
    return [j["id"] for j in waiting(c)["items"]]


def claimed(queue_order="added"):
    """The order the worker would take the waiting files in."""
    found = []
    while (job := api.db.claim_next(queue_order)):
        found.append(job["id"])
        api.db.update_job(job["id"], status="done", finished=time.time())
    return found


def test_top_and_bottom_and_the_worker_agree(client):
    """What it tests: moving the fourth file to the top and the first to the bottom gives 4, 2, 3, 1 in the list and for the worker."""
    c, media = client
    a, b, d, e = films(c, media)
    assert c.post(f"/api/jobs/{e}/move", json={"to": "top"}).status_code == 200
    assert c.post(f"/api/jobs/{a}/move", json={"to": "bottom"}).status_code == 200
    assert order(c) == [e, b, d, a]
    assert claimed() == [e, b, d, a]


def test_the_latest_move_wins(client):
    """What it tests: two files moved to the top one after the other: the later one is first; the same at the bottom, the later one is last."""
    c, media = client
    a, b, d, e = films(c, media)
    for job_id in (d, e):
        c.post(f"/api/jobs/{job_id}/move", json={"to": "top"})
    for job_id in (b, a):
        c.post(f"/api/jobs/{job_id}/move", json={"to": "bottom"})
    assert order(c) == [e, d, b, a]


def test_a_moved_file_keeps_its_place_under_the_savings_order(client):
    """What it tests: with "biggest expected saving first", a file moved to the top stays ahead of files with larger estimates, in the list and for the worker."""
    c, media = client
    a, b, d, e = films(c, media)
    assert c.put("/api/settings", json={"queue_order": "savings"}).status_code == 200
    api.db.set_estimates({a: 100, b: 400, d: 300, e: 200})
    assert order(c) == [b, d, e, a]
    c.post(f"/api/jobs/{a}/move", json={"to": "top"})
    c.post(f"/api/jobs/{b}/move", json={"to": "bottom"})
    assert order(c) == [a, d, e, b]
    assert claimed("savings") == [a, d, e, b]


def test_the_answer_names_the_ends_of_the_whole_line(client):
    """What it tests: on the second page of a long line, "first" and "last" are still the first and last file of the whole queue."""
    c, media = client
    ids = films(c, media, 6)
    c.post(f"/api/jobs/{ids[4]}/move", json={"to": "top"})
    page = c.get("/api/jobs?view=waiting&paged=true&limit=2&offset=2").json()
    assert (page["first"], page["last"], page["total"]) == (ids[4], ids[5], 6) and len(page["items"]) == 2


def test_the_waiting_view_leaves_out_files_in_work(client):
    """What it tests: a file that has started is not in the waiting list and not in its total; the queue view still holds it."""
    c, media = client
    ids = films(c, media, 3)
    api.db.update_job(ids[0], status="encoding")
    found = waiting(c)
    assert [j["id"] for j in found["items"]] == ids[1:] and found["total"] == 2
    assert c.get("/api/jobs?view=queue&paged=true").json()["total"] == 3


def test_roles_and_refusals(client):
    """What it tests: a viewer cannot move a file, an operator can, another word than top or bottom is refused, and so is a file that is not waiting."""
    c, media = client
    ids = films(c, media, 2)
    assert member(c, "watcher", "viewer").post(f"/api/jobs/{ids[0]}/move", json={"to": "bottom"}).status_code == 403
    assert member(c, "runner", "operator").post(f"/api/jobs/{ids[0]}/move", json={"to": "bottom"}).status_code == 200
    assert c.post(f"/api/jobs/{ids[0]}/move", json={"to": "middle"}).status_code == 400
    api.db.update_job(ids[1], status="done")
    assert c.post(f"/api/jobs/{ids[1]}/move", json={"to": "top"}).status_code == 409


def test_a_database_of_an_earlier_version_gains_the_columns(tmp_path, monkeypatch):
    """What it tests: a jobs table without the two new columns is brought up to date at the start, and its rows read as not moved and not started."""
    import sqlite3

    from vc import config
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "old"))
    first = Database()
    job_id = first.add_job(str(tmp_path / "Night Train.mkv"), force=True) if (tmp_path / "Night Train.mkv").write_bytes(b"v") else None
    first._conn.close()
    path = next((tmp_path / "old").glob("*.db"))
    raw = sqlite3.connect(path)
    raw.execute("ALTER TABLE jobs DROP COLUMN place")
    raw.execute("ALTER TABLE jobs DROP COLUMN start_now")
    raw.commit()
    raw.close()
    again = Database()
    job = again.get_job(job_id)
    assert job["place"] is None and job["start_now"] == 0 and again.move_job(job_id, "top")
