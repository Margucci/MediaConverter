"""A job that came back into the queue says so on its line: "Retry" after a press, "App retry" when the app queued it again.

What is tested: the owner's wish that a file which was added to the queue as a retry is marked on
its line. A retried file stands first in line whatever the queue order is, and nothing on the page
said why it stood there. Now the job keeps how it came back (`again`): "retry" when someone pressed
Retry, "app" when a pass of the app's own queued the file again after a fix (vc/recheck.py). The
queue's lists carry it, and the page shows a small tag before the file's name in the Rundown, in the
two waiting lists and on the card of a file in work, and no longer once the job has finished. A job
on its first run has no tag. A database of an earlier version gets the new column when it is opened.
The page has no test runner of its own: one of its functions runs here with Node.js on stand-ins,
the rest is read. Every name is made up. What each test checks is stated in its first line.
"""
import inspect
import json
import os
import shutil
import sqlite3
import subprocess
import time

import pytest

from vc import api, config, recheck
from vc.db import Database

from test_move_to_top_or_bottom_of_queue import films

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed to run the page's functions")


def waiting(c):
    return {job["id"]: job for job in c.get("/api/jobs", params={"status": "queued"}).json()}


def test_a_first_run_has_no_mark_and_a_pressed_retry_has_one(client):
    """What it tests: a file queued for the first time carries nothing; after it finished and Retry was pressed, the queue's list says "retry" for it and still nothing for the others."""
    c, media = client
    a, b, d = films(c, media, 3)
    assert {job["again"] for job in waiting(c).values()} == {None}
    api.db.update_job(b, status="failed", message="what happened", finished=time.time())
    assert c.post(f"/api/jobs/{b}/retry").status_code == 200
    listed = waiting(c)
    assert listed[b]["again"] == "retry" and listed[a]["again"] is None and listed[d]["again"] is None
    assert c.get(f"/api/jobs/{b}").json()["again"] == "retry", "the single job says it too"


def test_a_file_the_app_queues_again_is_told_apart(client):
    """What it tests: the app's own passes queue a job again as "app", a later press of Retry on the same job makes it "retry", and both passes of vc/recheck.py say that it was the app."""
    c, media = client
    a, b = films(c, media, 2)
    api.db.update_job(a, status="skipped", message="kept", finished=time.time())
    st = os.stat(api.db.get_job(a)["path"])
    assert api.db.retry_job(a, st.st_size, st.st_mtime, by_app=True)
    assert waiting(c)[a]["again"] == "app"
    api.db.update_job(a, status="skipped", message="kept", finished=time.time())
    assert c.post(f"/api/jobs/{a}/retry").status_code == 200
    assert waiting(c)[a]["again"] == "retry"
    source = inspect.getsource(recheck)
    assert "by_app=True" in source and 'again="app"' in source
    assert "retry_job(" in source and source.count("retry_job(") == source.count("by_app=True"), "every requeue of a pass says it was the app"


def test_the_mark_stays_while_the_job_runs(client):
    """What it tests: taking the job into work and moving it through its steps does not touch the mark; it is still there when the job has finished, where the page no longer shows it."""
    c, media = client
    (a,) = films(c, media, 1)
    api.db.update_job(a, status="failed", message="what happened", finished=time.time())
    assert c.post(f"/api/jobs/{a}/retry").status_code == 200
    for status in ("analyzing", "sampling", "encoding", "verifying", "finalizing"):
        api.db.update_job(a, status=status, progress=0.5)
        assert api.db.get_job(a)["again"] == "retry", status
    api.db.update_job(a, status="done", finished=time.time())
    assert api.db.get_job(a)["again"] == "retry"


def test_an_older_database_gets_the_column(tmp_path, monkeypatch):
    """What it tests: a database written before this version, whose jobs have no such column, opens, reads its jobs as first runs, and marks a Retry on it."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "old"))
    first = Database()
    film = tmp_path / "Episode 01.mkv"
    film.write_bytes(b"v")
    job_id = first.add_job(str(film), force=True)
    first.update_job(job_id, status="failed", finished=time.time())
    first._conn.close()
    raw = sqlite3.connect(next((tmp_path / "old").glob("*.db")))
    raw.execute("ALTER TABLE jobs DROP COLUMN again")
    raw.commit()
    raw.close()
    again = Database()
    assert again.get_job(job_id)["again"] is None
    assert again.retry_job(job_id, 1, 1.0) and again.get_job(job_id)["again"] == "retry"


@node
def test_the_tag_reads_retry_or_app_retry_and_goes_when_the_job_has_finished():
    """What it tests: the page's function gives "Retry" for a pressed retry and "App retry" for the app's own, with a sentence as tooltip, for a waiting job and for one in every step of work; nothing for a first run and nothing for a finished job."""
    functions = PAGE[PAGE.index("const AGAIN = {"):PAGE.index("function lineList(what, title, jobs) {")]
    script = """
      const h = (tag, attrs, text) => ({ tag, cls: attrs.class, title: attrs.title, text });
      const said = (again, status) => { const t = againTag({ again, status }); return t ? [t.text, t.cls, t.title.length > 10] : null; };
      console.log(JSON.stringify([said("retry", "queued"), said("app", "queued"), said(null, "queued"), said(undefined, "encoding"),
        ["analyzing", "sampling", "encoding", "verifying", "finalizing"].map((s) => said("retry", s)),
        ["done", "skipped", "failed", "cancelled"].map((s) => said("retry", s)), said("something else", "queued")]));
    """
    ran = subprocess.run(["node", "-e", functions + script], capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stderr
    pressed, app, first, first_in_work, in_work, finished, unknown = json.loads(ran.stdout)
    assert pressed == ["Retry", "tag again", True] and app == ["App retry", "tag again", True]
    assert first is None and first_in_work is None and unknown is None
    assert in_work == [["Retry", "tag again", True]] * 5 and finished == [None] * 4


def test_the_tag_stands_before_the_name_in_the_rundown_the_waiting_lists_and_on_the_card():
    """What it tests: the page's source. The three places that show a file of the queue by its name call the function right before the name: the Rundown's row, a line of the two waiting lists, and the card of a file in work."""
    assert PAGE.count("againTag(job), ") == 3 and PAGE.count("function againTag(job) {") == 1
    assert '"Check") : null, againTag(job), name),' in PAGE, "the Rundown's row"
    assert '"Test") : null, againTag(job), base(job.path)),' in PAGE, "a line of the waiting lists"
    assert 'h("span", { class: "file mono", title: job.path }, againTag(job), base(job.path)),' in PAGE, "the card of a file in work"
