"""Choosing another location in the Library redraws the list (fault of 0.13.0, fixed in 0.13.1).

The fault: the page's general redraw leaves a page alone while a text box or a selector on it
holds the cursor, and the location selector holds it right after a location is chosen, so the
new location was loaded but the old folders stayed on screen.

What is tested, in the page's own file (the behaviour itself is checked in a browser before a
release, with a selector that really holds the cursor; docs/testing.md says so): opening a
folder draws the Library itself instead of leaving it to the general redraw; that drawing does
not ask what holds the cursor and puts the cursor back; the five-second refresh uses the same
drawing; the selector opens the chosen location.
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()


def body(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


def test_opening_a_folder_draws_the_library_whatever_holds_the_cursor():
    load = body("async function loadBrowse(path) {", "function redrawLibrary() {")
    assert 'if (state.view === "library" && !gated() && !("gate" in main.dataset)) { renderHeader(); redrawLibrary(); } else render();' in load
    assert load.index("state.browse = await api(browseUrl(path))") < load.index("redrawLibrary();"), "drawn after the folder was read"


def test_the_drawing_does_not_wait_for_the_cursor_and_puts_it_back():
    draw = body("function redrawLibrary() {", "const BROWSE_EVERY")
    assert "main.replaceChildren(...viewLibrary().filter(Boolean));" in draw
    assert "activeElement.tagName" not in draw and "return;" not in draw, "nothing here leaves the old list standing"
    assert "const id = document.activeElement && document.activeElement.id;" in draw and "again.focus()" in draw


def test_the_general_redraw_still_leaves_a_page_alone_under_the_cursor():
    render = body("function render() {", "async function refreshOnce() {")   # the refresh is refreshOnce since 0.15.1
    assert '["INPUT", "SELECT"].includes(active.tagName)) return;' in render, "typing in a settings box is not redrawn away"


def test_the_selector_opens_the_chosen_location_and_the_refresh_shares_the_drawing():
    assert 'h("select", { id: "libLocation", onchange: guard((ev) => loadBrowse(ev.target.value)) }' in PAGE
    refresh = body("async function refreshBrowse() {", "// What the Library's buttons act on")
    assert "redrawLibrary();" in refresh
