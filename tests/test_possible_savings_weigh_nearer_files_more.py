"""A waiting file's possible savings go by the earlier files nearest to it, and most by those of its own folder.

What is tested: up to 0.18.1 the figure was the mean of what earlier files of the same kind saved (codec,
size class, range, bitrate step). Held against the owner's finished files it came out too high over all
files, and far too high for sources that are HEVC already. The owner agreed to a closer figure: every
earlier file of the same source codec and range counts, weighed by how near it is in bits per pixel,
picture size and frame rate, and many times more when it lies in the waiting file's own folder; the mean
of the kind counts as one more file (vc/learn.py: `saving_model`, `expected_share`).
  * an earlier file one width away in bits per pixel, in picture or in frame rate weighs 0.61 of one at
    the same place;
  * an earlier file of the same folder weighs thirty times more;
  * other source codecs and the other range do not count, nor does a result scored with the other model;
  * with nothing near, and for a file whose bits per pixel are unknown, the figure is the kind's mean as before;
  * a file the settings leave alone, or one that cannot be read, still has no possible savings;
  * the quick way of weighing gives the sums of a plain row by row weighing, and a long queue takes a moment;
  * a finished file's result keeps the source's frame rate, a waiting file's header facts hold it, older
    results get theirs from History once, and the waiting files' headers are read again once, each
    keeping its figure until then;
  * the worker asks with the waiting file's folder.
Every name and figure is made up. What each test checks is stated in its first line.
"""
import math
import os
import random
import threading
import time
from types import SimpleNamespace

import pytest

from vc import config, learn, worker
from vc.db import Database

GB = 1_000_000_000
H264 = {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "bpp": 0.1, "fps": 24.0, "skip": ""}
HALF = math.exp(-0.5)   # the weight of an earlier file one width away


def earlier(saved, bpp=0.1, width=1920, height=1080, fps=24.0, codec="h264", hdr="sdr", folder="/media/Night Train", name="Episode 01.mkv", **over):
    """The result of an earlier conversion that saved this share of its 4 GB."""
    return {"kind": "convert", "status": "done", "category": "Converted", "source_size": 4 * GB, "output_size": int(4 * GB * (1 - saved)), "predicted_size": 0,
            "src_codec": codec, "width": width, "height": height, "hdr": hdr, "bpp": bpp, "fps": fps, "path": f"{folder}/{name}",
            "scored_4k": int(learn.large_picture(width, height)), **over}


def share(rows, facts=H264, folder="/media/Harbour Lights"):
    return learn.expected_share(learn.saving_model(rows, 10.0), facts, folder)


def test_an_earlier_file_one_width_away_weighs_less():
    """What it tests: one earlier file at the waiting file's own place saved 60%, one a width away saved nothing; the second weighs 0.61 of the first, whether it is away in bits per pixel, in picture or in frame rate; the kind's mean (30% with so little history) counts as one more file."""
    expected = (1 * 0.6 + HALF * 0.0 + 0.3) / (1 + HALF + 1)
    assert share([earlier(0.6), earlier(0.0, bpp=0.1 * 2 ** learn.NEAR_BPP)]) == pytest.approx(expected)
    assert share([earlier(0.6), earlier(0.0, fps=24.0 * 2 ** learn.NEAR_FPS)]) == pytest.approx(expected)
    wider = round(1920 * 2 ** learn.NEAR_PIXELS)   # the same height with this width holds 2^0.7 times the pixels
    assert share([earlier(0.6), earlier(0.0, width=wider)]) == pytest.approx(expected, rel=1e-3)
    assert share([earlier(0.6), earlier(0.0, bpp=0.1 * 2 ** (6 * learn.NEAR_BPP))]) == pytest.approx((0.6 + 0.3) / 2), "six widths away: as good as not there"


def test_an_earlier_file_of_the_same_folder_weighs_thirty_times_more():
    """What it tests: two earlier files at the same place, one saved 60% elsewhere and one saved nothing in the waiting file's folder; the one of the folder counts thirty times."""
    rows = [earlier(0.6), earlier(0.0, folder="/media/Harbour Lights")]
    assert share(rows) == pytest.approx((0.6 + 30 * 0.0 + 0.3) / (1 + 30 + 1))
    assert share(rows, folder="/media/Harbour Lights/Extras") == pytest.approx((0.6 + 0.0 + 0.3) / 3), "a folder inside it is another folder"
    assert share(rows, folder="") == pytest.approx((0.6 + 0.0 + 0.3) / 3)


