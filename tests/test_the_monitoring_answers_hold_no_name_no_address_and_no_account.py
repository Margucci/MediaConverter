"""What the read-only monitoring gives out holds no file name, no folder, no title, no account and no network address.

What is tested: the two answers of vc/monitor.py leave the house unread, so they are held to more
than the redacted export an Admin downloads. An installation is built in which every folder, file,
track title, watch folder, account name and the text typed at a failed sign-in is a marker word
("zqx..."), with failed files, tool output that names files without quotes, paths outside every
known folder, network addresses, a private web address, a log whose first lines belong to a record
that began earlier, lines of a job that History no longer knows, and lines of an earlier job that
had the number of a present one. Both answers are then fetched and searched, the zip entry by entry:

  * no marker word, no account name, no address, no path of the installation
  * sign-in, password and user-account lines are left out and counted
  * a line of a job whose file is not known is withheld with its number standing; a line that still
    holds a path is withheld
  * what should stay does: coded names that can be followed, job numbers, what a setting was changed to
  * the state answer holds only numbers, times and the program's own labels, is small with a large
    queue, and the log answer is quick with a large log, leaves no file and is one at a time

The door itself is held by test_the_monitoring_key_opens_two_read_only_addresses_and_nothing_else.py.
Every name is made up. What each test checks is stated in its first line.
"""
import io
import json
import os
import re
import threading
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN_NAME, sign_in
from test_auth import member
from vc import __version__, api, issues, learn, log, monitor, redact
from vc.redact import quote

STATE, LOGS = monitor.PATHS
CARD = "/api/settings/monitor-key"
MARK = "zqx"   # in every name of the installation below


@pytest.fixture(autouse=True)
def fresh_counters(monkeypatch):
    monkeypatch.setattr(monitor, "limits", monitor.Limits())
    monkeypatch.setattr(monitor, "_refused", 0)


