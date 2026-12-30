""""View video" for a kept original: a file the app left as it is can be played from its details too.

What is tested: a job that ended "Kept original" converted nothing, so there is one file, the
original. Its details now offer the same "View video" button as a conversion whose original is
gone, and the same player plays the original by itself, whatever the reason it was kept. The
button is there while the file is still the one the job read: once it is gone, changed or outside
the library there is no button and the player refuses. An HDR original is shown without
conversion, and the answer says that its colours look flat. The access rules are the player's own:
operators and admins, never a viewer. Needs ffmpeg with libx264 on PATH. Every name is made up.
What each test checks is stated in its first line.
"""
import os
import time

import pytest

from test_auth import member
from test_player_routes import clip
from vc import api, compare, config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
SAVING = "No setting that meets the quality target would save 10% or more; original kept"


def kept(db, media, message=SAVING, hdr="sdr"):
    """A job that kept its original, with the file in place."""
    film = media / "Harbour Lights" / "e02.mkv"
    film.parent.mkdir(parents=True, exist_ok=True)
    if not film.exists():
        clip(film)
    job_id = db.add_job(str(film), root=str(media), force=True)
    db.update_job(job_id, status="skipped", progress=1, message=message, source_size=os.path.getsize(film), finished=time.time(),
                  detail={"source": {"codec": "h264", "width": 320, "height": 180, "hdr": hdr}})
    return job_id, film


@pytest.fixture()
def held(client):
    c, media = client
    job_id, film = kept(api.db, media)
    yield c, job_id, film
    compare.player.close()


def test_the_details_offer_the_kept_original_for_playing(held):
    """What it tests: the job's record answers "ready" with "single" and "kept" and says that nothing was converted; no path is in it."""
    c, job_id, film = held
    answer = c.get(f"/api/jobs/{job_id}")
    assert answer.json()["compare"] == {"state": "ready", "single": True, "kept": True, "why": "Nothing was converted, so there is one file to play."}
    assert answer.json()["kept_ok"] is True, "and this one was kept for a good reason"


def test_the_player_opens_and_plays_the_original(held):
    """What it tests: open answers "single" and "kept" with the original's facts on both sides; a paused picture and a stream come back."""
    c, job_id, film = held
    opened = c.post(f"/api/compare/{job_id}/open")
    assert opened.status_code == 200, opened.text
    view = opened.json()
    assert (view["single"], view["kept"]) == (True, True) and view["original"] == view["optimized"]
    assert view["original"]["size"] == os.path.getsize(film) and view["moments"] == []
    start = c.get(f"/api/compare/{job_id}/start", params={"session": view["session"], "t": 1.0}).json()
    still = c.get(f"/api/compare/{job_id}/still", params={"session": view["session"], "side": 0, "t": start["t"], "back": start["back"]})
    assert still.status_code == 200 and still.content[:8] == b"\x89PNG\r\n\x1a\n"
    with c.stream("GET", f"/api/compare/{job_id}/stream", params={"session": view["session"], "t": start["t"], "back": start["back"], "audio": 0}) as res:
        assert res.status_code == 200 and len(next(res.iter_bytes())) > 0
    compare.player.close()
    assert compare.player.running() == 0


@pytest.mark.parametrize("message", ["Source is damaged; original kept so the damage is not encoded into a new file. 3 errors", "Shorter than 20 seconds",
                                     "Interlaced video is not supported yet"])
def test_the_reason_it_was_kept_does_not_matter(client, message):
    """What it tests: a file kept for a good reason and a file kept because of something about it both get the button."""
    c, media = client
    job_id, _ = kept(api.db, media, message)
    assert c.get(f"/api/jobs/{job_id}").json()["compare"]["state"] == "ready"


def test_an_hdr_original_says_that_its_colours_look_flat(client):
    """What it tests: for an HDR file the answer adds that the player does not convert HDR."""
    c, media = client
    job_id, _ = kept(api.db, media, "HDR10 source; HDR is not converted, because the quality measure is not proven for HDR. Original kept", hdr="hdr10")
    why = c.get(f"/api/jobs/{job_id}").json()["compare"]["why"]
    assert why == "Nothing was converted, so there is one file to play. It is an HDR file and the player does not convert HDR, so its colours look flat here."


@pytest.mark.parametrize("what", ["gone", "changed", "outside"])
def test_a_kept_file_that_is_no_longer_the_one_the_job_read_has_no_button(held, what, tmp_path, monkeypatch):
    """What it tests: deleted, changed in size or outside the library: no button, and the player refuses to open."""
    c, job_id, film = held
    if what == "gone":
        os.remove(film)   # a file this test made
    elif what == "changed":
        with open(film, "ab") as fh:
            fh.write(b"more")
    else:
        monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "elsewhere")])
    job = api.db.get_job(job_id)
    assert compare.pair(job, api.db.settings()) == {"state": "none"}
    assert compare.availability(job, api.db.settings()) == {"state": "none"}
    if what != "outside":
        assert c.post(f"/api/compare/{job_id}/open").status_code == 409


def test_a_viewer_cannot_play_it_and_an_operator_can(held):
    """What it tests: the access rules are the player's own."""
    c, job_id, film = held
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    assert viewer.post(f"/api/compare/{job_id}/open").status_code == 403
    assert operator.post(f"/api/compare/{job_id}/open").json()["kept"] is True


def test_the_page_says_that_it_is_the_original():
    """What it tests: the button's tooltip and the player's note name the kept original; the converted-file wording stays for the other case."""
    assert "...(pairing.kept ? { title: `Plays the original, which was kept. ${pairing.why}` } : {})," in PAGE
    assert "E.single.textContent = `This is the original, which was kept as it is. ${f.why}`;" in PAGE
    assert 'c.canvas.setAttribute("aria-label", "The original, which was kept");' in PAGE
