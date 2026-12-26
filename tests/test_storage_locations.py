"""Storage locations and their roles (vc/locations.py).

What is tested: the media folder is library by itself and the storage that holds the output
and backup folder is storage by itself; a newly found location has no role, can only be
browsed, and nothing in it can be converted or deleted until an Admin chooses; the choice takes
effect at once and survives a restart of the role list; a role set by itself cannot be changed;
a library location in use cannot be taken out of the library; a link that leads out of a
location is refused; only an Admin may choose.
"""
import os

import pytest

from vc import api, config, locations


@pytest.fixture()
def found(stored, tmp_path, monkeypatch):
    """A third location beside the media folder and the storage: nobody has said what it is for."""
    c, media, backup = stored
    archive = tmp_path / "archive"
    (archive / "Harbour Lights").mkdir(parents=True)
    (archive / "Harbour Lights" / "Episode 01.mkv").write_bytes(b"v" * 300)
    (archive / "notes.txt").write_bytes(b"t" * 20)
    usual = locations.mounted
    monkeypatch.setattr(locations, "mounted", lambda settings: sorted({*usual(settings), str(archive)}))
    monkeypatch.setattr(locations, "_added", [])
    return c, media, backup, archive


def roles(c):
    return {e["path"]: (e["role"], e["fixed"]) for e in c.get("/api/locations").json()["locations"]}


def test_the_media_folder_and_the_backup_storage_get_their_roles_by_themselves(found, tmp_path):
    c, media, backup, archive = found
    assert roles(c) == {str(media): ("library", True), str(tmp_path / "store"): ("storage", True), str(archive): ("", False)}
    assert {e["path"] for e in c.get("/api/status").json()["locations"]} == set(roles(c)), "the page gets the list with every refresh"


def test_a_new_location_can_only_be_browsed_until_a_role_is_chosen(found):
    c, media, backup, archive = found
    listed = c.get("/api/browse", params={"path": str(archive)}).json()
    assert listed["role"] == "" and listed["root"] == str(archive) and listed["parent"] == ""
    assert [(e["name"], e["dir"]) for e in listed["entries"]] == [("Harbour Lights", True), ("notes.txt", False)], "every file is listed, not only video"
    file = str(archive / "Harbour Lights" / "Episode 01.mkv")
    assert c.post("/api/jobs", json={"paths": [file]}).status_code == 400, "nothing is converted there"
    assert c.post("/api/watch", json={"path": str(archive)}).status_code == 400, "and nothing is watched"
    refused = c.post("/api/storage/delete", json={"paths": [file], "confirm": True}).json()
    assert refused["files"] == 0 and "no role has been chosen" in refused["refused"][0]["reason"] and os.path.exists(file)
    assert c.get("/api/storage/download", params={"path": file}).status_code == 400


def test_chosen_as_library_its_files_can_be_converted_and_are_never_deleted(found):
    c, media, backup, archive = found
    file = str(archive / "Harbour Lights" / "Episode 01.mkv")
    done = c.put("/api/locations", json={"path": str(archive), "role": "library"})
    assert done.status_code == 200 and roles(c)[str(archive)] == ("library", False)
    assert str(archive) in config.MEDIA_ROOTS, "the one list of library folders the whole app reads"
    assert c.post("/api/jobs", json={"paths": [file]}).json()["added"] == 1
    listed = c.get("/api/browse", params={"path": str(archive)}).json()
    assert listed["role"] == "library" and [e["name"] for e in listed["entries"]] == ["Harbour Lights"], "a library lists folders and video files"
    refused = c.post("/api/storage/delete", json={"paths": [file], "confirm": True}).json()
    assert refused["files"] == 0 and os.path.exists(file)
    # In use: it cannot be turned into storage under the files that wait in the queue.
    again = c.put("/api/locations", json={"path": str(archive), "role": "storage"})
    assert again.status_code == 400 and "in the queue" in again.json()["detail"]
    assert c.post("/api/jobs/clear?which=queued").status_code == 200
    assert c.post("/api/watch", json={"path": str(archive)}).status_code == 200
    again = c.put("/api/locations", json={"path": str(archive), "role": "storage"})
    assert again.status_code == 400 and "watch folder" in again.json()["detail"]
    assert roles(c)[str(archive)] == ("library", False)


