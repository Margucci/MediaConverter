"""The library's figures are worked out in a thread of their own, not inside the request that finds them old.

What is tested: the Statistics rings and the file list are worked out from one reading of the stored
library (`catalog.shared`). That reading was dropped after a minute, and after every finished file,
and the next request read the whole library again while its page waited; on a large library that
took seconds and held up every other page for as long. Now a reading that is old is still handed
out at once, one thread makes the next one beside it, and the answer says that newer figures are on
the way so the page asks again. A change a person just made (`forget_cache`) is still read in the
request and shows at once, and a reading that such a change overtook is thrown away. The rows of a
reading carry no `facts` (nothing reads them there) and share equal `traits`, and the library is read
from the database in pieces, so a request beside a reading waits for one piece and not for the whole
library. The figures themselves are the same numbers as before. Every name is made up. What each test checks is stated in its first line.
"""
import threading
import time

import pytest

from vc import api, catalog, files


def put(db, media, names, codec="h264"):
    rows = []
    for name in names:
        path = media / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"v" * 1000)
        rows.append({"path": str(path), "size": 1000, "mtime": 1.0, "traits": {"codec": codec, "container": "mkv", "resolution": "1080p", "range": "SDR", "audio_format": "aac"},
                     "facts": {"video_bitrate": 4000000, "duration": 1200.0}})
    db.catalog_put(rows)


def wait_until(done, seconds=10.0):
    end = time.time() + seconds
    while time.time() < end:
        if done():
            return
        time.sleep(0.02)
    raise AssertionError("it did not happen in time")


@pytest.fixture()
def library(client):
    c, media = client
    catalog.forget_cache()
    put(api.db, media, [f"Night Train/Episode {n:02d}.mkv" for n in range(1, 6)])
    yield c, media
    wait_until(lambda: not catalog._renewing)
    catalog.forget_cache()


def test_an_old_reading_is_handed_out_at_once_and_the_next_one_is_made_beside_it(library, monkeypatch):
    """What it tests: with the reading older than its minute, the request gets the earlier figures without reading the library itself, says that newer ones are on the way, and a moment later the same request gives the new figures."""
    c, media = library
    assert c.get("/api/statistics").json()["library"]["files"] == 5
    put(api.db, media, ["Harbour Lights/Film.mkv"])
    in_request, real = [], catalog._read
    monkeypatch.setattr(catalog, "_read", lambda db: in_request.append(threading.current_thread().name) or real(db))
    catalog._cache["data"]["at"] -= catalog.CACHE_SECONDS + 1
    first = c.get("/api/statistics").json()
    assert first["library"]["files"] == 5 and first["renewing"] is True
    wait_until(lambda: not catalog._renewing)
    assert in_request == ["vc-library-reading"], "the library was read once, by the thread made for it"
    second = c.get("/api/statistics").json()
    assert second["library"]["files"] == 6 and second["renewing"] is False


def test_the_file_list_and_the_rings_still_come_from_one_reading(library):
    """What it tests: after a renewal both the rings and the file list are ready in the new reading, worked out together, without either being asked for again first."""
    c, media = library
    assert c.get("/api/statistics").json()["library"]["files"] == 5 and len(files.snapshot(api.db)["files"]) == 5
    put(api.db, media, ["Harbour Lights/Film.mkv"])
    catalog._cache["data"]["at"] -= catalog.CACHE_SECONDS + 1
    c.get("/api/statistics")
    wait_until(lambda: not catalog._renewing)
    data = catalog._cache["data"]
    assert {"files", "rings\x00"} <= set(data["made"]), "what was asked for before is ready in the new reading"
    assert len(data["made"]["files"]["files"]) == 6 and data["made"]["rings\x00"]["files"] == 6


