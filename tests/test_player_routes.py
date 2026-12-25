"""The side-by-side player's routes: who may use them, what they accept, and that nothing is left running.

What is tested: only operators and admins reach the player (a viewer is refused on every route,
also the ones that only read); a request names a job and never a path; positions must be finite
and inside the file; one player at a time for the whole app, and the page that lost it is told;
files that changed after the player was opened are not played. With a real server: ffmpeg is gone
when the page lets go of the stream, when a stream is not read for a while, and at shutdown.
Needs ffmpeg with libx264 on PATH. What each test checks is stated in its first line.
"""
import shutil
import socket
import subprocess
import threading
import time

import httpx
import pytest
import uvicorn

from conftest import ADMIN_NAME, ADMIN_PASSWORD, sign_in
from test_auth import member
from vc import auth, compare, config, log
from vc.tools import FFMPEG


def clip(path, seconds=6, size="320x180", noise=False):
    picture = f"testsrc2=s={size}:r=24:d={seconds}" + (",noise=alls=40:allf=t" if noise else "")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", picture, "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-g", "48", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", str(path)], check=True)


def finished(db, media, out, **more):
    """A finished conversion into the output folder, with both files in place: a job the player can open."""
    import os
    src, made = media / "Night Train" / "e01.mkv", out / "Night Train" / "e01.mkv"
    made.parent.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        clip(src, **more)
        shutil.copy(src, made)
    db.update_settings({"output_dir": str(out)})
    job_id = db.add_job(str(src), root=str(media), force=True)
    db.update_job(job_id, status="done", progress=1, output_path=str(made), output_size=os.path.getsize(made), finished=time.time(),
                  detail={"result": {"vmaf_mean": 96.1, "vmaf_p1": 93.0, "saving_pct": 40.0}, "original": {"replaced": False, "path": str(src)},
                          "lowest_moments": {"attempt": 1, "of": "every frame", "apart_seconds": 10, "moments": [{"seconds": 2.5, "frame": 60, "vmaf": 91.2}]}})
    return job_id


@pytest.fixture()
def ready(client, tmp_path):
    from vc import api
    c, media = client
    yield c, finished(api.db, media, tmp_path / "out"), media, tmp_path / "out"
    compare.player.close()


def test_the_role_rule_covers_every_player_route():
    """What it tests: reading routes are viewer-level by default; the player's are operator-level, whatever the method."""
    for method, path in (("POST", "/api/compare/3/open"), ("GET", "/api/compare/3/start"), ("GET", "/api/compare/3/stream"), ("GET", "/api/compare/3/still")):
        assert auth.required_role(method, path) == "operator", (method, path)
    assert auth.required_role("GET", "/api/jobs/3") == "viewer"


def test_a_viewer_is_refused_and_an_operator_is_not(ready):
    """What it tests: a viewer gets 403 on open, start, stream and still, and starts no process; an operator opens the player."""
    c, job_id, _, _ = ready
    viewer, operator = member(c, "watcher", "viewer"), member(c, "runner", "operator")
    session = c.post(f"/api/compare/{job_id}/open").json()["session"]
    for method, path in (("POST", "open"), ("GET", f"start?session={session}&t=1"), ("GET", f"stream?session={session}&t=1"), ("GET", f"still?session={session}&t=1&side=0")):
        res = viewer.request(method, f"/api/compare/{job_id}/{path}")
        assert res.status_code == 403, (path, res.status_code)
    assert compare.player.running() == 0
    assert viewer.get(f"/api/jobs/{job_id}").json()["compare"] == {"state": "ready"}, "a viewer still sees the job, without the button"
    assert operator.post(f"/api/compare/{job_id}/open").status_code == 200


def test_opening_gives_what_the_page_needs_and_no_path(ready):
    """What it tests: length, frame rate, sizes, sound and the moments come back; the moment's time lies inside its frame; no folder is named."""
    c, job_id, media, out = ready
    res = c.post(f"/api/compare/{job_id}/open")
    f = res.json()
    assert res.status_code == 200 and f["name"] == "e01.mkv" and f["fps"] == pytest.approx(24) and f["variable"] is False
    assert f["duration"] == pytest.approx(6, abs=0.2) and f["audio"] == {"original": True, "optimized": True}
    assert f["original"]["width"] == 320 and f["optimized"]["height"] == 180
    assert f["moments"] == [{"t": pytest.approx(60.25 / 24, abs=1e-3), "vmaf": 91.2, "frame": 60}]
    assert str(media) not in res.text and str(out) not in res.text
    at = c.get(f"/api/compare/{job_id}/start", params={"session": f["session"], "t": f["moments"][0]["t"]}).json()
    assert at["t"] == pytest.approx(60 / 24, abs=0.002) and at["apart"] is False and at["previous"] == pytest.approx(59 / 24, abs=0.002)


