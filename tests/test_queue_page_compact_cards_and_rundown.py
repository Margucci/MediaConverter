"""The Queue page of 0.14.0: two-line cards for files in work, and a Rundown of the waiting files only.

What is tested: the Rundown asks the server for the waiting files (a file in work is not listed twice: it has its
card), its title counts the waiting files, and the count the server gives equals the rows it sends; the columns
are #, File, Folder, Size, Status and the row's buttons; Start is offered only while the queue is paused and not
while an update is being prepared; the first row's "top" and the last row's "bottom" are greyed out from the
ends the server names; the page buttons appear only when there is more than one page; "Space recovered" is no
longer on this page; a redraw that a later redraw has overtaken does not start another (the loop a browser
check found while this was built).
"""
import os

from vc import api

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()


def part(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


def test_the_rundown_leaves_out_files_in_work_and_its_total_matches(client):
    c, media = client
    paths = []
    for n in range(1, 6):
        film = media / f"Harbour Lights {n:02d}.mkv"
        film.write_bytes(b"v" * (200 + n))
        paths.append(str(film))
    assert c.post("/api/jobs", json={"paths": paths}).json()["added"] == 5
    ids = [j["id"] for j in api.db.list_jobs(["queued"])]
    api.db.update_job(ids[0], status="encoding", progress=0.4)      # in work
    api.db.update_job(ids[1], status="verifying", progress=0.9)     # in work
    waiting = c.get("/api/jobs?view=waiting&paged=1&limit=2&offset=0").json()
    assert waiting["total"] == 3 and [j["id"] for j in waiting["items"]] == ids[2:4]
    assert (waiting["first"], waiting["last"]) == (ids[2], ids[4]), "the ends of the whole line, not of the page"
    everything = c.get("/api/jobs?view=waiting&paged=1&limit=50").json()
    assert len(everything["items"]) == everything["total"] == 3
    assert {j["status"] for j in everything["items"]} == {"queued"}
    assert c.get("/api/jobs?view=queue&paged=1").json()["total"] == 5, "the whole list still holds all five"


def test_the_page_asks_for_the_waiting_files_and_counts_them_in_the_title():
    assert 'const jobsUrl = (view) => `/jobs?view=${view === "queue" ? "waiting" : view}&paged=1' in PAGE
    queue = part("function viewQueue() {", "// Pages of a job list.")
    assert "`${waiting.toLocaleString()} in queue`" in queue and "rundownTable(state.jobs, st)" in queue   # since 0.15.1 a tag beside the name
    table = part("function rundownTable(jobs, st) {", "// Standing warnings at the top of the Queue page.")
    assert '["#", "File", "Folder", "Size", "Status", ""]' in table
    assert "state.jobsFirst = found.first; state.jobsLast = found.last;" in PAGE


def test_start_only_while_paused_and_the_ends_cannot_move_further():
    table = part("function rundownTable(jobs, st) {", "// Standing warnings at the top of the Queue page.")
    assert "const start = settings.paused && !preparing && !started" in table
    assert 'disabled: job.id === (to === "top" ? state.jobsFirst : state.jobsLast)' in table
    assert '"Move to the top of the queue"' in table and '"Move to the bottom of the queue"' in table
    assert '"aria-label": `${label}: ${name}`, title: label' in table, "an icon button names itself for hover and for screen readers"
    assert 'act(job, "start"' in table and 'act(job, "move", { to })' in table and 'act(job, "cancel")' in table
    # On a phone the row's buttons are one menu.
    assert 'menuButton("⋯", [start("")' in table and ".actions.wide{display:none}" in STYLE and ".menuwrap.narrow{display:inline-flex}" in STYLE


def test_page_buttons_only_with_more_than_one_page():
    pager = part("function pager(view, top = false) {", "// ---------- history ----------")
    assert 'pages < 2 ? null : h("div", { class: "actions" },' in pager
    assert 'h("label", { class: "msg persize" }, "Per page "' in pager, "the page size can still be chosen on a single page"


def test_a_card_is_two_lines_and_the_side_panel_has_no_space_recovered():
    card = part("function programPanel(job, n, settings, paused) {", "// Files that have been analyzed and wait for the encoder")
    # Since 0.15.0 the second line has its own class: it carries the captions and the status under the bar.
    assert card.count('h("div", { class: "line" }') == 1 and card.count('h("div", { class: "line2" }') == 1
    for gone in ('"Target"', "VMAF ${settings.vmaf_target}", 'class: "stats"'):
        assert gone not in card
    # Since 0.15.2 the card's saving comes from savingText: the prediction until the encode has ended, then the real saving.
    assert "savingText(d)" in card and "predicted saving ${d.prediction.predicted_saving_pct}%" in part("function savingText(d) {", "function qualityText(job) {")
    assert '"Pause")' in card and '"Cancel")' in card and '"Details")' in card
    assert ".strip .stage:not(.now){display:none}" in STYLE, "a phone shows only the current step"
    side = part("function sidePanel(st) {", "// History's table.")
    assert "Space recovered" not in side and "saved_bytes" not in side
    assert "function lineList(what, title, jobs) {" in PAGE, "files standing in line keep their lists (one for each step since 0.21.0)"


def test_an_overtaken_redraw_does_not_start_another():
    side = part("function sidePanel(st) {", "// History's table.")
    assert side.index("if (!panel.isConnected) return;") < side.index("state.chartW = box.clientWidth; render();")
