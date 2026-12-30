""""View video": a converted file whose original no longer exists is played by itself, in the same player.

What is tested: when a conversion's original cannot be played any more (replace mode without a backup
folder, an original deleted from the backup folder, an original that is gone), the details window's
button reads "View video" instead of a greyed-out "View side by side", and the player opens with the
converted file alone: the answer says so and why, the stream and the paused picture come from that file,
and the page hides the divider and the names of the two sides. While the original or its backup exists
the button stays "View side by side"; when the converted file is gone too there is nothing to play. The
access rules are the player's own: operators and admins, never a viewer. Needs ffmpeg with libx264 on
PATH. Every name is made up. What each test checks is stated in its first line.
"""
import os

import pytest

from test_auth import member
from test_player_routes import finished
from vc import api, compare

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()


@pytest.fixture()
def gone(client, tmp_path):
    """A finished conversion whose original has since been removed from the library: (client, job id, original, converted file)."""
    c, media = client
    job_id = finished(api.db, media, tmp_path / "out")
    src = media / "Night Train" / "e01.mkv"
    assert c.get(f"/api/jobs/{job_id}").json()["compare"] == {"state": "ready"}, "with the original in place it is a comparison"
    os.remove(src)   # a file this test made
    yield c, job_id, src, tmp_path / "out" / "Night Train" / "e01.mkv"
    compare.player.close()


def test_the_details_say_the_converted_file_can_be_played_alone(gone):
    """What it tests: the job's record answers "ready" with "single" and the reason; no path is in it."""
    c, job_id, src, made = gone
    found = c.get(f"/api/jobs/{job_id}").json()["compare"]
    assert found == {"state": "ready", "single": True, "why": "The original is no longer where it was."}


def test_the_player_opens_and_plays_the_converted_file_alone(gone):
    """What it tests: open answers "single" with the reason and the converted file's facts on both sides; a stream and a paused picture come back."""
    c, job_id, src, made = gone
    opened = c.post(f"/api/compare/{job_id}/open")
    assert opened.status_code == 200, opened.text
    view = opened.json()
    assert view["single"] is True and view["why"] == "The original is no longer where it was."
    assert view["original"] == view["optimized"] and view["optimized"]["size"] == os.path.getsize(made)
    assert view["duration"] == pytest.approx(6.0, abs=0.2) and str(made) not in opened.text and str(src) not in opened.text
    start = c.get(f"/api/compare/{job_id}/start", params={"session": view["session"], "t": 1.0}).json()
    still = c.get(f"/api/compare/{job_id}/still", params={"session": view["session"], "side": 1, "t": start["t"], "back": start["back"]})
    assert still.status_code == 200 and still.content[:8] == b"\x89PNG\r\n\x1a\n"
    with c.stream("GET", f"/api/compare/{job_id}/stream", params={"session": view["session"], "t": start["t"], "back": start["back"], "audio": 0}) as res:
        assert res.status_code == 200
        first = next(res.iter_bytes())
        assert len(first) > 0
    compare.player.close()
    assert compare.player.running() == 0


def test_with_the_converted_file_gone_too_nothing_is_played(gone):
    """What it tests: once the converted file is missing as well, the button is greyed out with that reason and the player refuses to open."""
    c, job_id, src, made = gone
    os.remove(made)   # a file this test made
    assert c.get(f"/api/jobs/{job_id}").json()["compare"] == {"state": "unavailable", "reason": "The optimized file is no longer where it was."}
    assert c.post(f"/api/compare/{job_id}/open").status_code == 409


def test_a_viewer_cannot_play_it_and_an_operator_can(gone):
    """What it tests: the access rules are the side-by-side player's: a viewer is refused, an operator opens it."""
    c, job_id, src, made = gone
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    assert viewer.post(f"/api/compare/{job_id}/open").status_code == 403
    assert operator.post(f"/api/compare/{job_id}/open").json()["single"] is True


def test_the_page_names_the_button_and_shows_one_picture():
    """What it tests: the button reads "View video" for such a job and "View side by side" otherwise; the player hides the divider and the two names."""
    assert 'pairing.single ? "View video" : "View side by side"' in PAGE
    assert "title: pairing.single ? `Plays the converted file. ${pairing.why}` : null" in PAGE
    player = PAGE[PAGE.index("function viewCompare("):PAGE.index("// ---------- about ----------")]
    assert 'if (f.single) {' in player and 'c.root.classList.add("single");' in player
    assert "E.single.textContent = `This is the converted file by itself. ${f.why}`;" in player
    assert 'E.sound["0"].textContent = "On"; E.sound["1"].hidden = true;' in player, "one sound track to choose, not two names for the same one"
    assert ".compare.single .cmpdivider,.compare.single .cmptag.tl,.compare.single .cmptag.tr,.compare.single .cmptag.br{display:none}" in STYLE
