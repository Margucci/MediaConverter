""""Install steps" and "What changed" in the update notice of the Queue page stay open once they are opened.

What is tested: the Queue page is drawn again every two seconds, and the notice's two folds were built closed
each time, so an opened fold shut within a second or two. Whether a fold is open is now kept in the page's
state and written back when it is toggled. These are tests of the page's source; that a fold stays open across
several refreshes was checked in a browser (docs/testing.md). What each test checks is stated in its first line.
"""
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()


def part(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


def test_both_folds_of_the_notice_remember_that_they_are_open():
    """What it tests: the notice builds both folds through keptFold, each under its own name."""
    notice = part("function updateNotices(st) {", "function viewQueue() {")
    assert 'keptFold("notice-changes", "What changed", whatChanged(n))' in notice
    assert 'keptFold("notice-steps", "Install steps", installSteps(u.image))' in notice
    assert 'h("details"' not in notice, "no fold of the notice is built without its remembered state"


def test_a_kept_fold_is_built_open_when_it_was_opened_and_notes_every_toggle():
    """What it tests: keptFold reads the open state from the page's state when it builds the fold and writes it when the fold is toggled."""
    fold = part("function keptFold(key, title, ...inside) {", "// On the Queue page. The state of a preparation")
    assert "const open = state.foldOpen || (state.foldOpen = {});" in fold
    assert "open: !!open[key], ontoggle: (e) => { open[key] = e.target.open; }" in fold


def test_no_other_fold_is_built_closed_on_a_page_that_is_drawn_every_two_seconds():
    """What it tests: on the Queue, History and Test bench pages every fold either remembers its state or is not there; the plain folds left are on pages the refresh does not redraw."""
    for start, end in (("function viewQueue() {", "// Pages of a job list."), ("function sidePanel(", "function recentPanel() {"),
                       ("function recentPanel() {", "// History's table."), ("function updateNotices(st) {", "function viewQueue() {")):
        assert 'h("details"' not in part(start, end), start
    begin = PAGE.index("function viewTests() {")
    folds = [line for line in PAGE[begin:PAGE.index("\n// ----------", begin)].splitlines() if 'h("details"' in line]
    assert len(folds) == 2, "the Test bench page has two folds"
    for line in folds:
        assert "ontoggle" in line, line.strip()[:120]
