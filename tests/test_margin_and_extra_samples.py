"""Two decisions made between the sample search and the full encode.

What is tested:
  * samples that reach the quality target but not its 0.5 margin are no longer given up: the
    smallest such setting is encoded and the whole file decides (the 1% floor must still hold);
  * before a long file at risk is encoded (sample 1% low less than 2.0 above the floor), 25 other
    samples are scored at the chosen setting, and the setting is lowered when they miss.
    A conversion gives the file up as soon as a round misses at a setting that already saves less
    than the minimum; a test goes on.
The encoder and the scoring are replaced by fixed numbers, so no ffmpeg is needed.
"""
from types import SimpleNamespace as NS

import pytest

from vc import pipeline, quality
from vc.encoders import Candidate
from vc.pipeline import EXTRA_SAMPLE_MARGIN, EXTRA_SAMPLES, LONG_FILE_SECONDS, Pipeline
from vc.tools import Work
from vc.probe import MediaInfo
from vc.quality import Score, SearchResult, Trial

CAND = Candidate("libx265", "preset slow")


class NoDatabase:
    def update_job(self, *args, **kwargs):
        pass


def trial(q, mean, p1, size, target=96.5, floor=92.0):
    score = Score(mean, p1, p1 - 5, 1000)
    return Trial(q, score, size, score.passes(target, floor))


def bare(tmp_path, **settings):
    p = Pipeline.__new__(Pipeline)
    p.s = {"vmaf_target": 96.0, "vmaf_floor": 92.0, "sample_margin": 0.5, "sample_seconds": 6, **settings}
    p.db, p.job, p.detail, p.cancel, p.workdir, p.test = NoDatabase(), {"id": 1, "path": "source.mkv"}, {}, None, str(tmp_path), False
    p._margin_missed, p._results, p._last_write, p._marked = None, [], 0.0, ""
    p._trial_state = {"method": "separate"}
    p.work, p._rate_mark = Work(None, "test"), None
    return p


# ---- the margin -----------------------------------------------------------

def test_the_smallest_setting_that_reaches_the_target_itself_is_taken(tmp_path):
    p = bare(tmp_path)
    missed = SearchResult(CAND, None, None, 0, [trial(26, 95.7, 94.0, 300), trial(24, 96.1, 95.2, 400), trial(22, 96.2, 95.4, 520)])
    best = p._without_margin("libx265", [missed], None)
    assert (best.q, best.sample_bytes, round(best.score.mean, 1)) == (24, 400, 96.1)
    assert p.detail["margin_missed"] == {"encoder": "libx265", "config": "preset slow", "q": 24, "sample_vmaf": 96.1, "sample_p1": 95.2, "margin": 0.5}


def test_the_floor_has_no_margin_and_must_hold(tmp_path):
    p = bare(tmp_path)
    missed = SearchResult(CAND, None, None, 0, [trial(24, 96.2, 91.9, 400)])
    assert p._without_margin("libx265", [missed], None) is None and "margin_missed" not in p.detail


def test_a_setting_too_large_to_save_space_is_not_taken(tmp_path):
    p = bare(tmp_path)
    missed = SearchResult(CAND, None, None, 0, [trial(24, 96.1, 95.0, 400)])
    assert p._without_margin("libx265", [missed], 350) is None
    assert p._without_margin("libx265", [missed], 450).q == 24


def test_nothing_changes_when_the_margin_is_zero_or_the_target_is_missed(tmp_path):
    assert bare(tmp_path, sample_margin=0)._without_margin("libx265", [SearchResult(CAND, None, None, 0, [trial(24, 96.1, 95.0, 400)])], None) is None
    assert bare(tmp_path)._without_margin("libx265", [SearchResult(CAND, None, None, 0, [trial(24, 95.9, 95.0, 400)])], None) is None


# ---- more samples before a long encode ---------------------------------------

