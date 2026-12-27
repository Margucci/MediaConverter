"""The details window opened from History has a Retry button in its fixed header.

What is tested: the owner asked for a way to put a file back in line from the details window
("from the history there should be an option to requeue from the banner ... call it retry to match
elsewhere in the program"). The header gets a button "Retry" that calls the same route as the Retry
button of a History row. It is offered for a file that failed, was kept or was cancelled, and for a
converted file only when its original was put back, because otherwise the file at that place is the
app's own output. The route itself is exercised here too: a kept file goes back in line with its old
result cleared, a file in work is refused, and a viewer may not use it.
The page's part is read from web/app.js (no browser in the test run); the browser check is in
docs/testing.md. What each test checks is stated in its first line.
"""
import os
import re

from vc import api

APP_JS = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
SHOW_JOB = APP_JS[APP_JS.index("const showJob = guard("):]
SHOW_JOB = SHOW_JOB[:SHOW_JOB.index("\n});\n")]


def test_the_header_has_a_retry_button_for_operators():
    """What it tests: a button labelled "Retry", for the operator role, that posts to the job's retry route."""
    button = SHOW_JOB[SHOW_JOB.index("const retry ="):SHOW_JOB.index("const head =")]
    assert 'need: "operator"' in button and 'id: "retry-job"' in button and button.rstrip().endswith('"Retry");')
    assert "api(`/jobs/${job.id}/retry`, \"POST\")" in button
    assert "Requeue" not in SHOW_JOB


def test_the_button_sits_in_the_fixed_header_beside_the_other_actions():
    """What it tests: the button is one of the header's actions, which the dialog draws in its fixed top bar beside Close."""
    assert re.search(r"actions: \[sideBySide, \.\.\.origActions, retry\]", SHOW_JOB)
    assert 'h("div", { class: "dacts" }, head.actions || [], close)' in APP_JS


def test_it_is_offered_only_where_a_retry_makes_sense():
    """What it tests: failed, kept and cancelled files always; a converted file only when its original was restored; never a file in work."""
    rule = SHOW_JOB[SHOW_JOB.index("const retryable ="):SHOW_JOB.index("const retry =")]
    assert '["failed", "skipped", "cancelled"].includes(job.status)' in rule
    assert 'job.status === "done" && orig.state === "restored"' in rule
    assert "!retryable ? null" in SHOW_JOB


def test_the_window_closes_and_the_lists_are_read_again():
    """What it tests: after the request the dialog is closed and the page refreshed, so the file is seen in the queue."""
    button = SHOW_JOB[SHOW_JOB.index("const retry ="):SHOW_JOB.index("const head =")]
    assert '$("#dialog").close()' in button and "refresh()" in button and "toast(" in button


# the route --------------------------------------------------------------------------------------
def kept(media, name="Night Train.mkv", status="skipped"):
    """A job as History holds it: finished, with a message and details."""
    path = media / name
    path.write_bytes(b"x" * 64)
    job_id = api.db.add_job(str(path), root=str(media), force=True)
    api.db.update_job(job_id, status=status, message="Source is damaged; original kept", detail={"health": {"verdict": "damaged"}}, finished=1.0)
    return job_id


def test_a_kept_file_goes_back_in_line_with_its_old_result_cleared(client):
    """What it tests: the route the button calls queues the file again and empties its message and details."""
    c, media = client
    job_id = kept(media)
    assert c.post(f"/api/jobs/{job_id}/retry").status_code == 200
    job = api.db.get_job(job_id)
    assert (job["status"], job["message"], job["detail"]) == ("queued", "", {})


def test_a_file_in_work_or_gone_is_refused(client):
    """What it tests: a job that is not finished answers 409, and a finished one whose file no longer exists answers 404."""
    c, media = client
    waiting = kept(media, "Episode 01.mkv", status="queued")
    assert c.post(f"/api/jobs/{waiting}/retry").status_code == 409
    gone = kept(media, "Harbour Lights.mkv")
    os.remove(media / "Harbour Lights.mkv")
    assert c.post(f"/api/jobs/{gone}/retry").status_code == 404 and api.db.get_job(gone)["status"] == "skipped"


def test_a_viewer_cannot_retry_and_an_operator_can(client):
    """What it tests: the route follows the roles the button is shown for."""
    c, media = client
    from test_auth import member
    job_id = kept(media)
    assert member(c, "watcher", "viewer").post(f"/api/jobs/{job_id}/retry").status_code == 403
    assert member(c, "runner", "operator").post(f"/api/jobs/{job_id}/retry").status_code == 200
