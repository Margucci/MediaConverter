"""Test bench: the largest file and the highest-bitrate file of each resolution are always in the set,
and the comparison option reaches the queued tests.

What each test checks is stated in its first line.
"""
from vc import testbench
from vc.db import Database


def row(path, size, bitrate, resolution, codec="H.264"):
    found = {"codec": codec, "resolution": resolution, "range": "SDR", "bitrate": "medium bitrate", "container": "MKV", "origin": "original",
             "audio": "lossy audio", "audio_format": "AC-3", "channels": "5.1", "bit_depth": "8-bit", "frame_rate": "24 or 25 fps",
             "subtitles": "none", "duration": "15 to 70 min", "hint": "no hint"}
    width, height = {"2160p": (3840, 2160), "1080p": (1920, 1080), "720p": (1280, 720)}[resolution]
    facts = {"duration": 2400.0, "codec": "h264", "width": width, "height": height, "bit_depth": 8, "fps": 24.0, "interlaced": False,
             "video_bitrate": bitrate, "hdr": "sdr", "dv_profile": 0, "dv_compat": 0, "dv_el": False, "hdr10plus": False, "extra_video": 0,
             "video_encoder": "", "converted_by": ""}
    return {"path": path, "size": size, "mtime": 1.0, "traits": found, "facts": facts}


def library():
    rows = [row(f"/media/a/{n:03d}.mkv", 2_000_000_000 + n, 8_000_000, "1080p") for n in range(40)]
    rows += [row("/media/a/big-1080.mkv", 30_000_000_000, 9_000_000, "1080p"), row("/media/a/dense-1080.mkv", 3_000_000_000, 40_000_000, "1080p"),
             row("/media/a/both-2160.mkv", 80_000_000_000, 90_000_000, "2160p"), row("/media/a/small-2160.mkv", 9_000_000_000, 20_000_000, "2160p")]
    return rows


def test_the_largest_and_the_highest_bitrate_file_of_each_resolution_are_found():
    """What it tests: one file per resolution for each of the two measures, and a file that is both is listed once with both reasons."""
    found = {item["path"]: item["extreme"] for item in testbench.extremes(library())}
    assert found == {"/media/a/big-1080.mkv": "largest 1080p file", "/media/a/dense-1080.mkv": "highest-bitrate 1080p file",
                     "/media/a/both-2160.mkv": "highest-bitrate 2160p file and largest 2160p file"}


def test_they_join_every_test_set_whatever_its_size(tmp_path, monkeypatch):
    """What it tests: a set of 5 holds the 3 extremes and 2 others; a set of 2 still holds all 3; they run last and on samples."""
    from vc import config
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    db = Database()
    db.catalog_put(library())
    plan = testbench.plan(db, ["/media/a"], 5, full_share=40, seed=7)
    paths = [item["path"] for item in plan["selection"]]
    assert plan["picked"] == 5 and plan["extremes"] == 3 and len(set(paths)) == 5
    assert set(paths[-3:]) == {"/media/a/big-1080.mkv", "/media/a/dense-1080.mkv", "/media/a/both-2160.mkv"}
    assert [item["depth"] for item in plan["selection"]] == ["full", "full", "samples", "samples", "samples"], "full depth goes to the spread, not the biggest files"
    small = testbench.plan(db, ["/media/a"], 2, seed=7)
    assert small["picked"] == 3 and all(item.get("extreme") for item in small["selection"])
    assert testbench.public(plan)["extremes"] == 3 and "selection" not in testbench.public(plan)


def test_the_comparison_option_is_off_unless_asked_for(client):
    """What it tests: the request's compare switch becomes a job option, and is absent by default."""
    from vc import api
    plain = api._test_request(api.TestSelect())
    asked = api._test_request(api.TestSelect(compare=True))
    assert "test_compare" not in plain[3] and asked[3]["test_compare"] is True
