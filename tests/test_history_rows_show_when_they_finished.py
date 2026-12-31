"""Every row of the History list shows when its entry finished, and the details window says when it was added, started and finished.

What is tested: up to 0.15.2 a History row showed no date or time, and the details window showed times of
day of the steps only, behind a fold and without a date. The list's record carries the time each entry
ended, and the page draws it on every row as a date with the time of day, in a column of its own with a
heading; the full time to the second is the cell's tooltip; an entry that never ran (cancelled while it
waited) shows no time instead of a made-up one. The details window opens with one line that gives the
date and time the entry was added, started and finished, and its steps table adds the date to each start
when the steps do not all lie on one day. The page has no test runner of its own, so its own file is read
here. What each test checks is stated in its first line.
"""
import os
import time

from vc import api

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()


def test_the_history_list_carries_the_time_each_entry_finished(client):
    """What it tests: the record of a finished file in the paged History list holds its finish time; a file cancelled in line holds none."""
    c, media = client
    done = media / "Night Train" / "Episode 01.mkv"
    done.write_bytes(b"d" * 100)
    ended = time.time() - 3600
    job = api.db.add_job(str(done), root=str(done.parent))
    api.db.update_job(job, status="done", progress=1, output_path=str(done), output_size=50, finished=ended)
    waiting = media / "Night Train" / "Episode 02.mkv"
    waiting.write_bytes(b"w" * 100)
    assert c.post("/api/jobs", json={"paths": [str(waiting)]}).json()["added"] == 1
    second = next(j for j in c.get("/api/jobs", params={"view": "waiting", "paged": 1}).json()["items"] if j["path"] == str(waiting))
    assert c.post(f"/api/jobs/{second['id']}/cancel").status_code == 200
    listed = {j["path"]: j for j in c.get("/api/jobs", params={"view": "history", "paged": 1}).json()["items"]}
    assert listed[str(done)]["finished"] == ended
    assert set(listed) == {str(done), str(waiting)} and listed[str(waiting)]["status"] == "cancelled"


def test_every_history_row_draws_the_date_and_the_time():
    """What it tests: the table has a "Finished" heading, each row a cell with date and time of day, the full time as its tooltip, and nothing for no time."""
    table = PAGE[PAGE.index("function jobTable(jobs, settings) {"):PAGE.index("const icon = (d) =>")]
    assert '["Job", "File", "Conversion", "Quality", "Size", "Status", "Finished", ""]' in table   # the job number leads, in place of the place in the list
    assert 'title: job.finished ? `Finished ${new Date(job.finished * 1000).toLocaleString()}` : null }, finishedAt(job))' in table
    assert 'return job.finished ? new Date(job.finished * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";' in table
    row = table[table.index("const rows = jobs.map("):table.index('return h("div", { class: "scroll" }')]
    assert row.count("h(\"td\"") == 8, "one cell for each heading"


def test_the_details_window_opens_with_added_started_and_finished(client):
    """What it tests: the record the window reads holds the three times, and the window's first lines draw each that is set, with date and time."""
    c, media = client
    done = media / "Night Train" / "Episode 03.mkv"
    done.write_bytes(b"d" * 100)
    job = api.db.add_job(str(done), root=str(done.parent))
    api.db.update_job(job, status="done", progress=1, output_path=str(done), output_size=50, started=2000.0, finished=3000.0)
    record = c.get(f"/api/jobs/{job}").json()
    assert record["created"] > 0 and record["started"] == 2000.0 and record["finished"] == 3000.0
    window = PAGE[PAGE.index("const showJob = guard(async (id) => {"):PAGE.index("// ---------- library ----------")]
    assert 'const times = [["Added", job.created], ["Started", job.started], ["Finished", job.finished]].filter(([, at]) => at);' in window
    assert 'id: "job-times"' in window and "times.map(([name, at]) => ` · ${name} ${day(at)}`).join(\"\")" in window   # behind the job number since 0.18.0
    assert window.index('id: "job-times"') < window.index("statusCell(job)"), "above the result, not behind a fold"
    assert 'const day = (ts) => new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });' in PAGE, "date and time of day"


def test_the_steps_carry_their_date_when_a_run_crosses_midnight():
    """What it tests: the steps table shows a time of day when all steps lie on one day, and the date with it when they do not."""
    window = PAGE[PAGE.index("const showJob = guard(async (id) => {"):PAGE.index("// ---------- library ----------")]
    assert "const days = steps.some((x) => dayOf(x.start) !== dayOf(steps[0].start));" in window
    assert 'const stepStart = (t) => (days ? new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit" }) : timeOfDay(t, true));' in window
    assert 'h("td", { class: "mono", style: "white-space:nowrap" }, stepStart(x.start))' in window and "timeOfDay(x.start, true)" not in window
