"""A sample that decodes to fewer pictures than it has packets is counted, cut again when it lacks many, and never fails the job.

What is tested: samples are stream copies that start at the nearest packet marked as a keyframe. Where that
mark is wrong, the decoder gives nothing until the next real keyframe and reports no failure, so a sample
came out short (seen: one sample a few dozen pictures short on a film whose every picture decodes). Until this
version any shortfall, even of one picture, sent the whole job back to the slower per-sample method with a
warning. Now the pictures each sample really decodes to are counted after the first mismatch: 1 or 2 short
stands as it is; more than that and the sample is cut again from 10 seconds earlier, then from another
place; a sample that gives no picture wherever it is cut is left out. Every figure is made up. What each
test checks is stated in its first line.
"""
import pytest

from tests.standins import convert, counts, false_keyframe_marks, with_empty_packets
from vc import config, hardware, probe, quality
from vc.encoders import candidates

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    (tmp_path / "work").mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def cut(path, work, count=4):
    info = probe.probe(str(path))
    return info, quality.extract_samples(info, str(work), count, 3)


def trial(info, samples, work, method):
    state, spent = {"method": method}, {"encode": 0.0, "score": 0.0}
    frames, size, _ = quality.run_trial(samples, candidates("libx265", "fast", False)[0], 26, info, str(work), spent, state=state)
    return frames, state


def test_the_stand_in_decodes_in_full_and_its_samples_do_not(place):
    """What it tests: the made-up file gives every picture when read from its start, while samples cut at a false keyframe mark come out short."""
    media, tmp = place
    film = media / "Night Train.mkv"
    assert false_keyframe_marks(film) >= 40
    packets, pictures = counts(film)
    assert packets == pictures == 48 * 24
    info, samples = cut(film, tmp / "work")
    short = [s.frames - quality._decoded_in_span(s.path, s.start) for s in samples]
    assert all(s.frames == 72 for s in samples) and max(short) > 30, short


def test_a_sample_short_by_many_is_cut_again_from_earlier_and_is_whole(place):
    """What it tests: after the recount every sample decodes to all 72 pictures of its span, from a cut that opens earlier; nothing is noted as short."""
    media, tmp = place
    film = media / "Night Train.mkv"
    false_keyframe_marks(film)
    info, samples = cut(film, tmp / "work")
    before = [(s.at, s.start) for s in samples]
    state: dict = {}
    assert quality.recount_samples(samples, info, None, state) is True
    assert [s.frames for s in samples] == [72] * 4 and not any(s.empty for s in samples)
    assert [quality._decoded_in_span(s.path, s.start) for s in samples] == [72] * 4
    assert all(s.at == at and s.start > start for s, (at, start) in zip(samples, before)), "the same place in the film, opened earlier"
    assert "short" not in state
    assert not [p.name for p in (tmp / "work").iterdir() if ".cut" in p.name], "no spare cut is left behind"


@real
def test_the_quick_method_goes_on_after_the_recount(place):
    """What it tests: a trial on such samples ends in the one-process method with every picture scored and no fallback."""
    media, tmp = place
    film = media / "Night Train.mkv"
    false_keyframe_marks(film)
    info, samples = cut(film, tmp / "work")
    frames, state = trial(info, samples, tmp / "work", "combined")
    assert len(frames) == 4 * 72 and state["method"] == "combined" and "fallback" not in state and "short" not in state


@real
def test_a_sample_one_or_two_short_stands_with_no_fallback_and_no_note(place):
    """What it tests: samples holding a packet or two that give no picture keep their place, are scored with what they decode to, and nothing is recorded."""
    media, tmp = place
    film = media / "Harbour Lights.mkv"
    with_empty_packets(film, seconds=40, every=40)
    info, samples = cut(film, tmp / "work")
    lacking = [s.frames - quality._decoded_in_span(s.path, s.start) for s in samples]
    assert max(lacking) in (1, 2) and sum(lacking) >= 1, lacking
    before = [(s.path, s.start, s.bytes) for s in samples]
    expected = sum(s.frames for s in samples) - sum(lacking)
    frames, state = trial(info, samples, tmp / "work", "combined")
    assert len(frames) == expected
    assert state["method"] == "combined" and "fallback" not in state and "short" not in state
    assert [(s.path, s.start, s.bytes) for s in samples] == before, "no sample was cut again"


@real
def test_a_sample_that_gives_no_picture_is_left_out_and_the_job_goes_on(place):
    """What it tests: with one real keyframe in the whole file, the later samples decode to nothing wherever they are cut: they are marked empty, and both methods score the rest."""
    media, tmp = place
    film = media / "Night Train.mkv"
    false_keyframe_marks(film, seconds=40, keyint=960)
    for method in ("separate", "combined"):
        work = tmp / f"work-{method}"
        work.mkdir()
        info, samples = cut(film, work)
        frames, state = trial(info, samples, work, method)
        empty = [s.empty for s in samples]
        assert empty[0] is False and any(empty), empty
        assert len(frames) == sum(s.frames for s in samples if not s.empty) > 0, method


def test_all_samples_empty_is_said_plainly(place, monkeypatch):
    """What it tests: when no sample decodes to a picture the recount raises "no sample of the source decodes to a picture"."""
    media, tmp = place
    film = media / "Night Train.mkv"
    false_keyframe_marks(film, seconds=30)
    info, samples = cut(film, tmp / "work", count=2)
    monkeypatch.setattr(quality, "_decoded_in_span", lambda path, start: 0)
    with pytest.raises(RuntimeError, match="no sample of the source decodes to a picture"):
        quality.recount_samples(samples, info, None, {})


@real
def test_a_whole_conversion_of_such_a_file_has_no_fallback_and_no_warning(place):
    """What it tests: the job of the file with false keyframe marks ends without "sampling_fallback" and without a list of short samples."""
    media, tmp = place
    film = media / "Night Train.mkv"
    false_keyframe_marks(film)
    job = convert(film, tmp / "out", min_savings_pct=0)
    assert job["status"] in ("done", "skipped"), job["message"]
    assert "sampling_fallback" not in job["detail"] and "samples_short" not in job["detail"], job["detail"].get("sampling_fallback")
