"""The backup folder and the output folder are checked before anything is written to them.

What is tested: a folder that is missing, is not on mounted storage, cannot be written to, or is
a media folder is refused when it is saved in Settings and again before each file. A file that
meets such a folder fails with its original untouched, and the record of analyzed files is not
written, so the file is taken up again once the folder is right. A backup that is already there
is never overwritten, and backups and outputs keep their path below the media folder.
No ffmpeg is needed. What each test checks is stated in its first line.
"""
import os
import threading

import pytest

from vc import config, folders
from vc.pipeline import Failed, Pipeline


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, out, backup = tmp_path / "media", tmp_path / "out", tmp_path / "backup"
    for folder in (media / "Shows" / "Night Train", out, backup):
        folder.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    from vc.db import Database
    db = Database()
    db.update_settings({"output_dir": str(out), "backup_dir": str(backup), "output_mode": "replace"})
    return db, media, out, backup


def source(folder, name="Episode 01.avi", data=b"the original"):
    path = folder / name
    path.write_bytes(data)
    return path


def pipeline(db, src, root):
    job_id = db.add_job(str(src), root=str(root), force=True)
    p = Pipeline(db, db.get_job(job_id), db.settings(), threading.Event())
    p.temp_out = p._temp_path(p._destination())
    with open(p.temp_out, "wb") as f:
        f.write(b"the finished encode")
    return p


def test_a_missing_backup_folder_stops_the_file_and_leaves_the_original(place):
    """What it tests: the backup folder is gone when the file is to be replaced: Failed, original in place, nothing in the record of analyzed files."""
    db, media, _, backup = place
    src = source(media / "Shows" / "Night Train")
    p = pipeline(db, src, media)
    os.rmdir(backup)
    with pytest.raises(Failed, match="does not exist") as caught:
        p._place(str(src), p._destination())
    assert "The original was not replaced" in str(caught.value) and caught.value.remember is False
    assert src.read_bytes() == b"the original" and not os.path.exists(p._destination())


def test_a_whole_job_fails_at_the_start_without_a_record(place, monkeypatch):
    """What it tests: run through Pipeline.run, the check comes before any encoding and the file can be queued again without forcing."""
    db, media, _, backup = place
    src = source(media / "Shows" / "Night Train")
    os.rmdir(backup)
    from vc import pipeline as pl
    monkeypatch.setattr(pl, "probe", lambda path: object())
    monkeypatch.setattr(pl, "source_facts", lambda info: {})
    monkeypatch.setattr(Pipeline, "_check_supported", lambda self, info, codec: None)
    monkeypatch.setattr(Pipeline, "_check_container", lambda self, info: None)
    job_id = db.add_job(str(src), root=str(media))
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    job = db.get_job(job_id)
    assert job["status"] == "failed" and "backup folder" in job["message"] and "does not exist" in job["message"]
    assert db.ledger_stats() == {} and src.read_bytes() == b"the original"
    assert db.add_job(str(src), root=str(media)) is not None, "taken up again once the folder is back"
    assert db.issues() == [], "a folder that is missing is not a matter for the Issues page"


def test_an_output_folder_that_would_be_created_inside_the_container_is_refused(place, tmp_path, monkeypatch):
    """What it tests: the output folder does not exist and the nearest folder above it is the container's own: the job fails, nothing is created."""
    db, media, out, _ = place
    db.update_settings({"output_mode": "directory", "output_dir": str(tmp_path / "unmounted" / "output")})
    monkeypatch.setattr(folders, "on_container_storage", lambda path: path == str(tmp_path))
    src = source(media / "Shows" / "Night Train")
    job_id = db.add_job(str(src), root=str(media))
    with pytest.raises(Failed, match="not on mounted storage") as caught:
        Pipeline(db, db.get_job(job_id), db.settings(), threading.Event())._check_places()
    assert "Nothing was written" in str(caught.value) and not (tmp_path / "unmounted").exists()


def test_a_folder_inside_the_container_is_refused(place, monkeypatch):
    """What it tests: a folder on the container's own layer (same device as "/") is named as not on mounted storage."""
    db, media, out, backup = place
    monkeypatch.setattr(folders, "on_container_storage", lambda path: path == str(backup))
    assert "inside the container and not on mounted storage" in folders.problem(str(backup), "backup folder")
    assert folders.problem(str(out), "output folder") == ""
    src = source(media / "Shows" / "Night Train")
    with pytest.raises(Failed, match="not on mounted storage"):
        pipeline(db, src, media)._check_places()
    assert src.exists()


def test_what_else_is_refused(place, tmp_path):
    """What it tests: no path, a relative path, a file, a media folder and a folder above the media folder are refused; a folder inside a media folder is fine."""
    db, media, out, backup = place
    assert "not set to a full path" in folders.problem("", "backup folder")
    assert "not set to a full path" in folders.problem("backups", "backup folder")
    assert "does not exist" in folders.problem(str(source(out, "a file")), "output folder")
    assert "does not exist" in folders.problem(str(out / "not yet"), "backup folder"), "a backup folder must be there"
    assert folders.problem(str(out / "not" / "yet"), "output folder", create=True) == "", "an output folder may be created on mounted storage"
    assert "does not exist" in folders.problem(str(out / "a file" / "below"), "output folder", create=True)
    assert "is a media folder or holds one" in folders.problem(str(media), "output folder")
    assert "is a media folder or holds one" in folders.problem(str(tmp_path), "backup folder")
    (media / "originals").mkdir()
    assert folders.problem(str(media / "originals"), "backup folder") == ""


