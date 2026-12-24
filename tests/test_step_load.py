"""Load figures per step and the processor facts in the export.

What is tested: the average CPU, GPU encoder and GPU decoder load between two moments is taken
from the samples in between; a step of a job records when it began and ended with those
averages; the log export's system.json names the processor and its thread count.
"""
import io
import json
import time
import zipfile

from vc import telemetry
from vc.pipeline import Pipeline
from vc.tools import Work


def test_average_load_covers_only_the_samples_of_the_step(monkeypatch):
    monkeypatch.setattr(telemetry, "_loads", telemetry.deque([(100.0, 10.0, 0.0, None), (102.0, 30.0, 80.0, None), (104.0, 50.0, 100.0, None),
                                                              (150.0, 99.0, 99.0, 99.0)]))
    assert telemetry.average(100.0, 104.0) == {"cpu_pct": 30.0, "gpu_encoder_pct": 60.0}, "a decoder that reports nothing is left out"
    assert telemetry.average(149.0, 151.0) == {"cpu_pct": 99.0, "gpu_encoder_pct": 99.0, "gpu_decoder_pct": 99.0}
    assert telemetry.average(200.0, 210.0) == {}


def test_a_step_records_its_times_and_the_load_while_it_ran(monkeypatch):
    p = Pipeline.__new__(Pipeline)
    p.detail, p.work = {}, Work(None, "test")
    monkeypatch.setattr(telemetry, "average", lambda start, end: {"cpu_pct": 41.5, "gpu_encoder_pct": 88.0})
    before = time.time()
    with p._step("encode", attempt=2) as step:
        time.sleep(0.05)
        step["note"] = "kept"
    recorded = p.detail["timing"]["steps"]
    assert len(recorded) == 1
    assert recorded[0]["step"] == "encode" and recorded[0]["attempt"] == 2 and recorded[0]["note"] == "kept"
    assert before <= recorded[0]["start"] + 0.1 and recorded[0]["end"] >= recorded[0]["start"] and recorded[0]["seconds"] >= 0
    assert (recorded[0]["cpu_pct"], recorded[0]["gpu_encoder_pct"]) == (41.5, 88.0)


def test_a_step_that_fails_is_still_recorded(monkeypatch):
    p = Pipeline.__new__(Pipeline)
    p.detail, p.work = {}, Work(None, "test")
    try:
        with p._step("score"):
            raise RuntimeError("the tool failed")
    except RuntimeError:
        pass
    assert [s["step"] for s in p.detail["timing"]["steps"]] == ["score"]


def test_processor_facts_name_the_threads():
    facts = telemetry.cpu_facts()
    assert facts.get("threads", 0) >= 1
    assert all(isinstance(v, (str, int)) for v in facts.values())


def test_the_log_export_carries_the_processor_in_both_forms(client):
    c, _ = client
    for query in ("", "?redact=true"):
        bundle = zipfile.ZipFile(io.BytesIO(c.get("/api/export/logs" + query).content))
        system = json.loads(bundle.read("system.json"))
        assert system["cpu"].get("threads", 0) >= 1, "thread count is in the export"


def test_time_spent_paused_is_not_counted_as_the_steps_time(monkeypatch):
    """What it tests: a step that stood paused for part of its span reports the time it worked, and how long it was paused."""
    p = Pipeline.__new__(Pipeline)
    p.detail, p.work = {}, Work(None, "test")
    monkeypatch.setattr(telemetry, "average", lambda start, end: {})
    with p._step("encode"):
        time.sleep(0.2)
        p.work.pause()
        time.sleep(0.6)
        p.work.resume()
        time.sleep(0.2)
    step = p.detail["timing"]["steps"][0]
    assert 0.3 <= step["seconds"] <= 0.6 and 0.5 <= step["paused_seconds"] <= 0.8
    assert step["end"] - step["start"] >= 0.9, "start and end still say when it began and ended"


def test_the_speed_shown_after_a_pause_leaves_the_pause_out(monkeypatch):
    """What it tests: ffmpeg averages over its whole run; after a pause the speed and frame rate shown are those of the time it worked."""
    p = Pipeline.__new__(Pipeline)
    p.detail, p.work, p._rate_mark = {}, Work(None, "test"), None
    p.report = lambda *a, **k: None
    now = [1000.0]
    monkeypatch.setattr("vc.pipeline.time.monotonic", lambda: now[0])
    monkeypatch.setattr("vc.tools.time.monotonic", lambda: now[0])
    p._stage_progress(0.10, 100.0, 4.0)
    assert p.detail["live"] == {"fps": 100.0, "speed": 4.0}
    now[0] += 10
    p.work.pause()
    now[0] += 30
    p.work.resume()
    now[0] += 10                       # 50 seconds since the run began, 30 of them paused
    p._stage_progress(0.20, 40.0, 1.6)   # what ffmpeg reports: its average over all 50 seconds
    assert p.detail["live"] == {"fps": 100.0, "speed": 4.0}
