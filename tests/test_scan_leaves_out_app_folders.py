"""Scans pass over the folders the app writes into.

What is tested: the output folder and the backup folder are not listed when a watch folder, a
manual add or a library scan walks a folder above them, so backed-up originals are not queued
again and outputs are not counted as library files. A folder the owner points at directly is
listed. No ffmpeg is needed. What each test checks is stated in its first line.
"""
import os

import pytest

from vc import config, scanner


@pytest.fixture()
def library(tmp_path, monkeypatch):
    media = tmp_path / "media"
    for folder in ("Night Train", "originals/Night Train", "converted/Night Train"):
        (media / folder).mkdir(parents=True)
        (media / folder / "Episode 01.mkv").write_bytes(b"x" * 10)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    from vc.db import Database
    db = Database()
    db.update_settings({"output_dir": str(media / "converted"), "backup_dir": str(media / "originals")})
    return db, media


def test_adding_the_media_folder_queues_only_the_library_files(library):
    """What it tests: one file is found and queued; the copies in the backup and output folders are passed over."""
    db, media = library
    assert scanner.enqueue(db, str(media)) == {"found": 1, "added": 1, "processed": 0}
    assert [j["path"] for j in db.list_jobs(("queued",))] == [str(media / "Night Train" / "Episode 01.mkv")]


def test_a_folder_pointed_at_directly_is_listed(library):
    """What it tests: adding the backup folder itself, or a folder inside it, lists its files: the owner chose it."""
    db, media = library
    assert len(list(scanner.video_files(str(media / "originals"), leave_out=scanner.kept_out(db)))) == 1
    assert len(list(scanner.video_files(str(media / "originals" / "Night Train"), leave_out=scanner.kept_out(db)))) == 1


def test_without_the_two_folders_everything_is_listed(library):
    """What it tests: the walk itself is unchanged; only the named folders are left out, and an empty backup setting leaves nothing out."""
    db, media = library
    assert len(list(scanner.video_files(str(media)))) == 3
    db.update_settings({"backup_dir": ""})
    assert scanner.kept_out(db) == [os.path.realpath(media / "converted")]
    assert len(list(scanner.video_files(str(media), leave_out=scanner.kept_out(db)))) == 2


def test_the_library_scan_does_not_count_them(library):
    """What it tests: the catalog behind the Statistics rings holds the library file only."""
    db, media = library
    from vc import testbench
    testbench.scan(db, [str(media)])
    assert [row["path"] for row in db.catalog([str(media)])] == [str(media / "Night Train" / "Episode 01.mkv")]
