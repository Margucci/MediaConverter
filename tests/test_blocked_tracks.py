"""A track that a Matroska file cannot hold as it is.

What is tested: the track in the way is named (by default the file is still skipped, as before);
with the setting on "convert" an audio track is decoded, packed as FLAC and measured; with the
setting on "drop" the track is left out and every other track is kept; nothing is left out or
converted unless that setting was chosen. The source is an FLV file with Nellymoser audio, a
codec Matroska has no identifier for. Needs ffmpeg with libx265 and libvmaf on PATH.
"""
import os
import subprocess
import threading

import pytest

from vc import audiocheck, config, hardware
from vc.tools import FFMPEG

pytestmark = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def flv(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    src = media / "clip.flv"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=24", "-f", "lavfi", "-i", "sine=f=440:d=24",
                    "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M", "-c:a", "nellymoser", "-ar", "22050", "-ac", "1", str(src)], check=True)
    return src, tmp_path / "out"


def convert(src, out, **settings):
    from vc.db import Database
    from vc.pipeline import Pipeline
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "vmaf_floor": 60.0, "output_dir": str(out), **settings})
    job_id = db.add_job(str(src), root=os.path.dirname(os.path.dirname(str(src))))
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    return db, db.get_job(job_id)


def test_the_default_is_to_skip_the_file_and_name_the_track(flv):
    src, out = flv
    from vc.config import DEFAULTS
    assert DEFAULTS["unsupported_tracks"] == "skip"
    db, job = convert(src, out)
    assert job["status"] == "skipped" and not out.exists() and src.exists()
    assert "audio track 1 (NELLYMOSER)" in job["message"] and "Original kept" in job["message"] and "Settings" in job["message"]
    blocked = job["detail"]["blocked_tracks"]
    assert [(b["kind"], b["name"]) for b in blocked] == [("audio", "audio track 1 (NELLYMOSER)")] and "nellymoser" in blocked[0]["reason"]
    assert "warnings" not in job["detail"] and db.issue_count() == 0


@pytest.mark.skipif(not audiocheck.available(), reason="the audio measure is required")
def test_convert_packs_the_decoded_track_as_flac_and_measures_it(flv):
    src, out = flv
    from vc.probe import probe
    db, job = convert(src, out, unsupported_tracks="convert")
    assert job["status"] == "done", job["message"]
    checks = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in checks.values()), checks
    result = probe(job["output_path"])
    assert [a.codec for a in result.audio] == ["flac"] and (result.audio[0].channels, result.audio[0].sample_rate) == (1, 22050)
    assert job["detail"]["converted_tracks"] == ["audio track 1 (NELLYMOSER)"]
    assert any(name.startswith("audio track 1") for name in checks), "the converted track went through the audio check"
    assert [w["kind"] for w in job["detail"]["warnings"]] == ["track_converted"] and db.issue_count() == 0


def test_drop_leaves_the_track_out_and_says_so(flv):
    src, out = flv
    from vc.probe import probe
    db, job = convert(src, out, unsupported_tracks="drop")
    assert job["status"] == "done", job["message"]
    checks = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in checks.values()), checks
    assert probe(job["output_path"]).audio == []
    assert job["detail"]["dropped_tracks"] == ["audio track 1 (NELLYMOSER)"]
    assert "audio track 1 (NELLYMOSER)" in checks["tracks left out"]["detail"]
    assert [w["kind"] for w in job["detail"]["warnings"]] == ["track_dropped"] and db.issue_count() == 0
    assert src.exists(), "the source with its track is still there"


def test_a_file_whose_tracks_all_fit_is_not_touched_by_the_setting(flv, tmp_path):
    src, out = flv
    from vc.probe import probe
    fits = src.with_name("fits.mkv")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=24", "-f", "lavfi", "-i", "sine=f=440:d=24",
                    "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M", "-c:a", "ac3", str(fits)], check=True)
    db, job = convert(fits, out, unsupported_tracks="drop")
    assert job["status"] == "done", job["message"]
    assert [a.codec for a in probe(job["output_path"]).audio] == ["ac3"]
    assert not {"blocked_tracks", "dropped_tracks", "warnings"} & set(job["detail"])


def test_the_setting_takes_only_its_three_values(client):
    c, _ = client
    assert c.get("/api/settings").json()["unsupported_tracks"] == "skip"
    assert c.put("/api/settings", json={"unsupported_tracks": "drop"}).status_code == 200
    assert c.put("/api/settings", json={"unsupported_tracks": "delete"}).status_code == 400