@pytest.fixture()
def long_file(monkeypatch, tmp_path):
    """A 50-minute file whose 25 further samples score as `by_q` says: {q: (mean, 1% low, bytes)}."""
    def make(by_q: dict, sample_p1: float = 92.4, duration: float = 3000.0):
        p = bare(tmp_path)
        info = MediaInfo(path="source.mkv", size=10**9, duration=duration, container="matroska", v_index=0, codec="h264",
                         width=320, height=180, fps=24.0, frames=int(duration * 24))
        asked = {"samples": [], "q": []}

        def fake_extract(info_, workdir, count, length, cancel=None, on_sample=None, prefix="sample"):
            asked["samples"].append((count, prefix))
            return [quality.Sample(str(tmp_path / f"{prefix}_{n}.mkv"), 0.0, 1000, 144) for n in range(count)]

        def fake_trial(samples, cand, q, info_, workdir, spent, on_step=None, cancel=None, state=None, measuring=False):
            asked["q"].append(q)
            mean, p1, size = by_q[q]
            return [p1] * 40 + [mean] * 3560, size, {}

        monkeypatch.setattr(quality, "extract_samples", fake_extract)
        monkeypatch.setattr(quality, "run_trial", fake_trial)
        best = SearchResult(CAND, 26, Score(97.0, sample_p1, 85.0, 864), 600, [trial(26, 97.0, sample_p1, 600), trial(27, 96.6, sample_p1 - 0.7, 540)])
        p._results = [best]
        return p, info, best, asked
    return make


def test_the_numbers_are_25_samples_for_files_of_30_minutes_or_more_within_2_of_the_floor():
    assert (EXTRA_SAMPLES, LONG_FILE_SECONDS, EXTRA_SAMPLE_MARGIN) == (25, 1800, 2.0)


def test_further_samples_that_agree_leave_the_setting_alone(long_file):
    p, info, best, asked = long_file({26: (97.0, 92.3, 2500)})
    assert p._extra_samples(info, best) is best
    assert asked == {"samples": [(25, "extra")], "q": [26]}
    assert p.detail["extra_samples"]["rounds"] == [{"q": 26, "vmaf": 96.95, "p1": 92.3, "bytes": 2500, "passed": True}]


def test_further_samples_that_miss_lower_the_setting_before_the_encode(long_file):
    # At q 26 the 1% low is 91.5 on the further samples: 0.5 short. The file's own trials moved it 0.7 per step, so one step lower.
    p, info, best, asked = long_file({26: (97.0, 91.5, 2500), 25: (97.3, 92.2, 2750)})
    checked = p._extra_samples(info, best)
    assert asked["q"] == [26, 25] and checked.q == 25 and round(checked.score.p1, 1) == 92.2
    assert checked.sample_bytes == 660, "the predicted size grows by what the further samples grew (10%)"
    assert [r["passed"] for r in p.detail["extra_samples"]["rounds"]] == [False, True]


def test_no_long_encode_is_started_when_no_setting_in_reach_passes(long_file):
    # Six rounds since the owner approved more than three (tests/test_further_samples_get_up_to_six_rounds.py); the setting cannot go under 12.
    p, info, best, asked = long_file({26: (97.0, 90.0, 2500), 23: (97.5, 90.5, 3200), 20: (98.0, 91.0, 4000), 18: (98.2, 91.3, 4600), 16: (98.4, 91.7, 5400), 15: (98.5, 91.8, 5800)})
    assert p._extra_samples(info, best) is None and p.detail["extra_samples"]["q"] is None
    assert asked["q"] == [26, 23, 20, 18, 16, 15] and len(asked["q"]) == pipeline.EXTRA_ROUNDS


def saving(first_pct: float):
    """A stand-in for the caller's sum: the first prediction saves `first_pct`, and the output grows as the samples grew."""
    return lambda grown: (0.0, 100 - (100 - first_pct) * grown)


