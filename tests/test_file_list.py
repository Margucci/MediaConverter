"""The file list behind the Statistics rings.

What is tested: every slice and state of the rings opens a list with the ring's own count and
size, with and without a folder, "Other" included; files whose header could not be read are
listed for a status or a folder and never for a ring; filters combine; every sort order pages
through every file exactly once; the search ignores capitals and treats % and _ as plain
letters; a file is named by a key and never by a path; a Viewer may read and only an Operator
may queue work from a file's panel; a file's history is shown once, also after its name changed
and after the History was cleared; Test bench runs are left out; and an older database gets the
two new indexes. No ffmpeg is needed. Every name and figure here is made up.
What each test checks is stated in its first line.
"""
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from tests.conftest import sign_in
from vc import catalog, files

CODECS = ["HEVC"] * 9 + ["H.264"] * 7 + ["MPEG-2"] * 4 + ["AV1"] * 3 + ["VC-1"] * 2 + ["MPEG-4"] * 1   # six names: four shown, two are "Other"


@pytest.fixture()
def library(client):
    c, media = client
    from vc import api
    db, root = api.db, str(media)
    rows = []
    for n, codec in enumerate(CODECS):
        folder = "Shows/Night Train" if n % 3 else "Films"
        rows.append({"path": f"{root}/{folder}/Episode {n:02d}.mkv", "size": 1000 + 37 * n, "mtime": 1.0,
                     "traits": {"codec": codec, "container": "MKV" if n % 4 else "MP4", "resolution": ["2160p", "1080p", "720p", "SD"][n % 4],
                                "range": ["SDR", "HDR10", "Dolby Vision 8.1"][n % 3], "audio_format": ["AAC", "AC-3", "E-AC-3"][n % 3],
                                "channels": "5.1", "subtitles": "text only", "origin": "original"},
                     "facts": {"duration": 1300.0, "codec": "hevc", "width": 1920, "height": 1080, "bit_depth": 8, "fps": 23.976, "interlaced": False,
                               "video_bitrate": 4_000_000, "hdr": "sdr", "dv_profile": 0, "hdr10plus": False, "video_encoder": "", "converted_by": ""}})
    rows.append({"path": f"{root}/Films/100%_Résumé Café.mkv", "size": 5000, "mtime": 1.0, "traits": dict(rows[0]["traits"]), "facts": dict(rows[0]["facts"])})
    rows.append({"path": f"{root}/Films/1000 percent resume.mkv", "size": 5100, "mtime": 1.0, "traits": dict(rows[0]["traits"]), "facts": dict(rows[0]["facts"])})
    for name in ("broken one.mkv", "broken two.avi"):
        rows.append({"path": f"{root}/Films/{name}", "size": 77, "mtime": 1.0, "traits": {}, "facts": {}})
    db.catalog_put(rows)
    record = lambda path, outcome, reason="", when=None: db._exec(  # noqa: E731
        "INSERT INTO ledger(path, size, mtime, outcome, reason, version, checked) VALUES(?,?,?,?,?,?,?)", (path, 1, 1.0, outcome, reason, "0.11.0", when or time.time()))
    for n in range(0, 6):
        record(rows[n]["path"], "kept", "Predicted saving 4.1% is below the 10% minimum")
    for n in range(6, 9):
        record(rows[n]["path"], "kept", "HDR is not converted (hdr10)", 100.0)      # decided long ago
    for n in range(9, 13):
        record(rows[n]["path"], "converted")
    record(rows[13]["path"], "failed", "Verification failed: Frame count")
    record(rows[-1]["path"], "failed", "ffprobe could not read the file")
    waiting = db.add_job(_touch(media, "Shows/Night Train/Episode 14.mkv"), root=root)
    assert rows[14]["path"].endswith("Episode 14.mkv") and waiting
    catalog.forget_cache()
    return c, media, db, rows


def _touch(media, rel):
    path = media / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return str(path)


