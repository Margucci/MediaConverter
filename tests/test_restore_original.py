"""Restore original: the original goes back from the backup folder and the converted file is removed (vc/storage.py).

What is tested: after a restore the original is where it was, byte for byte and with its
time, the converted file and the backup are gone, the saving is no longer counted and the file
is not queued again by a plain add or a watch folder; the same for a file that kept its name.
A restore that breaks off leaves at least one good copy at every point: while copying, the
backup and the converted file are untouched; after the original is in place, the backup is
still there until the last step. It is refused, with nothing changed, when the backup or the
converted file is not what the job left, when the name is taken, or when the file is queued.
"""
import os

import pytest

from conftest import converted
from vc import api, scanner, storage


def restore(c, job):
    return c.post(f"/api/jobs/{job}/restore")


def test_the_original_goes_back_and_the_converted_file_and_backup_go(stored):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup, original=b"original " * 700)
    stamp = os.stat(kept).st_mtime
    assert api.db.stats()["saved_bytes"] == 6300 - 2000
    done = restore(c, job)
    assert done.status_code == 200 and done.json() == {"state": "restored"}
    assert src.read_bytes() == b"original " * 700 and abs(os.stat(src).st_mtime - stamp) < 0.01
    assert not out.exists() and not kept.exists() and not kept.parent.exists() and backup.is_dir()
    assert [n for n in os.listdir(src.parent) if n.startswith(".")] == [], "no temp file is left beside it"
    detail = c.get(f"/api/jobs/{job}").json()
    assert detail["original"]["state"] == "restored" and detail["compare"]["state"] == "unavailable"
    assert api.db.stats()["saved_bytes"] == 0, "the space is no longer saved"
    # Not converted again by a watch folder or a plain add; only on purpose.
    assert scanner.enqueue(api.db, str(media))["added"] == 0
    assert c.post("/api/jobs", json={"paths": [str(src)]}).json()["added"] == 0
    assert c.post("/api/jobs", json={"paths": [str(src)], "force": True}).json()["added"] == 1
    assert restore(c, job).status_code == 409, "a second restore has nothing to put back"


def test_a_file_that_kept_its_name_is_replaced_in_one_step(stored):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup, "Night Train/Episode 03.mkv", renamed=False)
    assert src == out and out.read_bytes() == b"n" * 2000
    assert restore(c, job).status_code == 200
    assert src.read_bytes() == b"o" * 5000 and not kept.exists()
    assert scanner.enqueue(api.db, str(media))["added"] == 0


def test_a_copy_that_breaks_off_leaves_the_backup_and_the_converted_file(stored, monkeypatch):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)

    whole_copy = storage._copy

    def broken(source, dest, progress):
        with open(dest, "wb") as fh:
            fh.write(b"o" * 100)   # part of the file, then the storage fails
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(storage, "_copy", broken)
    failed = restore(c, job)
    assert failed.status_code == 409 and "left as they were" in failed.json()["detail"]
    assert kept.read_bytes() == b"o" * 5000 and out.read_bytes() == b"n" * 2000 and not src.exists()
    assert [n for n in os.listdir(src.parent) if n.startswith(".")] == [], "the partial copy is removed"
    assert c.get(f"/api/jobs/{job}").json()["original"]["state"] == "backup", "and it can be tried again"
    monkeypatch.setattr(storage, "_copy", whole_copy)
    assert restore(c, job).status_code == 200 and src.read_bytes() == b"o" * 5000


@pytest.mark.parametrize("fails_at", ["remove converted", "remove backup"])
def test_a_break_after_the_original_is_in_place_never_leaves_fewer_than_one_good_copy(stored, monkeypatch, fails_at):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)
    real_remove = os.remove
    target = str(out) if fails_at == "remove converted" else str(kept)

    def remove(path, *a, **k):
        if str(path) == target:
            raise OSError(30, "Read-only file system")
        return real_remove(path, *a, **k)
    monkeypatch.setattr(storage.os, "remove", remove)
    assert restore(c, job).status_code == 200
    assert src.read_bytes() == b"o" * 5000, "the original is whole in the library"
    assert (out.exists() if fails_at == "remove converted" else kept.exists()), "what could not be removed is simply still there"


def test_it_is_refused_with_nothing_changed_when_things_are_not_as_the_job_left_them(stored):
    c, media, backup = stored
    # The converted file was changed since: it is not removed.
    job, src, out, kept = converted(api.db, media, backup, "Night Train/Episode 01.mp4")
    out.write_bytes(b"something else")
    assert restore(c, job).status_code == 409 and out.read_bytes() == b"something else" and kept.exists()
    # The backup is not the original's size.
    job, src, out, kept = converted(api.db, media, backup, "Night Train/Episode 02.mp4")
    kept.write_bytes(b"short")
    assert restore(c, job).status_code == 409 and out.exists() and kept.read_bytes() == b"short"
    # Another file has taken the original's name.
    job, src, out, kept = converted(api.db, media, backup, "Night Train/Episode 03.mp4")
    src.write_bytes(b"a new file with the old name")
    assert restore(c, job).status_code == 409 and src.read_bytes() == b"a new file with the old name" and out.exists() and kept.exists()
    # The converted file waits in the queue.
    job, src, out, kept = converted(api.db, media, backup, "Night Train/Episode 04.mp4")
    assert c.post("/api/jobs", json={"paths": [str(out)], "force": True}).json()["added"] == 1
    assert restore(c, job).status_code == 409 and out.exists() and kept.exists()
    # The converted file is gone already: the original still goes back.
    job, src, out, kept = converted(api.db, media, backup, "Night Train/Episode 05.mp4")
    out.unlink()
    assert restore(c, job).status_code == 200 and src.read_bytes() == b"o" * 5000 and not kept.exists()


def test_only_an_admin_restores_or_deletes_and_an_operator_may_download(stored):
    c, media, backup = stored
    job, src, out, kept = converted(api.db, media, backup)
    from test_auth import member
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    assert viewer.get(f"/api/jobs/{job}/original").status_code == 403
    assert operator.get(f"/api/jobs/{job}/original").status_code == 200
    assert operator.get("/api/storage/download", params={"path": str(kept)}).status_code == 200
    assert viewer.get("/api/storage/download", params={"path": str(kept)}).status_code == 403
    for who in (viewer, operator):
        assert who.post(f"/api/jobs/{job}/restore").status_code == 403
        assert who.delete(f"/api/jobs/{job}/original").status_code == 403
    assert kept.exists() and out.exists()
