"""Why a location's role cannot be changed, in words a person can act on (vc/locations.py, 0.13.1).

What is tested: a media folder set in the container's settings says so and says why it is
locked; the storage that holds the backup folder, the output folder or both names which of
them it holds, with the folder, and says what would unlock it; a refused change answers with
the same reason; a library chosen in the app says what holds it while a watch folder or queued
files lie in it, and nothing once they are gone; the page shows "locked" and the reason.
"""
import os

import pytest

from vc import api, locations

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()


@pytest.fixture()
def found(stored, tmp_path, monkeypatch):
    """A third location beside the media folder and the storage."""
    c, media, backup = stored
    archive = tmp_path / "archive"
    (archive / "Harbour Lights").mkdir(parents=True)
    (archive / "Harbour Lights" / "Episode 01.mkv").write_bytes(b"v" * 300)
    usual = locations.mounted
    monkeypatch.setattr(locations, "mounted", lambda settings: sorted({*usual(settings), str(archive)}))
    monkeypatch.setattr(locations, "_added", [])
    return c, media, backup, archive


def rows(c):
    return {e["path"]: e for e in c.get("/api/locations").json()["locations"]}


def holding(c, folder):
    """The location a folder lies in. (In these tests a location is the folder a setting names, since nothing is really mounted.)"""
    inside = [e for e in rows(c).values() if str(folder) == e["path"] or str(folder).startswith(e["path"] + "/")]
    return max(inside, key=lambda e: len(e["path"]))


def test_a_media_folder_from_the_container_settings_says_why_it_is_locked(found):
    c, media, backup, archive = found
    why = rows(c)[str(media)]["why"]
    assert why.startswith("Can't be changed: this is a media folder set in the container's settings")
    assert "so your library can't be switched to Storage, where files can be deleted" in why


def test_the_storage_names_the_folders_it_holds_and_what_would_unlock_it(found, tmp_path):
    c, media, backup, archive = found
    store = str(tmp_path / "store")
    why = rows(c)[store]["why"]            # the `stored` set-up: output folder = the store, backup folder = store/originals
    assert f"your backups are stored here ({backup})" in why and f"the output folder is here ({store})" in why
    assert "To unlock it, choose an output folder and a backup folder in another location" in why

    other = archive / "out"
    other.mkdir()
    assert c.put("/api/settings", json={"output_dir": str(other)}).status_code == 200
    kept = holding(c, backup)
    assert kept["fixed"] and kept["role"] == "storage"
    assert kept["why"].startswith(f"Can't be changed: your backups are stored here ({backup}).") and "output folder" not in kept["why"]
    assert "To unlock it, choose a backup folder in another location" in kept["why"]
    held = holding(c, other)
    assert held["fixed"] and held["role"] == "storage"
    assert f"the output folder is here ({other})" in held["why"] and "backup" not in held["why"]
    assert "To unlock it, choose an output folder in another location" in held["why"]

    assert c.put("/api/settings", json={"output_dir": str(backup)}).status_code == 200   # one folder for both, as some set-ups have it
    assert f"the output folder and the backup folder are here ({backup})" in holding(c, backup)["why"]


def test_a_refused_change_answers_with_the_same_reason(found, tmp_path):
    c, media, backup, archive = found
    refused = c.put("/api/locations", json={"path": str(media), "role": "storage"})
    assert refused.status_code == 400 and f"The role of {media} can't be changed: this is a media folder set in the container's settings" in refused.json()["detail"]
    refused = c.put("/api/locations", json={"path": str(tmp_path / "store"), "role": "library"})
    assert refused.status_code == 400 and "your backups are stored here" in refused.json()["detail"] and "To unlock it" in refused.json()["detail"]


def test_a_library_chosen_in_the_app_says_what_holds_it(found):
    c, media, backup, archive = found
    assert c.put("/api/locations", json={"path": str(archive), "role": "library"}).status_code == 200
    row = rows(c)[str(archive)]
    assert not row["fixed"] and row["why"] == "" and row["held"] == "", "free to be changed: nothing lies in it"
    watch = c.post("/api/watch", json={"path": str(archive / "Harbour Lights")})
    assert watch.status_code == 200, watch.text
    assert "A watch folder lies in" in rows(c)[str(archive)]["held"]
    assert "A watch folder lies in" in next(e for e in c.get("/api/status").json()["locations"] if e["path"] == str(archive))["held"], "the page gets it with every refresh"
    for w in api.db.watches():
        api.db.delete_watch(w["id"])
    assert rows(c)[str(archive)]["held"] == ""
    assert c.post("/api/jobs", json={"paths": [str(archive / "Harbour Lights" / "Episode 01.mkv")]}).json()["added"] == 1
    assert "are in the queue or in work" in rows(c)[str(archive)]["held"]


def test_the_page_marks_a_locked_role_and_shows_the_reason():
    panel = PAGE[PAGE.index("function locationsPanel() {"):PAGE.index("function resetPanel() {")]
    assert "· locked" in panel and "p.why ||" in panel and "Why this role" in panel
    assert "Can't be switched to Storage right now: ${p.held}" in panel
    assert "the last column says why it cannot be changed and what would unlock it" in panel
