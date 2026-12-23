"""A source with a variable frame rate.

What is tested: such a stream is labelled with one rate and averages another (here 60 and 48).
The converted file's header carries the label, so comparing rates used to fail a correct
conversion. The file is now held to its frame count and duration, and a file with a constant
rate is still held to that rate. Needs ffmpeg with libx265 and libvmaf on PATH.
"""
import os
import subprocess
import threading

import pytest

from vc import config, hardware
from vc.tools import FFMPEG

pytestmark = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def variable(tmp_path, monkeypatch):
    """24 seconds at 60 frames per second with every fifth frame missing: 1,152 frames, labelled 60, averaging 48."""
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    src = media / "phone clip.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=60:d=24", "-vf", "select='not(eq(mod(n,5),4))'",
                    "-fps_mode", "vfr", "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M", str(src)], check=True)
    return src, tmp_path / "out"


def test_the_probe_reads_both_rates(variable):
    from vc.probe import probe
    info = probe(str(variable[0]))
    assert round(info.fps_nominal) == 60 and 47.5 < info.fps < 48.5 and info.frames == 1152


def test_a_variable_frame_rate_file_converts_and_is_held_to_frames_and_duration(variable):
    src, out = variable
    from vc.db import Database
    from vc.pipeline import Pipeline
    from vc.probe import probe
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "vmaf_floor": 60.0, "output_dir": str(out)})
    job_id = db.add_job(str(src), root=os.path.dirname(os.path.dirname(str(src))))
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    job = db.get_job(job_id)
    assert job["status"] == "done", job["message"]
    checks = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in checks.values()), checks
    assert checks["frame rate"]["detail"].startswith("variable: labelled 60.000, averages 48.") and "frame count and the duration" in checks["frame rate"]["detail"]
    assert "1152" in checks["frame count"]["detail"]
    result = probe(job["output_path"])
    assert abs(result.duration - probe(str(src)).duration) < 0.1
    assert "warnings" not in job["detail"] and db.issue_count() == 0, "a variable frame rate is not a fault of the file"
