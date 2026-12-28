"""The progress bar moves while a converted audio track is compared with the original.

What is tested: the check of a track before the encode has two parts, encoding the track on its own and
comparing the result with the original. The bar only followed the first, so on a long film it stood at
60% of the track for minutes with the encode's last speed still shown ("stuck at the same %"). The
comparison's decodes now report how far they are, the bar covers the remaining 40% with them, the status
line says what is being compared, and the stale speed is cleared. What each test checks is stated in its
first line.
"""
import subprocess

import pytest

from vc import audiocheck, hardware, pipeline
from vc.tools import FFMPEG

usable = pytest.mark.skipif(not audiocheck.available(), reason="the audio measure is required")
SECONDS = 40


@pytest.fixture(scope="module")
def tracks(tmp_path_factory):
    """A lossless source track with its Opus and FLAC versions, each in a file of its own."""
    d = tmp_path_factory.mktemp("audio")
    run = lambda *a: subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y", *map(str, a)], check=True)
    run("-f", "lavfi", "-i", "anoisesrc=color=pink:sample_rate=48000:amplitude=0.3:seed=5,tremolo=f=3:d=0.8,pan=stereo|c0=c0|c1=0.8*c0",
        "-t", SECONDS, "-c:a", "pcm_s16le", d / "source.mka")
    run("-i", d / "source.mka", "-c:a", "libopus", "-b:a", "160k", d / "opus.mka")
    run("-i", d / "source.mka", "-c:a", "flac", d / "flac.mka")
    return d


def test_a_decode_reports_how_far_it_is_while_it_runs():
    """What it tests: a decode that takes three seconds reports rising fractions in between and 1.0 when it has ended."""
    seen = []
    audiocheck._decode(["-re", "-f", "lavfi", "-i", "sine=f=440:d=3", "-f", "md5", "-"], on_progress=seen.append, expected=3.0)
    assert seen == sorted(seen) and seen[-1] == 1.0
    assert any(0.1 < value < 1.0 for value in seen), seen


def test_a_decode_without_a_listener_runs_as_before():
    """What it tests: with no listener, or no known length, nothing is added to the command and the checksum comes back."""
    plain = audiocheck._decode(["-f", "lavfi", "-i", "sine=f=440:d=1", "-f", "md5", "-"])
    assert plain.startswith(b"MD5=")
    seen = []
    assert audiocheck._decode(["-f", "lavfi", "-i", "sine=f=440:d=1", "-f", "md5", "-"], on_progress=seen.append, expected=0.0) == plain
    assert seen == []


@usable
@pytest.mark.parametrize("action", ["opus", "flac"])
def test_the_comparison_covers_its_whole_share_and_measures_the_same(tracks, action):
    """What it tests: the fractions reported never fall, stay within 0 to 1, pass the half-way mark where the output is read, and the result is what it is without a listener."""
    seen = []
    args = (action, str(tracks / "source.mka"), str(tracks / f"{action}.mka"), 0, 2, SECONDS)
    followed = audiocheck.check(*args, source_stream="0:a:0", output_stream="0:a:0", on_progress=seen.append)
    plain = audiocheck.check(*args, source_stream="0:a:0", output_stream="0:a:0")
    assert followed["ok"] and followed == plain, (followed, plain)
    assert seen and seen == sorted(seen) and 0.0 <= seen[0] and seen[-1] <= 1.0
    assert any(0.4 < value <= 0.5 for value in seen), "the source's decode ends near the middle (45% for Opus, 50% for FLAC)"
    assert seen[-1] >= 0.9, seen


@usable
@pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
def test_the_job_shows_the_comparison_and_moves_its_bar(tmp_path, monkeypatch):
    """What it tests: while the comparison runs the job says "Comparing the Opus version of audio track 1 with the original", shows no stale speed, and its bar goes from 60% to 80% at the comparison's half."""
    import os
    import threading

    from vc import config
    from vc.db import Database
    media = tmp_path / "media" / "Show"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    src = media / "Episode 01.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=24", "-f", "lavfi", "-i", "sine=f=440:d=24",
                    "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M", "-c:a", "flac", "-compression_level", "0", str(src)], check=True)
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "vmaf_floor": 60.0, "output_dir": str(tmp_path / "out"),
                        "audio_mode": "transparent"})
    job_id = db.add_job(str(src), root=os.path.dirname(os.path.dirname(str(src))))
    job = pipeline.Pipeline(db, db.claim_next(), db.settings(), threading.Event())
    seen, measure = {}, audiocheck.check

    class Reached(Exception):
        pass

    def check(*args, on_progress=None, **more):
        seen["at start"] = db.get_job(job_id)
        job._last_write = 0
        on_progress(0.5)
        seen["half way"] = db.get_job(job_id)
        raise Reached()
    monkeypatch.setattr(pipeline.audiocheck, "check", check)
    with pytest.raises(Reached):
        job.run()
    assert measure is not check
    start, half = seen["at start"], seen["half way"]
    assert start["message"] == "Comparing the Opus version of audio track 1 with the original" and start["status"] == "analyzing"
    assert "live" not in start["detail"], "the encode's last speed is not shown for the comparison"
    assert start["progress"] == pytest.approx(0.6) and half["progress"] == pytest.approx(0.8)
