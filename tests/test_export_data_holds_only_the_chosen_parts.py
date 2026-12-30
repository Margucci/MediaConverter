""""Export data": a file with only the parts that were ticked (POST /api/backup/export, GET /api/backup/export/<token>, GET /api/backup/parts).

What is tested: the window's list names six parts with what each holds now and which hold file paths; an
export of chosen parts holds those tables and nothing else, so an export of the settings alone carries no
account, no file path and no log; statistics come with their own notes and without the settings; all six
parts make a full backup with logs and key; an export with nothing chosen, or with a part that does not
exist, is refused; the download is named by a one-time token and by nothing else; the export never lands
in the app backup folder. Every name is made up. What each test checks is stated in its first line.
"""
import io
import json
import sqlite3
import zipfile

from conftest import in_use
from vc import api, appbackup


def exported(c, parts, tmp_path):
    made = c.post("/api/backup/export", json={"parts": parts})
    assert made.status_code == 200, made.text
    got = c.get(f"/api/backup/export/{made.json()['token']}")
    assert got.status_code == 200 and len(got.content) == made.json()["bytes"]
    assert "mediaconverter-data-" in got.headers["content-disposition"]
    zf = zipfile.ZipFile(io.BytesIO(got.content))
    target = tmp_path / ("-".join(parts) + ".db")
    target.write_bytes(zf.read("data.db"))
    conn = sqlite3.connect(str(target))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite%'")}
    return zf, json.loads(zf.read("manifest.json")), conn, tables


def test_the_window_lists_six_parts_with_what_they_hold(client):
    """What it tests: the parts in the page's order, each with a size, with a mark on those that hold file paths and on the one applied at a restart."""
    c, media = client
    in_use(c, media)
    found = c.get("/api/backup/parts").json()
    assert [p["id"] for p in found["parts"]] == ["settings", "accounts", "statistics", "ledger", "history", "logs"]
    assert [p["title"] for p in found["parts"]] == ["Settings and watch folders", "Accounts", "Statistics and learned data", "Record of checked files",
                                                    "History, queue and issues", "Logs"]
    assert {p["id"] for p in found["parts"] if p["holds_paths"]} == {"statistics", "ledger", "history", "logs"}
    assert {p["id"] for p in found["parts"] if p["at_restart"]} == {"history"}
    assert all(p["bytes"] > 0 for p in found["parts"])
    assert found["counts"]["users"] == 2 and found["counts"]["watch_folders"] == 1 and found["counts"]["results"] == 1 and found["counts"]["log_files"] == 1


def test_an_export_of_the_settings_holds_no_account_no_path_and_no_log(client, tmp_path):
    """What it tests: only the tables of settings and watch folders are in the file; no user, no job, no log file, no key."""
    c, media = client
    done, waiting = in_use(c, media)
    zf, manifest, conn, tables = exported(c, ["settings"], tmp_path)
    assert tables == {"settings", "watch"} and manifest["parts"] == ["settings"] and manifest["full"] is False and manifest["kind"] == "export"
    assert zf.namelist() == ["manifest.json", "data.db"]
    assert json.loads(conn.execute("SELECT value FROM settings WHERE key='vmaf_target'").fetchone()[0]) == 91
    assert conn.execute("SELECT COUNT(*) FROM watch").fetchone()[0] == 1
    kept_notes = {r[0] for r in conn.execute("SELECT key FROM settings WHERE key LIKE '\\_%' ESCAPE '\\'")}
    assert kept_notes <= {"_locations"}, "of the app's own notes only the storage locations belong to the settings"
    conn.close()
    raw = zf.read("data.db")
    assert b"Episode 01" not in raw and b"helper" not in raw, "no finished file's path and no account name is left in the file, also not in freed pages"


def test_statistics_come_with_their_own_notes_and_without_the_settings(client, tmp_path):
    """What it tests: the finished results and the space saved are there, with the note of when counting began, and no setting."""
    c, media = client
    in_use(c, media)
    api.db.set_meta("stats_since", 123.0)
    zf, manifest, conn, tables = exported(c, ["statistics"], tmp_path)
    assert tables == {"outcomes", "savings", "settings"} and manifest["parts"] == ["statistics"]
    assert conn.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0] == 1 and conn.execute("SELECT COUNT(*) FROM savings").fetchone()[0] == 1
    assert {r[0] for r in conn.execute("SELECT key FROM settings")} <= {"_stats_since", "_learning_since", "_outcomes_backfilled"}
    assert json.loads(conn.execute("SELECT value FROM settings WHERE key='_stats_since'").fetchone()[0]) == 123.0
    conn.close()


def test_several_parts_and_all_parts(client, tmp_path):
    """What it tests: accounts with the record of checked files hold just those; all six parts are a full backup with logs and key."""
    c, media = client
    in_use(c, media)
    zf, manifest, conn, tables = exported(c, ["ledger", "accounts"], tmp_path)
    assert tables == {"users", "ledger"} and manifest["parts"] == ["accounts", "ledger"]
    conn.close()
    zf, manifest, conn, tables = exported(c, list(appbackup.PARTS), tmp_path)
    assert manifest["full"] is True and "redaction.key" in zf.namelist() and "logs/mediaconverter.log" in zf.namelist()
    assert {"users", "jobs", "issues", "outcomes", "ledger", "settings", "watch"} <= tables
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    conn.close()


def test_logs_alone_are_exported_without_any_row(client, tmp_path):
    """What it tests: with only "Logs" ticked the file holds the log files and an empty database."""
    c, media = client
    in_use(c, media)
    zf, manifest, conn, tables = exported(c, ["logs"], tmp_path)
    assert tables == set() and "logs/mediaconverter.log" in zf.namelist() and "redaction.key" not in zf.namelist()
    conn.close()


def test_nothing_chosen_or_an_unknown_part_is_refused(client):
    """What it tests: an empty choice and a part that does not exist write nothing and say why."""
    c, media = client
    for parts in ([], ["everything"], ["settings", "../../etc"]):
        refused = c.post("/api/backup/export", json={"parts": parts})
        assert refused.status_code == 409 and "Choose at least one part" in refused.json()["detail"], parts


def test_the_download_takes_a_token_and_nothing_else_and_the_export_is_no_backup(client):
    """What it tests: an address that is not a token of an export reaches no file, and an export does not appear among the backups."""
    c, media = client
    made = c.post("/api/backup/export", json={"parts": ["settings"]}).json()
    for token in ("..%2F..%2Fmediaconverter.db", "A" * 24, made["token"] + ".zip", made["token"][:-1]):
        assert c.get(f"/api/backup/export/{token}").status_code == 404, token
    assert c.get("/api/backup").json()["files"] == []
