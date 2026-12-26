"""Source health: detection of damaged, truncated and timestamp-faulted files, repair by remux, and conversions of damaged sources."""
import os
import random
import subprocess
import threading

import pytest

from vc import config, hardware, health
from vc.probe import probe
from vc.tools import FFMPEG

pytestmark = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


def sh(*cmd):
    subprocess.run([str(c) for c in cmd], check=True)


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    folder = tmp_path_factory.mktemp("health") / "media" / "Show"
    folder.mkdir(parents=True)
    good = folder / "good.mkv"
    sh(FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=24", "-f", "lavfi", "-i", "sine=f=440:d=24",
       "-c:v", "libx264", "-preset", "veryfast", "-b:v", "1500k", "-c:a", "ac3", good)
    data = good.read_bytes()
    rng = random.Random(3)
    damaged = bytearray(data)
    for start in (len(data) // 2, len(data) // 2 + 30000):  # two runs of overwritten bytes in the middle of the file
        damaged[start:start + 3000] = bytes(rng.randrange(256) for _ in range(3000))
    (folder / "damaged.mkv").write_bytes(damaged)
    (folder / "truncated.mkv").write_bytes(data[: int(len(data) * 0.6)])
    # Timestamps of twenty audio packets moved back a second: a fault in the container, the data itself is intact.
    sh(FFMPEG, "-v", "error", "-y", "-i", good, "-c", "copy", "-bsf:a", "setts=ts='if(between(N,300,320),TS-48000,TS)'",
       "-f", "mpegts", folder / "timestamps.ts")
    return folder


def test_an_intact_file_is_healthy_at_both_depths(files):
    for depth in ("quick", "thorough"):
        report = health.check(probe(str(files / "good.mkv")), depth)
        assert report["verdict"] == "healthy" and not report["damage"] and not report["timestamps"], report


def test_overwritten_and_missing_data_is_reported_as_damage(files):
    quick = health.check(probe(str(files / "damaged.mkv")), "quick")
    thorough = health.check(probe(str(files / "damaged.mkv")), "thorough")
    assert quick["verdict"] == thorough["verdict"] == "damaged"
    assert any("error while decoding" in d["message"] for d in thorough["damage"]), "only a decode sees inside the video stream"
    assert sum(d["count"] for d in thorough["damage"]) > sum(d["count"] for d in quick["damage"])
    cut = health.check(probe(str(files / "truncated.mkv")), "quick")
    assert cut["verdict"] == "damaged" and "ended prematurely" in cut["damage"][0]["message"]
    assert any("Streams end at" in n["message"] for n in cut["notes"])
    assert cut["summary"].startswith("Damaged: 1 error in")


def test_messages_from_the_encoder_are_not_blamed_on_the_source():
    from vc.tools import ErrorLines
    errors = ErrorLines()
    for line in ("[libx265 @ 0x55] something the encoder said", "[matroska @ 0x56] something the muxer said",
                 "[h264 @ 0x57] mmco: unref short failure"):
        errors.add(line)
    report = health.during_conversion(errors, "software")
    assert report["verdict"] == "healthy" and not report["damage"] and len(report["notes"]) == 1
    errors.position = 754.2
    errors.add("[h264 @ 0x57] error while decoding MB 30 19, bytestream -15")
    errors.add("[h264 @ 0x57] error while decoding MB 28 19, bytestream -33")
    report = health.during_conversion(errors, "software")
    assert report["verdict"] == "damaged" and report["damage"][0]["count"] == 2 and report["damage"][0]["near"] == 754.2
    assert "2 errors" in report["summary"] and "first near 0:12:34" in report["summary"]
    assert health.during_conversion(ErrorLines(), "software") is None


def test_a_stream_that_ffprobe_lists_twice_is_counted_once(monkeypatch):
    """What it tests: for a transport stream, the ffprobe build the image uses prints each stream under its
    program and again on its own. Counted twice, every repair of such a file failed its "Packets" check."""
    from types import SimpleNamespace
    listing = "0,video,576\n1,audio,1035\n2,audio,700\n3,subtitle,12\n\n0,video,576\n1,audio,1035\n2,audio,700\n3,subtitle,12\n"
    monkeypatch.setattr(health, "run", lambda *a, **k: SimpleNamespace(stdout=listing))
    assert health.packet_counts("film.ts") == {"v0": 576, "a0": 1035, "a1": 700}
    monkeypatch.setattr(health, "run", lambda *a, **k: SimpleNamespace(stdout="0,video,576\n1,audio,1035\n"))
    assert health.packet_counts("film.mkv") == {"v0": 576, "a0": 1035}


def _database(files, tmp_path, monkeypatch, **settings):
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(files.parent)])
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "output_dir": str(tmp_path / "out"), **settings})
    if db.settings()["backup_dir"]:
        os.makedirs(db.settings()["backup_dir"], exist_ok=True)  # the app moves originals only into a backup folder that exists (0.12.0)
    return db


