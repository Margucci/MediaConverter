"""A file that is deleted, moved or renamed before or during its turn ends as "Source file no longer exists".

What is tested: such a file used to fail with whatever the first tool said about a missing file, be listed
under Issues and be remembered as failed, and a deletion during the encode sent the job through its
fallbacks first. Now the job stops at the first sign, says what happened, leaves nothing on the Issues
list and remembers nothing about the file. When the whole library folder is missing or empty (storage
that is not mounted) nothing was deleted: the file goes back in line and no new file starts until the
folder is back. What each test checks is stated in its first line.
"""
import os
import subprocess
import threading

import pytest

from vc import config, hardware, learn, locations, pipeline, worker
from vc.db import Database
from vc.tools import FFMPEG, ToolError

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    (tmp_path / "media" / "Other").mkdir()
    (tmp_path / "media" / "Other" / "kept.txt").write_text("the library folder is not empty")
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "vmaf_floor": 60.0, "output_dir": str(tmp_path / "out")})
    return media, db, tmp_path


def easy(path):
    """30 s that any encoder makes much smaller."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=30", "-f", "lavfi", "-i", "sine=d=30",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10", "-c:a", "aac", str(path)], check=True)


def queue(db, path, kind="convert", options=None):
    return db.add_job(str(path), root=os.path.dirname(os.path.dirname(str(path))), force=True, kind=kind, options=options)


def run(db, stages=None):
    job = db.claim_next()
    maker = pipeline.HealthCheck if job["kind"] == "check" else pipeline.Pipeline
    maker(db, job, db.settings(), threading.Event(), stages).run()
    return db.get_job(job["id"])


def gone(db, job, path):
    assert job["status"] == "failed" and job["message"] == pipeline.GONE, job["message"]
    assert db.issue_count() == 0 and db.issues(open_only=False) == [], "nothing on the Issues list"
    assert db.ledger_row(str(path)) is None, "the file is not remembered, so it is looked at afresh if it comes back"
    assert db.outcomes() == [], "nothing for Statistics or the learned settings"
    assert "error_output" not in job["detail"] and "needs_program_change" not in job["detail"]


def test_the_result_has_its_own_category():
    """What it tests: History and Statistics file the result under "Source file gone", not under "Error"."""
    assert pipeline.GONE.startswith("Source file no longer exists")
    assert learn.categorize("failed", pipeline.GONE) == "Source file gone"


@pytest.mark.parametrize("kind", ["convert", "check"])
def test_a_file_deleted_while_it_waited(place, kind):
    """What it tests: a conversion and a health check of a file deleted before its turn both end as gone, with no Issues entry and no record."""
    media, db, _ = place
    film = media / "Night Train.mkv"
    film.write_bytes(b"x" * 4000)
    queue(db, film, kind, {"check_depth": "quick"} if kind == "check" else None)
    film.unlink()
    gone(db, run(db), film)


@real
def test_a_file_deleted_during_the_encode_stops_at_once(place, monkeypatch):
    """What it tests: when the encoder fails because the source vanished, no other way of encoding is tried and the job ends as gone."""
    media, db, _ = place
    film = media / "Harbour Lights.mkv"
    easy(film)
    monkeypatch.setattr(pipeline.Pipeline, "_extra_samples", lambda self, info, best, saving_when=None: best)
    encodes = []

    tool, started = pipeline.run_ffmpeg, []

    def encode(cmd, *a, **k):
        if not started:   # everything before the whole-file encode runs as it is
            return tool(cmd, *a, **k)
        encodes.append(cmd)
        if film.exists():
            film.unlink()
        raise ToolError("ffmpeg exited with code 254", stderr=f"Error opening input file {film}.\nNo such file or directory")
    monkeypatch.setattr(pipeline, "run_ffmpeg", encode)
    monkeypatch.setattr(pipeline.Pipeline, "_take_encode_place", lambda self, attempt: started.append(attempt))
    queue(db, film)
    job = run(db)
    gone(db, job, film)
    assert started == [1] and len(encodes) == 1, "the whole encode was started once and nothing else was tried after it"
    assert not any((place[2] / "out").rglob("*.mkv")) if (place[2] / "out").exists() else True


@real
def test_a_file_deleted_during_the_verification(place, monkeypatch):
    """What it tests: a source that vanishes while the finished encode is checked ends the job as gone, and the encode is thrown away."""
    media, db, tmp = place
    film = media / "Harbour Lights.mkv"
    easy(film)
    monkeypatch.setattr(pipeline.Pipeline, "_extra_samples", lambda self, info, best, saving_when=None: best)

    def verify(self, *a, **k):
        film.unlink()
        raise ToolError("ffmpeg exited with code 254", stderr="No such file or directory")
    monkeypatch.setattr(pipeline.Pipeline, "_verify", verify)
    queue(db, film)
    gone(db, run(db), film)
    assert not [p for p in tmp.rglob("*.mkv")], "no output and no temporary file is left"


def test_a_missing_library_folder_is_not_a_deleted_file(place):
    """What it tests: with the whole library folder empty the file goes back in line untouched, the queue is told which folder is away, and nothing is recorded."""
    media, db, tmp = place
    film = media / "Night Train.mkv"
    film.write_bytes(b"x" * 4000)
    job_id = queue(db, film)
    film.unlink()
    (tmp / "media" / "Other" / "kept.txt").unlink()
    (tmp / "media" / "Other").rmdir()
    media.rmdir()
    assert locations.missing_root(str(film)) == os.path.realpath(tmp / "media")

    class Stages:
        told = []

        def location_missing(self, root):
            self.told.append(root)
    job = run(db, Stages())
    assert job["id"] == job_id and job["status"] == "queued" and job["message"] == "" and not job["finished"]
    assert Stages.told == [os.path.realpath(tmp / "media")]
    assert db.issue_count() == 0 and db.ledger_row(str(film)) is None and db.outcomes() == []


def test_the_queue_waits_for_the_folder_and_goes_on_when_it_is_back(place):
    """What it tests: while the folder is empty no file starts and the status names the folder; once something is in it again the hold ends by itself."""
    media, db, tmp = place
    manager = worker.Manager(db)
    root = os.path.realpath(tmp / "media")
    assert manager.missing is None and manager._location_away() is False
    for path in ((tmp / "media" / "Other" / "kept.txt"),):
        path.unlink()
    (tmp / "media" / "Other").rmdir()
    media.rmdir()
    manager.location_missing(root)
    assert manager.missing["path"] == root and manager._location_away() is True
    manager.location_missing(root + "-other")
    assert manager.missing["path"] == root, "the first report stands"
    (tmp / "media" / "Clips").mkdir()
    assert manager._location_away() is False and manager.missing is None


def test_an_error_while_the_output_is_placed_is_not_called_gone(place):
    """What it tests: once the app itself is moving the original (replace mode), a missing source path does not turn another error into "gone"."""
    media, db, _ = place
    film = media / "Night Train.mkv"
    film.write_bytes(b"x" * 4000)
    queue(db, film)
    job = pipeline.Pipeline(db, db.claim_next(), db.settings(), threading.Event())
    film.unlink()
    job._placing = True
    assert job._ended_gone() is False
    job._placing = False
    assert job._ended_gone() is True and db.get_job(job.job["id"])["message"] == pipeline.GONE
