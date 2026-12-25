"""The lowest-scoring moments of a verified file: where to look first when the output is checked by eye.

What is tested: the three lowest-scoring frames of the pass that decided are recorded with their
time in the file, each at least ten seconds from the others so that one bad scene does not take
all three places; on a spaced pass the times are those of the frames that were really scored; and
the list is in the job's detail, which the details page and both exports carry. The scoring is
replaced by fixed numbers, so no ffmpeg is needed. What each test checks is stated in its first line.
"""
from types import SimpleNamespace as NS

from vc import pipeline, quality
from vc.pipeline import LOWEST_APART, LOWEST_MOMENTS, Pipeline
from vc.probe import MediaInfo


def test_the_rule_in_numbers():
    """What it tests: three moments, ten seconds apart."""
    assert (LOWEST_MOMENTS, LOWEST_APART) == (3, 10.0)


def test_one_bad_scene_takes_one_place():
    """What it tests: 50 low frames in a row count once; the second and third places go to other moments, lowest first."""
    scores = [97.0] * 24 * 600
    for n in range(2400, 2450):          # one bad scene at 1:40
        scores[n] = 80.0 + (n - 2400) * 0.01
    scores[7200], scores[12000] = 85.0, 90.0   # 5:00 and 8:20
    found = quality.lowest_moments(scores, len(scores), 1, 24.0)
    assert [(m["frame"], m["seconds"], m["vmaf"]) for m in found] == [(2400, 100.0, 80.0), (7200, 300.0, 85.0), (12000, 500.0, 90.0)]


def test_moments_keep_their_distance_in_both_directions():
    """What it tests: a frame 9 seconds before or after a picked one is passed over; one 10 seconds away is taken."""
    scores = [97.0] * 24 * 120
    scores[1200], scores[1200 - 216], scores[1200 + 216], scores[1200 + 240] = 70.0, 71.0, 72.0, 73.0
    found = quality.lowest_moments(scores, len(scores), 1, 24.0)
    assert [m["frame"] for m in found][:2] == [1200, 1440]
    assert all(abs(a["seconds"] - b["seconds"]) >= 10 for a in found for b in found if a is not b)


def test_a_spaced_pass_names_the_frames_it_really_scored():
    """What it tests: at every 12th and every 3rd frame, the time of a score is the time of the file's frame it belongs to."""
    total = 97 * 300
    for spacing in (12, 6, 3):
        numbers = quality.scored_frames(total, spacing)
        scores = [97.0] * len(numbers)
        scores[1000] = 60.0
        (worst, *_rest) = quality.lowest_moments(scores, total, spacing, 25.0)
        assert worst["frame"] == numbers[1000] and worst["seconds"] == round(numbers[1000] / 25.0, 2) and worst["vmaf"] == 60.0


def test_a_short_file_gives_fewer_moments_and_nothing_breaks_without_a_frame_rate():
    """What it tests: 15 seconds hold two moments ten seconds apart, not three; no scores or no frame rate give an empty list."""
    scores = [90.0 + n * 0.001 for n in range(24 * 15)]
    assert len(quality.lowest_moments(scores, len(scores), 1, 24.0)) == 2
    assert quality.lowest_moments([], 0, 1, 24.0) == [] and quality.lowest_moments(scores, len(scores), 1, 0.0) == []


def test_a_verification_records_the_moments_of_the_pass_that_decided(monkeypatch, tmp_path):
    """What it tests: after a pass at every 12th frame the detail holds three moments, says they are of the frames scored, and times them by the measured frame rate."""
    frames = 172800
    duration = frames / 24.0

    class NoDatabase:
        def update_job(self, *args, **kwargs):
            pass

    p = Pipeline.__new__(Pipeline)
    p.s = {"verify_subsample": 0, "vmaf_floor": 92.0, "vmaf_target": 96.0, "codec": "hevc"}
    p.db, p.job, p.detail, p.cancel, p.workdir, p.temp_out = NoDatabase(), {"id": 1, "path": "source.mkv"}, {}, None, str(tmp_path), "out.mkv"
    p._decoded_frames, p._audio_rows, p._margin_missed, p._held_back, p._encoded_packets = frames, [], None, [], frames
    p._last_write, p._marked = 0.0, ""
    p.work, p._rate_mark = pipeline.Work(None, "test"), None
    info = MediaInfo(path="source.mkv", size=10**9, duration=duration, container="matroska", v_index=0, codec="h264",
                     width=320, height=180, fps=24.0, fps_nominal=24.0, frames=frames)
    out = MediaInfo(path="out.mkv", size=10**8, duration=duration, container="matroska", v_index=0, codec="hevc",
                    width=320, height=180, fps=24.0, fps_nominal=24.0, frames=frames, bit_depth=10)
    numbers = quality.scored_frames(frames, 12)

    def fake_scoring(distorted, reference, info_, workdir, subsample=1, **kwargs):
        assert kwargs["frames"] == frames, "the scoring is told how many frames the file holds, for its progress"
        scores = [97.0] * len(numbers)
        scores[100], scores[5000], scores[9000] = 93.0, 94.0, 95.0
        return scores

    monkeypatch.setattr(pipeline, "probe", lambda path: out)
    monkeypatch.setattr(quality, "vmaf_frames", fake_scoring)
    checks, score, passes = p._verify(info, [], NS(score=NS(p1=93.0, mean=97.0)), 1)
    low = p.detail["lowest_moments"]
    assert low["attempt"] == 1 and low["of"] == "the frames scored (every 12th frame)" and low["apart_seconds"] == 10.0
    assert [m["frame"] for m in low["moments"]] == [numbers[100], numbers[5000], numbers[9000]]
    assert [m["vmaf"] for m in low["moments"]] == [93.0, 94.0, 95.0]
    assert low["moments"][0]["seconds"] == round(numbers[100] / 24.0, 2)
