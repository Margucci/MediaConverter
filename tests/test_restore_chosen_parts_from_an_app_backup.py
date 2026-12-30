"""Restoring chosen parts from an app backup (POST /api/backup/inspect, POST /api/backup/restore).

What is tested: the check before a restore says what the backup holds beside what is there now and changes
nothing; settings and watch folders, accounts, statistics with the learned data, and the record of checked
files are each replaced at once and on their own, leaving the other parts as they are; a part is replaced,
not merged; restoring the accounts signs everyone out and the backup's passwords work; the present state
is backed up first ("Before restore") and nothing is restored when that backup fails; a backup without an
Admin account cannot replace the accounts; logs come back only with everything; a part the file does not
hold cannot be asked for. Every name and figure is made up. What each test checks is stated in its first line.
"""
import io
import json
import os
import shutil
import sqlite3
import zipfile

import pytest

from conftest import ADMIN_NAME, ADMIN_PASSWORD, backed_up, in_use, sign_in
from vc import api, appbackup, catalog

ALL = ("jobs", "ledger", "savings", "issues", "watch", "outcomes", "users")


def counts():
    return {t: api.db._exec(f"SELECT COUNT(*) n FROM {t}").fetchone()["n"] for t in ALL}


@pytest.fixture()
def changed(client):
    """A backup of an installation in use, and then every part changed: (client, media, the backup's name, the counts when it was made)."""
    c, media = client
    done, waiting = in_use(c, media)
    api.db.set_meta("stats_since", 111.0)
    name = backed_up(c)["files"][0]["name"]
    before = counts()
    assert c.put("/api/settings", json={"vmaf_target": 95, "min_free_gb": 9}).status_code == 200
    for watch in c.get("/api/watch").json():
        assert c.delete(f"/api/watch/{watch['id']}").status_code == 200
    (media / "Harbour Lights").mkdir()
    assert c.post("/api/watch", json={"path": str(media / "Harbour Lights")}).status_code == 200
    helper = next(u for u in c.get("/api/users").json()["users"] if u["username"] == "helper")
    assert c.delete(f"/api/users/{helper['id']}").status_code == 200
    assert c.post("/api/users", json={"username": "watcher", "password": "another starting one", "role": "operator"}).status_code == 200
    for n in (1, 2):
        api.db.add_outcome(kind="convert", status="done", finished=2000.0 + n, path=str(media / f"Harbour Lights/Part {n}.mkv"), source_size=900, output_size=400)
    api.db.set_meta("stats_since", 222.0)
    other = media / "Harbour Lights" / "Part 1.mkv"
    other.write_bytes(b"p" * 30)
    api.db.ledger_put(str(other), "kept", "made up", "test")
    api.db.ledger_forget(str(done))
    api.db.add_issue(str(other), "stall", "stood still again")
    return c, media, name, before


def inspect(c, name):
    found = c.post("/api/backup/inspect", json={"name": name})
    assert found.status_code == 200, found.text
    return found.json()


def test_the_check_says_what_the_backup_holds_and_changes_nothing(changed):
    """What it tests: each part is named with what the backup holds and what is there now; the settings that differ are listed; nothing changed."""
    c, media, name, before = changed
    now = counts()
    found = inspect(c, name)
    assert found["full"] is True and found["kind"] == "manual" and found["name"] == name and found["bytes"] > 0
    rows = {r["id"]: r for r in found["parts"]}
    assert list(rows) == ["settings", "accounts", "statistics", "ledger", "history", "logs"]
    assert {c_["key"]: c_["to"] for c_ in rows["settings"]["changes"]} == {"vmaf_target": 91, "min_free_gb": 5}
    assert rows["accounts"]["backup"] == "2 users" and rows["accounts"]["problem"] == ""
    assert rows["statistics"]["backup"] == "1 finished file" and rows["statistics"]["present"] == "3 finished files"
    assert rows["ledger"]["backup"] == "1 file" and rows["history"]["at_restart"] is True and rows["logs"]["full_only"] is True
    assert rows["history"]["backup"] == "1 finished, 1 waiting, 1 issue" and rows["history"]["present"] == "1 finished, 1 waiting, 2 issues"
    assert counts() == now and api.db.settings()["vmaf_target"] == 95 and len(c.get("/api/backup").json()["files"]) == 1


