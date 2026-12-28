"""The one-time list of subtitle default marks on the Issues page, and clearing a mark in place.

What is tested (vc/submark.py, to be removed again with these tests): a file converted by version 0.14.0
or older, with two or more subtitle tracks of which only the first is marked default, is listed; files of
a newer version, files without this app's tag, files whose marks say otherwise and files whose original
(still in the backup folder) marks its first subtitle itself are not. An entry says whether the original
could be compared and whether the first subtitle is also forced. Clearing rewrites the header in place:
the mark is gone, every packet, the tag and the other marks are as before, the records that know the file
by its size follow, and the entry leaves the list. "Clear all" leaves forced ones alone. The list counts
in the Issues tab's number and is gone when empty. Every name is made up. What each test checks is stated
in its first line.
"""
import os
import pathlib
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from vc import api, catalog, submark
from vc.probe import probe
from vc.tools import FFMPEG, FFPROBE

needs_tool = pytest.mark.skipif(not shutil.which(submark.TOOL), reason="mkvpropedit (MKVToolNix) is required; the image and the CI workflow install it")


def converted(path, marks=("default", "0", "0"), version="0.14.0", seconds=4):
    """A short Matroska file as a conversion leaves it: this app's tag, one audio track and len(marks) subtitle tracks with these marks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.parent / "lines.srt"
    lines.write_text("1\n00:00:01,000 --> 00:00:02,000\nNight Train\n")
    cmd = [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=160x90:r=12:d={seconds}", "-f", "lavfi", "-i", f"sine=f=440:d={seconds}"]
    for _ in marks:
        cmd += ["-i", str(lines)]
    cmd += ["-map", "0:v", "-map", "1:a", *[x for n in range(len(marks)) for x in ("-map", f"{n + 2}:s")],
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-c:s", "srt"]
    for n, mark in enumerate(marks):
        cmd += [f"-disposition:s:{n}", mark, f"-metadata:s:s:{n}", f"language={('eng', 'fra', 'deu', 'spa')[n]}"]
    if version:
        cmd += ["-metadata", f"VC_VERSION={version}"]
    subprocess.run([*cmd, str(path)], check=True)
    lines.unlink()
    return str(path)


def packets(path):
    """Every packet of every stream: its stream, times, size and a checksum of its data."""
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "packet=stream_index,pts,dts,size,flags,data_hash", "-show_data_hash", "md5",
                          "-of", "csv=p=0", path], check=True, capture_output=True, text=True).stdout
    return out.splitlines()


def scanned(db, *paths):
    """Put the files into the library scan's catalog as a scan would, with the tag it reads."""
    for path in paths:
        catalog.refresh_file(db, path)
    db.set_meta("library_scanned_at", time.time())


def test_only_first_subtitle_alone_marked_by_an_old_version_is_a_candidate(client):
    """What it tests: the rule, file by file: listed for 0.14.0 and 0.13.2; not for 0.15.0, no tag, one subtitle, second also default, or none default."""
    c, media = client
    db = api.db
    made = {name: converted(media / "Shows" / f"{name}.mkv", marks, version) for name, marks, version in [
        ("listed", ("default", "0", "0"), "0.14.0"), ("older", ("default", "0"), "0.13.2"), ("forced", ("default+forced", "0"), "0.14.0"),
        ("newer", ("default", "0"), "0.15.0"), ("untagged", ("default", "0"), ""), ("single", ("default",), "0.14.0"),
        ("both", ("default", "default"), "0.14.0"), ("none", ("0", "0"), "0.14.0"), ("second", ("0", "default"), "0.14.0")]}
    assert submark.affected_version("0.14.0") and submark.affected_version("0.9.0") and not submark.affected_version("0.15.0") and not submark.affected_version("")
    found = {name: submark.look(db, path) for name, path in made.items()}
    assert {name for name, entry in found.items() if entry} == {"listed", "older", "forced"}
    assert (found["listed"]["tracks"], found["listed"]["known"], found["listed"]["forced"], found["listed"]["version"]) == (3, "maybe", False, "0.14.0")
    assert found["forced"]["forced"] is True and found["older"]["version"] == "0.13.2"
    assert submark.look(db, str(media / "Shows" / "gone.mkv")) is None, "a file that cannot be read is not listed"


