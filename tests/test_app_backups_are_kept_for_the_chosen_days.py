"""Old app backups are deleted after the chosen number of days, and nothing else in the folder is touched.

What is tested: backups older than the limit are deleted, of every kind alike (daily, manual, before a
restore, before an update); the newest backup is never deleted, however old; a file that does not carry
the app's own name pattern is never listed and never deleted; 0 days keeps everything; the clean-up runs
after each backup with the stored number of days. The test deletes only inside folders it created. What
each test checks is stated in its first line.
"""
import os
import time

from conftest import backed_up
from vc import api, appbackup

DAY = 86400


def name(when: float, kind: str) -> str:
    return f"mediaconverter-backup-{time.strftime('%Y%m%d-%H%M%S', time.localtime(when))}-{kind}.zip"


def put(folder, when: float, kind: str) -> str:
    made = name(when, kind)
    (folder / made).write_bytes(b"made up")
    return made


def test_backups_older_than_the_limit_are_deleted_whatever_their_kind(tmp_path):
    """What it tests: with 14 days, the files of 15 and 20 days ago go, of all four kinds; those of 13 days ago and newer stay."""
    now = time.mktime((2026, 3, 20, 12, 0, 0, 0, 0, -1))
    old = [put(tmp_path, now - 15 * DAY - n * 60, kind) for n, kind in enumerate(("daily", "manual", "restore", "update"))]
    older = put(tmp_path, now - 20 * DAY, "daily")
    kept = [put(tmp_path, now - 13 * DAY, "daily"), put(tmp_path, now - 2 * DAY, "manual"), put(tmp_path, now - DAY, "daily")]
    removed = appbackup.clean_up(str(tmp_path), 14, now=now)
    assert sorted(removed) == sorted([*old, older])
    assert sorted(os.listdir(tmp_path)) == sorted(kept)


def test_the_newest_backup_is_never_deleted(tmp_path):
    """What it tests: when every backup is older than the limit (the daily backup was off for a month), the newest one stays."""
    now = time.mktime((2026, 3, 20, 12, 0, 0, 0, 0, -1))
    newest = put(tmp_path, now - 30 * DAY, "manual")
    put(tmp_path, now - 40 * DAY, "daily")
    put(tmp_path, now - 50 * DAY, "daily")
    appbackup.clean_up(str(tmp_path), 14, now=now)
    assert os.listdir(tmp_path) == [newest]


def test_files_the_app_did_not_name_are_neither_listed_nor_deleted(tmp_path):
    """What it tests: other files in the folder, also ones with a similar name, a folder with a backup's name and a link, are left alone."""
    now = time.mktime((2026, 3, 20, 12, 0, 0, 0, 0, -1))
    put(tmp_path, now, "daily")
    others = ["notes.txt", "mediaconverter-backup-20260101-030000-daily.zip.part", "mediaconverter-backup-20260101-030000-weekly.zip",
              "my-mediaconverter-backup-20260101-030000-daily.zip", "mediaconverter-backup-2026-01-01-daily.zip"]
    for other in others:
        (tmp_path / other).write_bytes(b"not the app's")
    (tmp_path / name(now - 90 * DAY, "manual")).mkdir()
    target = tmp_path / "notes.txt"
    os.symlink(target, tmp_path / name(now - 80 * DAY, "daily"))
    assert len(appbackup.listing(str(tmp_path))) == 1
    assert appbackup.clean_up(str(tmp_path), 1, now=now + 30 * DAY) == []
    assert len(os.listdir(tmp_path)) == len(others) + 3


def test_zero_days_keeps_every_backup(tmp_path):
    """What it tests: 0 means backups are never deleted."""
    now = time.mktime((2026, 3, 20, 12, 0, 0, 0, 0, -1))
    for days in (1, 100, 1000):
        put(tmp_path, now - days * DAY, "daily")
    assert appbackup.clean_up(str(tmp_path), 0, now=now) == [] and len(os.listdir(tmp_path)) == 3


def test_each_backup_is_followed_by_the_clean_up_with_the_stored_days(client):
    """What it tests: after "Back up now" a backup of three weeks ago is gone and one of last week stays; a manual backup falls under the same days."""
    c, media = client
    folder = c.get("/api/backup").json()["folder"]
    os.makedirs(folder, exist_ok=True)
    old, recent = name(time.time() - 21 * DAY, "manual"), name(time.time() - 7 * DAY, "daily")
    for made in (old, recent):
        open(os.path.join(folder, made), "wb").write(b"made up")
    state = backed_up(c)
    names = [f["name"] for f in state["files"]]
    assert old not in names and recent in names and len(names) == 2 and names[0].endswith("-manual.zip")
    assert api.db.settings()["app_backup_days"] == 14