def test_chosen_as_storage_its_files_can_be_deleted_and_are_never_converted(found):
    c, media, backup, archive = found
    file = str(archive / "Harbour Lights" / "Episode 01.mkv")
    assert c.put("/api/locations", json={"path": str(archive), "role": "storage"}).status_code == 200
    assert str(archive) not in config.MEDIA_ROOTS
    assert c.post("/api/jobs", json={"paths": [file]}).status_code == 400
    assert c.get("/api/storage/download", params={"path": file}).content == b"v" * 300
    done = c.post("/api/storage/delete", json={"paths": [file], "confirm": True}).json()
    assert done["files"] == 1 and done["bytes"] == 300 and not os.path.exists(file)
    # The choice can be changed later, and the list of library folders follows it both ways.
    assert c.put("/api/locations", json={"path": str(archive), "role": "library"}).status_code == 200 and str(archive) in config.MEDIA_ROOTS
    assert c.put("/api/locations", json={"path": str(archive), "role": "storage"}).status_code == 200 and str(archive) not in config.MEDIA_ROOTS


def test_the_choice_is_stored_and_applied_again_at_the_next_start(found):
    c, media, backup, archive = found
    assert c.put("/api/locations", json={"path": str(archive), "role": "library"}).status_code == 200
    config.MEDIA_ROOTS[:] = [str(media)]   # as after a restart: only the folders the container names
    locations._added[:] = []
    locations.apply(api.db)
    assert config.MEDIA_ROOTS == [str(media), str(archive)]


def test_roles_set_by_themselves_and_unknown_folders_cannot_be_changed(found, tmp_path):
    c, media, backup, archive = found
    for path in (str(media), str(tmp_path / "store")):
        for role in ("library", "storage"):
            res = c.put("/api/locations", json={"path": path, "role": role})
            assert res.status_code == 400 and "can't be changed: " in res.json()["detail"], (path, role)
    assert c.put("/api/locations", json={"path": str(tmp_path), "role": "storage"}).status_code == 400, "not a location"
    assert c.put("/api/locations", json={"path": str(archive), "role": "anything"}).status_code == 400
    assert c.put("/api/locations", json={"path": str(archive / "Harbour Lights"), "role": "storage"}).status_code == 400, "a folder inside one is not a location"


def test_a_link_that_leads_out_of_a_location_is_refused(found, tmp_path):
    c, media, backup, archive = found
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "private.txt").write_bytes(b"p" * 10)
    os.symlink(outside, archive / "way out")
    os.symlink(media, archive / "to the library")
    assert c.put("/api/locations", json={"path": str(archive), "role": "storage"}).status_code == 200
    names = [e["name"] for e in c.get("/api/browse", params={"path": str(archive)}).json()["entries"]]
    assert "way out" not in names and "to the library" not in names
    assert c.get("/api/browse", params={"path": str(archive / "way out")}).status_code == 400
    assert c.get("/api/storage/download", params={"path": str(archive / "way out" / "private.txt")}).status_code == 400
    # Deleting through the link is refused; deleting the link itself removes the link and nothing it points at.
    through = c.post("/api/storage/delete", json={"paths": [str(archive / "way out" / "private.txt"), str(archive / "to the library" / "Night Train")], "confirm": True}).json()
    assert through["files"] == 0 and len(through["refused"]) == 2 and (outside / "private.txt").exists() and (media / "Night Train").is_dir()
    link = c.post("/api/storage/delete", json={"paths": [str(archive / "to the library")], "confirm": True}).json()
    assert link["files"] == 1 and not os.path.lexists(archive / "to the library") and (media / "Night Train").is_dir()


def test_only_an_admin_chooses_a_role(found):
    c, media, backup, archive = found
    from test_auth import member
    for name, role in (("watcher", "viewer"), ("runner", "operator")):
        other = member(c, name, role)
        assert other.get("/api/locations").status_code == 200, "every role sees the locations"
        assert other.put("/api/locations", json={"path": str(archive), "role": "storage"}).status_code == 403, role
        assert other.post("/api/storage/delete", json={"paths": [str(archive / "notes.txt")], "confirm": True}).status_code == 403, role
    assert roles(c)[str(archive)] == ("", False) and (archive / "notes.txt").exists()
