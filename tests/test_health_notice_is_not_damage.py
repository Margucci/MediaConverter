"""A harmless ffmpeg notice is not damage, and a timing complaint of the copy's own making is not a fault.

What is tested: on the first large run in replace mode (0.13.0) 22 of 37 checked files were kept as
"Damaged" and none of them was. Three causes, each held here:

  * ffmpeg writes "Could not find codec parameters for stream N ... / Consider increasing the value
    for the 'analyzeduration' ..." as one message of two lines when a picture subtitle track has its
    first picture later than the opening read reaches. Only the first line carries the level
    "[warning]"; the second was read as an error line and counted as damage.
  * "pts (42) < dts (123) in stream 0", written by the copy the check makes, was counted as damage.
  * "non monotonically increasing dts to muxer in stream 0" was counted as a timestamp fault on files
    whose pictures are all where they belong: Matroska stores no decode time, ffmpeg makes one up, and
    for a file that opens with a keyframe stored ahead of pictures shown before it the made-up ladder
    overtakes a true time.

The first tests need no ffmpeg. The last two build such files and run the real check on them; each
first proves that ffmpeg still writes the message for that file, so the test keeps its meaning.
What each test checks is stated in its first line.
"""
import struct
import subprocess

import pytest

from vc import hardware, health
from vc.probe import probe
from vc.tools import FFMPEG, ErrorLines

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")

NOTICE = ["[in#0/matroska,webm @ 0x55fffc98ddc0] [warning] Could not find codec parameters for stream 2 (Subtitle: hdmv_pgs_subtitle (pgssub)): unspecified size",
          "Consider increasing the value for the 'analyzeduration' (0) and 'probesize' (5000000) options"]


def judged(*lines):
    errors = ErrorLines()
    for line in lines:
        errors.add(line)
    return health.classify(errors, timed=False)


def test_the_notice_about_a_late_subtitle_track_is_not_damage():
    """What it tests: both lines of the notice, as ffmpeg writes them, leave the file healthy, however many tracks print it."""
    found = judged(*NOTICE * 21)
    assert found["damage"] == [] and found["timestamps"] == [] and health.verdict(found) == "healthy"


def test_the_second_line_of_an_error_still_counts():
    """What it tests: a line without a level after an error line belongs to that error and is kept as damage."""
    found = judged("[matroska,webm @ 0x1] [error] Invalid data found when processing input", "Something more about it")
    assert [e["message"] for e in found["damage"]] == ["[matroska,webm] Invalid data found when processing input", "Something more about it"]


def test_an_error_after_the_notice_still_counts():
    """What it tests: the notice's level does not carry over to a later line that has a level of its own."""
    found = judged(*NOTICE, "[matroska,webm @ 0x1] [error] Invalid data found when processing input")
    assert len(found["damage"]) == 1 and health.verdict(found) == "damaged"


def test_a_warning_about_corrupt_packets_still_counts():
    """What it tests: the one kind of warning that is damage is still kept after the change."""
    found = judged(*NOTICE, "[in#0/matroska,webm @ 0x1] [warning] corrupt input packet in stream 0")
    assert health.verdict(found) == "damaged"


def test_pts_before_dts_is_a_timing_matter_not_damage():
    """What it tests: "pts (42) < dts (123) in stream 0" is sorted with the timestamp faults."""
    found = judged("[null @ 0x1] [error] pts (42) < dts (123) in stream 0", "[null @ 0x1] [error] pts (84) < dts (164) in stream 0")
    assert found["damage"] == [] and found["timestamps"][0]["count"] == 2 and health.verdict(found) == "repairable"


@pytest.mark.parametrize("damage, wrong", [
    (["Consider increasing the value for the 'analyzeduration' (0) and 'probesize' (5000000) options"], True),
    (["[null] pts (42) < dts (123) in stream 0"], True),
    (["Consider increasing the value for the 'analyzeduration' (0) and 'probesize' (5000000) options", "[matroska,webm] Invalid data found when processing input"], False),
    (["The file could not be read to the end (ffmpeg exited with code 1)"], False),
    ([], False),
])
def test_a_stored_verdict_is_known_as_wrong_only_when_nothing_else_was_found(damage, wrong):
    """What it tests: a "damaged" report of an earlier version counts as wrong only if every damage line is one of the two that are none."""
    report = {"verdict": "damaged", "damage": [{"message": m, "count": 1, "near": None} for m in damage]}
    assert health.wrongly_damaged(report) is wrong
    assert health.wrongly_damaged({**report, "verdict": "healthy"}) is False and health.wrongly_damaged(None) is False


