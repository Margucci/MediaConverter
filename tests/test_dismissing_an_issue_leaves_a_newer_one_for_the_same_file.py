"""Dismissing an Issues entry does not remove a newer one that took its place.

What is tested: there is one entry per file and kind, and a later run of the file writes it anew
under the same number. The owner ran a file again with the Issues page open: the new warning
replaced last night's entry, a press on Dismiss beside the old line reached the new entry, and the
warning was gone before anyone had seen it. The page now names each entry it dismisses together
with the time the entry was found, as the page shows it. An entry that was found again since then
stays listed, and the answer says how many did, so the page can say so. A request without such
times works as before. The page has no test runner of its own, so its file is read here. Every name
is made up. What each test checks is stated in its first line.
"""
import os
import time

from vc import api, issues

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
VIEW = PAGE[PAGE.index("function viewIssues() {"):PAGE.index('"Dismiss all") : null)),')]


def found(db, media, name, message, job, kind="sampling_fallback", severity="warning"):
    path = str(media / "Night Train" / name)
    issues.record(db, {"path": path, "id": job, "kind": "convert"}, kind, message, severity=severity)
    return path


def shown(c):
    """The open entries as the page has them: {id: entry}."""
    return {x["id"]: x for x in c.get("/api/issues").json()["issues"]}


def dismiss(c, entries):
    return c.post("/api/issues/dismiss", json={"ids": [x["id"] for x in entries], "shown": {str(x["id"]): x["created"] for x in entries}}).json()


def test_an_entry_found_again_after_the_page_was_drawn_stays_listed(client):
    """What it tests: the page shows last night's entry, the file is run again and the entry is written anew, then Dismiss is pressed on the old line: the new entry stays, and the answer names one newer entry."""
    c, media = client
    found(api.db, media, "Episode 01.mkv", "last night's run", job=1)
    page = shown(c)
    time.sleep(0.02)
    found(api.db, media, "Episode 01.mkv", "today's run", job=2)
    assert dismiss(c, list(page.values())) == {"dismissed": 0, "newer": 1}
    still = list(shown(c).values())
    assert [(x["message"], x["job"]) for x in still] == [("today's run", 2)] and c.get("/api/status").json()["issues"] == 1
    assert dismiss(c, still) == {"dismissed": 1, "newer": 0}, "seen now: the same press removes it"
    assert shown(c) == {}


def test_entries_that_did_not_change_are_dismissed_as_before(client):
    """What it tests: with three entries shown and one of them found again since, "Dismiss all" removes the two that are as shown and leaves the new one."""
    c, media = client
    for n in (1, 2, 3):
        found(api.db, media, f"Episode {n:02d}.mkv", "as shown", job=n)
    page = shown(c)
    time.sleep(0.02)
    again = found(api.db, media, "Episode 02.mkv", "found again", job=9)
    assert dismiss(c, list(page.values())) == {"dismissed": 2, "newer": 1}
    assert [(x["path"], x["message"]) for x in shown(c).values()] == [(again, "found again")]


def test_an_entry_that_came_after_the_page_was_drawn_is_not_touched_by_dismiss_all(client):
    """What it tests: "Dismiss all" names what the page showed, so an entry of another file that arrived afterwards stays listed."""
    c, media = client
    found(api.db, media, "Episode 01.mkv", "as shown", job=1)
    page = shown(c)
    late = found(api.db, media, "Episode 05.mkv", "arrived later", job=5)
    assert dismiss(c, list(page.values())) == {"dismissed": 1, "newer": 0}
    assert [x["path"] for x in shown(c).values()] == [late]


def test_the_time_survives_the_way_to_the_page_and_back(client):
    """What it tests: the time an entry was found comes back from the page as the same number, so an unchanged entry is always recognised."""
    c, media = client
    for n in range(1, 41):
        found(api.db, media, f"Episode {n:02d}.mkv", "as shown", job=n)
    assert dismiss(c, list(shown(c).values())) == {"dismissed": 40, "newer": 0}


def test_a_request_without_times_works_as_before(client):
    """What it tests: numbers alone dismiss those entries whatever their time, an empty request dismisses every open entry, and both answer with the count alone."""
    c, media = client
    for n in (1, 2, 3):
        found(api.db, media, f"Episode {n:02d}.mkv", "as shown", job=n)
    first = next(iter(shown(c)))
    assert c.post("/api/issues/dismiss", json={"ids": [first]}).json() == {"dismissed": 1}
    assert c.post("/api/issues/dismiss", json={}).json() == {"dismissed": 2}


def test_the_page_names_what_it_showed_at_all_three_buttons():
    """What it tests: the button of a row, "Dismiss these" and "Dismiss all" all go through one helper that sends each entry's number with the time the page shows, and the page says when an entry stayed."""
    assert 'const done = await api("/issues/dismiss", "POST", { ids: entries.map((x) => x.id), shown: Object.fromEntries(entries.map((x) => [x.id, x.created])) });' in VIEW
    assert "onclick: guard(() => dismiss([x])) }, \"Dismiss\")" in VIEW
    assert "await dismiss(mine);" in VIEW and "await dismiss(list);" in VIEW
    assert VIEW.count('api("/issues/dismiss"') == 1, "no button dismisses by number alone or without a list"
    assert "found again after this page was drawn" in VIEW
