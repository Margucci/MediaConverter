"""A portrait picture is treated as the same picture lying on its side, at every size.

What is tested: every rule that goes by picture size gives 1080x1920 what it gives 1920x1080, and so on
for every size class, while a landscape picture gets exactly what it got before.
  * the size class (`learn.resolution`), held against the earlier formula for every landscape size;
  * the quality model: the 4K model only for the 2160p class, named in one place of vc/quality.py and
    read by both scoring commands;
  * the rule that leaves a probably-HDR file alone, which goes by the 2160p class;
  * the player's colour matrix for a file without a label;
  * the Test bench and Statistics traits;
  * the learned starting point: a result scored with the other model than the one its picture gets now
    (a portrait file finished before this rule) no longer counts, a result recorded since does;
  * the size classes stored by an earlier scan are brought up to date once, at the start.
All sizes and figures here are made up.
"""
import json
import re
from pathlib import Path

import pytest

from vc import compare, config, learn, quality, testbench
from vc.db import Database
from vc.probe import MediaInfo, unlabelled_wide_colour

VC = Path(__file__).resolve().parent.parent / "vc"

# (width, height) of a landscape picture and the class it has always had
LANDSCAPE = [((3840, 2160), "2160p"), ((3840, 1600), "2160p"), ((3200, 1340), "2160p"), ((2560, 1440), "1080p"), ((1920, 1080), "1080p"),
             ((1920, 800), "1080p"), ((1280, 720), "720p"), ((960, 540), "SD"), ((854, 480), "SD"), ((720, 576), "SD"), ((1080, 1080), "1080p")]


def info(width, height, **fields) -> MediaInfo:
    base = dict(path="/media/a/clip.mp4", size=10**9, duration=600.0, container="mov", v_index=0, codec="h264", width=width, height=height,
                fps=30.0, frames=18000, bit_depth=8, video_bitrate=12_000_000)
    return MediaInfo(**{**base, **fields})


def earlier_class(width: int, height: int) -> str:
    """The size class as it was worked out before this rule, kept here to hold landscape pictures to it."""
    tall = max(height, round(width * 9 / 16))
    return "2160p" if tall >= 1800 else "1080p" if tall >= 900 else "720p" if tall >= 650 else "SD"


@pytest.mark.parametrize("size,name", LANDSCAPE)
def test_a_portrait_picture_has_the_class_of_the_same_picture_on_its_side(size, name):
    width, height = size
    assert learn.resolution(width, height) == name
    assert learn.resolution(height, width) == name, "turned on its side it is the same picture"


def test_every_landscape_picture_keeps_the_class_it_had():
    for width in range(160, 8200, 16):
        for height in range(90, width + 1, 10):
            assert learn.resolution(width, height) == earlier_class(width, height), (width, height)


def test_the_sizes_phones_record_in_portrait():
    assert learn.resolution(1080, 1920) == "1080p"
    assert learn.resolution(1080, 2160) == "1080p"
    assert learn.resolution(1440, 2560) == "1080p", "as 2560x1440 is"
    assert learn.resolution(720, 1280) == "720p"
    assert learn.resolution(480, 854) == "SD"
    assert learn.resolution(2160, 3840) == "2160p"


@pytest.mark.parametrize("size,name", LANDSCAPE)
def test_the_4k_model_scores_the_2160p_class_and_nothing_else(size, name):
    width, height = size
    expected = ":model=version=vmaf_4k_v0.6.1" if name == "2160p" else ""
    assert quality.model_arg(info(width, height)) == expected
    assert quality.model_arg(info(height, width)) == expected, "the portrait picture is scored with the same model"
    earlier = ":model=version=vmaf_4k_v0.6.1" if height >= 1800 or width >= 3200 else ""
    assert quality.model_arg(info(width, height)) == earlier, "a landscape picture is scored as it was"


def test_a_portrait_1080p_clip_is_not_scored_with_the_4k_model():
    assert quality.model_arg(info(1080, 1920)) == ""
    assert quality.model_arg(info(864, 1920)) == ""
    assert quality.model_arg(info(2160, 3840)) != ""


