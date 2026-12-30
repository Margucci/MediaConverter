""""Back up now", the list of backups and the download of each (GET /api/backup, POST /api/backup/now, GET /api/backup/file/<name>).

What is tested: "Back up now" writes a full backup into the app backup folder, also with the daily backup
switched off, and the list then shows it with its time, its kind ("Manual") and its size; the list is
newest first and marks each kind; a backup is downloaded by its name from the list and is the file itself;
nothing but such a name is accepted, so no address reaches another file; a second press while one runs is
refused; a backup that cannot be written (the folder is gone) is reported with its reason and the last
good backup stays named. What each test checks is stated in its first line.
"""
import io
import json
import os
import shutil
import time
import zipfile

from conftest import backed_up, in_use
from vc import api, appbackup, config


def test_back_up_now_writes_a_full_backup_that_the_list_shows_with_time_kind_and_size(client):
    """What it tests: one press, one file in the app's own folder; the list names its time to the second, "Manual" and its size, and who made it."""
    c, media = client
    in_use(c, media)
    assert c.put("/api/settings", json={"app_backup_enabled": False}).status_code == 200   # "Back up now" does not depend on the daily backup
    before = time.time()
    state = backed_up(c)
    assert len(state["files"]) == 1
    made = state["files"][0]
    assert appbackup.NAME.match(made["name"]) and made["kind"] == "manual" and made["label"] == "Manual"
    assert before - 1.5 <= made["made"] <= time.time() + 1 and made["bytes"] == os.path.getsize(os.path.join(config.DATA_DIR, "backups", made["name"]))
    assert state["bytes"] == made["bytes"]
    assert state["last"]["ok"] is True and state["last"]["name"] == made["name"] and state["last"]["by"] == "keeper" and state["good"] == state["last"]
    with zipfile.ZipFile(os.path.join(config.DATA_DIR, "backups", made["name"])) as zf:
        assert json.loads(zf.read("manifest.json"))["full"] is True and "redaction.key" in zf.namelist()


def test_the_list_is_newest_first_and_marks_each_kind(client):
    """What it tests: four backups of the four kinds are listed newest first, each with the words the page shows for its kind."""
    c, media = client
    folder = c.get("/api/backup").json()["folder"]
    os.makedirs(folder, exist_ok=True)
    for stamp, kind in (("20260105-030000", "daily"), ("20260106-141500", "manual"), ("20260107-090000", "restore"), ("20260108-181200", "update")):
        open(os.path.join(folder, f"mediaconverter-backup-{stamp}-{kind}.zip"), "wb").write(b"x" * 10)
    files = c.get("/api/backup").json()["files"]
    assert [(f["kind"], f["label"]) for f in files] == [("update", "Before update"), ("restore", "Before restore"), ("manual", "Manual"), ("daily", "Daily")]
    assert [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f["made"])) for f in files] == [
        "2026-01-08 18:12:00", "2026-01-07 09:00:00", "2026-01-06 14:15:00", "2026-01-05 03:00:00"], "date and time of each backup"


def test_a_backup_is_downloaded_by_its_name_and_is_the_file_itself(client):
    """What it tests: the download answers with the backup's bytes as an attachment under its own name."""
    c, media = client
    made = backed_up(c)["files"][0]
    got = c.get(f"/api/backup/file/{made['name']}")
    assert got.status_code == 200 and len(got.content) == made["bytes"]
    assert made["name"] in got.headers["content-disposition"] and "attachment" in got.headers["content-disposition"]
    assert zipfile.ZipFile(io.BytesIO(got.content)).testzip() is None


def test_only_a_name_from_the_list_is_accepted(client, tmp_path):
    """What it tests: a name that is not a backup's, a path, a backup's name that is not in the folder, and another file of the folder are all refused."""
    c, media = client
    made = backed_up(c)["files"][0]
    folder = os.path.join(config.DATA_DIR, "backups")
    open(os.path.join(folder, "notes.txt"), "w").write("not a backup")
    for name in ("notes.txt", "mediaconverter.db", "..%2Fmediaconverter.db", "%2E%2E%2Fredaction.key", "mediaconverter-backup-20200101-000000-daily.zip",
                 made["name"] + ".part", made["name"].replace("manual", "weekly"), "..%2Fbackups%2F" + made["name"]):
        refused = c.get(f"/api/backup/file/{name}")
        assert refused.status_code in (404, 409), (name, refused.status_code)
        assert b"SQLite format" not in refused.content and b"not a backup" not in refused.content
    assert c.post("/api/backup/inspect", json={"name": "../mediaconverter.db"}).status_code == 409


def test_a_second_backup_is_refused_while_one_runs(client, monkeypatch):
    """What it tests: while a backup is being written, "Back up now" answers that one is running and starts no second one."""
    c, media = client
    monkeypatch.setattr(appbackup.runner, "running", {"kind": "daily", "started": time.time(), "done": 0, "total": 0})
    refused = c.post("/api/backup/now")
    assert refused.status_code == 409 and "A backup is running" in refused.json()["detail"]
    assert c.get("/api/backup").json()["running"]["kind"] == "daily"
    assert appbackup.due(api.db, api.db.settings(), time.time() + 10 * 86400) is False, "the daily backup waits as well"


def test_a_failed_backup_says_why_and_the_last_good_one_stays_named(client, tmp_path):
    """What it tests: the chosen folder disappears (storage not mounted); the next backup fails with that reason, shown with the last good backup."""
    c, media = client
    place = tmp_path / "elsewhere"
    place.mkdir()
    assert c.put("/api/settings", json={"app_backup_dir": str(place)}).status_code == 200
    good = backed_up(c)["last"]
    assert good["ok"] is True and os.listdir(place) == [good["name"]]
    shutil.rmtree(place)   # a folder this test made
    state = backed_up(c)
    assert state["last"]["ok"] is False and "does not exist" in state["last"]["error"] and str(place) in state["last"]["error"]
    assert state["good"]["name"] == good["name"], "the page can still say when the last good backup was made"
    assert state["files"] == [] and not place.exists(), "a missing folder is never created: it usually means storage that is not there"
