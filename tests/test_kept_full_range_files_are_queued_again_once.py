"""Files kept by an earlier version although they are 8-bit full-range video run again, once, next in line.

What is tested: versions to 0.20.0 scored the samples of full-range video too low (see
test_full_range_video_is_scored_against_the_pictures_the_encoder_got.py), so some were kept that
would have been converted. History does not say how a file's values were stored. Once after the
update, in the background loop of the worker and in parts, `recheck.full_range` reads the header of
every file that was kept after a sample search and queues the 8-bit full-range ones again, ahead of
every waiting file, in the order found, as Retry would. The owner's condition: never a conversion of
a conversion. So nothing is queued that this app converted, that changed or is gone, that got
another job since, that is in line already, or that the fixed version itself kept. A limited-range
file, and a file kept before any sample was scored, stay as they are. A paused queue stays paused.
The pass runs once, goes on after a restart where it stopped, and writes the job numbers to the log.

The stand-ins are tiny videos built by ffmpeg alone (`standins.plain_video`, `range_flag`). Every
name is made up. What each test checks is stated in its first line.
"""
import inspect
import logging
import os
import shutil
import subprocess
import threading
import time

import pytest

from tests.standins import plain_video, range_flag
from vc import config, probe, recheck, worker
from vc.tools import FFMPEG

SEARCHED = {"search": [{"encoder": "hevc_nvenc", "q": 24, "vmaf": 92.8}], "attempts": []}
KEPT = "No setting reached the quality target at a smaller size; original kept"


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    from vc.db import Database
    return Database()


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """One second of video three times: limited range, full range, and full range with this app's mark on it."""
    place = tmp_path_factory.mktemp("made")
    base = plain_video(place / "base.mp4", size="160x90", seconds=1)
    limited, full = range_flag(base, place / "limited.mp4", False), range_flag(base, place / "full.mp4", True)
    ours = str(place / "ours.mp4")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", full, "-c", "copy", "-movflags", "use_metadata_tags", "-metadata", f"{probe.TAG_MARKER}=0.20.0", ours], check=True)
    return {"limited": limited, "full": full, "ours": ours}


@pytest.fixture()
def history(db, tmp_path, made):
    """Jobs as an earlier version left them. add(name, kind of video, status, detail) -> job id."""
    folder = tmp_path / "media" / "Clips"
    folder.mkdir(parents=True)

    def add(name, video="full", status="skipped", detail=SEARCHED, finished=None):
        path = folder / name
        if video:
            shutil.copy(made[video], path)
        else:
            path.write_bytes(b"x" * 64)
        job_id = db.add_job(str(path), root=str(tmp_path / "media"), force=True)
        if status != "queued":
            db.update_job(job_id, status=status, message=KEPT if status == "skipped" else "what happened", detail=detail, finished=finished or time.time() - 3600)
        return job_id
    return add


def in_line(db):
    """The waiting files in the order the worker takes them."""
    return [r["id"] for r in db._exec(f"SELECT id FROM jobs WHERE status='queued' ORDER BY {db.QUEUE_ORDER['added']}")]


def whole_pass(db, **more):
    for _ in range(50):
        if recheck.full_range(db, **more):
            return
    raise AssertionError("the pass did not end")


def test_the_stand_ins_are_what_they_are_called(made):
    """What it tests: the three videos are read as limited range, as 8-bit full range, and as full range carrying this app's mark."""
    limited, full, ours = (probe.probe(made[k]) for k in ("limited", "full", "ours"))
    assert (limited.color_range, full.pix_fmt, full.color_range) == ("tv", "yuvj420p", "pc")
    assert not limited.converted_by and not full.converted_by and ours.converted_by == "0.20.0" and ours.pix_fmt == "yuvj420p"


def test_a_kept_full_range_file_runs_again_ahead_of_the_waiting_files(db, history):
    """What it tests: the two full-range files kept after a search are queued with their old result cleared, ahead of the files already waiting and in the order found; the limited-range file stays kept."""
    waiting = [history(f"Waiting {n}.mp4", status="queued") for n in (1, 2)]
    first, plain, second = history("Night Train.mp4"), history("Harbour Lights.mp4", "limited"), history("Episode 01.mp4")
    whole_pass(db)
    assert in_line(db) == [first, second, *waiting]
    for job_id in (first, second):
        job = db.get_job(job_id)
        assert (job["status"], job["message"], job["detail"], job["finished"], job["start_now"]) == ("queued", "", {}, None, 0)
    assert db.get_job(plain)["status"] == "skipped" and db.get_job(plain)["message"] == KEPT
    assert db.meta(recheck.FULL_RANGE)["queued"] == [first, second] and db.meta(recheck.FULL_RANGE)["read"] == 3


