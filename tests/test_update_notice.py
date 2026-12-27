"""The update notice: the app reads the published version and tells Admins when a newer one is out. It installs nothing.

What is tested: versions are compared as numbers; the changelog's newer entries are read with their highlights;
an address that cannot be reached is no error and leaves no notice; the setting turns the check off; the
request names nothing about the installation; the status carries the notice to the pages. The network is
never used: the published files are supplied by the test.
"""
import pytest

from vc import __version__, api, update

CHANGELOG = """# Changelog

## [99.1.0] - 2031-05-02

### Highlights
- **First thing.** It spans
  two lines.
- Second thing.

### Fixed
- Not a highlight.

## [99.0.0] - 2031-04-01

### Highlights
- Older but still newer than what runs.

## [0.1.0] - 2026-12-01

### Highlights
- Long ago.
"""


def published(monkeypatch, version="99.1.0", changelog=CHANGELOG):
    asked = []

    def fetch(name):
        asked.append(name)
        return {"VERSION": version + "\n", "CHANGELOG.md": changelog}[name]
    monkeypatch.setattr(update, "fetch", fetch)
    return asked


def test_versions_are_compared_as_numbers():
    """What it tests: 0.14.0 is newer than 0.9.9, equal versions and unreadable ones are not newer."""
    assert update.newer("0.14.0", "0.9.9") and update.newer("1.0", "0.99.99") and update.newer("v0.14.1", "0.14.0")
    assert not update.newer("0.14.0", "0.14.0") and not update.newer("0.13.2", "0.14.0") and not update.newer("soon", "0.14.0")
    assert update.numbers("0.14.0-rc1") == (0, 14, 0) and update.numbers("") == ()


def test_newer_entries_are_read_with_their_highlights():
    """What it tests: only versions newer than the running one are listed, newest first, with highlights as plain single lines."""
    found = update.entries(CHANGELOG, after="1.0.0")
    assert [e["version"] for e in found] == ["99.1.0", "99.0.0"] and found[0]["date"] == "2031-05-02"
    assert found[0]["highlights"] == ["First thing. It spans two lines.", "Second thing."]


def test_a_newer_version_reaches_the_pages(client, monkeypatch):
    """What it tests: after a check the status carries the newer version, the running one, the entries and the image to pull."""
    c, _ = client
    asked = published(monkeypatch)
    update.check(api.db)
    notice = c.get("/api/status").json()["update"]["notice"]
    assert (notice["latest"], notice["running"]) == ("99.1.0", __version__) and len(notice["entries"]) == 2
    assert notice["image"] == "ghcr.io/margucci/mediaconverter:latest" and asked == ["VERSION", "CHANGELOG.md"]


def test_the_same_version_gives_no_notice_and_reads_no_changelog(client, monkeypatch):
    """What it tests: when the published version is the running one there is no notice and only VERSION was read."""
    c, _ = client
    asked = published(monkeypatch, version=__version__)
    update.check(api.db)
    assert c.get("/api/status").json()["update"]["notice"] is None and asked == ["VERSION"]


def test_an_unreachable_address_is_no_error_and_no_notice(client):
    """What it tests: with no network the check returns the reason, raises nothing, and the pages show no notice."""
    c, _ = client
    found = update.check(api.db)
    assert found["latest"] == "" and "tests do not use the network" in found["error"]
    assert c.get("/api/status").json()["update"]["notice"] is None
    answer = c.post("/api/update/check").json()
    assert answer["latest"] == "" and answer["error"]


def test_the_setting_turns_it_off(client, monkeypatch):
    """What it tests: with the check switched off nothing is due, a stored newer version is not shown, and Check now is refused."""
    c, _ = client
    published(monkeypatch)
    update.check(api.db)
    monkeypatch.setattr(update, "FIRST_AFTER", 0)
    api.db.set_meta(update.CHECKED, {**api.db.meta(update.CHECKED), "at": 0})
    assert update.due(api.db, api.db.settings()) is True
    assert c.put("/api/settings", json={"update_check": False}).status_code == 200
    assert update.due(api.db, api.db.settings()) is False
    assert c.get("/api/status").json()["update"]["notice"] is None
    assert c.post("/api/update/check").status_code == 409


def test_a_check_is_due_a_few_times_a_day_and_not_at_once_after_a_start(client, monkeypatch):
    """What it tests: nothing is due in the first two minutes after a start; afterwards a check is due, and not again until the interval has passed."""
    c, _ = client
    settings = api.db.settings()
    monkeypatch.setattr(update, "FIRST_AFTER", 120)
    monkeypatch.setattr(update, "_started", update.time.time())
    assert update.due(api.db, settings) is False
    monkeypatch.setattr(update, "_started", update.time.time() - 500)
    assert update.due(api.db, settings) is True
    published(monkeypatch, version=__version__)
    update.check(api.db)
    assert update.due(api.db, settings) is False
    api.db.set_meta(update.CHECKED, {**api.db.meta(update.CHECKED), "at": update.time.time() - update.EVERY - 5})
    assert update.due(api.db, settings) is True


def test_the_request_says_nothing_about_this_installation(monkeypatch):
    """What it tests: the address is the public repository's main branch and the only header is a generic client name."""
    seen = {}

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, limit):
            return b"0.0.1"

    def opened(request, timeout):
        seen.update(url=request.full_url, headers=dict(request.header_items()), data=request.data, timeout=timeout)
        return Answer()
    monkeypatch.undo()   # the real fetch, with the network call itself replaced
    monkeypatch.setattr(update.urllib.request, "urlopen", opened)
    assert update.fetch("VERSION") == "0.0.1"
    assert seen["url"] == "https://raw.githubusercontent.com/Margucci/MediaConverter/main/VERSION" and seen["data"] is None
    assert seen["headers"] == {"User-agent": "MediaConverter update check"} and seen["timeout"] <= 15


def test_the_notice_can_only_be_checked_by_admins(client):
    """What it tests: Check now is an Admin action."""
    from fastapi.testclient import TestClient
    c, _ = client
    assert c.post("/api/users", json={"username": "runner", "password": "temporary pass 1", "role": "operator"}).status_code == 200
    other = TestClient(api.app)
    assert other.post("/api/auth/login", json={"username": "runner", "password": "temporary pass 1"}).status_code == 200
    other.post("/api/auth/password", json={"current": "temporary pass 1", "new": "a long enough password"})
    assert other.post("/api/update/check").status_code == 403
