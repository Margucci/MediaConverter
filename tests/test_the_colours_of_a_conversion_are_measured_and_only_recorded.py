"""The colours of a converted file are measured against the original's, and only recorded.

What is tested: the quality score (VMAF) reads brightness only. A file whose colours came out wrong,
with the brightness right, scores like a right one and would replace its original. The whole-file
check now also measures how close the two colour planes are to the source's (libvmaf's PSNR feature,
in the same run) and keeps the figures in the job's details (`detail.colour`). By the owner's pick
nothing is decided by them yet: no check is added, no file is kept or failed, and the VMAF values are
the same numbers as without the measurement. A limit can be set once results from real files exist.

The stand-ins are made by ffmpeg alone: one clip, encoded once as it is and once with its hue turned
and its colours weakened. Every name is made up. What each test checks is stated in its first line.
"""
import subprocess

import pytest

from tests.standins import convert, plain_video
from vc import config, hardware, quality
from vc.probe import probe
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


def encoded(src, out, filters=None):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), *(["-vf", filters] if filters else []), "-c:v", "libx265", "-preset", "fast", "-crf", "22",
                    "-pix_fmt", "yuv420p10le", str(out)], check=True)
    return str(out)


@real
def test_a_wrong_tint_does_not_move_the_quality_score_and_shows_in_the_colour_figures(place):
    """What it tests: an encode with turned hue and weak colours scores within a point of the right encode on VMAF, while its colour figures lie far below the right encode's."""
    media, tmp = place
    src = plain_video(media / "Harbour Lights.mp4", size="640x360", seconds=6, matrix="bt709", crf=14)
    info = probe(src)
    got = {}
    for name, filters in (("right", None), ("tinted", "hue=h=25:s=0.6")):
        colour: dict = {}
        frames = quality.vmaf_frames(encoded(src, tmp / f"{name}.mkv", filters), src, info, str(tmp), colour=colour)
        got[name] = (quality.pool(frames).mean, colour)
    assert abs(got["right"][0] - got["tinted"][0]) < 1.0, "the quality score does not see the tint"
    right, tinted = got["right"][1], got["tinted"][1]
    assert set(right) == {"blue_db", "red_db", "low_db", "frames", "brightness_db"} and right["frames"] > 100
    assert min(right["blue_db"], right["red_db"], right["low_db"]) > 35
    assert max(tinted["blue_db"], tinted["red_db"]) < right["low_db"] - 10, "the colour planes are far off"
    assert abs(tinted["brightness_db"] - right["brightness_db"]) < 3, "the brightness is as close as before"


@real
@pytest.mark.parametrize("spacing", [1, 3, 6])
def test_the_quality_scores_are_the_same_numbers_with_and_without_the_colour_measurement(place, spacing):
    """What it tests: at every spacing of scored frames the VMAF values of a run that also measures colour equal, number for number, those of a run that does not; without the request no colour figure is asked for."""
    media, tmp = place
    src = plain_video(media / "Night Train.mp4", size="640x360", seconds=8, matrix="bt709", crf=14)
    info = probe(src)
    out = encoded(src, tmp / "out.mkv")
    plain = quality.vmaf_frames(out, src, info, str(tmp), subsample=spacing)
    colour: dict = {}
    measured = quality.vmaf_frames(out, src, info, str(tmp), subsample=spacing, colour=colour)
    assert plain == measured and len(plain) > 10
    assert colour["frames"] == len(measured), "the colour figures are of the frames that were scored"


def test_the_figures_are_means_and_the_lowest_hundredth_of_the_worse_plane():
    """What it tests: the figures from a made-up result: the mean of each plane, the mean of the lowest hundredth of the frames by their worse colour plane, and nothing when the run wrote no colour values."""
    frames = [{"metrics": {"vmaf": 95.0, "psnr_y": 40.0, "psnr_cb": 44.0, "psnr_cr": 46.0}} for _ in range(198)]
    frames += [{"metrics": {"vmaf": 95.0, "psnr_y": 40.0, "psnr_cb": 20.0, "psnr_cr": 46.0}}, {"metrics": {"vmaf": 95.0, "psnr_y": 40.0, "psnr_cb": 44.0, "psnr_cr": 10.0}}]
    frames += [{"metrics": {"vmaf": 95.0}}, {"metrics": {}}]   # frames libvmaf did not score for colour are left out
    got = quality.colour_figures(frames)
    assert got == {"blue_db": 43.88, "red_db": 45.82, "low_db": 15.0, "frames": 200, "brightness_db": 40.0}
    assert quality.colour_figures([{"metrics": {"vmaf": 95.0}}]) == {} and quality.colour_figures([]) == {}


@real
def test_a_whole_conversion_records_the_colour_and_decides_nothing_by_it(place):
    """What it tests: a conversion from start to end keeps the colour figures in its details beside the same checks as before: no check is named for colour, and the job converts."""
    media, tmp = place
    src = plain_video(media / "Night Train long.mp4", size="320x180", seconds=24, matrix="smpte170m", crf=10)
    job = convert(src, tmp / "out")
    assert job["status"] == "done", job["message"]
    colour = job["detail"]["colour"]
    assert colour["frames"] > 100 and colour["blue_db"] > 30 and colour["red_db"] > 30 and colour["attempt"] == 1
    assert not any("colour" in c["name"].lower() or "color" in c["name"].lower() for c in job["detail"]["checks"])


def test_nothing_in_the_program_reads_the_colour_figures_to_decide():
    """What it tests: the program's source. The figures are written in one place and read nowhere in the application's Python code, so no outcome can depend on them."""
    import glob
    import os
    import re

    from vc import pipeline
    wrote, read = 0, []
    for path in glob.glob(os.path.join(os.path.dirname(pipeline.__file__), "*.py")):
        source = open(path, encoding="utf-8").read()
        wrote += len(re.findall(r'detail\["colour"\]\s*=', source))
        read += [os.path.basename(path) for _ in re.findall(r'(?:detail|d)(?:\.get\("colour"|\["colour"\](?!\s*=))', source)]
    assert wrote == 1 and read == []
