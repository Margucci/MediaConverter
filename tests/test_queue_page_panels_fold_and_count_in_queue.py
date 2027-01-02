"""The Queue page: "Recently finished" lies across the page above the Rundown, and both open and close.

What is tested: "Recently finished" used to sit in the left column under the cards; it is now a panel of the
page's full width directly above the Rundown. Each of the two has a heading with an arrow that opens and
closes it. The Rundown's heading carries the number of waiting files as a tag in the style of the header's
"3 in work" ("676 in queue", shown in capitals), which stays visible while the panel is closed, as do its
buttons. On a wide screen the choice is kept in the browser. On a phone both start closed at every load
and nothing is written, so a look from a phone or a narrow window never changes what the desktop remembers.
These are tests of the page's source; the page was checked in a browser at desktop and phone width
(docs/testing.md). What each test checks is stated in its first line.
"""
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(HERE, "web", "app.css"), encoding="utf-8").read()


def part(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


def test_recently_finished_lies_between_the_cards_and_the_rundown():
    """What it tests: the panel is not inside the column of cards; it follows the row of cards and system panel and comes before the Rundown. Since 0.21.0 it shares that place with the two lists of waiting files, as the third of a row (the owner's pick); until then it lay across the page by itself."""
    queue = part("function viewQueue() {", "// Pages of a job list.")
    assert 'h("div", { class: "row" }, h("div", { class: "worklist" }, programs), sidePanel(st)),' in queue
    assert queue.index("sidePanel(st)),") < queue.index("recentPanel()),") < queue.index('h("section", { class: "panel block", id: "rundown" },')
    assert 'h("div", { class: "trio", id: "lines" }, lineList("verify", "Waiting to be verified", inLine), lineList("encode", "Waiting to encode", inLine), recentPanel()),' in queue


def test_both_headings_open_and_close_their_panel():
    """What it tests: each heading is a button that says whether its panel is open, flips it and draws the page; a closed panel's list is not built."""
    head = part("function queueFoldHead(key, name) {", "function recentPanel() {")
    assert '"aria-expanded": open ? "true" : "false", "aria-controls": key + "-body"' in head
    assert "onclick: () => { setQueuePanel(key, !open); render(); } }, foldArrow(open)" in head
    recent = part("function recentPanel() {", "// History's table.")
    assert 'queueFoldHead("recent", "Recently finished"), h("a", { href: "#history", class: "msg" }, "All of History")' in recent
    assert '!state.queueOpen.recent ? null : h("div", { class: "recentlist", id: "recent-body" }' in recent
    queue = part("function viewQueue() {", "// Pages of a job list.")
    assert 'state.queueOpen.rundown ? h("div", { id: "rundown-body" }, rundownTable(state.jobs, st), pager("queue")) : null' in queue


def test_the_rundown_heading_counts_the_queue_and_keeps_its_buttons_while_closed():
    """What it tests: the count is a tag beside the name, red while files wait and grey at none; the buttons are built whether or not the list is."""
    queue = part("function viewQueue() {", "// Pages of a job list.")
    assert 'h("span", { class: "foldtitle" }, queueFoldHead("rundown", "Rundown"),' in queue
    assert 'h("span", { class: "onair" + (waiting ? " live" : ""), id: "rundown-title" }, `${waiting.toLocaleString()} in queue`)' in queue
    closed_part = queue[queue.index('state.queueOpen.rundown ? h("div", { id: "rundown-body" }'):]
    for button in ('"Resume queue" : "Pause queue"', '"Clear waiting"', '"+ Add files or folders"'):
        assert button in queue and button not in closed_part, button
    assert ".onair{font-size:13px;font-weight:600;letter-spacing:.6px;text-transform:uppercase;" in STYLE and ".onair.live{color:var(--onair)}" in STYLE


def test_a_wide_screen_remembers_and_a_phone_starts_closed_and_writes_nothing():
    """What it tests: the width is judged once at load; narrow starts both panels closed whatever is stored and never writes; wide reads the stored choice (open when none) and writes each change."""
    keep = part("const NARROW_AT_LOAD = ", "// ---------- helpers ----------")
    assert 'const NARROW_AT_LOAD = window.matchMedia("(max-width:640px)").matches;' in keep
    assert 'recent: !NARROW_AT_LOAD && localStorage.getItem("vc-queue-recent") !== "closed"' in keep
    assert 'rundown: !NARROW_AT_LOAD && localStorage.getItem("vc-queue-rundown") !== "closed"' in keep
    assert 'if (!NARROW_AT_LOAD) localStorage.setItem("vc-queue-" + key, open ? "open" : "closed");' in keep
    assert PAGE.count("vc-queue-") == 3, "the stored choice is read in two places and written in one"
    assert "@media (max-width:640px)" in STYLE or "@media(max-width:640px)" in STYLE, "the same width the page's phone layout begins at"
