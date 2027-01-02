"""The app pauses the queue itself when a file failed for something the next file would meet too, and says why.

What is tested: vc/serious.py, the setting `pause_on_serious_error` (on unless switched off) and the notice
on the Queue page. The owner asked for a way to pause the queue "in case of a serious error"; the three
kinds were put to them and are held here:

  * a single failed file pauses nothing
  * storage: the output folder, the backup folder for originals or the folder for temporary files is
    missing, or (Replace original) the folder of the failed file cannot be written to
  * encoder: the graphics card's encoder that worked at the start fails three test encodes in a row, or no
    working encoder is left; an installation that encodes on the CPU tests nothing
  * repeat: the last three files that ended all failed for the same reason; files that were deleted while
    they waited, Test bench runs and cancelled files do not count, and the count starts anew when the
    queue goes on
  * the pause is the page's "Pause queue" and nothing more: the reason is kept, shown while the queue
    stands, and forgotten when somebody resumes; a pause that stands already keeps its first reason
  * with the setting off the app pauses nothing
  * the worker asks after every file that ended, and a fault in that check never stops the queue

Nothing here runs an encode: jobs are written as the pipeline leaves them. Every name is made up.
What each test checks is stated in its first line.
"""
import os
import re
import threading
import time

import pytest

from vc import api, config, hardware, learn, serious, worker

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()


@pytest.fixture()
def running(client, tmp_path):
    """An installation whose queue runs, with an output folder that is there."""
    c, media = client
    out = tmp_path / "out"
    out.mkdir()
    os.makedirs(config.TEMP_DIR, exist_ok=True)
    api.db.update_settings({"paused": False, "output_mode": "directory", "output_dir": str(out), "hardware": "cpu"})
    return c, media, out


def ended(media, name, status="failed", message="Verification failed: frame count differs", kind="convert", at=None):
    """A job as the pipeline leaves it when it has ended."""
    path = media / "Night Train" / name
    path.write_bytes(b"x" * 100)
    job_id = api.db.add_job(str(path), root=str(media))
    api.db.update_job(job_id, status=status, message=message, finished=at or time.time(), kind=kind)
    return job_id


def test_a_single_failed_file_pauses_nothing(running):
    """What it tests: one failed file, with storage and encoder in order, leaves the queue running and writes no reason."""
    c, media, _ = running
    job = ended(media, "Episode 01.mkv")
    assert serious.after(api.db, job) == ""
    assert api.db.settings()["paused"] is False and api.db.meta(serious.NOTE) is None
    assert c.get("/api/status").json()["pause"] is None


def test_a_missing_output_folder_pauses_the_queue_and_the_page_is_told_why(running, caplog):
    """What it tests: the output folder is gone when a file fails: the queue is paused, the status carries who, which kind, the text and the time, and the log line quotes the path so a redacted export can replace it."""
    c, media, out = running
    out.rmdir()
    job = ended(media, "Episode 01.mkv", message="The output folder does not exist.")
    before = time.time()
    with caplog.at_level("ERROR", logger="mediaconverter"):
        # A folder that is not there yet but can be created on the storage passes, as it does before every file.
        api.db.update_settings({"output_dir": str(out / "deeper" / "still")})
        assert serious.after(api.db, job) == "", "a folder that can be created on mounted storage is no problem"
        api.db.update_settings({"output_dir": "not a full path"})
        assert serious.after(api.db, job) == "storage"
    assert api.db.settings()["paused"] is True
    told = c.get("/api/status").json()["pause"]
    assert told["by"] == "app" and told["kind"] == "storage" and told["label"] == serious.KINDS["storage"] and told["at"] >= before - 1
    assert "output folder" in told["text"]
    line = [r.getMessage() for r in caplog.records if "Queue paused by the app" in r.getMessage()]
    assert len(line) == 1 and f"job {job} failed" in line[0] and "No new file starts" in line[0]


