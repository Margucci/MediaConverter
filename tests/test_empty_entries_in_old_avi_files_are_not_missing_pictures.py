"""Entries of an old MPEG-4 .avi that hold no picture are not counted as pictures the output lacks.

What is tested: MPEG-4 Part 2 video (DivX, Xvid) may store an entry that only says "not coded: show the
last picture again". It is a packet with a time and no picture, so the decoder gives none for it. The check
"pictures" held the output against the source's packets and failed such a file for every empty entry, and
the Thorough health check called them packets that "gave no picture". The pictures such a stream really
holds are now counted from its own picture headers. The check must not loosen: a picture the stream says
it holds and the decoder cannot give still fails, and a file whose headers cannot be read for certain is
checked as before. Not tested: a real "packed" file from an old encoder, which ffmpeg cannot write; the
pair is tested on two packets joined by hand. Every figure is made up. What each test checks is stated in
its first line.
"""
import re

import pytest

from tests.standins import convert, counts, not_coded_avi
from vc import config, hardware, health, mpeg4
from vc.probe import probe

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
VOP = b"\x00\x00\x01\xb6"


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def packets_of(path):
    """The stand-in's entries as bytes, each from its picture header to the next."""
    data = open(path, "rb").read()
    starts = [m.start() for m in re.finditer(VOP, data)]
    return [data[a:b] for a, b in zip(starts, starts[1:])]


def test_the_stand_in_has_entries_the_decoder_gives_no_picture_for(place):
    """What it tests: the made-up file has 24 entries that say "not coded", and it decodes to exactly that many pictures fewer than it has packets."""
    film = place[0] / "Night Train.avi"
    assert not_coded_avi(film) == 24
    stored, decoded = counts(film)
    assert (stored, decoded) == (600, 576)


def test_the_pictures_are_counted_from_the_stream(place):
    """What it tests: the count from the picture headers is 576 pictures in 600 packets with 24 empty, per packet in stored order."""
    film = place[0] / "Night Train.avi"
    not_coded_avi(film)
    info = probe(str(film))
    assert info.codec == "mpeg4"
    assert mpeg4.pictures(str(film), info.v_index) == {"packets": 600, "pictures": 576, "empty": 24}


def test_a_single_entry_is_read_by_its_header(place):
    """What it tests: an ordinary entry counts 1, a "not coded" one 0, two pictures packed into one packet 2; a cut-off header or a packet with no picture header gives no answer."""
    film = place[0] / "Night Train.avi"
    not_coded_avi(film)
    entries = packets_of(film)
    ordinary, empty = entries[4], entries[5]
    assert mpeg4.coded_in(ordinary, 15) == 1 and mpeg4.coded_in(empty, 15) == 0
    assert mpeg4.coded_in(ordinary + entries[6], 15) == 2, "a packed pair"
    assert mpeg4.coded_in(ordinary + empty, 15) == 1
    assert mpeg4.coded_in(ordinary[:6], 15) is None, "the header is cut off"
    assert mpeg4.coded_in(ordinary[4:], 15) is None and mpeg4.coded_in(b"", 15) is None, "no picture header: not called empty"


def test_a_stream_that_cannot_be_read_for_certain_gives_no_count(place):
    """What it tests: when the packet sizes are not this file's, or a packet has no picture header, the answer is None and the caller keeps its old measure."""
    film = place[0] / "Night Train.avi"
    not_coded_avi(film)
    info = probe(str(film))
    assert mpeg4.coded_pictures(str(film), info.v_index, []) is None
    assert mpeg4.coded_pictures(str(film), info.v_index, [100] * 600) is None
    assert mpeg4.coded_pictures(str(film), info.v_index, [10 ** 9]) is None


def test_the_thorough_health_check_explains_them(place):
    """What it tests: the Thorough check finds the file healthy and notes the 24 entries as normal for this kind of file, not as packets that gave no picture."""
    film = place[0] / "Night Train.avi"
    not_coded_avi(film)
    report = health.check(probe(str(film)), "thorough")
    notes = " | ".join(n["message"] for n in report["notes"])
    assert report["verdict"] == "healthy", report["summary"]
    assert "24 of the file's 600 video entries hold no picture of their own" in notes and "gave no picture when decoded" not in notes
    assert "pictures" not in report


LOST = [300, 311, 322, 333]   # four ordinary entries whose picture the decoder cannot give


def test_the_thorough_health_check_still_counts_lost_pictures(place):
    """What it tests: with four real pictures lost besides, the check reports "4 of the file's 576 pictures gave no picture when decoded": the empty entries excuse nothing else."""
    film = place[0] / "Night Train.avi"
    not_coded_avi(film, lose=LOST)
    assert counts(film) == (600, 572)
    info = probe(str(film))
    assert mpeg4.pictures(str(film), info.v_index) == {"packets": 600, "pictures": 576, "empty": 24}, "the stream says it holds them"
    report = health.check(info, "thorough")
    notes = " | ".join(n["message"] for n in report["notes"])
    assert "4 of the file's 576 pictures gave no picture when decoded" in notes, notes
    assert report["pictures"] == {"packets": 576, "decoded": 572}


@real
def test_a_conversion_of_such_a_file_passes_with_every_picture(place):
    """What it tests: the whole conversion is verified; the check "pictures" passes on 576 pictures and says 24 more entries hold none."""
    media, tmp = place
    film = media / "Night Train.avi"
    not_coded_avi(film)
    job = convert(film, tmp / "out", min_savings_pct=0)
    assert job["status"] == "done", job["message"]
    rows = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in rows.values()), rows
    assert "24 more entries of the source hold no picture" in rows["pictures"]["detail"]
    assert job["detail"]["pictures"]["source"] == 576 and job["detail"]["pictures"]["empty"] == 24
    assert counts(job["output_path"])[1] == 576
    assert "sampling_fallback" not in job["detail"]


@real
def test_the_same_file_with_real_pictures_lost_still_fails(place):
    """What it tests: with four real pictures lost the job does not pass: it names 4 of the source's 576 pictures as not in the output, and no output is kept."""
    media, tmp = place
    film = media / "Night Train.avi"
    not_coded_avi(film, lose=LOST)
    job = convert(film, tmp / "out", min_savings_pct=0)
    assert job["status"] == "failed", job["message"]
    assert "pictures (4 of the source's 576 pictures are not in the output" in job["message"], job["message"]
    assert job["detail"]["pictures"]["source"] == 576 and job["detail"]["pictures"]["missing"] == 4
    assert not list((tmp / "out").rglob("*.mkv")) if (tmp / "out").exists() else True
