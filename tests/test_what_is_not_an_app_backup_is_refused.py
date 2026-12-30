"""A file to restore from is not trusted: anything that is not a whole app backup of this or an earlier version is refused.

What is tested: a file that is no zip; a zip without the list of contents or the database; a zip with an
entry the app never writes (also one whose name would leave the folder); a list of contents that is not
the app's; a backup of a newer version or format; a database that does not match its checksum; a database
that holds a trigger, a view or a table the app does not know; a damaged database. Each is refused with
its reason, nothing of it is kept and nothing in the app changes. A file larger than the page may send is
refused unread. A good backup passes the same way in. What each test checks is stated in its first line.
"""
import hashlib
import io
import json
import os
import sqlite3
import zipfile

import pytest

from conftest import backed_up, in_use
from vc import api, appbackup, config


@pytest.fixture()
def good(client, tmp_path):
    """A real backup taken apart: (client, its manifest, the path of its database, a function that packs and uploads a changed one)."""
    c, media = client
    in_use(c, media)
    name = backed_up(c)["files"][0]["name"]
    data = tmp_path / "data.db"
    with zipfile.ZipFile(os.path.join(config.DATA_DIR, "backups", name)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        data.write_bytes(zf.read("data.db"))

    def send(manifest=manifest, database=None, extra=(), leave_out=(), fix_checksum=True):
        raw = data.read_bytes() if database is None else database
        listed = dict(manifest)
        if fix_checksum:
            listed["sha256"] = hashlib.sha256(raw).hexdigest()
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            if "manifest.json" not in leave_out:
                zf.writestr("manifest.json", json.dumps(listed))
            if "data.db" not in leave_out:
                zf.writestr("data.db", raw)
            for entry, content in extra:
                zf.writestr(entry, content)
        return check(c, out.getvalue())
    return c, manifest, data, send


def check(c, content: bytes):
    sent = c.post("/api/backup/upload", content=content, headers={"content-type": "application/zip"})
    assert sent.status_code == 200, sent.text
    return c.post("/api/backup/inspect", json={"upload": sent.json()["upload"]})


def kept():
    """What is left ready for a restore in the temp folder."""
    place = os.path.join(config.TEMP_DIR, "apprestore")
    return os.listdir(place) if os.path.isdir(place) else []


def with_sql(data, sql: str) -> bytes:
    conn = sqlite3.connect(str(data))
    conn.executescript(sql)
    conn.commit()
    conn.close()
    return data.read_bytes()


def test_a_good_backup_passes_this_way_in(good):
    """What it tests: the unchanged backup, packed again and uploaded, is accepted and named as a full backup of this version."""
    c, manifest, data, send = good
    found = send(extra=[("logs/mediaconverter.log", "a line"), ("redaction.key", "k" * 32)])
    assert found.status_code == 200 and found.json()["full"] is True and len(kept()) == 1


def test_files_that_are_no_backup_at_all(good):
    """What it tests: plain text, an empty file, a settings export of the old kind and a zip of something else are refused as "not an app backup"."""
    c, manifest, data, send = good
    other = io.BytesIO()
    with zipfile.ZipFile(other, "w") as zf:
        zf.writestr("holiday.txt", "made up")
    for content in (b"just some text", b"", json.dumps({"version": "0.15.2", "settings": {}}).encode(), other.getvalue()):
        refused = check(c, content)
        assert refused.status_code == 409 and "not an app backup" in refused.json()["detail"], content[:20]
    assert kept() == []


def test_a_backup_with_a_part_missing_or_an_entry_too_many(good):
    """What it tests: no list of contents, no database, a foreign entry, and entries whose names point outside the folder are refused; nothing is unpacked."""
    c, manifest, data, send = good
    for change in ({"leave_out": ("manifest.json",)}, {"leave_out": ("data.db",)}, {"extra": [("readme.txt", "x")]},
                   {"extra": [("../../outside.txt", "x")]}, {"extra": [("logs/../../outside.log", "x")]}, {"extra": [("logs/other.txt", "x")]},
                   {"extra": [("/abs/mediaconverter.log", "x")]}):
        refused = send(**change)
        assert refused.status_code == 409 and "not an app backup" in refused.json()["detail"], change
    assert kept() == [] and not os.path.exists(os.path.join(config.TEMP_DIR, "outside.txt")) and not os.path.exists(os.path.join(config.DATA_DIR, "outside.txt"))


def test_a_list_of_contents_that_is_not_the_apps_or_is_from_a_newer_version(good):
    """What it tests: another app's name, parts that are no list, a newer format and a newer version are refused; the last two say to update first."""
    c, manifest, data, send = good
    for change in ({"app": "SomethingElse"}, {"parts": "settings"}):
        refused = send(manifest={**manifest, **change})
        assert refused.status_code == 409 and "not an app backup" in refused.json()["detail"], change
    for change in ({"format": 2}, {"version": "99.0.0"}, {"format": "1"}):
        refused = send(manifest={**manifest, **change})
        assert refused.status_code == 409 and "newer version" in refused.json()["detail"] and "Update the app first" in refused.json()["detail"], change
    assert kept() == []


def test_a_database_that_does_not_match_its_checksum(good):
    """What it tests: one changed byte in the database, with the list of contents left as it was, is found and refused as damaged."""
    c, manifest, data, send = good
    raw = bytearray(data.read_bytes())
    raw[-10] ^= 0xFF
    refused = send(database=bytes(raw), fix_checksum=False)
    assert refused.status_code == 409 and "does not match its checksum" in refused.json()["detail"] and kept() == []


def test_a_database_that_holds_more_than_plain_tables(good):
    """What it tests: a trigger, a view and a table the app does not know are each refused, though the checksum is right; nothing ran."""
    c, manifest, data, send = good
    before = api.db._exec("SELECT COUNT(*) n FROM users").fetchone()["n"]
    for sql in ("CREATE TRIGGER t AFTER INSERT ON users BEGIN DELETE FROM users; END;", "CREATE VIEW v AS SELECT * FROM users;", "CREATE TABLE extra(x);"):
        raw = data.read_bytes()
        refused = send(database=with_sql(data, sql))
        data.write_bytes(raw)
        assert refused.status_code == 409 and "holds something the app never writes" in refused.json()["detail"], sql
    assert kept() == [] and api.db._exec("SELECT COUNT(*) n FROM users").fetchone()["n"] == before


def test_a_database_that_is_damaged(good):
    """What it tests: a database cut off in the middle (with a matching checksum, as a careless edit would leave it) is refused as unreadable or damaged."""
    c, manifest, data, send = good
    raw = data.read_bytes()
    refused = send(database=raw[: len(raw) // 2])
    assert refused.status_code == 409 and any(word in refused.json()["detail"] for word in ("damaged", "cannot be read")), refused.text
    assert kept() == []


def test_a_file_larger_than_the_page_may_send_is_refused(good, monkeypatch):
    """What it tests: with the limit set low, a larger upload is refused with 413 and nothing of it is kept; an upload names no checked backup by itself."""
    c, manifest, data, send = good
    monkeypatch.setattr(appbackup, "UPLOAD_BYTES", 2048)
    refused = c.post("/api/backup/upload", content=b"x" * 5000)
    assert refused.status_code == 413
    place = os.path.join(config.TEMP_DIR, "appimport")
    assert not os.path.isdir(place) or os.listdir(place) == []
    assert c.post("/api/backup/inspect", json={"upload": "A" * 24}).status_code == 409
    assert c.post("/api/backup/inspect", json={"upload": "../../mediaconverter"}).status_code == 409