def stamp(at: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S%z", time.localtime(at))


def closed_file(at: float) -> str:
    """A log file the app closed at this time."""
    return os.path.join(log.log_dir(), log.FILE_NAME + "." + time.strftime("%Y%m%d-%H%M%S", time.localtime(at)))


def read(c, url, key):
    monitor.limits = monitor.Limits()
    return TestClient(c.app).get(url, headers={"X-Monitor-Key": key})


def entries(res) -> dict:
    with zipfile.ZipFile(io.BytesIO(res.content)) as z:
        return {name: z.read(name).decode("utf-8") for name in z.namelist()}


@pytest.fixture()
def house(client):
    """The installation described above. Returns (client, key, since, what was made)."""
    c, media = client
    db, now = api.db, time.time()
    shows = media / "ZQXALPHA Shows" / "ZQXBETA Season 1"
    shows.mkdir(parents=True)
    made = {}
    for n in (1, 2, 3, 4):
        path = shows / f"ZQXGAMMA Episode 0{n}.mkv"
        path.write_bytes(b"v" * 4096)
        made[n] = (db.add_job(str(path), root=str(media), force=True), str(path))
    db.add_watch(str(media / "ZQXALPHA Shows"), 60)
    tool = f"[matroska @ 0x55] {made[1][1]}: Invalid data found when processing input\nZQXGAMMA Episode 01: moov atom not found"
    source = {"duration": 1421.337, "video_bitrate": 4123456, "audio": [{"codec": "aac", "title": "ZQXZETA Commentary"}], "subtitles": [{"title": "ZQXETA Signs"}]}
    db.update_job(made[1][0], status="failed", message=f"Verification failed: duration ({tool})", finished=now - 600,
                  detail={"source": source, "error": tool, "checks": [{"name": "duration", "ok": False, "detail": "ZQXGAMMA Episode 01.mkv is short"}], "attempts": [{}, {}]})
    db.update_job(made[2][0], status="done", message="Converted", finished=now - 500, output_size=1000, output_path=made[2][1],
                  detail={"source": source, "attempts": [{}], "search": [{"vmaf": 95.1}]})
    db.update_job(made[3][0], status="skipped", message="HDR is not converted; original kept", finished=now - 400, detail={"source": source})
    issues.record(db, db.get_job(made[1][0]), "verify_failed" if "verify_failed" in issues.KINDS else next(iter(issues.KINDS)),
                  f"ZQXGAMMA Episode 01.mkv failed: {made[1][1]}")
    # Accounts: a second user, a sign-in, and text typed into the user name box at a failed sign-in.
    member(c, "zqxdelta", "operator")
    assert sign_in(TestClient(c.app), "zqxepsilonsecret", "a password typed into the wrong box").status_code == 401
    assert c.put("/api/settings", json={"vmaf_target": 94}).status_code == 200
    # Lines as the app writes them, now.
    write = log.log
    first, path1 = made[1]
    write.info("Job %d started: %s", first, quote(path1))
    write.error("Job %d: ffmpeg failed\n%s\n    title           : ZQXZETA Commentary\n  File \"/usr/lib/python3.12/subprocess.py\", line 1, in run", first, tool)
    write.warning("Job %d: kept, the file %s could not be opened (ZQXGAMMA Episode 01)", first, quote(path1))
    write.info("Job %d: subtitles read from /srv/ZQXOUTSIDE Folder/ZQXGAMMA Episode 01.srt", first)
    write.info("Location /srv/ZQXOUTSIDE Folder: role set to storage by %s", ADMIN_NAME)
    write.info("Job %d moved to the top of the queue by zqxdelta", made[4][0])
    write.info("Job %d: zqxdelta puts the original back from %s to %s", first, quote(path1 + ".bak"), quote(path1))
    write.warning("A request from 203.0.113.7 and from 2001:db8::17 was seen; see https://zqxhost.example/where and https://github.com/Margucci/MediaConverter")
    write.info("Queue finish estimate: 3 waiting, 1.5 h of search, 2.0 h of encode, 0.5 h of verification, done in 4.0 h (from 12 finished files)")
    # A job History no longer knows, whose first line is in this log: its names are learned from that line.
    gone = db.add_job(str(shows / "ZQXGONE Film.mkv"), root=str(media), force=True) if (shows / "ZQXGONE Film.mkv").write_bytes(b"v") else None
    write.info("Job %d started: %s", gone, quote(str(shows / "ZQXGONE Film.mkv")))
    write.error("Job %d: failed on ZQXGONE Film: no video", gone)
    db.delete_job(gone)
    # A job nobody here knows.
    write.error("Job 999: failed on ZQXLOST Clip.mkv")
    write.error("Job 999: more about it\n    ZQXLOST Clip.mkv: still lost")
    # A closed log file of an hour ago: it begins in the middle of a record, and holds lines of an earlier job 1
    # (History was cleared since, and the number was given again to the job made above).
    old = closed_file(now - 1800)
    with open(old, "w", encoding="utf-8") as f:
        f.write("    ZQXTAIL Movie.mkv: the end of a record that began in another file\n"
                f"{stamp(now - 3400)} ERROR   Job {first}: failed on ZQXOLD Movie: moov atom not found\n"
                "    ZQXOLD Movie.mkv: more of it\n"
                f"{stamp(now - 3300)} INFO    Signed in: zqxdelta (operator) from 198.51.100.9\n"
                f"{stamp(now - 3200)} INFO    GPU checks: decoding works\n")
    for n, (job_id, _) in made.items():
        db._exec("UPDATE jobs SET created=? WHERE id=?", (now - 3000 + n, job_id))
    key = c.post(CARD).json()["key"]
    return c, key, int(now - 3500), made


def test_the_installation_really_is_full_of_names(house):
    """What it tests: the control. The unredacted log export of the same installation holds the marker words, the account names and the addresses, so the searches below can find them."""
    c, key, since, made = house
    res = c.get("/api/export/logs?redact=false")
    text = "\n".join(entries(res).values()).lower()
    for word in (MARK + "alpha", MARK + "gamma", MARK + "zeta", MARK + "delta", MARK + "epsilonsecret", MARK + "old", MARK + "lost", MARK + "tail",
                 MARK + "outside", MARK + "host", ADMIN_NAME, "203.0.113.7", "2001:db8::17", "198.51.100.9"):
        assert word in text, word


def test_neither_answer_holds_a_name_an_account_or_an_address(house, tmp_path):
    """What it tests: both answers, the zip read entry by entry, hold no marker word, no account name, no address, no folder of the installation, and neither the key nor its hash."""
    import hashlib
    c, key, since, made = house
    state = read(c, f"{STATE}?since={since}", key)
    logs = read(c, f"{LOGS}?since={since}", key)
    assert state.status_code == 200 and logs.status_code == 200
    found = {"state": state.text, **entries(logs)}
    assert set(found) >= {"manifest.json", "system.json", "settings.json", "issues.json", "jobs/in-work.json", "jobs/waiting.json", "jobs/finished-00001.json", "logs/mediaconverter.log"}
    root = str(tmp_path)
    for name, text in found.items():
        low = text.lower()
        for word in (MARK, ADMIN_NAME, "203.0.113", "2001:db8", "198.51.100", "testclient", root.lower(), "/srv/", key.lower(), hashlib.sha256(key.encode()).hexdigest()):
            assert word not in low, f"{name} holds {word!r}: " + low[max(0, low.find(word) - 150): low.find(word) + 80]
    assert b"zqx" not in logs.content.lower() and ADMIN_NAME.encode() not in logs.content, "also not in the zip's own list of names"


def test_the_log_keeps_what_can_be_followed_and_says_what_it_left_out(house):
    """What it tests: coded names, job numbers and a changed setting stay readable; account lines are left out and counted; lines of unknown jobs and lines that still hold a path are withheld in place and counted."""
    c, key, since, made = house
    found = entries(read(c, f"{LOGS}?since={since}", key))
    text, manifest = found["logs/mediaconverter.log"], json.loads(found["manifest.json"])
    first = made[1][0]
    hide = redact.Redactor(redact.user_roots(api.db))
    coded = hide.path(made[1][1])
    assert coded.endswith(".mkv") and f'Job {first} started: "{coded}"' in text, "the same file has the same code as in the redacted export"
    assert f"{coded}: Invalid data found" in text and f"{hide.code('ZQXGAMMA Episode 01')}: moov atom not found" in text, "tool output names the file by its code"
    assert "title           : (redacted)" in text and 'File "/usr/lib/python3.12/subprocess.py", line 1' in text
    assert "Settings changed by (user): vmaf_target=94" in text
    assert f"Job {made[4][0]} moved to the top of the queue by (user)" in text
    assert f"Job {first}: (user) puts the original back from" in text
    assert "A request from (address) and from (address) was seen; see (address) and https://github.com/Margucci/MediaConverter" in text
    assert "Queue finish estimate: 3 waiting, 1.5 h of search" in text and "GPU checks: decoding works" in text
    assert f"Job {first + 4}: failed on {hide.code('ZQXGONE Film')}: no video" in text, "a job History forgot is known by its first line in this log"
    assert text.count("Job 999: line withheld, its file is not known here") == 2 and "still lost" not in text
    assert text.count(f"Job {first}: line withheld, its file is not known here") == 1, "the earlier job with the same number"
    assert "more of it" not in text and "the end of a record" not in text, "lines that continue a withheld or unseen record go with it"
    assert text.count(monitor.WITHHELD_PATH) == 2, "the two lines that name a folder nobody told the app about"
    assert "Sign" not in text and "User created" not in text and "assword" not in text
    counted = manifest["log"]
    assert counted["account_lines_left_out"] >= 5 and counted["job_lines_withheld"] == 3 and counted["path_lines_withheld"] == 2
    assert counted["lines"] == len(text.splitlines()) and manifest["redacted"] is True and manifest["since"] == since
    assert all(monitor.stamp(line) is None or since <= monitor.stamp(line) for line in text.splitlines())


def test_jobs_settings_and_issues_are_the_redacted_exports_made_coarser(house):
    """What it tests: the finished files of the period are there in full with coded paths, titles removed and sizes and durations rounded; settings and watch folders are coded; an Issues message names its file by code."""
    c, key, since, made = house
    found = entries(read(c, f"{LOGS}?since={since}", key))
    finished = {j["id"]: j for j in json.loads(found["jobs/finished-00001.json"])}
    assert set(finished) == {made[n][0] for n in (1, 2, 3)}
    hide = redact.Redactor(redact.user_roots(api.db))
    job = finished[made[1][0]]
    assert job["path"] == hide.path(made[1][1]) and "source_mtime" not in job
    assert job["detail"]["source"]["duration"] == 1421.0 and job["detail"]["source"]["video_bitrate"] == 4123000
    assert job["detail"]["source"]["audio"][0] == {"codec": "aac", "title": "(redacted)"}
    assert hide.path(made[1][1]) in job["detail"]["error"] and job["status"] == "failed"
    settings = json.loads(found["settings.json"])
    assert settings["settings"]["vmaf_target"] == 94 and settings["watch_folders"][0]["path"].count("[") == settings["watch_folders"][0]["path"].count("/") - 1 + 1
    listed = json.loads(found["issues.json"])["issues"]
    assert listed and listed[0]["path"] == hide.path(made[1][1]) and hide.path(made[1][1]) in listed[0]["message"]
    waiting = json.loads(found["jobs/waiting.json"])
    assert waiting["count"] == 1 and waiting["first"][0]["path"].endswith("].mkv")
    system = json.loads(found["system.json"])
    assert system["version"] == __version__ and system["redacted"] is True and all(p.startswith("/[") for p in system["media_roots"])


def test_a_period_cuts_the_log_and_the_files_to_itself(house):
    """What it tests: asked for the last 20 minutes, the answer holds no line and no finished file from before, and still codes a job's names though its first line lies before the period."""
    c, key, since, made = house
    now = time.time()
    log.log.info("Job %d: later word about ZQXGAMMA Episode 01", made[1][0])
    found = entries(read(c, f"{LOGS}?since={int(now - 450)}", key))
    text = found["logs/mediaconverter.log"]
    assert "GPU checks: decoding works" not in text and MARK not in text.lower()
    assert [j["id"] for j in json.loads(found["jobs/finished-00001.json"])] == [made[3][0]], "only the file that finished in the period"
    empty = entries(read(c, f"{LOGS}?since={int(now - 86400)}&until={int(now - 80000)}", key))
    assert empty["logs/mediaconverter.log"] == "" and "jobs/finished-00001.json" not in empty


def strings(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield path + "/" + str(k), None
            yield from strings(v, path + "/" + str(k))
    elif isinstance(value, list):
        for v in value:
            yield from strings(v, path)
    elif isinstance(value, str):
        yield path, value


def test_the_state_answer_is_counts_numbers_and_the_programs_own_labels(house):
    """What it tests: the figures are right for the installation, and every text in the answer is a label of the program (a status, a step, a reason, a kind, an encoder, the version) and nothing a person or a file supplied."""
    c, key, since, made = house
    body = read(c, f"{STATE}?since={since}", key).json()
    assert (body["schema"], body["version"], body["since"]) == (1, __version__, since)
    assert body["queue"]["paused"] is True and body["queue"]["waiting"] == {"convert": 1} and body["queue"]["order"] == "added"
    assert body["queue"]["low_space"]["low"] is False and body["queue"]["library_missing"] is False and body["running"] == []
    assert body["finished"]["count"] == {"done": 1, "skipped": 1, "failed": 1, "cancelled": 0}
    assert body["finished"]["converted"]["files"] == 1 and body["finished"]["converted"]["output_bytes"] == 1000 and body["finished"]["encodes"] == {"1": 1}
    assert body["failed"] == {"count": 1, "listed": [{"job": made[1][0], "finished": body["failed"]["listed"][0]["finished"], "reason": "Verification failed"}]} or body["failed"]["listed"][0]["reason"] in monitor.REASONS
    assert body["kept"] == {"HDR left untouched": 1}
    assert body["issues"]["new"]["count"] == 1 and set(body["issues"]["new"]["listed"][0]) == {"job", "kind", "severity", "created"}
    assert body["log"]["errors"] >= 4 and body["log"]["warnings"] >= 2 and body["log"]["last_error"] > since
    assert body["key_expires"] > time.time() + 89 * 86400
    allowed = monitor.REASONS | set(issues.KINDS) | {__version__, "added", "savings", "error", "warning", "convert", "check", "libx265", "libsvtav1", "hevc_nvenc", "av1_nvenc"}
    for where, text in strings(body):
        assert text is None or text in allowed, (where, text)
    api.db._exec("UPDATE jobs SET reason=? WHERE id=?", ("ZQXGAMMA Episode 03 was odd", made[3][0]))
    assert read(c, f"{STATE}?since={since}", key).json()["kept"] == {"Other": 1}, "a reason that is not the program's own label is not passed on"
    assert {label for _, _, label in learn.CATEGORIES} <= monitor.REASONS


def test_the_state_answer_stays_small_with_a_large_queue_and_a_busy_day(house):
    """What it tests: with 10,000 files waiting and 2,000 finished since, 300 of them failed and 300 with an Issues entry, the answer is under 10 KB, names 30 of each and counts them all, and comes within 3 seconds."""
    c, key, since, made = house
    now = time.time()
    with api.db._lock:
        api.db._conn.executemany("INSERT INTO jobs(path, root, status, kind, created, source_size, source_mtime, options, detail) VALUES(?,?,?,?,?,?,?,?,?)",
                                 [(f"/media/w/{n}.mkv", "/media", "queued", "convert", now, 5_000_000_000, 1.0, "{}", "{}") for n in range(10_000)])
        api.db._conn.executemany("INSERT INTO jobs(path, root, status, kind, created, finished, source_size, output_size, source_mtime, options, detail, reason, estimate) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                 [(f"/media/f/{n}.mkv", "/media", "failed" if n % 7 == 0 and n < 2100 else "done" if n % 3 else "skipped", "convert", now - 300, now - 200 + n / 100,
                                   7_000_000_000, 3_000_000_000, 1.0, "{}", '{"attempts": [{}, {}]}', "Verification failed" if n % 7 == 0 else "Saving below the minimum", 2_000_000_000)
                                  for n in range(2_000)])
        api.db._conn.executemany("INSERT INTO issues(path, kind, message, data, job, version, created, severity) VALUES(?,?,?,?,?,?,?,?)",
                                 [(f"/media/f/{n}.mkv", "bitrate_mismatch", "m", "{}", 70_000 + n, "0.0", now - n, "error") for n in range(300)])
    began = time.time()
    res = read(c, f"{STATE}?since={since}", key)
    took = time.time() - began
    body = res.json()
    assert res.status_code == 200 and len(res.content) < 10_000, len(res.content)
    assert body["queue"]["waiting"]["convert"] == 10_001 and sum(body["finished"]["count"].values()) == 2_003
    assert body["failed"]["count"] == 287 and len(body["failed"]["listed"]) == monitor.LISTED
    assert body["issues"]["new"]["count"] == 301 and len(body["issues"]["new"]["listed"]) == monitor.LISTED
    assert body["finished"]["encodes"]["2"] >= 1000 and took < 3.0, took


