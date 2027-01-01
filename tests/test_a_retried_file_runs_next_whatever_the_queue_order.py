"""A file somebody pressed Retry on runs next, whatever the queue order is.

What is tested: the owner's wish that a retried file is always the next one taken, regardless of the
queue order setting. A retried file stands ahead of every waiting file in both orders ("in the order
added" and "biggest possible savings first"), in the list the page shows and for the worker alike.
Several retried files run in the order they were pressed. While the queue is paused a retried file
waits at the front and does not start by itself; Start still runs it. A file that was started goes
before it, as before. A file moved to the top afterwards is at the top, and a retried file moved to
the bottom gives up its place. A database of an earlier version gets the new column when it is
opened. The page has no test runner of its own, so its file is read here. Every name is made up.
What each test checks is stated in its first line.
"""
import os
import sqlite3
import time

from vc import api, config
from vc.db import Database

from test_move_to_top_or_bottom_of_queue import claimed, films, member, order

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()


def finish(*ids, status="failed"):
    for job_id in ids:
        api.db.update_job(job_id, status=status, message="what happened", finished=time.time())


def retry(c, job_id):
    res = c.post(f"/api/jobs/{job_id}/retry")
    assert res.status_code == 200, res.text
    time.sleep(0.01)   # two presses are never at the same instant


def test_a_retried_file_is_first_in_the_order_added(client):
    """What it tests: with four files waiting, an older finished file that is retried is first in the list and the first the worker takes, although its number is not the lowest waiting."""
    c, media = client
    a, b, d, e, f = films(c, media, 5)
    finish(d)
    retry(c, d)
    assert order(c) == [d, a, b, e, f] and claimed("added") == [d, a, b, e, f]


def test_a_retried_file_is_first_when_the_biggest_savings_go_first(client):
    """What it tests: under "biggest possible savings first" a retried file with a small figure, and one with none, still stand ahead of the file with the largest figure."""
    c, media = client
    a, b, d, e = films(c, media)
    assert c.put("/api/settings", json={"queue_order": "savings"}).status_code == 200
    api.db.set_estimates({a: 100, b: 9000, d: 50})
    finish(d, e)
    retry(c, d)
    retry(c, e)
    assert api.db.get_job(e)["estimate"] is None, "the second retried file has no figure at all"
    assert order(c) == [d, e, b, a] and claimed("savings") == [d, e, b, a]


def test_several_retried_files_run_in_the_order_they_were_pressed(client):
    """What it tests: three files retried as third, first, second run in that order, in both queue orders, ahead of the rest."""
    c, media = client
    a, b, d, e = films(c, media)
    finish(a, b, d)
    for job_id in (d, a, b):
        retry(c, job_id)
    assert order(c) == [d, a, b, e]
    assert [j["id"] for j in api.db.list_jobs(["queued"], order="savings")] == [d, a, b, e]
    assert claimed() == [d, a, b, e]


def test_a_file_retried_a_second_time_takes_its_place_anew(client):
    """What it tests: a file that was retried, ran and failed again, and is retried once more stands behind a file retried in between, not at its old place."""
    c, media = client
    a, b, d = films(c, media, 3)
    finish(a, b)
    retry(c, a)
    assert api.db.claim_next()["id"] == a
    finish(a)
    retry(c, b)
    retry(c, a)
    assert order(c) == [b, a, d]


def test_a_retried_file_waits_at_the_front_while_the_queue_is_paused(client):
    """What it tests: while paused, the worker's question for a started file finds none after a Retry; the file is first in line, and Start runs it."""
    c, media = client
    a, b, d = films(c, media, 3)
    finish(d)
    assert c.put("/api/settings", json={"paused": True}).status_code == 200
    retry(c, d)
    assert api.db.claim_next(started_only=True) is None and order(c)[0] == d and api.db.get_job(d)["start_now"] == 0
    assert c.post(f"/api/jobs/{d}/start").status_code == 200
    assert api.db.claim_next(started_only=True)["id"] == d


