"""Which frames the whole-file quality check scores, and when a denser pass follows.

What is tested: a file of ten minutes or more is first scored at the widest spacing (every 12th,
6th or 3rd frame) that still scores 5,000 frames; a result at every 6th or 12th frame within 0.2
of a limit is followed by every 3rd frame; a result at every 3rd frame stands when it scored
10,000 frames or more, and with fewer one within 0.2 of a limit is settled by every frame; a clear
result stands; files under ten minutes and a setting of "every frame" keep every frame; what each spacing would have said is recorded whenever every frame is scored; and
the frame count check holds without every frame being scored. The scoring itself is replaced by
fixed numbers, so no ffmpeg is needed.
"""
from types import SimpleNamespace as NS

import pytest

from vc import config, pipeline, quality
from vc.pipeline import FIRST_PASS_MARGIN, FIRST_PASS_MIN_SECONDS, FIRST_PASS_SUBSAMPLE, WIDE_PASS_MARGIN, Pipeline
from vc.probe import MediaInfo

FILM = 172800     # two hours at 24 frames a second: every 12th frame still scores 14,400
EPISODE = 48000   # thirty-three minutes: every 6th frame scores about 7,900, every 12th would score under 4,000
SHORT = 36000     # twenty-five minutes: every 6th frame scores about 5,900, every 3rd about 11,900
BRIEF = 24000     # under seventeen minutes: every 3rd frame scores under 8,000, fewer than the 10,000 that decide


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
    """A pipeline about to verify a file, with the probe and the scoring replaced. Limits: mean 96, 1% low 92."""
    def make(by_step: dict, frames: int = FILM, setting: int = 0, short_by: int = 0, packets: int | None = None):
        duration = frames / 24.0
        p = Pipeline.__new__(Pipeline)
        p.s = {"verify_subsample": setting, "vmaf_floor": 92.0, "vmaf_target": 96.0, "codec": "hevc"}
        p.db, p.job, p.detail, p.cancel, p.workdir, p.temp_out = NoDatabase(), {"id": 1, "path": "source.mkv"}, {}, None, str(tmp_path), "out.mkv"
        p._decoded_frames, p._audio_rows, p._margin_missed, p._held_back = frames, [], None, []
        p._encoded_packets = frames if packets is None else packets
        p._last_write, p._marked = 0.0, ""
        p.work, p._rate_mark = pipeline.Work(None, "test"), None
        info = MediaInfo(path="source.mkv", size=10**9, duration=duration, container="matroska", v_index=0, codec="h264",
                         width=320, height=180, fps=24.0, fps_nominal=24.0, frames=frames)
        out = MediaInfo(path="out.mkv", size=10**8, duration=duration, container="matroska", v_index=0, codec="hevc",
                        width=320, height=180, fps=24.0, fps_nominal=24.0, frames=frames, bit_depth=10)
        asked = []

        def fake_scoring(distorted, reference, info_, workdir, subsample=1, note=None, **kwargs):
            asked.append(subsample)
            mean_level, low = by_step[subsample]
            if note is not None and subsample in quality.GROUPS:
                note["selected"] = "after decoding"
            return scores(mean_level, low, len(quality.scored_frames(frames - short_by, subsample)))

        monkeypatch.setattr(pipeline, "probe", lambda path: out)
        monkeypatch.setattr(quality, "vmaf_frames", fake_scoring)
        best = NS(score=NS(p1=92.4, mean=97.0))
        return p, info, best, asked
    return make


def row(checks, name="quality"):
    return next(c for c in checks if c["name"] == name)


def coverage(checks):
    return row(checks, "quality coverage")["detail"]


def test_the_rule_in_numbers():
    """What it tests: the numbers the rule is made of, so a change to one of them is a deliberate one."""
    assert (FIRST_PASS_SUBSAMPLE, FIRST_PASS_MARGIN, WIDE_PASS_MARGIN, FIRST_PASS_MIN_SECONDS) == (3, 0.2, 0.2, 600)
    assert quality.SPACINGS == (12, 6, 3) and quality.MIN_SCORED == 5_000 and quality.FINAL_SCORED == 10_000


def test_the_spacing_is_the_widest_that_still_scores_five_thousand_frames():
    """What it tests: about 60,700 frames or more (42 minutes at 24 a second) give every 12th, about 30,400 or more
    (21 minutes) every 6th, anything shorter every 3rd.

    The spacings shift along by one frame every 97, so "every 12th" scores 8 frames in 97, a little under one in 12.
    """
    assert [quality.spacing_for(n) for n in (121_300, 60_700, 60_600, 30_400, 30_300, 14_400)] == [12, 12, 6, 6, 3, 3]
    assert quality.scored_count(60_700, 12) >= 5_000 > quality.scored_count(60_600, 12)
    assert quality.scored_count(30_400, 6) >= 5_000 > quality.scored_count(30_300, 6)
    assert quality.scored_count(97 * 100, 12) == 800 and quality.scored_count(97 * 100, 6) == 1600


