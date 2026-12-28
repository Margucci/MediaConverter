"""Check now: the answer of the real route holds every field the page's message reads.

What is tested: in 0.14.0 the message after "Check now" said "Running: undefined", because the page read
`running` from an answer that did not carry it. Here the real route is asked and the fields the page's
code reads from the answer are looked up in that answer, so a field the page starts to read later fails
this test until the route gives it. Also: the running version in the answer is the app's own, the button
is off while the check is switched off (the server refuses then), and the page no longer promises
otherwise. What each test checks is stated in its first line.
"""
import pathlib
import re

from vc import __version__, update

APP = (pathlib.Path(__file__).parent.parent / "web" / "app.js").read_text(encoding="utf-8")


def check_now_code() -> str:
    start = APP.index('const checkNow = guard(async () => {')
    return APP[start:APP.index("});", start)]


def test_every_field_the_message_reads_is_in_the_answer(client, monkeypatch):
    """What it tests: each `r.<name>` in the page's Check now code is a key of the route's answer, with and without a newer version published."""
    c, _ = client
    read = set(re.findall(r"\br\.([a-z_]+)", check_now_code()))
    assert {"running", "latest", "error"} <= read, "the page's code is where this test looks"
    unreachable = c.post("/api/update/check").json()
    assert read <= set(unreachable) and unreachable["error"] and unreachable["running"] == __version__
    monkeypatch.setattr(update, "fetch", lambda name: "99.0.0\n" if name == "VERSION" else "# Changelog\n\n## 99.0.0 - 2027-01-10\n\n### Highlights\n\n- A made-up highlight.\n")
    found = c.post("/api/update/check").json()
    assert read <= set(found) and found == {**found, "running": __version__, "latest": "99.0.0", "error": ""}
    assert found["notice"]["latest"] == "99.0.0"


def test_the_message_names_the_running_version_from_the_answer():
    """What it tests: both sentences of the message take the running version from the answer, the field 0.14.0 left out."""
    code = check_now_code()
    assert "`Version ${r.running} is the newest.`" in code and "`Published version: ${r.latest}. Running: ${r.running}.`" in code


def test_the_button_is_off_while_the_check_is_switched_off(client):
    """What it tests: the server refuses Check now with the switch off, so the page disables the button and says how to use it."""
    c, _ = client
    assert c.put("/api/settings", json={"update_check": False}).status_code == 200
    assert c.post("/api/update/check").status_code == 409
    assert 'id: "update-check-now", disabled: st.settings.update_check ? null : ""' in APP
    assert "Switch it on above to use Check now." in APP and "whatever the switch above says" not in APP
