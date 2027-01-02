"""The Queue page keeps its height: three places that always stand, and a row of three lists (0.21.0).

What is tested: until 0.20.0 the page grew and shrank with the files in work and in line, by hundreds of pixels, and
everything below moved. Now Verify, Encode and Analyze each have a place from top to bottom that is always there (a
dashed box while no file is at that step) and that shares the height of the System panel; below them one row holds
"Waiting to be verified", "Waiting to encode" and "Recently finished", five lines each at a fixed height. The Memory
bar no longer folds its breakdown out (the box on hover, on keyboard focus and on a tap shows it), and the history
chart is always drawn: neither has a stored choice any more that could close it. Tested here: which place a file in
work takes (the page's own function, run with Node.js), the page's source and the style rules that hold the heights.
Not tested here: the drawing itself. It was looked at and measured in a browser at 3,040, 1,691 and 390 pixels wide,
with one file and with three in work and five waiting at each step (docs/testing.md).
What each test checks is stated in its first line.
"""
import json
import os
import re
import shutil
import subprocess

import pytest

from vc import worker

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(HERE, "web", "app.css"), encoding="utf-8").read()
node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed to run the page's functions")


def part(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


@node
def test_every_file_in_work_has_its_place_from_verify_down_to_analyze():
    """What it tests: a file being verified or finalized stands at Verify, one that encodes at Encode, one that is analyzed or sampled at Analyze, in that order from the top; a place without a file is empty, and several files at one step share its place."""
    functions = part("const PLACES = [", "function viewQueue() {")
    script = """
      const job = (id, status) => ({ id, status });
      const show = (jobs) => placesOf(jobs).map((p) => [p.title, p.jobs.map((j) => j.id)]);
      console.log(JSON.stringify([show([job(1, "sampling"), job(2, "verifying"), job(3, "encoding")]), show([job(4, "encoding")]), show([]),
        show([job(5, "analyzing"), job(6, "finalizing"), job(7, "sampling"), job(8, "verifying")]), placesOf([]).map((p) => p.none)]));
    """
    ran = subprocess.run(["node", "-e", functions + script], capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stderr
    full, one, none, many, idle = json.loads(ran.stdout)
    assert full == [["Verify", [2]], ["Encode", [3]], ["Analyze", [1]]]
    assert one == [["Verify", []], ["Encode", [4]], ["Analyze", []]] and none == [["Verify", []], ["Encode", []], ["Analyze", []]]
    assert many == [["Verify", [6, 8]], ["Encode", []], ["Analyze", [5, 7]]]
    assert idle == ["No file is being verified", "No file is being encoded", "No file is being analyzed"]
    from vc.db import ACTIVE
    assert sorted(s for _, _, _, statuses in re.findall(r'\["(\w+)", "(\w+)", "([^"]+)", \[([^\]]+)\]\]', functions) for s in re.findall(r'"(\w+)"', statuses)) == sorted(ACTIVE), "no step of a job in work is without a place"


def test_a_place_without_a_file_is_a_box_that_says_so_and_the_places_share_the_system_panels_height():
    """What it tests: the page draws a card for each file at a place and a dashed box with the place's name otherwise; the boxes grow evenly to the height of the row, which the System panel gives; why nothing starts (paused, prepared for an update) stands in the Analyze place."""
    queue = part("function viewQueue() {", "// Pages of a job list.")
    assert "const programs = placesOf(working).flatMap(({ key, title, none, jobs }) => (jobs.length" in queue
    assert "jobs.map((job) => programPanel(job, ++channel, st.settings, (st.paused || []).includes(job.id)))" in queue
    assert 'h("section", { class: "panel program strip idle", id: `place-${key}` }, h("div", { class: "line" }, h("span", { class: "label ch" }, title), h("span", { class: "msg" }, none + (key === "analyze" ? why : ""))))' in queue
    assert 'preparing ? ": none starts while the app is prepared for an update" : st.settings.paused ? ": the queue is paused" : ""' in queue
    assert ".worklist>.program{flex:1 1 0;justify-content:center}" in STYLE and ".strip.idle{border-style:dashed;background:none}" in STYLE
    assert "linePanel" not in PAGE and 'class: "panel block inline"' not in PAGE, "the list inside the column of cards is gone"


def test_the_three_lists_stand_in_one_row_at_the_height_of_five_lines():
    """What it tests: the two lists of waiting files and Recently finished are one grid row; each list body is 185 pixels (five lines of 37) whether it holds five files or none, and scrolls inside itself beyond that; the number of places in a line is the server's."""
    assert ".trio{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr) minmax(0,1.7fr);gap:14px}" in STYLE
    assert ".linerows{height:185px;overflow-y:auto}" in STYLE
    assert re.search(r"\.linerow\{[^}]*height:37px;box-sizing:border-box", STYLE)
    assert ".trio .recentlist{height:185px;margin-top:0}" in STYLE and re.search(r"\.trio button\.recentrow\{[^}]*height:37px;box-sizing:border-box", STYLE)
    assert ".linerows .empty,.trio .recentlist .empty{height:100%;" in STYLE, "an empty list is as high as a full one"
    lines = part("const LINE_MAX = 5;", "function gauge(label, value, pct) {")
    assert worker.ENCODE_QUEUE == worker.VERIFY_QUEUE == 5 and "`${title} · ${rows.length} of ${LINE_MAX}`" in lines
    assert 'rows.length ? rows.map(' in lines and ': h("div", { class: "empty" }, "No file is waiting")' in lines
    recent = part("function recentPanel() {", "// One click used to delete an entry")
    assert "if (!rows.length) return null;" not in recent and ': h("div", { class: "empty" }, "Nothing has finished yet.")' in recent, "the third list is there before anything has finished"
    assert "(max-width:1100px){.trio{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.trio>.recent{grid-column:1 / -1}}" in STYLE, "a narrow window: two lists, the third below"
    phone = STYLE[STYLE.index("  .trio{grid-template-columns:minmax(0,1fr);gap:10px}"):]
    assert ".linerows{height:auto;max-height:185px}" in phone[:200], "a phone stacks them and an empty list takes one line"


def test_a_waiting_file_opens_its_details_and_can_be_cancelled():
    """What it tests: a waiting file's name is a button that opens its details and is cut on one line with the whole name as tooltip; Cancel stays on one line and is for operators."""
    lines = part("const LINE_MAX = 5;", "function gauge(label, value, pct) {")
    assert 'h("button", { type: "button", class: "file mono", title: base(job.path), "aria-label": `Details of ${base(job.path)}`, onclick: () => showJob(job.id) },' in lines
    assert 'h("button", { need: "operator", type: "button", class: "linkbtn", "aria-label": `Cancel ${base(job.path)}`, onclick: guard(() => api(`/jobs/${job.id}/cancel`, "POST").then(refresh)) }, "Cancel")' in lines
    assert re.search(r"\.linerow button\.file\{[^}]*min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap", STYLE)
    assert re.search(r"button\.linkbtn\{[^}]*flex:none;white-space:nowrap", STYLE)
    assert "rows = jobs.filter((job) => job.detail.waiting === what).sort((a, b) => a.id - b.id)" in lines, "in the order they will be taken"


def test_recently_finished_shows_the_short_reason_below_a_very_wide_window():
    """What it tests: both forms of the reason are drawn, the whole sentence as tooltip; the style shows the short one (History's second filter) up to 2,400 pixels and the sentence above, in a wider column."""
    recent = part("function recentPanel() {", "// One click used to delete an entry")
    assert 'h("span", { class: "msg", title: job.message }, h("span", { class: "short" }, job.reason || job.message), h("span", { class: "full" }, job.message))' in recent
    assert 'h("span", { class: "file mono", title: base(job.path) }' in recent
    assert ".recentrow .short{display:none}" in STYLE
    assert "@media (min-width:641px) and (max-width:2400px){.trio .recentrow .short{display:inline}.trio .recentrow .full{display:none}}" in STYLE
    assert "grid-template-columns:minmax(0,1fr) 300px auto" in STYLE and "@media (min-width:2401px){.trio button.recentrow{grid-template-columns:minmax(0,1fr) 600px auto}}" in STYLE


def test_the_memory_bar_has_no_fold_and_its_breakdown_opens_on_hover_focus_and_tap():
    """What it tests: the Memory heading is plain text, the breakdown's lines are only in the box over the bar, and that box is shown by the pointer, by keyboard focus and by a tap (whose own mouse events afterwards must not close it); the stored choice of the old fold is not read."""
    memory = part("function memoryPanel(sys) {", "function sidePanel(st) {")
    assert 'id: "memory-fold"' not in PAGE and "memOpen" not in PAGE and '"vc-memory"' not in PAGE and 'id: "memory-lines"' not in PAGE
    assert 'h("span", { class: "label", style: "color:var(--text)" }, "Memory")' in memory
    assert 'h("div", { class: "tip memtip", id: "memory-breakdown", hidden: !state.memHover }' in memory
    assert "onmouseenter: byMouse(true), onmouseleave: byMouse(false), onfocus: show(true), onblur: show(false)," in memory
    assert 'onpointerup: (e) => { if (e.pointerType !== "mouse") { memTouched = Date.now(); show(tip.hidden)(); } } },' in memory
    assert "const byMouse = (on) => () => { if (Date.now() - memTouched > 800) show(on)(); };" in memory
    assert 'tabindex: 0, role: "img"' in memory and "free ${gb(m.free)}, ${gb(m.total)} installed" in memory, "the same figures for a screen reader"
    side = part("function sidePanel(st) {", "// The last files that finished, on the Queue page")
    assert "const memory = memoryPanel(sys);" in side and "memoryLines" not in side


def test_the_history_chart_is_always_drawn_and_keeps_its_three_ranges():
    """What it tests: the chart has no heading that hides it and no stored choice; the range buttons are always there, and the longer ranges are fetched whenever the Queue page is open."""
    side = part("function sidePanel(st) {", "// The last files that finished, on the Queue page")
    assert 'h("div", { class: "ranges", id: "chart-ranges" }, h("span", { class: "msg" }, "History"),' in side
    assert 'RANGES.map(([name, label]) => h("button", { class: name === range ? "solid small" : "quiet small"' in side
    assert "...(shown.length ? timeline(history, shown) : [])];" in side
    assert "chartOpen" not in PAGE and '"vc-chart"' not in PAGE and 'id: "chart-fold"' not in PAGE
    assert 'if (view === "queue" && state.sysRange !== "2m") {' in PAGE
    assert re.search(r'const RANGES = \[\["2m", "2 min"\], \["15m", "15 min"\], \["1h", "1 h"\]\]', PAGE)