def test_its_entries_leave_the_issues_page(db, history):
    """What it tests: an open Issues entry of a file that is queued again is cleared, as Retry does; another file's entry stays."""
    again, other = history("Night Train.mp4"), history("Harbour Lights.mp4", "limited")
    for job_id in (again, other):
        db.add_issue(db.get_job(job_id)["path"], "sampling_fallback", "a warning", job=job_id, severity="warning")
    whole_pass(db)
    assert [i["job"] for i in db.issues()] == [other]


def test_a_file_this_app_converted_is_never_queued(db, history):
    """What it tests: the owner's condition. A kept entry whose file carries this app's mark, one the record of processed files calls converted, and one that got another job since all stay as they are."""
    marked = history("Marked.mp4", "ours")
    recorded = history("Recorded.mp4")
    db.ledger_put(db.get_job(recorded)["path"], "converted", "replaced", "0.20.0")
    earlier = history("Twice.mp4")
    later = db.add_job(db.get_job(earlier)["path"], force=True)
    db.update_job(later, status="done", message="Converted", finished=time.time() - 60)
    whole_pass(db)
    assert in_line(db) == []
    assert [db.get_job(j)["status"] for j in (marked, recorded, earlier, later)] == ["skipped", "skipped", "skipped", "done"]
    assert db.meta(recheck.FULL_RANGE)["queued"] == []


def test_a_file_that_changed_or_is_gone_stays(db, history):
    """What it tests: a file whose size or time is no longer what was judged (it may have been replaced), and a file that is gone, are not queued."""
    grown, touched, gone = history("Grown.mp4"), history("Touched.mp4"), history("Gone.mp4")
    with open(db.get_job(grown)["path"], "ab") as f:
        f.write(b"\0" * 10)
    old = db.get_job(touched)["source_mtime"]
    os.utime(db.get_job(touched)["path"], (old + 30, old + 30))
    os.unlink(db.get_job(gone)["path"])
    whole_pass(db)
    assert in_line(db) == [] and {db.get_job(j)["status"] for j in (grown, touched, gone)} == {"skipped"}


def test_only_files_kept_after_a_sample_search_are_read(db, history, monkeypatch):
    """What it tests: a file kept before any sample was scored, a failed file and a converted one are not read and not queued; an unreadable kept file is read and stays."""
    read = []
    real = recheck.probe
    monkeypatch.setattr(recheck, "probe", lambda path: read.append(os.path.basename(path)) or real(path))
    unsearched = history("Short.mp4", detail={"search": [], "attempts": []})
    failed, done = history("Failed.mp4", status="failed"), history("Done.mp4", status="done")
    broken, again = history("Broken.mp4", video=None), history("Night Train.mp4")
    whole_pass(db)
    assert read == ["Broken.mp4", "Night Train.mp4"]
    assert in_line(db) == [again]
    assert [db.get_job(j)["status"] for j in (unsearched, failed, done, broken)] == ["skipped", "failed", "done", "skipped"]


def test_a_file_already_in_line_is_left_alone(db, history):
    """What it tests: a kept entry whose file waits in another, earlier job is not queued a second time."""
    waiting = history("Night Train.mp4", status="queued")
    kept = history("Other name.mp4")
    path = db.get_job(waiting)["path"]
    st = os.stat(path)
    db._exec("UPDATE jobs SET path=?, source_size=?, source_mtime=? WHERE id=?", (path, st.st_size, st.st_mtime, kept))
    assert not db.later_job(path, kept), "only being in line already can hold it back"
    whole_pass(db)
    assert in_line(db) == [waiting] and db.get_job(kept)["status"] == "skipped"


def test_it_runs_once_and_not_for_files_the_fixed_version_kept(db, history):
    """What it tests: a file kept after the pass began is not queued by it; once over, the pass does nothing more, also for a new kept full-range file, and reads no file."""
    before = history("Night Train.mp4")
    assert recheck.full_range(db, limit=1) is False, "one header read: the pass has begun and is not over"
    after = history("Episode 01.mp4", finished=time.time() + 5)
    whole_pass(db)
    assert in_line(db) == [before] and db.get_job(after)["status"] == "skipped"
    late = history("Harbour Lights.mp4", finished=1.0)
    assert recheck.full_range(db) is True
    assert db.get_job(late)["status"] == "skipped" and in_line(db) == [before]