def listed(c, **params):
    res = c.get("/api/library/files", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def test_every_slice_and_state_opens_a_list_with_the_rings_own_count_and_size(library):
    """What it tests: for the whole library and for each folder, each ring part and each state lists exactly the files and bytes the ring shows."""
    c, media, db, rows = library
    seen = 0
    for folder in ("", f"{media}/Films", f"{media}/Shows"):
        summary = catalog.summary(db, folder)
        for ring in files.RINGS:
            for part in summary["rings"][ring]:
                found = listed(c, folder=folder, **{ring: part["name"]})
                assert (found["count"], found["bytes"]) == (part["files"], part["bytes"]), (folder, ring, part["name"])
                seen += 1
        for state in summary["status"]:
            found = listed(c, folder=folder, status=state["name"])
            assert (found["count"], found["bytes"]) == (state["files"], state["bytes"]), (folder, state["name"])
            seen += 1
        assert listed(c, folder=folder)["count"] == summary["files"]
        assert listed(c, folder=folder, unread=1)["count"] == summary["unread"]
    assert seen > 60
    whole = catalog.summary(db)
    assert [p["name"] for p in whole["rings"]["codec"]] == ["HEVC", "H.264", "MPEG-2", "AV1", "Other"]
    assert {f["codec"] for f in listed(c, codec="Other")["files"]} == {"VC-1", "MPEG-4"}, '"Other" is every name the ring does not show'


def test_the_states_are_what_the_record_says(library):
    """What it tests: kept, converted, failed, waiting and not looked at yet, with the reason in a few words; a waiting file shows no old reason.
    Since 0.15.0 the two files whose header cannot be read are "unreadable", whatever their record says."""
    c, media, db, rows = library
    assert {s: listed(c, status=s)["count"] for s in files.STATES} == {"new": 13, "kept": 9, "converted": 4, "waiting": 1, "failed": 1, "damaged": 0, "unreadable": 2}
    kept = listed(c, status="kept", reason="Saving below the minimum")
    assert kept["count"] == 6 and all(f["reason"] == "Saving below the minimum" for f in kept["files"])
    assert listed(c, status="waiting")["files"][0]["reason"] == ""
    assert listed(c, status="nonsense")["count"] == listed(c)["count"], "an unknown status is no filter"


def test_a_reason_can_be_narrowed_to_what_was_decided_since_the_reset(library):
    """What it tests: the reasons card sends the reset time, so a record from before it is not listed."""
    c, media, db, rows = library
    assert listed(c, status="kept", reason="HDR left untouched")["count"] == 3
    assert listed(c, status="kept", reason="HDR left untouched", since=1000.0)["count"] == 0
    assert listed(c, status="kept", reason="Saving below the minimum", since=1000.0)["count"] == 6


def test_unreadable_files_are_listed_for_a_status_or_folder_and_never_for_a_ring(library):
    """What it tests: the two files without a header are in the whole list, under their status and under "could not be read", and under no codec."""
    c, media, db, rows = library
    assert [f["name"] for f in listed(c, unread=1)["files"]] == ["broken one.mkv", "broken two.avi"]
    assert listed(c, unread=1, status="failed")["count"] == 0 and listed(c, status="unreadable")["count"] == 2, "their state is Unreadable since 0.15.0"
    assert sum(listed(c, codec=name)["count"] for name in ["HEVC", "H.264", "MPEG-2", "AV1", "Other"]) == listed(c)["count"] - 2
    assert all(f["read"] for name in ("MKV", "MP4") for f in listed(c, container=name, size=200)["files"])


def test_filters_combine(library):
    """What it tests: a folder, a status, a codec and a search word together give the files that fit all of them."""
    c, media, db, rows = library
    want = [r for n, r in enumerate(rows[:len(CODECS)]) if n % 3 and r["traits"]["codec"] == "HEVC" and r["traits"]["resolution"] == "1080p"]
    found = listed(c, folder=f"{media}/Shows", codec="HEVC", resolution="1080p", q="episode")
    assert sorted(f["name"] for f in found["files"]) == sorted(r["path"].rsplit("/", 1)[1] for r in want) and found["count"] == len(want) > 0
    assert found["want"] == {"folder": f"{media}/Shows", "q": "episode", "codec": "HEVC", "resolution": "1080p"}


@pytest.mark.parametrize("sort", files.SORTS)
@pytest.mark.parametrize("down", [0, 1])
def test_paging_holds_every_file_once_in_every_sort_order(library, sort, down):
    """What it tests: pages of 7 through the whole list, up and down, name every file exactly once, in a steady order."""
    c, media, db, rows = library
    first = listed(c, sort=sort, down=down, size=7)
    assert first["pages"] == 5 and first["count"] == len(rows)
    seen = [f["key"] for page in range(1, first["pages"] + 1) for f in listed(c, sort=sort, down=down, size=7, page=page)["files"]]
    assert len(seen) == len(set(seen)) == len(rows)
    assert seen == [f["key"] for f in listed(c, sort=sort, down=down, size=200)["files"]], "the same order whatever the page size"


def test_sorting_by_size_and_a_page_past_the_end(library):
    """What it tests: largest first when asked; a page number past the end gives the last page; the page size is capped at 200."""
    c, media, db, rows = library
    sizes = [f["size"] for f in listed(c, sort="size", down=1, size=200)["files"]]
    assert sizes == sorted(sizes, reverse=True)
    assert listed(c, size=7, page=99)["page"] == 5
    assert listed(c, size=5000)["size"] == 200 and listed(c, sort="nonsense")["files"][0]["name"] == listed(c)["files"][0]["name"]


def test_the_search_ignores_capitals_and_takes_percent_and_underscore_as_letters(library):
    """What it tests: every word must be in the directory or the name; "%" and "_" match only themselves; accents are matched as typed."""
    c, media, db, rows = library
    assert listed(c, q="RÉSUMÉ café")["count"] == 1
    assert [f["name"] for f in listed(c, q="100%_")["files"]] == ["100%_Résumé Café.mkv"]
    assert listed(c, q="%")["count"] == 1 and listed(c, q="%_")["count"] == 1, "as a wildcard, % would match every file"
    assert listed(c, q="100%")["count"] == 1, '"1000 percent resume" is not a match for "100%"'
    assert listed(c, q="night TRAIN episode")["count"] == sum(1 for n in range(len(CODECS)) if n % 3)
    assert listed(c, q="x" * 5000)["want"]["q"] == "x" * 200, "the search text is cut to 200 characters"


def test_a_file_is_named_by_a_key_and_never_by_a_path(library):
    """What it tests: the key of a listed file opens it; an unknown key, a path and a path-like key are answered 404 with the same words."""
    c, media, db, rows = library
    f = listed(c, q="Episode 03")["files"][0]
    assert "path" not in f and len(f["key"]) == 24
    opened = c.get(f"/api/library/file/{f['key']}").json()
    assert opened["file"]["name"] == "Episode 03.mkv" and opened["file"]["path"] == rows[3]["path"] and "find" not in opened["file"]
    for bad in ("0" * 24, "nonsense", rows[3]["path"].lstrip("/"), "..%2F..%2Fetc%2Fpasswd", "x" * 24):
        res = c.get(f"/api/library/file/{bad}")
        assert res.status_code == 404, bad
    assert c.get("/api/library/file/" + "0" * 24).json()["detail"] == "This file is no longer in the library list."


def test_what_is_on_record_about_one_file(library):
    """What it tests: the scan's facts, the record with its full reason, and the output handling the Convert button has to name."""
    c, media, db, rows = library
    key = files.key_of(rows[0]["path"])
    info = c.get(f"/api/library/file/{key}").json()
    assert info["scan"]["traits"]["codec"] == "HEVC" and info["scan"]["facts"]["width"] == 1920 and info["scan"]["size"] == 1000
    assert info["record"]["outcome"] == "kept" and info["record"]["reason"].startswith("Predicted saving 4.1%") and info["record"]["version"] == "0.11.0"
    assert info["jobs"] == [] and info["results"] == [] and info["issues"] == [] and info["present"] is False
    assert info["output"] == {"mode": "directory", "backup": False}
    unread = c.get(f"/api/library/file/{files.key_of(rows[-1]['path'])}").json()
    assert unread["file"]["read"] is False and unread["scan"]["traits"] == {}


def test_a_file_that_changed_its_name_shows_its_history_once(library):
    """What it tests: converted from .avi to .mkv: found by the new name, one entry (the job); after the History is cleared the result stays, once."""
    c, media, db, rows = library
    old, new = _touch(media, "Films/Harbour Lights.avi"), str(media / "Films" / "Harbour Lights.mkv")
    job_id = db.add_job(old, root=str(media))
    done = time.time() - 50
    db.update_job(job_id, status="done", finished=done, output_path=new, output_size=400,
                  detail={"result": {"saving_pct": 60.0}, "search": [{"encoder": "hevc_nvenc", "config": "3 B-frames", "q": 24, "reached_target": True,
                                                                      "trials": [{"q": 24, "vmaf": 96.2, "p1": 93.1, "bytes": 1000, "passed": True}]}],
                          "attempts": [{"config": "3 B-frames", "q": 24, "size": 400, "vmaf": {"mean": 96.1, "p1": 92.8}}]})
    db.add_outcome(finished=done, kind="convert", status="done", category="Converted", root=str(media), path=old, source_size=1000, output_size=400)
    db.add_issue(old, "bitrate_mismatch", "The header said 4 Mb/s; reading the file measured 3 Mb/s.", {}, job_id, "0.11.0")
    db.catalog_put([{**rows[0], "path": new, "size": 400}])
    catalog.forget_cache()
    info = c.get(f"/api/library/file/{files.key_of(new)}").json()
    assert [j["id"] for j in info["jobs"]] == [job_id] and info["results"] == [], "shown once, as the job"
    assert info["jobs"][0]["detail"]["attempts"][0]["q"] == 24 and info["jobs"][0]["detail"]["search"][0]["trials"][0]["vmaf"] == 96.2
    assert [(i["kind"], i["label"]) for i in info["issues"]] == [("bitrate_mismatch", "Bitrate mismatch")]
    db.delete_job(job_id)
    again = c.get(f"/api/library/file/{files.key_of(new)}").json()
    assert again["jobs"] == [] and again["results"] == [], "without the job, the result is under the old name only: the new name has no link left to it"
    by_old_name = files.information(db, old)
    assert len(by_old_name["results"]) == 1 and by_old_name["results"][0]["output_size"] == 400, "the result itself outlives the History"


def test_test_bench_runs_are_left_out_of_a_files_information(library):
    """What it tests: a test of the file and its result are not shown beside conversions and health checks."""
    c, media, db, rows = library
    path = _touch(media, "Films/Episode 00.mkv")
    assert path == rows[0]["path"]
    test_id = db.add_job(path, root=str(media), kind="test", options={"test_depth": "samples"})
    db.update_job(test_id, status="done", finished=time.time())
    check_id = db.add_job(path, root=str(media), kind="check", options={"check_depth": "quick"}, force=True)
    db.update_job(check_id, status="done", finished=time.time())
    db.add_outcome(finished=time.time() - 500, kind="test", status="done", category="Converted", root=str(media), path=path)
    info = c.get(f"/api/library/file/{files.key_of(path)}").json()
    assert [j["id"] for j in info["jobs"]] == [check_id] and info["results"] == []


def test_the_health_ring_and_its_list_count_files_by_their_latest_verdict(library):
    """What it tests: a file checked twice counts once, with its latest verdict, in the ring and in the list; a check from before 0.11.0 has no name."""
    c, media, db, rows = library
    now = time.time()
    for path, verdict, when in ((rows[1]["path"], "repairable", now - 300), (rows[1]["path"], "repaired", now - 200),
                                (rows[2]["path"], "healthy", now - 100), ("", "healthy", now - 400)):
        db.add_outcome(finished=when, kind="check", status="done", category=verdict, root=str(media), path=path)
    catalog.forget_cache()
    health = c.get("/api/statistics").json()["health"]
    assert health["verdicts"] == [{"verdict": "healthy", "files": 2}, {"verdict": "repaired", "files": 1}] and health["without_name"] == 1 and health["checked"] == 3
    assert [f["name"] for f in listed(c, health="repaired")["files"]] == ["Episode 01.mkv"]
    assert listed(c, health="repairable")["count"] == 0 and listed(c, health="healthy")["count"] == 1
    assert c.get("/api/library/choices").json()["health"] == ["healthy", "repaired"]


def test_the_filter_menus_offer_the_names_of_the_whole_library(library):
    """What it tests: every name with "Other" where the ring has one, the reasons on record, the folders and the states."""
    c, media, db, rows = library
    offered = c.get("/api/library/choices").json()
    assert offered["codec"] == ["HEVC", "H.264", "MPEG-2", "AV1", "VC-1", "MPEG-4", "Other"]
    assert offered["resolution"][-1] != "Other" and set(offered["resolution"]) == {"2160p", "1080p", "720p", "SD"}
    assert offered["reason"] == ["Saving below the minimum", "HDR left untouched", "Error", "Verification failed"]
    assert offered["folder"] == [f"{media}/Films", f"{media}/Shows"] and offered["status"] == list(files.STATES)


def member(c, name, role):
    assert c.post("/api/users", json={"username": name, "password": "temporary pass 1", "role": role}).status_code == 200
    other = TestClient(c.app)
    assert sign_in(other, name, "temporary pass 1").status_code == 200
    assert other.post("/api/auth/password", json={"current": "temporary pass 1", "new": "a real password 2"}).status_code == 200
    return other


def test_a_viewer_reads_and_only_an_operator_queues_work(library):
    """What it tests: a Viewer gets the list, the menus and a file; Convert and Health check are refused to a Viewer and work for an Operator."""
    c, media, db, rows = library
    path = _touch(media, "Films/Episode 03.mkv")
    key = files.key_of(path)
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    for url in ("/api/library/files", "/api/library/choices", f"/api/library/file/{key}"):
        assert viewer.get(url).status_code == 200, url
    assert viewer.post(f"/api/library/file/{key}/convert").status_code == 403
    assert viewer.post(f"/api/library/file/{key}/check", json={"depth": "quick"}).status_code == 403
    assert TestClient(c.app).get("/api/library/files").status_code == 401
    assert operator.post(f"/api/library/file/{key}/check", json={"depth": "quick"}).json() == {"added": 1, "depth": "quick"}
    assert [j["kind"] for j in db.list_jobs(("queued",)) if j["path"] == path] == ["check"]


def test_convert_from_the_panel_queues_the_file_even_when_it_was_analyzed_before(library):
    """What it tests: a kept file is queued on request, shows as waiting at once, cannot be queued twice, and the answer names the output handling."""
    c, media, db, rows = library
    path = _touch(media, "Films/Episode 00.mkv")
    key = files.key_of(path)
    assert listed(c, q="Episode 00")["files"][0]["status"] == "kept"
    assert c.post(f"/api/library/file/{key}/convert").json() == {"added": 1, "mode": "directory"}
    assert listed(c, q="Episode 00")["files"][0]["status"] == "waiting", "the list does not wait a minute to say so"
    assert c.post(f"/api/library/file/{key}/convert").status_code == 409
    gone = files.key_of(rows[5]["path"])   # listed by the scan, not on disk any more
    assert c.post(f"/api/library/file/{gone}/convert").status_code == 404


def test_an_older_database_gets_both_indexes(client):
    """What it tests: a database from before 0.11.0 (no path column in the results, neither index) is brought up to date when it is opened."""
    c, media = client
    from vc import api
    from vc.db import Database
    path = api.db.path
    raw = sqlite3.connect(path)
    raw.execute("DROP INDEX IF EXISTS outcomes_path")
    raw.execute("DROP INDEX IF EXISTS jobs_output_path")
    raw.execute("ALTER TABLE outcomes DROP COLUMN path")
    raw.commit()
    raw.close()
    opened = Database(path)
    names = {r["name"] for table in ("outcomes", "jobs") for r in opened._exec(f"PRAGMA index_list({table})").fetchall()}
    assert {"outcomes_path", "jobs_output_path"} <= names
    plan = " ".join(r["detail"] for r in opened._exec("EXPLAIN QUERY PLAN SELECT * FROM jobs WHERE path=? OR output_path=?", ("a", "a")).fetchall())
    assert "jobs_output_path" in plan and "SCAN" not in plan, plan
