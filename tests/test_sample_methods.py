"""The two ways a trial encodes and scores its samples, compared on the same clip with the CPU encoder.

  combined  one encoder process for all samples and one scoring process reading its output
  separate  one of each per sample (the method before 0.6.0)

Needs ffmpeg with libx265 and libvmaf on PATH. What each test checks is stated in its first line.
"""
import subprocess

import pytest

from vc import hardware, probe, quality
from vc.encoders import candidates
from vc.tools import FFMPEG

pytestmark = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """Moving shapes with noise, 40 seconds, keyframes every two seconds and B-frames, like a real source."""
    folder = tmp_path_factory.mktemp("samples")
    path = folder / "source.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=40,noise=alls=10:allf=t",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-g", "48", "-bf", "3", "-pix_fmt", "yuv420p", str(path)], check=True)
    info = probe.probe(str(path))
    work = folder / "work"
    work.mkdir()
    return info, quality.extract_samples(info, str(work), 4, 3), str(work)


def trial(clip, method, q=24, **more):
    info, samples, work = clip
    state, spent = {"method": method}, {"encode": 0.0, "score": 0.0}
    frames, size, rates = quality.run_trial(more.pop("samples", samples), candidates("libx265", "fast", False)[0], q, info, work, spent, state=state, **more)
    return quality.pool(frames), size, rates, state, spent


def test_both_methods_score_the_same_pictures_and_agree(clip):
    """What it tests: the same number of pictures is scored, and size and mean quality agree closely between the methods."""
    _, samples, _ = clip
    expected = sum(s.frames for s in samples)
    assert expected >= 4 * 60 and all(s.frames > 0 for s in samples), "every sample knows how many pictures its span holds"
    one, one_size, _, one_state, spent = trial(clip, "combined")
    each, each_size, _, each_state, _ = trial(clip, "separate")
    assert one_state == {"method": "combined"} and each_state["method"] == "separate"
    assert one.frames == each.frames == expected
    assert abs(one_size - each_size) <= 0.03 * each_size, (one_size, each_size)
    assert abs(one.mean - each.mean) <= 0.3, (one.mean, each.mean)
    assert spent["encode"] > 0 and spent["encode"] == spent["score"], "the two run together, so each took the whole trial"


def test_a_higher_quality_level_gives_a_smaller_output_in_both_methods(clip):
    """What it tests: half a step changes the result the same way in both methods (the CPU encoder takes fractions)."""
    for method in ("combined", "separate"):
        base, base_size, _, _, _ = trial(clip, method, 24)
        half, half_size, _, _, _ = trial(clip, method, 24.5)
        assert half_size < base_size and half.mean < base.mean + 0.05, method


def test_a_wrong_picture_count_falls_back_to_one_process_per_sample(clip, monkeypatch):
    """What it tests: when the pictures scored are not the pictures expected and counting the samples again explains nothing, the trial is repeated the proven way and says why."""
    info, samples, work = clip
    monkeypatch.setattr(quality, "recount_samples", lambda *a, **k: False)
    off = [quality.Sample(s.path, s.start, s.bytes, s.frames + (3 if i == 1 else 0)) for i, s in enumerate(samples)]
    told = []
    state, spent = {"method": "combined", "on_fallback": told.append}, {"encode": 0.0, "score": 0.0}
    frames, size, _ = quality.run_trial(off, candidates("libx265", "fast", False)[0], 24, info, work, spent, state=state)
    assert state["method"] == "separate" and "pictures were encoded" in state["fallback"] and told == [state["fallback"]]
    assert len(frames) == sum(s.frames for s in samples) and size > 0, "the result comes from the separate method"
    again = quality.run_trial(off, candidates("libx265", "fast", False)[0], 24, info, work, spent, state=state)
    assert len(again[0]) == len(frames) and told == [state["fallback"]], "the job stays on the separate method and reports it once"


def test_samples_without_a_picture_count_use_the_separate_method(clip):
    """What it tests: the combined method is only used when every sample's picture count is known."""
    info, samples, work = clip
    unknown = [quality.Sample(s.path, s.start, s.bytes, 0) for s in samples[:2]]
    state = {"method": "combined"}
    frames, _, _ = quality.run_trial(unknown, candidates("libx265", "fast", False)[0], 26, info, work, {"encode": 0.0, "score": 0.0}, state=state)
    assert state["method"] == "separate" and "fallback" not in state and len(frames) > 100


def test_measuring_reports_the_average_and_peak_bitrate_of_the_sample_output(clip):
    """What it tests: Test bench trials record the bitrate the encoder used, in both methods, and leave no file behind."""
    import os
    for method in ("combined", "separate"):
        _, size, rates, _, _ = trial(clip, method, measuring=True)
        assert rates["peak_mbps"] >= rates["avg_mbps"] > 0, method
        seconds = sum(s.frames for s in clip[1]) / 24
        assert abs(rates["avg_mbps"] - size * 8 / seconds / 1e6) <= 0.15 * rates["avg_mbps"], (method, rates, size)
    assert not [name for name in os.listdir(clip[2]) if name.startswith(("trial_", "vmaf_"))]
