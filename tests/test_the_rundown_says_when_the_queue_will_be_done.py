"""The Rundown's heading says when the queue will be done, from what is stored about each file.

What is tested: the owner's wish for an estimated completion time after the number of files in queue,
worked out from the information the app has already gathered about each file rather than from a rate of
files per hour, shown as "1,250 in queue · Estimated 3D, 4H, 12M remaining · Done around Mar 9" with only
the count coloured (vc/eta.py).
  * a file's work is the pixels it holds, from its size and its bits per pixel;
  * finished files give the seconds of work per million pixels for each kind of file; files that were never
    worked on are left out; too few finished files give no figure;
  * a waiting file is counted by its kind, by all kinds when its kind is rare, by its size when its header
    has not been read, and with a few seconds when the settings would leave it alone;
  * the steps that ran at the same time are measured on the newest finished jobs, within bounds;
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


def test_too_few_finished_files_give_no_figure():
    """What it tests: fewer than five files that were worked on give none; files the settings left alone do not count towards the five."""
    assert eta.rates([result() for _ in range(4)]) is None
    untouched = [result(search=0, encode=0, verify=0, status="skipped") for _ in range(20)]
    assert eta.rates([result() for _ in range(4)] + untouched) is None
    assert eta.rates([result() for _ in range(5)] + untouched)["files"] == 5


def test_each_kind_of_file_has_its_own_rate():
    """What it tests: seconds of work per million pixels by size class and SDR or HDR; kept files count with the converted; a kind with fewer than three files has no rate of its own."""
    rows = [result() for _ in range(3)]                                              # 400 s for 160,000 million pixels each
    rows += [result(encode=0, verify=0, status="skipped")]                           # kept after the search: 100 s
    rows += [result(size=8 * GB, width=3840, height=2160, search=400, encode=2000, verify=800) for _ in range(3)]
    rows += [result(width=1280, height=720) for _ in range(2)]                       # two files: too few for a rate
    found = eta.rates(rows)
    assert found["kinds"][("1080p", "SDR")] == pytest.approx(1300 / 640_000)
    assert found["kinds"][("2160p", "SDR")] == pytest.approx(3200 / 640_000)
    assert ("720p", "SDR") not in found["kinds"]
    assert found["all"] == pytest.approx((1300 + 9600 + 800) / (640_000 + 1_920_000 + 320_000))
    assert found["per_byte"] == pytest.approx(11_700 / (36 * GB))


def test_a_waiting_file_is_counted_by_what_is_known_of_it():
    """What it tests: its kind's rate; the rate of all kinds for a rare kind; its size alone before its header is read; three seconds when the settings would leave it alone."""
    found = {"kinds": {("1080p", "SDR"): 0.002}, "all": 0.004, "per_byte": 1e-7, "per_file": 500.0, "files": 9}
    facts = {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "skip": "", "bpp": 0.1}
    assert eta.file_seconds(found, 2 * GB, facts) == pytest.approx(320)
    assert eta.file_seconds(found, 2 * GB, {**facts, "width": 1280, "height": 720}) == pytest.approx(640)
    assert eta.file_seconds(found, 2 * GB, None) == pytest.approx(200), "not looked at yet"
    assert eta.file_seconds(found, 2 * GB, {"error": "unreadable"}) == pytest.approx(200)
    assert eta.file_seconds(found, 0, None) == 500.0
    assert eta.file_seconds(found, 50 * GB, {**facts, "skip": "HDR is left untouched"}) == eta.UNTOUCHED_SECONDS


def test_steps_that_ran_at_the_same_time_are_measured():
    """What it tests: seconds of work over the time in which at least one job was in work, gaps left out; never below 1 or above 3; 1 while too few jobs are known."""
    spans = [(0, 100), (50, 150), (100, 200), (1000, 1100), (1050, 1200)]            # in work for 200 s, then 200 s
    rows = [result(search=100, encode=100, verify=0, finished=at) for at in (100, 150, 200, 1100, 1200)]   # 200 s of work each
    assert eta.at_once(spans, rows) == pytest.approx(1000 / 400)
    assert eta.at_once(spans, rows + rows) == 3.0, "bounded above"
    assert eta.at_once(spans, rows[:1]) == 1.0, "bounded below"
    assert eta.at_once(spans[:4], rows) == 1.0, "four jobs say too little"
    assert eta.at_once([(None, 5), (7, 7)] + spans, rows) == pytest.approx(2.5), "a job without both times is left out"


def test_a_daily_schedule_stretches_the_time():
    """What it tests: with the queue allowed to run eight hours a day the same work takes three times as long; a schedule that is off, or unreadable, changes nothing."""
    on = {"schedule_enabled": True, "schedule_start": "22:00", "schedule_end": "06:00"}
    assert eta.schedule_stretch(on) == pytest.approx(3.0)
    assert eta.schedule_stretch({**on, "schedule_enabled": False}) == 1.0
    assert eta.schedule_stretch({**on, "schedule_start": "soon"}) == 1.0


def fill(db, media):
    """Six finished 1080p files (400 s of work for 2 GB each) and three waiting ones: 4 GB, 2 GB the settings leave alone, 2 GB not looked at."""
    for n in range(6):
        db.add_outcome(finished=1000.0 + n, kind="convert", status="done", width=1920, height=1080, hdr="sdr", bpp=0.1, source_size=2 * GB,
                       search_seconds=100, encode_seconds=200, verify_seconds=100)
    facts = {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "skip": "", "bpp": 0.1}
    made = []
    for name, size, known in (("Episode 01.mkv", 4 * GB, facts), ("Episode 02.mkv", 2 * GB, {**facts, "skip": "left alone"}), ("Episode 03.mkv", 2 * GB, None)):
        path = media / "Night Train" / name
        path.write_bytes(b"w" * 10)
        job = db.add_job(str(path), root=str(path.parent))
        db._exec("UPDATE jobs SET source_size=?, facts=? WHERE id=?", (size, json.dumps(known) if known else None, job))
        made.append(job)
    return made


def test_the_estimate_is_the_work_of_every_waiting_file(client):
    """What it tests: from a real database: 800 s for the 4 GB file, 3 s for the one left alone, 400 s by size for the one not looked at; no History, so one step at a time; a file in work counts with what is left of it."""
    _, media = client
    jobs = fill(api.db, media)
    found = eta.estimate(api.db, api.db.settings(), now=5000.0)
    assert found["waiting"] == 3 and found["from"] == 6 and found["at_once"] == 1.0
    assert found["work_seconds"] == found["seconds"] == 1203
    api.db._exec("UPDATE jobs SET status='encoding', started=? WHERE id=?", (4700.0, jobs[0]))   # in work for 300 of its 800 s
    assert eta.estimate(api.db, api.db.settings(), now=5000.0)["seconds"] == 903
    api.db._exec("UPDATE jobs SET started=? WHERE id=?", (1.0, jobs[0]))                         # longer in work than foreseen
    assert eta.estimate(api.db, api.db.settings(), now=5000.0)["seconds"] == 403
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
    assert api.manager.finish["seconds"] == 1203
    api.db.update_settings({"paused": False})
    shown = c.get("/api/status").json()["finish"]
    assert shown == {"seconds": 1203, "at": api.manager.finish["at"]}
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
