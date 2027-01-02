"""Page changes of 0.13.0 that have no server side: checked in the page's own files.

What is tested: the two records carry their clearer names everywhere a person reads them
("Files already processed", "Learned quality settings") and the old names are gone from the
page, the README and the docs; the Statistics ring legends show a figure in brackets after
the share (the file count, and since 0.16.0 the size when the page counts by size); the History page no longer builds or fetches the "Space saved" panel; the
Library page has the location selector, the select-all box and the five-second refresh; the two
new settings are on a settings page with a short line each.
"""
import os
import re

from vc import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
read = lambda *parts: open(os.path.join(ROOT, *parts), encoding="utf-8").read()  # noqa: E731
PAGE = read("web", "app.js")


def test_the_two_records_have_their_clearer_names_everywhere():
    assert "Files already processed:" in PAGE and "Learned quality settings ·" in PAGE and "Reset learned quality settings" in PAGE
    texts = {"web/app.js": PAGE, "README.md": read("README.md"), **{f"docs/{n}": read("docs", n) for n in os.listdir(os.path.join(ROOT, "docs")) if n.endswith(".md")}}
    for name, text in texts.items():
        for old in ("Analysis record", "analysis record", "Learned data", "Reset learned data", "Learned from earlier files"):
            assert old not in text, f"{name} still says {old!r}"
    # Each name comes with a line that says what it is.
    assert "The app remembers every file it has looked at" in PAGE and "A new file's quality search starts at the level that similar earlier files needed" in PAGE


def test_ring_legends_show_the_file_count_after_the_share():
    # Since 0.16.0, by the owner's wish, the brackets hold the size when the page counts by size (tests/test_statistics_by_size.py).
    # Since 0.22.0, by the owner's pick of a layout whose lines never split, the share and the figure stand in columns of their own, without brackets.
    assert 'h("span", { class: "pc" }, share(value(p), total)), h("span", { class: "sz" }, figure(p))' in PAGE, 'the legend reads like "27%   7,564"'
    assert "p.files.toLocaleString()" in PAGE[PAGE.index("const figure = (p) =>"):PAGE.index('h("span", { class: "sz" }, figure(p))')], "the count is files when the page counts files"


def test_history_has_no_space_saved_panel():
    assert "savingsPanel" not in PAGE and 'api("/savings")' not in PAGE
    history = PAGE[PAGE.index("function viewHistory() {"):PAGE.index("// ---------- test bench ----------")]
    assert "Space saved" not in history and "state.savings" not in PAGE, "the Statistics page keeps its own figure; History has none"


def test_the_library_page_has_the_selector_the_select_all_box_and_the_refresh():
    for part in ('id: "libLocation"', 'id: "libAll"', "BROWSE_EVERY = 5000", "refreshBrowse()", 'id: "delsel"', "locationNotices()"):
        assert part in PAGE, part
    assert re.search(r'state\.view === "library".{0,120}BROWSE_EVERY', PAGE), "only while the Library page is the one shown"


def test_the_new_settings_have_a_field_a_page_and_a_short_line():
    for key in ("backup_days", "min_free_gb"):
        assert key in config.DEFAULTS and config.DEFAULTS[key] == 0 and key in config.RANGES
        assert f'["{key}", "' in PAGE and re.search(rf"\n  {key}: \[", PAGE), key
    # Since 0.14.0 the two are on the merged page "Hardware and storage" (the address #settings/storage still opens it).
    assert '["Backups and free space", ["backup_days", "min_free_gb"]]' in PAGE and 'storage: "hardware"' in PAGE
