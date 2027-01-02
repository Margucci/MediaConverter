"""Three small wordings of the pages (0.21.0).

What is tested: (1) the button that leaves the player says "Go back" whichever page the player was opened from; it
used to change to "Back to History" although it leads to the page the details were opened on, which can be the Queue,
Issues or Statistics page. (2) The details' fold "Source and file health" no longer puts "unknown" beside a real
verdict ("Healthy, unknown"): a source decoded on the GPU reports no decoding errors, which is no verdict. (3) Watched
folders shows the time of a folder's last scan in the short form every other list uses, not with seconds.
These are tests of the page's source. What each test checks is stated in its first line.
"""
import os

PAGE = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "app.js"), encoding="utf-8").read()


def test_the_players_button_says_go_back_and_leads_to_the_page_it_came_from():
    """What it tests: the button's text is set once and never changed to the name of a page; it still goes to the page the player was opened from."""
    assert 'E.backTo = h("button", { class: "quiet", id: "compare-back", onclick: () => { location.hash = c.from || "#history"; } }, "Go back");' in PAGE
    assert "E.backTo.textContent" not in PAGE and "Back to ${" not in PAGE and '"Back to ' not in PAGE
    assert 'if (!c.from) c.from = test ? "#tests" : "#history";' in PAGE, "opened by its address alone, it still leads somewhere sensible"


def test_unknown_is_not_listed_as_a_verdict_of_the_files_health():
    """What it tests: the fold's short line takes the verdicts of the health records and leaves "unknown" out; with nothing else it says how the file was decoded."""
    assert 'const verdicts = health.map(([, r]) => r.verdict && r.verdict !== "unknown" ? healthName(r.verdict) : null).filter(Boolean);' in PAGE
    assert 'verdicts.length ? [...new Set(verdicts)].join(", ") : d.decode ? "how the file was decoded" : ""' in PAGE


def test_watched_folders_show_the_last_scan_in_the_short_date_form():
    """What it tests: the last scan is written with the page's one date function (medium date, time to the minute), as History and Issues write theirs."""
    assert 'w.last_scan ? day(w.last_scan) : "never"' in PAGE and "new Date(w.last_scan * 1000).toLocaleString()" not in PAGE
    assert 'const day = (ts) => new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });' in PAGE
