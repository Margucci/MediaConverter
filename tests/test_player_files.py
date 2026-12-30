"""Which finished jobs can be played side by side, and from which two files.

What is tested: `compare.pair` takes the two paths from the job's record only, and says
"ready", "unavailable" with the reason shown beside the greyed-out button, or "none" (no
button). Since 0.16.0, by the owner's wish, a conversion whose original cannot be played any more
is "ready" with "single": the converted file is played by itself ("View video") and "why" says
what became of the original. Every row of the table in docs/architecture.md (Side-by-side player) has a test, and
so have files that are gone, changed, or outside the folders the app works in. The last tests
check that a conversion records where the original went. No ffmpeg is needed.
What each test checks is stated in its first line.
"""
import os
from types import SimpleNamespace

import pytest

from vc import compare, config
from vc.pipeline import Pipeline


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, out, backup = tmp_path / "media", tmp_path / "out", tmp_path / "backup"
    for folder in (media / "Night Train", out / "Night Train", backup / "Night Train"):
        folder.mkdir(parents=True)
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    return media, out, backup, {"output_dir": str(out), "backup_dir": str(backup)}


def written(path, size):
    path.write_bytes(b"v" * size)
    return str(path)


def job(src, out, kind="convert", status="done", options=None, **detail):
    return {"id": 7, "kind": kind, "status": status, "path": src, "output_path": out, "source_size": 3000, "output_size": 1200,
            "options": options or {}, "detail": {"result": {"saving_pct": 60.0}, **detail}}


def test_a_conversion_into_the_output_folder_is_ready(place):
    """What it tests: both files exist with the recorded sizes: ready, original from the library, optimized from the output folder."""
    media, out, _, settings = place
    src, made = written(media / "Night Train" / "e01.mkv", 3000), written(out / "Night Train" / "e01.mkv", 1200)
    found = compare.pair(job(src, made, original={"replaced": False, "path": src}), settings)
    assert found == {"state": "ready", "original": os.path.realpath(src), "optimized": os.path.realpath(made)}
    assert compare.availability(job(src, made, original={"replaced": False, "path": src}), settings) == {"state": "ready"}, "the details window is given no paths"


def test_a_test_with_kept_files_is_ready(place):
    """What it tests: a full test from an import list that kept its output plays against the untouched source."""
    media, out, _, settings = place
    src, made = written(media / "Night Train" / "e01.mkv", 3000), written(out / "Night Train" / "e01.mkv", 1200)
    found = compare.pair(job(src, made, kind="test", options={"test_depth": "full", "test_keep": True}), settings)
    assert found["state"] == "ready" and found["original"] == os.path.realpath(src)


def test_a_replaced_original_plays_from_the_backup_folder(place):
    """What it tests: the original was moved to the backup folder and the job recorded where: ready, with that file as the original."""
    media, _, backup, settings = place
    made, kept = written(media / "Night Train" / "e01.mkv", 1200), written(backup / "Night Train" / "e01.mkv", 3000)
    found = compare.pair(job(made, made, original={"replaced": True, "path": kept}), settings)
    assert found == {"state": "ready", "original": os.path.realpath(kept), "optimized": os.path.realpath(made)}


def alone(made, why):
    """What `pair` answers when only the converted file can be played."""
    return {"state": "ready", "single": True, "why": why, "original": os.path.realpath(made), "optimized": os.path.realpath(made)}


def test_a_replaced_original_without_a_backup_plays_the_converted_file_alone(place):
    """What it tests: replaced with no backup folder set: the converted file is played by itself, and the reason says the original was not kept."""
    media, _, _, settings = place
    made = written(media / "Night Train" / "e01.mkv", 1200)
    assert compare.pair(job(made, made, original={"replaced": True, "path": ""}), settings) == alone(made, compare.NOT_KEPT)
    # A converted file that is gone or no longer the file the job wrote leaves nothing to play.
    os.remove(made)
    assert compare.pair(job(made, made, original={"replaced": True, "path": ""}), settings) == {"state": "unavailable", "reason": "The optimized file is no longer where it was."}