def test_a_missing_backup_folder_and_a_missing_temp_folder_pause_too(running, tmp_path, monkeypatch):
    """What it tests: in Replace original mode a backup folder that is gone pauses the queue, and so does a missing folder for temporary files; the log quotes each path."""
    c, media, _ = running
    job = ended(media, "Episode 01.mkv")
    gone = tmp_path / "backups-gone"
    api.db.update_settings({"output_mode": "replace", "backup_dir": str(gone)})
    found = serious.storage_problem(api.db.settings(), api.db.get_job(job))
    assert found and found[1] == str(gone) and "backup folder" in found[0]
    assert serious.after(api.db, job) == "storage" and api.db.meta(serious.NOTE)["kind"] == "storage"
    # Resumed, with the backup folder put right: now the temp folder is away.
    gone.mkdir()
    api.db.update_settings({"paused": False})
    serious.follow(api.db, api.db.settings())
    assert serious.storage_problem(api.db.settings(), api.db.get_job(job)) is None
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "no-temp"))
    found = serious.storage_problem(api.db.settings(), api.db.get_job(job))
    assert found == (f"The folder for temporary files is missing: {tmp_path / 'no-temp'}", str(tmp_path / "no-temp"))
    assert serious.after(api.db, job) == "storage"


def test_a_library_folder_that_cannot_be_written_to_pauses_in_replace_mode_only(running, monkeypatch):
    """What it tests: with Replace original and no backup folder the new file is written beside the original: when that folder takes no files the queue is paused; a folder that is gone is left to the rule for files that are gone; in output-folder mode the library is never judged."""
    c, media, _ = running
    job = ended(media, "Episode 01.mkv")
    home = str(media / "Night Train")
    real = os.access
    monkeypatch.setattr(serious.os, "access", lambda path, mode: False if str(path) == home else real(path, mode))
    assert serious.storage_problem(api.db.settings(), api.db.get_job(job)) is None, "output-folder mode writes nothing to the library"
    api.db.update_settings({"output_mode": "replace", "backup_dir": ""})
    assert serious.storage_problem(api.db.settings(), api.db.get_job(job)) == (f"The library folder cannot be written to: {home}", home)
    assert serious.storage_problem(api.db.settings(), {**api.db.get_job(job), "path": str(media / "Gone" / "Episode 02.mkv")}) is None
    assert serious.storage_problem(api.db.settings(), {**api.db.get_job(job), "kind": "test"}) is None, "a Test bench run replaces nothing"
    assert serious.after(api.db, job) == "storage" and home in api.db.meta(serious.NOTE)["text"]


def test_an_encoder_that_stopped_working_pauses_after_three_failed_test_encodes(running, monkeypatch):
    """What it tests: a graphics card's encoder that worked at the start is tested again after a failed file: three failures in a row pause the queue with the encoder's own last line; one success among them does not; the tests are spaced; a CPU installation tests nothing."""
    c, media, _ = running
    job = ended(media, "Episode 01.mkv")
    tests, waits = [], []

    def never(name):
        tests.append(name)
        return False, "Cannot load libnvidia-encode.so.1"
    monkeypatch.setattr(hardware, "test_encoder", never)
    # CPU only: nothing to test, nothing paused.
    monkeypatch.setattr(hardware, "pick_encoders", lambda codec, preference="auto": ["libx265"])
    assert serious.after(api.db, job, wait=waits.append) == "" and tests == [] and waits == []
    monkeypatch.setattr(hardware, "pick_encoders", lambda codec, preference="auto": ["hevc_nvenc", "libx265"])
    # The second test encode works: the card was only busy.
    answers = iter([(False, "out of memory"), (True, "")])
    monkeypatch.setattr(hardware, "test_encoder", lambda name: next(answers))
    assert serious.after(api.db, job, wait=waits.append) == "" and waits == [serious.GPU_WAIT] and api.db.settings()["paused"] is False
    monkeypatch.setattr(hardware, "test_encoder", never)
    waits.clear()
    assert serious.after(api.db, job, wait=waits.append) == "encoder"
    assert tests == ["hevc_nvenc"] * serious.GPU_TRIES == ["hevc_nvenc"] * 3 and waits == [serious.GPU_WAIT] * 2
    note = api.db.meta(serious.NOTE)
    assert note["kind"] == "encoder" and "Cannot load libnvidia-encode.so.1" in note["text"] and "3 times in a row" in note["text"]
    assert api.db.settings()["paused"] is True


