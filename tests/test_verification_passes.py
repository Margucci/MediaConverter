"""Which frames the whole-file quality check scores, and when every frame follows.

What is tested: a close call or a retry is scored on every 3rd frame first; that result stands
when it is at least 0.2 clear of both limits or clearly below one, and otherwise every frame is
scored and decides; files under ten minutes and a setting of "every frame" keep every frame;
both results are recorded whenever every frame is scored. The scoring itself is replaced by
fixed numbers, so no ffmpeg is needed.
"""
from types import SimpleNamespace as NS

import pytest

from vc import pipeline, quality
from vc.pipeline import FIRST_PASS_MARGIN, FIRST_PASS_MIN_SECONDS, FIRST_PASS_SUBSAMPLE, Pipeline
from vc.probe import MediaInfo

FRAMES = 36000


class NoDatabase:
    def update_job(self, *args, **kwargs):
        pass

    def add_issue(self, *args, **kwargs):
        pass


def scores(mean_level: float, low: float, count: int) -> list[float]:
    """`count` frame scores whose worst 1% sit at `low` and whose mean is close to `mean_level`."""
    tail = max(2, count // 50)
    return [low] * tail + [mean_level] * (count - tail)


@pytest.fixture()
def job(monkeypatch, tmp_path):
    """A pipeline about to verify a 25-minute file, with the probe and the scoring replaced."""
    def make(by_step: dict, duration: float = 1500.0, setting: int = 3, sample_p1: float = 92.4):
        p = Pipeline.__new__(Pipeline)
        p.s = {"verify_subsample": setting, "vmaf_floor": 92.0, "vmaf_target": 96.0, "codec": "hevc"}
        p.db, p.job, p.detail, p.cancel, p.workdir, p.temp_out = NoDatabase(), {"id": 1, "path": "source.mkv"}, {}, None, str(tmp_path), "out.mkv"
        p._decoded_frames, p._audio_rows, p._carried, p._margin_missed, p._held_back = FRAMES, [], None, None, []
        p._last_write, p._marked = 0.0, ""
        info = MediaInfo(path="source.mkv", size=10**9, duration=duration, container="matroska", v_index=0, codec="h264",
                         width=320, height=180, fps=24.0, fps_nominal=24.0, frames=FRAMES)
        out = MediaInfo(path="out.mkv", size=10**8, duration=duration, container="matroska", v_index=0, codec="hevc",
                        width=320, height=180, fps=24.0, fps_nominal=24.0, frames=FRAMES, bit_depth=10)
        asked = []

        def fake_scoring(distorted, reference, info_, workdir, subsample=1, **kwargs):
            asked.append(subsample)
            mean_level, low = by_step[subsample]
            return scores(mean_level, low, quality.frames_fed(FRAMES, subsample) // subsample)

        monkeypatch.setattr(pipeline, "probe", lambda path: out)
        monkeypatch.setattr(quality, "vmaf_frames", fake_scoring)
        best = NS(score=NS(p1=sample_p1, mean=97.0))
        return p, info, best, asked
    return make


def quality_row(checks):
    return next(c for c in checks if c["name"] == "quality")


def coverage_row(checks):
    return next(c for c in checks if c["name"] == "quality coverage")["detail"]


def test_the_rule_is_every_third_frame_and_a_margin_of_two_tenths():
    assert (FIRST_PASS_SUBSAMPLE, FIRST_PASS_MARGIN, FIRST_PASS_MIN_SECONDS) == (3, 0.2, 600)


def test_a_file_with_room_to_spare_is_scored_at_the_selected_coverage(job):
    p, info, best, asked = job({5: (97.0, 94.0)}, setting=5, sample_p1=95.0)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [5] and quality_row(checks)["ok"] and coverage_row(checks) == "every 5th frame"


def test_a_close_call_whose_first_result_is_clear_is_not_scored_again(job):
    p, info, best, asked = job({3: (97.0, 92.6)})
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [3] and len(passes) == 1 and quality_row(checks)["ok"]
    assert "every 3rd frame first" in coverage_row(checks) and "That result stood" in coverage_row(checks)
    assert all(c["ok"] for c in checks), "the frame count is still checked on the frames that were scored"


def test_a_first_result_near_a_limit_is_settled_by_every_frame(job):
    # Every 3rd frame says the 1% low is 92.1, inside the 0.2 margin; every frame says 91.9, a miss.
    p, info, best, asked = job({3: (97.0, 92.1), 1: (97.0, 91.9)})
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [3, 1] and [x["subsample"] for x in passes] == [3, 1]
    assert not quality_row(checks)["ok"] and round(score.p1, 1) == 91.9, "the every-frame result decides"
    assert "Then every frame" in coverage_row(checks)
    record = p.detail["coverage_check"][0]
    assert record["first_pass"]["p1"] == 92.1 and record["every_frame"]["p1"] == 91.9 and "every_3rd" in record


def test_a_first_result_just_above_the_floor_can_also_pass_on_every_frame(job):
    p, info, best, asked = job({3: (97.0, 92.05), 1: (97.0, 92.15)})
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [3, 1] and quality_row(checks)["ok"]


def test_a_first_result_clearly_below_a_limit_fails_without_a_second_pass(job):
    p, info, best, asked = job({3: (97.0, 91.5)})
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [3] and not quality_row(checks)["ok"] and "more than 0.2 below" in coverage_row(checks)


def test_a_retry_of_a_long_file_also_starts_with_every_third_frame(job):
    p, info, best, asked = job({3: (97.0, 93.5)}, sample_p1=95.0)
    p._verify(info, [], best, 2)
    assert asked == [3]


def test_a_close_call_under_ten_minutes_keeps_every_frame(job):
    p, info, best, asked = job({1: (97.0, 92.6)}, duration=599.0)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [1] and "under 10 minutes" in coverage_row(checks)


def test_a_setting_of_every_frame_is_always_every_frame(job):
    p, info, best, asked = job({1: (97.0, 92.6)}, setting=1)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [1] and coverage_row(checks) == "every frame"
    assert p.detail["coverage_check"][0]["every_3rd"]["from"] == "the every-frame scores", "both results are kept for comparison"


def test_samples_that_missed_only_the_margin_count_as_a_close_call(job):
    p, info, best, asked = job({3: (96.5, 94.0)}, sample_p1=95.0)
    p._margin_missed = {"q": 24}
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [3] and "without its margin" in coverage_row(checks)


def test_the_recorded_third_frame_result_follows_the_real_selection():
    frames = [float(n) for n in range(970)]
    kept = Pipeline._as_every_third(frames)
    fed = [n for n in range(970) if n % quality.DRIFT_PERIOD != quality.DRIFT_PERIOD - 1]
    assert kept == [float(n) for n in fed[::3]] and len(kept) == quality.frames_fed(970, 3) // 3