def test_it_works_in_parts_and_goes_on_after_a_restart(db, history, monkeypatch):
    """What it tests: with a part of two files, five kept files take three calls; between the calls the place is noted in the database, and a new start with the same database goes on from there, reading no file twice."""
    read = []
    real = recheck.probe
    monkeypatch.setattr(recheck, "probe", lambda path: read.append(os.path.basename(path)) or real(path))
    ids = [history(f"Clip {n}.mp4", "full" if n % 2 else "limited") for n in range(1, 6)]
    assert recheck.full_range(db, limit=2) is False
    assert db.meta(recheck.FULL_RANGE)["after"] == ids[1] and read == ["Clip 1.mp4", "Clip 2.mp4"]
    from vc.db import Database
    again = Database()   # the app starts again
    assert recheck.full_range(again, limit=2) is False
    assert recheck.full_range(again, limit=2) is True
    assert read == [f"Clip {n}.mp4" for n in range(1, 6)]
    assert in_line(again) == [ids[0], ids[2], ids[4]]


def test_a_stop_ends_a_part_at_once_and_loses_nothing(db, history):
    """What it tests: with the app stopping, a part reads nothing and says it is not over; the next start does the whole pass."""
    job_id = history("Night Train.mp4")
    stop = threading.Event()
    stop.set()
    assert recheck.full_range(db, stop=stop) is False and in_line(db) == []
    whole_pass(db, stop=threading.Event())
    assert in_line(db) == [job_id]


def test_a_paused_queue_stays_paused(db, history):
    """What it tests: the pass changes no setting and marks no file to start; a paused queue holds the requeued file."""
    db.update_settings({"paused": True})
    job_id = history("Night Train.mp4")
    whole_pass(db)
    assert db.settings()["paused"] is True and db.get_job(job_id)["start_now"] == 0


def test_the_log_names_the_job_numbers(db, history, caplog):
    """What it tests: when the pass is over, one line says how many files were read and gives the job numbers queued again; with none found it says so; a fresh installation writes nothing."""
    first, _, second = history("Night Train.mp4"), history("Harbour Lights.mp4", "limited"), history("Episode 01.mp4")
    with caplog.at_level(logging.INFO, logger="mediaconverter"):
        whole_pass(db)
    lines = [r.getMessage() for r in caplog.records if "Full-range video" in r.getMessage()]
    assert len(lines) == 1 and "2 of 3 file(s)" in lines[0] and lines[0].endswith(f"jobs {first}, {second}")
    assert "Night Train" not in lines[0] and "Clips" not in lines[0], "numbers only: the line is safe in a redacted export"


def test_nothing_found_and_nothing_to_read(db, history, caplog):
    """What it tests: an installation with no history ends the pass silently at once; one with only limited-range files says that nothing is run again."""
    from vc.db import Database
    with caplog.at_level(logging.INFO, logger="mediaconverter"):
        assert recheck.full_range(db) is True
        assert not [r for r in caplog.records if "Full-range video" in r.getMessage()]
        db._exec("DELETE FROM settings WHERE key=?", ("_" + recheck.FULL_RANGE,))   # as if the update came later
        history("Harbour Lights.mp4", "limited")
        whole_pass(Database())
    lines = [r.getMessage() for r in caplog.records if "Full-range video" in r.getMessage()]
    assert len(lines) == 1 and "none of the 1 file(s)" in lines[0] and "Nothing is run again" in lines[0]


def test_the_worker_does_it_in_its_background_loop_and_never_at_startup():
    """What it tests: where it is wired. The background loop calls the pass each turn until it is over, a fault ends it for this start without stopping the loop, and the startup code does not read files for it."""
    loop, part, start = (inspect.getsource(f) for f in (worker.Manager._estimate_loop, worker.Manager._full_range_part, worker.Manager.__init__))
    assert "self._full_range_part()" in loop
    assert "recheck.full_range(self.db, stop=self._stop)" in part and "except Exception" in part and "self._full_range_done = True" in part
    assert "full_range" not in start.replace("self._full_range_done = False", "")
    source = inspect.getsource(recheck.full_range) + inspect.getsource(recheck._full_range_again)
    assert "retry_job" in source and "converted_by" in source and "later_job" in source and "ledger_row" in source
