"""History can be filtered by name and by status, and sorted by status, over the whole list.

What is tested: the owner asked for "a way to filter by name and also sort and filter by status" on
the History page. History is sent in pages, so the server does the narrowing and the ordering: a
match on a later page must be found, the total must be the number of matches, and the pages must
follow the chosen order. `GET /api/jobs?view=history` takes `name` (text the file's path must
contain, letters as typed), `status` (one or more of done, skipped, failed, cancelled) and
`sort=status` (failed first, then kept, cancelled, converted; newest first in each). The answer
carries "all", the number of entries without the filters, for "12 of 340 entries". The queue's list is
not affected. The page's part is read from web/app.js (no browser in the test run); the browser check
is in docs/testing.md. What each test checks is stated in its first line.
"""
import os

import pytest

from vc import api

APP_JS = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
URL = "/api/jobs?view=history&paged=1"


@pytest.fixture()
def history(client):
    """Forty finished jobs in two folders, the newest last: ten of each status. Returns (client, media folder)."""
    c, media = client
    order = ["done", "skipped", "failed", "cancelled"]
    for n in range(40):
        folder = media / ("Night Train" if n % 2 else "Harbour Lights")
        folder.mkdir(exist_ok=True)
        path = folder / f"Episode {n + 1:02d}.mkv"
        path.write_bytes(b"x" * 16)
        job_id = api.db.add_job(str(path), root=str(media), force=True)
        api.db.update_job(job_id, status=order[n % 4], message="", finished=1000.0 + n)
    return c, media


def names(found):
    return [os.path.basename(j["path"]) for j in found["items"]]


def test_without_filters_history_is_as_before(history):
    """What it tests: newest first, every finished job counted, and "all" equal to the total."""
    c, _ = history
    found = c.get(URL + "&limit=10").json()
    assert found["total"] == found["all"] == 40 and names(found)[:2] == ["Episode 40.mkv", "Episode 39.mkv"]


def test_a_name_is_found_on_any_page(history):
    """What it tests: with ten entries a page, a file that would be on the last page is found, and the total is the number of matches."""
    c, _ = history
    found = c.get(URL + "&limit=10&name=Episode 03").json()
    assert names(found) == ["Episode 03.mkv"] and found["total"] == 1 and found["all"] == 40


def test_the_name_also_matches_the_folder_and_ignores_case(history):
    """What it tests: text from the folder's name narrows the list to that folder's twenty files, in any letter case."""
    c, _ = history
    found = c.get(URL + "&limit=200&name=night train").json()
    assert found["total"] == 20 and all("Night Train" in j["path"] for j in found["items"])


def test_percent_and_underscore_are_letters_not_wildcards(history):
    """What it tests: "%" and "_" match only themselves, so neither lists every entry."""
    c, media = history
    odd = media / "100%_done.mkv"
    odd.write_bytes(b"x")
    job_id = api.db.add_job(str(odd), root=str(media), force=True)
    api.db.update_job(job_id, status="done", finished=5000.0)
    assert names(c.get(URL + "&name=%25").json()) == ["100%_done.mkv"]
    assert names(c.get(URL + "&name=%25_d").json()) == ["100%_done.mkv"]
    assert c.get(URL + "&name=Episode_0").json()["total"] == 0


@pytest.mark.parametrize("status, count", [("failed", 10), ("skipped", 10), ("done", 10), ("cancelled", 10), ("failed,skipped", 20)])
def test_a_status_narrows_the_list(history, status, count):
    """What it tests: only entries with the chosen status, or statuses, are listed and counted."""
    c, _ = history
    found = c.get(URL + f"&limit=200&status={status}").json()
    assert found["total"] == count == len(found["items"]) and {j["status"] for j in found["items"]} == set(status.split(",")) and found["all"] == 40


def test_name_and_status_work_together_and_pages_follow(history):
    """What it tests: both filters at once, and the second page of the result continues where the first ended."""
    c, _ = history
    first = c.get(URL + "&limit=3&name=Harbour&status=done").json()
    second = c.get(URL + "&limit=3&offset=3&name=Harbour&status=done").json()
    assert first["total"] == second["total"] == 10
    assert names(first) + names(second) == [f"Episode {n:02d}.mkv" for n in (37, 33, 29, 25, 21, 17)]


