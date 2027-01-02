"""A converted file gets the date of its original plus one minute.

What is tested: a converted file carried the moment of its conversion as its date, so a library
sorted by date showed every converted file as new. Now the file that takes an original's place, or
is written to the output folder, carries the original's date plus 60 seconds (the owner's idea: a
media server that goes by the date still sees that the file changed). The app's record of processed
files is written with that date, so the app does not take its own file for a changed one.

Version 0.21.0 alone also held a repair for files converted earlier, with a panel in Settings; it
was removed after it had run, and the last test holds that nothing of it is left.

The whole conversion runs with the CPU encoder on a clip made by ffmpeg. Every name is made up. What
each test checks is stated in its first line.
"""
import os
import shutil

import pytest

from tests.standins import convert, plain_video
from vc import config, filedates, hardware

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
YEAR_2019 = 1557756000.0    # a day in May 2019
LATER = 1600000000.0        # a day in September 2020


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


def test_the_file_is_dated_before_it_is_moved_and_before_the_record_is_written():
    """What it tests: the program's source. The date is set in the one place that moves a finished file (so a conversion, a video copy and a repair all get it), and the record of processed files is written after the move in both callers."""
    import inspect

    from vc import pipeline
    place = inspect.getsource(pipeline.Pipeline._place)
    assert place.index("filedates.stamp(self.temp_out, st)") < place.index("os.replace(")
    source = inspect.getsource(pipeline)
    for at in (i for i in range(len(source)) if source.startswith('self._place(info.path, dest)', i)):
        assert 'self.db.ledger_put(dest, "converted"' in source[at:at + 400]


def test_the_repair_of_earlier_conversions_is_gone(client):
    """What it tests: the one-version repair left nothing behind: no address answers, the module only stamps, and the page has no panel."""
    c, _ = client
    assert c.get("/api/settings/file-dates").status_code == 404 and c.post("/api/settings/file-dates", json={}).status_code in (404, 405)
    assert sorted(n for n in dir(filedates) if not n.startswith("_") and n not in ("annotations", "os", "time")) == ["OFFSET", "stamp", "target"]
    page = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "app.js"), encoding="utf-8").read()
    assert "file-dates" not in page and "fileDates" not in page and "repair of file dates" not in page
