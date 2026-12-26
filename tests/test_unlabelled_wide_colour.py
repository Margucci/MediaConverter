"""Files that are probably HDR with the label missing are left alone.

What is tested: a 10-bit 2160p file labelled BT.2020 (primaries or matrix) whose transfer curve is
not labelled is skipped with its own reason, as a conversion and as a test. The neighbouring cases
are not matched: no colour labels at all, fully labelled BT.709, 8-bit files with BT.2020 labels,
smaller pictures, and a labelled transfer of any kind. The cases mirror the three groups found in
one scanned library (1 file, 42 files and 76 files) and its eleven 8-bit files; the files here are
generated. One case reads a real generated file, so the names ffprobe uses are the ones matched.
"""
import subprocess

import pytest

from vc import config, learn, testbench
from vc.pipeline import Skip, check_supported
from vc.probe import MediaInfo, probe, unlabelled_wide_colour
from vc.tools import FFMPEG


def info(**fields) -> MediaInfo:
    base = dict(path="/media/a/film.mkv", size=10**10, duration=3600.0, container="matroska", v_index=0, codec="hevc", width=3840,
                height=2160, fps=24.0, frames=86400, bit_depth=10, video_bitrate=40_000_000)
    return MediaInfo(**{**base, **fields})


WIDE = dict(color_primaries="bt2020", color_space="bt2020nc")


def test_wide_colour_without_a_transfer_label_is_skipped_with_its_own_reason():
    settings = dict(config.DEFAULTS)
    for labels in (WIDE, dict(color_primaries="bt2020"), dict(color_space="bt2020nc"), dict(WIDE, color_transfer="unknown")):
        for test in (False, True):
            with pytest.raises(Skip, match="may be HDR that is not labelled"):
                check_supported(info(**labels), settings, test=test)
    assert learn.categorize("skipped", "10-bit 2160p video labelled BT.2020 without a transfer label: it may be HDR that is not "
                            "labelled, and HDR is not converted. Original kept") == "Possibly HDR without a label"


def test_a_cinema_wide_picture_counts_as_2160p():
    assert unlabelled_wide_colour(info(width=3840, height=1600, **WIDE))


def test_files_without_any_colour_label_stay_sdr():
    """The 42 files of this kind in one library were checked by eye and are SDR."""
    plain = info()
    assert not unlabelled_wide_colour(plain)
    check_supported(plain, dict(config.DEFAULTS))


def test_labelled_files_and_other_sizes_and_depths_are_not_matched():
    settings = dict(config.DEFAULTS)
    for other in (
        info(color_primaries="bt709", color_space="bt709", color_transfer="bt709"),          # fully labelled BT.709 (76 files)
        info(bit_depth=8, width=1920, height=1080, color_transfer="bt2020-10", **WIDE),      # 8-bit with BT.2020 labels (10 files)
        info(bit_depth=8, color_space="bt2020nc"),                                           # 8-bit 2160p, matrix label only (1 file)
        info(width=1920, height=1080, **WIDE),                                               # 10-bit, wide colour, not 2160p
        info(color_transfer="bt709", **WIDE),                                                # wide colour with a labelled SDR transfer
    ):
        assert not unlabelled_wide_colour(other)
        check_supported(other, settings)


def test_a_file_labelled_hdr_keeps_the_hdr_reason():
    with pytest.raises(Skip, match="HDR10 source; HDR is not converted"):
        check_supported(info(hdr="hdr10", color_transfer="smpte2084", **WIDE), dict(config.DEFAULTS))


def test_the_test_bench_leaves_such_a_file_out_and_reads_older_catalog_rows_again(tmp_path, monkeypatch):
    assert testbench.left_out(info(**WIDE), dict(config.DEFAULTS)) == "possibly HDR without a label"
    assert testbench.left_out(info(), dict(config.DEFAULTS)) == ""
    assert {"color_transfer", "color_primaries", "color_space"} <= set(testbench.CHECK_FIELDS)
    # A row stored by 0.7.0 has no colour fields. The next scan reads that file again although it did not change.
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    db = Database()
    folder = tmp_path / "media"
    folder.mkdir()
    film = folder / "film.mkv"
    film.write_bytes(b"x" * 64)
    stat = film.stat()
    old_facts = {name: getattr(info(), name) for name in testbench.CHECK_FIELDS if not name.startswith("color_")}
    db.catalog_put([{"path": str(film), "size": stat.st_size, "mtime": stat.st_mtime, "traits": testbench.traits(info()), "facts": old_facts}])
    read = []
    monkeypatch.setattr(testbench, "_probe_safely", lambda path: read.append(path) or info(path=path, **WIDE))
    testbench.scan(db, [str(folder)])
    assert read == [str(film)] and db.catalog([str(folder)])[0]["facts"]["color_primaries"] == "bt2020"
    read.clear()
    testbench.scan(db, [str(folder)])
    assert read == [], "a row that has the fields is not read again"


def test_a_real_file_with_these_labels_is_recognised(tmp_path):
    """What it tests: ffprobe's own spelling of the labels, on a generated 10-bit 2160p HEVC file."""
    def make(name, *labels):
        path = tmp_path / name
        done = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=24:duration=0.25",
                               "-pix_fmt", "yuv420p10le", "-c:v", "libx265", "-preset", "ultrafast",
                               "-x265-params", ":".join(["log-level=error", *labels]), str(path)], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return probe(str(path))
    # The labels go in through the encoder's own options: given as ffmpeg options on a generated picture, which has
    # no labels of its own, one ffmpeg build writes primaries and transfer and another does not. What is tested is
    # how ffprobe spells them.
    wide = make("wide.mkv", "colorprim=bt2020", "colormatrix=bt2020nc")
    assert (wide.bit_depth, wide.hdr, wide.color_primaries, wide.color_transfer in ("", "unknown")) == (10, "sdr", "bt2020", True)
    assert unlabelled_wide_colour(wide)
    assert not unlabelled_wide_colour(make("plain.mkv"))
    assert not unlabelled_wide_colour(make("sdr.mkv", "colorprim=bt709", "colormatrix=bt709", "transfer=bt709"))
