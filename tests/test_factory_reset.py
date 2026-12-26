"""Factory reset: the app goes back to how it was installed, and no media file is touched (POST /api/factory-reset).

What is tested: settings, watch folders, queue, history, issues, the files already processed,
the library scan, the record of backups, statistics, location roles and the logs are cleared;
media files, backups and outputs stay byte for byte; accounts and the learned quality settings
are kept by default and cleared when unticked (the built-in account then comes back and every
session ends); it needs the typed word, is refused while a file is in work, and is for Admins
only; a file the app converted is still recognized afterwards by the tag inside it.
"""
import os

import pytest

from conftest import ADMIN_NAME, ADMIN_PASSWORD, converted, sign_in
from vc import api, auth, config, log, pipeline
from vc.probe import MediaInfo


def filled(c, media, backup):
    """An installation that has been in use: every kind of record holds something."""
    job, src, out, kept = converted(api.db, media, backup)
    assert c.put("/api/settings", json={"vmaf_target": 91, "min_free_gb": 5}).status_code == 200
    assert c.post("/api/watch", json={"path": str(media / "Night Train")}).status_code == 200
    waiting = media / "Night Train" / "Episode 08.mkv"
    waiting.write_bytes(b"w" * 64)
    assert c.post("/api/jobs", json={"paths": [str(waiting)]}).json()["added"] == 1
    api.db.add_issue(str(out), "stall", "stood still")
    api.db.add_outcome(kind="convert", status="done", finished=1.0, path=str(out), source_size=5000, output_size=2000)
    api.db.catalog_put([])
    api.db.set_meta("library_scanned_at", 123.0)
    api.db.set_meta("locations", {"/somewhere": "storage"})
    log.log.info("a line from before the reset")
    return job, src, out, kept, waiting


def counts():
    return {t: api.db._exec(f"SELECT COUNT(*) n FROM {t}").fetchone()["n"] for t in ("jobs", "ledger", "savings", "issues", "watch", "backups", "outcomes", "users")}


def test_everything_recorded_is_cleared_and_no_media_file_is_touched(stored):
    c, media, backup = stored
    job, src, out, kept, waiting = filled(c, media, backup)
    before = {str(p): p.read_bytes() for p in (out, kept, waiting)}
    assert counts()["jobs"] == 2 and counts()["outcomes"] == 1
    done = c.post("/api/factory-reset", json={"confirm": "RESET"})
    assert done.status_code == 200 and done.json()["signed_out"] is False
    assert counts() == {"jobs": 0, "ledger": 0, "savings": 0, "issues": 0, "watch": 0, "backups": 0, "outcomes": 1, "users": 1}
    assert {p: open(p, "rb").read() for p in before} == before, "media, backups and outputs are as they were"
    settings = c.get("/api/settings").json()
    assert {k: settings[k] for k in config.DEFAULTS} == config.DEFAULTS, "every setting is back at its default"
    assert api.db.meta("library_scanned_at") is None and api.db.meta("locations") is None
    # The kept results steer the learned quality settings only: they name no file and count in no statistic.
    row = api.db._exec("SELECT path, finished FROM outcomes").fetchone()
    assert row["path"] == "" and api.db.meta("stats_since") > row["finished"]
    assert c.get("/api/status").json()["stats"]["converted"] == 0
    text = "\n".join(open(f, errors="replace").read() for f in log.files())
    assert "a line from before the reset" not in text and "Factory reset by keeper" in text and "No media file, backup or output was touched" in text
    assert c.get("/api/auth/me").json()["username"] == ADMIN_NAME, "still signed in"


def test_accounts_and_learned_settings_are_cleared_when_unticked(stored):
    c, media, backup = stored
    filled(c, media, backup)
    done = c.post("/api/factory-reset", json={"confirm": "RESET", "keep_accounts": False, "keep_learned": False})
    assert done.status_code == 200 and done.json()["signed_out"] is True
    assert c.get("/api/status").status_code == 401, "every session has ended"
    assert counts()["outcomes"] == 0 and counts()["users"] == 1
    assert sign_in(c, ADMIN_NAME, ADMIN_PASSWORD).status_code == 401
    first = sign_in(c, password=auth.DEFAULT_PASSWORD)
    assert first.status_code == 200 and first.json()["must_change"] is True, "as on a new installation"


def test_it_needs_the_typed_word_an_idle_app_and_an_admin(stored, monkeypatch):
    c, media, backup = stored
    filled(c, media, backup)
    for body in ({}, {"confirm": "reset"}, {"confirm": "yes"}):
        assert c.post("/api/factory-reset", json=body).status_code == 400, body
    monkeypatch.setattr(api.manager, "running_ids", lambda: [3])
    busy = c.post("/api/factory-reset", json={"confirm": "RESET"})
    assert busy.status_code == 409 and "in work" in busy.json()["detail"]
    monkeypatch.setattr(api.manager, "running_ids", lambda: [])
    from test_auth import member
    for name, role in (("watcher", "viewer"), ("runner", "operator")):
        assert member(c, name, role).post("/api/factory-reset", json={"confirm": "RESET"}).status_code == 403, role
    assert counts()["jobs"] == 2 and c.get("/api/settings").json()["vmaf_target"] == 91, "nothing was changed by any of these"
    assert auth.required_role("POST", "/api/factory-reset") == "admin"


def test_a_file_the_app_converted_is_recognized_by_its_tag_without_any_record():
    """After a reset the record of processed files is empty. The tag inside a converted file still stops a second conversion."""
    info = MediaInfo(path="/media/Night Train/Episode 01.mkv", size=10, duration=60.0, container="matroska", codec="h264", width=1920, height=1080, fps=24.0,
                     converted_by="0.12.0")
    with pytest.raises(pipeline.Skip, match="Already converted by MediaConverter 0.12.0"):
        pipeline.check_supported(info, dict(config.DEFAULTS))
    assert os.path.basename(info.path)
