"""A converted file gets the date of its original plus one minute, and earlier conversions can be given it afterwards.

What is tested: a converted file carried the moment of its conversion as its date, so a library
sorted by date showed every converted file as new. Now the file that takes an original's place, or
is written to the output folder, carries the original's date plus 60 seconds (the owner's idea: a
media server that goes by the date still sees that the file changed). The app's record of processed
files is written with that date, so the app does not take its own file for a changed one.

Files converted by earlier versions are repaired only on request, one file first and then the rest
(the owner tries one before the others). The repair sets a date and nothing else, and only on a
file that is exactly as the app left it: a file that was changed since, is gone, or is waited for by
a job is left alone and counted by its reason. The record of processed files and the library scan
follow the new date in the same moment. The original in the backup folder is never touched.

The whole conversion runs with the CPU encoder on a clip made by ffmpeg; the repair runs on files
that stand in for conversions (`aged` below). Every name is made up. What each test checks is stated
in its first line.
"""
import os
import shutil
import time

import pytest

from conftest import sign_in
from test_auth import member
from tests.standins import convert, plain_video
from vc import api, config, filedates, hardware

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
YEAR_2019 = 1557756000.0    # a day in May 2019
LATER = 1600000000.0        # a day in September 2020
NOW_ISH = 50                # seconds ago an earlier version finished its file


def aged(db, media, backup, name, at=YEAR_2019, renamed=True, new=b"n" * 2000):
    """What a conversion by an earlier version left behind: the original (dated `at`) in the backup folder, the converted
    file in the library with the date of its conversion, and the records as the pipeline wrote them. Returns (job id, converted file, backup)."""
    src = media / name
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b"o" * 5000)
    os.utime(src, (at, at))
    job_id = db.add_job(str(src), root=str(media))
    target = backup / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(target))
    out = src.with_suffix(".mkv") if renamed else src
    out.write_bytes(new)
    made = time.time() - NOW_ISH
    os.utime(out, (made, made))
    db.update_job(job_id, status="done", progress=1, output_path=str(out), output_size=len(new), finished=made,
                  detail={"original": {"replaced": True, "path": str(target)}, "result": {"saving_pct": 60.0}})
    db.ledger_put(str(out), "converted", "", "test")
    db.backup_put(str(target), str(src), str(out), job_id)
    return job_id, out, target


def wait_for_the_run(c, seconds=20.0):
    end = time.time() + seconds
    while time.time() < end:
        got = c.get("/api/settings/file-dates").json()
        if not got["running"]:
            return got
        time.sleep(0.05)
    raise AssertionError("the repair did not end")


def date_of(path):
    return os.stat(path).st_mtime


# ---- a new conversion ------------------------------------------------------------------------------

def test_the_date_is_the_originals_plus_one_minute_and_never_in_the_future():
    """What it tests: the date a converted file gets is 60 seconds after its original's; an original dated in the future gives the present moment, and no date on record gives none."""
    assert filedates.target(YEAR_2019, now=LATER) == YEAR_2019 + 60
    assert filedates.target(LATER + 500, now=LATER) == LATER
    assert filedates.target(0, now=LATER) is None and filedates.target(None, now=LATER) is None


@real
def test_a_whole_conversion_leaves_a_file_with_the_originals_date_plus_one_minute(tmp_path, monkeypatch):
    """What it tests: converted from start to end in both output modes, the new file carries the original's date plus 60 seconds, the record of processed files holds that date (the file is not taken for a new one), and an original that stays is untouched."""
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    made = plain_video(media / "made.mp4", size="320x180", seconds=24, matrix="smpte170m", crf=10)
    kept, replaced = media / "Harbour Lights.mp4", media / "Night Train.mp4"
    shutil.copy(made, kept)
    shutil.move(made, replaced)
    for path in (kept, replaced):
        os.utime(path, (YEAR_2019, YEAR_2019))

    job = convert(kept, tmp_path / "out")
    assert job["status"] == "done", job["message"]
    out = job["output_path"]
    assert os.path.dirname(out).startswith(str(tmp_path / "out"))
    assert abs(date_of(out) - (YEAR_2019 + 60)) < 2 and date_of(kept) == YEAR_2019, "the output has the date, the original its own"
    assert abs(job["detail"]["file_date"]["set"] - (YEAR_2019 + 60)) < 2 and job["detail"]["file_date"]["source"] == YEAR_2019

    job = convert(replaced, tmp_path / "out", output_mode="replace", backup_dir="")
    assert job["status"] == "done", job["message"]
    out = job["output_path"]
    assert os.path.dirname(out) == str(media) and not replaced.exists() or out == str(replaced)
    assert abs(date_of(out) - (YEAR_2019 + 60)) < 2
    from vc.db import Database
    db = Database()
    st = os.stat(out)
    seen = db.ledger_seen(out, st.st_size, st.st_mtime)
    assert seen and seen["outcome"] == "converted", "the app knows its own file by this date"
    assert db.conversions_without_date(count=True) == 0, "nothing is left for the repair"


