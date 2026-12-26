"""Automatic backup clean-up: originals in the backup folder are deleted a set number of days after their backup (vc/storage.py).

What is tested: it is off by default and deletes nothing then; turned on, it deletes only
originals the app itself backed up, only once they are older than the days set, and writes
each deletion to the log; a file somebody else put in the backup folder, a backup that was
changed since, and a backup whose converted file is no longer in place are all kept; turning
it on or shortening it needs a confirmation, which first says how much would go.
"""
import os
import time

from conftest import converted
from vc import api, config, locations, storage

DAY = 86400


def run(now=None):
    settings = api.db.settings()
    return storage.clean_up(api.db, settings, locations.listing(api.db, settings), now=now)


def aged(path, days):
    """Make a backup count as `days` old, as if the app had backed it up then."""
    api.db._exec("UPDATE backups SET made=? WHERE path=?", (time.time() - days * DAY, str(path)))


def test_it_is_off_by_default_and_then_deletes_nothing(stored):
    c, media, backup = stored
    assert config.DEFAULTS["backup_days"] == 0 and c.get("/api/settings").json()["backup_days"] == 0
    job, src, out, kept = converted(api.db, media, backup)
    aged(kept, 4000)
    assert run() == {"files": 0, "bytes": 0, "kept": 0} and kept.exists()


def test_only_the_apps_own_backups_older_than_the_days_set_are_deleted(stored):
    c, media, backup = stored
    old = converted(api.db, media, backup, "Night Train/Episode 01.mp4")
    young = converted(api.db, media, backup, "Night Train/Episode 02.mp4")
    lone = converted(api.db, media, backup, "Harbour Lights/Episode 01.mp4", original=b"o" * 900)
    changed = converted(api.db, media, backup, "Night Train/Episode 03.mp4")
    orphan = converted(api.db, media, backup, "Night Train/Episode 04.mp4")
    foreign = backup / "Night Train" / "put here by hand.mkv"
    foreign.write_bytes(b"f" * 100)
    os.utime(foreign, (time.time() - 400 * DAY, time.time() - 400 * DAY))
    for item in (old, lone, changed, orphan):
        aged(item[3], 31)
    aged(young[3], 29)
    changed[3].write_bytes(b"not the file that was backed up")   # same name, other content
    orphan[2].unlink()                                           # its converted file is gone: the backup may be the only copy
    assert c.put("/api/settings", json={"backup_days": 30, "confirm_cleanup": True}).status_code == 200
    assert run() == {"files": 2, "bytes": 5900, "kept": 2}
    assert not old[3].exists() and not lone[3].exists() and not (backup / "Harbour Lights").exists(), "the folder left empty goes too"
    for path in (young[3], changed[3], orphan[3], foreign):
        assert path.exists(), path.name
    for item in (old, young, lone, changed):
        assert item[2].exists(), "no converted file in the library is touched"
    text = "\n".join(open(f, errors="replace").read() for f in api.log.files())
    assert text.count("Backup clean-up: deleted") == 2 and "backed up 31 days ago" in text and "2 original(s) deleted" in text
    assert c.get(f"/api/jobs/{old[0]}").json()["original"]["state"] == "deleted"
    assert run() == {"files": 0, "bytes": 0, "kept": 2}, "a second run finds nothing more"
    # A day later the young one is due.
    assert run(now=time.time() + 2 * DAY)["files"] == 1 and not young[3].exists()


def test_a_backup_is_only_deleted_inside_the_backup_folder_or_storage(stored, tmp_path):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)
    elsewhere = tmp_path / "moved away"
    elsewhere.mkdir()
    moved = elsewhere / "Episode 01.mp4"
    os.rename(kept, moved)
    api.db._exec("UPDATE backups SET path=?, made=? WHERE path=?", (str(moved), time.time() - 90 * DAY, str(kept)))
    in_library = media / "Night Train" / "Episode 07.mp4"
    in_library.write_bytes(b"o" * 300)
    api.db.backup_put(str(in_library), str(in_library), str(out), None, made=time.time() - 90 * DAY)
    assert c.put("/api/settings", json={"backup_days": 7, "confirm_cleanup": True}).status_code == 200
    assert run()["files"] == 0 and moved.exists() and in_library.exists()


