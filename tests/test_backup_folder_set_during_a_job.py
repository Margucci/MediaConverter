"""A backup folder that is set while a file is in work is used when that file's original is replaced.

What is tested: a job copies the settings when it starts. Before the original is replaced the backup
folder is read again from Settings, so a folder chosen in the meantime is used and the original is
not deleted. A folder named at either moment wins over none: clearing the setting while a file is in
work does not turn its backup off. No ffmpeg is needed. What each test checks is stated in its first line.
"""
import os
import threading

import pytest

from vc import config
from vc.pipeline import Pipeline


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, backup = tmp_path / "media", tmp_path / "backup"
    for folder in (media / "Shows" / "Night Train", backup):
        folder.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    from vc.db import Database
    db = Database()
    return db, media, backup


def started(db, media, name="Episode 01.mp4"):
    """A job that has started with the settings as they are now, and has its finished encode ready."""
    src = media / "Shows" / "Night Train" / name
    src.write_bytes(b"the original")
    job_id = db.add_job(str(src), root=str(media), force=True)
    p = Pipeline(db, db.get_job(job_id), db.settings(), threading.Event())
    p.temp_out = p._temp_path(p._destination())
    with open(p.temp_out, "wb") as f:
        f.write(b"the finished encode")
    return p, src


def test_a_folder_set_while_the_file_was_in_work_gets_the_original(place):
    """What it tests: started with no backup folder, folder set before the replace: the original is in that folder, not deleted."""
    db, media, backup = place
    db.update_settings({"output_mode": "replace", "backup_dir": ""})
    p, src = started(db, media)
    db.update_settings({"backup_dir": str(backup)})
    p._place(str(src), p._destination())
    kept = backup / "Shows" / "Night Train" / "Episode 01.mp4"
    assert kept.read_bytes() == b"the original"
    assert (media / "Shows" / "Night Train" / "Episode 01.mkv").read_bytes() == b"the finished encode"
    assert p.detail["original"] == {"replaced": True, "path": str(kept)}


def test_a_changed_folder_is_the_one_used(place, tmp_path):
    """What it tests: started with one backup folder, another set before the replace: the original goes to the one set now."""
    db, media, backup = place
    other = tmp_path / "other"
    other.mkdir()
    db.update_settings({"output_mode": "replace", "backup_dir": str(backup)})
    p, src = started(db, media)
    db.update_settings({"backup_dir": str(other)})
    p._place(str(src), p._destination())
    assert (other / "Shows" / "Night Train" / "Episode 01.mp4").exists() and not os.listdir(backup)


def test_clearing_the_folder_while_a_file_is_in_work_does_not_delete_its_original(place):
    """What it tests: started with a backup folder, setting emptied before the replace: the original is still backed up."""
    db, media, backup = place
    db.update_settings({"output_mode": "replace", "backup_dir": str(backup)})
    p, src = started(db, media)
    db.update_settings({"backup_dir": ""})
    p._place(str(src), p._destination())
    assert (backup / "Shows" / "Night Train" / "Episode 01.mp4").read_bytes() == b"the original"