# ---- files converted by earlier versions -----------------------------------------------------------

def test_nothing_is_repaired_by_itself_and_the_panel_counts_without_reading_a_file(stored, monkeypatch):
    """What it tests: after a start with earlier conversions on record no date has moved; the state counts them from the records alone, without asking the file system about any file."""
    c, media, backup = stored
    made = [aged(api.db, media, backup, f"Night Train/Episode 0{n}.mp4") for n in (1, 2, 3)]
    before = [date_of(out) for _, out, _ in made]
    asked = []
    monkeypatch.setattr(filedates, "look", lambda *a, **k: asked.append(a))
    monkeypatch.setattr(filedates, "set_one", lambda *a, **k: asked.append(a))
    got = c.get("/api/settings/file-dates").json()
    assert (got["open"], got["running"], got["last"], got["offset"]) == (3, None, None, 60)
    assert asked == [] and [date_of(out) for _, out, _ in made] == before


def test_one_file_first_then_the_rest(stored, caplog):
    """What it tests: the first request sets the date on one file only (the newest conversion) and says which; the second sets it on all the others in the background; every file then has its original's date plus 60 seconds and the app still knows each as its own."""
    c, media, backup = stored
    db = api.db
    made = [aged(db, media, backup, f"Night Train/Episode 0{n}.mp4", at=YEAR_2019 + n * 86400) for n in (1, 2, 3, 4)]
    db.catalog_put([{"path": str(made[3][1]), "size": os.path.getsize(made[3][1]), "mtime": date_of(made[3][1]), "traits": {}, "facts": {}}])

    first = c.post("/api/settings/file-dates", json={}).json()
    assert first["done"]["state"] == "set" and first["done"]["job"] == made[3][0], "the newest conversion"
    assert abs(date_of(made[3][1]) - (YEAR_2019 + 4 * 86400 + 60)) < 2
    assert all(time.time() - date_of(out) < 300 for _, out, _ in made[:3]), "the others still carry the date of their conversion"
    assert first["open"] == 3 and first["last"]["tried"]["job"] == made[3][0]
    assert db._exec("SELECT mtime FROM catalog WHERE path=?", (str(made[3][1]),)).fetchone()["mtime"] == pytest.approx(date_of(made[3][1]), abs=2), "the library scan's row follows"

    with caplog.at_level("INFO", logger="mediaconverter"):
        started = c.post("/api/settings/file-dates", json={"everything": True})
        assert started.status_code == 200
        done = wait_for_the_run(c)
    assert done["open"] == 0 and done["last"]["run"]["set"] == 3 and done["last"]["run"]["total"] == 3 and done["last"]["run"]["left"] == {}
    for n, (job_id, out, target) in enumerate(made, 1):
        st = os.stat(out)
        assert abs(st.st_mtime - (YEAR_2019 + n * 86400 + 60)) < 2, n
        seen = db.ledger_seen(str(out), st.st_size, st.st_mtime)
        assert seen and seen["outcome"] == "converted", "the record of processed files holds the new date"
        assert date_of(target) == YEAR_2019 + n * 86400, "the original in the backup folder is untouched"
        assert out.read_bytes() == b"n" * 2000, "nothing but the date changed"
        assert db.get_job(job_id)["detail"]["file_date"]["set"] == pytest.approx(st.st_mtime, abs=2)
    assert "File dates: 3 of 3 converted file(s) got the date of their original plus one minute" in caplog.text

    again = c.post("/api/settings/file-dates", json={"everything": True})
    assert again.status_code == 200 and wait_for_the_run(c)["last"]["run"]["total"] == 0, "a second run finds nothing to do"


def test_a_named_job_can_be_tried(stored):
    """What it tests: the first step takes a job number too; a number that is no finished conversion changes nothing."""
    c, media, backup = stored
    a, b = (aged(api.db, media, backup, f"Harbour Lights/Part {n}.mp4") for n in (1, 2))
    got = c.post("/api/settings/file-dates", json={"job": a[0]}).json()
    assert got["done"]["state"] == "set" and got["done"]["job"] == a[0] and abs(date_of(a[1]) - (YEAR_2019 + 60)) < 2
    assert time.time() - date_of(b[1]) < 300
    assert c.post("/api/settings/file-dates", json={"job": 987654}).json()["done"]["state"] == "unknown"


