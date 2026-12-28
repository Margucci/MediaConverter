"""About page data, the settings and log exports, and redaction. No ffmpeg needed."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN_NAME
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
    assert {"logs/mediaconverter.log", "system.json", "settings.json", "jobs/waiting.json", "jobs/in-work.json", "manifest.json"} <= set(full)
    assert "Pilot Episode.mkv" in full["jobs/waiting.json"] and "Pilot Episode.mkv" in full["logs/mediaconverter.log"]
    assert "started" in full["logs/mediaconverter.log"] and "redacted" not in res.headers["content-disposition"]

    res, redacted = bundle("?redact=true")
    assert "redacted" in res.headers["content-disposition"] and "README.txt" in redacted
    everything = "\n".join(redacted.values())
    assert "Night Train" not in everything and "Pilot Episode" not in everything and str(media) not in everything
    assert json.loads(redacted["system.json"])["redacted"] is True
    job = json.loads(redacted["jobs/waiting.json"])["first"][0]   # since 0.15.0 a waiting file is in the export in short form
    assert job["path"].endswith(".mkv") and job["path"] in redacted["logs/mediaconverter.log"], "the job and its log lines share one code"
    again = bundle("?redact=true")[1]
    assert json.loads(again["jobs/waiting.json"])["first"][0]["path"] == job["path"], "codes are the same in every export"


def test_settings_import_previews_then_applies(client):
    c, media = client
    (media / "Second Show").mkdir()
    c.put("/api/settings", json={"vmaf_target": 95.0, "search_depth": "extended"})
    c.post("/api/watch", json={"path": str(media / "Night Train"), "interval_minutes": 30})
    exported = c.get("/api/export/settings").json()
    # Change things, then bring the export back.
    c.put("/api/settings", json={"vmaf_target": 90.0, "search_depth": "fast", "concurrency": 2})
    watch_id = c.get("/api/watch").json()[0]["id"]
    c.put(f"/api/watch/{watch_id}", json={"interval_minutes": 5})
    exported["settings"].update({"made_up_setting": 1, "codec": "h266", "min_savings_pct": 500})
    exported["watch_folders"] += [{"path": str(media / "Second Show"), "interval_minutes": 120, "enabled": False, "options": {}},
                                  {"path": "/etc", "interval_minutes": 60}, {"path": str(media / "Gone")}]
    plan = c.post("/api/import/settings", json={"data": exported}).json()
    assert plan["applied"] is False
    assert {x["key"]: (x["from"], x["to"]) for x in plan["changes"]} == {"vmaf_target": (90.0, 95.0), "search_depth": ("fast", "extended"), "concurrency": (2, 1)}
    assert plan["unknown"] == ["made_up_setting"] and sorted(x["key"] for x in plan["invalid"]) == ["codec", "min_savings_pct"]
    assert [w["path"] for w in plan["watch_folders"]["add"]] == [str(media / "Second Show")]
    assert [w["interval_minutes"] for w in plan["watch_folders"]["update"]] == [30]
    assert sorted(w["reason"] for w in plan["watch_folders"]["invalid"]) == ["folder not found", "outside the media folders of this installation"]
    # The preview changed nothing.
    assert c.get("/api/settings").json()["vmaf_target"] == 90.0 and len(c.get("/api/watch").json()) == 1
    done = c.post("/api/import/settings", json={"data": exported, "apply": True}).json()
    assert done["applied"] is True
    now = c.get("/api/settings").json()
    assert (now["vmaf_target"], now["search_depth"], now["concurrency"], now["codec"]) == (95.0, "extended", 1, "hevc")
    folders = {w["path"]: w for w in c.get("/api/watch").json()}
    assert folders[str(media / "Night Train")]["interval_minutes"] == 30
    assert folders[str(media / "Second Show")]["enabled"] is False and len(folders) == 2
    # A second import of the same file has nothing left to do.
    again = c.post("/api/import/settings", json={"data": exported}).json()
    assert again["changes"] == [] and again["watch_folders"]["add"] == [] and again["watch_folders"]["update"] == []
    # Something that is not a settings export is refused.
    assert c.post("/api/import/settings", json={"data": {"tests": []}}).status_code == 400


def test_setting_values_are_checked(client):
    c, _ = client
    bad = [{"codec": "h266"}, {"vmaf_target": 500}, {"vmaf_target": "high"}, {"concurrency": 0}, {"concurrency": 2.5}, {"schedule_start": "25:00"},
           {"output_dir": "x" * 2000}, {"output_dir": "a\nb"}, {"paused": "maybe"}, {"log_max_mb": -1}, {"nonexistent": 1}, {"vmaf_target": float("1e999") if False else "nan"}]
    for change in bad:
        assert c.put("/api/settings", json=change).status_code == 400, change
    # One bad value keeps the whole change out.
    assert c.put("/api/settings", json={"vmaf_target": 94, "codec": "h266"}).status_code == 400
    assert c.get("/api/settings").json()["vmaf_target"] == config.DEFAULTS["vmaf_target"]
    assert c.put("/api/settings", json={"vmaf_target": "94.5", "concurrency": 2, "paused": False, "schedule_start": "07:30"}).json()["vmaf_target"] == 94.5


def test_the_log_is_kept_within_its_limits_and_can_be_purged(client, monkeypatch):
    import os
    import time
    c, _ = client
    monkeypatch.setattr(log, "CHUNK_BYTES", 2000)
    assert c.get("/api/logs").json()["max_bytes"] == 100 * 1024 * 1024 and c.get("/api/logs").json()["max_days"] == 30
    for i in range(400):
        log.log.info("line %04d %s", i, "x" * 60)
    files = log.files()
    assert len(files) > 5 and os.path.basename(files[0]) == log.FILE_NAME, "the log is cut into files, the current one first"
    assert all(os.path.getsize(f) <= 2200 for f in files)
    usage = c.get("/api/logs").json()
    assert usage["files"] == len(files) and usage["bytes"] == sum(os.path.getsize(f) for f in files) and usage["oldest"] <= time.time()
    # A size limit removes the oldest files first.
    newest = open(files[1]).read()
    monkeypatch.setitem(log._limits, "bytes", 6000)
    log.prune()
    kept = log.files()
    assert len(kept) < len(files) and sum(os.path.getsize(f) for f in kept) <= 6000 + 2200 and open(kept[1]).read() == newest
    # An age limit removes files last written before it.
    old = kept[-1]
    os.utime(old, (time.time() - 40 * 86400,) * 2)
    monkeypatch.setitem(log._limits, "bytes", 0)
    log.prune()
    assert old not in log.files() and len(log.files()) == len(kept) - 1
    # The limits are settings.
    assert c.put("/api/settings", json={"log_max_mb": 250, "log_max_days": 7}).status_code == 200
    assert (log._limits["bytes"], log._limits["days"]) == (250 * 1024 * 1024, 7)
    # Purge empties everything and says who did it.
    removed = c.post("/api/logs/purge").json()
    assert removed["files"] >= 2 and removed["bytes"] > 2000
    left = log.files()
    assert len(left) == 1 and f"Log purged by {ADMIN_NAME}" in open(left[0]).read() and "line 0399" not in open(left[0]).read()

