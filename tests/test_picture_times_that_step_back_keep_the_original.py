"""A file whose own picture times step backwards is kept, with the reason, and is no fault of the program.

What is tested: a recording joined from two takes can store a keyframe, and the pictures after it, with
times that lie before pictures stored ahead of them. ffmpeg's decoder stops trusting the file's picture
times at the first such place and takes the decode times from there on, which moves pictures of a
variable frame rate file; the check "frame times" then refuses the output, rightly. No conversion can
keep times that run backwards, so such a file ends as a kept original that names the places, is not
listed under Issues and is remembered, instead of failing as something the program should change.
  * `pipeline.backward_steps` finds the place in a generated clip and none in clips without one: the
    same clip without the join, a trimmed clip that hides pictures, a stream with open groups of pictures;
  * a whole conversion of the joined clip with a CPU encoder is kept with the reason;
  * the same clip without the join converts and passes "frame times";
  * a frame times failure in a file without such a place fails as before.
Every name and figure is made up; the stand-ins are built with ffmpeg alone.
"""
import subprocess

import pytest

from tests.standins import convert, joined_recording, starts_after_stored_pictures
from vc import config, hardware, learn, pipeline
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


def test_the_place_where_the_times_step_back_is_found(place):
    """What it tests: one place, at the time the stand-in put it; the same clip without the join has none."""
    media, _ = place
    at = joined_recording(media / "Harbour Lights.mov")
    assert pipeline.backward_steps(str(media / "Harbour Lights.mov"), 0) == [at]
    assert joined_recording(media / "Night Train.mov", join=False) is None
    assert pipeline.backward_steps(str(media / "Night Train.mov"), 0) == []
    assert pipeline.backward_steps(str(media / "not there.mov"), 0) is None, "a file that cannot be listed gives no answer"


def test_ordinary_files_have_no_such_place(place):
    """What it tests: hidden pictures before a cut and open groups of pictures (pictures shown before a keyframe stored ahead of them) are not steps back."""
    media, _ = place
    trimmed = media / "Episode 01.mov"
    starts_after_stored_pictures(trimmed, seconds=12, start=4.4, keyint=120, rate=60)
    assert pipeline.backward_steps(str(trimmed), 0) == []
    for name, codec in (("open h264.mkv", ["-c:v", "libx264", "-preset", "veryfast", "-bf", "3", "-g", "24", "-x264-params", "open-gop=1"]),
                        ("open hevc.mkv", ["-c:v", "libx265", "-preset", "veryfast", "-x265-params", "log-level=error:bframes=3:keyint=24:open-gop=1"])):
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=24:d=8", *codec, str(media / name)], check=True)
        assert pipeline.backward_steps(str(media / name), 0) == [], name


def test_the_reason_names_the_places_and_is_a_warning_not_a_good_outcome():
    one = pipeline.stepped_back([41.5])
    assert one.startswith("The source's own picture times step back at 1 place (0:00:41), as where a recording was joined.")
    assert one.endswith("so the original is kept")
    assert "at 2 places (0:00:41, 0:01:37)" in pipeline.stepped_back([41.5, 97.25])
    many = pipeline.stepped_back([10.0 * n for n in range(1, 9)])
    assert "at 8 places (0:00:10, 0:00:20, 0:00:30, 0:00:40, 0:00:50 and more)" in many
    assert learn.categorize("skipped", one) == "Picture times step back in the source"
    assert not learn.kept_as_intended("Picture times step back in the source"), "something about the file: yellow, not green"


@real
def test_a_joined_recording_is_kept_with_the_reason(place):
    """What it tests: the whole conversion ends as a kept original that names the place; nothing is listed under Issues; the file is remembered and untouched."""
    media, tmp = place
    film = media / "Harbour Lights.mov"
    at = joined_recording(film)
    size = film.stat().st_size
    job = convert(film, tmp / "out")
    assert job["status"] == "skipped", job["message"]
    assert job["message"] == pipeline.stepped_back([at])
    assert job["detail"]["time_steps"] == {"places": 1, "at": [at]}
    rows = {c["name"]: c for c in job["detail"]["checks"]}
    assert not rows["frame times"]["ok"] and all(c["ok"] for name, c in rows.items() if name != "frame times"), rows
    assert not job["detail"].get("needs_program_change")
    db = Database()
    assert db.issues() == [], "a fault of the file is not something the program should change"
    assert learn.categorize(job["status"], job["message"]) == "Picture times step back in the source"
    assert film.stat().st_size == size and not list((tmp / "out").rglob("*.mkv")), "the original stays and no output is kept"


@real
def test_the_same_clip_without_the_join_converts(place):
    """What it tests: variable frame rate, B-frames and evenly spaced decode times alone do not trip anything; frame times are measured and pass."""
    media, tmp = place
    film = media / "Night Train.mov"
    joined_recording(film, join=False)
    job = convert(film, tmp / "out")
    assert job["status"] == "done", job["message"]
    rows = {c["name"]: c for c in job["detail"]["checks"]}
    assert rows["frame times"]["ok"] and rows["frame times"]["detail"].startswith("every picture within")
    assert "time_steps" not in job["detail"]


@real
def test_a_frame_times_failure_without_such_a_place_still_fails(place, monkeypatch):
    """What it tests: when the file has no step back (here: none is reported), the same failure is a failed verification on the Issues list, as before."""
    media, tmp = place
    film = media / "Harbour Lights.mov"
    joined_recording(film)
    monkeypatch.setattr(pipeline, "backward_steps", lambda path, v_index: [])
    job = convert(film, tmp / "out")
    assert job["status"] == "failed", job["message"]
    assert job["message"].startswith("Verification failed: frame times (pictures are up to ")
    assert job["detail"]["needs_program_change"] and len(Database().issues()) == 1

    monkeypatch.setattr(pipeline, "backward_steps", lambda path, v_index: None)   # the packets could not be listed
    again = convert(film, tmp / "out")
    assert again["status"] == "failed", "no answer is no excuse"
