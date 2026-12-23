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


def test_average_load_covers_only_the_samples_of_the_step(monkeypatch):
    monkeypatch.setattr(telemetry, "_loads", telemetry.deque([(100.0, 10.0, 0.0, None), (102.0, 30.0, 80.0, None), (104.0, 50.0, 100.0, None),
                                                              (150.0, 99.0, 99.0, 99.0)]))
    assert telemetry.average(100.0, 104.0) == {"cpu_pct": 30.0, "gpu_encoder_pct": 60.0}, "a decoder that reports nothing is left out"
    assert telemetry.average(149.0, 151.0) == {"cpu_pct": 99.0, "gpu_encoder_pct": 99.0, "gpu_decoder_pct": 99.0}
    assert telemetry.average(200.0, 210.0) == {}


def test_a_step_records_its_times_and_the_load_while_it_ran(monkeypatch):
    p = Pipeline.__new__(Pipeline)
    p.detail = {}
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
    p.detail = {}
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
