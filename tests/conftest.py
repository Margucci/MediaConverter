"""Shared fixtures: the web API with a temporary data folder."""
import pytest
from fastapi.testclient import TestClient

from vc import auth, config, log

ADMIN_NAME = "keeper"   # the name the built-in account takes at its first sign-in
ADMIN_PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def no_update_check(monkeypatch):
    """No test reaches out to the published version: the check finds the address unreachable unless a test supplies an answer.

    A version a test supplies counts as published (its image can be downloaded) unless the test says otherwise;
    `update.read`, the one function that makes a request, is closed for every test.
    """
    from vc import update

    def unreachable(name):
        raise OSError("tests do not use the network")
    monkeypatch.setattr(update, "read", unreachable)
    monkeypatch.setattr(update, "fetch", unreachable)
    monkeypatch.setattr(update, "published", lambda version: True)
    monkeypatch.setattr(update, "FIRST_AFTER", 10 ** 9)


@pytest.fixture(autouse=True)
def quick_password_hashing(monkeypatch):
    """Full-cost scrypt takes a tenth of a second and 64 MB per check; tests do many."""
    monkeypatch.setattr(auth, "_N", 2 ** 10)


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    """The API as a new installation: only the default account exists and nobody is signed in."""
    media = tmp_path / "media"
    (media / "Night Train").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    monkeypatch.setattr(auth, "throttle", auth.Throttle())
    monkeypatch.delenv("VC_RESET_ADMIN", raising=False)
    from vc import api
    with TestClient(api.app) as c:
        api.db.update_settings({"paused": True})
        yield c, media
    for handler in list(log.log.handlers):  # the next test gets its own data folder
        log.log.removeHandler(handler)
        handler.close()


def sign_in(c, username=None, password=ADMIN_PASSWORD):
    """Sign in. With no name given: the built-in account for the default password, the admin otherwise."""
    if username is None:
        username = auth.DEFAULT_USER if password == auth.DEFAULT_PASSWORD else ADMIN_NAME
    return c.post("/api/auth/login", json={"username": username, "password": password})


@pytest.fixture()
def client(fresh):
    """Signed in as the admin: the built-in account has taken its own name and password."""
    c, media = fresh
    assert sign_in(c, password=auth.DEFAULT_PASSWORD).status_code == 200
    done = c.post("/api/auth/password", json={"current": auth.DEFAULT_PASSWORD, "new": ADMIN_PASSWORD, "username": ADMIN_NAME})
    assert done.status_code == 200, done.text
    return c, media


def converted(db, media, backup, name="Night Train/Episode 01.mp4", renamed=True, original=b"o" * 5000, new=b"n" * 2000):
    """What a conversion in replace mode with a backup folder leaves behind, without running one.

    The original lies in the backup folder under its path below the media folder, the converted
    file in the library (as .mkv when `renamed`), and the records are as the pipeline writes
    them. Returns (job id, where the original was, the converted file, the backup).
    """
    import os
    import shutil
    import time
    src = media / name
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(original)
    job_id = db.add_job(str(src), root=str(src.parent))
    target = backup / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(target))
    out = src.with_suffix(".mkv") if renamed else src
    out.write_bytes(new)
    os.utime(out, (time.time() - 50, time.time() - 50))
    db.update_job(job_id, status="done", progress=1, output_path=str(out), output_size=len(new), finished=time.time(),
                  detail={"original": {"replaced": True, "path": str(target)}, "result": {"saving_pct": 60.0}})
    db.ledger_put(str(out), "converted", "", "test")
    db.record_saving(str(out), str(src.parent), len(original), len(new))
    db.backup_put(str(target), str(src), str(out), job_id)
    return job_id, src, out, target


@pytest.fixture()
def stored(client, tmp_path):
    """The signed-in admin with replace mode and a backup folder in storage beside the media folder: (client, media, backup folder)."""
    c, media = client
    backup = tmp_path / "store" / "originals"
    backup.mkdir(parents=True)
    saved = c.put("/api/settings", json={"output_dir": str(tmp_path / "store"), "backup_dir": str(backup), "output_mode": "replace"})
    assert saved.status_code == 200, saved.text
    return c, media, backup


def in_use(c, media):
    """An installation that holds something of every part an app backup has. Every name and figure is made up.

    Settings and a watch folder, a second account, a finished and a waiting file, an issue, a
    statistics row with space saved, a record of a checked file, a log line and the key of the
    redacted exports. Returns the paths it named: (finished file, waiting file).
    """
    import os
    from vc import api, redact
    assert c.put("/api/settings", json={"vmaf_target": 91, "min_free_gb": 5}).status_code == 200
    assert c.post("/api/watch", json={"path": str(media / "Night Train")}).status_code == 200
    assert c.post("/api/users", json={"username": "helper", "password": "a starting password", "role": "viewer"}).status_code == 200
    done = media / "Night Train" / "Episode 01.mkv"
    done.write_bytes(b"d" * 2000)
    job = api.db.add_job(str(done), root=str(done.parent))
    api.db.update_job(job, status="done", progress=1, output_path=str(done), output_size=2000, finished=1000.0)
    waiting = media / "Night Train" / "Episode 02.mkv"
    waiting.write_bytes(b"w" * 64)
    assert c.post("/api/jobs", json={"paths": [str(waiting)]}).json()["added"] == 1
    api.db.add_issue(str(done), "stall", "stood still")
    api.db.add_outcome(kind="convert", status="done", finished=1000.0, path=str(done), root=str(done.parent), source_size=5000, output_size=2000)
    api.db.record_saving(str(done), str(done.parent), 5000, 2000)
    api.db.ledger_put(str(done), "converted", "", "test")
    log.log.info("a line from before the backup")
    redact._key()
    assert os.path.isfile(os.path.join(config.DATA_DIR, redact.KEY_FILE))
    return done, waiting


def backed_up(c, timeout=30.0):
    """Press "Back up now" and wait for the backup to finish. Returns the state the page then reads (GET /api/backup)."""
    import time
    started = c.post("/api/backup/now")
    assert started.status_code == 200, started.text
    limit = time.time() + timeout
    while time.time() < limit:
        state = c.get("/api/backup").json()
        if not state["running"]:
            return state
        time.sleep(0.05)
    raise AssertionError("the backup did not finish")


def restart():
    """The app stopped and started again on the same data folder, as a restart of the container. Use it as `with restart() as c:`.

    The caller closes the fixture's own client first (`c.__exit__(None, None, None)`) and opens it
    again afterwards (`c.__enter__()`), so the fixture can end the way it expects.
    """
    from vc import api
    for handler in list(log.log.handlers):
        log.log.removeHandler(handler)
        handler.close()
    return TestClient(api.app)
