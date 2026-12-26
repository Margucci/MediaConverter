"""The progress of an encode counts the pictures written, not ffmpeg's own clock.

What is tested: ffmpeg's progress clock and speed follow the track that is furthest behind. A
subtitle track that has not had a line yet holds them at nothing, so the bar stayed at 0% with no
time left shown. Given the number of pictures and the frame rate, run_ffmpeg reports the position
and the speed from the pictures written, and the error lines know how far the run got.
Needs ffmpeg. What each test checks is stated in its first line.
"""
import shutil
import subprocess

import pytest

from vc import tools

pytestmark = pytest.mark.skipif(not shutil.which(tools.FFMPEG), reason="ffmpeg is not installed")

SECONDS, RATE = 20, 25


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """Twenty seconds of video with two subtitle tracks: one line early, and a second track whose only line comes at the very end."""
    folder = tmp_path_factory.mktemp("progress")
    early, late = folder / "early.srt", folder / "late.srt"
    early.write_text("1\n00:00:01,000 --> 00:00:02,000\nan early line\n")
    late.write_text("1\n00:00:19,000 --> 00:00:19,500\na late line\n")
    out = folder / "source.mkv"
    subprocess.run([tools.FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={RATE}:d={SECONDS}",
                    "-i", str(early), "-i", str(late), "-map", "0:v", "-map", "1:s", "-map", "2:s",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:s", "srt", str(out)], check=True)
    return out


def encode_args(clip, out):
    return ["-i", str(clip), "-map", "0:v", "-map", "0:s", "-c:v", "libx264", "-preset", "veryslow", "-c:s", "copy", "-f", "matroska", str(out)]


def test_progress_and_speed_follow_the_pictures_written(clip, tmp_path):
    """What it tests: with the picture count and the rate, reports rise through the run, end at 100%, and carry a speed."""
    seen, errors = [], tools.ErrorLines()
    ran = tools.run_ffmpeg(encode_args(clip, tmp_path / "b.mkv"), duration=SECONDS, on_progress=lambda f, fps, speed: seen.append((f, fps, speed)),
                           errors=errors, frames=SECONDS * RATE, rate=RATE)
    fractions = [f for f, _, _ in seen]
    assert ran["frames"] == SECONDS * RATE
    assert fractions == sorted(fractions) and fractions[-1] == 1.0
    assert any(0.15 < f < 1.0 for f in fractions), fractions      # it moved while the late subtitle track was still silent
    moving = [(fps, speed) for f, fps, speed in seen if fps > 0]
    assert moving and all(abs(speed - fps / RATE) < 1e-6 for fps, speed in moving)
    assert errors.frames == SECONDS * RATE and errors.position == pytest.approx(SECONDS, abs=0.1)
