"""A TrueHD track is measured like other lossless audio, and its packed time stamps are no fault.

What is tested, two faults seen on one film:
1. ffprobe states no duration for TrueHD packets in Matroska, so the bitrate measurement skipped every line and
   the track stayed at 0: it counted as video (the figure read about a fifth too high), its saving counted as
   nothing, and Automatic audio never offered Opus for it.
2. TrueHD has 1,200 packets a second and Matroska stores whole milliseconds, so neighbours share a time. The
   quick check's discarded copy called each pair a timestamp fault: "Repairable", with hundreds of findings.
"""
import subprocess

import pytest

from vc import audio, health
from vc.probe import probe
from vc.tools import FFMPEG, FFPROBE


def with_truehd(path):
    """100 s of small H.264 with a stereo TrueHD track and an AAC track, none with a stated bitrate."""
    ran = subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=100", "-f", "lavfi", "-i", "sine=f=440:d=100:r=48000",
                          "-f", "lavfi", "-i", "sine=f=330:d=100:r=48000", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                          "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:a:0", "truehd", "-strict", "-2", "-ac", "2", "-c:a:1", "aac", "-b:a:1", "128k", str(path)],
                         capture_output=True, text=True)
    if ran.returncode:
        pytest.skip("this ffmpeg build has no TrueHD encoder")


def stream_bits(path, stream):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", stream, "-show_entries", "packet=size", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return sum(int(x) for x in out.replace(",", " ").split()) * 8 / 100


def test_packet_times_stand_in_for_missing_durations():
    """What it tests: packets without a duration are timed from first to last in each window; packets with durations are summed as before."""
    windows = [(15.0 + n / 1200, None) for n in range(24000)] + [(50.0 + n / 1200, None) for n in range(24000)]
    assert audio._measured_seconds(windows) == pytest.approx(40.0, abs=0.01)
    assert audio._measured_seconds([(float(n), 0.5) for n in range(40)]) == pytest.approx(20.0)


def test_truehd_gets_a_bitrate_and_leaves_the_video_figure(tmp_path):
    """What it tests: the TrueHD track's bitrate is within 5% of its real one, and the video bitrate worked out from the size is no longer inflated by the audio."""
    film = tmp_path / "Harbour Lights.mkv"
    with_truehd(film)
    info = probe(str(film))
    assert info.video_bitrate_derived and info.audio[0].codec == "truehd" and info.audio[0].bitrate == 0
    before = info.video_bitrate
    audio.measure_missing_bitrates(info)
    assert info.audio[0].bitrate == pytest.approx(stream_bits(film, "a:0"), rel=0.05)
    assert info.audio[1].bitrate == pytest.approx(stream_bits(film, "a:1"), rel=0.05), "other audio is taken off the video figure too"
    true_video = stream_bits(film, "v:0")
    assert before > 1.5 * true_video, "the stand-in must show the fault"
    assert info.video_bitrate == pytest.approx(true_video, rel=0.15)   # what remains is the container's own bytes, large on so small a file
    plan = audio.plan(info, "transparent")
    assert plan[0]["source_bytes"] > 0


def test_equal_times_in_a_truehd_track_are_no_fault(tmp_path):
    """What it tests: the plain copy reports the pairs as faults (the stand-in shows it), the quick check calls the file healthy, in both depths."""
    film = tmp_path / "Harbour Lights.mkv"
    with_truehd(film)
    plain = subprocess.run([FFMPEG, "-hide_banner", "-v", "level+warning", "-i", str(film), "-map", "0:a:0", "-c", "copy", "-f", "null", "-"],
                           capture_output=True, text=True).stderr
    assert "non monotonically increasing dts" in plain
    info = probe(str(film))
    quick = health.check(info, "quick")
    assert quick["verdict"] == "healthy" and not quick["timestamps"], quick
    assert health.check(info, "thorough")["verdict"] == "healthy"


def test_a_time_that_really_falls_back_is_still_reported(tmp_path):
    """What it tests: with the packets of the TrueHD track moved so that one time falls behind the one before, the same copy still reports it."""
    film = tmp_path / "Harbour Lights.mkv"
    with_truehd(film)
    # the check's own expression after one that sends every 5000th packet 50 ms back
    back = "setts=pts=PTS-50*eq(mod(N\\,5000)\\,4999):dts=DTS-50*eq(mod(N\\,5000)\\,4999)"
    ran = subprocess.run([FFMPEG, "-hide_banner", "-v", "level+warning", "-i", str(film), "-map", "0:a:0", "-c", "copy",
                          "-bsf:a:0", back + "," + health.EQUAL_TIMES_APART, "-f", "null", "-"], capture_output=True, text=True).stderr
    assert "non monotonically increasing dts" in ran
    assert ran.count("non monotonically increasing dts") < 100, "only the packets that fell back, not every pair"
