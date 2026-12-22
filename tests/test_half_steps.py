"""Half steps of the quality level: the start-up test that decides whether they are used,
its line in the log, and the extra trial the search makes.

The encoder is replaced by a stand-in whose scores and sizes fall smoothly as q rises.
What each test checks is stated in its first line.
"""
import logging

import pytest

from vc import hardware, quality
from vc.encoders import candidates
from vc.probe import MediaInfo
from vc.quality import Score


def info():
    return MediaInfo(path="", size=0, duration=600, container="", width=1920, height=1080, fps=24)


def stand_in(monkeypatch, mean_at, p1_at=lambda q: 99.0):
    """Replace the trial with one whose mean and 1% low follow the given functions of q. Returns the list of q tried."""
    tried = []

    def run_trial(samples, cand, q, info, workdir, spent, on_step=None, cancel=None, state=None, measuring=False):
        tried.append(q)
        frames = [p1_at(q)] * 2 + [mean_at(q)] * 198   # 200 frames: the 1% low is the lowest two
        return frames, int(1_000_000 * 0.9 ** q), {}

    monkeypatch.setattr(quality, "run_trial", run_trial)
    monkeypatch.setattr(quality, "pool", lambda frames: Score(frames[-1], frames[0], frames[0], len(frames)))
    return tried


def test_a_half_step_is_tried_when_the_trials_around_it_say_it_passes(monkeypatch, tmp_path):
    """What it tests: after the whole-number answer, one more trial half a step higher is made and taken when it passes."""
    tried = stand_in(monkeypatch, lambda q: 100 - 0.4 * q)       # passes 90 up to q 25: 25 passes, 26 misses, 25.5 would miss
    cand = candidates("libx265", "fast", False)[0]
    exact = quality.search(["s"], cand, info(), str(tmp_path), 90.0, 0.0, half_steps=True)
    assert exact.q == 25 and 25.5 not in tried, "midway between 90.0 and 89.6 is below the target, so no trial is spent"
    tried.clear()
    stand_in(monkeypatch, lambda q: 100.1 - 0.4 * q)             # 25 scores 90.1, 26 scores 89.7: midway 89.9 misses
    assert quality.search(["s"], cand, info(), str(tmp_path), 90.0, 0.0, half_steps=True).q == 25
    tried2 = stand_in(monkeypatch, lambda q: 100.3 - 0.4 * q)    # 25 scores 90.3, 26 scores 89.9: midway 90.1 passes
    found = quality.search(["s"], cand, info(), str(tmp_path), 90.0, 0.0, half_steps=True)
    assert found.q == 25.5 and tried2[-1] == 25.5 and found.step == 0.5
    assert found.sample_bytes < int(1_000_000 * 0.9 ** 25), "the half step is the smaller output"
    assert found.to_dict()["q"] == 25.5 and found.to_dict()["trials"][-1]["q"] == 25.5


def test_the_one_percent_low_must_also_be_predicted_to_pass(monkeypatch, tmp_path):
    """What it tests: a half step is not tried when the mean would pass but the 1% low would not."""
    tried = stand_in(monkeypatch, lambda q: 100.3 - 0.4 * q, p1_at=lambda q: 105.0 - 0.5 * q)   # floor 92.5 passes up to q 25 exactly
    found = quality.search(["s"], candidates("libx265", "fast", False)[0], info(), str(tmp_path), 90.0, 92.5, half_steps=True)
    assert found.q == 25 and 25.5 not in tried


def test_whole_steps_stay_whole_without_the_switch_or_with_an_encoder_that_takes_no_fraction(monkeypatch, tmp_path):
    """What it tests: no fractional trial without half_steps, and never for an encoder that only takes whole numbers."""
    tried = stand_in(monkeypatch, lambda q: 100.3 - 0.4 * q)
    plain = quality.search(["s"], candidates("libx265", "fast", False)[0], info(), str(tmp_path), 90.0, 0.0)
    assert plain.q == 25 and plain.step == 1.0 and all(float(q).is_integer() for q in tried)
    tried.clear()
    av1 = quality.search(["s"], candidates("libsvtav1", "fast", False)[0], info(), str(tmp_path), 90.0, 0.0, half_steps=True)
    assert av1.step == 1.0 and all(float(q).is_integer() for q in tried)


