"""Shared fixtures: the web API with a temporary data folder."""
import pytest
from fastapi.testclient import TestClient

from vc import auth, config, log

ADMIN_NAME = "keeper"   # the name the built-in account takes at its first sign-in
ADMIN_PASSWORD = "correct horse battery"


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