def test_turning_it_on_or_shortening_it_needs_a_confirmation(stored):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)
    aged(kept, 40)
    assert c.get("/api/storage/cleanup", params={"days": 30}).json() == {"files": 1, "bytes": 5000, "kept": 0}
    assert c.get("/api/storage/cleanup", params={"days": 60}).json()["files"] == 0
    refused = c.put("/api/settings", json={"backup_days": 30})
    assert refused.status_code == 409 and "for good" in refused.json()["detail"] and c.get("/api/settings").json()["backup_days"] == 0
    assert c.put("/api/settings", json={"backup_days": 60, "confirm_cleanup": True}).status_code == 200
    assert c.put("/api/settings", json={"backup_days": 30}).status_code == 409, "deleting earlier is confirmed again"
    assert c.put("/api/settings", json={"backup_days": 90}).status_code == 200, "keeping longer is not"
    assert c.put("/api/settings", json={"backup_days": 0}).status_code == 200, "nor is turning it off"
    assert c.put("/api/settings", json={"backup_days": -1}).status_code == 400 and kept.exists()
    # An import that would turn it on says so in its list of changes.
    plan = c.post("/api/import/settings", json={"data": {"app": "MediaConverter", "settings": {"backup_days": 14}, "watch_folders": []}}).json()
    assert plan["cleans_backups"] is True and plan["applied"] is False


def test_the_queue_manager_runs_it_only_when_it_is_on(stored, monkeypatch):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)
    aged(kept, 40)
    api.manager._clean_backups()
    assert kept.exists()
    assert c.put("/api/settings", json={"backup_days": 30, "confirm_cleanup": True}).status_code == 200
    api.manager._clean_backups()
    assert not kept.exists() and out.exists()


def test_backups_made_by_an_earlier_version_are_noted_once_from_the_job_records(stored):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)
    api.db._exec("DELETE FROM backups")
    api.db._exec("DELETE FROM settings WHERE key='_backups_backfilled'")
    assert api.db.backfill_backups() == 1 and api.db.backfill_backups() == 0
    row = api.db.backups()[0]
    assert (row["path"], row["source"], row["output"], row["size"], row["job"]) == (str(kept), str(src), str(out), 5000, job)
    # A backup that is already noted keeps its own date: the catch-up never makes one look newer or older.
    aged(kept, 40)
    api.db._exec("DELETE FROM settings WHERE key='_backups_backfilled'")
    api.db.backfill_backups()
    assert time.time() - api.db.backups()[0]["made"] > 39 * DAY


def test_a_conversion_notes_the_backup_it_makes(stored):
    """The pipeline's own step (Pipeline._place): the original it moves to the backup folder is noted with its converted file and job."""
    import threading
    from vc.pipeline import Pipeline
    c, media, backup = stored
    src = media / "Night Train" / "Episode 01.mp4"
    src.write_bytes(b"the original")
    job_id = api.db.add_job(str(src), root=str(media), force=True)
    p = Pipeline(api.db, api.db.get_job(job_id), api.db.settings(), threading.Event())
    p.temp_out = p._temp_path(p._destination())
    with open(p.temp_out, "wb") as f:
        f.write(b"the finished encode")
    before = time.time()
    p._place(str(src), p._destination())
    rows = api.db.backups()
    kept, out = backup / "Night Train" / "Episode 01.mp4", media / "Night Train" / "Episode 01.mkv"
    assert [(r["path"], r["source"], r["output"], r["size"], r["job"]) for r in rows] == [(str(kept), str(src), str(out), 12, job_id)]
    assert before - 1 <= rows[0]["made"] <= time.time() and abs(rows[0]["mtime"] - os.stat(kept).st_mtime) < 0.01


def test_a_note_that_cannot_be_written_does_not_fail_the_finished_job(stored, monkeypatch):
    """The files are in place when the note is written: a database error there leaves both files and the job as they are."""
    import sqlite3
    import threading
    from vc.pipeline import Pipeline
    c, media, backup = stored
    src = media / "Night Train" / "Episode 01.mp4"
    src.write_bytes(b"the original")
    job_id = api.db.add_job(str(src), root=str(media), force=True)
    p = Pipeline(api.db, api.db.get_job(job_id), api.db.settings(), threading.Event())
    p.temp_out = p._temp_path(p._destination())
    with open(p.temp_out, "wb") as f:
        f.write(b"the finished encode")

    def broken(*row):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(api.db, "backup_put", broken)
    p._place(str(src), p._destination())
    kept, out = backup / "Night Train" / "Episode 01.mp4", media / "Night Train" / "Episode 01.mkv"
    assert kept.read_bytes() == b"the original" and out.read_bytes() == b"the finished encode"
    assert p.detail["original"] == {"replaced": True, "path": str(kept)}
    assert api.db.backups() == [], "an original that was not noted is never deleted by age"
