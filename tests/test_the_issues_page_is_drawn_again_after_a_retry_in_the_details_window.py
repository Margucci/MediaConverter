"""The Issues page is drawn again after a Retry pressed in the details window over it.

What is tested: a Retry clears the file's Issues entries (0.20.0). Pressed in the details window that was
opened from the Issues page, it emptied the page's list to have it read anew and asked for a refresh, but
the refresh draws only the Queue, History and Test bench pages by itself: the Issues page stood as it was,
with the cleared entries still listed, until another tab was opened and Issues again (the owner's
report; the count on the tab was right at once). The refresh now draws the Issues page whenever its
list has been emptied, and the page then reads it anew.

The page has no build step and no test runner of its own, so its own file is read here; the behaviour
was checked in a browser on the version before (entries stay) and this one (docs/testing.md). What each
test checks is stated in its first line.
"""
import os

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
REFRESH = PAGE[PAGE.index("async function refreshOnce() {"):PAGE.index("let refreshRun = null")]


def test_the_refresh_draws_the_issues_page_when_its_list_was_emptied():
    """What it tests: with Issues on screen and no list held, the refresh calls render(), whose drawing of the page reads the list."""
    assert 'if (state.view === "issues" && !state.issues) render();' in REFRESH
    view = PAGE[PAGE.index("function viewIssues() {"):PAGE.index("const reload = async () =>")]
    assert "if (!state.issues) {" in view and 'api("/issues").then((x) => { state.issues = x; })' in view
    assert ".finally(() => { state.issuesLoading = false; render(); })" in view, "drawn once more when the list is in"


def test_a_count_that_has_moved_still_reads_the_list_anew():
    """What it tests: the older rule stays: a list whose length differs from the count in the status is read again and drawn."""
    assert 'else if (state.view === "issues" && state.issues.issues.length !== state.status.issues) { state.issues = await api("/issues"); render(); }' in REFRESH
    assert REFRESH.index('!state.issues) render();') < REFRESH.index("state.issues.issues.length !== state.status.issues"), "no length is read of a list that is not there"


def test_the_issues_page_is_not_among_the_pages_the_refresh_draws_every_time():
    """What it tests: the reason for the fault stands: only Queue, History and the Test bench are drawn at each refresh, so Issues needs its own rule."""
    assert 'else if (["queue", "history", "tests"].includes(state.view) || first) render(); else renderHeader();' in REFRESH


def test_the_retry_in_the_details_window_empties_the_list_and_asks_for_a_refresh():
    """What it tests: the handler of the button in the details window sets the list aside, closes the window and refreshes, which now draws the page."""
    start = PAGE.index('id: "retry-job"')
    handler = PAGE[start:PAGE.index('}) }, "Retry");', start)]
    assert handler.index("state.issues = null;") < handler.index('$("#dialog").close();') < handler.index("refresh();")
