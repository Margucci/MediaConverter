"""A sample whose excerpt does not start at time zero is cut where its span really begins, so no picture is lost.

What is tested: a sample is a stream copy of the source, and only its last seconds are encoded and scored: a
filter drops the pictures before the span's start. That start was taken from the times the excerpt stores,
which is what ffprobe lists. ffmpeg counts from the excerpt's own start time, and an excerpt that opens with
a keyframe followed by pictures shown before it (an open group of pictures, 60 fps HEVC in MP4) starts one to
three pictures above zero. The filter then cut that much too late: the trial lost the span's first one to
three pictures on both sides, the counts did not agree with the packets, a recount by ffprobe saw nothing
wrong, and the job fell back to the slower per-sample method with a warning. Now the filter cuts at the
span's start as ffmpeg counts it. Every clip is made up. What each test checks is stated in its first line.
"""
import subprocess

import pytest

from tests.standins import open_groups_at_sixty
from vc import hardware, probe, quality
from vc.encoders import candidates
from vc.tools import FFMPEG

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
LENGTH = 3.0
BEFORE = (3, 2, 1)   # pictures before a keyframe's own time at which the three samples are asked for


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    folder = tmp_path_factory.mktemp("sixty")
    path = folder / "Harbour Lights.mp4"
    keyframes = open_groups_at_sixty(path)
    return path, keyframes, folder


def cut(clip, monkeypatch, name):
    """Three samples, each asked for a few pictures before a keyframe: the places where the excerpt starts above zero."""
    path, keyframes, folder = clip
    work = folder / name
    work.mkdir()
    places = [keyframes[5 + 3 * n] - before / 60 + 0.002 for n, before in enumerate(BEFORE)]
    monkeypatch.setattr(quality, "sample_points", lambda duration, count, length: places)
    info = probe.probe(str(path))
    return info, quality.extract_samples(info, str(work), len(places), LENGTH), work


def passed(sample, at):
    """How many pictures ffmpeg passes on when the excerpt is cut at `at`."""
    shown = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-i", sample.path, "-vf", f"{quality.trim_filter(at)},showinfo", "-f", "null", "-"],
                           capture_output=True, text=True, check=True).stderr
    return sum(1 for line in shown.splitlines() if "pts_time:" in line and " n:" in line)


def test_such_an_excerpt_starts_above_zero_and_a_recount_sees_nothing_wrong(clip, monkeypatch):
    """What it tests: each of the three excerpts states a start of one to three pictures, and ffprobe lists as many pictures in the span as it has packets."""
    info, samples, _ = cut(clip, monkeypatch, "starts")
    assert [round(s.shift * 60) for s in samples] == list(BEFORE), [s.shift for s in samples]
    assert all(s.start > s.shift for s in samples)
    assert [quality._decoded_in_span(s.path, s.start) for s in samples] == [s.frames for s in samples]
    assert not quality.recount_samples(samples, info)


def test_the_cut_at_the_stored_time_loses_the_first_pictures_and_the_new_cut_none(clip, monkeypatch):
    """What it tests: cut at the stored start, ffmpeg passes one to three pictures fewer than the span has; cut where the sample now says, it passes all of them."""
    _, samples, _ = cut(clip, monkeypatch, "cuts")
    assert [s.frames - passed(s, s.start) for s in samples] == list(BEFORE)
    assert [passed(s, s.cut_at) for s in samples] == [s.frames for s in samples]
    assert all(abs(s.cut_at - (s.start - s.shift)) < 1e-9 for s in samples)


def test_an_excerpt_that_starts_at_zero_is_cut_as_before():
    """What it tests: with no start time of its own a sample is cut at its stored start, a sample that is scored whole is not cut, and a start below the shift never turns the cut off."""
    assert quality.Sample("a.mkv", 1.25, 0, 90).cut_at == 1.25
    assert quality.Sample("a.mkv", 0.0, 0, 90, shift=0.033).cut_at == 0.0
    assert 0 < quality.Sample("a.mkv", 0.02, 0, 90, shift=0.033).cut_at < 0.001


def test_a_file_whose_start_cannot_be_read_counts_as_starting_at_zero(tmp_path):
    """What it tests: a file ffprobe cannot read gives a start of 0, so the sample is cut as it always was."""
    assert quality.starts_at(str(tmp_path / "missing.mkv")) == 0.0


@real
def test_the_one_process_trial_scores_every_picture_and_stays(clip, monkeypatch):
    """What it tests: the one-process trial encodes and scores exactly the pictures the samples' packets count, and the job is not sent to the other method."""
    info, samples, work = cut(clip, monkeypatch, "combined")
    state, spent = {"method": "combined"}, {"encode": 0.0, "score": 0.0}
    frames, _, _ = quality.run_trial(samples, candidates("libx265", "fast", False)[0], 26, info, str(work), spent, state=state)
    assert len(frames) == sum(s.frames for s in samples)
    assert state["method"] == "combined" and "fallback" not in state and "recounted" not in state


@real
def test_the_per_sample_trial_scores_every_picture_too(clip, monkeypatch):
    """What it tests: the per-sample method, which cuts with the same filter, scores every picture of every sample and notes none as short."""
    info, samples, work = cut(clip, monkeypatch, "separate")
    state, spent = {"method": "separate"}, {"encode": 0.0, "score": 0.0}
    frames, _, _ = quality.run_trial(samples, candidates("libx265", "fast", False)[0], 26, info, str(work), spent, state=state)
    assert len(frames) == sum(s.frames for s in samples)
    assert not state.get("short")