def test_a_conversion_stops_when_a_missing_round_already_saves_too_little(long_file):
    """What it tests: the first prediction saves 30%. The second round, at q 23, still misses and its samples are 28%
    larger, which leaves 10.4% of saving: above the minimum of 10, so a third round follows, and the file is given up
    there (it misses at -12%). With a minimum of 15 the file is given up after the second round, and the third
    (about 5 minutes on a 4K file) is not run."""
    by_q = {26: (97.0, 90.0, 2500), 23: (97.5, 90.5, 3200), 20: (98.0, 91.0, 4000)}
    p, info, best, asked = long_file(by_q)
    p.s["min_savings_pct"] = 10.0
    with pytest.raises(pipeline.Skip, match=r"At q 20, which still misses it, the predicted saving is already -12\.0%, below the 10% threshold"):
        p._extra_samples(info, best, saving(30.0))
    assert asked["q"] == [26, 23, 20]

    p, info, best, asked = long_file(by_q)
    p.s["min_savings_pct"] = 15.0
    with pytest.raises(pipeline.Skip, match=r"At q 23, which still misses it, the predicted saving is already 10\.4%, below the 15% threshold"):
        p._extra_samples(info, best, saving(30.0))
    assert asked["q"] == [26, 23], "the third round is not run"
    assert p.detail["extra_samples"]["stopped"] == {"q": 23, "predicted_saving_pct": 10.4, "minimum_pct": 15.0}
    assert p.detail["extra_samples"]["q"] is None and len(p.detail["extra_samples"]["rounds"]) == 2


def test_a_round_that_passes_is_never_stopped_by_this_rule(long_file):
    """What it tests: a setting that passes on the further samples is returned even when it saves too little;
    the caller then keeps the original with its own message, as before."""
    p, info, best, asked = long_file({26: (97.0, 91.5, 2500), 25: (97.3, 92.2, 3400)})
    p.s["min_savings_pct"] = 15.0
    checked = p._extra_samples(info, best, saving(30.0))
    assert checked.q == 25 and "stopped" not in p.detail["extra_samples"]


def test_a_test_goes_on_whatever_the_saving(long_file):
    """What it tests: a test encodes every file on purpose, so its further samples are not cut short."""
    p, info, best, asked = long_file({26: (97.0, 90.0, 2500), 23: (97.5, 90.5, 3200), 20: (98.0, 91.0, 4000), 18: (98.2, 91.3, 4600), 16: (98.4, 91.7, 5400), 15: (98.5, 91.8, 5800)})
    p.s["min_savings_pct"], p.test = 15.0, True
    assert p._extra_samples(info, best, saving(30.0)) is None and asked["q"] == [26, 23, 20, 18, 16, 15]   # six rounds since the owner approved more than three


def test_a_short_file_or_a_comfortable_result_is_not_checked(long_file):
    p, info, best, asked = long_file({}, duration=1799.0)
    assert p._extra_samples(info, best) is best and asked["samples"] == []
    p, info, best, asked = long_file({}, sample_p1=94.0)
    assert p._extra_samples(info, best) is best and asked["samples"] == [] and "extra_samples" not in p.detail


def test_a_file_between_1_and_2_above_the_floor_is_checked_since_0_8_0(long_file):
    """What it tests: 1.86 above the floor, the margin of the film that missed the floor on the whole file, now runs the step."""
    p, info, best, asked = long_file({26: (97.0, 93.9, 2500)}, sample_p1=93.86)
    assert p._extra_samples(info, best) is best and asked["samples"] == [(25, "extra")]
    assert "less than 2 above the floor" in p.detail["extra_samples"]["reason"]


def test_samples_that_missed_only_the_margin_are_checked_on_a_long_file(long_file):
    p, info, best, asked = long_file({26: (96.2, 94.0, 2500)}, sample_p1=95.0)
    p._margin_missed = {"q": 26}
    assert p._extra_samples(info, best) is best and asked["q"] == [26]
    assert "without its margin" in p.detail["extra_samples"]["reason"]