def test_no_working_encoder_at_all_pauses_and_a_deleted_file_asks_nothing_of_the_card(running, monkeypatch):
    """What it tests: when no encoder for the chosen codec is left the queue is paused at the first failed file; a file that failed because it was deleted starts no test encode."""
    c, media, _ = running
    tested = []
    monkeypatch.setattr(hardware, "test_encoder", lambda name: tested.append(name) or (False, "gone"))
    monkeypatch.setattr(hardware, "pick_encoders", lambda codec, preference="auto": ["hevc_nvenc"])
    gone = ended(media, "Episode 01.mkv", message="Source file no longer exists")
    assert learn.reason(api.db.get_job(gone)) == "Source file gone"
    assert serious.after(api.db, gone, wait=lambda s: None) == "" and tested == []
    monkeypatch.setattr(hardware, "pick_encoders", lambda codec, preference="auto": [])
    job = ended(media, "Episode 02.mkv", message="no working HEVC encoder was found on this system")
    assert serious.after(api.db, job, wait=lambda s: None) == "encoder"
    assert api.db.meta(serious.NOTE)["text"] == "No working HEVC encoder is left on this system."


def test_three_files_in_a_row_failing_for_the_same_reason_pause_the_queue(running):
    """What it tests: two failures pause nothing, the third for the same reason does, and the text names the reason and the three job numbers."""
    c, media, _ = running
    now = time.time()
    first = ended(media, "Episode 01.mkv", at=now - 30)
    second = ended(media, "Episode 02.mkv", at=now - 20)
    assert serious.after(api.db, second) == "" and serious.repeated(api.db) is None
    third = ended(media, "Episode 03.mkv", at=now - 10)
    assert serious.repeated(api.db) == ("Verification failed", [first, second, third])
    assert serious.after(api.db, third) == "repeat"
    note = api.db.meta(serious.NOTE)
    assert note["text"] == f"The last 3 files all failed for the same reason (Verification failed): jobs {first}, {second}, {third}."
    assert api.db.settings()["paused"] is True and serious.IN_A_ROW == 3


@pytest.mark.parametrize("between", [
    dict(status="done", message=""),
    dict(status="skipped", message="Predicted saving 3% is below the 10% threshold"),
    dict(status="failed", message="the samples never reached the quality target"),
])
def test_a_file_that_ended_another_way_breaks_the_row(running, between):
    """What it tests: a converted file, a kept original or a failure for another reason among the last three means the files did not fail alike: no pause."""
    c, media, _ = running
    now = time.time()
    ended(media, "Episode 01.mkv", at=now - 30)
    ended(media, "Episode 02.mkv", at=now - 20, **between)
    last = ended(media, "Episode 03.mkv", at=now - 10)
    assert serious.repeated(api.db) is None and serious.after(api.db, last) == "" and api.db.settings()["paused"] is False


