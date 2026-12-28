"""When samples give fewer pictures than they have packets, the job records which samples and where in the file.

What is tested: a file that lost pictures in its samples only said so as a total ("275 pictures were
encoded and 275 scored where 279 were expected"), so nobody could tell where in the file to look. The
recount of the samples notes each sample that stays more than two pictures short with its place, the
pictures its packets count and the pictures scored; the job keeps the list in its details and writes one
line to the log. (Since 0.15.0 the note comes from the recount, and the job no longer falls back to the
per-sample method for it.)
"""
import logging

import pytest

from tests.standins import convert, with_empty_packets
from vc import config, hardware

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@real
def test_short_samples_are_listed_with_their_place(tmp_path, monkeypatch, caplog):
    """What it tests: the job's details list the short samples in file order, each short by what its packets lack, and the log names them."""
    media = tmp_path / "media" / "Clips"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    film = media / "Harbour Lights.mkv"
    with_empty_packets(film, every=12)   # dense enough that the samples hold some
    logging.getLogger("mediaconverter").propagate = True
    try:
        with caplog.at_level(logging.WARNING, logger="mediaconverter"):
            job = convert(film, tmp_path / "out")
    finally:
        logging.getLogger("mediaconverter").propagate = False
    short = job["detail"]["samples_short"]
    assert short and short == sorted(short, key=lambda e: e["at"])
    assert all(0 < e["scored"] < e["packets"] and 0 < e["at"] < 24 for e in short), short
    assert "sampling_fallback" not in job["detail"], "since 0.15.0 the samples are counted again and the quick method goes on"
    assert any("gave fewer pictures than they have packets" in r.getMessage() and " of " in r.getMessage() for r in caplog.records)