def test_only_files_of_the_same_source_codec_and_range_count():
    """What it tests: an HEVC file, an HDR file and a result scored with the other quality model at the very same place leave the figure of an H.264 SDR file alone."""
    own = [earlier(0.6)]
    others = [earlier(0.0, codec="hevc"), earlier(0.0, hdr="hdr10"), earlier(0.0, width=1080, height=1920, scored_4k=1)]
    assert share(own + others) == pytest.approx(share(own), rel=0.2)
    # the three count towards the mean of every file, which stands in for the kind's mean here, and nowhere else
    every = (0.6 + 0.0 + 0.0) / 3
    assert share(own + others) == pytest.approx((0.6 + every) / 2)


def test_with_nothing_near_the_figure_is_the_mean_of_the_kind_as_before():
    """What it tests: three earlier 1080p H.264 files far away in bits per pixel give the waiting file their mean; a file whose bits per pixel are unknown gets the kind's mean too; no history gives every file 30%."""
    rows = [earlier(saved, bpp=0.1 * 2 ** (8 * learn.NEAR_BPP)) for saved in (0.5, 0.6, 0.7)]
    assert share(rows) == pytest.approx(0.6, abs=1e-6)
    assert share(rows, facts={**H264, "bpp": 0}) == pytest.approx(0.6)
    assert share([]) == learn.DEFAULT_SHARE


def test_a_file_that_is_left_alone_has_no_possible_savings():
    """What it tests: the bytes are the share of the file's size; a file the settings would leave alone and one that could not be read stay at nothing."""
    table = learn.saving_model([earlier(0.6) for _ in range(5)], 10.0)
    assert learn.expected_saving(table, H264, 2 * GB, "/media/Harbour Lights") == pytest.approx(0.6 * 2 * GB, rel=1e-6)
    assert learn.expected_saving(table, {**H264, "skip": "HDR is left untouched"}, 2 * GB) == 0
    assert learn.expected_saving(table, {"error": "unreadable"}, 2 * GB) == 0
    assert learn.expected_saving(table, H264, 2 * GB) == learn.expected_saving(table, H264, 2 * GB, ""), "the folder may be left out"


def made_up(count, folders, seed):
    rnd = random.Random(seed)
    rows = []
    for n in range(count):
        width, height = rnd.choice([(1920, 1080), (1280, 720), (3840, 2160), (1080, 1920), (640, 360)])
        rows.append(earlier(rnd.random() * 0.9, bpp=round(2 ** rnd.uniform(-6, 0), 5), width=width, height=height, fps=rnd.choice([23.976, 25.0, 29.97, 50.0, 59.94]),
                            codec=rnd.choice(["h264", "h264", "hevc"]), hdr=rnd.choice(["sdr", "sdr", "hdr10"]), folder=f"/media/Folder {rnd.randrange(folders)}", name=f"File {n}.mkv"))
    return rows


def test_the_quick_weighing_gives_the_sums_of_a_row_by_row_weighing():
    """What it tests: for 60 made-up waiting files against 400 made-up earlier ones, the figure equals a plain sum over every earlier file of the same codec and range, weighed by the distance of its cell and thirty times in the same folder."""
    rows, waiting = made_up(400, 12, seed=1), made_up(60, 12, seed=2)
    table = learn.saving_model(rows, 10.0)
    for w in waiting:
        facts = {"codec": w["src_codec"], "width": w["width"], "height": w["height"], "hdr": w["hdr"], "bpp": w["bpp"], "fps": w["fps"], "skip": ""}
        folder = os.path.dirname(w["path"])
        at = learn._cell(w["bpp"], w["width"], w["height"], w["fps"])
        shares = files = 0.0
        for r in rows:
            if r["src_codec"] != w["src_codec"] or (r["hdr"] == "sdr") != (w["hdr"] == "sdr"):
                continue
            cell = learn._cell(r["bpp"], r["width"], r["height"], r["fps"])
            weight = math.exp(-sum((a - b) ** 2 for a, b in zip(cell, at)) / (2 * learn.CELLS ** 2)) * (learn.SAME_FOLDER if os.path.dirname(r["path"]) == folder else 1)
            shares += weight * (1 - r["output_size"] / r["source_size"])
            files += weight
        kind = (facts["codec"], learn.resolution(facts["width"], facts["height"]), "SDR" if facts["hdr"] == "sdr" else "HDR")
        by_kind = table["exact"].get((*kind, learn._bitrate_step(facts["bpp"])), table["broad"].get(kind, table["overall"]))
        assert learn.expected_share(table, facts, folder) == pytest.approx((shares + by_kind) / (files + 1), abs=1e-5)


