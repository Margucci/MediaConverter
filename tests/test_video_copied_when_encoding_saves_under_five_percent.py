"""The video is copied when encoding it would make it less than 5% smaller and the audio alone saves enough.

What is tested: the question "copy the video instead?" is asked wherever the size of the encoded video is
predicted anew, and with the same limit each time: after the search, when no setting fits the size budget,
after further samples lowered the setting, and before a retry after a quality miss. Until this version it
was asked once, and only for a video predicted no smaller at all. The predictions are set by the tests (a
real encoder cannot be steered to 2%); the copy, its checks and the placing of the output are the real ones.
Every figure is made up. What each test checks is stated in its first line.
"""
import dataclasses

import pytest

from tests.standins import convert, hard_video_light_audio, video_md5
from vc import config, hardware, pipeline
from vc.probe import probe

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def film(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    path = media / "Harbour Lights.mkv"
    hard_video_light_audio(path)
    return path, tmp_path / "out"


def predicting(monkeypatch, share):
    """The search's own result, with the sample size set so that the video is predicted at `share` of the source's."""
    found = pipeline.Pipeline._search

    def search(self, encoder, samples, *rest):
        best = found(self, encoder, samples, *rest)
        return best and dataclasses.replace(best, sample_bytes=int(share * sum(x.bytes for x in samples)))
    monkeypatch.setattr(pipeline.Pipeline, "_search", search)


def copied(job, before):
    assert job["status"] == "done" and job["message"].endswith("(video copied, audio converted)"), job["message"]
    assert job["detail"]["video_copy"]["used"] and all(c["ok"] for c in job["detail"]["checks"])
    assert video_md5(job["output_path"]) == before and probe(job["output_path"]).audio[0].codec == "flac"
    return job["detail"]["video_copy"]


def decide(predicted, audio_saved=400, size=1000, video=500, **more):
    """Ask the question alone: a 1,000-byte file with 500 bytes of video; returns what the copy was called with, or None."""
    job = pipeline.Pipeline.__new__(pipeline.Pipeline)
    job.test, job.s, job._src_video_bytes, job._copy_tried = False, {"min_savings_pct": 10}, video, False
    for name, value in more.items():
        setattr(job, name, value)
    asked = []
    job._convert_audio_only = lambda info, plan, grown: asked.append(grown) or True
    info = type("Info", (), {"size": size})()
    answer = job._copy_instead(info, [{"saved_bytes": audio_saved}], predicted)
    assert answer == bool(asked)
    return asked[0] if asked else None


def test_the_limit_is_five_percent_of_the_video():
    """What it tests: a video predicted 2% or 4.9% smaller, the same size or larger is copied; one predicted 5% or 30% smaller is encoded."""
    assert decide(490) == pytest.approx(0.98) and decide(476) == pytest.approx(0.952)
    assert decide(500) == 1.0 and decide(540) == pytest.approx(1.08)
    assert decide(475) is None and decide(350) is None


def test_no_copy_without_enough_audio_saving_and_never_for_a_test_or_twice():
    """What it tests: the audio alone must reach the minimum saving of the whole file; Test bench jobs never copy; a copy that was tried is not tried again."""
    assert decide(490, audio_saved=99) is None and decide(490, audio_saved=0) is None
    assert decide(490, audio_saved=100) == pytest.approx(0.98)
    assert decide(490, test=True) is None
    assert decide(490, _copy_tried=True) is None


def test_with_no_setting_found_the_copy_is_made_without_a_prediction():
    """What it tests: asked with no prediction (no setting fits the budget), the answer is yes when the audio saves enough, and the copy is told there is no figure."""
    assert decide(None) is None and decide(None, audio_saved=50) is None
    job = pipeline.Pipeline.__new__(pipeline.Pipeline)
    job.test, job.s, job._src_video_bytes, job._copy_tried = False, {"min_savings_pct": 10}, 500, False
    seen = []
    job._convert_audio_only = lambda info, plan, grown: seen.append(grown) or True
    assert job._copy_instead(type("Info", (), {"size": 1000})(), [{"saved_bytes": 400}], None) and seen == [None]


@real
def test_a_video_predicted_two_percent_smaller_is_copied(film, monkeypatch):
    """What it tests: with the samples predicting a video at 98% of its size, the job ends verified with the video copied bit for bit."""
    path, out = film
    predicting(monkeypatch, 0.98)
    before = video_md5(path)
    tried = copied(convert(path, out, audio_mode="lossless"), before)
    assert tried["predicted_growth"] == pytest.approx(0.98, abs=0.005)


@real
def test_a_video_predicted_ten_percent_smaller_is_encoded(film, monkeypatch):
    """What it tests: at 90% the question is answered no after the search, so the encode starts (stopped here at its first step)."""
    path, out = film
    predicting(monkeypatch, 0.90)

    class Reached(Exception):
        pass

    def stop(self, *a, **k):
        raise Reached()
    monkeypatch.setattr(pipeline.Pipeline, "_extra_samples", stop)
    with pytest.raises(Reached):
        convert(path, out, audio_mode="lossless")
    assert not out.exists() or not any(out.rglob("*.mkv")), "nothing was copied"


@real
def test_no_setting_within_the_budget_still_copies(film, monkeypatch):
    """What it tests: when the search finds no setting small enough, the file is not kept as "No setting ... would save": the audio alone is the saving."""
    path, out = film

    def search(self, *a, **k):
        self._no_saving = True
        return None
    monkeypatch.setattr(pipeline.Pipeline, "_search", search)
    before = video_md5(path)
    tried = copied(convert(path, out, audio_mode="lossless"), before)
    assert tried.get("predicted_growth") is None


@real
def test_a_setting_lowered_by_further_samples_asks_again(film, monkeypatch):
    """What it tests: 90% after the search (encode), then further samples lower the setting and the video grows to 97%: copied."""
    path, out = film
    predicting(monkeypatch, 0.90)
    monkeypatch.setattr(pipeline.Pipeline, "_extra_samples",
                        lambda self, info, best, saving_when=None: dataclasses.replace(best, q=best.q - 1, sample_bytes=int(best.sample_bytes * 1.08)))
    before = video_md5(path)
    tried = copied(convert(path, out, audio_mode="lossless"), before)
    assert tried["predicted_growth"] == pytest.approx(0.972, abs=0.005)


@real
def test_the_question_is_asked_before_a_retry(film, monkeypatch):
    """What it tests: a whole encode misses the quality target and the retry's setting predicts a video at 98%: the retry is not made, the video is copied."""
    path, out = film
    predicting(monkeypatch, 0.90)
    monkeypatch.setattr(pipeline.Pipeline, "_extra_samples", lambda self, info, best, saving_when=None: best)
    encodes = []
    full = pipeline.Pipeline._encode_full
    monkeypatch.setattr(pipeline.Pipeline, "_encode_full", lambda self, *a, **k: encodes.append(1) or full(self, *a, **k))
    monkeypatch.setattr(pipeline.Pipeline, "_verify", lambda self, info, plan, best, attempt: (
        [{"name": "quality", "ok": False, "detail": "VMAF 94.0 against a target of 96"}], best.score, []))

    def next_attempt(self, cand, q, score, out_size, step, tried):
        others = self.job_size - self._src_video_bytes - self.audio_saved
        return {"cand": cand, "q": q - 1, "size": int(others + 0.98 * self._src_video_bytes), "why": "q lowered by 1 after a miss of 2"}
    monkeypatch.setattr(pipeline.Pipeline, "_next_attempt", next_attempt)
    confirm = pipeline.Pipeline._confirm_audio

    def remember(self, info, plan):
        self.job_size, self.audio_saved = info.size, sum(int(a.get("saved_bytes") or 0) for a in plan)
        return confirm(self, info, plan)
    monkeypatch.setattr(pipeline.Pipeline, "_confirm_audio", remember)
    before = video_md5(path)
    tried = copied(convert(path, out, audio_mode="lossless", max_attempts=3), before)
    assert len(encodes) == 1 and tried["predicted_growth"] == pytest.approx(0.98, abs=0.01)
