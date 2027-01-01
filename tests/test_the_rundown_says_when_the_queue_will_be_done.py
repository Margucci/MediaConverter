"""The Rundown's heading says when the queue will be done, from what is stored about each file.

What is tested: the owner's wish for an estimated completion time after the number of files in queue,
worked out from the information the app has already gathered about each file rather than from a rate of
files per hour, shown as "1,250 in queue · Estimated 3D, 4H, 12M remaining · Done around Mar 9" with only
the count coloured (vc/eta.py).
  * a file's work is the pixels it holds, from its size and its bits per pixel; files are put into bands by it;
  * finished files give the mean seconds of the search, the encode and the verification for each kind of
    file and band, from the newest hundred of each; files that were never worked on are left out; too few
    finished files give no figure (after 0.18.1: one rate per kind came out far too short on small clips
    when held against the owner's finished files);
  * a waiting file is counted by its kind and band, by its band over all kinds when its kind is rare there,
    by the mean of all files when its header has not been read, and with a few seconds of search when the
    settings would leave it alone;
  * the time is the largest of the three sums: the queue is done when its busiest step is;
  * a daily schedule stretches the time;
  * the whole estimate, from a real database; the status carries it, also while the queue is paused;
  * the page draws it behind the count, in the normal text colour; while the queue is paused it draws the
    time that is left and no date (the owner's wish: a heading without any figure looked broken).
Every figure is made up. What each test checks is stated in its first line.
"""
import json
import os

import pytest

from vc import api, eta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()

GB = 1_000_000_000


def result(size=2 * GB, bpp=0.1, width=1920, height=1080, hdr="sdr", search=100.0, encode=200.0, verify=100.0, finished=1000.0, status="done"):
    return {"finished": finished, "status": status, "width": width, "height": height, "hdr": hdr, "bpp": bpp, "source_size": size,
            "search_seconds": search, "encode_seconds": encode, "verify_seconds": verify}


def test_the_work_of_a_file_is_the_pixels_it_holds():
    """What it tests: bytes x 8 over bits per pixel, in millions; nothing when the size or the bits per pixel are unknown."""
    assert eta.megapixels(2 * GB, 0.1) == pytest.approx(160_000)
    assert eta.megapixels(0, 0.1) == 0 and eta.megapixels(2 * GB, 0) == 0 and eta.megapixels(2 * GB, None) == 0
    assert eta.kind_of(1920, 1080, "sdr") == ("1080p", "SDR") and eta.kind_of(1080, 1920, "") == ("1080p", "SDR")
    assert eta.kind_of(3840, 2160, "hdr10") == ("2160p", "HDR")


def test_files_are_put_into_bands_by_the_pixels_they_hold():
    """What it tests: under 2,000 million pixels is the first band, then each band is three times as wide as the one before, and the last has no end."""
    assert [eta.band(held) for held in (0, 1_999, 2_000, 5_999, 6_000, 17_999, 18_000, 54_000, 161_999, 162_000, 9_000_000)] == [0, 0, 1, 1, 2, 2, 3, 4, 4, 5, 5]


def test_too_few_finished_files_give_no_figure():
    """What it tests: fewer than five files that were worked on give none; files the settings left alone, and files whose pixels are unknown, do not count towards the five."""
    assert eta.means([result() for _ in range(4)]) is None
    untouched = [result(search=0, encode=0, verify=0, status="skipped") for _ in range(20)] + [result(bpp=0) for _ in range(20)]
    assert eta.means([result() for _ in range(4)] + untouched) is None
    assert eta.means([result() for _ in range(5)] + untouched)["files"] == 5


