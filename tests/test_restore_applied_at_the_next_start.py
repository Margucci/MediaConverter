"""What a restore cannot replace at once waits for the next start of the container and is carried out then.

What is tested: history, queue and issues are numbered and point at each other, so that part is replaced
when the app starts next, as is everything in a full restore. Until then nothing of it changes, the page
is told that a restore waits, and it can be cancelled. At the start the waiting part replaces the present
one before the database is opened; a full restore brings back every table, the log files (beside the
present ones, overwriting none) and the key of the redacted exports; everyone has to sign in again. A
waiting restore that cannot be read leaves the data as it is and says so. Every name is made up. What
each test checks is stated in its first line.
"""
import os

import pytest

from conftest import ADMIN_NAME, ADMIN_PASSWORD, backed_up, in_use, restart, sign_in
from vc import __version__, api, appbackup, config, log, redact


def rows(table):
    return api.db._exec(f"SELECT COUNT(*) n FROM {table}").fetchone()["n"]


@pytest.fixture()
def changed(client):
    """A backup of an installation in use; afterwards the history is emptied, a setting changed and a user added: (client, media, backup name)."""
    c, media = client
    in_use(c, media)
    name = backed_up(c)["files"][0]["name"]
    api.db._exec("DELETE FROM jobs")
    api.db._exec("DELETE FROM issues")
    assert c.put("/api/settings", json={"vmaf_target": 95}).status_code == 200
    assert c.post("/api/users", json={"username": "watcher", "password": "another starting one", "role": "operator"}).status_code == 200
    return c, media, name


def ask(c, name, **what):
    ready = c.post("/api/backup/inspect", json={"name": name}).json()
    done = c.post("/api/backup/restore", json={"id": ready["id"], **what})
    assert done.status_code == 200, done.text
    return done.json()


def test_history_waits_for_the_next_start_and_the_page_is_told(changed):
    """What it tests: asked for, the history is not replaced yet; the state names the waiting part, who asked and which backup; other parts asked with it change at once."""
    c, media, name = changed
    done = ask(c, name, parts=["history", "settings"])
    assert done["now"] == ["settings"] and done["at_restart"] == ["history"]
    assert rows("jobs") == 0 and rows("issues") == 0 and api.db.settings()["vmaf_target"] == 91
    waiting = c.get("/api/backup").json()["pending"]
    assert waiting["parts"] == ["history"] and waiting["everything"] is False and waiting["by"] == ADMIN_NAME and waiting["made"] > 0
    assert os.path.isfile(os.path.join(config.DATA_DIR, "restore", "data.db"))


def test_a_waiting_restore_can_be_cancelled(changed):
    """What it tests: Cancel removes what waited; the next start then replaces nothing."""
    c, media, name = changed
    ask(c, name, parts=["history"])
    state = c.delete("/api/backup/pending")
    assert state.status_code == 200 and state.json()["pending"] is None
    assert not os.path.exists(os.path.join(config.DATA_DIR, "restore"))
    c.__exit__(None, None, None)
    with restart():
        assert rows("jobs") == 0 and api.db.meta(appbackup.RESTORED).get("applied") is None
    c.__enter__()


def test_the_next_start_replaces_history_queue_and_issues(changed):
    """What it tests: after a restart the finished file, the waiting file and the issue of the backup are back; the other parts are as they were; nothing waits."""
    c, media, name = changed
    ask(c, name, parts=["history"])
    c.__exit__(None, None, None)
    with restart() as again:
        assert rows("jobs") == 2 and rows("issues") == 1
        assert {r["status"] for r in api.db._exec("SELECT status FROM jobs").fetchall()} == {"done", "queued"}
        assert api.db.settings()["vmaf_target"] == 95 and rows("users") == 3, "only the part that was asked for"
        assert appbackup.pending() is None and not os.path.exists(os.path.join(config.DATA_DIR, "restore"))
        note = api.db.meta(appbackup.RESTORED)
        assert note["ok"] is True and note["applied"] == ["history"] and note["everything"] is False and note["by"] == ADMIN_NAME
        text = "\n".join(open(f, errors="replace").read() for f in log.files())
        assert "Start: restored History, queue and issues from the backup of" in text
        assert sign_in(again, ADMIN_NAME, ADMIN_PASSWORD).status_code == 200
        assert again.get("/api/backup").json()["restored"]["applied"] == ["history"]
    c.__enter__()


def test_a_full_restore_brings_everything_back_at_the_next_start(changed):
    """What it tests: nothing changes when it is asked; after the restart every table, the logs and the key are the backup's, and everyone signs in again."""
    c, media, name = changed
    key_then = open(os.path.join(config.DATA_DIR, redact.KEY_FILE), "rb").read()
    done = ask(c, name, everything=True)
    assert done["now"] == [] and done["at_restart"] == list(appbackup.PARTS) and done["signed_out"] is False
    assert rows("jobs") == 0 and api.db.settings()["vmaf_target"] == 95 and rows("users") == 3, "nothing yet"
    assert c.get("/api/backup").json()["pending"]["everything"] is True
    open(os.path.join(config.DATA_DIR, redact.KEY_FILE), "wb").write(b"a key made after the backup")
    log.log.info("a line written after the backup")
    c.__exit__(None, None, None)
    with restart() as again:
        assert (rows("jobs"), rows("issues"), rows("outcomes"), rows("ledger"), rows("watch"), rows("users")) == (2, 1, 1, 1, 1, 2)
        assert api.db.settings()["vmaf_target"] == 91
        assert open(os.path.join(config.DATA_DIR, redact.KEY_FILE), "rb").read() == key_then
        assert again.get("/api/users").status_code == 401 and sign_in(again, "watcher", "another starting one").status_code == 401
        assert sign_in(again, ADMIN_NAME, ADMIN_PASSWORD).status_code == 200
        names = [os.path.basename(f) for f in log.files()]
        brought = [n for n in names if n.endswith("-restored")]
        assert len(brought) == 1, names
        text = {n: open(os.path.join(config.DATA_DIR, "logs", n), errors="replace").read() for n in names}
        assert "a line from before the backup" in text[brought[0]]
        assert "a line written after the backup" in text["mediaconverter.log"], "the present log was not overwritten"
        note = api.db.meta(appbackup.RESTORED)
        assert note["ok"] is True and note["everything"] is True
        assert api.db.meta(appbackup.VERSION_NOTE) == __version__
        kinds = [f["kind"] for f in again.get("/api/backup").json()["files"]]
        assert sorted(kinds) == ["manual", "restore"], "the backups themselves are untouched, and no update backup was made for the same version"
    c.__enter__()


def test_a_waiting_restore_that_cannot_be_read_changes_nothing_and_says_so(changed):
    """What it tests: the waiting copy is damaged before the restart; the app starts with its present data, notes the failure, and nothing waits any more."""
    c, media, name = changed
    ask(c, name, everything=True)
    with open(os.path.join(config.DATA_DIR, "restore", "data.db"), "wb") as fh:
        fh.write(b"not a database at all " * 500)
    c.__exit__(None, None, None)
    with restart() as again:
        assert rows("jobs") == 0 and api.db.settings()["vmaf_target"] == 95 and rows("users") == 3
        note = api.db.meta(appbackup.RESTORED)
        assert note["ok"] is False and note["error"]
        assert appbackup.pending() is None
        text = "\n".join(open(f, errors="replace").read() for f in log.files())
        assert "failed and nothing was changed" in text
        assert sign_in(again, ADMIN_NAME, ADMIN_PASSWORD).status_code == 200
    c.__enter__()
