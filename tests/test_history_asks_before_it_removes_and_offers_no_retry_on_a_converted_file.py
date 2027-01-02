"""History asks before it removes anything, and offers no Retry on a converted file.

What is tested: on a converted file's row, Retry cleared the entry's scores and the original's date
and then only found the file converted already; the row no longer offers it, and the server refuses
it for a conversion that took its original's place (until the original is put back, when the
details offer it as before). A failed, kept or cancelled file keeps its Retry. "Remove" on a row,
"Clear history" and "Clear waiting" each acted on one click; each asks first now and says what goes
with the entries. The requests themselves are unchanged. The page's script is read for the buttons;
the server's rule is tested with requests. Every name is made up. What each test checks is stated in
its first line.
"""
import os
import re
import time

from conftest import converted
from vc import api

PAGE = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "app.js"), encoding="utf-8").read()


def test_a_converted_files_row_has_no_retry_button_and_every_other_row_keeps_it():
    """What it tests: in History's table the Retry button is left out for a finished conversion only; the button itself is the one it was."""
    table = PAGE[PAGE.index("function jobTable(jobs, settings)"):PAGE.index("// When a History entry ended, on the row itself")]
    rule = 'job.kind === "convert" && job.status === "done" ? null :'
    assert rule in table
    after = table[table.index(rule) + len(rule):].lstrip()
    assert after.startswith('h("button", { need: "operator", class: "quiet small", onclick: guard((e) => { e.stopPropagation(); return api(`/jobs/${job.id}/retry`, "POST")')
    assert table.count("/retry") == 1


def test_the_server_refuses_a_retry_of_a_conversion_that_replaced_its_original(stored):
    """What it tests: Retry on a finished conversion whose file took the original's place answers 409 and leaves the entry, its scores and its stored date as they are; once the original is back in the library the same request is taken."""
    c, media, backup = stored
    db = api.db
    job_id, src, out, target = converted(db, media, backup, renamed=False)
    before = db.get_job(job_id)
    refused = c.post(f"/api/jobs/{job_id}/retry")
    assert refused.status_code == 409 and "finished conversion" in refused.json()["detail"]
    after = db.get_job(job_id)
    assert (after["status"], after["detail"], after["source_mtime"], after["output_path"]) == (before["status"], before["detail"], before["source_mtime"], before["output_path"])
    detail = dict(after["detail"])
    detail["original"] = {"replaced": True, "path": "", "restored": time.time(), "to": str(src)}
    db.update_job(job_id, detail=detail)
    assert c.post(f"/api/jobs/{job_id}/retry").status_code == 200 and db.get_job(job_id)["status"] == "queued"


def test_a_failed_a_kept_and_an_output_folder_conversion_can_still_be_retried(client):
    """What it tests: the refusal is that narrow: a failed file, a kept original and a conversion written to the output folder (its original is still the file at its place) are put back in line."""
    c, media = client
    db = api.db
    for n, (status, detail) in enumerate((("failed", {}), ("skipped", {}), ("done", {"original": {"replaced": False, "path": "x"}})), 1):
        path = media / f"Harbour Lights {n}.mkv"
        path.write_bytes(b"v" * 2048)
        job_id = db.add_job(str(path), root=str(media), force=True)
        db.update_job(job_id, status=status, message="made up", finished=time.time(), detail=detail)
        assert c.post(f"/api/jobs/{job_id}/retry").status_code == 200, status
        assert db.get_job(job_id)["status"] == "queued"


def test_remove_and_the_two_clear_buttons_ask_first():
    """What it tests: the row's Remove, "Clear history" and "Clear waiting" each call a question and send their request only after a yes; each question says that no video file is touched, and the two that delete History entries name the original's date."""
    asks = {name: re.search(rf"const {name} = \([^)]*\) => confirm\(`(.*?)`\);", PAGE, re.S) for name in ("confirmRemove", "confirmClearHistory", "confirmClearWaiting")}
    assert all(asks.values()), [name for name, found in asks.items() if not found]
    for name, found in asks.items():
        assert "No video file is touched" in found.group(1), name
    assert "original's date" in asks["confirmRemove"].group(1) and "original's date" in asks["confirmClearHistory"].group(1)
    assert "cannot be undone" in asks["confirmClearHistory"].group(1) and "Files in work go on" in asks["confirmClearWaiting"].group(1)
    assert 'if (!confirmRemove(job)) return null; return api(`/jobs/${job.id}`, "DELETE").then(refresh);' in PAGE
    assert '(confirmClearHistory() ? api("/jobs/clear?which=history", "POST").then(refresh) : null)' in PAGE
    assert '(confirmClearWaiting(waiting) ? api("/jobs/clear?which=queued", "POST").then(refresh) : null)' in PAGE
    for request in ('api(`/jobs/${job.id}`, "DELETE")', 'api("/jobs/clear?which=history", "POST")', 'api("/jobs/clear?which=queued", "POST")'):
        assert PAGE.count(request) == 1, "no second button sends it without the question"
