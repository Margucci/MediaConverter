"""Deleting and downloading in storage, and a conversion's original in the backup folder (vc/storage.py).

What is tested: a listing of storage gives every file, each folder's total and the total of the
folder shown; a delete first says how many files and bytes it would be and removes nothing
until it is confirmed; folders left empty are removed, the backup folder itself never; nothing
in the library, the backup folder as a whole or the app's data can be deleted; a folder that
holds the temp file of a running job is refused, a leftover temp file is not; the file open in
the player is refused; a download can go on where it broke off; the details of a job offer its
original only while it is in the backup folder, and say so once it was deleted.
"""
import os
import tempfile

from conftest import converted
from vc import api, compare, config


def test_storage_is_listed_with_sizes_and_totals(stored, tmp_path):
    c, media, backup = stored
    converted(api.db, media, backup, "Night Train/Episode 01.mp4", original=b"o" * 5000)
    converted(api.db, media, backup, "Night Train/Episode 02.mp4", original=b"o" * 3000)
    (tmp_path / "store" / "leftover.txt").write_bytes(b"x" * 10)
    top = c.get("/api/browse", params={"path": str(tmp_path / "store")}).json()
    assert top["role"] == "storage" and top["root"] == str(tmp_path / "store") and top["parent"] == ""
    assert [(e["name"], e["dir"], e["size"]) for e in top["entries"]] == [("originals", True, 8000), ("leftover.txt", False, 10)]
    assert top["entries"][0]["files"] == 2 and top["total"] == {"bytes": 8010, "files": 3, "complete": True}
    inner = c.get("/api/browse", params={"path": str(backup / "Night Train")}).json()
    assert [(e["name"], e["size"]) for e in inner["entries"]] == [("Episode 01.mp4", 5000), ("Episode 02.mp4", 3000)]
    assert inner["parent"] == str(backup)


def test_a_delete_asks_first_and_then_removes_files_and_the_folders_left_empty(stored, tmp_path):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup, "Night Train/Episode 01.mp4")
    _, _, out2, kept2 = converted(api.db, media, backup, "Harbour Lights/Season 1/Episode 01.mp4", original=b"o" * 700)
    asked = c.post("/api/storage/delete", json={"paths": [str(kept), str(backup / "Harbour Lights")]}).json()
    assert asked == {"files": 2, "bytes": 5700, "refused": [], "deleted": False} and kept.exists() and kept2.exists(), "nothing is removed before it is confirmed"
    done = c.post("/api/storage/delete", json={"paths": [str(kept), str(backup / "Harbour Lights")], "confirm": True}).json()
    assert (done["files"], done["bytes"], done["deleted"]) == (2, 5700, True)
    assert not kept.exists() and not (backup / "Night Train").exists() and not (backup / "Harbour Lights").exists(), "empty folders go too"
    assert backup.is_dir(), "the backup folder itself stays"
    assert out.exists() and out2.exists(), "the converted files in the library are not touched"
    text = "\n".join(open(f, errors="replace").read() for f in api.log.files())
    assert text.count("deleted") >= 2 and "Episode 01.mp4" in text, "every deletion is in the log"
    # The job's details say what happened, and there is nothing left to play side by side. Since 0.16.0 the converted
    # file can still be played by itself ("View video"), with the reason why there is no comparison.
    detail = c.get(f"/api/jobs/{job}").json()
    assert detail["original"]["state"] == "deleted" and detail["compare"] == {"state": "ready", "single": True, "why": compare.DELETED}
    assert api.db.backups() == []


def test_what_can_never_be_deleted(stored, tmp_path):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)
    store = tmp_path / "store"
    elsewhere = tempfile.mkdtemp(prefix="vc-not-a-location-")   # a folder of this test's own that is no location: refused, and harmless if it were not
    for path, why in ((str(out), "library"), (str(media / "Night Train"), "library"), (str(media), "library"), (str(backup), "backup folder"),
                      (str(store), "whole location"), (str(tmp_path), "own data"), (config.DATA_DIR, "own data"), (elsewhere, "outside"),
                      (os.path.join(config.DATA_DIR, "mediaconverter.db"), "own data"), ("relative/path", "usable"),
                      (str(backup / ".." / ".." / "media" / "Night Train"), "library"), (str(backup / "nothing here"), "no longer there")):
        answer = c.post("/api/storage/delete", json={"paths": [path], "confirm": True}).json()
        assert answer["files"] == 0 and len(answer["refused"]) == 1, (path, answer)
        assert {"library": "Storage", "outside": "outside", "backup folder": "backup folder", "whole location": "whole location",
                "usable": "usable", "no longer there": "no longer there", "own data": "own data"}[why] in answer["refused"][0]["reason"], (path, answer)
    assert out.exists() and kept.exists() and os.path.exists(os.path.join(config.DATA_DIR, "mediaconverter.db")) and os.path.isdir(elsewhere)
    os.rmdir(elsewhere)
    # One refused path does not hold back the others.
    mixed = c.post("/api/storage/delete", json={"paths": [str(out), str(kept)], "confirm": True}).json()
    assert mixed["files"] == 1 and len(mixed["refused"]) == 1 and out.exists() and not kept.exists()


