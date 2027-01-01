"""Statistics shows, under the space saved total, what the waiting files may still save.

What is tested: the owner asked for a line under the "Space saved" total with the possible savings
of the queue, and picked the drawing with a second, smaller figure: "+ 310 GB possible savings
from 1,204 files in the queue". The figure is the sum of what the Rundown shows file by file
(`jobs.estimate`) over the waiting conversions. A file whose header has not been read yet has no
figure: it is counted as waiting and named as "not yet read". A file likely to be left untouched
counts as nothing. A chosen library folder narrows it as it narrows the page's other figures, and a
Test bench run is never part of it. The page draws nothing for an empty queue or before any waiting
file has a figure. The page has no test runner of its own, so its files are read here. Every name
and figure is made up. What each test checks is stated in its first line.
"""
import os

import pytest

from vc import api, config
from vc.db import Database

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()
DRAW = PAGE[PAGE.index("function queueSavings(q) {"):PAGE.index("/* Space saved per day:")]
READ = {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "bpp": 0.16, "fps": 24.0, "skip": ""}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    return Database()


def waiting(db, folder, name, estimate=None, kind="convert", facts=READ):
    """One waiting file; with `estimate` its header counts as read and it has that figure."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"x" * 64)
    job_id = db.add_job(str(path), root=str(folder), force=True, kind=kind)
    if estimate is not None:
        db.update_job(job_id, facts=facts)
        db.set_estimates({job_id: estimate})
    return job_id


def test_an_empty_queue_has_no_figure(db):
    """What it tests: with nothing waiting the answer is three zeros, which the page draws nothing for."""
    assert db.queue_savings() == {"files": 0, "unread": 0, "bytes": 0}


def test_the_figures_of_the_waiting_files_are_added_up(db, tmp_path):
    """What it tests: the sum is over the waiting files that have a figure; a file not read yet is counted as waiting and as unread; a file likely left untouched adds nothing."""
    shows = tmp_path / "media" / "Night Train"
    waiting(db, shows, "Episode 01.mkv", 700_000_000)
    waiting(db, shows, "Episode 02.mkv", 300_000_000)
    waiting(db, shows, "Episode 03.mkv", 0, facts={**READ, "skip": "HDR left untouched"})
    waiting(db, shows, "Episode 04.mkv")
    assert db.queue_savings() == {"files": 4, "unread": 1, "bytes": 1_000_000_000}


def test_only_waiting_conversions_count(db, tmp_path):
    """What it tests: a file in work, a finished one and a Test bench run are not part of the figure, whatever figure their rows still carry."""
    shows = tmp_path / "media" / "Night Train"
    waiting(db, shows, "Episode 01.mkv", 500_000_000)
    for name, status in (("Episode 02.mkv", "encoding"), ("Episode 03.mkv", "done"), ("Episode 04.mkv", "failed")):
        job_id = waiting(db, shows, name, 900_000_000)
        db._exec("UPDATE jobs SET status=? WHERE id=?", (status, job_id))
    waiting(db, shows, "Episode 05.mkv", 800_000_000, kind="test")
    assert db.queue_savings() == {"files": 1, "unread": 0, "bytes": 500_000_000}


def test_a_chosen_folder_narrows_it(db, tmp_path):
    """What it tests: only waiting files below the chosen folder count; a folder whose name merely starts the same, or holds a "%" or "_", takes nothing from its neighbours."""
    media = tmp_path / "media"
    waiting(db, media / "Night Train", "Episode 01.mkv", 400_000_000)
    waiting(db, media / "Night Train" / "Season 2", "Episode 01.mkv", 100_000_000)
    waiting(db, media / "Night Train 2", "Episode 01.mkv", 50_000_000)
    waiting(db, media / "Harbour_Lights", "Episode 01.mkv", 20_000_000)
    waiting(db, media / "HarbourXLights", "Episode 01.mkv", 7_000_000)
    assert db.queue_savings(str(media / "Night Train")) == {"files": 2, "unread": 0, "bytes": 500_000_000}
    assert db.queue_savings(str(media / "Night Train") + "/") == {"files": 2, "unread": 0, "bytes": 500_000_000}
    assert db.queue_savings(str(media / "Harbour_Lights")) == {"files": 1, "unread": 0, "bytes": 20_000_000}
    assert db.queue_savings(str(media))["bytes"] == 577_000_000 and db.queue_savings()["files"] == 5


def test_the_statistics_answer_carries_it(client):
    """What it tests: `GET /api/statistics` holds "queue" with the three numbers, for the whole library and for a chosen folder."""
    c, media = client
    for folder, name in (("Night Train", "Episode 01.mkv"), ("Night Train", "Episode 02.mkv"), ("Harbour Lights", "Episode 01.mkv")):
        (media / folder).mkdir(exist_ok=True)
        (media / folder / name).write_bytes(b"x" * 64)
        assert api.db.add_job(str(media / folder / name), root=str(media), force=True)
    whole = c.get("/api/statistics").json()["queue"]
    assert set(whole) == {"files", "unread", "bytes"} and whole["files"] == 3
    assert c.get("/api/statistics", params={"folder": str(media / "Night Train")}).json()["queue"]["files"] == 2


def test_the_page_draws_the_second_figure_under_the_total():
    """What it tests: the figure stands right under the total, as "+ <size>" with "possible savings from N files in the queue" beside it; unread files are named; nothing is drawn for an empty queue or when no waiting file has a figure."""
    pane = PAGE[PAGE.index('h("div", { class: "saved" }, h("b", {}, bytes(t.saved_bytes)),'):PAGE.index("libraryRing(\"Codecs\", \"codec\")")]
    assert pane.index("queueSavings(st.queue),") < pane.index("% of ${bytes(t.source_bytes)} converted"), "directly under the total, above the other lines"
    assert "if (!q || !q.files || q.unread >= q.files) return null;" in DRAW
    assert 'h("b", {}, `+ ${bytes(q.bytes)}`),' in DRAW
    assert "`possible savings from ${files} in the queue${q.unread ? ` (${q.unread.toLocaleString()} not yet read)` : \"\"}`" in DRAW
    assert 'const files = `${q.files.toLocaleString()} file${q.files === 1 ? "" : "s"}`;' in DRAW


def test_the_figure_is_not_in_the_colour_of_saved_space():
    """What it tests: the second figure is in the text colour and smaller than the total, so it is not read as space already saved; its words are in the quiet colour."""
    assert '.saved .possible b{font:600 18px "IBM Plex Mono",monospace;color:var(--text)}' in STYLE
    assert ".saved .possible span{font-size:12px;color:var(--muted)}" in STYLE
    assert '.saved>b{font:700 34px "IBM Plex Mono",monospace;color:var(--ok);line-height:1.2}' in STYLE, "the total itself stays green and large"
