"""A source whose pictures cannot all be decoded no longer passes verification with those pictures missing.

What is tested: the frame count check holds the output against the pictures DECODED from the source, and the
frame times check said "not measured" (a pass) when the two packet listings differed in length. A source in
which some packets give no picture therefore lost the same pictures on both sides and was "Verified"; in
replace mode with no backup folder its original was then deleted. Reproduced on 0.13.2 with the file built
here: 9 of 576 pictures gone, "Verified, 19% smaller", health "no faults found", decoder silent.

The new check "pictures" holds the output's pictures against the source's video PACKETS and names the
missing ones by their times. What each test checks is stated in its first line.
"""
import os
import types

import pytest

from tests.standins import convert, counts, with_empty_packets
from vc import config, hardware, health, pipeline
from vc.probe import probe

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
GRID = [n / 24 for n in range(240)]


# pairing the two listings -------------------------------------------------------------------------
def test_missing_pictures_are_counted_and_placed():
    """What it tests: three pictures absent from the output are found by their times, with the first and last place in the file."""
    output = [t for n, t in enumerate(GRID) if n not in (50, 51, 200)]
    found = pipeline.missing_pictures(output, GRID)
    assert (found["source"], found["output"], found["missing"], found["leading"]) == (240, 237, 3, 0)
    assert found["first_at"] == pytest.approx(50 / 24, abs=0.001) and found["last_at"] == pytest.approx(200 / 24, abs=0.001)
    assert found["at"] == [pytest.approx(n / 24, abs=0.001) for n in (50, 51, 200)]
    assert pipeline._missing_where(found) == ", between 0:00:02 and 0:00:08"


def test_pictures_before_the_first_shown_one_are_leading():
    """What it tests: pictures missing ahead of the output's first picture are counted as leading, not as missing inside the file."""
    found = pipeline.missing_pictures(GRID[3:], GRID)
    assert found["missing"] == 3 and found["leading"] == 3 and "first_at" not in found
    assert pipeline._missing_where(found) == ""


def test_a_listing_on_another_clock_is_paired_by_its_ends():
    """What it tests: an output listing that starts at zero while the source starts at 5 s still pairs, and only the absent picture is missing."""
    source = [5.0 + t for t in GRID]
    found = pipeline.missing_pictures([t for n, t in enumerate(GRID) if n != 100], source)
    assert found["missing"] == 1 and found["at"] == [pytest.approx(100 / 24, abs=0.001)]


def test_a_complete_output_misses_nothing_and_no_listing_gives_none():
    """What it tests: equal listings give zero missing pictures; without one of the listings there is no answer at all."""
    assert pipeline.missing_pictures(list(GRID), GRID)["missing"] == 0
    assert pipeline.missing_pictures(None, GRID) is None and pipeline.missing_pictures(GRID, []) is None


# what storage explains ----------------------------------------------------------------------------
def info(**facts):
    return types.SimpleNamespace(**{"interlaced": False, "codec": "hevc", "duration": 100.0, "fps": 24.0, **facts})


def test_two_packets_a_picture_is_storage_not_loss():
    """What it tests: field-coded video (two packets for a picture) is not short; the same file with a tenth of its pictures gone is."""
    assert health.pictures_short(4800, 2400, info(interlaced=True)) == 0
    assert health.pictures_short(4800, 2160, info(interlaced=True)) == 2640


def test_one_packet_a_picture_is_held_to_the_packets():
    """What it tests: 30 of 900 packets without a picture count as 30 short, two or fewer as none, and a codec with hidden pictures is held to its length."""
    assert health.pictures_short(900, 870, info(duration=37.5)) == 30
    assert health.pictures_short(2400, 2398, info()) == 0
    assert health.pictures_short(2600, 2400, info(codec="vp8")) == 0 and health.pictures_short(2600, 2100, info(codec="vp8")) == 500


# the file itself ----------------------------------------------------------------------------------
@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


@real
def test_the_stand_in_loses_pictures_without_a_word(place):
    """What it tests: the built file stores 576 packets, decodes to 567 pictures, and both health checks call it healthy; the thorough one counts the nine."""
    media, _ = place
    film = media / "Harbour Lights.mkv"
    emptied = with_empty_packets(film)
    assert len(emptied) == 9 and counts(film) == (576, 567)
    facts = probe(str(film))
    assert health.check(facts, "quick")["verdict"] == "healthy"
    thorough = health.check(facts, "thorough")
    assert thorough["verdict"] == "healthy" and thorough["pictures"] == {"packets": 576, "decoded": 567}
    assert any("9 of the file's 576 video packets gave no picture" in note["message"] for note in thorough["notes"])


@real
def test_such_a_file_fails_verification_and_keeps_its_original(place):
    """What it tests: the conversion fails on the check "pictures", which names 9 of 576 and where they are; no output is left and the original is untouched."""
    media, tmp = place
    film = media / "Harbour Lights.mkv"
    emptied = with_empty_packets(film)
    size = film.stat().st_size
    job = convert(film, tmp / "out")
    assert job["status"] == "failed", job["message"]
    assert "pictures (9 of the source's 576 pictures are not in the output, between 0:00:02 and 0:00:21" in job["message"]
    found = job["detail"]["pictures"]
    assert (found["source"], found["output"], found["missing"], found["leading"]) == (576, 567, 9, 0)
    assert [round(t * 1000) for t in found["at"]] == pytest.approx([ms - min(emptied) + round(found["first_at"] * 1000) for ms in sorted(emptied)], abs=2)
    check = {c["name"]: c for c in job["detail"]["checks"]}
    assert not check["pictures"]["ok"] and "quality" not in check, "the long quality check is not spent on such an output"
    assert film.stat().st_size == size and not [f for _, _, files in os.walk(tmp / "out") for f in files]


@real
def test_the_owners_setting_for_damaged_sources_still_converts_it(place):
    """What it tests: with "Damaged sources: convert anyway" the file is converted, and the check says which pictures are not in it."""
    media, tmp = place
    film = media / "Harbour Lights.mkv"
    with_empty_packets(film)
    job = convert(film, tmp / "out", damaged_sources="convert")
    assert job["status"] == "done", job["message"]
    row = next(c for c in job["detail"]["checks"] if c["name"] == "pictures")
    assert row["ok"] and "9 of the source's 576 pictures are not in the output" in row["detail"] and "on your setting for damaged sources" in row["detail"]


@real
def test_a_sound_file_gets_the_row_and_passes(place):
    """What it tests: a file that decodes in full passes with a "pictures" row that gives the same number for output and source."""
    media, tmp = place
    film = media / "Night Train.mkv"
    with_empty_packets(film, every=10 ** 6)   # nothing emptied
    job = convert(film, tmp / "out")
    assert job["status"] == "done", job["message"]
    row = next(c for c in job["detail"]["checks"] if c["name"] == "pictures")
    assert row["ok"] and row["detail"] == "576 in the output for the source's 576" and "pictures" not in job["detail"]
