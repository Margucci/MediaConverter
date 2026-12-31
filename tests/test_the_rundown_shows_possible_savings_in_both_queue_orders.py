"""The Rundown shows each waiting file's possible savings in both queue orders, and words the figure as "possible savings".

What is tested: up to 0.17.1 the figure was kept and shown only with the queue order "biggest saving first",
and the page called it "expected saving", which reads as a promise. The owner's wish: show it in the other
order as well, worded as possible savings. So the worker keeps the figure on every waiting file whichever
order is chosen, the order "in the order added" still goes by the order added and never by the figure, the
list the page reads carries it, and the page, the setting and the README use the new wording. The page has
no test runner of its own, so its own file is read here. What each test checks is stated in its first line.
"""
import os
import threading
import time

from vc import config, worker
from vc.db import Database

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
README = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
H264 = {"codec": "h264", "width": 1920, "height": 1080, "hdr": "sdr", "bpp": 0.16, "skip": ""}


def header_read_without_a_real_file(monkeypatch, untouched=()):
    """The header read of a waiting file answers from this table, so no video file is needed. Returns the paths that were read."""
    read = []

    def look(job, settings):
        read.append(job["path"])
        return {**H264, "skip": "Dolby Vision source; original kept" if os.path.basename(job["path"]) in untouched else ""}
    monkeypatch.setattr(worker, "look", look)
    return read


def waiting_file(folder, name, size):
    path = folder / name
    with open(path, "wb") as f:
        f.truncate(size)
    return str(path)


def until(done, seconds=15.0):
    end = time.time() + seconds
    while time.time() < end:
        if done():
            return True
        time.sleep(0.05)
    return False


def test_the_worker_keeps_the_figure_in_the_order_added(tmp_path, monkeypatch):
    """What it tests: with the queue order "in the order added", the worker's pass reads each waiting file's header once and stores a figure for it."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    db = Database()
    assert db.settings()["queue_order"] == "added", "the default order"
    read = header_read_without_a_real_file(monkeypatch)
    ids = [db.add_job(waiting_file(tmp_path, f"Episode {n:02d}.mkv", n * 1_000_000)) for n in (3, 1, 2)]
    manager = worker.Manager(db)
    loop = threading.Thread(target=manager._estimate_loop, daemon=True)
    loop.start()
    try:
        assert until(lambda: all(db.get_job(i)["estimate"] is not None for i in ids)), "no figure was stored in the order added"
    finally:
        manager._stop.set()
        loop.join(5)
    figures = [db.get_job(i)["estimate"] for i in ids]
    assert figures[0] > figures[2] > figures[1] > 0, "no history yet: the same share of each file's size"
    assert sorted(read) == sorted(db.get_job(i)["path"] for i in ids), "each header is read once"


def test_the_order_added_does_not_go_by_the_figure(tmp_path, monkeypatch):
    """What it tests: with figures stored, the list and the worker still take files in the order added; only the order "savings" ranks by the figure."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    db = Database()
    small, large, middle = (db.add_job(waiting_file(tmp_path, f"Episode {n:02d}.mkv", 1000)) for n in (1, 2, 3))
    db.set_estimates({small: 100, large: 900, middle: 500})
    assert [j["id"] for j in db.list_jobs(["queued"], order="added")] == [small, large, middle]
    assert [j["id"] for j in db.list_jobs(["queued"], order="savings")] == [large, middle, small]
    assert db.claim_next("added")["id"] == small, "the worker takes the first file added, not the one with the largest figure"


def test_the_list_the_page_reads_carries_the_figure_in_both_orders(client, monkeypatch):
    """What it tests: the running app stores the figure in the order added, the waiting list carries it for each file, and a file the settings would leave alone is marked."""
    c, media = client
    header_read_without_a_real_file(monkeypatch, untouched=("Episode 02.mkv",))
    paths = [waiting_file(media / "Night Train", f"Episode {n:02d}.mkv", size) for n, size in ((1, 4_000_000), (2, 9_000_000), (3, 6_000_000))]
    assert c.post("/api/jobs", json={"paths": paths}).json()["added"] == 3

    def listed():
        return c.get("/api/jobs", params={"view": "waiting", "paged": 1}).json()["items"]
    assert c.get("/api/status").json()["settings"]["queue_order"] == "added"
    assert until(lambda: all(j["estimate"] is not None for j in listed())), "the waiting list carries no figure in the order added"
    rows = listed()
    assert [j["path"] for j in rows] == paths, "the list stays in the order added"
    assert rows[0]["estimate"] > 0 and rows[2]["estimate"] > rows[0]["estimate"]
    assert rows[1]["estimate"] == 0 and rows[1]["facts"]["skip"], "a file the settings would leave untouched: no saving, and the page says so"
    assert c.put("/api/settings", json={"queue_order": "savings"}).status_code == 200
    assert [j["path"] for j in listed()] == [paths[2], paths[0], paths[1]], "the other order ranks by the same figure"


def test_the_page_shows_possible_savings_whatever_the_queue_order():
    """What it tests: the Rundown line reads "possible savings", is drawn whenever a figure is there, and no longer asks which queue order is set."""
    rundown = PAGE[PAGE.index("function rundownTable(jobs, st) {"):PAGE.index("// ---------- history ----------") if "// ---------- history ----------" in PAGE else len(PAGE)]
    line = rundown[rundown.index("job.estimate !== null"):rundown.index('"▶ Starts next"')]
    assert "`possible savings ${bytes(job.estimate)}`" in line
    assert '"likely left untouched"' in line, "a file the settings would skip keeps its own wording"
    assert "queue_order" not in line, "the figure does not depend on the queue order"
    assert "!(job.facts && job.facts.error)" in line, "a file whose header could not be read shows no figure"
    assert "expected saving" not in PAGE.lower(), "the earlier wording is gone from the page"


def test_the_setting_and_the_readme_use_the_same_wording():
    """What it tests: the Queue order setting offers "Biggest possible savings first", its help text explains possible savings, and the README names the order the same way."""
    setting = PAGE[PAGE.index('["queue_order", "Queue order", "select"'):]
    setting = setting[:setting.index("\n")]
    assert '["savings", "Biggest possible savings first"]' in setting and '["added", "In the order added"]' in setting
    assert '"Possible savings are the file\'s size times the share that similar earlier files saved' in setting
    assert "shown in the Rundown in either order" in setting, "the help text says the figure is shown in both orders"
    assert "expected saving" not in README.lower() and "possible savings" in README.lower()
