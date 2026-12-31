"""A sample trial that finds the graphics card full waits for other work to end and runs again; it is not a verdict on the file.

What is tested: a search, a full encode and a verification of three files share one graphics card. On a card
with little memory a sample trial that starts while the other two hold most of it ends with "out of memory".
That says nothing about the file, yet the configuration was dropped for good: a file whose other
configuration saved too little was then kept as "no setting would save enough" and never tried again, and a
file that lost every configuration failed. Now the trial waits until a step of another file has ended and
runs again, up to three times; the error never sends the job to the per-sample method (which needs more of
the card); and while a configuration stays unmeasured for this reason the file is not kept for its saving
but fails, listed under Issues, so that it can be retried. No graphics card is used: the error is put in
the place of the tool. What each test checks is stated in its first line.
"""
import threading
import time

import pytest

from vc import config, issues, learn, quality, tools
from vc.pipeline import Failed, Pipeline, Skip
from vc.worker import Manager

FULL = tools.ToolError("ffmpeg exited with code 187", "[hevc_nvenc @ 0x5] CreateInputBuffer failed: out of memory (10)\nError while filtering: Cannot allocate memory")
OTHER = tools.ToolError("ffmpeg exited with code 1", "[hevc_nvenc @ 0x5] No capable devices found")
RESULT = ([95.0, 96.0], 1000, {})


