"""The one-time list "Subtitle default mark" of 0.15.0 is removed, and what it stored goes with it.

What is tested: 0.15.0 listed converted files whose first subtitle track may have gained a "default" mark
from 0.14.0 or older, and cleared the mark with mkvpropedit. The list was made once per installation and
was meant to leave in the following build. Its routes, its count in the Issues number, its panel, the
stored list and MKVToolNix in the image and in the test job are gone. The fix itself stays: every command
that writes a kept file states each track's marks, and the check "track marks" compares them (their own
tests). What each test checks is stated in its first line.
"""
import os

from vc import api
from vc.db import Database

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    return open(os.path.join(HERE, *parts), encoding="utf-8").read()


def test_the_routes_of_the_list_no_longer_exist(client):
    """What it tests: no route of the app begins with /api/submark, and an admin asking for the old addresses gets 404 or 405."""
    c, media = client
    assert not [r.path for r in api.app.routes if "submark" in getattr(r, "path", "")]
    assert c.get("/api/submark").status_code == 404
    assert c.post("/api/submark/clear", json={}).status_code in (404, 405)
    assert c.post("/api/submark/keep", json={"keys": []}).status_code in (404, 405)


def test_the_issues_number_counts_issues_only(client):
    """What it tests: the number beside the Issues tab is the count of issues on record."""
    c, media = client
    api.db.set_meta("submark", {"at": 1.0, "items": [{"key": "k", "path": str(media / "Night Train" / "Episode 01.mkv")}]})
    assert c.get("/api/status").json()["issues"] == api.db.issue_count() == 0


def test_the_stored_list_is_dropped_when_the_app_starts(tmp_path, monkeypatch):
    """What it tests: a database that holds the list of 0.15.0 no longer holds it after it was opened by this version; other stored notes stay."""
    from vc import config
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    db = Database()
    db.set_meta("submark", {"at": 1.0, "items": [{"key": "k"}]})
    db.set_meta("library_scanned_at", 5.0)
    assert db.meta("submark") is not None
    again = Database()
    assert again.meta("submark") is None and again.meta("library_scanned_at") == 5.0


def test_the_page_the_image_and_the_test_job_no_longer_carry_the_tool():
    """What it tests: the module is gone, the page names it nowhere, and neither the image nor the test job installs MKVToolNix."""
    assert not os.path.exists(os.path.join(HERE, "vc", "submark.py"))
    assert "submark" not in read("web", "app.js").lower() and "submark" not in read("vc", "api.py")
    for name in (("Dockerfile",), (".github", "workflows", "build.yml")):
        text = read(*name).lower()
        assert "mkvtoolnix" not in text and "mkvpropedit" not in text, name
