"""The update notice waits for the image: a version is announced only once it can be downloaded.

What is tested: the main branch names a new version from the moment it is merged, and its image is published
about half an hour later. In that window the notice said "available" while the image to pull was still the
old one. Now the release job marks a published version with a tag, and the app announces a version only when
the tag exists. Here: a merged version without its tag is not announced and reads no changelog; it is
announced once the tag exists; a version announced earlier stays announced while a newer one is built; the
check repeats every few minutes while a version is being built; the question is asked at the tag's address
of the same host, with only the version's numbers in it and nothing about the installation; "no such tag" is
a plain no and any other failure is reported as a failed check; Check now and the Settings page say that a
version is being built; the release job makes the tag after the image, on the main branch only. The network
is never used: the answers are supplied by the test. What each test checks is stated in its first line.
"""
import pathlib
import urllib.error

import pytest

from vc import __version__, api, update

ROOT = pathlib.Path(__file__).parent.parent
APP = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
CHANGELOG = "# Changelog\n\n## [99.1.0] - 2031-05-02\n\n### Highlights\n- A made-up highlight.\n\n## [99.0.0] - 2031-04-01\n\n### Highlights\n- An older made-up highlight.\n"


def merged(monkeypatch, version: str, tagged: bool | Exception) -> list[str]:
    """The main branch names `version`; `tagged` says whether its image is published (or what asking raises)."""
    asked = []

    def fetch(name):
        asked.append(name)
        return {"VERSION": version + "\n", "CHANGELOG.md": CHANGELOG}[name]

    def published(found):
        asked.append(f"tag of {found}")
        if isinstance(tagged, Exception):
            raise tagged
        return tagged
    monkeypatch.setattr(update, "fetch", fetch)
    monkeypatch.setattr(update, "published", published)
    return asked


def test_a_merged_version_without_its_image_is_not_announced(client, monkeypatch):
    """What it tests: with the tag missing there is no notice, the status names the version being built, and no changelog is read."""
    c, _ = client
    asked = merged(monkeypatch, "99.1.0", tagged=False)
    found = update.check(api.db)
    assert (found["latest"], found["building"], found["error"]) == (__version__, "99.1.0", "")
    state = c.get("/api/status").json()["update"]
    assert state["notice"] is None and state["building"] == "99.1.0"
    assert asked == ["VERSION", "tag of 99.1.0"]


def test_it_is_announced_once_the_image_is_published(client, monkeypatch):
    """What it tests: the same version is announced with what changed as soon as its tag exists, and "being built" is gone."""
    c, _ = client
    merged(monkeypatch, "99.1.0", tagged=False)
    update.check(api.db)
    asked = merged(monkeypatch, "99.1.0", tagged=True)
    found = update.check(api.db)
    state = c.get("/api/status").json()["update"]
    assert found["building"] == "" and state["building"] == ""
    assert state["notice"]["latest"] == "99.1.0" and len(state["notice"]["entries"]) == 2
    assert asked == ["VERSION", "tag of 99.1.0", "CHANGELOG.md"]


def test_the_running_version_is_never_asked_about(client, monkeypatch):
    """What it tests: when the main branch names the running version nothing is asked about a tag and nothing is being built."""
    asked = merged(monkeypatch, __version__, tagged=False)
    found = update.check(api.db)
    assert asked == ["VERSION"] and (found["latest"], found["building"]) == (__version__, "")


def test_an_announced_version_stays_announced_while_a_newer_one_is_built(client, monkeypatch):
    """What it tests: 99.0.0 is published and announced; 99.1.0 is then merged without its image: the notice still names 99.0.0."""
    c, _ = client
    merged(monkeypatch, "99.0.0", tagged=True)
    update.check(api.db)
    assert c.get("/api/status").json()["update"]["notice"]["latest"] == "99.0.0"
    merged(monkeypatch, "99.1.0", tagged=False)
    update.check(api.db)
    state = c.get("/api/status").json()["update"]
    assert state["notice"]["latest"] == "99.0.0" and state["notice"]["entries"] and state["building"] == "99.1.0"


def test_the_check_repeats_every_few_minutes_while_a_version_is_being_built(client, monkeypatch):
    """What it tests: with a version being built the next check is due after ten minutes, not after six hours; without one the six hours hold."""
    settings = api.db.settings()
    monkeypatch.setattr(update, "FIRST_AFTER", 0)
    assert update.WHILE_BUILDING <= 900 < update.EVERY
    merged(monkeypatch, "99.1.0", tagged=False)
    update.check(api.db)
    assert update.due(api.db, settings) is False
    api.db.set_meta(update.CHECKED, {**api.db.meta(update.CHECKED), "at": update.time.time() - update.WHILE_BUILDING - 5})
    assert update.due(api.db, settings) is True
    merged(monkeypatch, "99.1.0", tagged=True)
    update.check(api.db)
    api.db.set_meta(update.CHECKED, {**api.db.meta(update.CHECKED), "at": update.time.time() - update.WHILE_BUILDING - 5})
    assert update.due(api.db, settings) is False