def test_each_kind_and_band_has_the_mean_seconds_of_each_step():
    """What it tests: by size class, SDR or HDR, and band; kept files count with the converted; only the newest hundred of a band count; a kind with fewer than five files in a band has no figures of its own there."""
    rows = [result() for _ in range(4)] + [result(encode=0, verify=0, status="skipped")]      # band 4: four converted, one kept after the search
    rows += [result(size=8 * GB, width=3840, height=2160, search=400, encode=2000, verify=800) for _ in range(5)]   # band 5
    rows += [result(size=10_000_000, width=1280, height=720, search=90, encode=5, verify=5) for _ in range(3)]       # band 0: three files, too few
    found = eta.means(rows)
    assert found["files"] == 13
    assert found["bands"][(("1080p", "SDR"), 4)] == pytest.approx((100, 160, 80))
    assert found["bands"][(eta.ANY, 4)] == pytest.approx((100, 160, 80))
    assert found["bands"][(("2160p", "SDR"), 5)] == pytest.approx((400, 2000, 800))
    assert (("720p", "SDR"), 0) not in found["bands"] and (eta.ANY, 0) not in found["bands"]
    assert found["bands"][(eta.ANY, eta.ANY)] == pytest.approx(((500 + 2000 + 270) / 13, (800 + 10_000 + 15) / 13, (400 + 4000 + 15) / 13))
    newest_first = [result(search=10, encode=10, verify=10) for _ in range(100)] + [result(search=9000) for _ in range(50)]
    assert eta.means(newest_first)["bands"][(("1080p", "SDR"), 4)] == pytest.approx((10, 10, 10)), "older than the newest hundred: not counted"


def test_a_waiting_file_is_counted_by_what_is_known_of_it():
    """What it tests: the figures of its kind and band; of its band over all kinds for a kind that is rare there; of all files before its header is read or for a band nothing has finished in; three seconds of search when the settings would leave it alone."""
    found = {"bands": {(("1080p", "SDR"), 4): (100.0, 200.0, 100.0), (eta.ANY, 4): (150.0, 300.0, 150.0), (eta.ANY, eta.ANY): (90.0, 50.0, 40.0)}, "files": 40}
    facts = {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "skip": "", "bpp": 0.1}
    assert eta.file_steps(found, 2 * GB, facts) == (100.0, 200.0, 100.0)
    assert eta.file_steps(found, 2 * GB, {**facts, "width": 1280, "height": 720}) == (150.0, 300.0, 150.0)
    assert eta.file_steps(found, 20_000_000, facts) == (90.0, 50.0, 40.0), "a band nothing has finished in"
    assert eta.file_steps(found, 2 * GB, None) == (90.0, 50.0, 40.0), "not looked at yet"
    assert eta.file_steps(found, 2 * GB, {"error": "unreadable"}) == (90.0, 50.0, 40.0)
    assert eta.file_steps(found, 50 * GB, {**facts, "skip": "HDR is left untouched"}) == (eta.UNTOUCHED_SECONDS, 0.0, 0.0)


def test_a_daily_schedule_stretches_the_time():
    """What it tests: with the queue allowed to run eight hours a day the same work takes three times as long; a schedule that is off, or unreadable, changes nothing."""
    on = {"schedule_enabled": True, "schedule_start": "22:00", "schedule_end": "06:00"}
    assert eta.schedule_stretch(on) == pytest.approx(3.0)
    assert eta.schedule_stretch({**on, "schedule_enabled": False}) == 1.0
    assert eta.schedule_stretch({**on, "schedule_start": "soon"}) == 1.0


def fill(db, media):
    """Six finished 2 GB files (100, 200 and 100 s for search, encode and verification) and six of 6 GB, a band higher (150, 900, 400).
    Four files wait: 2 GB, 6 GB, 2 GB the settings leave alone, 2 GB not looked at."""
    for n in range(6):
        db.add_outcome(finished=1000.0 + n, kind="convert", status="done", width=1920, height=1080, hdr="sdr", bpp=0.1, source_size=2 * GB,
                       search_seconds=100, encode_seconds=200, verify_seconds=100)
        db.add_outcome(finished=2000.0 + n, kind="convert", status="done", width=1920, height=1080, hdr="sdr", bpp=0.1, source_size=6 * GB,
                       search_seconds=150, encode_seconds=900, verify_seconds=400)
    facts = {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "skip": "", "bpp": 0.1}
    made = []
    for name, size, known in (("Episode 01.mkv", 2 * GB, facts), ("Episode 02.mkv", 6 * GB, facts), ("Episode 03.mkv", 2 * GB, {**facts, "skip": "left alone"}),
                              ("Episode 04.mkv", 2 * GB, None)):
        path = media / "Night Train" / name
        path.write_bytes(b"w" * 10)
        job = db.add_job(str(path), root=str(path.parent))
        db._exec("UPDATE jobs SET source_size=?, facts=? WHERE id=?", (size, json.dumps(known) if known else None, job))
        made.append(job)
    return made


