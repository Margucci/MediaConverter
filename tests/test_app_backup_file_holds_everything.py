"""The app backup file: one zip that holds everything needed to set the app up again, written safely.

What is tested: a full backup holds the list of contents, a consistent copy of the whole database, the log
files and the key of the redacted exports; it leaves out who is signed in; it is readable by its owner only
(it holds the accounts); it gets its name only once it was written completely and read back, and a failed
backup leaves no file; the child process that writes it reports the result; a backup made while a
conversion writes to the database is still whole. Every name is made up. What each test checks is stated
in its first line.
"""
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import zipfile

import pytest

from conftest import in_use
from vc import __version__, api, appbackup, config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def database(zf, tmp_path, name="copy.db"):
    target = tmp_path / name
    target.write_bytes(zf.read("data.db"))
    return sqlite3.connect(str(target))


def test_a_full_backup_holds_the_database_the_logs_and_the_key(client, tmp_path):
    """What it tests: the zip's entries, the list of contents, and that the database inside holds every part with its rows."""
    c, media = client
    in_use(c, media)
    out = tmp_path / "mediaconverter-backup-20260102-030000-manual.zip"
    made = appbackup.make(api.db.path, str(out), "manual", list(appbackup.PARTS))
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "data.db", "redaction.key", "logs/mediaconverter.log"} <= names
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["app"] == "MediaConverter" and manifest["format"] == 1 and manifest["version"] == __version__
        assert manifest["kind"] == "manual" and manifest["full"] is True and manifest["parts"] == list(appbackup.PARTS)
        assert manifest["sha256"] == hashlib.sha256(zf.read("data.db")).hexdigest() and manifest["data_bytes"] == len(zf.read("data.db"))
        assert manifest["counts"] == {"settings": manifest["counts"]["settings"], "watch_folders": 1, "users": 2, "results": 1, "checked": 1,
                                      "finished": 1, "waiting": 1, "issues": 1, "log_files": 1}
        assert b"a line from before the backup" in zf.read("logs/mediaconverter.log")
        assert zf.read("redaction.key") == open(os.path.join(config.DATA_DIR, "redaction.key"), "rb").read()
        conn = database(zf, tmp_path)
        count = lambda table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: E731
        assert {t: count(t) for t in ("users", "watch", "jobs", "issues", "outcomes", "savings", "ledger")} == {
            "users": 2, "watch": 1, "jobs": 2, "issues": 1, "outcomes": 1, "savings": 1, "ledger": 1}
        assert json.loads(conn.execute("SELECT value FROM settings WHERE key='vmaf_target'").fetchone()[0]) == 91
        conn.close()
    assert made["bytes"] == out.stat().st_size


def test_a_backup_does_not_hold_who_is_signed_in(client, tmp_path):
    """What it tests: sessions and failed sign-ins are empty in the copy, while the running app keeps its session."""
    c, media = client
    out = tmp_path / "mediaconverter-backup-20260102-030000-daily.zip"
    appbackup.make(api.db.path, str(out), "daily", list(appbackup.PARTS))
    with zipfile.ZipFile(out) as zf:
        conn = database(zf, tmp_path)
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        conn.close()
    assert api.db._exec("SELECT COUNT(*) n FROM sessions").fetchone()["n"] == 1
    assert c.get("/api/auth/me").status_code == 200, "nobody was signed out by a backup"


def test_a_backup_is_readable_by_its_owner_only_and_leaves_nothing_beside_it(client, tmp_path):
    """What it tests: the file's mode is 0600 (it holds the accounts) and no half-written file or work folder is left."""
    c, media = client
    folder = tmp_path / "out"
    folder.mkdir()
    out = folder / "mediaconverter-backup-20260102-030000-manual.zip"
    appbackup.make(api.db.path, str(out), "manual", list(appbackup.PARTS))
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert os.listdir(folder) == [out.name]
    assert not [n for n in os.listdir(config.TEMP_DIR) if n.startswith("appbackup-")]


