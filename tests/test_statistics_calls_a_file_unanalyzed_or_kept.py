"""Statistics calls a file the app has not looked at "Unanalyzed", and one it left alone "Kept".

What is tested: the Status ring named two of its states "Not looked at yet" and "Kept as is"; in a narrow
card the first took three lines. The owner asked for "Unanalyzed" and "Kept". The same two states are
named in the file list behind the ring (its Status column, its filter menu and the heading of a filtered
list), in the file's information panel and in the Library's own list, and each of those now uses the new
word, so one state has one name on every page. History's "Kept original" is another thing (the outcome
of one job) and keeps its name.

The page has no build step and no test runner of its own, so its own file is read here. What each test
checks is stated in its first line.
"""
import os
import re

ROOT = os.path.join(os.path.dirname(__file__), "..")
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
README = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()


def test_the_status_ring_and_the_file_list_use_the_new_words():
    """What it tests: the one table of state names that the ring, the list's column, its filter menu and its heading read from holds "Unanalyzed" and "Kept"."""
    assert 'const LIBRARY_STATE = { new: ["Unanalyzed", "var(--border)"], kept: ["Kept", "var(--accent)"], converted: ["Converted", "var(--ok)"],' in PAGE
    assert "name: LIBRARY_STATE[s.name][0]" in PAGE, "the ring"
    assert 'menu("status", "Status", c.status || [], (v) => (LIBRARY_STATE[v] || [v])[0])' in PAGE, "the list's filter menu"
    assert "LIBRARY_STATE[f.status][0]" in PAGE, "the list's Status column"


def test_the_library_list_uses_the_new_words():
    """What it tests: the badge beside a file in the Library's folder list says the same two words."""
    assert 'new: ["wait", "○ Unanalyzed"]' in PAGE and 'kept: ["skip", "■ Kept"]' in PAGE


def test_the_file_information_panel_uses_the_new_words():
    """What it tests: the panel of one file says "Kept: reason" in its history and that the file has not been analyzed."""
    assert "`Kept: ${r.category" in PAGE
    assert '"The app has not analyzed this file yet."' in PAGE


def test_the_old_words_are_gone_from_the_page_and_the_readme():
    """What it tests: neither older label is left on the page or in the README's feature list."""
    for text in (PAGE, README):
        assert not re.search(r"not looked at yet|kept as is", text, flags=re.I)
    assert "the status of every file: unanalyzed, kept, converted" in README


def test_the_outcome_of_a_job_keeps_its_own_name():
    """What it tests: "Kept original", the result of one job in History and on the Queue page, is not renamed."""
    assert "Kept original" in PAGE
