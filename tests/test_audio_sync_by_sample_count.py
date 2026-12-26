"""The audio check compares the sound by sample count and judges the time labels apart.

What is tested: a correct Opus copy reads an offset of 0.00 ms also when its track starts late in
the source or when the source's time labels wander inside packed blocks, the two cases that were
turned down before 0.13.0 although the sound had not moved. A copy that really is 5 ms late, and
a copy that drifts, are still turned down. The start of a track in a finished file is compared
with its start in the source. Needs ffmpeg with libopus and the audio measure.
What each test checks is stated in its first line.
"""
import subprocess

import pytest

from vc import audiocheck
from vc.tools import FFMPEG

pytestmark = pytest.mark.skipif(not audiocheck.available(), reason="the audio measure is required")

SECONDS = 150
NOISE = "anoisesrc=color=pink:sample_rate=48000:amplitude=0.3:seed=7,tremolo=f=3:d=0.8,pan=stereo|c0=c0|c1=0.8*c0"


def ffmpeg(*args):
    subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """A source with video and a FLAC track in 4096-sample frames, and variants of it."""
    d = tmp_path_factory.mktemp("sync")
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=160x90:r=24:d={SECONDS}", "-f", "lavfi", "-i", NOISE, "-t", SECONDS,
           "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "flac", "-frame_size", "4096", d / "plain.mkv")
    # The audio track starts 93 ms after the picture, as a track muxed with a delay does.
    ffmpeg("-i", d / "plain.mkv", "-itsoffset", "0.093", "-i", d / "plain.mkv", "-map", "0:v", "-map", "1:a", "-c", "copy", d / "late.mkv")
    # Time labels that fall behind inside every group of eight frames and catch up at the next, as packed frames read.
    ffmpeg("-i", d / "plain.mkv", "-map", "0", "-c", "copy", "-bsf:a", "setts=ts='round(N*4096/48-mod(N,8)*0.4)'", d / "wander.mkv")
    return d


def opus_alone(source, out, filters="aformat=channel_layouts=stereo"):
    """The track encoded on its own, as the check before the encode does it."""
    ffmpeg("-i", source, "-map", "0:a:0", "-vn", "-sn", "-dn", "-c:a", "libopus", "-b:a", "160k", "-filter:a", filters,
           "-default_mode", "passthrough", "-f", "matroska", out)
    return audiocheck.check("opus", str(source), str(out), 0, 2, SECONDS, source_stream="0:a:0", output_stream="0:a:0")


def test_a_correct_copy_reads_no_offset(made):
    """What it tests: the plain case. Offset 0.00 ms in every window, time labels within the limit, passes."""
    result = opus_alone(made / "plain.mkv", made / "plain.mka")
    assert result["ok"], result["detail"]
    assert result["offsets_ms"] == [0.0] * audiocheck.WINDOWS and abs(result["label_ms"]) <= 1.0


def test_a_track_that_starts_late_is_not_read_as_shifted(made):
    """What it tests: the track starts 93 ms into the file. The sound reads 0.00 ms and the start difference is taken out of the labels."""
    result = opus_alone(made / "late.mkv", made / "late.mka")
    assert result["ok"], result["detail"]
    assert result["offsets_ms"] == [0.0] * audiocheck.WINDOWS
    assert result["label_shift_ms"] == pytest.approx(93.0, abs=1.0) and abs(result["label_ms"]) <= 2.0


def test_wandering_time_labels_do_not_turn_a_track_down(made):
    """What it tests: labels up to 2.8 ms behind inside packed blocks. The sound reads 0.00 ms; the labels are reported and stay under their limit."""
    result = opus_alone(made / "wander.mkv", made / "wander.mka")
    assert result["ok"], result["detail"]
    assert result["offsets_ms"] == [0.0] * audiocheck.WINDOWS
    assert abs(result["label_ms"]) <= audiocheck.LABEL_MAX_MS and "time labels within" in result["detail"]


def test_a_copy_that_is_five_ms_late_is_turned_down(made):
    """What it tests: 5 ms of silence put in front of the sound. Every window reads 5.00 ms and the track fails."""
    result = opus_alone(made / "plain.mkv", made / "shift.mka", "adelay=5:all=1,aformat=channel_layouts=stereo")
    assert not result["ok"] and "offset 5.00 ms exceeds 2 ms" in result["detail"]
    assert result["offsets_ms"] == [5.0] * audiocheck.WINDOWS


def test_a_copy_that_drifts_is_turned_down(made):
    """What it tests: a copy played 1 part in 12,000 too slow. The windows read a growing offset and the last one decides."""
    result = opus_alone(made / "plain.mkv", made / "drift.mka", "asetrate=48004,aresample=48000,aformat=channel_layouts=stereo")
    assert not result["ok"] and "offset" in result["detail"]
    sizes = [abs(x) for x in result["offsets_ms"]]
    assert sizes == sorted(sizes) and sizes[-1] > audiocheck.SYNC_MAX_MS and abs(result["offset_ms"]) == sizes[-1]


def test_the_start_in_a_finished_file_is_compared_with_the_source(made):
    """What it tests: start_moved reads about 0 for a track kept in place (also one that starts late) and about 5 ms for one moved by 5 ms."""
    for name in ("plain", "late"):
        ffmpeg("-i", made / f"{name}.mkv", "-map", "0", "-c:v", "copy", "-c:a", "libopus", "-b:a", "160k", made / f"{name}_done.mkv")
        moved = audiocheck.start_moved(str(made / f"{name}.mkv"), "0:a:0", str(made / f"{name}_done.mkv"), "0:a:0")
        assert moved is not None and abs(moved) <= 1.0, (name, moved)   # 1 ms is Matroska's rounding of Opus's 6.5 ms lead-in
    ffmpeg("-i", made / "plain.mkv", "-itsoffset", "0.005", "-i", made / "plain.mka", "-map", "0:v", "-map", "1:a", "-c", "copy", made / "moved.mkv")
    moved = audiocheck.start_moved(str(made / "plain.mkv"), "0:1", str(made / "moved.mkv"), "0:a:0")
    assert moved == pytest.approx(5.0, abs=1.0) and abs(moved) > audiocheck.START_MAX_MS
    assert audiocheck.start_moved(str(made / "plain.mkv"), "0:a:0", str(made / "nothing.mkv"), "0:a:0") is None