def test_a_file_in_work_or_open_in_the_player_is_not_deleted(stored, tmp_path, monkeypatch):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)
    folder = tmp_path / "store" / "Night Train"
    folder.mkdir()
    temp = folder / ".Episode 02.mkv.7.vcpart"   # pipeline.temp_name for job 7
    temp.write_bytes(b"p" * 50)
    monkeypatch.setattr(api.manager, "running_ids", lambda: [7])
    busy = c.post("/api/storage/delete", json={"paths": [str(folder)], "confirm": True}).json()
    assert busy["files"] == 0 and "in work" in busy["refused"][0]["reason"] and temp.exists()
    monkeypatch.setattr(api.manager, "running_ids", lambda: [])
    monkeypatch.setattr(compare.player, "files", lambda: {str(kept), str(out)})
    played = c.post("/api/storage/delete", json={"paths": [str(backup / "Night Train")], "confirm": True}).json()
    assert played["files"] == 0 and "player" in played["refused"][0]["reason"] and kept.exists()
    assert c.delete(f"/api/jobs/{job}/original").status_code == 409 and kept.exists()
    monkeypatch.setattr(compare.player, "files", lambda: set())
    # With no job running the temp file is a leftover and goes with its folder.
    assert c.post("/api/storage/delete", json={"paths": [str(folder)], "confirm": True}).json()["files"] == 1 and not folder.exists()


def test_a_download_is_sent_whole_and_can_go_on_where_it_stopped(stored):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup, original=bytes(range(256)) * 40)
    whole = c.get("/api/storage/download", params={"path": str(kept)})
    assert whole.status_code == 200 and whole.content == bytes(range(256)) * 40
    assert "attachment" in whole.headers["content-disposition"] and "Episode%2001.mp4" in whole.headers["content-disposition"]
    assert whole.headers.get("accept-ranges") == "bytes"
    rest = c.get("/api/storage/download", params={"path": str(kept)}, headers={"Range": "bytes=10000-"})
    assert rest.status_code == 206 and rest.content == (bytes(range(256)) * 40)[10000:] and rest.headers["content-range"] == "bytes 10000-10239/10240"
    by_job = c.get(f"/api/jobs/{job}/original", headers={"Range": "bytes=0-99"})
    assert by_job.status_code == 206 and by_job.content == bytes(range(100))
    assert c.get("/api/storage/download", params={"path": str(out)}).status_code == 400, "a library file is not handed out here"
    assert c.get("/api/storage/download", params={"path": str(backup)}).status_code == 400, "a folder is not a download"


def test_the_details_offer_the_original_only_while_it_is_in_the_backup_folder(stored, tmp_path):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)
    assert c.get(f"/api/jobs/{job}").json()["original"] == {"state": "backup", "size": 5000}
    # Output-folder mode: the original is the library file. It is neither offered for download nor deleted.
    plain = media / "Night Train" / "Episode 09.mp4"
    plain.write_bytes(b"o" * 400)
    other = api.db.add_job(str(plain))
    api.db.update_job(other, status="done", output_path=str(tmp_path / "store" / "Episode 09.mkv"), output_size=100,
                      detail={"original": {"replaced": False, "path": str(plain)}, "result": {}})
    assert c.get(f"/api/jobs/{other}").json()["original"] == {"state": "library"}
    assert c.get(f"/api/jobs/{other}/original").status_code == 409 and c.delete(f"/api/jobs/{other}/original").status_code == 409
    assert c.post(f"/api/jobs/{other}/restore").status_code == 409 and plain.exists()
    # Replaced with no backup folder: nothing was kept.
    none = api.db.add_job(str(out), force=True)
    api.db.update_job(none, status="done", output_path=str(out), output_size=2000, detail={"original": {"replaced": True, "path": ""}, "result": {}})
    assert c.get(f"/api/jobs/{none}").json()["original"] == {"state": "none"} and c.delete(f"/api/jobs/{none}/original").status_code == 409
    # Deleted through the details window: gone for good, the folder it left empty too, and the details say so.
    done = c.delete(f"/api/jobs/{job}/original")
    assert done.status_code == 200 and done.json() == {"files": 1, "bytes": 5000} and not kept.exists() and not kept.parent.exists()
    assert c.get(f"/api/jobs/{job}").json()["original"]["state"] == "deleted"
    assert c.delete(f"/api/jobs/{job}/original").status_code == 409 and out.exists()


def test_the_original_in_a_backup_folder_inside_the_media_folder_can_still_be_deleted_from_its_job(client):
    """The backup folder may lie inside a media folder. The storage browser deletes nothing there; the job's own Delete original does."""
    c, media = client
    backup = media / "originals"
    backup.mkdir()
    assert c.put("/api/settings", json={"backup_dir": str(backup), "output_mode": "replace", "confirm_no_backup": True}).status_code == 200
    job, src, out, kept = converted(api.db, media, backup)
    refused = c.post("/api/storage/delete", json={"paths": [str(kept)], "confirm": True}).json()
    assert refused["files"] == 0 and kept.exists()
    assert c.delete(f"/api/jobs/{job}/original").status_code == 200 and not kept.exists() and backup.is_dir() and out.exists()
