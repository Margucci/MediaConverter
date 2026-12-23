"""One database connection used from several threads at once.

What is tested: the web routes, the queue manager and every running job read and write job rows
through the same connection. A row must always come back whole. Before 0.7.0 a read could be
finished after the connection's lock was released, and another thread running the same statement
could empty it: a job then read as having no options, the queue manager's claim of that job
failed, and the job stayed "analyzing" without anything working on it.
"""
import threading
import time

import pytest

from vc import config


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    database = Database()
    ids = []
    for n in range(12):
        path = tmp_path / f"clip {n}.mkv"
        path.write_bytes(b"0" * (100 + n))
        ids.append(database.add_job(str(path), options={"codec": "hevc"}))
    return database, ids


def test_rows_read_by_several_threads_while_others_write_are_always_whole(db):
    database, ids = db
    errors, stop = [], threading.Event()

    def read():
        while not stop.is_set():
            try:
                for job_id in ids[:6]:
                    job = database.get_job(job_id)
                    assert job["options"] == {"codec": "hevc"} and isinstance(job["detail"], dict) and job["path"]
                assert len(database.list_jobs()) == len(ids)
                assert database.settings()["vmaf_target"] == 96.0
            except Exception as exc:  # collected, so the test reports what broke instead of a silent thread
                errors.append(repr(exc)[:200])

    def write(own: list[int]):
        n = 0
        while not stop.is_set():
            try:
                n += 1
                job_id = own[n % len(own)]
                database.update_job(job_id, progress=(n % 100) / 100, message=f"step {n}", detail={"step": n})
                assert database.get_job(job_id)["detail"] == {"step": n}, "a writer reads back what it wrote"
            except Exception as exc:
                errors.append(repr(exc)[:200])

    threads = [threading.Thread(target=read) for _ in range(3)] + [threading.Thread(target=write, args=(ids[k:k + 3],)) for k in (0, 3)]
    for thread in threads:
        thread.start()
    time.sleep(3)
    stop.set()
    for thread in threads:
        thread.join()
    assert errors == [], f"{len(errors)} broken reads, for example {sorted(set(errors))[:3]}"


def test_claiming_the_next_job_works_while_the_page_keeps_reading(db):
    database, ids = db
    errors, stop = [], threading.Event()

    def poll():
        while not stop.is_set():
            try:
                for job_id in ids:
                    database.get_job(job_id)
            except Exception as exc:
                errors.append(repr(exc)[:200])

    readers = [threading.Thread(target=poll) for _ in range(3)]
    for thread in readers:
        thread.start()
    claimed = []
    try:
        for _ in range(60):   # claim every job, put it back, claim again
            job = database.claim_next()
            if job is None:
                database.requeue_interrupted()
                continue
            claimed.append(job["id"])
            assert job["status"] == "analyzing" and job["options"] == {"codec": "hevc"}
    finally:
        stop.set()
        for thread in readers:
            thread.join()
    assert errors == [] and len(claimed) >= 48


def test_a_result_reads_like_a_cursor(db):
    database, ids = db
    result = database._exec("SELECT id FROM jobs ORDER BY id")
    assert result.fetchone()["id"] == ids[0] and [row["id"] for row in result] == ids[1:] and result.fetchone() is None
    assert database._exec("UPDATE jobs SET message='x' WHERE id IN (?, ?)", (ids[0], ids[1])).rowcount == 2
    assert database._exec("SELECT id FROM jobs WHERE id=-1").fetchone() is None