def test_deleted_files_test_runs_and_cancelled_files_do_not_count(running):
    """What it tests: three files in a row that were deleted while they waited pause nothing (a deleted folder fails each of its files that way); Test bench runs and cancelled files are passed over when the last three are looked for."""
    c, media, _ = running
    now = time.time()
    gone = [ended(media, f"Episode 0{n}.mkv", message="Source file no longer exists", at=now - 100 + n) for n in (1, 2, 3)]
    assert serious.repeated(api.db) is None and serious.after(api.db, gone[-1]) == ""
    assert {"Source file gone", "Source changed during conversion"} == set(serious.NOT_COUNTED) <= {label for _, _, label in learn.CATEGORIES}
    # Two real failures, then a failed Test bench run and a cancelled file: still two.
    a = ended(media, "Episode 04.mkv", at=now - 50)
    b = ended(media, "Episode 05.mkv", at=now - 40)
    ended(media, "Episode 06.mkv", at=now - 30, kind="test")
    ended(media, "Episode 07.mkv", at=now - 20, status="cancelled", message="Cancelled")
    assert serious.repeated(api.db) is None
    assert serious.after(api.db, ended(media, "Episode 08.mkv", at=now - 15, kind="test")) == "", "a Test bench run never pauses the queue"
    c3 = ended(media, "Episode 09.mkv", at=now - 10)
    assert serious.repeated(api.db) == ("Verification failed", [a, b, c3])


def test_failures_no_rule_names_are_compared_by_their_own_text(running):
    """What it tests: three failures filed as plain "Error" count as the same only when their texts agree once numbers and quoted names are taken out."""
    c, media, _ = running
    now = time.time()
    for n, text in enumerate(('internal error: KeyError("a")', "ffmpeg exited with code 187 while writing", "the disk answered slowly")):
        ended(media, f"Episode 0{n}.mkv", message=text, at=now - 90 + n)
    assert serious.repeated(api.db) is None
    jobs = [ended(media, f"Episode 1{n}.mkv", message=f'ffmpeg exited with code {n + 1} while writing "Episode 1{n}.mkv"', at=now - 50 + n) for n in range(3)]
    assert serious.repeated(api.db) == ("Error", jobs)


def test_the_count_starts_anew_when_the_queue_goes_on(running):
    """What it tests: after a pause for three alike failures somebody resumes: the reason is forgotten, the status shows none, and one more failure of that kind does not pause again; it takes three new ones."""
    c, media, _ = running
    now = time.time()
    for n in (1, 2, 3):
        last = ended(media, f"Episode 0{n}.mkv", at=now - 60 + n)
    assert serious.after(api.db, last) == "repeat"
    serious.follow(api.db, api.db.settings())
    assert api.db.meta(serious.NOTE) is not None, "while the queue stands the reason stays"
    assert c.put("/api/settings", json={"paused": False}).status_code == 200
    serious.follow(api.db, api.db.settings())
    assert api.db.meta(serious.NOTE) is None and api.db.meta(serious.SINCE) >= now and c.get("/api/status").json()["pause"] is None
    time.sleep(0.02)
    again = ended(media, "Episode 04.mkv")
    assert serious.after(api.db, again) == "" and api.db.settings()["paused"] is False
    ended(media, "Episode 05.mkv")
    assert serious.after(api.db, ended(media, "Episode 06.mkv")) == "repeat"


def test_a_pause_that_stands_keeps_its_first_reason_and_a_persons_pause_has_none(running):
    """What it tests: when the queue is paused already, by a person or by an earlier reason, nothing is written over it; a pause somebody pressed shows no reason on the page."""
    c, media, _ = running
    assert c.put("/api/settings", json={"paused": True}).status_code == 200
    assert c.get("/api/status").json()["pause"] is None
    api.db.update_settings({"output_dir": "not a full path"})
    job = ended(media, "Episode 01.mkv")
    assert serious.after(api.db, job) == "" and api.db.meta(serious.NOTE) is None, "a paused queue is not paused again"
    assert serious.pause(api.db, "app", "storage", "first") is False
    api.db.update_settings({"paused": False})
    assert serious.pause(api.db, "app", "storage", "first") is True
    assert serious.pause(api.db, "monitor", "remote", "second") is False and api.db.meta(serious.NOTE)["text"] == "first"
    # A reason that was left behind is not shown once the queue runs, and the loop forgets it.
    api.db.update_settings({"paused": False})
    assert serious.note(api.db, api.db.settings()) is None
    serious.follow(api.db, api.db.settings())
    assert api.db.meta(serious.NOTE) is None


