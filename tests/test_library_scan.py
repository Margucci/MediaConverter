"""The library scan behind the Statistics page.

What is tested: the scan lists every media folder and stores the time it finished, which is still
there after a restart; a media folder that is missing or lists no video file while files of it are
known is left out, so a dataset that is not mounted does not empty the page, and the page is told;
the daily scan waits a few minutes after start and a day after the last one; a converted file's row
is read again; operators can start a scan, viewers can read the page's data and cannot start one;
and the folder chosen on the page narrows the library figures. Headers are stand-ins: no ffmpeg is needed.
"""
import time

import pytest
from fastapi.testclient import TestClient

from vc import catalog, config, testbench
from vc.probe import AudioStream, MediaInfo

from conftest import sign_in


def info(path, codec="hevc", height=1080):
    return MediaInfo(path=str(path), size=100, duration=1500.0, container="matroska", codec=codec, width=height * 16 // 9, height=height,
                     fps=23.976, video_bitrate=4 * 10**6, hdr="sdr", audio=[AudioStream(1, "aac", "", 2, "stereo", 48000, 0, "eng", "")])


@pytest.fixture()
def library(tmp_path, monkeypatch):
    from vc.db import Database
    first, second = tmp_path / "pool one", tmp_path / "pool two"
    for folder, names in ((first / "Shows", ["Episode 01.mkv", "Episode 02.mkv"]), (second / "Films", ["Night Train.mkv"])):
        folder.mkdir(parents=True)
        for name in names:
            (folder / name).write_bytes(b"stand-in for a video file")
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(first), str(second)])
    monkeypatch.setattr(testbench, "probe", lambda path: info(path))
    monkeypatch.setattr(catalog, "probe", lambda path: info(path, "h264", 720))
    catalog.forget_cache()
    yield Database(), first, second
    catalog.forget_cache()


def test_a_scan_lists_every_media_folder_and_its_time_survives_a_restart(library):
    from vc.db import Database
    db, first, second = library
    assert catalog.summary(db)["files"] == 0 and catalog.summary(db)["scanned_at"] == 0.0
    before = time.time()
    assert catalog.scan_all(db) is True
    found = catalog.summary(db)
    assert found["files"] == 3 and found["folders"] == [str(first / "Shows"), str(second / "Films")] and found["left_out"] == 0
    assert before <= found["scanned_at"] <= time.time()
    again = Database()  # what a restart opens
    assert again.meta("library_scanned_at") == found["scanned_at"] and len(again.catalog([str(first), str(second)])) == 3


def test_a_media_folder_that_is_gone_or_empty_keeps_its_known_files(library):
    db, first, second = library
    catalog.scan_all(db)
    (second / "Films" / "Night Train.mkv").unlink()          # the folder is still there and lists nothing: an unmounted dataset looks like this
    (first / "Shows" / "Episode 02.mkv").unlink()            # a file that is really gone from a folder that still has others
    assert catalog.scan_folders(db) == [str(first)]
    catalog.scan_all(db)
    found = catalog.summary(db)
    assert sorted(r["path"] for r in db.catalog(config.MEDIA_ROOTS)) == [str(first / "Shows" / "Episode 01.mkv"), str(second / "Films" / "Night Train.mkv")]
    assert found["files"] == 2 and found["left_out"] == 1, "the page says that a folder was left out"
    (second / "Films" / "Night Train.mkv").write_bytes(b"back again")
    catalog.scan_all(db)
    assert catalog.summary(db)["left_out"] == 0
    for row in db.catalog([str(second)]):
        db.catalog_forget([row["path"]])
    (second / "Films" / "Night Train.mkv").unlink()
    assert catalog.scan_folders(db) == [str(first)], "an empty folder with nothing known is simply empty"
    catalog.scan_all(db)
    assert catalog.summary(db)["left_out"] == 0


