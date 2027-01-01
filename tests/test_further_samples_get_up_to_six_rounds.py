"""The further samples before a long encode get up to six rounds, not three.

What is tested: a long file at risk has 25 more samples scored before its encode, and the setting
is lowered after each miss. Three rounds were the limit. One of the owner's files ran out of them a
few hundredths under the target while the setting it had reached still promised to save over half of
the file, and ended as failed. The owner approved up to six rounds, as long as the predicted saving
stays above the minimum. Such a file now passes in a later round and is encoded; a file that misses
six times still ends without a long encode; a conversion whose predicted saving falls below the
minimum still ends at that round, also in a later one; the progress never runs backwards and the
message names the round. The scores are fixed stand-ins, so no encoder runs. Every name and figure
is made up. What each test checks is stated in its first line.
"""
import pytest

from vc import pipeline
from vc.pipeline import EXTRA_ROUNDS, Skip

from test_margin_and_extra_samples import long_file, saving  # noqa: F401  (long_file is a fixture)

# A file whose further samples come a little nearer the target of 96 with every step and reach it in the fifth
# round. Each miss is smaller than what one step moved the file's own first samples (0.4), so the setting goes down by one.
CREEPING = {26: (95.65, 93.8, 2500), 25: (95.75, 93.8, 2800), 24: (95.85, 93.8, 3000), 23: (95.95, 93.8, 3300), 22: (96.05, 93.8, 3600)}


def test_the_number_of_rounds_is_six():
    """What it tests: the limit itself."""
    assert EXTRA_ROUNDS == 6


def test_a_file_that_reaches_the_target_in_the_fifth_round_is_encoded_with_that_setting(long_file):
    """What it tests: four misses that each come nearer are followed by a fifth round that passes; the result carries that setting and the size the samples grew by. With three rounds this file ended without an encode."""
    p, info, best, asked = long_file(CREEPING)
    p.s["min_savings_pct"] = 10.0
    checked = p._extra_samples(info, best, saving(60))
    assert asked["q"] == [26, 25, 24, 23, 22] and checked is not None and checked.q == 22
    record = p.detail["extra_samples"]
    assert [r["passed"] for r in record["rounds"]] == [False, False, False, False, True] and record["q"] == 22
    assert checked.sample_bytes == int(600 * 3600 / 2500)


def test_a_file_that_misses_six_times_ends_without_a_long_encode(long_file):
    """What it tests: six rounds that all miss end the step with no setting, and no seventh round is scored."""
    by_q = {q: (95.70 + (26 - q) * 0.02, 93.8, 2500 + (26 - q) * 100) for q in range(26, 19, -1)}
    p, info, best, asked = long_file(by_q)
    p.s["min_savings_pct"] = 10.0
    assert p._extra_samples(info, best, saving(60)) is None
    assert asked["q"] == [26, 25, 24, 23, 22, 21] and len(p.detail["extra_samples"]["rounds"]) == 6 and p.detail["extra_samples"]["q"] is None


def test_a_conversion_still_ends_when_the_saving_falls_below_the_minimum_in_a_later_round(long_file):
    """What it tests: the file's first prediction saves 30%; in the fourth round the samples have grown so far that the saving is under the 10% minimum, and the step ends there as a kept original instead of going on to round six."""
    p, info, best, asked = long_file(CREEPING)
    p.s["min_savings_pct"] = 10.0
    with pytest.raises(Skip) as kept:
        p._extra_samples(info, best, saving(30))
    assert asked["q"] == [26, 25, 24, 23], "3300 / 2500 times 70% is 92.4% of the source: 7.6% saved"
    assert p.detail["extra_samples"]["stopped"] == {"q": 23, "predicted_saving_pct": 7.6, "minimum_pct": 10.0}
    assert "below the 10% threshold" in str(kept.value)


def test_a_test_bench_run_gets_the_six_rounds_whatever_the_saving(long_file):
    """What it tests: a test encodes whatever the saving, so its further samples run all rounds that are needed."""
    p, info, best, asked = long_file(CREEPING)
    p.s["min_savings_pct"] = 10.0
    p.test = True
    assert p._extra_samples(info, best, saving(5)).q == 22 and len(asked["q"]) == 5


def test_the_progress_never_runs_backwards_and_the_message_names_the_round(long_file, monkeypatch):
    """What it tests: over five rounds the bar only rises and stays under full, it is past the middle once the second round begins, and from the second round on the message says which round of up to six is running."""
    p, info, best, asked = long_file(CREEPING)
    p.s["min_savings_pct"] = 10.0
    seen = []
    monkeypatch.setattr(pipeline.Pipeline, "report", lambda self, status=None, progress=None, message=None, force=True: seen.append((progress, message)))
    p._extra_samples(info, best, saving(60))
    rounds = [(progress, message) for progress, message in seen if message and message.startswith("Scoring 25 more samples")]
    bars = [progress for progress, _ in rounds]
    assert len(rounds) == 5 and bars == sorted(bars) and bars[0] == pytest.approx(0.2) and bars[1] >= 0.5 and bars[-1] < 1.0
    assert "round" not in rounds[0][1] and rounds[1][1].endswith("(round 2 of up to 6)") and rounds[4][1].endswith("(round 5 of up to 6)")
