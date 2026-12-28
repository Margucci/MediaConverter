"""The Statistics panel "Why files were kept or failed" shows, on every bar, the number of files that bar's list holds.

What is tested: up to 0.15.0 the panel counted finished jobs under the label stored when each job ran, while
the list behind a bar showed library files by their latest record in today's words. So a bar could say 2
and open an empty list: a file that was tried again and waits; a file that was deleted; a file processed
twice; a result stored under "Other" that today has a name. The panel is now counted from the files
themselves, through the same filters as the list. Every reason has its own bar (the sixth and later were
summed into "Other reasons", which opened nothing), all bars have one width, and a list or a Statistics
page that fails to load, or takes long, says so in place. Every name and figure is made up. What each
test checks is stated in its first line.
"""
import os
import time

import pytest

from vc import api, catalog

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(HERE, "web", "app.css"), encoding="utf-8").read()
TRAITS = {"codec": "HEVC", "container": "MKV", "resolution": "1080p", "range": "SDR", "audio_format": "AAC"}
BELOW = "Predicted saving 3.0% is below the 10% threshold; original kept"
NO_SETTING = "No setting that meets the quality target saves enough; original kept"
HDR = "HDR is not converted (your setting); original kept"
FAILED = "Verification failed: frame count (made up)"
SHORT = "Shorter than 10 seconds; original kept"


