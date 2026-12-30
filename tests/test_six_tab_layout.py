"""The six-tab layout of 0.14.0: the tab order, where the moved pages went, and the wording that changed.

What is tested: the tab bar reads Queue, History, Issues, Statistics, Library, Test bench (hidden unless
Development mode is on), Settings; an address of a page that moved leads to its new place (Watch folders is the
Library's view "Watched folders", About is the last page of Settings); the settings pages that were merged still answer to
their old addresses; the header says "N in work" and has one Account menu; the settings menu shows only how many
settings differ from the defaults; the Issues page opens with one line and keeps the rest behind "More".
The page has no build step and no test runner of its own, so its own files are read here.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
read = lambda *parts: open(os.path.join(ROOT, *parts), encoding="utf-8").read()  # noqa: E731
PAGE, HTML, STYLE = read("web", "app.js"), read("web", "index.html"), read("web", "app.css")


def test_the_tab_bar_has_six_tabs_in_the_chosen_order():
    tabs = re.findall(r'<a href="#(\w+)" data-view="(\w+)"( hidden)?>([^<]+)', HTML)
    assert [(view, bool(hidden), text) for _, view, hidden, text in tabs] == [
        ("queue", False, "Queue"), ("history", False, "History"), ("issues", False, "Issues"), ("stats", False, "Statistics"),
        ("library", False, "Library"), ("tests", True, "Test bench"), ("settings", False, "Settings")]
    assert all(address == view for address, view, _, _ in tabs)


def test_addresses_of_pages_that_moved_lead_to_their_new_place():
    assert 'const MOVED = { watch: "library/watched", about: "settings/about" };' in PAGE
    route = PAGE[PAGE.index("function route() {"):PAGE.index('window.addEventListener("hashchange", route);')]
    assert 'if (MOVED[view]) { location.replace("#" + MOVED[view]); return; }' in route, "Back must not land on the old address again"
    assert 'state.libraryView = page === "watched" ? "watched" : "folders"' in route
    views = PAGE[PAGE.index("const VIEWS = {"):PAGE.index("const MOVED")]
    assert "watch:" not in views and "about:" not in views, "the two pages are no longer pages of their own"
    # The list of all files keeps its address (#files?…), is a view of the Library, and lights the Library tab.
    assert 'state.view === "files" && a.dataset.view === "library"' in PAGE
    assert 'tab("folders", "#library", "Folders"), tab("files", "#files", "All files"), tab("watched", "#library/watched", "Watched folders")' in PAGE


def test_merged_settings_pages_answer_to_their_old_addresses():
    pages = PAGE[PAGE.index("const SETTINGS_PAGES = ["):PAGE.index("const SETTINGS_ALIAS")]
    assert re.findall(r'\{ id: "(\w+)", title: "([^"]+)"', pages) == [
        ("common", "General"), ("quality", "Quality and files"), ("hardware", "Hardware and storage"), ("users", "Users"),
        ("backup", "App backup"), ("system", "System"), ("about", "About")]   # "App backup" is new in 0.16.0
    assert 'const SETTINGS_ALIAS = { general: "common", files: "quality", storage: "hardware" };' in PAGE
    assert 'state.settingsPage = SETTINGS_ALIAS[page] || page || "common"' in PAGE
    assert '["Savings and audio", ["min_savings_pct", "audio_mode"]]' in pages and '["Speed", ["cpu_limit_pct", "concurrency", "queue_order"]]' in pages
    # Every link inside the page points at a page that exists.
    for target in set(re.findall(r'#settings/(\w+)', PAGE)) - {"$"}:
        assert target in ("common", "quality", "hardware", "users", "backup", "system", "about"), target


def test_about_is_inside_settings_and_the_exports_are_under_system():
    assert "function viewAbout" not in PAGE and "function aboutPanels() {" in PAGE
    system = PAGE[PAGE.index('else if (page.id === "system") {'):PAGE.index('else if (page.id === "hardware")')]
    assert "exportPanel()" in system and "updatePanel(" in system and "resetPanel()" in system
    exports = PAGE[PAGE.index("function exportPanel() {"):PAGE.index("// ---------- app backup ----------")]
    for label in ("Export logs", "Export redacted logs"):
        assert f'"{label}"' in exports
    # Since 0.16.0 the settings are exported and imported on the page "App backup", as "Export data" and "Import data".
    assert '"Export settings"' not in PAGE and '"Import settings"' not in PAGE and 'href: "#settings/backup"' in exports
    backup = PAGE[PAGE.index("// ---------- app backup ----------"):PAGE.index("// ---------- settings import ----------")]
    assert '"Export data…"' in backup and '"Import data…"' in backup
    assert "logPanel()" in exports
    about = PAGE[PAGE.index("function aboutPanels() {"):PAGE.index("function exportPanel() {")]
    assert '"Included software"' in about and '"Changelog"' in about and "Export" not in about


def test_the_header_is_one_line_with_n_in_work_and_one_account_menu():
    header = PAGE[PAGE.index("function renderHeader() {"):PAGE.index("// ---------- queue view ----------")]
    assert "`${active} in work${held ?" in header and "encode${" not in header, 'the header says "N in work", not "N encodes"'
    assert 'menuButton("Account ▾", [' in header and '"Password")' in header and '"Sign out")' in header
    assert ".top{display:flex;flex-wrap:nowrap" in STYLE, "the header is one line on a desktop screen"
    assert "@media (max-width:640px)" in STYLE and ".nav{flex:1 1 auto;min-width:0;display:flex;flex-wrap:nowrap" in STYLE and "overflow-x:auto" in STYLE, "on a phone the tabs are one row that scrolls sideways"


def test_the_settings_menu_shows_only_what_differs_from_the_defaults():
    menu = PAGE[PAGE.index('const menu = h("nav", { class: "panel setmenu"'):PAGE.index("  let body;\n  if (page.id === \"users\")")]
    assert "`${differ} changed`" in menu and '"cnt"' not in menu and "keys.length" not in menu


def test_the_issues_page_opens_with_one_line():
    issues = PAGE[PAGE.index("function viewIssues() {"):PAGE.index("// ---------- library ----------")]
    intro = issues[issues.index('class: "msg issuesintro"'):]
    first = intro[intro.index('"Files whose result'):intro.index('h("details"')]
    assert len(first.split()) < 40, "the introduction is one or two short sentences"
    assert 'h("summary", {}, "More")' in intro and "is not listed" in intro, "the rest is still there, behind More"
