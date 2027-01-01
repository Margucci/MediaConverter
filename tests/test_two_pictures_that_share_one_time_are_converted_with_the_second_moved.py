"""A source in which two pictures carry one time is encoded once more with the second moved by a tick.

What is tested: a recording can store two pictures next to each other with the very same picture time.
ffmpeg's decoder takes that as a fault and, from there to the end of the file, goes by the decode times
instead of the picture times. In a variable frame rate MP4 or MOV those run about a picture behind, so
every later picture of the output is moved and the check "frame times" refuses it, rightly. Such a file
used to fail as something the program should change, and a Retry failed the same way.
  * `pipeline.equal_times` finds the place in a generated clip and none in clips without one;
  * `pipeline.retimable` is true for MP4 and MOV only;
  * a whole conversion of the clip with a CPU encoder: the first encode fails "frame times" alone, the
    second, with the input option `pipeline.RETIME`, passes, and the file ends converted, off Issues;
  * the same clip without the pair converts in one encode, without the option;
  * the same pictures in a Matroska file convert in one encode: nothing is moved there;
  * the repeated encode is not one of the "Attempts per file": with one attempt allowed the file is still
    converted, in two encodes (after 0.18.1, the owner's pick; 0.18.1 counted it and failed such a file).
Every name and figure is made up; the stand-ins are built with ffmpeg alone.
"""
import subprocess
from types import SimpleNamespace

import pytest

from tests.standins import convert, starts_after_stored_pictures, two_pictures_one_time
from vc import config, hardware, pipeline
from vc.db import Database
from vc.tools import FFMPEG

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def frame_times(job):
    return [next(c for c in attempt["checks"] if c["name"] == "frame times") for attempt in job["detail"]["attempts"]]


def test_the_place_where_two_pictures_share_a_time_is_found(place):
    """What it tests: one place, at the time the stand-in put it; the same clip without the pair has none; a file that cannot be listed gives no answer."""
    media, _ = place
    at = two_pictures_one_time(media / "Harbour Lights.mp4")
    assert len(at) == 1 and pipeline.equal_times(str(media / "Harbour Lights.mp4"), 0) == at
    assert pipeline.backward_steps(str(media / "Harbour Lights.mp4"), 0) == [], "no time is lower than one before it, so the step-back rule sees nothing"
    assert two_pictures_one_time(media / "Night Train.mp4", pair=None) == []
    assert pipeline.equal_times(str(media / "Night Train.mp4"), 0) == []
    assert pipeline.equal_times(str(media / "not there.mp4"), 0) is None


def test_ordinary_files_have_no_such_place(place):
    """What it tests: B-frames, open groups of pictures and pictures hidden before a cut are not pictures that share a time."""
    media, _ = place
    trimmed = media / "Episode 01.mov"
    starts_after_stored_pictures(trimmed, seconds=12, start=4.4, keyint=120, rate=60)
    assert pipeline.equal_times(str(trimmed), 0) == []
    for name, codec in (("open h264.mp4", ["-c:v", "libx264", "-preset", "veryfast", "-bf", "3", "-g", "24", "-x264-params", "open-gop=1"]),
                        ("open hevc.mp4", ["-c:v", "libx265", "-preset", "veryfast", "-x265-params", "log-level=error:bframes=3:keyint=24:open-gop=1"])):
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=24:d=8", *codec, str(media / name)], check=True)
        assert pipeline.equal_times(str(media / name), 0) == [], name


def test_only_mp4_and_mov_are_encoded_with_the_option():
    """What it tests: the container decides; the option itself moves a picture only when its time equals the time of the picture stored before it."""
    assert pipeline.retimable(SimpleNamespace(container="mov,mp4,m4a,3gp,3g2,mj2"))
    assert not pipeline.retimable(SimpleNamespace(container="matroska,webm"))
    assert not pipeline.retimable(SimpleNamespace(container="avi")) and not pipeline.retimable(SimpleNamespace(container=""))
    assert pipeline.RETIME == ["-bsf:v", "setts=pts=if(eq(PTS\\,PREV_INPTS)\\,PTS+1\\,PTS)"]
    assert pipeline.Pipeline._retime is False, "no encode carries the option until a file's frame times have failed on such a place"


@real
def test_the_clip_is_converted_on_the_second_encode(place):
    """What it tests: the first encode fails "frame times" alone, the second passes with the option; the file ends converted, with what was found on its record and nothing under Issues."""
    media, tmp = place
    film = media / "Harbour Lights.mp4"
    at = two_pictures_one_time(film)
    job = convert(film, tmp / "out")
    assert job["status"] == "done", job["message"]
    first, second = frame_times(job)
    assert not first["ok"] and second["ok"] and second["detail"].startswith("every picture within"), (first, second)
    assert job["detail"]["equal_times"] == {"places": 1, "at": at, "moved": True}
    one, two = job["detail"]["attempts"]
    assert one["then"].startswith("The source has 1 place where two pictures carry one time (first at 0:00:00)")
    assert (one["config"], one["q"]) == (two["config"], two["q"]), "the same setting again: the setting was not at fault"
    assert Database().issues() == [] and not job["detail"].get("needs_program_change")
    assert list((tmp / "out").rglob("*.mkv")), "the output is kept"


@real
def test_the_same_clip_without_the_pair_converts_in_one_encode(place):
    """What it tests: a variable frame rate MP4 alone trips nothing: one encode, frame times pass, nothing is noted or moved."""
    media, tmp = place
    film = media / "Night Train.mp4"
    two_pictures_one_time(film, pair=None)
    job = convert(film, tmp / "out")
    assert job["status"] == "done", job["message"]
    assert [c["ok"] for c in frame_times(job)] == [True] and "equal_times" not in job["detail"]


@real
def test_the_same_pictures_in_a_matroska_file_need_nothing(place):
    """What it tests: copied into a Matroska file the two pictures still share a time, yet one encode passes: the option is for MP4 and MOV alone."""
    media, tmp = place
    two_pictures_one_time(media / "Harbour Lights.mp4")
    film = media / "Harbour Lights.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(media / "Harbour Lights.mp4"), "-c", "copy", str(film)], check=True)
    assert len(pipeline.equal_times(str(film), 0)) == 1
    job = convert(film, tmp / "out")
    assert job["status"] == "done", job["message"]
    assert [c["ok"] for c in frame_times(job)] == [True] and "equal_times" not in job["detail"]


@real
def test_the_repeated_encode_is_not_counted_as_an_attempt(place):
    """What it tests: with one attempt per file allowed, the file is still converted: the first encode fails "frame times" alone, the encode with the second picture moved runs although the attempts are used up, and nothing is put on Issues."""
    media, tmp = place
    film = media / "Harbour Lights.mp4"
    at = two_pictures_one_time(film)
    job = convert(film, tmp / "out", max_attempts=1)
    assert job["status"] == "done", job["message"]
    assert [c["ok"] for c in frame_times(job)] == [False, True]
    assert job["detail"]["equal_times"] == {"places": 1, "at": at, "moved": True}
    assert job["detail"]["attempts"][0]["then"].endswith("this encode is not counted as an attempt")
    assert not job["detail"].get("needs_program_change") and Database().issues() == []