def trial(monkeypatch, outcomes, state):
    """Run one trial whose inner runs end as `outcomes` says, in turn. Returns the result and how often it ran."""
    runs = []

    def inner(*args, **kwargs):
        runs.append(1)
        outcome = outcomes[min(len(runs), len(outcomes)) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(quality, "_trial", inner)
    try:
        return quality.run_trial([], None, 26, None, "", {}, state=state), len(runs)
    except tools.ToolError as exc:
        return exc, len(runs)


def test_the_card_being_full_is_told_from_other_errors():
    """What it tests: the encoder's and the decoder's "out of memory" are recognised; another encoder error, the host's own memory message and other errors are not."""
    assert tools.out_of_video_memory(FULL)
    assert tools.out_of_video_memory(tools.ToolError("x", "CUDA_ERROR_OUT_OF_MEMORY: out of memory"))
    assert tools.out_of_video_memory(tools.ToolError("x", "OpenEncodeSessionEx failed: out of memory (10)"))
    assert not tools.out_of_video_memory(OTHER)
    assert not tools.out_of_video_memory(tools.ToolError("x", "Error while filtering: Cannot allocate memory"))
    assert not tools.out_of_video_memory(ValueError("out of memory"))


def test_the_trial_runs_again_after_the_wait(monkeypatch):
    """What it tests: two runs find the card full, the wait says go on each time, and the third run's result is returned."""
    asked = []
    result, runs = trial(monkeypatch, [FULL, FULL, RESULT], {"on_memory": lambda attempt, exc: asked.append(attempt) or True})
    assert result == RESULT and runs == 3 and asked == [1, 2]


def test_the_error_stands_when_waiting_would_free_nothing(monkeypatch):
    """What it tests: when the wait says no (this file is alone on the card), or nobody can be asked, the trial ends with the error after one run."""
    result, runs = trial(monkeypatch, [FULL, RESULT], {"on_memory": lambda attempt, exc: False})
    assert result is FULL and runs == 1
    result, runs = trial(monkeypatch, [FULL, RESULT], {})
    assert result is FULL and runs == 1


def test_a_trial_is_run_again_three_times_at_most(monkeypatch):
    """What it tests: a card that stays full ends the trial after the first run and three more."""
    asked = []
    result, runs = trial(monkeypatch, [FULL], {"on_memory": lambda attempt, exc: asked.append(attempt) or True})
    assert result is FULL and runs == 1 + quality.MEMORY_RETRIES == 4 and asked == [1, 2, 3]


def test_another_error_is_not_waited_for(monkeypatch):
    """What it tests: an encoder error of another kind is raised at once and the wait is never asked."""
    asked = []
    result, runs = trial(monkeypatch, [OTHER, RESULT], {"on_memory": lambda attempt, exc: asked.append(attempt) or True})
    assert result is OTHER and runs == 1 and not asked


def test_a_full_card_does_not_send_the_job_to_the_per_sample_method(monkeypatch):
    """What it tests: "out of memory" in the one-process method is raised as it is: the method stays, no fallback is noted, the per-sample method does not run."""
    def full(*args, **kwargs):
        raise FULL

    def never(*args, **kwargs):
        raise AssertionError("the per-sample method must not run")

    monkeypatch.setattr(quality, "_trial_combined", full)
    monkeypatch.setattr(quality, "_trial_separate", never)
    told, state = [], {"method": "combined"}
    state["on_fallback"] = told.append
    with pytest.raises(tools.ToolError):
        quality.run_trial([quality.Sample("a.mkv", 0.0, 10, 90)], None, 26, None, "", {}, state=state)
    assert state["method"] == "combined" and "fallback" not in state and not told


def test_another_error_still_sends_the_job_to_the_per_sample_method(monkeypatch):
    """What it tests: an encoder error that is not about memory gives up the one-process method as before."""
    def broken(*args, **kwargs):
        raise OTHER

    monkeypatch.setattr(quality, "_trial_combined", broken)
    monkeypatch.setattr(quality, "_trial_separate", lambda *a, **k: RESULT)
    state = {"method": "combined"}
    assert quality.run_trial([quality.Sample("a.mkv", 0.0, 10, 90)], None, 26, None, "", {}, state=state) == RESULT
    assert state["method"] == "separate" and "No capable devices" in state["fallback"]


def test_a_full_card_in_the_per_sample_method_does_not_recount_the_samples(monkeypatch):
    """What it tests: the per-sample method raises "out of memory" without counting the samples' pictures again, which only an empty sample calls for."""
    def full(*args, **kwargs):
        raise FULL

    def never(*args, **kwargs):
        raise AssertionError("the samples must not be counted again")

    monkeypatch.setattr(quality, "_trial_separate", full)
    monkeypatch.setattr(quality, "recount_samples", never)
    with pytest.raises(tools.ToolError):
        quality.run_trial([quality.Sample("a.mkv", 0.0, 10, 90)], None, 26, None, "", {}, state={"method": "separate"})


# The wait itself: the job manager knows which files are at a step that uses the card ----------------

@pytest.fixture()
def setup(tmp_path, monkeypatch):
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    db = Database()
    return db, Manager(db), tmp_path


def running(manager, job_id, stage):
    manager._running[job_id] = threading.Event()
    manager._stage[job_id] = stage
    return manager._running[job_id]


def test_alone_on_the_card_there_is_nothing_to_wait_for(setup):
    """What it tests: with no other file searching, encoding or being verified the wait returns at once with "nothing to wait for"; a file that only stands in line does not count."""
    _, manager, _ = setup
    cancel = running(manager, 1, "search")
    assert manager.wait_for_other_work(1, cancel) is None
    running(manager, 2, "encode_wait")
    running(manager, 3, "verify_wait")
    began = time.time()
    assert manager.wait_for_other_work(1, cancel) is None and time.time() - began < 0.4


def test_the_wait_ends_when_another_files_step_ends(setup):
    """What it tests: beside an encode and a verification the wait holds, and returns the seconds waited once the verification is over."""
    _, manager, _ = setup
    cancel = running(manager, 1, "search")
    running(manager, 2, "encode")
    running(manager, 3, "verify")
    threading.Timer(0.7, lambda: manager.leave_verify(3)).start()
    waited = manager.wait_for_other_work(1, cancel, limit=10)
    assert waited is not None and 0.5 <= waited < 3


def test_the_wait_ends_when_the_other_file_is_gone(setup):
    """What it tests: a file beside it that ends altogether (failed, cancelled) ends the wait too."""
    _, manager, _ = setup
    cancel = running(manager, 1, "search")
    running(manager, 2, "encode")

    def gone():
        with manager._lock:
            manager._running.pop(2)
            manager._stage.pop(2)

    threading.Timer(0.6, gone).start()
    assert manager.wait_for_other_work(1, cancel, limit=10) is not None


def test_two_searching_files_do_not_wait_on_each_other(setup):
    """What it tests: a file that already waits for video memory holds nothing on the card, so a second file is told to run again at once instead of waiting for it; the first one's wait ends when the second leaves its search."""
    _, manager, _ = setup
    first, second = running(manager, 1, "search"), running(manager, 2, "search")
    answers = {}
    waiting = threading.Thread(target=lambda: answers.update(first=manager.wait_for_other_work(1, first, limit=10)))
    waiting.start()
    time.sleep(0.3)
    began = time.time()
    assert manager.wait_for_other_work(2, second, limit=10) == 0.0 and time.time() - began < 0.4, "no wait on a file that itself waits"
    assert waiting.is_alive(), "the first file still waits for the second one's search"
    with manager._lock:
        manager._stage[2] = "encode_wait"
    waiting.join(5)
    assert not waiting.is_alive() and answers["first"] is not None and answers["first"] >= 0.2
    assert manager._memory_waits == set(), "nobody is left marked as waiting"


def test_the_wait_gives_up_after_its_limit_and_obeys_a_cancel(setup):
    """What it tests: when nothing ends within the limit the wait says so; a cancelled job leaves the wait as cancelled."""
    _, manager, _ = setup
    cancel = running(manager, 1, "search")
    running(manager, 2, "encode")
    assert manager.wait_for_other_work(1, cancel, limit=0.8) is None
    cancel.set()
    with pytest.raises(tools.Cancelled):
        manager.wait_for_other_work(1, cancel, limit=10)
    assert manager._memory_waits == set(), "a wait that ends by its limit or by a cancel leaves no mark behind"


# The job's side ---------------------------------------------------------------------------------------

def pipeline(db, manager, folder, name="Night Train"):
    path = folder / f"{name}.mkv"
    path.write_bytes(b"stand-in for a video file")
    db.add_job(str(path))
    job = db.claim_next()
    manager._running[job["id"]] = threading.Event()
    return Pipeline(db, job, db.settings(), manager._running[job["id"]], stages=manager)


def test_the_job_waits_through_the_manager_and_notes_it(setup):
    """What it tests: the job's wait goes to the job manager, says on the card what it waits for, and keeps how often and how long in its details."""
    db, manager, folder = setup
    job = pipeline(db, manager, folder)
    running(manager, 99, "verify")
    threading.Timer(0.6, lambda: manager.leave_verify(99)).start()
    assert job._trial_state["on_memory"] == job._wait_for_video_memory
    assert job._wait_for_video_memory(1, FULL) is True
    assert job.detail["video_memory"]["times"] == 1 and job.detail["video_memory"]["waited_seconds"] >= 0.4
    assert "Video memory full" in db.get_job(job.job["id"])["message"]
    assert job._wait_for_video_memory(2, FULL) is False, "nothing else runs now"
    assert job.detail["video_memory"]["times"] == 2


def test_a_job_without_a_manager_does_not_wait(setup):
    """What it tests: a job that runs on its own (a test, a tool) has nobody to ask and lets the error stand."""
    db, manager, folder = setup
    job = pipeline(db, manager, folder)
    job.stages = None
    assert job._wait_for_video_memory(1, FULL) is False


def test_a_file_is_not_kept_for_its_saving_while_a_configuration_went_unmeasured(setup):
    """What it tests: with every configuration measured the saving verdict keeps the file; with one lost to a full card the same verdict is a failure that names it, of the kind "Out of video memory"."""
    db, manager, folder = setup
    job = pipeline(db, manager, folder)
    text = "No setting that meets the quality target would save 10% or more; original kept"
    kept = job._kept_for_saving(text)
    assert isinstance(kept, Skip) and str(kept) == text
    job._unmeasured.append("no B-frames")
    failed = job._kept_for_saving(text)
    assert isinstance(failed, Failed) and failed.issue == "gpu_memory" and failed.data == {"configs": ["no B-frames"]}
    assert "no B-frames" in str(failed) and "Retry the file" in str(failed) and text in str(failed)
    assert issues.KINDS["gpu_memory"] == "Out of video memory"
    assert learn.categorize("failed", str(failed)) == "Out of video memory"


# A whole job, with the search put in the place of the encoder ----------------------------------------

def whole_job(tmp_path, monkeypatch, second):
    """Convert a made-up file whose first configuration saves too little and whose second ends as `second` says."""
    import os
    import subprocess

    from vc.db import Database
    from vc.quality import Score, SearchResult, Trial
    media, cfg, out = tmp_path / "media" / "Show", tmp_path / "cfg", tmp_path / "out"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    src = media / "Episode 01.mkv"
    subprocess.run([tools.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=24", "-f", "lavfi", "-i", "sine=f=440:d=24",
                    "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M", "-c:a", "ac3", str(src)], check=True)
    searched = []

    def search(samples, cand, info, workdir, target, floor, **more):
        searched.append(cand.label)
        if len(searched) == 1:
            return SearchResult(cand, None, None, 0, [Trial(26, Score(90.0, 85.0, 80.0, 400), 9_000_000, False)], no_saving=True)
        raise second

    monkeypatch.setattr(quality, "search", search)
    db = Database()
    db.update_settings({"search_depth": "balanced", "sample_seconds": 3, "hardware": "cpu", "cpu_fallback": True, "output_dir": str(out)})
    job_id = db.add_job(str(src), root=os.path.dirname(os.path.dirname(str(src))))
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    return db, db.get_job(job_id), searched, src


def test_a_job_that_lost_a_configuration_to_a_full_card_fails_and_is_listed(tmp_path, monkeypatch):
    """What it tests: one configuration saves too little and the other finds the card full: the job fails as "Out of video memory", is listed as an error, and the original stays."""
    db, job, searched, src = whole_job(tmp_path, monkeypatch, FULL)
    assert len(searched) == 2
    assert job["status"] == "failed" and "the video memory was full" in job["message"] and searched[1] in job["message"]
    assert "No setting that meets the quality target would save" in job["message"], "what the result would have been is still said"
    entry = db.issues()[0]
    assert entry["kind"] == "gpu_memory" and entry["severity"] == "error" and entry["data"]["configs"] == [searched[1]]
    assert src.exists()


def test_a_job_that_lost_a_configuration_to_another_error_is_kept_as_before(tmp_path, monkeypatch):
    """What it tests: when the second configuration fails for another reason, the file is kept for its saving as it always was."""
    db, job, searched, src = whole_job(tmp_path, monkeypatch, OTHER)
    assert len(searched) == 2
    assert job["status"] == "skipped" and job["message"].startswith("No setting that meets the quality target would save")
    assert not db.issues()
