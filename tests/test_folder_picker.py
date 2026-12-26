"""The folder picker beside the Output folder and Backup folder settings.

What is tested: GET /api/folders lists folder names only, starts from the storage mounted into
the container, never leaves it (not by a path, not by a link), says why a folder cannot be used
with the same check the setting's save runs, and answers Admins only.
No ffmpeg is needed. What each test checks is stated in its first line.
"""
import os

import pytest
from fastapi.testclient import TestClient

from tests.conftest import sign_in
from vc import config, folders


@pytest.fixture()
def picker(client, tmp_path, monkeypatch):
    c, media = client
    store = tmp_path / "store"
    for name in ("originals", "Zebra", "apple", ".hidden"):
        (store / name).mkdir(parents=True)
    (store / "a film.mkv").write_bytes(b"x")
    (tmp_path / "private").mkdir()
    os.symlink(tmp_path / "private", store / "way out")
    os.symlink(store / "originals", store / "shortcut")
    monkeypatch.setattr(folders, "storage_roots", lambda extra=(): sorted([str(media), str(store)]))
    return c, media, store, tmp_path


def test_it_starts_from_the_mounted_storage(picker):
    """What it tests: with no path the answer lists the storage roots, and none of them can be chosen before it is opened."""
    c, media, store, _ = picker
    top = c.get("/api/folders").json()
    assert [e["path"] for e in top["entries"]] == sorted([str(media), str(store)]) and top["parent"] is None and top["problem"]


def test_it_lists_folder_names_only(picker):
    """What it tests: folders in name order without regard to case; no files, no hidden folders, no link that leads out; a link that stays inside is listed."""
    c, _, store, _ = picker
    found = c.get("/api/folders", params={"path": str(store), "use": "backup"}).json()
    assert [e["name"] for e in found["entries"]] == ["apple", "originals", "shortcut", "Zebra"]
    assert set(found["entries"][0]) == {"name", "path"}, "names and paths, nothing about sizes or contents"
    assert found["path"] == str(store) and found["parent"] == "" and found["problem"] == ""
    inner = c.get("/api/folders", params={"path": str(store / "originals")}).json()
    assert inner["parent"] == str(store) and inner["entries"] == []


def test_it_never_leaves_the_storage(picker):
    """What it tests: a path outside the roots, a path that climbs out with "..", a link out and a file are refused."""
    c, _, store, tmp_path = picker
    for path in (str(tmp_path / "private"), str(store / ".." / "private"), str(store / "way out"), "/", "/etc", str(store / "a film.mkv"), str(store / "missing")):
        res = c.get("/api/folders", params={"path": path})
        assert res.status_code == 400 and "not on the storage" in res.json()["detail"], path
    assert c.get("/api/folders", params={"path": str(store), "use": "anything"}).status_code == 400


def test_it_says_why_a_folder_cannot_be_used(picker):
    """What it tests: a media folder is shown so that a folder inside it can be reached, with the reason it cannot be chosen itself."""
    c, media, _, _ = picker
    found = c.get("/api/folders", params={"path": str(media), "use": "backup"}).json()
    assert "media folder" in found["problem"] and "backup folder" in found["problem"]
    assert [e["name"] for e in found["entries"]] == ["Night Train"]
    assert c.get("/api/folders", params={"path": str(media / "Night Train"), "use": "output"}).json()["problem"] == ""


def test_only_an_admin_may_browse(picker):
    """What it tests: an operator and a viewer are refused, and so is a visitor who is not signed in."""
    c, _, store, _ = picker
    for name, role in (("runner", "operator"), ("watcher", "viewer")):
        assert c.post("/api/users", json={"username": name, "password": "temporary pass 1", "role": role}).status_code == 200
        other = TestClient(c.app)
        assert sign_in(other, name, "temporary pass 1").status_code == 200
        assert other.post("/api/auth/password", json={"current": "temporary pass 1", "new": "a real password 2"}).status_code == 200
        assert other.get("/api/folders", params={"path": str(store)}).status_code == 403, role
    assert TestClient(c.app).get("/api/folders").status_code == 401


def test_outside_a_container_the_media_folders_and_the_folders_in_use_are_the_roots(tmp_path, monkeypatch):
    """What it tests: the roots without a container: media folders plus the given folders, nested ones under their parent, never the app's data folder."""
    media, used, data = tmp_path / "media", tmp_path / "out", tmp_path / "cfg"
    for folder in (media / "inside", used, data):
        folder.mkdir(parents=True)
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(folders, "in_container", lambda: False)
    assert folders.storage_roots([str(used), str(media / "inside"), str(data), "", str(tmp_path / "missing")]) == sorted([str(media), str(used)])


def test_mounted_storage_is_read_from_the_mount_listing():
    """What it tests: which lines of a container's mount listing count as storage for the picker.

    Kept: datasets and other real filesystems mounted into the container, a mount point with a space in
    its name, and a folder whose name only begins like a system folder. Left out: the container's own
    root, pseudo filesystems, and files or folders mounted into system places.
    """
    listing = """\
1 0 0:50 / / rw,relatime - overlay overlay rw
2 1 0:51 / /proc rw - proc proc rw
3 1 0:52 / /dev rw - tmpfs tmpfs rw
4 1 0:53 / /sys ro - sysfs sysfs ro
5 1 0:60 /apps/converter /config rw - zfs pool/apps/converter rw
6 1 0:61 / /media rw - zfs tank/library rw
7 1 0:62 / /output rw - zfs tank/originals rw
8 1 0:63 / /mnt/second\\040library rw - ext4 /dev/sdb1 rw
9 1 8:1 /var/lib/docker/containers/x/hosts /etc/hosts rw - ext4 /dev/sda1 rw
10 1 8:1 /usr/bin/tool /usr/bin/tool ro - ext4 /dev/sda1 ro
11 1 0:64 / /runs rw - zfs tank/runs rw
12 1 0:65 / /dev/shm rw - tmpfs shm rw
a broken line
"""
    assert folders.mount_points(listing.splitlines()) == {"/config", "/media", "/output", "/mnt/second library", "/runs"}