def test_the_log_answer_is_quick_with_a_large_log_and_leaves_no_file(house):
    """What it tests: with 20 MB of log in the period (160,000 lines of jobs with known and unknown files) the zip comes within 30 seconds and the status page answers meanwhile; afterwards the temp folder is empty."""
    c, key, since, made = house
    now = time.time()
    first, path1 = made[1]
    lines = []
    for n in range(40_000):
        at = stamp(now - 1700 + n / 40)
        lines.append(f"{at} INFO    Job {first}: trial {n} of {quote(path1)} scored 95.12 at level 24.5 with 12,345,678 bytes\n"
                     f"{at} WARNING Job {first}: ZQXGAMMA Episode 01.mkv was slow in trial {n}, 0.8x of real time over 240 pictures\n"
                     f"{at} INFO    Job {50_000 + n}: a line of a job that History does not know any more, ZQXLOST Clip\n"
                     f"{at} INFO    Sampler: CPU 41%, encoder 97%, decoder 12%, video memory 2,345 of 6,144 MB, step {n}\n")
    with open(closed_file(now - 600), "w", encoding="utf-8") as f:
        f.writelines(lines)
    assert os.path.getsize(closed_file(now - 600)) > 19_000_000
    answers, done = [], threading.Event()

    def pages():
        while not done.is_set():
            began = time.time()
            answers.append((c.get("/api/status").status_code, time.time() - began))
            time.sleep(0.2)
    watcher = threading.Thread(target=pages)
    watcher.start()
    try:
        began = time.time()
        res = read(c, f"{LOGS}?since={since}", key)
        took = time.time() - began
    finally:
        done.set()
        watcher.join()
    found = entries(res)
    text = found["logs/mediaconverter.log"]
    assert res.status_code == 200 and took < 30, took
    assert MARK not in text.lower() and text.count("line withheld, its file is not known here") >= 40_000
    assert json.loads(found["manifest.json"])["log"]["lines"] >= 160_000
    assert len(answers) >= 2 and all(status == 200 for status, _ in answers) and max(t for _, t in answers) < 5, "the pages kept answering"
    assert os.listdir(monitor.folder()) == []