def test_the_original_in_the_backup_folder_decides(client, tmp_path):
    """What it tests: with the original still backed up, an original without the mark makes the entry certain, and an original that has it takes the file off the list."""
    c, media = client
    db = api.db
    wrong, right = converted(media / "Films" / "Night Train.mkv"), converted(media / "Films" / "Harbour Lights.mkv")
    backup = tmp_path / "backup"
    db.backup_put(converted(backup / "Night Train.mkv", ("0", "0", "0"), ""), wrong, wrong, None)
    db.backup_put(converted(backup / "Harbour Lights.mkv", ("default", "0", "0"), ""), right, right, None)
    assert submark.look(db, wrong)["known"] == "original"
    assert submark.look(db, right) is None, "the original marks its first subtitle itself: the converted file is right"


def test_the_search_reads_the_library_scan_and_walks_the_output_folder_once(client, tmp_path):
    """What it tests: candidates come from the scan's tag and from the output folder outside the library; backups are not read; the result is stored and counted in the Issues number."""
    c, media = client
    db = api.db
    in_library = converted(media / "Shows" / "Episode 01.mkv")
    fine = converted(media / "Shows" / "Episode 02.mkv", ("0", "0"))
    out = tmp_path / "out"
    in_output = converted(out / "Shows" / "Episode 03.mkv", ("default+forced", "0"))
    converted(out / "originals" / "Episode 04.mkv")                       # looks affected, but lies in the backup folder
    assert c.put("/api/settings", json={"output_dir": str(out), "backup_dir": str(out / "originals")}).status_code == 200
    scanned(db, in_library, fine)
    assert sorted(submark.candidates(db)) == sorted([in_library, fine, in_output])
    before = c.get("/api/status").json()["issues"]
    listed = submark.search(db)
    assert {i["path"] for i in listed} == {in_library, in_output}
    answer = c.get("/api/submark").json()
    assert answer["state"] == "ready" and [(i["name"], i["forced"]) for i in answer["items"]] == [("Episode 01.mkv", False), ("Episode 03.mkv", True)]
    assert answer["items"][0]["folder"] == str(media / "Shows") and answer["tool"] is bool(shutil.which(submark.TOOL))
    assert c.get("/api/status").json()["issues"] == before + 2, "the list counts in the tab's red number"
    assert submark.start(db) is False, "the search runs once per installation"


@needs_tool
def test_clearing_rewrites_the_header_and_nothing_else(client):
    """What it tests: after "Clear the mark" the first subtitle is no longer default; packets, the other marks, the tag and the track count are as before; the entry is gone."""
    c, media = client
    db = api.db
    path = converted(media / "Shows" / "Episode 01.mkv", ("default", "forced", "0"))
    scanned(db, path)
    submark.search(db)
    before, key = packets(path), c.get("/api/submark").json()["items"][0]["key"]
    done = c.post("/api/submark/clear", json={"keys": [key]}).json()
    assert done == {"cleared": 1, "gone": 0, "failed": [], "left": 0}
    info = probe(path)
    assert [s["flags"] for s in info.subtitles] == ["", "forced", ""] and info.converted_by == "0.14.0"
    assert [s["language"] for s in info.subtitles] == ["eng", "fra", "deu"] and len(info.audio) == 1
    assert packets(path) == before, "no packet of any stream changed"
    assert c.get("/api/submark").json()["items"] == [] and c.get("/api/status").json()["issues"] == 0


@needs_tool
def test_the_records_follow_the_changed_file(client):
    """What it tests: the file is still known as processed (its record holds the new size and time), its job still names the right size for side by side, and the scan's row is read again."""
    c, media = client
    db = api.db
    path = converted(media / "Shows" / "Episode 01.mkv")
    job = db.add_job(path, root=str(media))
    db.update_job(job, status="done", progress=1, output_path=path, output_size=os.path.getsize(path), finished=time.time())
    db.ledger_put(path, "converted", "", "0.14.0")
    scanned(db, path)
    submark.search(db)
    time.sleep(1.1)                                                       # so a changed time shows on every file system
    assert c.post("/api/submark/clear", json={}).json()["cleared"] == 1
    st = os.stat(path)
    row = db._exec("SELECT size, mtime, outcome FROM ledger WHERE path=?", (path,)).fetchone()
    assert (row["size"], row["mtime"], row["outcome"]) == (st.st_size, st.st_mtime, "converted")
    assert db.get_job(job)["output_size"] == st.st_size
    assert [r for r in db.catalog([str(media)]) if r["path"] == path][0]["size"] == st.st_size