def test_the_model_is_chosen_in_one_place_and_both_scoring_commands_read_it():
    source = (VC / "quality.py").read_text()
    assert source.count("vmaf_4k_v0.6.1") == 1, "the model is named once, in model_arg"
    assert source.count("model = model_arg(info)") == 2, "whole-file scoring and the combined sample trial"
    for name in ("pipeline.py", "compare.py", "health.py", "hardware.py"):
        assert "vmaf_4k" not in (VC / name).read_text(), f"{name} must not choose a model of its own"
    # no rule in the package compares a bare height or width with a size limit any more
    limit = re.compile(r"\.(height|width)\s*(>=|>|<=|<)\s*(\d{3,})")
    found = [(path.name, line.strip()) for path in sorted(VC.glob("*.py")) for line in path.read_text().splitlines()
             if limit.search(line) and "width * info.height" not in line]   # a count of pixels is the same either way up
    assert found == [], "a size rule goes through learn.resolution, or counts the shorter side"


def test_a_probably_hdr_file_is_judged_by_its_class_whichever_way_up():
    wide = dict(bit_depth=10, color_primaries="bt2020", color_space="bt2020nc")
    assert unlabelled_wide_colour(info(3840, 2160, **wide)) and unlabelled_wide_colour(info(2160, 3840, **wide))
    assert not unlabelled_wide_colour(info(1920, 1080, **wide))
    assert not unlabelled_wide_colour(info(1080, 1920, **wide)), "a portrait 1080p clip is no 2160p file"


def test_the_player_reads_an_unlabelled_portrait_clip_as_it_reads_the_landscape_one():
    for width, height in ((1280, 720), (1920, 1080), (3840, 2160), (1280, 544), (854, 480), (960, 540), (720, 576)):
        earlier = "bt709" if height >= 720 else "bt601"
        assert compare.matrix_for(info(width, height)) == earlier, "a landscape picture is read as it was"
        assert compare.matrix_for(info(height, width)) == earlier, "and the portrait one the same way"
    assert compare.matrix_for(info(480, 854)) == "bt601" and compare.matrix_for(info(720, 1280)) == "bt709"
    assert compare.matrix_for(info(480, 854, color_space="bt709")) == "bt709", "a label still decides"
    assert compare.matrix_for(info(0, 1080)) == "bt709", "a width that is not known leaves the height to decide"


def test_the_traits_of_a_portrait_clip_name_its_real_class():
    assert testbench.traits(info(1080, 1920))["resolution"] == "1080p"
    assert testbench.traits(info(720, 1280))["resolution"] == "720p"
    assert testbench.traits(info(2160, 3840))["resolution"] == "2160p"


def finished(n, q, width, height, bitrate):
    return {"id": n, "kind": "convert", "status": "done", "message": "Verified, 50% smaller", "root": "/media/Clips", "finished": 1_800_000_000 + n,
            "source_size": 400_000_000, "output_size": 200_000_000,
            "detail": {"source": {"codec": "h264", "width": width, "height": height, "hdr": "sdr", "fps": 30.0, "duration": 600.0, "video_bitrate": bitrate},
                       "content": "live_action", "search": [{"trials": [1, 2, 3]}],
                       "prediction": {"encoder": "hevc_nvenc", "config": "no B-frames", "q": q, "sample_vmaf": 97.0, "sample_p1": 93.5},
                       "attempts": [{"vmaf": {"mean": 96.8, "p1": 92.4}}],
                       "result": {"encoder": "hevc_nvenc", "config": "no B-frames", "q": q, "vmaf_mean": 96.8, "vmaf_p1": 92.4},
                       "timing": {"search_seconds": 60, "encode_seconds": 30, "verify_seconds": 20, "encode_fps": 200.0}}}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    return Database()


