"""Retry clears the file's entries from the Issues list.

What is tested: the owner's wish that a file which is run again loses its warning or error by
itself. A press on Retry puts the job back in line and takes the
file's open entries, warnings and errors of every kind, off the Issues list and out of the tab's
counts at once. Entries of other files stay. If the new run meets a problem again, the entry is
listed anew. A Retry that is refused clears nothing. The page has no test runner of its own, so its
file is read here. Every name is made up. What each test checks is stated in its first line.
"""
import os

from vc import api, issues

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()


def finished(media, name, status="failed"):
    folder = media / "Night Train"
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(b"x" * 64)
    job_id = api.db.add_job(str(path), root=str(media), force=True)
    api.db.update_job(job_id, status=status, message="what happened", finished=1000.0)
    return job_id, str(path)


def entry(path, job_id, kind, severity):
    issues.record(api.db, {"path": path, "id": job_id, "kind": "convert"}, kind, "what happened", severity=severity)


def listed(c):
    return sorted((x["path"], x["kind"]) for x in c.get("/api/issues").json()["issues"])


def test_retry_takes_the_files_warnings_and_errors_off_the_list_at_once(client):
    """What it tests: a file with an error and a warning is retried: both entries are gone from the list and from the tab's counts before the job has run, another file's entry stays, and the answer says how many were cleared."""
    c, media = client
    job_id, path = finished(media, "Episode 01.mkv")
    other_id, other = finished(media, "Episode 02.mkv")
    entry(path, job_id, "full_file_miss", "error")
    entry(path, job_id, "sampling_fallback", "warning")
    entry(other, other_id, "full_file_miss", "error")
    assert c.get("/api/status").json()["issues"] == 3
    assert c.post(f"/api/jobs/{job_id}/retry").json() == {"ok": True, "issues_cleared": 2}
    assert api.db.get_job(job_id)["status"] == "queued"
    assert listed(c) == [(other, "full_file_miss")] and c.get("/api/status").json()["issues"] == 1
    assert api.db.issue_counts() == {"error": 1, "warning": 0}


def test_a_problem_that_comes_back_is_listed_again(client):
    """What it tests: after a Retry cleared the entry, the same problem found by the new run shows the entry anew."""
    c, media = client
    job_id, path = finished(media, "Episode 01.mkv", "skipped")
    entry(path, job_id, "sampling_fallback", "warning")
    assert c.post(f"/api/jobs/{job_id}/retry").json()["issues_cleared"] == 1 and listed(c) == []
    entry(path, job_id, "sampling_fallback", "warning")
    assert listed(c) == [(path, "sampling_fallback")]


def test_a_file_without_entries_is_retried_as_before(client):
    """What it tests: a Retry of a file that is not on the list answers with nothing cleared and touches no entry."""
    c, media = client
    job_id, _ = finished(media, "Episode 01.mkv")
    other_id, other = finished(media, "Episode 02.mkv")
    entry(other, other_id, "full_file_miss", "error")
    assert c.post(f"/api/jobs/{job_id}/retry").json() == {"ok": True, "issues_cleared": 0}
    assert listed(c) == [(other, "full_file_miss")]


def test_a_refused_retry_clears_nothing(client):
    """What it tests: a job that is still waiting cannot be retried (409), and a file that is gone cannot either (404): in both cases its entries stay listed."""
    c, media = client
    waiting, path = finished(media, "Episode 01.mkv")
    api.db.update_job(waiting, status="queued")
    entry(path, waiting, "full_file_miss", "error")
    assert c.post(f"/api/jobs/{waiting}/retry").status_code == 409
    gone, gone_path = finished(media, "Episode 02.mkv")
    entry(gone_path, gone, "full_file_miss", "error")
    os.remove(gone_path)
    assert c.post(f"/api/jobs/{gone}/retry").status_code == 404
    assert listed(c) == [(path, "full_file_miss"), (gone_path, "full_file_miss")]


def test_already_dismissed_entries_are_not_counted_again(client):
    """What it tests: an entry that was dismissed before is not among those a Retry clears."""
    c, media = client
    job_id, path = finished(media, "Episode 01.mkv")
    entry(path, job_id, "full_file_miss", "error")
    assert c.post("/api/issues/dismiss", json={}).json() == {"dismissed": 1}
    assert c.post(f"/api/jobs/{job_id}/retry").json() == {"ok": True, "issues_cleared": 0}


def test_the_page_reads_the_list_anew_after_a_retry():
    """What it tests: both Retry buttons, History's and the details', drop the page's copy of the Issues list, so a cleared entry is not shown from memory; the details say that entries were cleared."""
    row = PAGE[PAGE.index('"aria-label": "Remove from history"') - 600:PAGE.index('"aria-label": "Remove from history"')]
    assert 'api(`/jobs/${job.id}/retry`, "POST").then(() => { state.issues = null; toast("Next in line."); return refresh(); })' in row
    details = PAGE[PAGE.index('id: "retry-job"'):PAGE.index('id: "retry-job"') + 700]
    assert "const again = await api(`/jobs/${job.id}/retry`, \"POST\");" in details and "state.issues = null;" in details
    assert "Its Issues entry was" in details and "Issues entries were` } cleared." in details.replace("`}", "` }")