def test_the_time_is_that_of_the_busiest_step(client):
    """What it tests: from a real database: each step's seconds are summed over the waiting files and the largest sum is the time, since one file is searched, one encoded and one verified at a time; a file in work counts with the share that is left of it."""
    _, media = client
    jobs = fill(api.db, media)
    found = eta.estimate(api.db, api.db.settings(), now=5000.0)
    assert found["waiting"] == 4 and found["from"] == 12
    # search 100 + 150 + 3 + 125 (the mean of all for the file not looked at), encode 200 + 900 + 0 + 550, verification 100 + 400 + 0 + 250
    assert found["steps"] == {"search": 378, "encode": 1650, "verify": 750} and found["seconds"] == 1650
    api.db._exec("UPDATE jobs SET status='encoding', started=? WHERE id=?", (5000.0 - 725, jobs[1]))   # in work for half of its 1,450 s
    assert eta.estimate(api.db, api.db.settings(), now=5000.0)["steps"] == {"search": 303, "encode": 1200, "verify": 550}
    api.db._exec("UPDATE jobs SET started=? WHERE id=?", (1.0, jobs[1]))                               # longer in work than foreseen
    assert eta.estimate(api.db, api.db.settings(), now=5000.0)["seconds"] == 750
    on = {**api.db.settings(), "schedule_enabled": True, "schedule_start": "22:00", "schedule_end": "06:00"}
    assert eta.estimate(api.db, on, now=5000.0)["seconds"] == 2250, "eight hours a day: three times as long"
    api.db._exec("DELETE FROM jobs")
    assert eta.estimate(api.db, api.db.settings(), now=5000.0) is None, "nothing waits"


def test_without_history_there_is_no_estimate(client):
    """What it tests: a new installation with files waiting gives none, and the status says so."""
    c, media = client
    path = media / "Night Train" / "Episode 01.mkv"
    path.write_bytes(b"w" * 10)
    api.db.add_job(str(path), root=str(path.parent))
    assert eta.estimate(api.db, api.db.settings()) is None
    assert c.get("/api/status").json()["finish"] is None


def test_the_status_carries_it_also_while_the_queue_is_paused(client):
    """What it tests: the worker's figure reaches /api/status as seconds and the time it was made, paused or not; it is worked out at most once a minute."""
    c, media = client
    fill(api.db, media)
    api.manager._finish_at = 0.0
    api.manager._finish_estimate(api.db.settings())
    assert api.manager.finish["seconds"] == 1650
    api.db.update_settings({"paused": False})
    shown = c.get("/api/status").json()["finish"]
    assert shown == {"seconds": 1650, "at": api.manager.finish["at"]}
    api.db.update_settings({"paused": True})
    assert c.get("/api/status").json()["finish"] == shown, "a paused queue still has time left"
    before = api.manager.finish
    api.manager._finish_estimate(api.db.settings())
    assert api.manager.finish is before, "worked out at most once a minute"


def test_the_page_draws_it_behind_the_count_in_the_normal_text_colour():
    """What it tests: the heading keeps "N in queue" as its coloured part; the estimate follows as "· Estimated … remaining · Done around …", days, hours and minutes; while paused only the time left is drawn; nothing is drawn without a figure."""
    heading = PAGE[PAGE.index('id: "rundown-title"'):PAGE.index('"Resume queue" : "Pause queue"')]
    assert "`${waiting.toLocaleString()} in queue`),\n          waiting ? queueFinish(st) : null)," in heading
    draw = PAGE[PAGE.index("function finishParts(seconds) {"):PAGE.index("function viewQueue() {")]
    assert "if (!f) return null;" in draw
    paused = draw[draw.index("if (st.settings.paused) {"):draw.index("const done = f.at + f.seconds")]
    assert "` · Estimated ${finishParts(f.seconds)} remaining`);" in paused and "Done around" not in paused, "paused: the time left as worked out, no date"
    assert "` · Estimated ${finishParts(left)} remaining · Done around ${around}`" in draw
    assert '[d ? `${d.toLocaleString()}D` : "", d || hrs ? `${hrs}H` : "", `${m}M`].filter(Boolean).join(", ")' in draw
    assert 'class: "msg queuefinish", id: "rundown-finish"' in draw
    assert ".queuefinish{color:var(--text);" in STYLE, "only the count before it carries the colour"