def test_a_long_queue_is_weighed_in_a_moment():
    """What it tests: 5,000 waiting files against 10,000 earlier ones are weighed in seconds at the very most (a fraction of a second on a desktop); row by row it would be fifty million weights for each finished file."""
    rows, waiting = made_up(10_000, 400, seed=3), made_up(5_000, 400, seed=4)
    began = time.time()
    table = learn.saving_model(rows, 10.0)
    for w in waiting:
        learn.expected_saving(table, {"codec": w["src_codec"], "width": w["width"], "height": w["height"], "hdr": w["hdr"], "bpp": w["bpp"], "fps": w["fps"], "skip": ""},
                              w["source_size"], os.path.dirname(w["path"]))
    assert time.time() - began < 20


def test_an_unknown_frame_rate_counts_as_24():
    """What it tests: an earlier result without a frame rate, and a waiting file whose facts hold none, are placed at 24 pictures a second, as the bits per pixel assume."""
    assert learn._cell(0.1, 1920, 1080, 0) == learn._cell(0.1, 1920, 1080, 24.0) == learn._cell(0.1, 1920, 1080, None)
    assert learn._cell(0.1, 1920, 1080, 60.0) != learn._cell(0.1, 1920, 1080, 24.0)
    assert learn._cell(0, 1920, 1080, 24.0) is None and learn._cell(0.1, 0, 1080, 24.0) is None
    without = {k: v for k, v in H264.items() if k != "fps"}
    assert share([earlier(0.6, fps=0)], facts=without) == pytest.approx((0.6 + 0.3) / 2)


def finished_job(db, path, fps, n):
    """A job as the pipeline leaves it, and its result written the way the worker writes it."""
    job = {"id": n, "kind": "convert", "status": "done", "message": "Verified, 50% smaller", "root": os.path.dirname(path), "path": path, "finished": 1_800_000_000.0 + n,
           "source_size": 4 * GB, "output_size": 2 * GB,
           "detail": {"source": {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "fps": fps, "duration": 1440.0, "video_bitrate": 8_000_000},
                      "timing": {"search_seconds": 60, "encode_seconds": 300, "verify_seconds": 240}}}
    learn.record(db, job, db.settings())
    return job


def test_a_result_keeps_the_frame_rate_of_its_source(tmp_path, monkeypatch):
    """What it tests: the row a finished job leaves holds the source's frame rate, and the table of earlier files places it by that rate."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    db = Database()
    finished_job(db, "/media/Night Train/Episode 01.mkv", 59.94, 1)
    (row,) = db.outcomes()
    assert row["fps"] == 59.94
    table = learn.saving_table(db, db.settings())
    (place,) = table["near"][("h264", "SDR")]
    assert place[1] == learn._cell(row["bpp"], 1920, 1080, 59.94)[2]


def test_the_header_facts_of_a_waiting_file_hold_its_frame_rate(monkeypatch):
    """What it tests: what the worker notes of a waiting file's header now includes the frame rate, beside the bits per pixel that were worked out with it."""
    info = SimpleNamespace(codec="h264", width=1920, height=1080, hdr="sdr", video_bitrate=8_000_000, fps=29.97003)
    monkeypatch.setattr(worker, "probe", lambda path: info)
    monkeypatch.setattr(worker, "check_supported", lambda info, settings, test: None)
    facts = worker.look({"path": "/media/Night Train/Episode 01.mkv", "options": {}, "kind": "convert"}, dict(config.DEFAULTS))
    assert facts["fps"] == 29.97 and facts["bpp"] == round(8_000_000 / (1920 * 1080 * 29.97003), 5)