@needs_tool
def test_clear_all_leaves_forced_ones_and_files_in_work(client):
    """What it tests: "Clear all" changes the plain entries only; a forced one stays for its own button, a file waiting in the queue is left with the reason, a file that is gone leaves the list."""
    c, media = client
    db = api.db
    plain, forced = converted(media / "Shows" / "Episode 01.mkv"), converted(media / "Shows" / "Episode 02.mkv", ("default+forced", "0"))
    queued, gone = converted(media / "Shows" / "Episode 03.mkv"), converted(media / "Shows" / "Episode 04.mkv")
    scanned(db, plain, forced, queued, gone)
    submark.search(db)
    assert db.add_job(queued, root=str(media), kind="check")
    os.remove(gone)
    done = c.post("/api/submark/clear", json={}).json()
    assert (done["cleared"], done["gone"], done["left"]) == (1, 1, 2) and done["failed"][0]["name"] == "Episode 03.mkv" and "queue" in done["failed"][0]["reason"]
    assert probe(plain).subtitles[0]["flags"] == "" and probe(forced).subtitles[0]["flags"] == "default,forced" and probe(queued).subtitles[0]["flags"] == "default"
    key = next(i["key"] for i in c.get("/api/submark").json()["items"] if i["forced"])
    assert c.post("/api/submark/clear", json={"keys": [key]}).json()["cleared"] == 1 and probe(forced).subtitles[0]["flags"] == "forced"


def test_leave_as_it_is_takes_a_file_off_the_list_unchanged(client):
    """What it tests: "Leave as it is" removes the entry, the file keeps its mark, and the tab's number goes down."""
    c, media = client
    db = api.db
    path = converted(media / "Shows" / "Episode 01.mkv")
    scanned(db, path)
    submark.search(db)
    key = c.get("/api/submark").json()["items"][0]["key"]
    assert c.post("/api/submark/keep", json={"keys": [key]}).json() == {"kept": 1}
    assert c.get("/api/submark").json()["items"] == [] and c.get("/api/status").json()["issues"] == 0
    assert probe(path).subtitles[0]["flags"] == "default"


def test_a_viewer_reads_the_list_and_changes_nothing(client):
    """What it tests: a Viewer may read the list; clearing and leaving are refused."""
    c, _ = client
    assert c.post("/api/users", json={"username": "watcher", "password": "temporary pass 1", "role": "viewer"}).status_code == 200
    other = TestClient(c.app)
    assert other.post("/api/auth/login", json={"username": "watcher", "password": "temporary pass 1"}).status_code == 200
    assert other.post("/api/auth/password", json={"current": "temporary pass 1", "new": "a real password 2"}).status_code == 200
    assert other.get("/api/submark").status_code == 200 and other.get("/api/issues").status_code == 200
    assert other.post("/api/submark/clear", json={}).status_code == 403 and other.post("/api/submark/keep", json={"keys": []}).status_code == 403


def test_the_page_shows_the_section_only_while_it_has_something(client):
    """What it tests: the Issues page builds the section from /api/submark, with "Clear the mark", "Clear all" and "Leave as it is", and returns nothing for an empty list."""
    app = (pathlib.Path(__file__).parent.parent / "web" / "app.js").read_text(encoding="utf-8")
    block = app[app.index("function submarkPanel()"):app.index("// ---------- issues ----------")]
    assert 'if (!sm || (sm.state !== "searching" && !sm.items.length)) return null;' in block
    for text in ('"Clear the mark"', "`Clear all ${plain}`", '"Leave as it is"', "`Subtitle default mark · ${sm.items.length}`", 'api("/submark/clear", "POST"'):
        assert text in block, text
    assert "submarkPanel()];" in app[app.index("function viewIssues()"):app.index("// ---------- library ----------")]