def test_the_daily_scan_waits_after_a_start_and_a_day_after_the_last_scan(library, monkeypatch):
    db, _, _ = library
    now = time.time()
    monkeypatch.setattr(catalog, "_started", now)
    assert not catalog.due(db, now + catalog.FIRST_SCAN_AFTER - 1), "a restart is not a scan"
    assert catalog.due(db, now + catalog.FIRST_SCAN_AFTER), "never scanned: due once the app has been up a few minutes"
    db.set_meta("library_scanned_at", now)
    assert not catalog.due(db, now + catalog.SCAN_EVERY - 1) and catalog.due(db, now + catalog.SCAN_EVERY)
    monkeypatch.setattr(testbench, "state", lambda: {"running": True})
    assert not catalog.due(db, now + 2 * catalog.SCAN_EVERY) and catalog.start_scan(db) is False, "one scan at a time"


def test_a_converted_files_row_is_read_again(library):
    db, first, _ = library
    catalog.scan_all(db)
    source, output = first / "Shows" / "Episode 01.mkv", first / "Shows" / "Episode 01.mp4"
    assert catalog.summary(db)["rings"]["codec"][0]["name"] == "HEVC"
    source.write_bytes(b"the converted file took its place")
    catalog.refresh_file(db, str(source), str(source))
    rows = {r["path"]: r for r in db.catalog([str(first)])}
    assert rows[str(source)]["traits"]["codec"] == "H.264" and rows[str(source)]["size"] == source.stat().st_size
    assert {p["name"]: p["files"] for p in catalog.summary(db)["rings"]["codec"]} == {"HEVC": 2, "H.264": 1}, "the page does not wait for its minute"
    source.rename(output)                                     # a conversion that changes the file's name
    catalog.refresh_file(db, str(output), str(source))
    assert str(source) not in {r["path"] for r in db.catalog([str(first)])} and len(db.catalog([str(first)])) == 2
    catalog.refresh_file(db, "/elsewhere/output.mkv", "")     # an output outside the library is not a library file
    catalog.refresh_file(db, str(first / "Shows" / "missing.mkv"), "")
    assert len(db.catalog([str(first)])) == 2, "and a file that cannot be read is no reason to fail a finished conversion"


def test_operators_scan_and_viewers_only_read(client, monkeypatch):
    from vc import api
    c, media = client
    (media / "Night Train" / "Night Train.mkv").write_bytes(b"stand-in for a video file")
    (media / "Shows").mkdir()
    (media / "Shows" / "Episode 01.mkv").write_bytes(b"stand-in for a video file")
    monkeypatch.setattr(testbench, "probe", lambda path: info(path))
    started = []
    monkeypatch.setattr(catalog, "start_scan", lambda db: started.append(1) or len(started) == 1)
    catalog.forget_cache()
    catalog.scan_all(api.db)

    def member(name, role):
        assert c.post("/api/users", json={"username": name, "password": "temporary pass 1", "role": role}).status_code == 200
        who = TestClient(c.app)
        assert sign_in(who, name, "temporary pass 1").status_code == 200
        assert who.post("/api/auth/password", json={"current": "temporary pass 1", "new": "a long enough password"}).status_code == 200
        return who
    watcher, runner = member("watcher", "viewer"), member("runner", "operator")

    seen = watcher.get("/api/statistics?days=30")
    assert seen.status_code == 200 and seen.json()["library"]["files"] == 2 and seen.json()["library"]["scan"]["running"] is False
    assert watcher.post("/api/statistics/scan").status_code == 403 and not started, "a viewer cannot start a scan"

    assert runner.post("/api/statistics/scan").status_code == 200 and started == [1]
    assert runner.post("/api/statistics/scan").status_code == 409, "a second scan is refused while one runs"
    one = c.get("/api/statistics", params={"days": 30, "folder": str(media / "Shows")}).json()
    assert one["folder"] == str(media / "Shows") and one["library"]["files"] == 1 and one["library"]["folder"] == str(media / "Shows")
    assert one["library"]["folders"] == [str(media / "Night Train"), str(media / "Shows")]
    catalog.forget_cache()