def test_a_stream_and_two_stills_come_from_the_job(ready):
    """What it tests: the stream is an MP4 that plays to the end of the file and leaves no process; each still is a PNG of the file's own size."""
    c, job_id, _, _ = ready
    session = c.post(f"/api/compare/{job_id}/open").json()["session"]
    at = c.get(f"/api/compare/{job_id}/start", params={"session": session, "t": 4.0}).json()
    res = c.get(f"/api/compare/{job_id}/stream", params={"session": session, "t": at["t"], "back": at["back"], "audio": 0})
    assert res.status_code == 200 and res.headers["content-type"] == "video/mp4" and res.headers["cache-control"] == "no-store"
    assert res.content[4:8] == b"ftyp" and len(res.content) > 20_000
    assert compare.player.running() == 0, "the stream's process ended with the stream"
    for side in (0, 1):
        still = c.get(f"/api/compare/{job_id}/still", params={"session": session, "side": side, "t": at["t"], "back": at["back"]})
        assert still.status_code == 200 and still.headers["content-type"] == "image/png" and still.content.startswith(b"\x89PNG")
        assert int.from_bytes(still.content[16:20], "big") == 320 and int.from_bytes(still.content[20:24], "big") == 180
    assert compare.player.running() == 0


@pytest.mark.parametrize("params, status", [
    ({"t": "nan"}, 400), ({"t": "inf"}, 400), ({"t": -1}, 400), ({"t": 1e9}, 400), ({"t": "soon"}, 422),
    ({"t": 1, "side": 2}, 400), ({"t": 1, "side": -1}, 400),
])
def test_numbers_outside_the_file_are_refused(ready, params, status):
    """What it tests: a position that is not a finite time inside the file, or a side that is not 0 or 1, starts nothing."""
    c, job_id, _, _ = ready
    session = c.post(f"/api/compare/{job_id}/open").json()["session"]
    routes = ("still",) if "side" in params else ("start", "stream", "still")
    for route in routes:
        assert c.get(f"/api/compare/{job_id}/{route}", params={"session": session, **params}).status_code == status, route
    assert compare.player.running() == 0


def test_a_request_names_a_job_and_nothing_else(ready):
    """What it tests: an unknown job is 404, a job with nothing to play is refused with the reason, and a path in the request is ignored."""
    from vc import api
    c, job_id, media, _ = ready
    assert c.post("/api/compare/999999/open").status_code == 404
    failed = api.db.add_job(str(media / "Night Train" / "e01.mkv"), root=str(media), force=True)
    api.db.update_job(failed, status="failed", message="Verification failed", detail={})
    res = c.post(f"/api/compare/{failed}/open")
    assert res.status_code == 409 and res.json()["code"] == "unavailable"
    session = c.post(f"/api/compare/{job_id}/open", params={"path": "/etc/passwd", "original": "/etc/passwd"}).json()["session"]
    res = c.get(f"/api/compare/{job_id}/still", params={"session": session, "side": 0, "t": 0, "path": "/etc/passwd", "file": "/etc/passwd"})
    assert res.status_code == 200 and res.content.startswith(b"\x89PNG"), "the job's own file was used"
    # a session of one job does not open another job's files
    other = finished(api.db, media, media.parent / "out")
    assert c.get(f"/api/compare/{other}/start", params={"session": session, "t": 0}).status_code == 409


def test_a_second_player_takes_over_and_the_first_is_told(ready):
    """What it tests: opening again gives a new session; the old one is refused with the code the page shows a message for; no session at all is refused too."""
    c, job_id, _, _ = ready
    first = c.post(f"/api/compare/{job_id}/open").json()["session"]
    assert c.get(f"/api/compare/{job_id}/start", params={"session": first, "t": 1}).status_code == 200
    second = c.post(f"/api/compare/{job_id}/open").json()["session"]
    assert second != first
    for route in ("start", "stream", "still"):
        res = c.get(f"/api/compare/{job_id}/{route}", params={"session": first, "t": 1})
        assert res.status_code == 409 and res.json()["code"] == "taken_over", route
        assert c.get(f"/api/compare/{job_id}/{route}", params={"t": 1}).status_code == 409, "no session"
    assert c.get(f"/api/compare/{job_id}/start", params={"session": second, "t": 1}).status_code == 200
    assert compare.player.running() == 0


def test_files_that_changed_after_opening_are_not_played(ready):
    """What it tests: the two files are checked again on every request: a changed output stops the player with the reason."""
    c, job_id, _, out = ready
    session = c.post(f"/api/compare/{job_id}/open").json()["session"]
    with open(out / "Night Train" / "e01.mkv", "ab") as fh:
        fh.write(b"appended")
    for route in ("start", "stream", "still"):
        res = c.get(f"/api/compare/{job_id}/{route}", params={"session": session, "t": 1})
        assert res.status_code == 409 and "changed" in res.json()["detail"], route
    assert c.get(f"/api/jobs/{job_id}").json()["compare"] == {"state": "unavailable", "reason": "The optimized file has changed since this job ran."}