def test_results_scored_with_the_other_model_do_not_set_a_starting_point(db):
    settings = db.settings()
    portrait, landscape = info(1080, 1920), info(1920, 1080)
    for n, q in enumerate([34, 35, 35]):
        learn.record(db, finished(n, q, 1080, 1920, 12_000_000), settings)
    # As an earlier version left them: nothing says which model scored them, and by the rule of their time it was the 4K one.
    db._exec("UPDATE outcomes SET scored_4k=NULL")
    assert [learn.scored_as_now(r) for r in db.outcomes()] == [False, False, False]
    assert learn.predict(db, portrait, "live_action", "hevc_nvenc", settings) is None, "levels found on the 4K model are no guide now"
    assert learn.predict(db, landscape, "live_action", "hevc_nvenc", settings) is None, "nor for the landscape files of that class"
    assert learn.learned(db)["groups"] == [], "and the table of what was learned does not show them"
    assert learn.statistics(db)["totals"]["converted"] == 3, "they still count in Statistics"

    # Results recorded since say which model scored them, and count for portrait and landscape files of the class alike.
    for n, q in enumerate([24, 25, 25]):
        learn.record(db, finished(10 + n, q, 1080, 1920, 12_000_000), settings)
    assert [r["scored_4k"] for r in db.outcomes()][3:] == [0, 0, 0]
    assert learn.predict(db, portrait, "live_action", "hevc_nvenc", settings)["q"] == 25
    assert learn.predict(db, landscape, "live_action", "hevc_nvenc", settings)["q"] == 25


def test_earlier_results_of_landscape_files_and_of_4k_portrait_files_still_count(db):
    settings = db.settings()
    for n, q in enumerate([22, 23, 23]):
        learn.record(db, finished(n, q, 1920, 1080, 12_000_000), settings)
    for n, q in enumerate([27, 28, 28]):
        learn.record(db, finished(10 + n, q, 2160, 3840, 48_000_000), settings)
    db._exec("UPDATE outcomes SET scored_4k=NULL")
    assert all(learn.scored_as_now(r) for r in db.outcomes()), "the model of their time is the model of today"
    assert learn.predict(db, info(1920, 1080), "live_action", "hevc_nvenc", settings)["q"] == 23
    assert learn.predict(db, info(2160, 3840, video_bitrate=48_000_000), "live_action", "hevc_nvenc", settings)["q"] == 28
    assert learn.predict(db, info(3840, 2160, video_bitrate=48_000_000), "live_action", "hevc_nvenc", settings)["q"] == 28


def test_a_database_of_an_earlier_version_gains_the_column(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    first = Database()
    learn.record(first, finished(1, 30, 1080, 1920, 12_000_000), first.settings())
    with first._lock:
        first._conn.execute("ALTER TABLE outcomes DROP COLUMN scored_4k")   # the table as 0.17.0 left it
        first._conn.close()
    again = Database()
    row = again.outcomes()[0]
    assert row["scored_4k"] is None and not learn.scored_as_now(row)


def scanned(path, width, height, filed):
    return {"path": path, "size": 1000, "mtime": 1.0, "traits": {"codec": "H.264", "container": "MP4", "resolution": filed, "range": "SDR"},
            "facts": {"duration": 60.0, "codec": "h264", "width": width, "height": height, "bit_depth": 8, "fps": 30.0}}


def test_size_classes_stored_by_an_earlier_scan_are_brought_up_to_date_once(db):
    db.catalog_put([scanned("/media/Clips/Harbour Lights.mp4", 1080, 1920, "2160p"), scanned("/media/Clips/Night Train.mp4", 720, 1280, "1080p"),
                    scanned("/media/Films/Episode 01.mkv", 1920, 1080, "1080p"), scanned("/media/Films/Episode 02.mkv", 3840, 2160, "2160p"),
                    {"path": "/media/Films/broken.mkv", "size": 7, "mtime": 1.0, "traits": {}, "facts": {}}])
    assert db.refile_catalog(learn.resolution) == 2, "the two portrait clips"
    filed = {r["path"].rsplit("/", 1)[1]: r["traits"].get("resolution") for r in db.catalog(["/media"])}
    assert filed == {"Harbour Lights.mp4": "1080p", "Night Train.mp4": "720p", "Episode 01.mkv": "1080p", "Episode 02.mkv": "2160p", "broken.mkv": None}
    kept = json.dumps(db.catalog(["/media/Clips"])[0]["traits"], sort_keys=True)
    assert '"codec": "H.264"' in kept and '"range": "SDR"' in kept, "the other traits stay as they were"
    # Once: a class a later scan stores is not gone over again at every start.
    db.catalog_put([scanned("/media/Clips/Harbour Lights.mp4", 1080, 1920, "2160p")])
    assert db.refile_catalog(learn.resolution) == 0


def test_the_start_runs_the_pass():
    source = (VC / "worker.py").read_text()
    assert "self.db.refile_catalog(learn.resolution)" in source