def test_one_log_answer_at_a_time_and_nothing_is_left_when_it_fails(house, monkeypatch):
    """What it tests: while one log answer is written a second request gets 429; an Admin's own log export beside it works; an answer that fails halfway, and a period that holds too much, leave no file and say so."""
    c, key, since, made = house
    inside, go = threading.Event(), threading.Event()
    real = monitor.cut_log

    def slow(*a, **k):
        inside.set()
        go.wait(20)
        return real(*a, **k)
    monkeypatch.setattr(monitor, "cut_log", slow)
    results = {}
    stranger, held = TestClient(c.app), {"X-Monitor-Key": key}
    first = threading.Thread(target=lambda: results.update(first=stranger.get(f"{LOGS}?since={since}", headers=held)))
    first.start()
    assert inside.wait(20)
    second = TestClient(c.app).get(f"{LOGS}?since={since}", headers=held)
    assert second.status_code == 429 and int(second.headers["retry-after"]) >= 1
    assert c.get("/api/export/logs?redact=true").status_code == 200, "an Admin's export is not held up"
    assert TestClient(c.app).get(STATE, headers=held).status_code == 200, "and neither is the state address"
    go.set()
    first.join()
    assert results["first"].status_code == 200 and os.listdir(monitor.folder()) == []

    def broken(*a, **k):
        raise RuntimeError("the disk went away")
    monkeypatch.setattr(monitor, "cut_log", broken)
    monitor.limits = monitor.Limits()
    with pytest.raises(RuntimeError):
        TestClient(c.app).get(f"{LOGS}?since={since}", headers=held)
    assert os.listdir(monitor.folder()) == []
    assert monitor.limits.enter(LOGS, now=time.time() + 61) is None, "the place at the log address was given back"
    monitor.limits = monitor.Limits()
    monkeypatch.setattr(monitor, "cut_log", real)
    monkeypatch.setattr(monitor, "MAX_FINISHED", 2)
    res = TestClient(c.app).get(f"{LOGS}?since={since}", headers=held)
    assert res.status_code == 413 and "shorter period" in res.json()["detail"] and os.listdir(monitor.folder()) == []
    monkeypatch.setattr(monitor, "MAX_FINISHED", 5000)
    monitor.limits = monitor.Limits()
    real_limit = monitor.cut_log.__defaults__
    monkeypatch.setattr(monitor.cut_log, "__defaults__", (200,))
    try:
        res = TestClient(c.app).get(f"{LOGS}?since={since}", headers=held)
    finally:
        monitor.cut_log.__defaults__ = real_limit
    assert res.status_code == 413 and os.listdir(monitor.folder()) == [], "a log too large for one answer is refused, never cut"