def test_older_results_get_their_frame_rate_from_history_once(tmp_path, monkeypatch):
    """What it tests: a result from before the rate was kept gets it from the record of the job with its path; a result whose job is gone keeps none; the waiting files' headers are read again, each keeping its figure; and all of it happens once."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    db = Database()
    for n, name in enumerate(("Episode 01.mkv", "Episode 02.mkv"), start=1):
        path = str(tmp_path / name)
        (tmp_path / name).write_bytes(b"w" * 10)
        job = db.add_job(path)
        record = finished_job(db, path, 50.0, n)
        if n == 1:
            db.update_job(job, status="done", finished=record["finished"], detail=record["detail"])
        else:
            db._exec("DELETE FROM jobs WHERE id=?", (job,))   # History was cleared: only the result is left
    db._exec("UPDATE outcomes SET fps = 0")   # as an older version wrote them
    waiting = tmp_path / "Episode 03.mkv"
    waiting.write_bytes(b"w" * 10)
    queued = db.add_job(str(waiting))
    db.update_job(queued, facts={k: v for k, v in H264.items() if k != "fps"})
    db.set_estimates({queued: 123})

    manager = worker.Manager(db)
    manager._frame_rates_once()
    rates = {os.path.basename(r["path"]): r["fps"] for r in db.outcomes()}
    assert rates == {"Episode 01.mkv": 50.0, "Episode 02.mkv": 0}
    again = db.get_job(queued)
    assert again["facts"] is None and again["estimate"] == 123, "read again, with the figure kept until then"
    assert db.meta("outcome_fps_filled") is True

    db.update_job(queued, facts=H264)
    db._exec("UPDATE outcomes SET fps = 0")
    worker.Manager(db)._frame_rates_once()
    assert db.get_job(queued)["facts"] == H264 and all(r["fps"] == 0 for r in db.outcomes()), "not a second time"


def test_the_worker_asks_with_the_folder_of_the_waiting_file(tmp_path, monkeypatch):
    """What it tests: two waiting files with the same header and size, one in a folder whose earlier files saved nothing; the worker's pass gives that one the smaller figure."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    db = Database()
    poor, other = tmp_path / "Harbour Lights", tmp_path / "Night Train"
    for n in range(4):
        db.add_outcome(finished=1000.0 + n, kind="convert", status="skipped", category="Saving below the minimum", path=str(poor / f"Episode {n:02d}.mkv"),
                       src_codec="h264", width=1920, height=1080, hdr="sdr", bpp=0.1, fps=24.0, source_size=4 * GB, scored_4k=0)
        db.add_outcome(finished=2000.0 + n, kind="convert", status="done", category="Converted", path=str(tmp_path / "Elsewhere" / f"Episode {n:02d}.mkv"),
                       src_codec="h264", width=1920, height=1080, hdr="sdr", bpp=0.1, fps=24.0, source_size=4 * GB, output_size=2 * GB, scored_4k=0)
    monkeypatch.setattr(worker, "look", lambda job, settings: dict(H264))
    ids = {}
    for folder in (poor, other):
        folder.mkdir()
        path = folder / "Episode 09.mkv"
        with open(path, "wb") as f:
            f.truncate(1_000_000)
        ids[folder.name] = db.add_job(str(path))
    manager = worker.Manager(db)
    loop = threading.Thread(target=manager._estimate_loop, daemon=True)
    loop.start()
    try:
        end = time.time() + 15
        while time.time() < end and any(db.get_job(i)["estimate"] is None for i in ids.values()):
            time.sleep(0.05)
    finally:
        manager._stop.set()
        loop.join(5)
    in_poor, in_other = db.get_job(ids["Harbour Lights"])["estimate"], db.get_job(ids["Night Train"])["estimate"]
    assert in_other == pytest.approx(1_000_000 * (4 * 0.5 + 4 * 0.0 + 0.25) / 9, rel=1e-3), "eight earlier files at its place, four of which saved half, and the kind's mean"
    assert in_poor == pytest.approx(1_000_000 * (4 * 0.5 + 30 * 4 * 0.0 + 0.25) / (4 + 120 + 1), rel=1e-3), "the four of its own folder weigh thirty times"
