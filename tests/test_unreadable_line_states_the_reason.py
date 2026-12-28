"""The result line of a file that could not be opened says why.

What is tested: a health check that could not open a file ended as "Unreadable: the file could not be opened",
whatever the reading tool had said. The line now carries the tool's own reason ("no video stream found"),
never the tool's path or the file's, and says so plainly when the tool gave only an exit code. What each
test checks is stated in its first line.
"""
import os
import threading

from vc import config, health, pipeline
from vc.db import Database


def test_the_reason_is_the_tools_own_words():
    """What it tests: the first damage message becomes the reason; a long one is cut at 160 characters."""
    assert health.unreadable_why({"damage": [{"message": "no video stream found"}]}) == "no video stream found"
    assert health.unreadable_why({"damage": [{"message": "moov atom not found " + "x" * 300}]}).startswith("moov atom not found")
    assert len(health.unreadable_why({"damage": [{"message": "y" * 300}]})) == 160


def test_a_bare_exit_code_is_said_without_the_tools_path():
    """What it tests: "<tool path> exited with code 1" reads "the file could not be opened (the reading tool ended with code 1)", with no path in it."""
    said = health.unreadable_why({"damage": [{"message": "/usr/lib/tool/ffprobe exited with code 1"}]})
    assert said == "the file could not be opened (the reading tool ended with code 1)" and "/" not in said


def test_no_message_at_all_keeps_the_plain_line():
    """What it tests: with nothing said, the line is the old one."""
    assert health.unreadable_why({"damage": []}) == "the file could not be opened" == health.unreadable_why({})
    assert health.describe({"verdict": "unreadable", "damage": []}) == "Unreadable: the file could not be opened"


def test_a_health_check_of_a_file_that_is_no_video_says_so(tmp_path, monkeypatch):
    """What it tests: a real quick check of a text file named .mkv ends as "Unreadable: ..." with a reason, and neither the file's folder nor the tool's path is in the line."""
    media = tmp_path / "media" / "Clips"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    film = media / "Night Train.mkv"
    film.write_text("this is not a video file\n" * 200)
    db = Database()
    job_id = db.add_job(str(film), root=str(tmp_path / "media"), force=True, kind="check", options={"check_depth": "quick"})
    pipeline.HealthCheck(db, db.claim_next(), db.settings(), threading.Event()).run()
    job = db.get_job(job_id)
    line = job["message"]
    assert line.startswith("Unreadable: ") and line != "Unreadable: the file could not be opened", line
    assert str(tmp_path) not in line and os.sep + "ffprobe" not in line and "Night Train" not in line, line