def test_the_switch_turns_the_being_built_line_off_too(client, monkeypatch):
    """What it tests: with the check switched off the status names no version being built."""
    c, _ = client
    merged(monkeypatch, "99.1.0", tagged=False)
    update.check(api.db)
    assert c.put("/api/settings", json={"update_check": False}).status_code == 200
    assert c.get("/api/status").json()["update"]["building"] == ""


class Answer:
    def __init__(self, body: bytes):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, limit):
        return self.body[:limit]


def test_the_question_is_asked_at_the_tags_address_and_says_nothing_about_the_installation(monkeypatch):
    """What it tests: the address is VERSION at the version's tag on the same host, built from the version's numbers only, with a generic client name."""
    seen = []

    def opened(request, timeout):
        seen.append((request.full_url, dict(request.header_items()), request.data))
        return Answer(b"99.1.0\n")
    monkeypatch.undo()   # the real functions, with the network call itself replaced
    monkeypatch.setattr(update.urllib.request, "urlopen", opened)
    assert update.published("99.1.0") is True
    assert update.published("99.1.0-rc1/../../other?x=1") is True   # nothing but the numbers reaches the address
    address = "https://raw.githubusercontent.com/Margucci/MediaConverter/refs/tags/v99.1.0/VERSION"
    assert seen == [(address, {"User-agent": "MediaConverter update check"}, None)] * 2
    assert address.startswith(update.SOURCE.rsplit("main/", 1)[0]), "the same host and repository as the version file"


def test_no_such_tag_is_a_plain_no_and_another_version_in_the_file_too(monkeypatch):
    """What it tests: a 404 answer means "not published"; so does a file at the tag that names another version."""
    def missing(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", None, None)
    monkeypatch.undo()
    monkeypatch.setattr(update.urllib.request, "urlopen", missing)
    assert update.published("99.1.0") is False
    monkeypatch.setattr(update.urllib.request, "urlopen", lambda request, timeout: Answer(b"99.0.0\n"))
    assert update.published("99.1.0") is False


def test_any_other_failure_is_a_failed_check_and_announces_nothing(client, monkeypatch):
    """What it tests: a server error or no network while asking about the tag is reported as a failed check: no notice, nothing "being built"."""
    c, _ = client

    def failing(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 503, "Unavailable", None, None)
    monkeypatch.undo()
    monkeypatch.setattr(update.urllib.request, "urlopen", failing)
    with pytest.raises(urllib.error.HTTPError):
        update.published("99.1.0")
    merged(monkeypatch, "99.1.0", tagged=OSError("no route"))
    found = update.check(api.db)
    assert "no route" in found["error"] and (found["latest"], found["building"]) == ("", "")
    state = c.get("/api/status").json()["update"]
    assert state["notice"] is None and state["building"] == ""


def test_check_now_and_the_settings_page_say_that_a_version_is_being_built(client, monkeypatch):
    """What it tests: the route's answer names the version being built, and the page has a sentence for it in the message and in the Update panel."""
    c, _ = client
    merged(monkeypatch, "99.1.0", tagged=False)
    answer = c.post("/api/update/check").json()
    assert answer["building"] == "99.1.0" and answer["notice"] is None and answer["running"] == __version__
    assert "r.building ? `Version ${r.building} is being built. It is announced once its image can be downloaded" in APP
    assert 'u.building ? h("span", { id: "update-building" }, `Version ${u.building} is being built and is announced once its image can be downloaded. `)' in APP
    assert "n || u.building ? null : st.settings.update_check ?" in APP, "the panel does not also say that nothing newer was found"


def test_the_release_job_makes_the_tag_after_the_image_and_only_on_main():
    """What it tests: in the workflow the tag step follows the image push, runs on the main branch only, makes the tag form the app asks for, and only the image job may write."""
    job = WORKFLOW[WORKFLOW.index("\n  image:\n"):]
    push, mark = job.index("docker/build-push-action@"), job.index("- name: Mark the version as published")
    assert push < mark and "push: true" in job[push:mark]
    step = job[mark:]
    assert "if: github.ref == 'refs/heads/main'" in step
    assert '''tag="v$(tr -d '[:space:]' < VERSION)"''' in step and 'git push origin "$tag"' in step
    assert "refs/tags/v{version}/VERSION" in update.PUBLISHED
    assert "contents: write" in job and "contents: write" not in WORKFLOW[:WORKFLOW.index("\n  image:\n")]
    assert "\npermissions:\n  contents: read\n" in WORKFLOW