def test_with_the_setting_off_the_app_pauses_nothing(running):
    """What it tests: `pause_on_serious_error` is on in a new installation and is a plain true-or-false setting; switched off, neither missing storage nor three alike failures pause the queue."""
    c, media, _ = running
    assert config.DEFAULTS["pause_on_serious_error"] is True and c.get("/api/settings").json()["pause_on_serious_error"] is True
    assert c.put("/api/settings", json={"pause_on_serious_error": "perhaps"}).status_code == 400
    assert c.put("/api/settings", json={"pause_on_serious_error": False}).status_code == 200
    api.db.update_settings({"output_dir": "not a full path"})
    for n in (1, 2, 3):
        job = ended(media, f"Episode 0{n}.mkv")
        assert serious.after(api.db, job) == ""
    assert api.db.settings()["paused"] is False and api.db.meta(serious.NOTE) is None


def test_the_worker_asks_after_every_file_and_survives_a_fault_in_the_check(running, monkeypatch):
    """What it tests: when a file ends in the worker, the check runs for it once the file is out of the running list; the worker's loop forgets the reason of a queue that goes on; an exception in the check is logged and the worker goes on."""
    c, media, _ = running
    path = media / "Night Train" / "Episode 01.mkv"
    path.write_bytes(b"x" * 100)
    job = api.db.get_job(api.db.add_job(str(path), root=str(media)))

    class Fails:
        def __init__(self, db, job, settings, cancel, stages=None):
            self.db, self.job, self.work = db, job, None

        def run(self):
            self.db.update_job(self.job["id"], status="failed", message="The output folder does not exist.", finished=time.time())
    monkeypatch.setattr(worker, "Pipeline", Fails)
    api.db.update_settings({"output_dir": "not a full path"})
    seen = []
    real = serious.after
    monkeypatch.setattr(serious, "after", lambda db, job_id, wait=None: seen.append((job_id, list(api.manager.running_ids()))) or real(db, job_id, wait=lambda s: None))
    api.manager._run_job(job, api.db.settings(), threading.Event())
    assert seen == [(job["id"], [])] and api.db.settings()["paused"] is True and api.db.meta(serious.NOTE)["by"] == "app"

    def broken(db, job_id, wait=None):
        raise RuntimeError("made up")
    monkeypatch.setattr(serious, "after", broken)
    api.manager._run_job(job, api.db.settings(), threading.Event())   # must not raise
    source = open(worker.__file__, encoding="utf-8").read()
    assert "serious.follow(self.db, settings)" in source and "serious.after(self.db, job[\"id\"], wait=self._stop.wait)" in source
    assert "if not self._stop.is_set():" in source.split("serious.after(self.db")[0][-400:], "a shutdown is no failure: nothing is asked then"


def test_the_page_offers_the_setting_and_draws_the_reason_as_text():
    """What it tests: the setting has its field, its short line and its place under Settings > General; the Queue page draws the notice from the status, red for the app's pause and yellow for the agent's, with the reason as text and a Resume button for Operators."""
    assert re.search(r'\["pause_on_serious_error", "Pause the queue at a serious error", "checkbox", null, "A single failed file never pauses the queue', PAGE)
    assert re.search(r"pause_on_serious_error: \[\"[^\"]+\"\]", PAGE)
    assert '["Safeguard", ["pause_on_serious_error"]]' in PAGE.split('id: "common"')[1].split('id: "quality"')[0]
    assert "if (st.pause) out.push(pauseNotice(st));" in PAGE
    notice = PAGE.split("function pauseNotice(st) {")[1].split("\n}\n")[0]
    assert '`st ${remote ? "skip" : "bad"} notice`' in notice and 'id: "pause-reason"' in notice
    assert "innerHTML" not in notice and 'h("span", { id: "pause-text" }, remote ? `Reason given: ${p.text}` : p.text)' in notice
    assert 'need: "operator"' in notice and 'api("/settings", "PUT", { paused: false })' in notice