def test_a_started_file_still_goes_before_a_retried_one(client):
    """What it tests: a file Start was pressed on is taken before a retried file, as it was taken before every other file."""
    c, media = client
    a, b, d = films(c, media, 3)
    finish(a)
    retry(c, a)
    assert c.post(f"/api/jobs/{d}/start").status_code == 200
    assert order(c) == [d, a, b] and claimed() == [d, a, b]


def test_the_top_is_the_top_and_the_bottom_gives_the_place_up(client):
    """What it tests: a file moved to the top after two retries stands ahead of them; a retried file moved to the bottom is last; the first and last file the answer names follow."""
    c, media = client
    a, b, d, e, f = films(c, media, 5)
    finish(a, b)
    retry(c, a)
    retry(c, b)
    assert c.post(f"/api/jobs/{f}/move", json={"to": "top"}).status_code == 200
    assert order(c) == [f, a, b, d, e]
    assert c.post(f"/api/jobs/{a}/move", json={"to": "bottom"}).status_code == 200
    assert order(c) == [f, b, d, e, a] and api.db.queue_edges("added") == (f, a) and api.db.queue_edges("savings") == (f, a)
    assert c.post(f"/api/jobs/{b}/move", json={"to": "top"}).status_code == 200, "a retried file can be moved to the top as well"
    assert order(c) == [b, f, d, e, a] and claimed() == [b, f, d, e, a]


def test_a_move_to_the_top_without_retried_files_works_as_before(client):
    """What it tests: with no retried file waiting, the latest move to the top is first and no file gets a Retry's place."""
    c, media = client
    a, b, d = films(c, media, 3)
    for job_id in (b, d):
        assert c.post(f"/api/jobs/{job_id}/move", json={"to": "top"}).status_code == 200
    assert order(c) == [d, b, a] and all(api.db.get_job(j)["front"] is None for j in (a, b, d))


def test_retry_is_still_refused_where_it_was(client):
    """What it tests: a waiting file cannot be retried, a viewer may not retry, and a refused Retry changes no place in line."""
    c, media = client
    a, b = films(c, media, 2)
    assert c.post(f"/api/jobs/{b}/retry").status_code == 409
    finish(b)
    assert member(c, "watcher", "viewer").post(f"/api/jobs/{b}/retry").status_code == 403
    assert api.db.get_job(b)["front"] is None and api.db.get_job(b)["status"] == "failed"


def test_a_database_of_an_earlier_version_gets_the_column(tmp_path, monkeypatch):
    """What it tests: a database without the column is opened, its waiting files keep their order, and a Retry works on it."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "old"))
    first = Database()
    ids = []
    for n in (1, 2):
        film = tmp_path / f"Episode {n:02d}.mkv"
        film.write_bytes(b"v")
        ids.append(first.add_job(str(film), force=True))
    first.update_job(ids[1], status="failed", finished=time.time())
    first._conn.close()
    raw = sqlite3.connect(next((tmp_path / "old").glob("*.db")))
    raw.execute("ALTER TABLE jobs DROP COLUMN front")
    raw.commit()
    raw.close()
    again = Database()
    assert again.get_job(ids[0])["front"] is None
    assert again.retry_job(ids[1], 1, 1.0) and [j["id"] for j in again.list_jobs(["queued"])] == [ids[1], ids[0]]
    assert not again.retry_job(ids[1], 1, 1.0), "it is waiting now: a second press changes nothing"


def test_the_page_says_that_the_file_runs_next():
    """What it tests: both Retry buttons answer "Next in line", and the help of the queue order setting says that a retried file runs next whatever the order."""
    assert PAGE.count('toast("Next in line."); return refresh();') == 1 and '"Next in line."); refresh();' in PAGE and "Back in line" not in PAGE
    assert "A file you press Retry on runs next, whatever the order is." in PAGE