def test_a_timestamp_fault_is_found_and_a_repair_that_does_not_cure_it_is_thrown_away(files, tmp_path, monkeypatch):
    from vc.pipeline import HealthCheck
    db = _database(files, tmp_path, monkeypatch)
    src = files / "timestamps.ts"
    before = src.read_bytes()
    job_id = db.add_job(str(src), root=str(files.parent), options={"check_repair": True}, kind="check")
    HealthCheck(db, db.claim_next(), db.settings(), threading.Event()).run()
    job = db.get_job(job_id)
    report = job["detail"]["health"]
    assert job["status"] == "done" and report["verdict"] == "repairable" and not report["damage"], job["message"]
    # Findings are listed by where in the file they were met; two met at the same place come in the order ffmpeg wrote them.
    assert any("non monotonically increasing dts" in found["message"] for found in report["timestamps"]), report["timestamps"]
    # Rewriting this file does not put its audio timestamps in order, the second check says so, and nothing is kept.
    failed = [c["name"] for c in job["detail"]["checks"] if not c["ok"]]
    assert failed == ["Second check"] and "did not pass its checks (Second check); original kept" in job["message"]
    assert job["output_path"] == "" and src.read_bytes() == before
    assert not list((tmp_path / "out").rglob("*.mkv")) and not list((tmp_path / "out").rglob("*.vcpart"))


def test_a_repair_that_passes_every_check_takes_the_files_place(files, tmp_path, monkeypatch):
    from vc import learn
    from vc.pipeline import HealthCheck
    db = _database(files, tmp_path, monkeypatch, output_mode="replace", backup_dir=str(tmp_path / "backup"))
    src = tmp_path / "library" / "Show" / "episode.mp4"   # a healthy file stands in for one a rewrite cures
    src.parent.mkdir(parents=True)
    sh(FFMPEG, "-v", "error", "-y", "-i", files / "good.mkv", "-c", "copy", src)
    original = src.read_bytes()
    real, calls = health.check, []

    def first_report_says_repairable(info, depth="quick", cancel=None, on_progress=None):
        report = real(info, depth, cancel, on_progress)
        calls.append(info.path)
        if len(calls) == 1:
            report["timestamps"] = [{"message": "[null] Application provided invalid, non monotonically increasing dts to muxer", "count": 4, "near": None}]
            report["verdict"] = "repairable"
            report["summary"] = health.describe(report)
        return report
    monkeypatch.setattr(health, "check", first_report_says_repairable)
    job_id = db.add_job(str(src), root=str(tmp_path / "library"), options={"check_depth": "thorough", "check_repair": True}, kind="check")
    HealthCheck(db, db.claim_next(), db.settings(), threading.Event()).run()
    job = db.get_job(job_id)
    assert job["detail"]["health"]["verdict"] == "repaired" and job["message"].startswith("Repaired"), job["message"]
    assert all(c["ok"] for c in job["detail"]["checks"]) and {c["name"] for c in job["detail"]["checks"]} >= {"Packets", "Second check", "Audio tracks"}
    replaced = src.with_suffix(".mkv")
    assert job["output_path"] == str(replaced) and replaced.exists() and not src.exists(), "replace mode: the repaired file takes its place"
    assert (tmp_path / "backup" / "Show" / "episode.mp4").read_bytes() == original, "and the original goes to the backup folder"
    assert probe(str(replaced)).converted_by == "", "a repair is not a conversion: the file can still be converted later"
    assert db.ledger_stats() == {} and db.stats()["converted"] == 0
    assert learn.statistics(db)["health"] == {"checked": 1, "verdicts": [{"verdict": "repaired", "files": 1}], "damaged_in_conversion": 0, "without_name": 0}


def test_a_damaged_source_is_not_converted_unless_asked(files, tmp_path, monkeypatch):
    from vc import learn
    from vc.pipeline import HealthCheck, Pipeline
    db = _database(files, tmp_path, monkeypatch)
    src = files / "damaged.mkv"
    # The default since 0.12.0 (Quick check before converting) finds the damage before the search starts.
    assert db.settings()["source_check"] == "quick"
    job_id = db.add_job(str(src), root=str(files.parent))
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    job = db.get_job(job_id)
    assert job["status"] == "skipped" and job["message"].startswith("Source is damaged; original kept"), job["message"]
    assert job["detail"]["health"]["verdict"] == "damaged" and "source_health" not in job["detail"] and "search" not in job["detail"]
    assert not os.path.exists(tmp_path / "out" / "Show" / "damaged.mkv") and not list((tmp_path / "out").rglob("*.vcpart"))
    assert learn.statistics(db)["health"]["damaged_in_conversion"] == 1
    # With the check switched off, the decoder still notices the damage during the conversion.
    db.update_settings({"source_check": "off"})
    job_id = db.add_job(str(src), root=str(files.parent), force=True)   # the first run recorded the file as analyzed
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    job = db.get_job(job_id)
    assert job["status"] == "skipped" and job["message"].startswith("Source is damaged; original kept"), job["message"]
    assert job["detail"]["source_health"]["verdict"] == "damaged" and job["detail"]["source_health"]["decoder"] == "software"
    assert not os.path.exists(tmp_path / "out" / "Show" / "damaged.mkv") and not list((tmp_path / "out").rglob("*.vcpart"))
    assert learn.statistics(db)["health"]["damaged_in_conversion"] == 2   # one for each of the two runs above
    # A repair is never attempted on damaged data, even when asked for.
    check = db.add_job(str(src), root=str(files.parent), options={"check_repair": True}, kind="check")
    HealthCheck(db, db.claim_next(), db.settings(), threading.Event()).run()
    assert db.get_job(check)["detail"]["health"]["verdict"] == "damaged" and db.get_job(check)["output_path"] == ""
    unreadable = files / "not-video.mkv"
    unreadable.write_bytes(b"this is not a media file" * 100)
    check = db.add_job(str(unreadable), root=str(files.parent), kind="check")
    HealthCheck(db, db.claim_next(), db.settings(), threading.Event()).run()
    assert db.get_job(check)["detail"]["health"]["verdict"] == "unreadable" and db.get_job(check)["status"] == "done"