def test_a_finished_file_is_shown_without_a_request_reading_the_library(library, monkeypatch):
    """What it tests: after a conversion's file was read again (refresh_file), the new reading is made there, in the job's thread, and the next request shows it at once without reading anything; up to 0.20.0 every finished file made the next page wait."""
    c, media = library
    assert c.get("/api/statistics").json()["library"]["rings"]["codec"][0]["files"] == 5
    path = media / "Night Train" / "Episode 01.mkv"
    read_by, real = [], catalog._read
    monkeypatch.setattr(catalog, "_read", lambda db: read_by.append(threading.current_thread().name) or real(db))
    monkeypatch.setattr(catalog, "probe", lambda p: None)      # the stand-in file is no video: its row becomes unreadable
    worker = threading.Thread(target=catalog.refresh_file, args=(api.db, str(path)), name="a-job")
    worker.start()
    worker.join()
    assert read_by == ["a-job"], "read once, by the job that finished the file"
    answer = c.get("/api/statistics").json()
    assert read_by == ["a-job"] and answer["renewing"] is False
    assert answer["library"]["rings"]["codec"][0]["files"] == 4 and answer["library"]["unread"] == 1


def test_nothing_is_read_for_a_finished_file_while_nobody_has_asked_for_the_figures(library, monkeypatch):
    """What it tests: with no reading in memory (nobody opened a page that counts files), a finished file or a scan's end reads nothing."""
    c, media = library
    read, real = [], catalog._read
    monkeypatch.setattr(catalog, "_read", lambda db: read.append(1) or real(db))
    catalog.renew_now(api.db)
    assert read == []


def test_a_change_a_person_made_shows_at_once(library):
    """What it tests: after forget_cache the very next request reads the library itself and shows the change, and says nothing is on the way."""
    c, media = library
    assert c.get("/api/statistics").json()["library"]["files"] == 5
    put(api.db, media, ["Harbour Lights/Film.mkv"])
    catalog.forget_cache()
    answer = c.get("/api/statistics").json()
    assert answer["library"]["files"] == 6 and answer["renewing"] is False


def test_a_reading_that_a_change_overtook_is_thrown_away(library, monkeypatch):
    """What it tests: a renewal that began before forget_cache does not put its older reading in the place of the one made after the change, and an older reading never replaces a newer one."""
    c, media = library
    assert c.get("/api/statistics").json()["library"]["files"] == 5
    hold, real = threading.Event(), catalog._read

    def slow(db):
        found = real(db)
        if threading.current_thread().name == "vc-library-reading":
            hold.wait(5)
        return found
    monkeypatch.setattr(catalog, "_read", slow)
    catalog._cache["data"]["at"] -= catalog.CACHE_SECONDS + 1
    c.get("/api/statistics")                       # starts the renewal, which now waits with its reading of five files
    put(api.db, media, ["Harbour Lights/Film.mkv"])
    catalog.forget_cache()
    assert c.get("/api/statistics").json()["library"]["files"] == 6
    hold.set()
    wait_until(lambda: not catalog._renewing)
    assert c.get("/api/statistics").json()["library"]["files"] == 6, "the older reading did not come back"

    catalog._cache["data"]["at"] -= catalog.CACHE_SECONDS + 1
    hold.clear()
    c.get("/api/statistics")                       # again a renewal that waits, with six files
    put(api.db, media, ["Harbour Lights/Second film.mkv"])
    catalog.renew_now(api.db)                      # a job finished meanwhile: its reading has seven
    hold.set()
    wait_until(lambda: not catalog._renewing)
    assert c.get("/api/statistics").json()["library"]["files"] == 7, "the reading begun earlier did not replace the later one"


def test_a_renewal_that_fails_leaves_the_earlier_figures_and_is_not_tried_with_every_request(library, monkeypatch):
    """What it tests: when the library cannot be read anew the earlier figures stay, and the next requests do not each start another try."""
    c, media = library
    assert c.get("/api/statistics").json()["library"]["files"] == 5
    tries, real = [], catalog._read

    def broken(db):
        tries.append(1)
        raise RuntimeError("made up")
    monkeypatch.setattr(catalog, "_read", broken)
    catalog._cache["data"]["at"] -= catalog.CACHE_SECONDS + 1
    assert c.get("/api/statistics").json()["library"]["files"] == 5
    wait_until(lambda: not catalog._renewing)
    for _ in range(3):
        assert c.get("/api/statistics").json()["library"]["files"] == 5
    assert len(tries) == 1
    monkeypatch.setattr(catalog, "_read", real)