# real files -----------------------------------------------------------------------------------------
def picture_subtitles(path, at):
    """A Blu-ray picture subtitle stream (.sup) with one 8x8 square, shown at `at` seconds for two seconds."""
    def segment(pts, kind, payload):
        return b"PG" + struct.pack(">IIBH", pts, 0, kind, len(payload)) + payload

    def display(pts, number, show):
        placed = struct.pack(">HBBHH", 0, 0, 0, 100, 100) if show else b""
        out = segment(pts, 0x16, struct.pack(">HHBHBBBB", 1920, 1080, 0x10, number, 0x80 if show else 0, 0, 0, 1 if show else 0) + placed)
        out += segment(pts, 0x17, struct.pack(">BBHHHH", 1, 0, 100, 100, 8, 8))
        if show:
            lines = (bytes([1] * 8) + b"\x00\x00") * 8
            out += segment(pts, 0x14, bytes([0, 0, 1, 235, 128, 128, 255]))
            out += segment(pts, 0x15, struct.pack(">HBB", 0, 0, 0xC0) + (len(lines) + 4).to_bytes(3, "big") + struct.pack(">HH", 8, 8) + lines)
        return out + segment(pts, 0x80, b"")
    path.write_bytes(display(int(at * 90000), 0, True) + display(int((at + 2) * 90000), 1, False))


def printed(path):
    """What the check's own command makes ffmpeg write for this file, without the check's handling of it."""
    return subprocess.run([FFMPEG, "-hide_banner", "-v", "level+warning", "-i", str(path), "-map", "0:v?", "-map", "0:a?", "-map", "0:s?",
                           "-c", "copy", "-f", "null", "-"], capture_output=True, text=True).stderr


@real
def test_a_file_with_a_late_picture_subtitle_track_is_healthy(tmp_path):
    """What it tests: a file whose two picture subtitle tracks start 10 s in, past ffmpeg's opening read, makes ffmpeg write the notice and is judged healthy."""
    video, sup, film = tmp_path / "video.mkv", tmp_path / "late.sup", tmp_path / "Night Train.mkv"
    # noise makes the picture expensive: more than 5 MB of video come before the first subtitle picture
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=13,noise=alls=40:allf=t", "-f", "lavfi", "-i", "sine=d=13",
                    "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "6M", "-c:a", "aac", str(video)], check=True)
    picture_subtitles(sup, 0)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(video), "-itsoffset", "10", "-i", str(sup), "-itsoffset", "10", "-i", str(sup),
                    "-map", "0", "-map", "1", "-map", "2", "-c", "copy", str(film)], check=True)
    said = printed(film)
    assert said.count("Could not find codec parameters for stream") == 2 and said.count("Consider increasing the value") == 2, said
    report = health.check(probe(str(film)), "quick")
    assert report["verdict"] == "healthy" and report["damage"] == [] and report["timestamps"] == [], report


@real
def test_a_file_that_opens_with_pictures_stored_after_their_keyframe_is_healthy(tmp_path):
    """What it tests: a file cut at a keyframe stored ahead of two earlier pictures makes a plain copy complain about decode times, and is judged healthy."""
    from test_frame_times_opening_pictures import opens_with_earlier_pictures
    film = tmp_path / "Harbour Lights.mkv"
    opens_with_earlier_pictures(film)
    plain = subprocess.run([FFMPEG, "-hide_banner", "-v", "level+warning", "-i", str(film), "-map", "0", "-c", "copy", "-f", "null", "-"],
                           capture_output=True, text=True).stderr
    assert "non monotonically increasing dts to muxer in stream 0" in plain, plain
    report = health.check(probe(str(film)), "quick")
    assert report["verdict"] == "healthy" and report["timestamps"] == [] and report["damage"] == [], report