def test_a_tool_error_in_the_log_is_tied_to_its_job(ready, monkeypatch, caplog):
    """What it tests: when ffmpeg fails and names the file, the log record begins with the job, so a redacted export removes the name."""
    from vc import api
    from vc.redact import Redactor
    c, job_id, media, _ = ready
    session = c.post(f"/api/compare/{job_id}/open").json()["session"]
    real = compare.still
    monkeypatch.setattr(compare, "still", lambda f, t, back, matrix="bt709": real({**f, "path": f["path"] + ".gone"}, t, back, matrix))
    with caplog.at_level("WARNING", logger="mediaconverter"):
        res = c.get(f"/api/compare/{job_id}/still", params={"session": session, "side": 0, "t": 1})
    assert res.status_code == 500 and "Night Train" not in res.text, "the answer names no file"
    record = next(r.getMessage() for r in caplog.records if "got no picture" in r.getMessage())
    assert record.startswith(f"Job {job_id}: ") and "e01.mkv.gone" in record, record
    job = api.db.get_job(job_id)
    line = f"2026-12-25 12:00:00+0000 WARNING {record}"
    cleaned = Redactor([str(media)]).log(line, {job_id: [job["path"], job["output_path"], job["root"]]})
    assert "Night Train" not in cleaned and "e01" not in cleaned, cleaned


# with a real server: what happens to ffmpeg --------------------------------------------------------
@pytest.fixture()
def live(tmp_path, monkeypatch):
    """The app on a real port, an admin signed in, and a job whose stream is far larger than any buffer on the way."""
    from vc import api
    media = tmp_path / "media"
    (media / "Night Train").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(media)])
    monkeypatch.setattr(auth, "throttle", auth.Throttle())
    monkeypatch.delenv("VC_RESET_ADMIN", raising=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    api.db.update_settings({"paused": True})
    c = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60)
    assert sign_in(c, password=auth.DEFAULT_PASSWORD).status_code == 200
    assert c.post("/api/auth/password", json={"current": auth.DEFAULT_PASSWORD, "new": ADMIN_PASSWORD, "username": ADMIN_NAME}).status_code == 200
    job_id = finished(api.db, media, tmp_path / "out", seconds=60, size="640x360", noise=True)
    yield c, job_id, server
    c.close()
    server.should_exit = True
    thread.join(timeout=20)
    for handler in list(log.log.handlers):
        log.log.removeHandler(handler)
        handler.close()


def gone(within=10.0):
    """Whether every process of the player has ended within the time given."""
    until = time.monotonic() + within
    while time.monotonic() < until:
        if compare.player.running() == 0:
            return True
        time.sleep(0.1)
    return False


def begin(c, job_id):
    session = c.post(f"/api/compare/{job_id}/open").json()["session"]
    at = c.get(f"/api/compare/{job_id}/start", params={"session": session, "t": 0}).json()
    return session, {"session": session, "t": at["t"], "back": at["back"], "audio": 0}


def test_ffmpeg_ends_when_the_page_lets_go_of_the_stream(live):
    """What it tests: a page reads the start of the stream and closes the connection: ffmpeg was running, and is gone within seconds."""
    c, job_id, _ = live
    _, params = begin(c, job_id)
    with c.stream("GET", f"/api/compare/{job_id}/stream", params=params) as res:
        assert res.status_code == 200
        reading = res.iter_bytes()   # kept: letting go of the iterator would close the connection by itself
        assert next(reading)[4:8] == b"ftyp"
        time.sleep(1.0)
        assert compare.player.running() == 1, "held back by the unread connection, the stream is still being made"
    assert gone(), "the connection closed and ffmpeg is still running"


def test_a_stream_nobody_reads_is_stopped(live, monkeypatch):
    """What it tests: the connection stays open but is not read (a paused page): after the idle time ffmpeg is stopped."""
    c, job_id, _ = live
    monkeypatch.setattr(compare, "IDLE", 1.5)
    _, params = begin(c, job_id)
    with c.stream("GET", f"/api/compare/{job_id}/stream", params=params) as res:
        reading = res.iter_bytes()   # kept, so the connection stays open
        next(reading)
        assert compare.player.running() == 1
        assert gone(12), "an unread stream kept its ffmpeg"


def test_a_second_page_stops_the_first_ones_stream(live):
    """What it tests: while one page plays, another opens the player: the first stream's ffmpeg ends without the first page doing anything."""
    c, job_id, _ = live
    _, params = begin(c, job_id)
    with c.stream("GET", f"/api/compare/{job_id}/stream", params=params) as res:
        reading = res.iter_bytes()   # kept, so the connection stays open
        next(reading)
        assert compare.player.running() == 1
        assert c.post(f"/api/compare/{job_id}/open").status_code == 200
        assert gone(), "the stream of the page that lost the player kept running"


def test_nothing_of_the_player_outlives_the_app(live):
    """What it tests: the app shuts down while a stream is being made: its ffmpeg is stopped."""
    c, job_id, server = live
    _, params = begin(c, job_id)
    with c.stream("GET", f"/api/compare/{job_id}/stream", params=params) as res:
        reading = res.iter_bytes()   # kept, so the connection stays open
        next(reading)
        assert compare.player.running() == 1
        compare.player.close()   # what the app's shutdown calls (api.lifespan)
        assert gone(5)