def test_what_is_left_over_from_a_stopped_answer_is_removed_at_the_next_start(house):
    """What it tests: a zip an interrupted answer left in the temp folder is gone after `monitor.clean`, which the app runs at every start."""
    import inspect
    os.makedirs(monitor.folder(), exist_ok=True)
    with open(os.path.join(monitor.folder(), "0123456789abcdef.zip"), "wb") as f:
        f.write(b"left over")
    assert monitor.clean() == 1 and os.listdir(monitor.folder()) == []
    assert "monitor.clean()" in inspect.getsource(api.lifespan)


@pytest.mark.parametrize("line, passed", [
    ("Settings changed by keeper: paused=true", "Settings changed by (user): paused=true"),
    ('Storage: ab deleted "/[0a1b2c3d]/[4e5f6a7b]" on request (3 file(s), 12 bytes)', 'Storage: (user) deleted "/[0a1b2c3d]/[4e5f6a7b]" on request (3 file(s), 12 bytes)'),
    ('Storage: "/[0a1b2c3d]/[4e5f6a7b].mkv" could not be deleted for ab: [Errno 13] Permission denied', 'Storage: "/[0a1b2c3d]/[4e5f6a7b].mkv" could not be deleted for (user): [Errno 13] Permission denied'),
    ('Storage: ab downloads "/[0a1b2c3d]/[4e5f6a7b].mkv"', 'Storage: (user) downloads "/[0a1b2c3d]/[4e5f6a7b].mkv"'),
    ("Job 12: ab downloads the original", "Job 12: (user) downloads the original"),
    ("ab cancelled the restore that waited for the next start", "(user) cancelled the restore that waited for the next start"),
    ("Job 12: ab puts the original back from \"/[0a1b2c3d]\" to \"/[4e5f6a7b].mkv\"", "Job 12: (user) puts the original back from \"/[0a1b2c3d]\" to \"/[4e5f6a7b].mkv\""),
    ("Restore by Someone.Else from the backup of 2027-01-01", "Restore by (user) from the backup of 2027-01-01"),
    ("Start: restored settings from the backup, as asked by ab", "Start: restored settings from the backup, as asked by (user)"),
    ("Already converted by MediaConverter 0.20.0", "Already converted by MediaConverter 0.20.0"),
    ("q 25 missed the mean by 0.42 and the 1% low by 1.3 on the whole file", "q 25 missed the mean by 0.42 and the 1% low by 1.3 on the whole file"),
    ("CQ raised by 2 to 27, bitrate lowered by 12.5%", "CQ raised by 2 to 27, bitrate lowered by 12.5%"),
    ("The sample was moved by the app and scored by libvmaf, frame by frame", "The sample was moved by the app and scored by libvmaf, frame by frame"),
    ("keeper said so, and Keeper2 did not", "(user) said so, and Keeper2 did not"),
    ("time=00:01:02.50 bitrate=1234.5kbits/s speed=1.2x at 24000/1001 fps", "time=00:01:02.50 bitrate=1234.5kbits/s speed=1.2x at 24000/1001 fps"),
    ("Slow answer: GET /api/status took 2.3 s", "Slow answer: GET /api/status took 2.3 s"),
    ("from 10.0.0.12 port 55012, then fe80::1c2b:3aff:fe4d:5e6f and ::1", "from (address) port 55012, then (address) and (address)"),
    ("Stream #0:0(eng): Video: hevc (Main 10), yuv420p10le(tv, bt709), 1920x1080", "Stream #0:0(eng): Video: hevc (Main 10), yuv420p10le(tv, bt709), 1920x1080"),
    ("      filename        : Harbour Lights - poster.jpg", "      filename        : (redacted)"),
    ("read /mnt/tank/Private Films/x.mkv failed", monitor.WITHHELD_PATH),
    ("see file:/mnt/tank/x.mkv", monitor.WITHHELD_PATH),
    ("wrote /[0a1b2c3d]/[4e5f6a7b]/[8c9d0e1f].mkv and /usr/bin/ffmpeg ran", "wrote /[0a1b2c3d]/[4e5f6a7b]/[8c9d0e1f].mkv and /usr/bin/ffmpeg ran"),
    ("fetched https://ghcr.io/v2/margucci/mediaconverter/manifests/latest", "fetched https://ghcr.io/v2/margucci/mediaconverter/manifests/latest"),
    ("fetched https://my-own-name.example.org/x?token=1", "fetched (address)"),
])
def test_the_stricter_pass_line_by_line(line, passed):
    """What it tests: one line through the pass that follows the ordinary redaction: account names where an account is named, addresses, tags that name content and unknown paths go; times, rates, routes, program words and coded paths stay."""
    strict = monitor.Strict(redact.Redactor(["/mnt/tank"], key=b"k" * 16), ["keeper", "ab"])
    assert strict.line(line) == passed