@pytest.mark.parametrize("frames, spacing", [(FILM, 12), (EPISODE, 6), (SHORT, 6), (BRIEF, 3)])
def test_a_clear_result_at_the_first_spacing_is_not_scored_again(job, frames, spacing):
    """What it tests: each length starts at its spacing, and a result well clear of both limits stands."""
    p, info, best, asked = job({spacing: (97.0, 93.0)}, frames=frames)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [spacing] and len(passes) == 1 and row(checks)["ok"]
    assert f"every {spacing}" in coverage(checks) and "That result stood" in coverage(checks)
    assert all(c["ok"] for c in checks), "the frame count is checked on the frames that were scored"


def test_a_wide_result_near_a_limit_is_followed_by_every_third_frame(job):
    """What it tests: every 12th frame says 92.15, inside 0.2 of the floor; every 3rd frame says 92.6 and decides."""
    p, info, best, asked = job({12: (97.0, 92.15), 3: (97.0, 92.6)})
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [12, 3] and [x["subsample"] for x in passes] == [12, 3]
    assert row(checks)["ok"] and round(score.p1, 2) == 92.6
    assert "Then every 3rd frame" in coverage(checks) and "within 0.2 of a limit" in coverage(checks) and "That result stands" in coverage(checks)
    assert "coverage_check" not in p.detail, "nothing to compare unless every frame was scored"


def test_a_wide_result_a_quarter_point_clear_now_stands(job):
    """What it tests: 0.25 above the floor at every 12th frame brought a second pass under the old margin of 0.3; under 0.2 it stands."""
    p, info, best, asked = job({12: (97.0, 92.25)})
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [12] and row(checks)["ok"] and "both at least 0.2 above their limits" in coverage(checks)


@pytest.mark.parametrize("low, passes_quality", [(92.1, True), (92.01, True), (91.95, False)])
def test_on_a_long_file_every_third_frame_decides_however_close_it_is(job, low, passes_quality):
    """What it tests: 12th, then 3rd, and no every-frame pass: every 3rd frame scored far more than 10,000 frames, so its result stands either way."""
    p, info, best, asked = job({12: (97.0, 92.1), 3: (97.0, low)})
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [12, 3] and row(checks)["ok"] is passes_quality and round(score.p1, 2) == low
    assert "is not repeated on every frame" in coverage(checks) and "Then every frame" not in coverage(checks)
    assert "coverage_check" not in p.detail


def test_a_mid_length_file_is_settled_by_every_third_frame_and_not_by_every_frame(job):
    """What it tests: 25 minutes start at every 6th frame (about 5,900 scored). A result 0.1 from the floor is scored
    again at every 3rd frame, which scores about 11,900 frames: that result stands however close it is."""
    p, info, best, asked = job({6: (97.0, 92.1), 3: (97.0, 92.1)}, frames=SHORT)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [6, 3] and row(checks)["ok"] and "is not repeated on every frame" in coverage(checks)
    assert quality.scored_count(SHORT, 3) >= quality.FINAL_SCORED > quality.scored_count(BRIEF, 3)


def test_every_frame_scoring_still_records_what_each_spacing_would_have_said(job):
    """What it tests: with fewer than 10,000 frames at every 3rd, a close result is settled by every frame and the comparison is recorded."""
    p, info, best, asked = job({3: (97.0, 92.1), 1: (97.0, 91.9)}, frames=BRIEF)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [3, 1] and not row(checks)["ok"] and round(score.p1, 1) == 91.9
    record = p.detail["coverage_check"][0]
    assert record["every_frame"]["p1"] == 91.9 and record["first_pass"]["subsample"] == 3
    assert [x["subsample"] for x in record["earlier_passes"]] == [3]
    for name in ("every_3rd", "every_6th", "every_12th"):
        assert record[name]["from"] == "the every-frame scores" and record[name]["frames"] > 1_000, name


def test_a_wide_result_clearly_below_a_limit_fails_without_a_second_pass(job):
    """What it tests: a miss by more than 0.2 at every 12th frame is a miss; no time is spent confirming it."""
    p, info, best, asked = job({12: (97.0, 91.5)})
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [12] and not row(checks)["ok"] and "more than 0.2 below" in coverage(checks)


def test_a_wide_result_just_below_a_limit_gets_its_second_look(job):
    """What it tests: a miss by 0.1 at every 6th frame is not final; every 3rd frame reads 92.3 and the file passes."""
    p, info, best, asked = job({6: (97.0, 91.9), 3: (97.0, 92.3)}, frames=EPISODE)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [6, 3] and row(checks)["ok"]