def test_the_rows_of_a_reading_are_light_and_the_figures_are_the_same(library):
    """What it tests: rows read for the shared reading carry no facts and share equal traits, rows read for a scan keep everything, and the rings worked out from either are equal."""
    c, media = library
    db, roots = api.db, list(api.config.MEDIA_ROOTS)
    light, whole = db.catalog(roots, for_reading=True), db.catalog(roots)
    assert [r["path"] for r in light] == [r["path"] for r in whole] and len(light) == 5
    assert all("facts" not in r for r in light) and all(r["facts"] for r in whole)
    assert all(r["traits"] is light[0]["traits"] for r in light) and whole[0]["traits"] is not whole[1]["traits"]
    assert [r["traits"] for r in light] == [r["traits"] for r in whole]
    rings = lambda rows: catalog.library(rows, {}, set(), roots)   # noqa: E731
    assert rings(light) == rings(whole)
    assert files.snapshot(db)["files"], "the file list is built from the light rows"


def test_the_page_asks_again_when_newer_figures_are_on_the_way():
    """What it tests: the page's script. When the statistics answer says a newer reading is being made, the figures are fetched again shortly after, for the same period and folder, and only while the Statistics page is open."""
    import os
    page = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "app.js"), encoding="utf-8").read()
    load = page[page.index("function loadStats()"):page.index("const SLOW_LOAD")]
    assert 'if (fresh.renewing) setTimeout(() => { if (state.view === "stats" && url === statsUrl()) loadStats(); }, 1500);' in load


def test_the_library_is_read_in_pieces_and_nothing_is_lost_between_two(library, monkeypatch):
    """What it tests: with pieces of three rows the reading holds exactly the files the one-statement read does, in the same order, across every boundary between two pieces; a folder whose name only begins like the media folder's is not taken for part of it; the record of analyzed files is read the same way."""
    from vc import db as database
    c, media = library
    put(api.db, media, [f"Night Train/Episode {n:02d}.mkv" for n in range(6, 14)] + ["Harbour Lights.mkv", "Zebra/Last.mkv"])
    outside = [{"path": str(media) + "-old/Film.mkv", "size": 1, "mtime": 1.0, "traits": {}, "facts": {}}, {"path": str(media) + "0", "size": 1, "mtime": 1.0, "traits": {}, "facts": {}}]
    api.db.catalog_put(outside)
    for n in range(1, 14):
        api.db.ledger_put(str(media / "Night Train" / f"Episode {n:02d}.mkv"), "kept" if n % 2 else "converted", "", "test")
    whole = [r["path"] for r in api.db.catalog([str(media)])]
    assert len(whole) == 15 and not any(r["path"] in whole for r in outside)
    record = api.db.ledger_rows()
    for size in (1, 3, 5, 15, 16):
        statements = []
        real = api.db._exec
        monkeypatch.setattr(database, "READ_ROWS", size)
        monkeypatch.setattr(api.db, "_exec", lambda sql, args=(), real=real: statements.append(sql) or real(sql, args))
        assert [r["path"] for r in api.db.catalog([str(media)], for_reading=True)] == whole, size
        assert sum("FROM catalog" in sql for sql in statements) >= 15 // size + 1, "several short statements, not one long one"
        assert api.db.ledger_rows() == record and len(record) == 13
        monkeypatch.setattr(api.db, "_exec", real)
    assert [r["path"] for r in api.db.catalog([str(media / "Harbour Lights.mkv")], for_reading=True)] == [str(media / "Harbour Lights.mkv")], "a media folder that is one file"