def test_settings_and_watch_folders_come_back_and_nothing_else_changes(changed):
    """What it tests: the settings and the watch folders are the backup's again (the folder added since is gone); users, results and records stay."""
    c, media, name, before = changed
    now = counts()
    done = c.post("/api/backup/restore", json={"id": inspect(c, name)["id"], "parts": ["settings"]})
    assert done.status_code == 200, done.text
    assert done.json()["now"] == ["settings"] and done.json()["at_restart"] == [] and done.json()["signed_out"] is False
    settings = api.db.settings()
    assert settings["vmaf_target"] == 91 and settings["min_free_gb"] == 5
    assert [w["path"] for w in c.get("/api/watch").json()] == [str(media / "Night Train")]
    assert counts() == {**now, "watch": 1}
    assert {u["username"] for u in c.get("/api/users").json()["users"]} == {ADMIN_NAME, "watcher"}


def test_the_present_state_is_backed_up_before_anything_is_replaced(changed):
    """What it tests: a restore leaves a "Before restore" backup that holds the state from before it, named in the answer and in the log."""
    c, media, name, before = changed
    done = c.post("/api/backup/restore", json={"id": inspect(c, name)["id"], "parts": ["settings", "statistics"]}).json()
    files = c.get("/api/backup").json()["files"]
    kept = next(f for f in files if f["kind"] == "restore")
    assert kept["label"] == "Before restore" and done["before"] == kept["name"] and len(files) == 2
    with zipfile.ZipFile(os.path.join(c.get("/api/backup").json()["folder"], kept["name"])) as zf:
        target = os.path.join(appbackup.config.TEMP_DIR, "before.db")
        open(target, "wb").write(zf.read("data.db"))
    conn = sqlite3.connect(target)
    assert json.loads(conn.execute("SELECT value FROM settings WHERE key='vmaf_target'").fetchone()[0]) == 95
    assert conn.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0] == 3
    conn.close()
    note = c.get("/api/backup").json()["restored"]
    assert note["by"] == ADMIN_NAME and note["now"] == ["settings", "statistics"] and note["before"] == kept["name"]


def test_statistics_and_the_record_of_checked_files_are_replaced_not_merged(changed):
    """What it tests: the results counted since the backup are gone and the backup's are there, with its note of when counting began; likewise the record."""
    c, media, name, before = changed
    done = c.post("/api/backup/restore", json={"id": inspect(c, name)["id"], "parts": ["statistics", "ledger"]}).json()
    assert done["now"] == ["statistics", "ledger"]
    assert [r["path"] for r in api.db._exec("SELECT path FROM outcomes").fetchall()] == [str(media / "Night Train/Episode 01.mkv")]
    assert api.db.meta("stats_since") == 111.0
    assert [r["path"] for r in api.db._exec("SELECT path FROM ledger").fetchall()] == [str(media / "Night Train/Episode 01.mkv")]
    now = counts()
    assert (now["outcomes"], now["savings"], now["ledger"]) == (1, 1, 1) and now["users"] == 2 and now["issues"] == 2 and now["watch"] == 1
    assert api.db.settings()["vmaf_target"] == 95, "the settings were not asked for"
    catalog.forget_cache()


def test_restoring_the_accounts_signs_everyone_out_and_the_backups_passwords_work(changed):
    """What it tests: the users are the backup's (the one added since is gone, the removed one is back), every session ends, and the Admin signs in again."""
    c, media, name, before = changed
    done = c.post("/api/backup/restore", json={"id": inspect(c, name)["id"], "parts": ["accounts"]})
    assert done.status_code == 200 and done.json()["signed_out"] is True
    assert c.get("/api/users").status_code == 401, "the session that asked for the restore has ended too"
    assert sign_in(c, "watcher", "another starting one").status_code == 401
    assert sign_in(c, ADMIN_NAME, ADMIN_PASSWORD).status_code == 200
    assert {u["username"]: u["role"] for u in c.get("/api/users").json()["users"]} == {ADMIN_NAME: "admin", "helper": "viewer"}
    assert api.db.settings()["vmaf_target"] == 95