def test_an_original_deleted_from_the_backup_folder_plays_the_converted_file_alone(place):
    """What it tests: the record says the original was deleted: "single" with that reason; put back in the library (the converted file removed): still greyed out."""
    media, _, backup, settings = place
    made = written(media / "Night Train" / "e01.mkv", 1200)
    gone = str(backup / "Night Train" / "e01.mkv")
    assert compare.pair(job(made, made, original={"replaced": True, "path": gone, "deleted": 5.0}), settings) == alone(made, compare.DELETED)
    assert compare.pair(job(made, made, original={"replaced": True, "path": gone, "restored": 5.0}), settings) == {"state": "unavailable", "reason": compare.RESTORED}
    assert compare.availability(job(made, made, original={"replaced": True, "path": gone, "deleted": 5.0}), settings) == {"state": "ready", "single": True, "why": compare.DELETED}


def test_a_test_never_plays_alone(place):
    """What it tests: a full test whose source is gone stays greyed out: a test compares, and its source is never the app's to lose."""
    media, out, _, settings = place
    made = written(out / "Night Train" / "e01.mkv", 1200)
    record = job(str(media / "Night Train" / "gone.mkv"), made, kind="test", options={"test_depth": "full"})
    assert compare.pair(record, settings) == {"state": "unavailable", "reason": "The original is no longer where it was."}


def test_a_test_on_samples_only_has_nothing_to_play(place):
    """What it tests: a samples-only test made no full encode, and says so."""
    media, _, _, settings = place
    src = written(media / "Night Train" / "e01.mkv", 3000)
    assert compare.pair(job(src, "", kind="test", options={"test_depth": "samples"}), settings) == {"state": "unavailable", "reason": compare.NO_ENCODE}


def test_a_full_test_that_deleted_its_output_says_why(place):
    """What it tests: a full test without "keep the finished files" discarded its output: greyed out with that explanation."""
    media, _, _, settings = place
    src = written(media / "Night Train" / "e01.mkv", 3000)
    assert compare.pair(job(src, "", kind="test", options={"test_depth": "full"}), settings) == {"state": "unavailable", "reason": compare.TEST_DELETED}


@pytest.mark.parametrize("which, change, said", [
    ("optimized", "gone", "The optimized file is no longer where it was."),
    ("original", "gone", "The original is no longer where it was."),
    ("optimized", "changed", "The optimized file has changed since this job ran."),
    ("original", "changed", "The original has changed since this job ran."),
])
def test_a_file_that_is_gone_or_changed_is_named(place, which, change, said):
    """What it tests: the reason names which of the two files is missing or no longer the size the job recorded; without the original the converted file plays alone."""
    media, out, _, settings = place
    src, made = written(media / "Night Train" / "e01.mkv", 3000), written(out / "Night Train" / "e01.mkv", 1200)
    target = made if which == "optimized" else src
    os.remove(target) if change == "gone" else open(target, "ab").write(b"more")
    found = compare.pair(job(src, made, original={"replaced": False, "path": src}), settings)
    assert found == ({"state": "unavailable", "reason": said} if which == "optimized" else alone(made, said))


@pytest.mark.parametrize("status, kind, detail", [
    ("failed", "convert", {}), ("cancelled", "convert", {}), ("queued", "convert", {}), ("encoding", "convert", {}),
    ("done", "check", {"health": {"verdict": "healthy"}}),
])
def test_jobs_that_converted_nothing_get_no_button(place, status, kind, detail):
    """What it tests: failed, cancelled, unfinished jobs and health checks: no button at all. (A kept original has had "View video" since 0.17.0: see test_view_video_for_a_kept_original.py.)"""
    media, out, _, settings = place
    src, made = written(media / "Night Train" / "e01.mkv", 3000), written(out / "Night Train" / "e01.mkv", 1200)
    record = {**job(src, made, kind=kind, status=status), "detail": detail}
    assert compare.pair(record, settings) == {"state": "none"}
    assert compare.pair({**job(src, "", status="done")}, settings) == {"state": "none"}, "done without an output (the original was kept): nothing to compare"


def test_a_job_from_an_earlier_version_plays_only_when_the_source_is_where_it_was(place):
    """What it tests: without a record of where the original went, an untouched source plays side by side; for a replaced one the converted file plays alone, with the reason."""
    media, out, _, settings = place
    src, made = written(media / "Night Train" / "e01.mkv", 3000), written(out / "Night Train" / "e01.mkv", 1200)
    assert compare.pair(job(src, made), settings)["state"] == "ready"
    replaced = written(media / "Night Train" / "e02.mkv", 1200)
    assert compare.pair(job(replaced, replaced), settings) == alone(replaced, compare.OLDER)
    assert compare.pair(job(str(media / "Night Train" / "was e03.avi"), replaced), settings) == alone(replaced, compare.OLDER)


