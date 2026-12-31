"""The Issues page lists errors and warnings apart, and the tab counts them apart.

What is tested: up to 0.17.1 the Issues page was one list and the tab showed one red number, whether an
entry came from a job that failed or from a job that went on and finished. The owner's wish: two sections,
errors and warnings, as History tells a failed entry from one that finished with a warning. So an entry
carries a severity that says what became of its job: "error" when the job failed, "warning" when the job
went on and finished; a warning of a job that fails later becomes an error; entries an earlier version
stored take the side of their job; the status the header reads counts the two apart; the list and the
redacted export name each entry's severity; and the page draws errors first, then warnings, with a red and
a yellow number beside the tab. The page has no test runner of its own, so its own files are read here.
What each test checks is stated in its first line.
"""
import os

import pytest

from vc import api, config, issues
from vc.db import Database
from vc.pipeline import Failed, Pipeline, Skip

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
HTML = open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8").read()
CSS = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()


@pytest.fixture()
def run(tmp_path, monkeypatch):
    """Run a job whose work is replaced by `body(pipeline)`. Returns the database and the finished job."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    source = tmp_path / "film.mkv"
    source.write_bytes(b"0" * 1000)

    def go(body):
        db = Database()
        job_id = db.add_job(str(source), root=str(tmp_path))
        p = Pipeline(db, db.claim_next(), db.settings(), None)
        p._run = lambda: body(p)
        p.run()
        return db, db.get_job(job_id)
    return go


def finish(p):
    p.db.update_job(p.job["id"], status="done", progress=1, detail=p.detail)


def sides(db):
    return {i["kind"]: i["severity"] for i in issues.listing(db)}


def test_an_entry_is_an_error_unless_it_is_recorded_as_a_warning(tmp_path, monkeypatch):
    """What it tests: `issues.record` stores the severity it is given, "error" when none is named, and refuses a word that is neither."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    db = Database()
    job = {"path": str(tmp_path / "Episode 01.mkv"), "id": 4, "kind": "convert"}
    issues.record(db, job, "tool_error", "A tool failed.")
    issues.record(db, job, "ceiling", "The encoder reached a bitrate ceiling.", severity="warning")
    assert sides(db) == {"tool_error": "error", "ceiling": "warning"}
    assert db.issue_counts() == {"error": 1, "warning": 1} and db.issue_count() == 2
    with pytest.raises(KeyError):
        issues.record(db, job, "stall", "A step stalled.", severity="notice")
    assert list(issues.SEVERITIES) == ["error", "warning"], "the order the page shows them in"


def test_a_warning_of_a_job_that_finishes_is_a_warning(run):
    """What it tests: a job that warns and then finishes leaves a warning on the list, and no error."""
    def body(p):
        p.warn("sampling_fallback", "The one-process sample method was given up for this file.")
        finish(p)
    db, job = run(body)
    assert job["status"] == "done" and sides(db) == {"sampling_fallback": "warning"}
    assert db.issue_counts() == {"error": 0, "warning": 1}


def test_a_failure_that_needs_a_program_change_is_an_error(run):
    """What it tests: a job that fails with an Issues entry leaves an error."""
    def body(p):
        raise Failed("Verification failed: frame count", issue="verification")
    db, job = run(body)
    assert job["status"] == "failed" and sides(db) == {"verification": "error"}
    assert db.issue_counts() == {"error": 1, "warning": 0}


def test_a_warning_of_a_job_that_fails_later_becomes_an_error(run):
    """What it tests: a job warns, goes on, and then fails: its warning stands with a failed job, so both entries are errors."""
    def body(p):
        p.warn("ceiling", "The encoder reached a bitrate ceiling; a setting that had passed was used.")
        assert sides(p.db) == {"ceiling": "warning"}, "while the job goes on it is a warning"
        raise Failed("Verification failed: frame count", issue="verification")
    db, job = run(body)
    assert job["status"] == "failed" and sides(db) == {"ceiling": "error", "verification": "error"}


def test_a_warning_of_a_kept_original_stays_a_warning(run):
    """What it tests: a job that warns and then keeps the original did not fail, so its entry stays a warning."""
    def body(p):
        p.warn("ceiling", "The encoder reached a bitrate ceiling; a setting that had passed was used.")
        raise Skip("Output that meets the quality target is not smaller; original kept")
    db, job = run(body)
    assert job["status"] == "skipped" and sides(db) == {"ceiling": "warning"}


@pytest.mark.parametrize("ending, status, side", [(Failed("Verification failed: frame count"), "failed", "error"),
                                                  (Skip("Output is not smaller; original kept"), "skipped", "warning")])
def test_a_held_back_warning_takes_the_side_of_how_its_job_ended(run, ending, status, side):
    """What it tests: a warning the app had dealt with is listed when the job does not finish: as an error after a failure, as a warning after a kept original."""
    def body(p):
        p.warn("frame_mismatch", "The header states 43,199 frames, but the file decodes to 30,711.")
        raise ending
    db, job = run(body)
    assert job["status"] == status and sides(db) == {"frame_mismatch": side}


