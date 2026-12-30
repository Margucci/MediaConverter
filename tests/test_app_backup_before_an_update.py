"""At the first start of another version the data is backed up as the earlier version left it, before anything changes it.

What is tested: a start on data that another version wrote (or that carries no version note, as every
installation older than 0.16.0) makes a "Before update" backup before the database is opened, so the copy
holds the data without this version's upgrade steps; a later start of the same version makes none; a new
installation with no data makes none; when that backup cannot be written the app still starts and shows
the failed backup with its reason; old backups are cleaned up by the stored number of days. What each test
checks is stated in its first line.
"""
import json
import os
import sqlite3
import time
import zipfile

from conftest import restart
from vc import __version__, api, appbackup, config, log


def backups():
    return [f for f in appbackup.listing(os.path.join(config.DATA_DIR, "backups"))]


def test_a_new_installation_makes_no_update_backup(fresh):
    """What it tests: the first start ever has nothing to back up; it notes its version, and the next start of the same version backs up nothing either."""
    c, media = fresh
    assert backups() == [] and api.db.meta(appbackup.VERSION_NOTE) == __version__
    c.__exit__(None, None, None)
    with restart():
        assert backups() == [] and api.db.meta(appbackup.LAST) is None
    c.__enter__()


def test_the_first_start_of_another_version_backs_up_the_data_as_it_was(fresh):
    """What it tests: data last run by "0.15.2" is copied before the start changes it; the list shows the backup as "Before update"."""
    c, media = fresh
    api.db.set_meta(appbackup.VERSION_NOTE, "0.15.2")
    api.db.set_meta("made_up_note", "as the earlier version left it")
    c.__exit__(None, None, None)
    with restart() as again:
        found = backups()
        assert len(found) == 1 and found[0]["kind"] == "update" and found[0]["label"] == "Before update"
        with zipfile.ZipFile(os.path.join(config.DATA_DIR, "backups", found[0]["name"])) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["kind"] == "update" and manifest["full"] is True and manifest["data_version"] == "0.15.2" and manifest["version"] == __version__
            copy = os.path.join(config.TEMP_DIR, "copy.db")
            open(copy, "wb").write(zf.read("data.db"))
        conn = sqlite3.connect(copy)
        notes = dict(conn.execute("SELECT key, value FROM settings WHERE key LIKE '\\_%' ESCAPE '\\'").fetchall())
        conn.close()
        assert json.loads(notes["_app_version"]) == "0.15.2" and "_made_up_note" in notes, "the copy is the data before this start touched it"
        assert api.db.meta(appbackup.VERSION_NOTE) == __version__
        last = api.db.meta(appbackup.LAST)
        assert last["ok"] is True and last["kind"] == "update" and last["name"] == found[0]["name"] and api.db.meta(appbackup.GOOD) == last
        text = "\n".join(open(f, errors="replace").read() for f in log.files())
        assert "New version: the data as version 0.15.2 left it was backed up" in text
    with restart():
        assert len(backups()) == 1, "the same version starting again makes no second one"
    c.__enter__()


def test_data_without_a_version_note_counts_as_an_earlier_version(fresh):
    """What it tests: every installation older than 0.16.0 has no note; its first start on this version is backed up too."""
    c, media = fresh
    api.db._exec("DELETE FROM settings WHERE key='_app_version'")
    c.__exit__(None, None, None)
    with restart():
        found = backups()
        assert len(found) == 1 and found[0]["kind"] == "update"
        with zipfile.ZipFile(os.path.join(config.DATA_DIR, "backups", found[0]["name"])) as zf:
            assert json.loads(zf.read("manifest.json"))["data_version"] == "earlier than 0.16.0"
    c.__enter__()


def test_the_app_starts_also_when_that_backup_cannot_be_written(fresh, tmp_path):
    """What it tests: the stored backup folder is gone; the start goes on, and the failed backup is noted with its reason for the page."""
    c, media = fresh
    place = tmp_path / "elsewhere"
    place.mkdir()
    api.db.update_settings({"app_backup_dir": str(place)})
    api.db.set_meta(appbackup.VERSION_NOTE, "0.15.2")
    place.rmdir()
    c.__exit__(None, None, None)
    with restart() as again:
        assert again.get("/api/status").status_code == 401, "the app answers (nobody is signed in)"
        last = api.db.meta(appbackup.LAST)
        assert last["ok"] is False and last["kind"] == "update" and "does not exist" in last["error"]
        assert api.db.meta(appbackup.VERSION_NOTE) == __version__, "it is not tried again at every start"
        assert not place.exists()
    c.__enter__()


def test_old_backups_are_cleaned_up_by_the_stored_days(fresh):
    """What it tests: the update backup is followed by the same clean-up as every other one, with the days the data holds."""
    c, media = fresh
    folder = os.path.join(config.DATA_DIR, "backups")
    os.makedirs(folder, exist_ok=True)
    stamp = lambda days: time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() - days * 86400))  # noqa: E731
    old, recent = f"mediaconverter-backup-{stamp(20)}-daily.zip", f"mediaconverter-backup-{stamp(5)}-daily.zip"
    for name in (old, recent):
        open(os.path.join(folder, name), "wb").write(b"made up")
    api.db.set_meta(appbackup.VERSION_NOTE, "0.15.2")
    c.__exit__(None, None, None)
    with restart():
        names = [f["name"] for f in backups()]
        assert old not in names and recent in names and len(names) == 2
    c.__enter__()