def test_a_failed_half_step_keeps_the_whole_number(monkeypatch, tmp_path):
    """What it tests: when the predicted half step misses after all, the search answers with the whole step below it."""
    bump = lambda q: (100.3 - 0.4 * q) - (0.5 if q == 25.5 else 0.0)    # the half step scores worse than the line through its neighbours
    tried = stand_in(monkeypatch, bump)
    found = quality.search(["s"], candidates("libx265", "fast", False)[0], info(), str(tmp_path), 90.0, 0.0, half_steps=True)
    assert tried[-1] == 25.5 and found.q == 25 and found.trials[-1].passed is False


@pytest.fixture()
def untested(monkeypatch):
    monkeypatch.setattr(hardware, "_half", {})
    monkeypatch.setattr(hardware, "run", lambda *a, **k: None)   # the test clip is not really made


def test_the_start_up_test_says_in_the_log_that_half_steps_are_possible(untested, monkeypatch, caplog):
    """What it tests: when the half step's output lies between the whole steps', half steps are used and the log says so plainly."""
    sizes = {26: 812_000, 26.5: 771_000, 27: 733_000}
    monkeypatch.setattr(hardware, "_probe_size", lambda encoder, q, clip, folder: sizes[q])
    with caplog.at_level(logging.INFO, logger="mediaconverter"):
        result = hardware.half_steps("hevc_nvenc")
    assert result["usable"] is True and result["sizes"] == {"26": 812_000, "26.5": 771_000, "27": 733_000}
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("Half steps:"))
    assert line.startswith("Half steps: possible with NVIDIA") and "q 26.5 gave 771,000 bytes" in line and "steps of 0.5" in line
    assert hardware.half_steps("hevc_nvenc") is result, "tested once, then remembered"


def test_the_start_up_test_says_in_the_log_when_the_gpu_ignores_the_fraction(untested, monkeypatch, caplog):
    """What it tests: a half step that gives the same output as a whole step means whole steps, with the reason in the log."""
    for sizes, reason in (({26: 812_000, 26.5: 812_000, 27: 733_000}, "the half step gave the same size as a whole step"),
                          ({26: 812_000, 26.5: 733_000, 27: 733_000}, "the half step gave the same size as a whole step"),
                          ({26: 812_000, 26.5: 812_000, 27: 812_000}, "the half step gave the same size as a whole step"),
                          ({26: 812_000, 26.5: 900_000, 27: 733_000}, "the half step's size was not between the whole steps")):
        monkeypatch.setattr(hardware, "_probe_size", lambda encoder, q, clip, folder, sizes=sizes: sizes[q])
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="mediaconverter"):
            result = hardware.half_steps("hevc_nvenc", force=True)
        assert result["usable"] is False and reason in result["detail"]
        line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("Half steps:"))
        assert line.startswith("Half steps: NOT possible with NVIDIA") and line.endswith("Whole steps are used.")


def test_the_start_up_test_falls_back_to_whole_steps_when_it_cannot_run(untested, monkeypatch, caplog):
    """What it tests: an error in the test itself never stops the app; it means whole steps, and the log says why."""
    def broken(encoder, q, clip, folder):
        raise RuntimeError("the encoder would not start")
    monkeypatch.setattr(hardware, "_probe_size", broken)
    with caplog.at_level(logging.INFO, logger="mediaconverter"):
        assert hardware.half_steps("hevc_nvenc")["usable"] is False
    assert any("NOT possible" in r.getMessage() and "the encoder would not start" in r.getMessage() for r in caplog.records)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="mediaconverter"):
        assert hardware.half_steps("hevc_qsv")["usable"] is False
    assert any("takes whole quality levels only" in r.getMessage() for r in caplog.records)
