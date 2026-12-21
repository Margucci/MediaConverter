"""About page data, the settings and log exports, and redaction. No ffmpeg needed."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from vc import config, log
from vc.redact import Redactor, quote

SOURCE = '/media/TV/Night Train (2019)/Season 1/Night Train S01E01 "Pilot".mkv'
OUTPUT = '/output/TV/Night Train (2019)/Season 1/Night Train S01E01 "Pilot".mkv'
NAMES = ("Night", "Train", "Season", "Pilot", "2019", "TV", "Commentary", "Other Show")


def test_redaction_replaces_every_form_of_a_path_and_keeps_the_log_readable():
    r = Redactor(["/media", "/output"], key=b"test")
    text = "\n".join([
        "2026-01-01 10:00:00+0000 INFO    Media Converter 1.0.0 started. Encoders available: libx265",
        "2026-01-01 10:00:01+0000 INFO    Job 7 started: " + quote(SOURCE),
        "2026-01-01 10:00:02+0000 INFO    Job 7 writing to " + quote(OUTPUT),
        "2026-01-01 10:00:03+0000 ERROR   Job 7 tool output:",
        'Error opening output /output/TV/Night Train (2019)/Season 1/.Night Train S01E01 "Pilot".mkv.vcpart: No such file',
        f"2026-01-01 10:00:04+0000 ERROR   Job 7 finished, failed: [Errno 2] No such file or directory: '{SOURCE}'",
        '2026-01-01 10:00:05+0000 INFO    Settings changed: output_dir="/output/Other Show", codec="hevc"',
        "2026-01-01 10:00:06+0000 ERROR   Queue manager error: boom",
        '  File "/usr/lib/python3/vc/worker.py", line 70, in _loop',
    ])
    out = r.log(text)
    assert not [n for n in NAMES if n in out]
    # What a reader needs is still there: the wording, the settings key, the program path in the traceback.
    for kept in ("tool output", "Error opening output", "output_dir=", 'codec="hevc"', "/usr/lib/python3/vc/worker.py", ".mkv.vcpart"):
        assert kept in out
    # One file has one code wherever it appears, quoted or not, so it can be followed through the log.
    code = r.code('Night Train S01E01 "Pilot"')
    assert out.count(code) == 4
    assert r.log(out) == out, "redacting twice changes nothing"
    assert Redactor(["/media"], key=b"other").code("Night Train") != r.code("Night Train"), "codes depend on the installation key"


def test_redacted_job_record_hides_names_titles_and_the_implied_output_folder():
    r = Redactor(["/media", "/output"], key=b"test")
    job = {"id": 1, "path": "/media/TV/Night Train/Pilot.mp4", "output_path": "", "root": "/media/TV", "message": "Verified",
           "detail": {"audio_plan": [{"title": "Commentary", "codec": "flac"}],
                      "error_output": "muxer: /output/Night Train/.Pilot.mkv.vcpart: Input/output error"}}
    out = json.dumps(r.job(job))
    assert not [n for n in NAMES if n in out]
    assert "flac" in out and "Input/output error" in out and r.code("Pilot") + ".mkv.vcpart" in out


@pytest.fixture()
def client(tmp_path, monkeypatch):
    media = tmp_path / "media"
    (media / "Night Train").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    from vc import api
    with TestClient(api.app) as c:
        api.db.update_settings({"paused": True})
        yield c, media
    for handler in list(log.log.handlers):  # the next test gets its own data folder
        log.log.removeHandler(handler)
        handler.close()


def test_about_reports_version_license_repository_and_changelog(client):
    c, _ = client
    about = c.get("/api/about").json()
    from vc import __version__
    assert about["version"] == __version__ and about["license"]["spdx"] == "GPL-3.0"
    assert about["repository"].startswith("https://github.com/")
    assert f"## [{__version__}]" in about["changelog"], "the changelog has an entry for the running version"
    assert any(row["name"].startswith("FFmpeg") for row in about["components"])
    assert "GNU GENERAL PUBLIC LICENSE" in c.get("/api/about/license").text


def test_settings_export_downloads_settings_and_watch_folders(client):
    c, media = client
    c.put("/api/settings", json={"vmaf_target": 95.0})
    c.post("/api/watch", json={"path": str(media / "Night Train"), "interval_minutes": 30})
    res = c.get("/api/export/settings")
    assert "attachment" in res.headers["content-disposition"] and ".json" in res.headers["content-disposition"]
    body = res.json()
    assert body["settings"]["vmaf_target"] == 95.0 and body["watch_folders"][0]["path"].endswith("Night Train")


def test_log_export_full_and_redacted(client):
    c, media = client
    episode = media / "Night Train" / "Pilot Episode.mkv"
    episode.write_bytes(b"not a real video")
    assert c.post("/api/jobs", json={"paths": [str(media / "Night Train")]}).json()["added"] == 1
    c.post("/api/watch", json={"path": str(media / "Night Train")})
    log.log.info("Job 1 started: %s", quote(episode))

    def bundle(query=""):
        res = c.get("/api/export/logs" + query)
        assert res.headers["content-type"] == "application/zip"
        z = zipfile.ZipFile(io.BytesIO(res.content))
        return res, {name: z.read(name).decode() for name in z.namelist()}

    res, full = bundle()
    assert {"logs/mediaconverter.log", "system.json", "settings.json", "jobs.json"} <= set(full)
    assert "Pilot Episode.mkv" in full["jobs.json"] and "Pilot Episode.mkv" in full["logs/mediaconverter.log"]
    assert "started" in full["logs/mediaconverter.log"] and "redacted" not in res.headers["content-disposition"]

    res, redacted = bundle("?redact=true")
    assert "redacted" in res.headers["content-disposition"] and "README.txt" in redacted
    everything = "\n".join(redacted.values())
    assert "Night Train" not in everything and "Pilot Episode" not in everything and str(media) not in everything
    assert json.loads(redacted["system.json"])["redacted"] is True
    job = json.loads(redacted["jobs.json"])[0]
    assert job["path"].endswith(".mkv") and job["path"] in redacted["logs/mediaconverter.log"], "the job and its log lines share one code"
    again = bundle("?redact=true")[1]
    assert json.loads(again["jobs.json"])[0]["path"] == job["path"], "codes are the same in every export"
