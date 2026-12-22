"""The Issues list: what is on it, who may dismiss, how an entry leaves, and the redacted export.

What each test checks is stated in its first line.
"""
import json

from fastapi.testclient import TestClient

from conftest import sign_in
from vc import issues


def member(c, name, role):
    assert c.post("/api/users", json={"username": name, "password": "temporary pass 1", "role": role}).status_code == 200
    who = TestClient(c.app)
    sign_in(who, name, "temporary pass 1")
    assert who.post("/api/auth/password", json={"current": "temporary pass 1", "new": "a long enough password"}).status_code == 200
    return who


def add(db, media, name, kind, message="what happened", job=1, **data):
    path = str(media / "Night Train" / name)
    issues.record(db, {"path": path, "id": job, "kind": "test"}, kind, message, data)
    return path


def test_entries_are_counted_listed_and_described(client):
    """What it tests: the count the tab shows, the list behind it, and that each entry says what kind it is and why."""
    c, media = client
    from vc import api
    assert c.get("/api/status").json()["issues"] == 0 and c.get("/api/issues").json()["issues"] == []
    path = add(api.db, media, "Episode 03.mkv", "ceiling", "The encoder reached a bitrate ceiling.", job=7, mbps=20.4)
    add(api.db, media, "Episode 04.mkv", "frame_mismatch", "The header states 999 frames.")
    assert c.get("/api/status").json()["issues"] == 2
    listed = c.get("/api/issues").json()
    assert [i["label"] for i in listed["issues"]] == ["Frame count or rate mismatch", "Bitrate ceiling"], "newest first"
    entry = listed["issues"][1]
    assert (entry["path"], entry["job"], entry["data"]["mbps"], entry["message"]) == (path, 7, 20.4, "The encoder reached a bitrate ceiling.")
    assert set(listed["kinds"]) == set(issues.KINDS) and "Claude" in listed["advice"]


def test_one_entry_per_file_and_kind_and_a_repeat_shows_it_again(client):
    """What it tests: the same problem on the same file replaces its entry, and comes back after it was dismissed."""
    c, media = client
    from vc import api
    add(api.db, media, "Episode 03.mkv", "ceiling", "first time", job=1)
    add(api.db, media, "Episode 03.mkv", "ceiling", "second time", job=2)
    add(api.db, media, "Episode 03.mkv", "bitrate_mismatch", "another kind on the same file", job=2)
    listed = c.get("/api/issues").json()["issues"]
    assert sorted((i["kind"], i["message"]) for i in listed) == [("bitrate_mismatch", "another kind on the same file"), ("ceiling", "second time")]
    assert c.post("/api/issues/dismiss", json={}).json() == {"dismissed": 2} and c.get("/api/status").json()["issues"] == 0
    add(api.db, media, "Episode 03.mkv", "ceiling", "third time", job=3)
    assert [i["message"] for i in c.get("/api/issues").json()["issues"]] == ["third time"]


def test_viewers_read_the_list_and_only_operators_and_admins_dismiss(client):
    """What it tests: Viewer is read-only here; Operator and Admin may dismiss one entry or all of them."""
    c, media = client
    from vc import api
    for n in range(3):
        add(api.db, media, f"Episode 0{n}.mkv", "encoder_error")
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    ids = [i["id"] for i in viewer.get("/api/issues").json()["issues"]]
    assert len(ids) == 3 and viewer.get("/api/issues/export").status_code == 200
    assert viewer.post("/api/issues/dismiss", json={"ids": ids[:1]}).status_code == 403 and viewer.get("/api/status").json()["issues"] == 3
    assert operator.post("/api/issues/dismiss", json={"ids": ids[:1]}).json() == {"dismissed": 1}
    assert operator.post("/api/issues/dismiss", json={"ids": ids[:1]}).json() == {"dismissed": 0}, "already gone"
    assert c.post("/api/issues/dismiss", json={"ids": None}).json() == {"dismissed": 2} and c.get("/api/status").json()["issues"] == 0


def test_a_later_clean_run_of_the_file_closes_what_earlier_runs_recorded(client):
    """What it tests: when a rerun finishes, entries from earlier jobs on that file leave the list; the rerun's own warnings and other files stay."""
    c, media = client
    from vc import api
    path = add(api.db, media, "Episode 03.mkv", "ceiling", job=5)
    add(api.db, media, "Episode 03.mkv", "frame_mismatch", "found by the rerun itself", job=9)
    add(api.db, media, "Episode 04.mkv", "ceiling", job=5)
    assert api.db.resolve_issues(path, before_job=9) == 1
    left = sorted((i["path"].rsplit("/", 1)[1], i["kind"]) for i in c.get("/api/issues").json()["issues"])
    assert left == [("Episode 03.mkv", "frame_mismatch"), ("Episode 04.mkv", "ceiling")]


def test_the_export_carries_the_reasons_and_no_file_or_folder_names(client):
    """What it tests: the file handed over for a fix has every figure and message, with names replaced by codes."""
    c, media = client
    from vc import api
    path = add(api.db, media, "Episode 03.mkv", "tool_error", f"ffmpeg could not open '{media}/Night Train/Episode 03.mkv' while reading Episode 03",
               output=[f"{media}/Night Train/Episode 03.mkv: Invalid data found"], mbps=20.4)
    res = c.get("/api/issues/export")
    assert res.status_code == 200 and "attachment" in res.headers["content-disposition"] and "mediaconverter-issues-" in res.headers["content-disposition"]
    body = res.text
    assert "Episode 03" not in body and "Night Train" not in body and str(media) not in body
    data = json.loads(body)
    entry = data["issues"][0]
    assert data["redacted"] is True and entry["kind"] == "tool_error" and entry["data"]["mbps"] == 20.4
    assert "ffmpeg could not open" in entry["message"] and "Invalid data found" in entry["data"]["output"][0]
    assert entry["path"].endswith(".mkv") and entry["path"] != path
    assert c.get("/api/issues").json()["issues"][0]["path"] == path, "the page itself shows the real name"


def test_an_unknown_kind_is_refused_where_it_is_recorded():
    """What it tests: every kind on the list is named in one place, so a typo cannot create a new one."""
    import pytest
    with pytest.raises(KeyError):
        issues.record(None, {"path": "/x", "id": 1}, "not-a-kind", "text")