def test_an_existing_backup_is_never_overwritten(place):
    """What it tests: a second original with the same path gets a number; the first backup keeps its content."""
    db, media, _, backup = place
    kept = backup / "Shows" / "Night Train"
    kept.mkdir(parents=True)
    (kept / "Episode 01.avi").write_bytes(b"the first backup")
    src = source(media / "Shows" / "Night Train")
    p = pipeline(db, src, media)
    p._place(str(src), p._destination())
    assert (kept / "Episode 01.avi").read_bytes() == b"the first backup"
    assert (kept / "Episode 01 (2).avi").read_bytes() == b"the original"
    assert p.detail["original"] == {"replaced": True, "path": str(kept / "Episode 01 (2).avi")}
    assert open(p._destination(), "rb").read() == b"the finished encode" and not src.exists()
    assert folders.free_name(str(kept / "Episode 01.avi")).endswith("Episode 01 (3).avi")


def test_backups_keep_the_path_below_the_media_folder_however_the_file_was_queued(place):
    """What it tests: a season folder queued on its own, and a single file, still land under Shows/Night Train in the backup folder."""
    db, media, _, backup = place
    season = media / "Shows" / "Night Train"
    for root in (season, media, ""):
        src = source(season)
        p = pipeline(db, src, root)
        p._place(str(src), p._destination())
        assert p.detail["original"]["path"].startswith(str(backup / "Shows" / "Night Train" / "Episode 01")), root
        os.remove(p._destination())
        db.update_job(p.job["id"], status="done")


def test_outputs_keep_the_path_below_the_media_folder(place):
    """What it tests: two seasons queued one by one with the same file names get separate places in the output folder."""
    db, media, out, _ = place
    db.update_settings({"output_mode": "directory"})
    (media / "Shows" / "Harbour Lights").mkdir()
    a, b = source(media / "Shows" / "Night Train"), source(media / "Shows" / "Harbour Lights")
    dests = [Pipeline(db, db.get_job(db.add_job(str(s), root=str(s.parent))), db.settings(), threading.Event())._destination() for s in (a, b)]
    assert dests == [str(out / "Shows" / "Night Train" / "Episode 01.mkv"), str(out / "Shows" / "Harbour Lights" / "Episode 01.mkv")]


def test_with_two_media_folders_each_keeps_its_own_name(place, tmp_path, monkeypatch):
    """What it tests: the same path below two media folders does not collide: the media folder's name leads."""
    db, media, out, _ = place
    second = tmp_path / "films"
    second.mkdir()
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media), str(second)])
    assert folders.below_media(str(media / "a" / "x.mkv")) == os.path.join("media", "a", "x.mkv")
    assert folders.below_media(str(second / "a" / "x.mkv")) == os.path.join("films", "a", "x.mkv")
    assert folders.below_media(str(tmp_path / "elsewhere" / "x.mkv")) == ""


def test_the_output_and_backup_folder_may_be_the_same(place):
    """What it tests: one folder for both settings passes the checks in both modes (only one is in use per mode)."""
    db, media, out, _ = place
    db.update_settings({"backup_dir": str(out)})
    src = source(media / "Shows" / "Night Train")
    p = pipeline(db, src, media)
    p._place(str(src), p._destination())
    assert p.detail["original"]["path"] == str(out / "Shows" / "Night Train" / "Episode 01.avi")


def test_the_original_goes_back_when_the_new_file_cannot_take_its_place(place, monkeypatch):
    """What it tests: the backup succeeded but the swap failed: the original is moved back and the error is passed on."""
    db, media, _, backup = place
    src = source(media / "Shows" / "Night Train")
    p = pipeline(db, src, media)
    from vc import pipeline as pl
    real = os.replace

    def refuse(a, b):
        if a == p.temp_out:
            raise OSError(28, "No space left on device")
        return real(a, b)
    monkeypatch.setattr(pl.os, "replace", refuse)
    with pytest.raises(OSError):
        p._place(str(src), p._destination())
    assert src.read_bytes() == b"the original" and not list(backup.rglob("*.avi"))


def test_settings_refuse_a_folder_that_cannot_be_used(client, tmp_path):
    """What it tests: PUT /api/settings answers 400 with the reason and saves nothing; a good folder is saved; other settings are not held up by a bad stored folder."""
    c, media = client
    good = tmp_path / "originals"
    good.mkdir()
    res = c.put("/api/settings", json={"backup_dir": str(tmp_path / "missing")})
    assert res.status_code == 400 and "backup folder" in res.json()["detail"] and "Nothing was saved" in res.json()["detail"]
    assert c.put("/api/settings", json={"output_dir": str(tmp_path / "missing")}).status_code == 200, "created at the first output"
    for key, what in (("backup_dir", "backup folder"), ("output_dir", "output folder")):
        res = c.put("/api/settings", json={key: str(media)})
        assert res.status_code == 400 and what in res.json()["detail"] and "media folder" in res.json()["detail"]
        assert c.put("/api/settings", json={key: str(good)}).status_code == 200
    assert c.put("/api/settings", json={"backup_dir": ""}).status_code == 200, "no backup folder is a choice, not a fault"
    from vc import api
    api.db.update_settings({"backup_dir": str(tmp_path / "vanished")})
    assert c.put("/api/settings", json={"vmaf_target": 95}).status_code == 200
    res = c.put("/api/settings", json={"output_mode": "replace"})
    assert res.status_code == 400 and "backup folder" in res.json()["detail"], "switching to the mode that uses the folder checks it"
    assert c.get("/api/settings").json()["output_mode"] == "directory"
