"""A conversion never takes the name of another file.

What is tested: the output is always named after the source with ".mkv". When that name belongs
to a different file, the job fails before any encoding, both files stay as they were, and the
file is listed on the Issues page (kind "Output name taken"). The same holds in the output
folder, for a name that is taken while the file is in work, and for two files in work that
would get the same name. Each job writes to a temp file of its own.
Needs ffmpeg (a short clip is made); nothing is encoded by the app.
What each test checks is stated in its first line.
"""
import os
import subprocess
import threading

import pytest

from vc import config
from vc.pipeline import Failed, Pipeline, temp_name
from vc.tools import FFMPEG


@pytest.fixture()
def library(tmp_path, monkeypatch):
    media, out = tmp_path / "media", tmp_path / "out"
    (media / "Night Train").mkdir(parents=True), out.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    src = media / "Night Train" / "Episode 01.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=21", "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
    from vc.db import Database
    db = Database()
    db.update_settings({"hardware": "cpu", "output_dir": str(out)})
    return db, media, out, src


def run(db, src, **settings):
    db.update_settings(settings)
    job_id = db.add_job(str(src), root=os.path.dirname(str(src)))
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    return db.get_job(job_id)


def test_replace_mode_fails_when_the_mkv_name_belongs_to_another_file(library):
    """What it tests: "Episode 01.mp4" beside a different "Episode 01.mkv": failed, both untouched, one entry on the Issues list, no temp file."""
    db, media, _, src = library
    other = media / "Night Train" / "Episode 01.mkv"
    other.write_bytes(b"a different film that happens to share the name")
    before = src.read_bytes()
    job = run(db, src, output_mode="replace")
    assert job["status"] == "failed" and '"Episode 01.mkv"' in job["message"] and "another file with that name" in job["message"]
    assert "original is untouched" in job["message"] and "Rename one of the two" in job["message"]
    assert src.read_bytes() == before and other.read_bytes() == b"a different film that happens to share the name"
    listed = db.issues()
    assert [i["kind"] for i in listed] == ["name_conflict"] and listed[0]["path"] == str(src)
    assert "sampling" not in job["detail"] and "encode" not in job["detail"], "it stops before any work on the picture"
    assert sorted(os.listdir(src.parent)) == ["Episode 01.mkv", "Episode 01.mp4"]
    assert not job["detail"].get("needs_program_change"), "this one is the owner's to settle, not a program change"


def test_the_output_folder_is_treated_the_same(library):
    """What it tests: output-folder mode fails on a file of that name that the app did not write for this source."""
    db, media, out, src = library
    (out / "Night Train").mkdir()
    taken = out / "Night Train" / "Episode 01.mkv"
    taken.write_bytes(b"someone else's file")
    job = run(db, src)
    assert job["status"] == "failed" and "another file with that name" in job["message"]
    assert taken.read_bytes() == b"someone else's file" and [i["kind"] for i in db.issues()] == ["name_conflict"]


def test_a_file_may_write_its_own_earlier_output_again(library):
    """What it tests: the record says this source's output is at that place, so a forced second run is not a conflict."""
    db, media, out, src = library
    (out / "Night Train").mkdir()
    dest = out / "Night Train" / "Episode 01.mkv"
    dest.write_bytes(b"the earlier output")
    db.ledger_put(str(src), "converted", f"output at {dest}", "0.11.0")
    job_id = db.add_job(str(src), root=str(media), force=True)
    p = Pipeline(db, db.get_job(job_id), db.settings(), threading.Event())
    p._check_places()  # no error
    assert p._destination() == str(dest)


def test_the_name_is_checked_again_right_before_the_move(library):
    """What it tests: a file that takes the name while the job is encoding stops the move; the original and the newcomer stay."""
    db, media, _, src = library
    db.update_settings({"output_mode": "replace"})
    job_id = db.add_job(str(src), root=str(media))
    p = Pipeline(db, db.get_job(job_id), db.settings(), threading.Event())
    dest = p._destination()
    p._check_places()  # free at the start
    p.temp_out = p._temp_path(dest)
    open(p.temp_out, "wb").write(b"the finished encode")
    newcomer = media / "Night Train" / "Episode 01.mkv"
    newcomer.write_bytes(b"copied in meanwhile")
    with pytest.raises(Failed, match="another file with that name"):
        p._place(str(src), dest)
    assert newcomer.read_bytes() == b"copied in meanwhile" and src.exists()


def test_two_files_in_work_never_share_a_temp_file_or_a_name(library):
    """What it tests: "Episode 01.mp4" and "Episode 01.avi" in one folder: separate temp files, and the later job fails while the earlier one is in work."""
    db, media, _, src = library
    twin = media / "Night Train" / "Episode 01.avi"
    twin.write_bytes(src.read_bytes())
    db.update_settings({"output_mode": "replace"})
    first, second = db.add_job(str(src), root=str(media)), db.add_job(str(twin), root=str(media))
    db.update_job(first, status="encoding")
    a, b = (Pipeline(db, db.get_job(i), db.settings(), threading.Event()) for i in (first, second))
    assert a._destination() == b._destination()
    assert temp_name(a._destination(), first) != temp_name(b._destination(), second)
    assert os.path.basename(a._temp_path(a._destination())) == f".Episode 01.mkv.{first}.vcpart"
    a._check_places()  # the earlier job keeps the name
    with pytest.raises(Failed, match=r"another file in work now gets the same name \(Episode 01.mp4\)"):
        b._check_places()
    db.update_job(first, status="done")
    b._check_places()  # nothing else is in work: free until a file of that name exists


def test_a_name_with_like_wildcards_matches_only_itself(library):
    """What it tests: "%" and "_" in a file name are plain characters when twins are looked up."""
    db, media, _, src = library
    odd = media / "Night Train" / "100%_done.mp4"
    odd.write_bytes(src.read_bytes())
    first = db.add_job(str(src), root=str(media))
    db.update_job(first, status="encoding")
    second = db.add_job(str(odd), root=str(media))
    assert db.earlier_twins(second, str(media / "Night Train"), "100%_done") == []
    assert [j["id"] for j in db.earlier_twins(second, str(media / "Night Train"), "Episode 01")] == [first]


def test_the_kind_is_known_to_the_issues_list():
    """What it tests: the new kind has a label, and is neither handled by the app itself nor left off the list."""
    from vc import issues
    assert issues.KINDS["name_conflict"] == "Output name taken"
    assert "name_conflict" not in issues.HANDLED and "name_conflict" not in issues.JOB_ONLY