def test_the_mean_is_held_to_the_same_margins(job):
    """What it tests: a mean within 0.2 of the target also brings the denser pass, not only the 1% low."""
    p, info, best, asked = job({12: (96.15, 95.0), 3: (96.5, 95.0)})
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [12, 3]


def test_a_file_too_short_for_ten_thousand_frames_goes_from_every_third_to_every_frame(job):
    """What it tests: under 10,000 frames at every 3rd frame, a result within 0.2 of a limit is settled by every frame; a clear one stands."""
    p, info, best, asked = job({3: (97.0, 92.1), 1: (97.0, 92.15)}, frames=BRIEF)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [3, 1] and row(checks)["ok"] and "Then every frame" in coverage(checks)
    clear = job({3: (97.0, 92.25)}, frames=BRIEF)
    checks, score, passes = clear[0]._verify(clear[1], [], clear[2], 1)
    assert clear[3] == [3] and "That result stood" in coverage(checks)


def test_a_file_under_ten_minutes_keeps_every_frame(job):
    """What it tests: 9 minutes 59 seconds is scored on every frame, and the reason is given."""
    p, info, best, asked = job({1: (97.0, 92.6)}, frames=599 * 24)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [1] and "under 10 minutes" in coverage(checks)


def test_a_setting_of_every_frame_is_always_every_frame(job):
    """What it tests: "Full: every frame" stays selectable, and then records what 3, 6 and 12 would have said."""
    p, info, best, asked = job({1: (97.0, 92.6)}, setting=1)
    checks, score, passes = p._verify(info, [], best, 1)
    assert asked == [1] and coverage(checks) == "every frame (your setting)"
    record = p.detail["coverage_check"][0]
    assert {"every_frame", "every_3rd", "every_6th", "every_12th"} <= set(record) and "first_pass" not in record


def test_a_retry_follows_the_same_rule(job):
    """What it tests: a second attempt is scored like a first one; it no longer forces a denser pass."""
    p, info, best, asked = job({12: (97.0, 93.5)})
    p._verify(info, [], best, 2)
    assert asked == [12]


def test_pictures_missing_from_the_output_fail_the_frame_count(job):
    """What it tests: 5,000 frames short ends the scoring early, and the count of scored frames shows it at every 12th frame too."""
    p, info, best, asked = job({12: (97.0, 93.0)}, short_by=5000)
    checks, score, passes = p._verify(info, [], best, 1)
    assert not row(checks, "frame count")["ok"] and "of the 14252 that every 12th frame scores" in row(checks, "frame count")["detail"]


def test_the_encodes_own_frame_count_is_held_against_the_source(job):
    """What it tests: the output's packet listing must hold as many frames as the encoder was given, whatever was scored."""
    p, info, best, asked = job({12: (97.0, 93.0)}, packets=FILM - 1000)
    checks, score, passes = p._verify(info, [], best, 1)
    assert not row(checks, "frame count")["ok"] and f"the output holds {FILM - 1000} video frames" in row(checks, "frame count")["detail"]
    fine = job({12: (97.0, 93.0)}, packets=FILM - 1)
    checks, score, passes = fine[0]._verify(fine[1], [], fine[2], 1)
    assert row(checks, "frame count")["ok"]
    unknown = job({12: (97.0, 93.0)}, packets=0)   # no listing (an ffmpeg build without it): the scored count alone decides
    checks, score, passes = unknown[0]._verify(unknown[1], [], unknown[2], 1)
    assert row(checks, "frame count")["ok"]


def test_the_recorded_third_frame_result_follows_the_real_selection():
    """What it tests: "every 3rd" taken from every-frame scores drops one frame in 97 and keeps every 3rd of the rest, as the real pass does."""
    frames = [float(n) for n in range(970)]
    kept = quality.as_spaced(frames, 3)
    fed = [n for n in range(970) if n % quality.DRIFT_PERIOD != quality.DRIFT_PERIOD - 1]
    assert kept == [float(n) for n in fed[::3]] and len(kept) == quality.frames_fed(970, 3) // 3
    assert quality.as_spaced(frames, 1) == frames


def test_older_coverage_choices_become_automatic(tmp_path, monkeypatch):
    """What it tests: a stored or imported "every 3rd" or "every 5th" reads as Automatic; "every frame" stays; Automatic is the default."""
    assert config.DEFAULTS["verify_subsample"] == 0
    assert [config.clean_setting("verify_subsample", v) for v in (0, 1, 3, 5)] == [0, 1, 0, 0]
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    from vc.db import Database
    db = Database()
    db._exec("INSERT INTO settings(key, value) VALUES('verify_subsample', '5')")
    assert db.settings()["verify_subsample"] == 0
    db._exec("UPDATE settings SET value='1' WHERE key='verify_subsample'")
    assert db.settings()["verify_subsample"] == 1