def test_a_number_after_by_stays_unless_it_is_an_accounts_name():
    """What it tests: the size of a miss stays readable in the monitoring log, while an account whose name is a number is still replaced where it acted."""
    strict = monitor.Strict(redact.Redactor(["/mnt/tank"], key=b"k" * 16), ["keeper", "12"])
    assert strict.line("the retry missed the 1% low by 0.8 and was raised by 2") == "the retry missed the 1% low by 0.8 and was raised by 2"
    assert strict.line("Issues dismissed by 12: 3") == "Issues dismissed by (user): 3"
    assert strict.line("Settings changed by keeper: paused=true") == "Settings changed by (user): paused=true"


def test_every_log_line_that_names_an_account_has_a_shape_the_pass_knows():
    """What it tests: the program's own source. Every log call that is given an account's name is written out here with a marker for that name; the line is then either left out whole or loses the marker in the stricter pass, with no account known to it. A new line in a shape the pass does not know fails here."""
    import ast
    import glob
    strict = monitor.Strict(redact.Redactor([], key=b"k" * 16), [])
    named = re.compile(r'\["username"\]|^(who|by)$|\.username\b|^name$|\busername\b')
    spec = re.compile(r"%(?:%|[-#0 +]*\d*(?:\.\d+)?[sdrfgi])")
    calls = 0
    for path in glob.glob(os.path.join(os.path.dirname(api.__file__), "*.py")):
        tree = ast.parse(open(path, encoding="utf-8").read())
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("info", "warning", "error", "exception")
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                continue
            given = [ast.unparse(arg) for arg in node.args[1:]]
            if not any(named.search(arg) for arg in given):
                continue
            calls += 1
            values = iter(given)

            def fill(match):
                if match.group(0) == "%%":
                    return "%"
                arg = next(values, "")
                marker = "zqxname" if named.search(arg) else "7" if match.group(0)[-1] in "dfgi" else "word"
                return repr(marker) if match.group(0)[-1] == "r" and marker == "zqxname" else marker
            message = spec.sub(fill, node.args[0].value)
            assert "zqxname" in message, message
            assert monitor.ACCOUNT.search(message) or "zqxname" not in strict.line(message), f"{os.path.basename(path)}: {message}"
    assert calls >= 28, calls
    for gone in ('Account set up: "username" is now keeper (admin)', "Signed in: keeper (admin) from 10.0.0.1", "Sign-in failed for 'x' from 10.0.0.1",
                 "User deleted: watcher by keeper", 'VC_RESET_ADMIN: the "username" account was reset', "Password changed: keeper"):
        assert monitor.ACCOUNT.search(gone), gone
