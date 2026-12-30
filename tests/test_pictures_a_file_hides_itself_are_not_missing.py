"""Pictures that a file stores but does not present are not "missing" from its conversion; pictures that are really lost still are.

What is tested: a clip trimmed on a phone (an MP4 or MOV) keeps every picture from the keyframe before the
cut, and its edit list starts the film at the cut. The file's reader marks the stored pictures before it
"discard": every decoder drops them and no player shows them. The check "pictures" holds the output
against the source's stored packets, so with more than 16 such pictures it failed a good conversion
("N of the source's pictures are not in the output (N of them before the first picture that can be
shown)") and "frame times" could not be measured. Now the packets the file itself leaves out are taken out
of the count and of the times, by the mark the file's own reader gives them and by nothing else: pictures
missing without that mark fail the check exactly as before. A file that hides pictures is also never
taken by the video copy, which would show them. Every name is made up; the stand-in is built with ffmpeg
alone. What each test checks is stated in its first line.
"""
import threading

import pytest

from tests.standins import convert, counts, starts_after_stored_pictures, with_empty_packets
from vc import config, hardware, pipeline
from vc.db import Database
from vc.probe import probe

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
HIDDEN = 24   # 0.4 s at 60 pictures a second, from the keyframe at 4.0 s to the cut at 4.4 s


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def trimmed(media):
    film = media / "Harbour Lights.mov"
    stored, shown = starts_after_stored_pictures(film, seconds=26, start=4.4, keyint=120, rate=60)
    assert (stored, shown) == (1320, 1296), "the stand-in stores 24 pictures more than it presents"
    return film


def test_the_hidden_packets_are_found_by_the_files_own_mark(place):
    """What it tests: the 24 packets before the cut are named by their place in the file; a listing of another length gives no answer; a plain file hides none."""
    media, _ = place
    film = trimmed(media)
    assert pipeline.outside_presentation(str(film), 0, 1320) == list(range(HIDDEN))
    assert pipeline.outside_presentation(str(film), 0, None) == list(range(HIDDEN))
    assert pipeline.outside_presentation(str(film), 0, 1319) is None, "a count is never corrected by a listing of something else"
    assert pipeline.outside_presentation(str(media / "not there.mov"), 0, None) is None
    plain = media / "Night Train.mkv"
    with_empty_packets(plain, seconds=4, every=10 ** 6)   # nothing emptied: an ordinary file
    assert pipeline.outside_presentation(str(plain), 0, counts(plain)[0]) == []


@real
def test_a_trimmed_clip_converts_and_its_hidden_pictures_are_named(place):
    """What it tests: the conversion is verified; the row "pictures" gives the same number for output and source and names the 24; frame times are measured."""
    media, tmp = place
    job = convert(trimmed(media), tmp / "out")
    assert job["status"] == "done", job["message"]
    rows = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in rows.values()), rows
    assert rows["pictures"]["detail"] == ("1,296 in the output for the source's 1,296 (24 more are stored in the source outside what it presents: "
                                          "its edit list leaves them out, so no player shows them)")
    assert job["detail"]["pictures"] == {"source": 1296, "output": 1296, "unshown": HIDDEN}
    assert rows["frame times"]["detail"].startswith("every picture within"), "measured again: both listings now hold the same pictures"
    assert counts(job["output_path"]) == (1296, 1296)
    assert probe(str(media / "Harbour Lights.mov")).frames == 1320, "the header counts the hidden pictures too"
    assert not [w for w in job["detail"].get("warnings", []) if w["kind"] == "frame_mismatch"], \
        "the 24 hidden pictures explain the whole difference between header and decoder, so no warning is shown"


@real
def test_hidden_pictures_that_explain_only_part_of_the_difference_leave_the_warning(place, monkeypatch):
    """What it tests: a header that counts 30 pictures more than the hidden 24 explain still gets the frame count warning, and the warning names the 24."""
    media, tmp = place
    film = trimmed(media)
    read = pipeline.probe

    def overstated(path):
        info = read(path)
        if str(path) == str(film):
            info.frames += 30
        return info

    monkeypatch.setattr(pipeline, "probe", overstated)
    job = convert(film, tmp / "out")
    assert job["status"] == "done", job["message"]
    told = [w for w in job["detail"].get("warnings", []) if w["kind"] == "frame_mismatch"]
    assert told and "states 1350 frames, but it decodes to 1296 (24 of the difference are pictures the file itself leaves out of what it presents)" in told[0]["text"]
    assert told[0]["data"] == {"stated_frames": 1350, "decoded_frames": 1296, "hidden": 24}


@real
def test_pictures_missing_without_the_files_mark_still_fail(place, monkeypatch):
    """What it tests: the same clip with nothing marked (as a file that lost its opening pictures to damage) fails as before, and the original stays."""
    media, tmp = place
    film = trimmed(media)
    size = film.stat().st_size
    monkeypatch.setattr(pipeline, "outside_presentation", lambda path, v_index, expect: [])
    job = convert(film, tmp / "out")
    assert job["status"] == "failed", job["message"]
    assert "pictures (24 of the source's 1,320 pictures are not in the output (24 of them before the first picture that can be shown)" in job["message"]
    assert job["detail"]["pictures"]["leading"] == HIDDEN and "unshown" not in job["detail"]["pictures"]
    assert film.stat().st_size == size


@real
def test_only_the_marked_ones_are_excused(place, monkeypatch):
    """What it tests: with 4 of the 24 marked, the other 20 are still counted as missing and the check fails; a listing that cannot be read excuses none."""
    media, tmp = place
    film = trimmed(media)
    monkeypatch.setattr(pipeline, "outside_presentation", lambda path, v_index, expect: [0, 1, 2, 3])
    job = convert(film, tmp / "out")
    assert job["status"] == "failed", job["message"]
    assert "pictures (20 of the source's 1,316 pictures are not in the output (20 of them before the first picture that can be shown)" in job["message"]
    assert job["detail"]["pictures"]["unshown"] == 4 and job["detail"]["pictures"]["leading"] == 20


def test_a_file_that_hides_pictures_is_not_taken_by_the_video_copy(place, tmp_path):
    """What it tests: the copy of the video is refused before anything is written, with the reason in the details; a copy would show the hidden pictures."""
    media, tmp = place
    film = trimmed(media)
    db = Database()
    db.update_settings({"hardware": "cpu", "output_dir": str(tmp / "out")})
    db.add_job(str(film), root=str(media.parent), force=True)
    run = pipeline.Pipeline(db, db.claim_next(), db.settings(), threading.Event())
    assert run._convert_audio_only(probe(str(film)), [], 1.2) is False
    tried = run.detail["video_copy"]
    assert tried["used"] is False and tried["tried"] is False and tried["checks"] == []
    assert tried["why"] == "the source stores 24 pictures outside what it presents (its edit list leaves them out), and a copy would show them"
    assert not (tmp / "out").exists() or not [f for f in (tmp / "out").rglob("*") if f.is_file()], "nothing was written"
