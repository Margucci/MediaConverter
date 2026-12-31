"""A page that was open while the app was updated says so and offers to load again.

What is tested: a browser tab left open goes on running the page of the version before the update, so
what the new version changed on the pages is missing until the tab is loaded again, and nothing said so.
The owner's wish: a bar "Version X is installed. Reload".
  * the status the page asks for every two seconds states the running version;
  * the page learns its own version from the address of its script, into which the app writes it;
  * the bar is drawn above every page when the two differ, once, with a button that loads the page again,
    and never loads the page by itself.
The page has no test runner of its own, so its own file is read here; the bar was also seen in a browser
(docs/testing.md). What each test checks is stated in its first line.
"""
import os

from vc import __version__

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()


def test_the_status_states_the_running_version(client):
    """What it tests: /api/status carries the version of the app that answers."""
    c, _ = client
    assert c.get("/api/status").json()["version"] == __version__


def test_the_page_is_served_with_its_version_in_the_script_address(client):
    """What it tests: the page names its script as app.js?v=<version>, which is where the script reads its own version."""
    c, _ = client
    assert f'<script src="app.js?v={__version__}"></script>' in c.get("/").text
    assert 'new URL(document.currentScript.src).searchParams.get("v")' in PAGE


def test_the_bar_is_drawn_when_the_versions_differ_and_only_then():
    """What it tests: no bar while the versions agree or one is unknown; otherwise one bar above the page, with both versions and a Reload button; no reload without a click."""
    bar = PAGE[PAGE.index("function reloadBar(st) {"):PAGE.index("// One refresh asks for everything")]
    assert 'if (!running || !PAGE_VERSION || running === PAGE_VERSION) { if (bar) bar.remove(); return; }' in bar
    assert "if (bar) return;" in bar, "drawn once, not again at every refresh"
    assert '$("#main").before(' in bar, "above the page, so it shows on every tab and is not wiped when a page is drawn again"
    assert "`Version ${running} is installed. `" in bar and "`This page is still the one of version ${PAGE_VERSION}. `" in bar
    assert 'id: "reload-now", onclick: () => location.reload() }, "Reload")' in bar
    assert PAGE.count("location.reload()") == bar.count("location.reload()") == 1, "the page loads again only at that click"
    refresh = PAGE[PAGE.index("async function refreshOnce() {"):]
    assert "reloadBar(state.status);" in refresh[:refresh.index("} catch (e)")], "asked at every refresh, on every page"