def test_files_outside_the_apps_folders_are_refused(place, tmp_path):
    """What it tests: a record that points outside the library, the output folder and the backup folder is not played, links included."""
    media, out, backup, settings = place
    src, made = written(media / "Night Train" / "e01.mkv", 3000), written(out / "Night Train" / "e01.mkv", 1200)
    elsewhere_small, elsewhere_big = written(tmp_path / "private.mkv", 1200), written(tmp_path / "private big.mkv", 3000)
    outside_out = "The optimized file is outside the folders this app works in."
    outside_src = "The original is outside the folders this app works in."
    assert compare.pair(job(src, elsewhere_small, original={"replaced": False, "path": src}), settings)["reason"] == outside_out
    # An original outside is never played: the converted file plays alone, and the answer names no path outside.
    assert compare.pair(job(elsewhere_big, made, original={"replaced": False, "path": elsewhere_big}), settings) == alone(made, outside_src)
    assert compare.pair(job(src, made, original={"replaced": True, "path": elsewhere_big}), settings) == alone(made, outside_src)
    link = out / "Night Train" / "link.mkv"   # a link inside the output folder to a file outside it
    os.symlink(elsewhere_small, link)
    assert compare.pair(job(src, str(link), original={"replaced": False, "path": src}), settings)["reason"] == outside_out
    folder = out / "Night Train" / "folder.mkv"
    folder.mkdir()
    assert compare.pair(job(src, str(folder), original={"replaced": False, "path": src}), settings)["state"] == "unavailable", "a folder is not a file"
    # a backup is accepted only inside the backup folder that is set now, and nothing is accepted from an unset folder
    kept = written(backup / "Night Train" / "e01.mkv", 3000)
    assert compare.pair(job(made, made, original={"replaced": True, "path": kept}), {**settings, "backup_dir": ""}) == alone(made, outside_src)
    assert compare.pair(job(src, made, original={"replaced": False, "path": src}), {**settings, "output_dir": ""})["reason"] == outside_out


def test_one_file_is_never_played_against_itself(place):
    """What it tests: a record whose two paths are the same file has no original left to show, so it is never offered as a comparison: the file plays alone."""
    media, _, _, settings = place
    made = written(media / "Night Train" / "e01.mkv", 1200)
    record = {**job(made, made, original={"replaced": False, "path": made}), "source_size": 1200}
    assert compare.pair(record, settings) == alone(made, compare.NOT_KEPT)


@pytest.mark.parametrize("mode, backup_set, replaced", [("directory", False, False), ("replace", True, True), ("replace", False, True)])
def test_a_conversion_records_where_the_original_went(place, mode, backup_set, replaced):
    """What it tests: placing the output writes detail.original: the untouched source, the backup copy, or "" when the original was not kept."""
    media, out, backup, _ = place
    src = written(media / "Night Train" / "e01.avi", 3000)
    temp = written(out / "e01.mkv.vcpart", 1200)
    dest = str(out / "Night Train" / "e01.mkv") if mode == "directory" else str(media / "Night Train" / "e01.mkv")
    p = Pipeline.__new__(Pipeline)
    st = os.stat(src)
    p.job = {"id": 1, "path": src, "root": str(media), "source_size": st.st_size, "source_mtime": st.st_mtime, "options": {}}
    p.s = {"output_mode": mode, "output_dir": str(out), "backup_dir": str(backup) if backup_set else ""}
    p.temp_out, p.detail, p.test, p.keep = temp, {}, False, False
    noted = []
    p.db = SimpleNamespace(ledger_row=lambda path: None, earlier_twins=lambda job_id, folder, stem: [],  # the places are checked again before the move
                           backup_put=lambda *row: noted.append(row))
    p._place(src, dest)
    kept = str(backup / "Night Train" / "e01.avi")
    assert p.detail["original"] == {"replaced": replaced, "path": src if not replaced else kept if backup_set else ""}
    assert os.path.getsize(dest) == 1200 and os.path.exists(src) == (not replaced) and os.path.exists(kept) == backup_set
    assert noted == ([(kept, src, dest, 1)] if backup_set else []), "only a backup the app made is noted for the clean-up"
