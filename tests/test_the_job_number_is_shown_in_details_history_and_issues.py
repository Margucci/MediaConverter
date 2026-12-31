"""The job number is shown at the top of the file details and as the first column of History and of Issues.

What is tested: the log and the redacted exports name an entry by its job number and leave its file name out,
but up to 0.17.1 no page showed that number, so an entry of an export could not be found in the app. The
owner's wish: the number near the top of the file details, and a column for it, the first one, in History
and in Issues. The number shown is the one the redacted Issues export and the log carry. The page has no test
runner of its own, so its own file is read here. What each test checks is stated in its first line.
"""
import os
import re

from vc import api, issues

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()


def finished(media, name="Episode 01.mkv", status="done"):
    path = media / "Night Train" / name
    path.write_bytes(b"d" * 100)
    job = api.db.add_job(str(path), root=str(path.parent))
    api.db.update_job(job, status=status, progress=1, output_path=str(path), output_size=50, started=2000.0, finished=3000.0)
    return job, str(path)


def test_the_details_open_with_the_job_number():
    """What it tests: the first line under the file's path starts with "Job N" in an element of its own, ahead of the times, and is drawn for every entry, also one with no time yet."""
    window = PAGE[PAGE.index("const showJob = guard(async (id) => {"):PAGE.index("// ---------- issues ----------")]
    line = window[window.index('id: "job-times"'):]
    line = line[:line.index("\n", line.index("times.map"))]
    assert 'h("b", { id: "job-number" }, `Job ${job.id}`)' in line
    assert line.index("job-number") < line.index("times.map"), "the number stands before Added, Started and Finished"
    before = window[window.index("const parts = [head,"):window.index('id: "job-times"')]
    assert "times.length ?" not in before, "the line no longer depends on a time being set: a waiting file has a number too"
    assert before.count("h(\"div\"") == 2, "only the path stands between the title bar and the line with the number"


def test_the_number_in_the_details_is_the_one_the_lists_and_the_export_carry(client):
    """What it tests: the record the details read, the History list, the Issues list and the redacted Issues export all name the same number for one entry."""
    c, media = client
    job, path = finished(media, status="failed")
    issues.record(api.db, {"path": path, "id": job, "kind": "convert"}, "tool_error", "A tool failed.")
    assert c.get(f"/api/jobs/{job}").json()["id"] == job
    assert [j["id"] for j in c.get("/api/jobs", params={"view": "history", "paged": 1}).json()["items"]] == [job]
    assert [i["job"] for i in c.get("/api/issues").json()["issues"]] == [job]
    exported = c.get("/api/issues/export").json()["issues"]
    assert [i["job"] for i in exported] == [job] and "Night Train" not in str(exported), "the export keeps the number and drops the name"


def test_history_has_the_job_number_as_its_first_column():
    """What it tests: the History table's first heading is "Job" and each row's first cell is the entry's job number; the place in the list ("#") is no longer a column, the job number stands in its place."""
    table = PAGE[PAGE.index("function jobTable(jobs, settings) {"):PAGE.index("const icon = (d) =>")]
    headings = re.search(r'h\("thead", \{\}, h\("tr", \{\}, (\[[^\]]*\])', table).group(1)
    assert headings.startswith('["Job", "File",') and '"#"' not in headings
    row = table[table.index("const rows = jobs.map("):table.index('return h("div", { class: "scroll" }')]
    cells = re.findall(r'h\("td", \{[^}]*\}, ([^\n]*)', row)
    assert cells[0].startswith("job.id)"), "the first cell of a row is the job number"
    assert cells[1].startswith("job.kind ==="), "then the file"
    assert "pad(first + i + 1)" not in table, "no place in the list beside it"


def test_issues_has_the_job_number_as_its_first_column():
    """What it tests: each table of the Issues page begins with the heading "Job", and a row's first cell is the number of the job that found the entry, or a dash when none is recorded."""
    page = PAGE[PAGE.index("function viewIssues() {"):PAGE.index("// ---------- library ----------")]
    assert page.count('["Job", "File", "Kind", "What happened", "Found", ""]') == 1, "one heading row, used by both lists"
    row = page[page.index("const row = (x) => h(\"tr\", {},"):page.index("// Two lists")]
    cells = re.findall(r'h\("td", \{[^}]*\}, ([^\n]*)', row)
    assert cells[0].startswith('x.job || "–")'), "the first cell of a row is the job number"
    assert cells[1].startswith("base(x.path)"), "then the file"
    assert row.count('h("td"') == 6, "one cell for each heading"