def test_nothing_is_restored_when_the_present_state_cannot_be_backed_up(changed, tmp_path):
    """What it tests: the app backup folder disappears after the check; the restore is refused with that reason and every part is as it was."""
    c, media, name, before = changed
    place = tmp_path / "elsewhere"
    place.mkdir()
    shutil.copy2(os.path.join(c.get("/api/backup").json()["folder"], name), place / name)
    assert c.put("/api/settings", json={"app_backup_dir": str(place)}).status_code == 200
    ready = inspect(c, name)
    shutil.rmtree(place)   # a folder this test made
    now = counts()
    refused = c.post("/api/backup/restore", json={"id": ready["id"], "parts": ["settings", "accounts", "statistics", "ledger"]})
    assert refused.status_code == 409 and "Nothing was restored" in refused.json()["detail"] and "does not exist" in refused.json()["detail"]
    assert counts() == now and api.db.settings()["vmaf_target"] == 95 and c.get("/api/users").status_code == 200


def without_admin(c, name, tmp_path):
    """The backup `name` with every account made a Viewer, as a file to upload: (bytes)."""
    source = os.path.join(c.get("/api/backup").json()["folder"], name)
    work = tmp_path / "edit.db"
    with zipfile.ZipFile(source) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        work.write_bytes(zf.read("data.db"))
    conn = sqlite3.connect(str(work))
    conn.execute("UPDATE users SET role='viewer'")
    conn.commit()
    conn.close()
    import hashlib
    manifest["sha256"] = hashlib.sha256(work.read_bytes()).hexdigest()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.write(work, "data.db")
    return out.getvalue()


def test_a_backup_without_an_admin_cannot_replace_the_accounts(changed, tmp_path):
    """What it tests: the check names the problem, the restore of the accounts is refused, nobody is locked out, and the other parts stay restorable."""
    c, media, name, before = changed
    sent = c.post("/api/backup/upload", content=without_admin(c, name, tmp_path), headers={"content-type": "application/zip"})
    assert sent.status_code == 200, sent.text
    found = c.post("/api/backup/inspect", json={"upload": sent.json()["upload"]}).json()
    assert "no Admin account" in next(r for r in found["parts"] if r["id"] == "accounts")["problem"]
    refused = c.post("/api/backup/restore", json={"id": found["id"], "parts": ["accounts", "settings"]})
    assert refused.status_code == 409 and "no Admin account" in refused.json()["detail"] and "Nothing was changed" in refused.json()["detail"]
    assert api.db.settings()["vmaf_target"] == 95 and {u["username"] for u in c.get("/api/users").json()["users"]} == {ADMIN_NAME, "watcher"}
    assert not [f for f in c.get("/api/backup").json()["files"] if f["kind"] == "restore"], "refused before the backup of the present state"
    assert c.post("/api/backup/restore", json={"id": found["id"], "parts": ["settings"]}).status_code == 200


def test_logs_alone_and_parts_the_file_does_not_hold_cannot_be_asked_for(changed):
    """What it tests: "logs" as a chosen part, an unknown part, no part, and a part an export does not hold are refused; "everything" needs a full backup."""
    c, media, name, before = changed
    ready = inspect(c, name)
    for parts in (["logs"], ["settings", "logs"], ["everything"], []):
        refused = c.post("/api/backup/restore", json={"id": ready["id"], "parts": parts})
        assert refused.status_code == 409 and "Choose the parts to restore" in refused.json()["detail"], parts
    made = c.post("/api/backup/export", json={"parts": ["settings"]}).json()
    sent = c.post("/api/backup/upload", content=c.get(f"/api/backup/export/{made['token']}").content).json()
    export = c.post("/api/backup/inspect", json={"upload": sent["upload"]}).json()
    assert [r["id"] for r in export["parts"]] == ["settings"] and export["full"] is False
    assert c.post("/api/backup/restore", json={"id": export["id"], "parts": ["accounts"]}).status_code == 409
    whole = c.post("/api/backup/restore", json={"id": export["id"], "everything": True})
    assert whole.status_code == 409 and "cannot restore everything" in whole.json()["detail"]
    assert c.post("/api/backup/restore", json={"id": "A" * 24, "parts": ["settings"]}).status_code == 409, "an id that names no checked backup"
    assert api.db.settings()["vmaf_target"] == 95