def test_a_file_that_is_not_as_the_app_left_it_is_left_alone(stored):
    """What it tests: a converted file whose content or date somebody changed, a file that is gone, a file a job waits for and a file that has the date already keep what they have; each is counted under its reason, and the file a job waits for stays open for a later run."""
    c, media, backup = stored
    db = api.db
    names = ("changed content", "changed date", "gone", "waited for", "right already", "plain")
    made = {name: aged(db, media, backup, f"Night Train/{name}.mp4") for name in names}
    made["changed content"][1].write_bytes(b"x" * 2500)
    os.utime(made["changed date"][1], (LATER, LATER))
    made["gone"][1].unlink()
    assert db.add_job(str(made["waited for"][1]), root=str(media), force=True)
    os.utime(made["right already"][1], (YEAR_2019 + 60, YEAR_2019 + 60))
    kept = {name: date_of(made[name][1]) for name in names if name not in ("gone", "plain")}

    assert c.post("/api/settings/file-dates", json={"job": made["plain"][0]}).json()["done"]["state"] == "set"
    for name in ("changed content", "changed date", "gone", "waited for", "right already"):
        expected = {"changed content": "changed", "changed date": "changed", "gone": "gone", "waited for": "busy", "right already": "right"}[name]
        assert c.post("/api/settings/file-dates", json={"job": made[name][0]}).json()["done"]["state"] == expected, name
    assert c.post("/api/settings/file-dates", json={"everything": True}).status_code == 200
    done = wait_for_the_run(c)
    assert done["last"]["run"]["set"] == 0 and done["last"]["run"]["left"] == {"changed": 2, "gone": 1, "busy": 1, "right": 1}
    assert {name: date_of(made[name][1]) for name in kept} == kept
    assert done["open"] == 1, "only the file a job waits for is still open"


def test_a_file_converted_twice_goes_back_to_the_first_original(stored):
    """What it tests: when a converted file was converted again, the second job's source was the first conversion; the date comes from the first original, and only the newest job of a file is counted."""
    c, media, backup = stored
    db = api.db
    first, out, _ = aged(db, media, backup, "Harbour Lights/Film.mp4", renamed=False)
    second = db.add_job(str(out), root=str(media), force=True)
    made = time.time() - 20
    out.write_bytes(b"m" * 1500)
    os.utime(out, (made, made))
    db.update_job(second, status="done", progress=1, output_path=str(out), output_size=1500, finished=made, detail={"result": {"saving_pct": 25.0}})
    db.ledger_put(str(out), "converted", "", "test")
    assert c.get("/api/settings/file-dates").json()["open"] == 1
    got = c.post("/api/settings/file-dates", json={}).json()
    assert got["done"]["state"] == "set" and got["done"]["job"] == second
    assert abs(date_of(out) - (YEAR_2019 + 60)) < 2
    assert first != second and got["open"] == 0


def test_a_conversion_that_was_put_back_in_line_is_no_candidate(stored):
    """What it tests: a job whose record was cleared by Retry, and a kept original, are not counted and not touched."""
    c, media, backup = stored
    db = api.db
    job_id, out, _ = aged(db, media, backup, "Night Train/Episode 07.mp4")
    st = os.stat(out)
    assert db.retry_job(job_id, st.st_size, st.st_mtime)
    kept = media / "Night Train" / "Episode 08.mp4"
    kept.write_bytes(b"k" * 900)
    other = db.add_job(str(kept), root=str(media))
    db.update_job(other, status="skipped", message="Would not save enough", finished=time.time(), detail={})
    before = (date_of(out), date_of(kept))
    assert c.get("/api/settings/file-dates").json()["open"] == 0
    assert c.post("/api/settings/file-dates", json={}).json()["done"]["state"] == "none"
    assert (date_of(out), date_of(kept)) == before


def test_only_an_admin_sets_dates(stored):
    """What it tests: an Operator and a Viewer who have set their own passwords can read the count and are refused the change; signed out, nothing answers."""
    c, media, backup = stored
    job_id, out, _ = aged(api.db, media, backup, "Night Train/Episode 09.mp4")
    before = date_of(out)
    for role in ("operator", "viewer"):
        who = member(c, f"the{role}", role)
        assert who.get("/api/settings/file-dates").status_code == 200
        assert who.post("/api/settings/file-dates", json={}).status_code == 403
        assert who.post("/api/settings/file-dates", json={"everything": True}).status_code == 403
    from fastapi.testclient import TestClient
    out_of = TestClient(c.app)
    assert out_of.get("/api/settings/file-dates").status_code == 401 and out_of.post("/api/settings/file-dates", json={}).status_code == 401
    assert date_of(out) == before
    assert sign_in is not None


def test_the_file_is_dated_before_it_is_moved_and_before_the_record_is_written():
    """What it tests: the program's source. The date is set in the one place that moves a finished file (so a conversion, a video copy and a repair all get it), and the record of processed files is written after the move in both callers."""
    import inspect

    from vc import pipeline
    place = inspect.getsource(pipeline.Pipeline._place)
    assert place.index("filedates.stamp(self.temp_out, st)") < place.index("os.replace(")
    source = inspect.getsource(pipeline)
    for at in (i for i in range(len(source)) if source.startswith('self._place(info.path, dest)', i)):
        assert 'self.db.ledger_put(dest, "converted"' in source[at:at + 400]