def test_sorted_by_status_failed_files_come_first_over_all_pages(history):
    """What it tests: with ten a page, page one is all failed, page two all kept, then cancelled, then converted; newest first within each."""
    c, _ = history
    pages = [c.get(URL + f"&limit=10&offset={at}&sort=status").json() for at in (0, 10, 20, 30)]
    assert [{j["status"] for j in page["items"]} for page in pages] == [{"failed"}, {"skipped"}, {"cancelled"}, {"done"}]
    assert names(pages[0])[:3] == ["Episode 39.mkv", "Episode 35.mkv", "Episode 31.mkv"]


def test_a_wrong_status_or_sort_is_refused(history):
    """What it tests: a status that History does not hold, and an unknown order, answer 400 instead of an empty or misleading list."""
    c, _ = history
    assert c.get(URL + "&status=queued").status_code == 400 and c.get(URL + "&status=done,nonsense").status_code == 400
    assert c.get(URL + "&sort=size").status_code == 400


def test_the_queue_list_is_not_affected(history):
    """What it tests: the same words on the queue's list change nothing there."""
    c, media = history
    waiting = media / "Episode 99.mkv"
    waiting.write_bytes(b"x")
    api.db.add_job(str(waiting), root=str(media), force=True)
    found = c.get("/api/jobs?view=queue&paged=1&name=nothing like it&status=failed&sort=status").json()
    assert names(found) == ["Episode 99.mkv"] and "all" not in found


def test_a_viewer_can_filter_too(history):
    """What it tests: reading History with filters needs no more than the viewer role."""
    c, _ = history
    from test_auth import member
    assert member(c, "watcher", "viewer").get(URL + "&status=failed").json()["total"] == 10


# the page ---------------------------------------------------------------------------------------
def test_the_page_sends_its_filters_with_every_page_of_history():
    """What it tests: the name, the status and the order are part of the address History is fetched from, so the pager and the 2-second refresh keep them."""
    # Since 0.15.0 the filters (name, status and the second filter) are one string, shared with "Clear these".
    assert 'const histFilter = () => `name=${encodeURIComponent(state.hist.name.trim())}&status=${state.hist.status}&sub=${encodeURIComponent(state.hist.sub)}`;' in APP_JS
    assert 'const histQuery = () => `&${histFilter()}&sort=${state.hist.sort}`;' in APP_JS
    assert '${view === "history" ? histQuery() : ""}`;' in APP_JS


def test_the_page_has_a_name_box_a_status_choice_and_a_sort_choice():
    """What it tests: the three controls exist with their labels, and the status choice offers every status History holds."""
    view = APP_JS[APP_JS.index("function viewHistory() {"):APP_JS.index("// ---------- test bench ----------")]
    assert 'id: "histName"' in view and 'pick("status", "histStatus", "Status", HIST_STATUS)' in view and 'pick("sort", "histSort", "Sort", HIST_SORT)' in view
    assert 'const HIST_STATUS = [["", "All statuses"], ["done", "Converted or checked"], ["skipped", "Kept original"], ["failed", "Failed"], ["cancelled", "Cancelled"]];' in APP_JS
    assert 'const HIST_SORT = [["", "Newest first"], ["status", "By status"]];' in APP_JS


def test_a_new_filter_starts_at_the_first_page_and_draws_the_list_itself():
    """What it tests: applying a filter goes back to page one and replaces the list in place, because the general redraw leaves a page alone while the name box holds the cursor."""
    apply = APP_JS[APP_JS.index("function histRedraw() {"):APP_JS.index("function viewHistory() {")]
    assert "state.pageAt.history = 0;" in apply and 'list.replaceChildren(...historyList().filter(Boolean))' in apply
    assert "asked !== histAsked" in apply, "an answer overtaken by a newer request is dropped"
    assert "if (!histRedraw()) render();" in apply
    view = APP_JS[APP_JS.index("function viewHistory() {"):APP_JS.index("// ---------- test bench ----------")]
    assert "state.hist[key] = e.target.value; await histApply();" in view, "a choice draws the list without giving up the cursor, so the arrow keys step on"


def test_the_list_stays_current_while_a_filter_control_holds_the_cursor():
    """What it tests: the 2-second refresh draws History's list in place when its name box or a choice holds the cursor, instead of leaving the page alone."""
    assert '["histName", "histStatus", "histSort", "histSub"].includes(document.activeElement.id) && histRedraw()) renderHeader();' in APP_JS


def test_the_count_says_how_many_of_how_many():
    """What it tests: with a filter on, the heading reads "N of M entries", and an empty result says so instead of "Nothing has finished yet"."""
    assert "`History · ${state.jobsTotal.toLocaleString()} of ${state.jobsAll.toLocaleString()} entries`" in APP_JS
    assert '"No entry matches. Change the name, the status or the sub-status above."' in APP_JS
