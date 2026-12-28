"""The Queue page, Move, Start, the hourly scan and adding a folder with thousands of waiting files.

What is tested: with 16,000 files waiting in line (a watch folder on a whole library queues that many),
the requests the Queue page sends every two seconds, a page of the line, Move to top, Start, a second
library scan and the adding of a folder of 3,000 more files each answer within a time budget. The budgets
are wide (several times what was measured here) so that only a real slowdown fails the test; the measured
times are printed. Every name is made up. What each test checks is stated in its first line.
"""
import time

import pytest

from vc import api, catalog, testbench
from vc.probe import AudioStream, MediaInfo

WAITING = 16_000


def took(what, limit, call):
    began = time.time()
    result = call()
    seconds = time.time() - began
    print(f"{what}: {seconds * 1000:.0f} ms")
    assert seconds < limit, f"{what} took {seconds:.2f} s with {WAITING:,} files waiting"
    return result


@pytest.fixture()
def line(client):
    """16,000 waiting conversions, written straight into the table; their files need not exist for the page's requests."""
    c, media = client
    rows = [(f"{media}/Shows/Night Train {n // 24:04d}/Episode {n % 24 + 1:02d}.mkv", str(media), "convert", "queued", time.time() + n / 1000, 1_000_000 + n)
            for n in range(WAITING)]
    with api.db._lock:
        api.db._conn.execute("BEGIN")
        api.db._conn.executemany("INSERT INTO jobs(path, root, kind, status, created, source_size) VALUES(?,?,?,?,?,?)", rows)
        api.db._conn.execute("COMMIT")
    assert c.put("/api/settings", json={"paused": True}).status_code == 200
    return c, media


def test_the_queue_pages_requests_answer_quickly(line):
    """What it tests: the status request, the first and a late page of the line, and the five recently finished files, each within a second."""
    c, _ = line
    status = took("status", 1.0, lambda: c.get("/api/status").json())
    assert status["active"] == [], "nothing is in work: the queue is paused"
    first = took("first page of the line", 1.0, lambda: c.get("/api/jobs?view=waiting&paged=true&limit=25").json())
    assert first["total"] == WAITING and len(first["items"]) == 25
    late = took("page 600 of the line", 1.0, lambda: c.get("/api/jobs?view=waiting&paged=true&limit=25&offset=15000").json())
    assert len(late["items"]) == 25 and late["first"] and late["last"]
    took("recently finished", 1.0, lambda: c.get("/api/jobs?view=history&limit=5").json())
    took("history with its second filter", 1.0, lambda: c.get("/api/jobs?view=history&paged=true&limit=25").json())


def test_move_and_start_act_on_one_file_of_a_long_line(line):
    """What it tests: the last file of the line is moved to the top, back to the bottom and started, each within a second, and the line's first row follows."""
    c, _ = line
    last = c.get("/api/jobs?view=waiting&paged=true&limit=1").json()["last"]
    assert took("move to top", 1.0, lambda: c.post(f"/api/jobs/{last}/move", json={"to": "top"})).status_code == 200
    assert c.get("/api/jobs?view=waiting&paged=true&limit=1").json()["items"][0]["id"] == last
    assert took("move to bottom", 1.0, lambda: c.post(f"/api/jobs/{last}/move", json={"to": "bottom"})).status_code == 200
    assert took("start", 1.0, lambda: c.post(f"/api/jobs/{last}/start")).status_code == 200


def test_a_folder_of_three_thousand_files_joins_the_line(line):
    """What it tests: adding a folder of 3,000 files to a line of 16,000 takes seconds, and adding it again adds nothing."""
    c, media = line
    folder = media / "Films"
    folder.mkdir()
    for n in range(3000):
        (folder / f"Harbour Lights {n:04d}.mkv").write_bytes(b"stand-in")
    added = took("adding a folder of 3,000 files", 30.0, lambda: c.post("/api/jobs", json={"paths": [str(folder)]}).json())
    assert added["found"] == 3000 and added["added"] == 3000
    again = took("adding the same folder again", 30.0, lambda: c.post("/api/jobs", json={"paths": [str(folder)]}).json())
    assert again["added"] == 0
    assert c.get("/api/jobs?view=waiting&paged=true&limit=1").json()["total"] == WAITING + 3000


def test_the_hourly_scan_of_an_unchanged_library_is_quick(line, monkeypatch):
    """What it tests: with 4,000 library files known and 16,000 waiting, a second scan (nothing changed) and the Statistics figures after it take seconds."""
    c, media = line
    folder = media / "Recordings"
    folder.mkdir()
    for n in range(4000):
        (folder / f"Episode {n:04d}.mkv").write_bytes(b"stand-in")
    seen = []

    def info(path):
        seen.append(path)
        return MediaInfo(path=str(path), size=100, duration=1500.0, container="matroska", codec="hevc", width=1920, height=1080, fps=23.976,
                         video_bitrate=4 * 10**6, hdr="sdr", audio=[AudioStream(1, "aac", "", 2, "stereo", 48000, 0, "eng", "")])
    monkeypatch.setattr(catalog, "probe", info)
    monkeypatch.setattr(testbench, "probe", info)
    catalog.forget_cache()
    assert catalog.scan_all(api.db) is True and len(seen) >= 4000
    read = len(seen)
    assert took("second scan, nothing changed", 20.0, lambda: catalog.scan_all(api.db)) is True
    assert len(seen) == read, "a file that has not changed is not read again"
    figures = took("statistics after the scan", 5.0, lambda: c.get("/api/statistics").json())
    assert figures["library"]["files"] >= 4000
    catalog.forget_cache()
