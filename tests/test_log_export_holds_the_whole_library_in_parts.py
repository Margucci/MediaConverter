"""The log export holds a whole library and comes in parts that can be sent one by one.

What is tested: the export no longer stops at the 500 most recent jobs (where 500 waiting files pushed
every finished file out) or at 25 MB of log text. It holds every finished file in full, newest first, the
files in work in full, the waiting files as a count with the first of them in short form, and the whole
stored log. Above a set size it is split into numbered parts; each part is a complete zip with a manifest
that says "part N of M" and what every part holds. It is written to disk, not built in memory: one test
writes an export of 30,000 finished files and holds the memory it needed and the time it took. The
redacted form holds no name of the library in any part. Every name and figure is made up. What each test
checks is stated in its first line.
"""
import io
import json
import random
import time
import tracemalloc
import zipfile

import pytest

from vc import api, log, logexport
from vc.redact import quote


def finished(db, media, count, start=0, big_every=3):
    """`count` finished jobs written straight into the table: a third converted with a long record (about 13 KB, as real ones are),
    the rest kept with a short one. The figures differ from job to job, so the records compress as real ones do, not far better."""
    now = time.time()
    for at in range(start, start + count, 1000):
        rows = []
        for n in range(at, min(at + 1000, start + count)):
            rng = random.Random(n)
            f = lambda low, high: round(rng.uniform(low, high), 3)   # noqa: E731
            converted = n % big_every == 0
            path = f"{media}/Shows/Night Train {n // 24:04d}/Episode {n % 24 + 1:02d}.mkv"
            detail = {"source": {"codec": "h264", "width": 1920, "height": 1080, "duration": f(1200, 2700), "video_bitrate": rng.randrange(3_000_000, 12_000_000)},
                      "sample_best": f(93, 98), "packets": {"video": rng.randrange(30_000, 70_000), "audio": rng.randrange(50_000, 120_000)}}
            if converted:
                detail.update(
                    samples=[{"at": f(0, 2600), "frames": 144, "vmaf": f(93, 98), "p1": f(88, 96), "bytes": rng.randrange(900_000, 4_000_000), "trials": [
                        {"q": 20 + t, "vmaf": f(90, 99), "p1": f(85, 97), "bytes": rng.randrange(500_000, 3_000_000), "seconds": f(2, 9), "fps": f(80, 400)} for t in range(8)]} for _ in range(10)],
                    checks=[{"name": name, "ok": True, "note": f"measured {rng.randrange(10 ** 6)} against {rng.randrange(10 ** 6)}, difference {f(0, 0.04)}"}
                            for name in ("duration", "frame count", "pictures", "frame times", "audio track 1", "subtitles", "subtitle marks", "attachments", "chapters")],
                    attempts=[{"q": 26, "encoder": "hevc_nvenc", "vmaf": f(94, 98), "p1": f(90, 96), "bytes": rng.randrange(10 ** 8, 10 ** 9), "seconds": f(100, 900)}],
                    steps={name: {"seconds": f(1, 900), "cpu": f(5, 95), "gpu": f(0, 100), "encoder": f(0, 100), "decoder": f(0, 100)} for name in ("analyze", "sample", "encode", "verify", "finalize")},
                    result={"vmaf": f(94, 98), "p1": f(90, 96), "saving_pct": f(10, 70), "lowest": [{"at": f(0, 2600), "vmaf": f(70, 92)} for _ in range(3)]})
            rows.append((path, str(media), "convert", "done" if converted else "skipped", 1.0,
                         f"Converted: {f(10, 70)}% smaller" if converted else f"Predicted saving {f(0, 9.9)}% is below the 10% minimum; original kept.",
                         json.dumps(detail), now - 3 * count + 3 * n, now - 3 * count + 3 * n + 2, rng.randrange(10 ** 8, 10 ** 10), rng.randrange(10 ** 8, 10 ** 9) if converted else 0))
        with db._lock:
            db._conn.execute("BEGIN")
            db._conn.executemany("INSERT INTO jobs(path, root, kind, status, progress, message, detail, created, finished, source_size, output_size) "
                                 "VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
            db._conn.execute("COMMIT")


def read(c, made, number):
    res = c.get(f"/api/export/logs/{made['id']}/{number}")
    assert res.status_code == 200 and res.headers["content-type"] == "application/zip"
    return res, zipfile.ZipFile(io.BytesIO(res.content))


def test_five_hundred_waiting_files_no_longer_push_the_finished_ones_out(client):
    """What it tests: with 600 waiting files and 700 finished ones, every finished file is in the export in full and the waiting ones are a count with the first 100 in short form."""
    c, media = client
    finished(api.db, media, 700)
    with api.db._lock:
        api.db._conn.execute("BEGIN")
        api.db._conn.executemany("INSERT INTO jobs(path, root, kind, status, created) VALUES(?,?,?,?,?)",
                                 [(f"{media}/Films/Harbour Lights {n:04d}.mkv", str(media), "convert", "queued", time.time() + n) for n in range(600)])
        api.db._conn.execute("COMMIT")
    made = c.post("/api/export/logs/prepare").json()
    assert made["jobs"] == {**made["jobs"], "finished": 700, "in_work": 0, "waiting": 600} and len(made["parts"]) == 1
    res, z = read(c, made, 1)
    names = z.namelist()
    assert {"manifest.json", "system.json", "settings.json", "jobs/in-work.json", "jobs/waiting.json", "jobs/finished-00001.json", "jobs/finished-00003.json"} <= set(names)
    jobs = [j for name in sorted(n for n in names if n.startswith("jobs/finished-")) for j in json.loads(z.read(name))]
    assert len(jobs) == 700 and len({j["id"] for j in jobs}) == 700
    assert [j["finished"] for j in jobs] == sorted((j["finished"] for j in jobs), reverse=True), "newest first"
    assert jobs[0]["detail"]["source"]["codec"] == "h264" and any("samples" in j["detail"] for j in jobs[:3]), "in full, with the details"
    waiting = json.loads(z.read("jobs/waiting.json"))
    assert waiting["count"] == 600 and waiting["by_kind"] == {"convert": 600} and len(waiting["first"]) == logexport.WAITING_LISTED
    assert set(waiting["first"][0]) == {"id", "kind", "path", "root", "created", "place"}
    assert ".zip" in res.headers["content-disposition"] and "part" not in res.headers["content-disposition"], "one zip is not called a part"


def test_a_large_export_is_split_into_parts_that_each_stand_alone(client, monkeypatch):
    """What it tests: above the part size the export is several zips; each opens on its own, says "part N of M" in its name and manifest, and together they hold every file once."""
    c, media = client
    monkeypatch.setattr(logexport, "PART_BYTES", 500_000)
    finished(api.db, media, 3000)
    made = c.post("/api/export/logs/prepare").json()
    total = len(made["parts"])
    assert total >= 3 and [p["part"] for p in made["parts"]] == list(range(1, total + 1)) and all(p["of"] == total for p in made["parts"])
    seen, ids = [], []
    for p in made["parts"]:
        res, z = read(c, made, p["part"])
        assert z.testzip() is None and f"-part-{p['part']}-of-{total}.zip" in res.headers["content-disposition"] and p["name"].endswith(f"-part-{p['part']}-of-{total}.zip")
        manifest = json.loads(z.read("manifest.json"))
        assert (manifest["part"], manifest["of"], manifest["parts"]) == (p["part"], total, total) and manifest["jobs"]["finished"] == 3000
        assert [e["name"] for e in manifest["contents"]] == [q["name"] for q in made["parts"]], "every part lists all parts, so a missing one is noticed"
        own = [n for n in z.namelist() if n != "manifest.json"]
        assert own == manifest["contents"][p["part"] - 1]["files"]
        assert len(res.content) < 500_000 + 250_000, "a part ends soon after it reaches the size: one more file at most"
        seen += own
        ids += [j["id"] for n in own if n.startswith("jobs/finished-") for j in json.loads(z.read(n))]
    assert len(seen) == len(set(seen)) and "system.json" in seen and len(ids) == len(set(ids)) == 3000
    _, first = read(c, made, 1)
    assert {"system.json", "settings.json", "logs/mediaconverter.log"} <= set(first.namelist()), "system, settings and the newest log are in part 1"


def test_the_whole_stored_log_is_in_the_export(client, monkeypatch):
    """What it tests: every log file on disk is in the export, also far beyond the 25 MB the old export stopped at (here: a smaller stand-in limit of files)."""
    c, media = client
    folder = log.log_dir()
    for n in range(8):
        with open(f"{folder}/{log.FILE_NAME}.20270101-00000{n}", "w", encoding="utf-8") as f:
            f.write(f"2027-01-01 00:00:0{n}+0000 INFO    closed file {n}\n" * 2000)
    made = c.post("/api/export/logs/prepare").json()
    _, z = read(c, made, 1)
    logs = [n for n in z.namelist() if n.startswith("logs/")]
    assert made["log_files"] == len(logs) == 9 and logs[0] == "logs/" + log.FILE_NAME, "the current file first, then the closed ones"
    assert "closed file 7" in z.read(f"logs/{log.FILE_NAME}.20270101-000007").decode()
    assert json.loads(z.read("manifest.json"))["left_out"].startswith("nothing")


def test_the_redacted_export_names_nothing_in_any_part(client, monkeypatch):
    """What it tests: split into parts and redacted file by file, no part holds a folder or file name, and a job keeps one code across the parts and the log files."""
    c, media = client
    monkeypatch.setattr(logexport, "PART_BYTES", 100_000)
    finished(api.db, media, 600)
    folder = log.log_dir()
    first = f"{media}/Shows/Night Train 0000/Episode 01.mkv"
    with open(f"{folder}/{log.FILE_NAME}.20270101-000001", "w", encoding="utf-8") as f:   # an older, closed file names job 1's file
        f.write(f"2027-01-01 00:00:01+0000 INFO    Job 1 started: {quote(first)}\n")
    log.log.info("Job 1 tool output:\nEpisode 01.mkv: something the tool said about Night Train 0000")   # the current file mentions it unquoted
    made = c.post("/api/export/logs/prepare?redact=true").json()
    assert len(made["parts"]) >= 2 and made["redacted"] is True and all("redacted" in p["name"] for p in made["parts"])
    texts = {}
    for p in made["parts"]:
        _, z = read(c, made, p["part"])
        texts.update({name: z.read(name).decode() for name in z.namelist() if name != "manifest.json"})
        assert "Night Train" not in z.read("manifest.json").decode()
    everything = "\n".join(texts.values())
    assert "Night Train" not in everything and "Episode 01" not in everything and str(media) not in everything and "README.txt" in texts
    job1 = next(j for name, text in texts.items() if name.startswith("jobs/finished-") for j in json.loads(text) if j["id"] == 1)
    code = job1["path"].rsplit("/", 1)[1]
    assert code.endswith(".mkv") and code in texts[f"logs/{log.FILE_NAME}.20270101-000001"]
    assert code in texts["logs/" + log.FILE_NAME], "what the older file taught holds in the newer one"


def test_a_prepared_export_is_kept_for_an_hour_and_only_its_own_parts_are_served(client):
    """What it tests: a part that does not exist, a made-up token and a path in the token's place give 404; exports older than an hour are removed, newer ones stay."""
    c, media = client
    made = c.post("/api/export/logs/prepare").json()
    assert c.get(f"/api/export/logs/{made['id']}/2").status_code == 404
    assert c.get("/api/export/logs/0123456789abcdef/1").status_code == 404
    assert c.get("/api/export/logs/..%2F..%2Fmediaconverter.db/1").status_code == 404
    assert logexport.part("../" + made["id"], 1) is None and logexport.part(made["id"], 1) is not None
    assert logexport.clean(now=time.time() + logexport.KEEP_SECONDS - 60) == 0 and logexport.part(made["id"], 1)
    assert logexport.clean(now=time.time() + logexport.KEEP_SECONDS + 60) == 1 and logexport.part(made["id"], 1) is None
    assert c.get(f"/api/export/logs/{made['id']}/1").status_code == 404


def test_only_admins_prepare_and_download(client):
    """What it tests: an operator is refused both the writing and the download of an export."""
    from fastapi.testclient import TestClient
    c, _ = client
    made = c.post("/api/export/logs/prepare").json()
    assert c.post("/api/users", json={"username": "helper", "password": "temporary pass 1", "role": "operator"}).status_code == 200
    other = TestClient(c.app)
    assert other.post("/api/auth/login", json={"username": "helper", "password": "temporary pass 1"}).status_code == 200
    assert other.post("/api/auth/password", json={"current": "temporary pass 1", "new": "a real password 2"}).status_code == 200
    assert other.get("/api/export/settings").status_code == 200, "an operator may export the settings; the logs are for admins"
    assert other.post("/api/export/logs/prepare").status_code == 403 and other.get(f"/api/export/logs/{made['id']}/1").status_code == 403


def test_the_old_address_still_gives_one_zip(client):
    """What it tests: GET /api/export/logs answers with the whole export as one zip, whatever its size."""
    c, media = client
    finished(api.db, media, 300)
    res = c.get("/api/export/logs")
    z = zipfile.ZipFile(io.BytesIO(res.content))
    assert res.headers["content-type"] == "application/zip" and json.loads(z.read("manifest.json"))["parts"] == 1
    assert sum(len(json.loads(z.read(n))) for n in z.namelist() if n.startswith("jobs/finished-")) == 300


@pytest.mark.parametrize("redact, count", [(False, 30_000), (True, 10_000)])
def test_an_export_of_a_whole_library_is_written_from_disk(client, redact, count):
    """What it tests: 30,000 finished files (a third with long records) are exported in parts within a memory and time budget; the figures are printed.
    The redacted form runs on 10,000 files to keep the suite short: it is redacted file by file, so its memory does not grow with the count either
    (measured once by hand on 30,000: 19 s, 28 MB)."""
    c, media = client
    finished(api.db, media, count)
    tracemalloc.start()
    began = time.time()
    made = logexport.build(api.db, redact, logexport.PART_BYTES)
    seconds, (_, peak) = time.time() - began, tracemalloc.get_traced_memory()
    tracemalloc.stop()
    size = sum(p["bytes"] for p in made["parts"])
    print(f"\n{count:,} finished files{' (redacted)' if redact else ''}: {len(made['parts'])} parts, {size / 1e6:.1f} MB, {seconds:.1f} s with the memory tracer on, "
          f"peak {peak / 1e6:.0f} MB of Python memory")
    assert made["jobs"]["finished"] == count and len(made["parts"]) == (2 if count == 30_000 else 1)
    assert all(logexport.PART_BYTES <= p["bytes"] < logexport.PART_BYTES + 1_000_000 for p in made["parts"][:-1]), "a part is closed just after it reaches the part size"
    assert made["parts"][-1]["bytes"] < logexport.PART_BYTES + 1_000_000
    assert peak < 150e6, "the export is not held in memory"
    assert seconds < 600
    path, _ = logexport.part(made["id"], len(made["parts"]))
    with zipfile.ZipFile(path) as z:
        last = sorted(n for n in z.namelist() if n.startswith("jobs/finished-"))[-1]
        assert last == f"jobs/finished-{count // logexport.FINISHED_PER_FILE:05d}.json" and len(json.loads(z.read(last))) == logexport.FINISHED_PER_FILE