def test_a_backup_that_fails_leaves_no_file(client, tmp_path, monkeypatch):
    """What it tests: when the written file does not read back, the backup fails and neither it nor a partial file stays."""
    c, media = client
    folder = tmp_path / "out"
    folder.mkdir()
    out = folder / "mediaconverter-backup-20260102-030000-manual.zip"
    monkeypatch.setattr(zipfile.ZipFile, "testzip", lambda self: "data.db")
    with pytest.raises(OSError, match="does not read back"):
        appbackup.make(api.db.path, str(out), "manual", list(appbackup.PARTS))
    assert os.listdir(folder) == []
    # A folder that is not there fails the same way, before anything was written.
    with pytest.raises(OSError):
        appbackup.make(api.db.path, str(tmp_path / "missing" / out.name), "manual", list(appbackup.PARTS))
    assert not (tmp_path / "missing").exists()


def test_the_child_process_writes_the_file_and_reports_it(client, tmp_path):
    """What it tests: `python -m vc.appbackup make …` (how the app writes a backup) ends with one line that names the result, or the reason."""
    c, media = client
    out = tmp_path / "mediaconverter-backup-20260102-030000-manual.zip"
    env = {**os.environ, "VC_DATA_DIR": config.DATA_DIR, "VC_TEMP_DIR": config.TEMP_DIR}
    run = subprocess.run([sys.executable, "-m", "vc.appbackup", "make", api.db.path, str(out), "manual", ",".join(appbackup.PARTS)],
                         capture_output=True, text=True, cwd=ROOT, env=env, timeout=60)
    last = json.loads(run.stdout.strip().splitlines()[-1])
    assert run.returncode == 0 and last["done"]["bytes"] == out.stat().st_size and last["done"]["kind"] == "manual"
    bad = subprocess.run([sys.executable, "-m", "vc.appbackup", "make", str(tmp_path / "no.db"), str(tmp_path / "x.zip"), "manual", "settings"],
                         capture_output=True, text=True, cwd=ROOT, env=env, timeout=60)
    assert bad.returncode == 1 and "error" in json.loads(bad.stdout.strip().splitlines()[-1]) and not (tmp_path / "x.zip").exists()


def test_a_backup_made_while_the_database_is_written_to_is_whole(client, tmp_path):
    """What it tests: rows are added by another thread during the copy; the backup still passes SQLite's own check and holds whole rows."""
    c, media = client
    record = lambda name, reason: api.db._exec(  # noqa: E731
        "INSERT INTO ledger(path, size, mtime, outcome, reason, version, checked) VALUES(?,?,?,?,?,?,?)", (str(media / name), 1, 1.0, "kept", reason, "test", 1.0))
    for n in range(400):
        record(f"Night Train/Episode {n:03d}.mkv", "made up " * 40)
    stop = threading.Event()

    def write():
        n = 0
        while not stop.is_set():
            record(f"Harbour Lights/Part {n}.mkv", "made up")
            n += 1
    writer = threading.Thread(target=write)
    writer.start()
    try:
        out = tmp_path / "mediaconverter-backup-20260102-030000-daily.zip"
        appbackup.make(api.db.path, str(out), "daily", list(appbackup.PARTS))
    finally:
        stop.set()
        writer.join()
    with zipfile.ZipFile(out) as zf:
        conn = database(zf, tmp_path)
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT COUNT(*) FROM ledger WHERE path LIKE '%Night Train%'").fetchone()[0] == 400
        conn.close()


def test_every_table_of_the_database_belongs_to_a_part_or_is_left_out_on_purpose(client):
    """What it tests: a table added to the app later cannot be forgotten by the backup: it is in one part, or named here as left out, and a restore knows it."""
    left_out = {"catalog",                       # read from the files again by a scan
                "sessions", "signin_failures"}   # who is signed in is never carried
    with api.db._lock:
        tables = {row[0] for row in api.db._conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite%'").fetchall()}
    in_parts = [table for part in appbackup.PARTS for table in appbackup.TABLES[part]]
    assert len(in_parts) == len(set(in_parts)), "no table is in two parts"
    assert tables == set(in_parts) | left_out, "every table is in exactly one part or left out on purpose"
    assert tables <= appbackup.KNOWN_TABLES, "and a restore accepts a backup that holds it"