def test_entries_of_an_earlier_version_take_the_side_of_their_job(tmp_path, monkeypatch):
    """What it tests: a database without the column gains it at the start, and each stored entry becomes an error when its job failed, a warning when its job ended another way, and goes by its kind when the job is gone."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    first = Database()
    made = {}
    for n, (status, kind) in enumerate([("failed", "ceiling"), ("done", "ceiling"), ("skipped", "tool_error"), ("failed", "verification")], 1):
        path = str(tmp_path / f"Episode {n:02d}.mkv")
        open(path, "wb").write(b"0" * 100)
        job = first.add_job(path)
        assert job, "the entry needs a job in the history"
        first.update_job(job, status=status)
        first.add_issue(path, kind, "what happened", job=job)
        made[path] = "error" if status == "failed" else "warning"
    for n, (kind, side) in enumerate([("sampling_fallback", "warning"), ("ceiling", "warning"), ("encoder_error", "error"), ("full_file_miss", "error")], 11):
        path = str(tmp_path / f"Episode {n:02d}.mkv")
        first.add_issue(path, kind, "what happened", job=9000 + n)   # a job that is no longer in the history
        made[path] = side
    with first._lock:
        first._conn.execute("ALTER TABLE issues DROP COLUMN severity")   # the table as 0.17.1 left it
        first._conn.close()
    again = Database()
    assert "severity" in {r["name"] for r in again._conn.execute("PRAGMA table_info(issues)")}
    assert {i["path"]: i["severity"] for i in issues.listing(again)} == made
    assert again.issue_counts() == {"error": 4, "warning": 4}
    again.add_issue(str(tmp_path / "Episode 01.mkv"), "ceiling", "again", job=1, severity="warning")
    again._conn.close()
    third = Database()
    assert {i["path"]: i["severity"] for i in issues.listing(third)}[str(tmp_path / "Episode 01.mkv")] == "warning", "a later start leaves a stored severity alone"


def test_the_status_the_list_and_the_export_tell_the_two_apart(client):
    """What it tests: the status the header reads counts errors and warnings apart beside the total, a dismissed entry leaves its own count, and the list and the redacted export name each entry's severity."""
    c, media = client
    assert c.get("/api/status").json()["issue_counts"] == {"error": 0, "warning": 0}
    for n, (kind, severity) in enumerate([("tool_error", "error"), ("verification", "error"), ("sampling_fallback", "warning")], 1):
        issues.record(api.db, {"path": str(media / "Night Train" / f"Episode {n:02d}.mkv"), "id": n, "kind": "convert"}, kind, "what happened", severity=severity)
    status = c.get("/api/status").json()
    assert status["issue_counts"] == {"error": 2, "warning": 1} and status["issues"] == 3
    listed = c.get("/api/issues").json()["issues"]
    assert sorted((i["kind"], i["severity"]) for i in listed) == [("sampling_fallback", "warning"), ("tool_error", "error"), ("verification", "error")]
    exported = c.get("/api/issues/export").json()["issues"]
    assert sorted((i["kind"], i["severity"]) for i in exported) == sorted((i["kind"], i["severity"]) for i in listed)
    warning = next(i["id"] for i in listed if i["severity"] == "warning")
    assert c.post("/api/issues/dismiss", json={"ids": [warning]}).status_code == 200
    assert c.get("/api/status").json()["issue_counts"] == {"error": 2, "warning": 0}


def test_the_page_draws_errors_first_and_then_warnings():
    """What it tests: the Issues page has two sections, Errors above Warnings, each with its count in the colour of its kind, its own table and its own empty line; an entry goes to the section of its severity."""
    page = PAGE[PAGE.index("function viewIssues() {"):PAGE.index("// ---------- library ----------")]
    assert page.index('part("error", "Errors", "bad"') < page.index('part("warning", "Warnings", "skip"'), "errors come first"
    assert "list.filter((x) => x.severity === severity)" in page
    assert 'class: `issuepart ${severity}`, id: `issues-${severity}`' in page
    assert '`${severity === "error" ? "✗" : "▲"} ${title} · ${mine.length}`' in page, "each heading carries its mark and its count"
    assert '"No warnings."' in page and '"No errors. No file has failed on something that needs a program change."' in page
    assert "`Dismiss these ${mine.length}`" in page, "each section can be dismissed by itself"
    assert "An entry is an error when its job failed and a warning when its job went on and finished." in page
    assert ".st.bad" in CSS and ".st.skip" in CSS, "the headings use the page's red and yellow"


def test_the_tab_shows_a_red_number_for_errors_and_a_yellow_one_for_warnings():
    """What it tests: the Issues tab has two counters, errors then warnings; each is filled from its own count, hidden at zero, and the warnings' one takes the warning colour."""
    assert HTML.index('id="issue-count" class="issuecount"') < HTML.index('id="issue-warn-count" class="issuecount warn"')
    header = PAGE[PAGE.index("function renderHeader() {"):PAGE.index("// ---------- queue view ----------")]
    assert '[["#issue-count", counts.error, "error"], ["#issue-warn-count", counts.warning, "warning"]]' in header
    assert "badge.hidden = !n;" in header, "a count of zero shows nothing"
    assert "st.issue_counts || { error: st.issues || 0, warning: 0 }" in header
    assert ".nav a .issuecount{color:var(--issue);" in CSS and ".nav a .issuecount.warn{color:var(--warn)}" in CSS
    assert CSS.index(".nav a .issuecount{") < CSS.index(".nav a .issuecount.warn{"), "the warning colour is stated after the red and wins"


def test_out_of_video_memory_is_a_kind_of_its_own():
    """What it tests: the kind a file gets when a setting could not be measured for lack of video memory is named in the one list of kinds."""
    assert issues.KINDS["gpu_memory"] == "Out of video memory"
