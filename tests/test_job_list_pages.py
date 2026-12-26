"""Pages of the Queue's Rundown and of the History.

What is tested: GET /api/jobs with `paged` answers one page and the total, in the order the list
is shown (files in work first, then the waiting ones in queue order), so a queue of thousands is
never sent whole. Without `paged` the answer is the plain list as before.
No ffmpeg is needed. What each test checks is stated in its first line.
"""
import pytest


@pytest.fixture()
def queue(client):
    c, media = client
    from vc import api
    ids = []
    for n in range(1, 61):
        path = media / "Night Train" / f"Episode {n:02d}.mkv"
        path.write_bytes(b"x")
        ids.append(api.db.add_job(str(path), root=str(media)))
    api.db.update_job(ids[30], status="encoding")       # one in work: it leads the list
    for job_id in ids[50:]:
        api.db.update_job(job_id, status="done")        # ten finished: they belong to the History
    return c, ids


def test_a_page_and_the_total(queue):
    """What it tests: 50 files wait or are in work; page 2 at 25 a page holds the last 25 of them, and the total is 50 on every page."""
    c, ids = queue
    first = c.get("/api/jobs", params={"view": "queue", "paged": 1, "limit": 25, "offset": 0}).json()
    second = c.get("/api/jobs", params={"view": "queue", "paged": 1, "limit": 25, "offset": 25}).json()
    assert (first["total"], first["limit"], first["offset"]) == (50, 25, 0) and second["total"] == 50
    assert len(first["items"]) == 25 and len(second["items"]) == 25
    assert first["items"][0]["id"] == ids[30], "the file in work comes first"
    shown = [j["id"] for j in first["items"] + second["items"]]
    assert sorted(shown) == sorted(ids[:50]) and len(set(shown)) == 50, "every file once, none from the History"
    assert shown[1:] == [i for i in ids[:50] if i != ids[30]], "the waiting files in the order they were added"


def test_each_offered_page_size_is_served(queue):
    """What it tests: the sizes the page offers (10, 25, 50, 100, 150, 200) each return that many rows or all there are."""
    c, _ = queue
    for size in (10, 25, 50, 100, 150, 200):
        found = c.get("/api/jobs", params={"view": "queue", "paged": 1, "limit": size}).json()
        assert len(found["items"]) == min(size, 50) and found["total"] == 50


def test_a_page_past_the_end_is_empty_and_still_says_the_total(queue):
    """What it tests: after the queue got shorter the page's old offset gives no rows and the total, so the page can step back."""
    c, _ = queue
    found = c.get("/api/jobs", params={"view": "queue", "paged": 1, "limit": 25, "offset": 500}).json()
    assert found["items"] == [] and found["total"] == 50


def test_the_history_is_paged_the_same_way(queue):
    """What it tests: the ten finished files are counted and paged apart from the queue."""
    c, ids = queue
    found = c.get("/api/jobs", params={"view": "history", "paged": 1, "limit": 10, "offset": 0}).json()
    assert found["total"] == 10 and sorted(j["id"] for j in found["items"]) == ids[50:]


def test_without_paged_the_answer_is_the_plain_list(queue):
    """What it tests: a caller that does not ask for pages gets the list alone, up to 200 as before."""
    c, _ = queue
    plain = c.get("/api/jobs", params={"view": "queue"}).json()
    assert isinstance(plain, list) and len(plain) == 50


def test_odd_numbers_do_not_break_the_list(queue):
    """What it tests: a limit of 0, a negative offset and a limit over the cap are brought into range."""
    c, _ = queue
    assert len(c.get("/api/jobs", params={"view": "queue", "paged": 1, "limit": 0, "offset": -5}).json()["items"]) == 1
    assert c.get("/api/jobs", params={"view": "queue", "paged": 1, "limit": 99999}).json()["limit"] == 1000
