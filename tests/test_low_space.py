"""Low space protection: no new file starts while a place the app writes to has less free space than the limit (vc/storage.py).

What is tested: it is off by default; with a limit the check names the place that is short,
looking at the folders the present output handling writes to; the queue manager then starts
nothing, says so in the status the page reads and in the log, and goes on by itself when there
is room again.
"""
from vc import api, config, storage

def space(monkeypatch, free_by_path, other=500 * storage.GIB):
    """Say how much is free where. Every folder counts as a filesystem of its own, as datasets are."""
    monkeypatch.setattr(storage, "_free", lambda path: next((v for k, v in free_by_path.items() if str(path).startswith(str(k))), other))
    monkeypatch.setattr(storage, "_device", lambda path: str(path))


def test_it_is_off_by_default(stored, monkeypatch):
    c, media, backup = stored
    space(monkeypatch, {}, other=0)
    assert config.DEFAULTS["min_free_gb"] == 0 and storage.low_space(api.db.settings()) is None


def test_it_names_the_place_that_is_short_for_the_output_handling_in_use(stored, tmp_path, monkeypatch):
    c, media, backup = stored
    assert c.put("/api/settings", json={"min_free_gb": 50}).status_code == 200
    space(monkeypatch, {backup: 10 * storage.GIB})
    short = storage.low_space(api.db.settings())
    assert short == {"path": str(backup), "free": 10 * storage.GIB, "limit": 50 * storage.GIB}
    space(monkeypatch, {media: 49 * storage.GIB})
    assert storage.low_space(api.db.settings())["path"] == str(media), "replace mode writes the new file beside the original"
    space(monkeypatch, {config.TEMP_DIR: 1 * storage.GIB})
    assert storage.low_space(api.db.settings())["path"].startswith(config.DATA_DIR), "the work folder counts in every mode"
    # Output-folder mode: the output folder counts; the backup folder and the library do not.
    space(monkeypatch, {backup: 1, media: 1})
    assert c.put("/api/settings", json={"output_mode": "directory"}).status_code == 200
    assert storage.low_space(api.db.settings()) is None
    space(monkeypatch, {tmp_path / "store": 20 * storage.GIB})
    assert storage.low_space(api.db.settings())["path"] == str(tmp_path / "store")
    space(monkeypatch, {tmp_path / "store": 50 * storage.GIB})
    assert storage.low_space(api.db.settings()) is None, "exactly the limit is enough"


def test_the_queue_holds_new_files_says_so_and_goes_on_by_itself(stored, monkeypatch):
    c, media, backup = stored
    assert c.put("/api/settings", json={"min_free_gb": 50}).status_code == 200
    settings = api.db.settings()
    space(monkeypatch, {}, other=5 * storage.GIB)
    assert api.manager._short_of_space(settings) is True
    held = c.get("/api/status").json()["low_space"]
    assert held["free"] == 5 * storage.GIB and held["limit"] == 50 * storage.GIB
    space(monkeypatch, {}, other=80 * storage.GIB)
    assert api.manager._short_of_space(settings) is False and c.get("/api/status").json()["low_space"] is None
    text = "\n".join(open(f, errors="replace").read() for f in api.log.files())
    assert text.count("Low space:") == 2 and "below the limit of 50 GB" in text and "the queue goes on" in text


def test_no_file_is_claimed_while_space_is_short(stored, monkeypatch):
    """The manager's loop itself: a waiting file stays queued while space is short and is taken once there is room."""
    import time
    c, media, backup = stored
    film = media / "Night Train" / "Episode 01.mkv"
    film.write_bytes(b"v" * 100)
    assert c.put("/api/settings", json={"min_free_gb": 50}).status_code == 200
    space(monkeypatch, {}, other=5 * storage.GIB)
    started = []
    monkeypatch.setattr(api.manager, "_run_job", lambda job, settings, cancel: started.append(job["id"]))
    assert c.post("/api/jobs", json={"paths": [str(film)]}).json()["added"] == 1
    assert c.put("/api/settings", json={"paused": False}).status_code == 200
    time.sleep(2.5)
    assert started == [] and api.manager.low_space is not None
    space(monkeypatch, {}, other=80 * storage.GIB)
    for _ in range(50):
        if started:
            break
        time.sleep(0.1)
    assert len(started) == 1 and api.manager.low_space is None
