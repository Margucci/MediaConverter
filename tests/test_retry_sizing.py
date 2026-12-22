"""What is tried after a whole file misses the quality target: a retry sized to the miss.

No encoder runs here. A pipeline is given the sample trials of a search and asked for its next
attempt. What each test checks is stated in its first line.
"""
import math

from vc.encoders import candidates
from vc.pipeline import Pipeline
from vc.quality import Score, SearchResult, Trial

FIRST, SECOND = candidates("hevc_nvenc", "balanced", False)[:2]   # "3 B-frames, middle reference" and "no B-frames"


def trial(q, mean, p1, size, passed=True):
    return Trial(q, Score(mean, p1, p1 - 5, 800), size, passed)


def pipeline(results, floor=92.0, target=96.0):
    p = Pipeline.__new__(Pipeline)
    p.s = {"vmaf_target": target, "vmaf_floor": floor}
    p._results = results
    return p


def result(cand, trials, q):
    best = next(t for t in trials if t.q == q)
    return SearchResult(cand, q, best.score, best.bytes, trials)


def test_a_small_miss_on_the_one_percent_low_moves_half_a_step():
    """What it tests: a miss of 0.04 on the 1% low is answered with half a step, not the two whole steps used before."""
    trials = [trial(26, 96.9, 93.0, 110), trial(27, 96.5, 92.19, 100), trial(28, 96.2, 91.4, 90, passed=False)]
    p = pipeline([result(FIRST, trials, 27)])
    step = p._next_attempt(FIRST, 27, Score(96.5, 91.96, 80, 30000), 10_000_000_000, 0.5, {(FIRST.label, 27.0)})
    assert step["cand"] == FIRST and step["q"] == 26.5
    assert "missed the 1% low by 0.04" in step["why"] and "half a step lower" in step["why"]
    assert 10_000_000_000 < step["size"] < 10_700_000_000, "half a step costs a few percent, read from this file's own samples"


def test_the_step_follows_how_far_the_file_missed_and_what_a_step_did_on_this_file():
    """What it tests: the miss divided by the file's own change per step, rounded up to the unit, with whole steps where needed."""
    trials = [trial(25, 97.2, 94.0, 130), trial(27, 96.4, 92.6, 100)]          # 0.7 of 1% low per step on this file
    p = pipeline([result(FIRST, trials, 27)])
    low = Score(96.4, 90.9, 80, 30000)                                           # 1.1 under the floor: 1.57 steps
    assert p._next_attempt(FIRST, 27, low, 10**10, 0.5, set())["q"] == 25.0      # rounded up to 2.0 in half steps
    assert p._next_attempt(FIRST, 27, low, 10**10, 1.0, set())["q"] == 25        # and to 2 in whole steps
    mean_miss = Score(95.9, 93.0, 80, 30000)                                     # 0.1 under the mean, 0.4 of mean per step
    assert p._next_attempt(FIRST, 27, mean_miss, 10**10, 0.5, set())["q"] == 26.5
    assert p._next_attempt(FIRST, 27, mean_miss, 10**10, 1.0, set())["q"] == 26, "never less than one unit"
    far = Score(90.0, 80.0, 70, 30000)
    assert p._next_attempt(FIRST, 27, far, 10**10, 0.5, set())["q"] == 23, "and never more than four steps at once"


def test_a_setting_already_measured_on_the_samples_is_used_when_it_covers_the_miss_for_less():
    """What it tests: another configuration whose samples beat the failed setting's by the miss and a margin wins when it is predicted smaller."""
    first = [trial(25, 97.3, 93.8, 121), trial(26, 96.9, 93.0, 110), trial(27, 96.5, 92.19, 100), trial(28, 96.2, 91.4, 90, passed=False)]
    second = [trial(26, 97.0, 93.3, 112), trial(27, 96.6, 92.52, 101.6), trial(28, 96.3, 91.9, 93, passed=False)]
    p = pipeline([result(FIRST, first, 27), result(SECOND, second, 27)])
    step = p._next_attempt(FIRST, 27, Score(96.5, 91.96, 80, 30000), 10_000_000_000, 1.0, {(FIRST.label, 27.0)})
    # Whole steps: one step lower with the first configuration costs about 10%; the second configuration at q 27 costs 1.6%.
    assert step["cand"] == SECOND and step["q"] == 27 and step["size"] == 10_160_000_000
    assert "enough to cover the miss" in step["why"] and SECOND.label in step["why"]
    barely = [trial(27, 96.6, 92.3, 101.6)]                                     # only 0.11 better on the 1% low: not enough for a 0.04 miss plus margin
    p = pipeline([result(FIRST, first, 27), result(SECOND, barely, 27)])
    assert p._next_attempt(FIRST, 27, Score(96.5, 91.96, 80, 30000), 10_000_000_000, 1.0, {(FIRST.label, 27.0)})["cand"] == FIRST


def test_settings_already_tried_on_the_whole_file_are_not_tried_again():
    """What it tests: neither a sampled setting nor a step lands on something the whole file already failed with."""
    first = [trial(26, 96.9, 93.0, 110), trial(27, 96.5, 92.19, 100)]
    second = [trial(27, 96.6, 92.52, 101.6)]
    p = pipeline([result(FIRST, first, 27), result(SECOND, second, 27)])
    tried = {(FIRST.label, 27.0), (SECOND.label, 27.0)}
    step = p._next_attempt(SECOND, 27, Score(96.5, 91.9, 80, 30000), 10**10, 1.0, tried)
    assert (step["cand"], step["q"]) in ((SECOND, 26), (FIRST, 26)) and (step["cand"].label, float(step["q"])) not in tried


def test_nothing_is_left_below_the_encoders_best_quality():
    """What it tests: at the lowest quality level the encoder has, there is no next attempt."""
    low = FIRST.spec.q_min
    p = pipeline([result(FIRST, [trial(low, 96.5, 92.1, 100)], low)])
    assert p._next_attempt(FIRST, low, Score(96.5, 91.9, 80, 30000), 10**10, 0.5, {(FIRST.label, float(low))}) is None


def test_the_predicted_size_grows_with_the_step():
    """What it tests: the size predicted for a retry uses the growth this file's samples showed per step."""
    trials = [trial(25, 97.2, 94.0, 144), trial(27, 96.4, 92.6, 100)]           # 20% per step: ln(1.44) / 2
    p = pipeline([result(FIRST, trials, 27)])
    step = p._next_attempt(FIRST, 27, Score(96.4, 91.9, 80, 30000), 1_000_000_000, 1.0, set())
    assert step["q"] == 26 and math.isclose(step["size"], 1_200_000_000, rel_tol=0.01)
