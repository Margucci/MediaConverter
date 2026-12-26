"""The Audio line of a file's details says what was done, also after a check turned tracks down.

What is tested: the line is written when the audio plan is made ("lossless tracks re-encoded,
saving about 17.9%"). When the audio check turns every track or some tracks back to a copy, the
line is rewritten: it no longer claims a saving that was not made. No ffmpeg is needed.
What each test checks is stated in its first line.
"""
import threading

import pytest

from vc import config
from vc.pipeline import Pipeline

NOTE = "Automatic: lossless tracks re-encoded, saving about 17.9% of the file (threshold 5%)"


@pytest.fixture()
def job(tmp_path, monkeypatch):
    media = tmp_path / "media"
    media.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    from vc.db import Database
    db = Database()
    src = media / "Episode 01.mkv"
    src.write_bytes(b"x")
    p = Pipeline(db, db.get_job(db.add_job(str(src), root=str(media), force=True)), db.settings(), threading.Event())
    p.detail["audio_note"] = NOTE
    p._audio_wanted, p._audio_size, p._audio_hoped = {0, 1, 2}, 1000, 17.9
    return p


def track(pos, action, saved):
    return {"position": pos, "codec": "flac", "title": "", "action": action, "reason": "", "saved_bytes": saved, "check": None}


def test_every_track_passed_keeps_the_line(job):
    """What it tests: nothing was turned down, so the line stays as it was written."""
    job._show_audio_plan([track(0, "opus", 60), track(1, "opus", 60), track(2, "opus", 59)])
    assert job.detail["audio_note"] == NOTE


def test_every_track_turned_down_says_nothing_was_saved(job):
    """What it tests: all three tracks went back to a copy. The line names the count and the hoped-for share and says nothing was saved."""
    job._show_audio_plan([track(0, "copy", 0), track(1, "copy", 0), track(2, "copy", 0)])
    note = job.detail["audio_note"]
    assert note.startswith("Automatic: 3 lossless tracks were to be re-encoded (about 17.9% of the file), but all 3 were turned down")
    assert "nothing was saved on audio" in note and "saving about" not in note


def test_some_tracks_turned_down_states_the_real_saving(job):
    """What it tests: two of three passed. The line gives that count and the saving of those two, not the first estimate."""
    job._show_audio_plan([track(0, "opus", 60), track(1, "copy", 0), track(2, "opus", 40)])
    assert job.detail["audio_note"] == ("Automatic: 2 of 3 lossless tracks re-encoded, saving about 10.0% of the file. "
                                        "1 was turned down by the audio check and kept the original track.")
