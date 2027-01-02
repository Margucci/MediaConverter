"""A list of jobs does not carry each job's step times (0.21.0).

What is tested: every finished job keeps the start and end of each of its steps (detail.timing.steps), which only the
details window shows. The lists sent them with every row: a quarter of each History answer, fetched again every two
seconds. Now a list's rows carry the timing totals the lists use and not the step list; the details window asks for
the whole job as before and gets it. Tested here: api.summary, the list and the single job over the web API.
What each test checks is stated in its first line.
"""
import os
import time

from vc import api

PAGE = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "app.js"), encoding="utf-8").read()
STEPS = [{"step": "search", "started": 1.0, "ended": 61.0}, {"step": "encode", "started": 61.0, "ended": 200.0}, {"step": "score", "started": 200.0, "ended": 420.0}]
TIMING = {"search_seconds": 60.0, "encode_seconds": 139.0, "verify_seconds": 220.0, "encode_fps": 180.5, "sample_method": "combined", "steps": STEPS}


def test_a_lists_row_keeps_the_totals_and_drops_the_step_list():
    """What it tests: the short form of a job has every timing total and no step list, the job itself is not changed by that, and a job without timing or without steps passes unchanged."""
    job = {"id": 7, "status": "done", "detail": {"timing": dict(TIMING), "result": {"saving_pct": 40}, "search": [{"trials": []}]}}
    slim = api.summary(job)
    assert slim["detail"]["timing"] == {k: v for k, v in TIMING.items() if k != "steps"} and slim["detail"]["result"] == {"saving_pct": 40}
    assert job["detail"]["timing"]["steps"] == STEPS, "the stored job keeps them"
    assert "timing" not in api.summary({"id": 8, "status": "queued", "detail": {}})["detail"]
    assert api.summary({"id": 9, "status": "done", "detail": {"timing": {"encode_seconds": 5.0}}})["detail"]["timing"] == {"encode_seconds": 5.0}


def test_history_sends_no_step_list_and_the_details_still_get_it(client):
    """What it tests: the History list over the web API has the totals without the steps, and the single job the details window asks for has the steps."""
    c, media = client
    path = media / "Night Train" / "Night Train.mkv"
    path.write_bytes(b"stand-in for a video file")
    job_id = api.db.add_job(str(path), root=str(media))
    api.db.update_job(job_id, status="done", progress=1, finished=time.time(), output_size=10, detail={"timing": TIMING, "result": {"saving_pct": 40.0}})
    for answer in (c.get("/api/jobs?view=history&paged=true").json()["items"], c.get("/api/jobs?view=history").json()):   # the page's form, and the plain list
        row = next(j for j in answer if j["id"] == job_id)
        assert "steps" not in row["detail"]["timing"] and row["detail"]["timing"]["encode_fps"] == 180.5
    assert c.get(f"/api/jobs/{job_id}").json()["detail"]["timing"]["steps"] == STEPS


def test_the_page_reads_the_step_list_only_where_the_whole_job_was_asked_for():
    """What it tests: the only place of the page that reads the step list is the details window, which fetches the job by its number first."""
    assert PAGE.count("tm.steps") == 1 and PAGE.count(".steps") == 1
    details = PAGE[PAGE.index("const showJob = guard(async (id) => {"):PAGE.index("function viewIssues() {")]
    assert "const job = await api(`/jobs/${id}`);" in details and "tm.steps" in details