def part(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


@pytest.fixture()
def library(client):
    """Twelve library files in two folders, with the cases that used to set a bar and its list apart."""
    c, media = client
    db = api.db
    root = str(media)
    path = lambda name: f"{root}/{name}"  # noqa: E731

    def record(name, outcome, reason="", checked=None):
        db._exec("INSERT INTO ledger(path, size, mtime, outcome, reason, version, checked) VALUES(?,?,?,?,?,?,?)",
                 (path(name), 1, 1.0, outcome, reason, "0.15.1", time.time() if checked is None else checked))

    def result(name, status, category):
        db.add_outcome(finished=time.time(), kind="convert", status=status, category=category, root=root, path=path(name), src_codec="h264",
                       width=1920, height=1080, hdr="sdr", content="live_action", duration=1500, source_size=1000, output_size=0)

    names = [f"Night Train/Episode {n:02d}.mkv" for n in range(1, 8)] + [f"Harbour Lights/Part {n}.mkv" for n in range(1, 6)]
    db.catalog_put([{"path": path(n), "size": 1000, "mtime": 1.0, "traits": dict(TRAITS), "facts": {}} for n in names])
    for n in (1, 2, 3):                                   # three files kept for a small saving
        record(f"Night Train/Episode {n:02d}.mkv", "kept", BELOW)
        result(f"Night Train/Episode {n:02d}.mkv", "skipped", "Saving below the minimum")
    record("Night Train/Episode 04.mkv", "kept", NO_SETTING)   # a result an older version stored under "Other"
    result("Night Train/Episode 04.mkv", "skipped", "Other")
    record("Night Train/Episode 05.mkv", "failed", FAILED)     # failed, then put back in line: it waits
    result("Night Train/Episode 05.mkv", "failed", "Verification failed")
    db._exec("INSERT INTO jobs(path, root, kind, status, created) VALUES(?,?,?,?,?)", (path("Night Train/Episode 05.mkv"), root, "convert", "queued", time.time()))
    record("Night Train/Episode 06.mkv", "failed", FAILED)     # failed and still so
    result("Night Train/Episode 06.mkv", "failed", "Verification failed")
    record("Night Train/Episode 07.mkv", "kept", HDR)          # processed twice with the same result
    result("Night Train/Episode 07.mkv", "skipped", "HDR left untouched")
    result("Night Train/Episode 07.mkv", "skipped", "HDR left untouched")
    record("Night Train/Episode 99.mkv", "failed", FAILED)     # failed, then deleted: no longer in the library scan
    result("Night Train/Episode 99.mkv", "failed", "Verification failed")
    record("Harbour Lights/Part 1.mkv", "kept", HDR)
    record("Harbour Lights/Part 2.mkv", "kept", SHORT)
    record("Harbour Lights/Part 3.mkv", "converted")
    record("Harbour Lights/Part 4.mkv", "kept", BELOW, checked=1000.0)   # decided long ago
    catalog.forget_cache()
    yield c, root
    catalog.forget_cache()


def bars(c, **params):
    found = c.get("/api/statistics", params=params).json()
    return found, {(r["status"], r["category"]): r["files"] for r in found["reasons"]}


def listed(c, status, category, since=0.0, folder=""):
    """What the page asks for when a bar is pressed: the bar's state and reason, the reset time and the chosen folder."""
    want = {"status": "failed" if status == "failed" else "kept", "reason": category, **({"since": since} if since else {}), **({"folder": folder} if folder else {})}
    return c.get("/api/library/files", params=want).json()["count"]


def test_every_bar_shows_the_number_of_files_in_its_list(library):
    """What it tests: for each bar the list it opens holds as many files as the bar says, and no bar is empty."""
    c, root = library
    found, shown = bars(c)
    assert shown == {("skipped", "Saving below the minimum"): 5, ("skipped", "HDR left untouched"): 2, ("skipped", "Too short"): 1, ("failed", "Verification failed"): 1}
    for (status, category), files in shown.items():
        assert files > 0 and listed(c, status, category, found["since"]) == files, (status, category)
    assert [r["files"] for r in found["reasons"]] == sorted((r["files"] for r in found["reasons"]), reverse=True), "most files first"


def test_a_file_that_waits_again_a_deleted_file_and_a_second_result_do_not_inflate_a_bar(library):
    """What it tests: of three failed results one file waits again and one is deleted, so the bar says 1; a file kept twice counts once."""
    c, root = library
    found, shown = bars(c)
    assert found["totals"]["failed"] == 3, "the totals at the top of the page still count the work that was done"
    assert shown[("failed", "Verification failed")] == 1
    assert shown[("skipped", "HDR left untouched")] == 2, "one file with two results and one with a record alone: two files"


def test_a_result_stored_under_another_label_counts_under_todays_name(library):
    """What it tests: the file whose result an older version stored as "Other" is in the bar its message is named by today, and no bar is called "Other"."""
    c, root = library
    found, shown = bars(c)
    assert ("skipped", "Other") not in shown and shown[("skipped", "Saving below the minimum")] == 5
    names = [f["name"] for f in c.get("/api/library/files", params={"status": "kept", "reason": "Saving below the minimum"}).json()["files"]]
    assert "Episode 04.mkv" in names


def test_the_bars_follow_the_chosen_folder_and_the_reset_as_their_lists_do(library):
    """What it tests: with a folder chosen, and after the counters were reset, each bar still equals its list; a file decided before the reset is in neither."""
    c, root = library
    folder = f"{root}/Harbour Lights"
    found, shown = bars(c, folder=folder)
    assert shown == {("skipped", "HDR left untouched"): 1, ("skipped", "Too short"): 1, ("skipped", "Saving below the minimum"): 1}
    for (status, category), files in shown.items():
        assert listed(c, status, category, found["since"], folder) == files
    api.db.set_meta("stats_since", 2000.0)   # as a reset of the counters stores it: Part 4 was decided at 1000
    catalog.forget_cache()
    found, shown = bars(c, folder=folder)
    assert found["since"] == 2000.0 and ("skipped", "Saving below the minimum") not in shown
    for (status, category), files in shown.items():
        assert listed(c, status, category, found["since"], folder) == files


def test_every_reason_is_a_bar_of_its_own_that_opens_its_list():
    """What it tests: the page draws one bar for each reason with a link to its list; nothing is cut after five and no "Other reasons" bar is made."""
    stats = part("function viewStats() {", "// ---------- side-by-side player ----------")
    assert "const reasons = st.reasons.map((r) => ({" in stats
    assert 'open: { status: r.status === "failed" ? "failed" : "kept", reason: r.category, since: st.since || "" } }));' in stats
    assert "Other reasons" not in PAGE and "st.reasons.slice(" not in PAGE


def test_a_bar_that_can_be_pressed_is_as_long_as_one_that_cannot():
    """What it tests: the pressable row reaches 6 px past the row on each side and is 12 px wider for it, so both kinds of row have one width for their bar."""
    assert ".hb button.hbrow{display:block;width:calc(100% + 12px);font-size:13px;padding:4px 6px;margin:-4px -6px;border-radius:3px}" in STYLE


def test_a_list_that_fails_or_takes_long_says_so_in_its_heading():
    """What it tests: the list page keeps the reason of a failed request and shows it with "Try again"; after five seconds it says it is still loading; a failed request is not only a passing message."""
    load = part("async function loadFilesList() {", "async function loadFilesInfo() {")
    assert 'u.failed = e.message || "the server did not answer";' in load and "toast(" not in load
    assert "setTimeout(() => { if (current() && u.loading) drawFilesHead(); }, SLOW_LOAD + 100);" in load
    head = part("function drawFilesHead() {", "function drawFilesFilters() {")
    assert "`This list could not be loaded: ${u.failed} `" in head and '"Try again"' in head and 'id: "files-again"' in head
    assert '"Still loading. The server is busy; the list appears by itself when the answer arrives."' in head
    assert "counts results" not in PAGE, "the note that the card and the list count differently is gone with the difference"


def test_the_statistics_page_loads_beside_the_refresh_and_says_when_it_fails():
    """What it tests: the Statistics figures are asked for outside the two-second refresh, one request at a time, and the page shows a failed or long load with "Try again" in place of an endless "Loading…"."""
    refresh = part("async function refreshOnce() {", "// One refresh runs at a time.")
    assert "if (Date.now() - state.statsAt > 15000) loadStats();" in refresh and "await api(statsUrl())" not in refresh
    load = part("function loadStats() {", "// What a page shows in place of data that is not there yet")
    assert "if (statsAsking) return;" in load and 'state.statsFailed = e.message || "the server did not answer";' in load
    panel = part("function loadingPanel(id, failed, since, again) {", "function viewStats() {")
    assert "`This could not be loaded: ${failed}`" in panel and '"Try again"' in panel and "Still loading after" in panel
    assert 'return [loadingPanel("stats-loading", state.statsFailed, statsAsking,' in PAGE
