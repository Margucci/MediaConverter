"""The Development mode switch at the top of Settings > System.

What is tested: the setting exists, is off on a new installation and for an installation updated
from a version without it, is changed by Admins only, and reaches every signed-in page through
the status call. The page hides the Test bench tab until it is on (the tab is hidden in the
page's markup, so it does not flash up before the status has arrived). Turning it off deletes
nothing: tests and their results stay.
No ffmpeg is needed. What each test checks is stated in its first line.
"""
import re
from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import sign_in
from vc import config

WEB = Path(__file__).resolve().parent.parent / "web"


def test_it_is_off_by_default_and_a_true_or_false_value(client):
    """What it tests: off on a new installation, shown by the status call, and only true or false is accepted."""
    c, _ = client
    assert config.DEFAULTS["dev_mode"] is False
    assert c.get("/api/status").json()["settings"]["dev_mode"] is False
    assert c.put("/api/settings", json={"dev_mode": "sometimes"}).status_code == 400
    assert c.put("/api/settings", json={"dev_mode": True}).json()["dev_mode"] is True
    assert c.get("/api/status").json()["settings"]["dev_mode"] is True


def test_an_installation_from_before_the_switch_has_it_off(client):
    """What it tests: stored settings without the key (an update from 0.11.0) read as off."""
    c, _ = client
    from vc import api
    api.db._exec("DELETE FROM settings WHERE key='dev_mode'")
    assert api.db.settings()["dev_mode"] is False


def test_only_an_admin_changes_it(client):
    """What it tests: an operator is refused; the value stays off."""
    c, _ = client
    assert c.post("/api/users", json={"username": "runner", "password": "temporary pass 1", "role": "operator"}).status_code == 200
    other = TestClient(c.app)
    assert sign_in(other, "runner", "temporary pass 1").status_code == 200
    assert other.post("/api/auth/password", json={"current": "temporary pass 1", "new": "a real password 2"}).status_code == 200
    assert other.put("/api/settings", json={"dev_mode": True}).status_code == 403
    assert c.get("/api/settings").json()["dev_mode"] is False


def test_turning_it_off_keeps_tests_and_results(client):
    """What it tests: a test job is still listed, and its record still readable, with the switch off."""
    c, media = client
    from vc import api
    clip = media / "Night Train" / "Episode 01.mkv"
    clip.write_bytes(b"x")
    job_id = api.db.add_job(str(clip), root=str(media), kind="test", options={"test_depth": "samples"})
    assert c.put("/api/settings", json={"dev_mode": True}).status_code == 200
    assert c.put("/api/settings", json={"dev_mode": False}).status_code == 200
    assert [j["id"] for j in c.get("/api/jobs", params={"view": "tests"}).json()] == [job_id]
    assert c.get(f"/api/jobs/{job_id}").status_code == 200


def test_the_page_hides_the_tab_until_the_switch_is_on():
    """What it tests: the Test bench link is hidden in the markup, and the script shows it, and the Import list button, by the setting alone."""
    html, js = (WEB / "index.html").read_text(), (WEB / "app.js").read_text()
    assert re.search(r'<a href="#tests" data-view="tests" hidden>', html)
    assert "status.settings.dev_mode" in js
    assert re.search(r'data-view="tests"\]\'\)\.hidden = !devMode\(\)', js)
    assert re.search(r'devMode\(\) \? h\("button", \{ need: "admin"[^\n]*"Import list"\)', js)
