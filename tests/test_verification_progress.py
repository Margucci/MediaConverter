"""The progress of a whole-file quality check is counted in frames, not in time.

What is tested: scoring gives every frame it writes 40 ms whatever the file's frame rate, and a
spaced pass writes only the frames it keeps. Read as time over the file's length, the bar stood at
100% for the last sixth of a 29.97 fps file and peaked near a quarter at every 12th frame. With the
number of frames the run will write, the bar and the clock follow the work done. The first tests
use a stand-in program for ffmpeg; the last runs libvmaf on a real 30 fps clip. What each test
checks is stated in its first line.
"""
import stat
import subprocess

import pytest

from vc import quality, tools
from vc.probe import probe
from vc.tools import FFMPEG


def program(tmp_path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def reports(frames: list[int]) -> str:
    """Progress blocks as ffmpeg prints them while scoring: every frame written counts 40 ms."""
    blocks = [f'echo "frame={n}"; echo "out_time_us={n * 40000}"; echo "progress=continue"' for n in frames]
    return "\n".join(blocks) + "\n"


def test_a_thirty_frames_a_second_file_no_longer_reads_full_before_it_is(tmp_path):
    """What it tests: 100 s at 29.97 fps is 2,997 frames. At frame 2,500 time says 100 of 100 s; frames say 83%."""
    seen = []
    binary = program(tmp_path, "scoring", reports([1000, 2500, 2997]))
    by_time = []
    tools.run_ffmpeg([], duration=100.0, on_progress=lambda f, *_: by_time.append(round(f, 3)), binary=binary)
    assert by_time == [0.4, 1.0, 1.0], "the fault: full at frame 2,500 of 2,997"
    tools.run_ffmpeg([], duration=100.0, on_progress=lambda f, *_: seen.append(round(f, 3)), binary=binary, frames=2997)
    assert seen == [0.334, 0.834, 1.0]


def test_a_film_at_twenty_four_frames_reaches_the_end(tmp_path):
    """What it tests: at 23.976 fps time stopped at 96%; counted in frames the last report is 100%."""
    seen = []
    tools.run_ffmpeg([], duration=100.0, on_progress=lambda f, *_: seen.append(round(f, 3)),
                     binary=program(tmp_path, "film", reports([1200, 2398])), frames=2398)
    assert seen == [0.5, 1.0]


def test_progress_never_leaves_zero_to_one(tmp_path):
    """What it tests: a file with a few more frames than expected (a header that understates) still reads at most 100%."""
    seen = []
    tools.run_ffmpeg([], duration=10.0, on_progress=lambda f, *_: seen.append(f), binary=program(tmp_path, "more", reports([50, 130])), frames=120)
    assert seen[0] == pytest.approx(50 / 120) and seen[1] == 1.0


@pytest.mark.parametrize("total", [97, 970, 1000, 5, 172800])
def test_the_number_of_frames_a_pass_writes(total):
    """What it tests: every frame writes all of them, every 3rd all but one in 97, and every 6th and 12th the kept groups: three for each frame scored."""
    assert quality.frames_fed(total, 1) == total
    assert quality.frames_fed(total, 3) == total - total // 97
    for spacing in (6, 12):
        kept = sum(1 for n in range(total) if quality._in_group(n, spacing))
        assert quality.frames_fed(total, spacing) == kept
        assert abs(kept - 3 * quality.scored_count(total, spacing)) <= 2


def test_a_real_spaced_pass_on_a_thirty_frames_a_second_clip_ends_at_full(tmp_path):
    """What it tests: every 12th frame of a real 30 fps clip. Its progress ends at 100%; by time it would have ended near 30%."""
    ref, dis = str(tmp_path / "ref.mkv"), str(tmp_path / "dis.mkv")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=13", "-vf", "noise=alls=12:allf=t",
                    "-c:v", "libx264", "-preset", "ultrafast", "-qp", "12", ref], check=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", ref, "-c:v", "libx265", "-preset", "ultrafast", "-crf", "34",
                    "-x265-params", "log-level=error", "-pix_fmt", "yuv420p10le", dis], check=True)
    info = probe(ref)
    assert info.frames == 390
    seen: list[float] = []
    scores = quality.vmaf_frames(dis, ref, info, str(tmp_path), subsample=12, on_progress=lambda f, *_: seen.append(f),
                                 duration=info.duration, frames=info.frames)
    assert len(scores) == quality.scored_count(390, 12)
    assert seen and seen[-1] == 1.0 and seen == sorted(seen)
    written = quality.frames_fed(390, 12)
    assert written * 0.04 / info.duration < 0.35, "what the old reading would have ended at"
