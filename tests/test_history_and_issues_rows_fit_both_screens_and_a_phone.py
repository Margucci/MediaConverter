"""History and Issues on a half-width window, a very wide screen and a phone (0.21.0).

What is tested: the buttons of a row stand side by side (stacked, they made every row two buttons high, so a
half-width window showed 10 files where 16 fit); History has its page buttons above the list as well as below it; on
a phone History is a list of entries with the file's whole name, its result, the time it finished, its sizes or the
short reason and the job number, where a tap opens the details and Remove is not offered; the filter row no longer
makes a phone's page wider than its screen; the Issues page names the folder under a file's name, not the whole path
with the name a second time; and the chart of space saved per day is drawn at its panel's own width on a very wide
screen. Tested here: the page's source and style rules. Not tested here: the drawing itself, which was looked at and
measured in a browser at 3,040, 1,691 and 390 pixels wide (docs/testing.md).
What each test checks is stated in its first line.
"""
import os
import re

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(HERE, "web", "app.css"), encoding="utf-8").read()


def part(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


def test_the_buttons_of_a_row_stand_side_by_side_in_history_and_issues():
    """What it tests: both tables give their row's buttons the class that never wraps, and no other rule lets them wrap again."""
    table = part("function jobTable(jobs, settings) {", "// When a History entry ended, on the row itself")
    issues = part("function viewIssues() {", "// ---------- library ----------")
    assert table.count('h("div", { class: "actions rowbtns" },') == 1 and issues.count('h("div", { class: "actions rowbtns" },') == 1
    assert ".actions.rowbtns{flex-wrap:nowrap}" in STYLE
    assert STYLE.index(".actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center}") < STYLE.index(".actions.rowbtns{flex-wrap:nowrap}"), "the later rule wins"


def test_history_has_its_page_buttons_above_the_list_too():
    """What it tests: the list is drawn between two sets of the same controls; the upper one is left out while there is one page, and on a phone it is only Previous, the page and Next."""
    assert 'return [pager("history", true), !state.jobs.length && histFiltered()' in PAGE and PAGE.count('pager("history")') == 1
    pager = part("function pager(view, top = false) {", "// ---------- history ----------")
    assert "if (top && pages < 2) return null;" in pager
    assert 'h("nav", { class: "pager" + (top ? " top" : ""), "aria-label": top ? "Pages of this list, above it" : "Pages of this list" },' in pager
    assert "(max-width:640px){.pager.top>.msg,.pager.top .persize,.pager.top .ends{display:none}" in STYLE
    assert '(/^(First|Last)/.test(name) ? " ends" : "")' in pager
    assert 'pager("queue", true)' not in PAGE, "the Rundown keeps its one set"


def test_on_a_phone_history_is_a_list_of_entries_with_the_whole_name():
    """What it tests: at a phone's width the table gives way to one entry below the other: name in full, result and time, warnings, sizes or the short reason, and the job number; a tap or the keyboard opens the details; no Remove and no Retry are drawn; turning the phone draws the other form."""
    cards = part("const phone = window.matchMedia", "// History's table.")
    assert 'const phone = window.matchMedia("(max-width:640px)");' in cards
    assert "if (phone.matches) return jobCards(jobs);" in part("function jobTable(jobs, settings) {", "// When a History entry ended, on the row itself")
    assert 'phone.addEventListener("change", () => { if (state.view === "history" && !histRedraw()) render(); });' in cards
    assert 'h("div", { class: "hcard click", role: "button", tabindex: 0, onclick: open, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } } },' in cards
    assert 'h("div", { class: "hname" }' in cards and "base(job.path))" in cards and "statusCell(job)" in cards and "warningLine(job)," in cards
    assert "converted ? `${bytes(job.source_size)} → ${bytes(job.output_size)}` : job.status === \"done\" ? bytes(job.source_size) : job.reason || job.message || bytes(job.source_size)" in cards
    assert 'h("span", { class: "hfacts jobno" }, `Job ${job.id}`)' in cards, "the job number stays in every list"
    assert "DELETE" not in cards and "/retry" not in cards and "<button" not in cards and 'h("button"' not in cards
    assert re.search(r"\.hname\{[^}]*overflow-wrap:anywhere", STYLE), "a long name is wrapped, never cut"


def test_the_filter_row_stays_inside_a_phones_width():
    """What it tests: a menu of History's filter row can shrink to the row's width, so its longest entry no longer makes the page wider than the screen."""
    assert ".histbar select{min-width:0;max-width:100%}" in STYLE
    assert re.search(r"\.histbar label\{[^}]*min-width:0;max-width:100%", STYLE)
    assert ".histbar{flex-wrap:wrap;padding-top:10px}" in STYLE


def test_issues_names_the_folder_under_the_file_name_and_not_the_name_again():
    """What it tests: the second line of an Issues entry is the path up to its last part; the whole path, which ends in the file name above it, is no longer written there."""
    issues = part("function viewIssues() {", "// ---------- library ----------")
    assert 'h("td", { class: "name" }, base(x.path), h("div", { class: "msg mono issuefolder", style: "font-size:12px" }, x.path.slice(0, x.path.lastIndexOf("/")) || "/")),' in issues
    assert 'style: "font-size:12px" }, x.path)' not in issues
    assert 'h("td", { class: "mono jobno", style: "font-size:13px" }, x.job || "–")' in issues, "the job number stays"


def test_the_chart_of_space_saved_per_day_is_drawn_at_its_panels_width():
    """What it tests: the chart is drawn 900 wide and scaled as before up to the height it may have, and drawn again at the panel's own width where the panel is wider, so the days spread over all of it; the drawing function takes the width and height it is given."""
    chart = part("function dayChart(days) {", "/* A ring: parts of a whole.")
    assert "const W = Math.max(900, Math.round(width)), H = Math.round(Math.min(260, 220 * W / 900));" in chart
    assert "if (window.ResizeObserver) new ResizeObserver((seen) => draw(seen[0].contentRect.width)).observe(box);" in chart
    assert "if (W === drawn) return;" in chart, "the same width is not drawn twice"
    assert "function dayChartDrawing(days, W, H, tip) {" in chart and "viewBox: `0 0 ${W} ${H}`" in chart
    assert "const W = 900, H = 220" not in chart
    assert ".chart{display:block;width:100%;height:auto;max-height:260px}" in STYLE
