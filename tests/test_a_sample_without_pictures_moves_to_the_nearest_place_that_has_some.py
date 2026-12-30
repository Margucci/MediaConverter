"""A sample cut where the source holds one picture is moved to the nearest place that has pictures.

What is tested: a file with a variable frame rate can show one picture for a minute and store nothing
meanwhile. A sample cut inside such a hold had no picture of its own: its trial encode wrote a file with no
picture, the scoring could not open it, and the whole job failed with "ffmpeg exited with code 187" (seen
once, on a long file whose further samples landed in a hold; Retry failed the same way). Now such a sample
is cut again where the source's pictures go on after the hold, or right before the hold when that place
would overlap another sample, and it is left out only when neither place is free. Here: the made-up file
and what a cut inside its hold gives; one sample moved forward and one moved back, clear of each other;
crowded samples are left out, never doubled; both sample methods score every sample; a sample whose
pictures were never counted is counted before it is given up, and one that gives no picture is left out
instead of failing the job; a job's sample search ends and names what it moved;
the further samples of a long file, the step that failed, are cut and scored; the details page has the line.
Not tested here: the full encode of such a file. With the CPU encoder of these checks the output then states
a wrong length and the duration check refuses it (docs/backlog.md, "Open questions"), which is another matter
than the samples. Every figure and name is made up. What each test checks is stated in its first line.
"""
import pathlib
import threading

import pytest

from tests.standins import held_picture
from vc import config, hardware, pipeline, probe, quality
from vc.db import Database
from vc.encoders import candidates
from vc.tools import ToolError, Work

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
APP = (pathlib.Path(__file__).parent.parent / "web" / "app.js").read_text(encoding="utf-8")
HOLD = (40, 102)   # the made-up file shows one picture from second 40 to second 102
LENGTH = 3


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    (tmp_path / "work").mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    film = media / "Harbour Lights.mp4"
    held_picture(film, hold=HOLD)
    return film, tmp_path


def cut(film, work, count=4):
    info = probe.probe(str(film))
    return info, quality.extract_samples(info, str(work), count, LENGTH)


def in_the_hold(info, work, at=57.0):
    """A sample cut inside the hold as it was up to 0.15.2: nothing moved, its pictures not counted."""
    path = str(work / "inside.mkv")
    quality._cut(info, path, at, LENGTH)
    return quality.Sample(path, *quality._span(path, LENGTH), at=at, length=LENGTH)


def trial(info, samples, work, method):
    said = []
    state, spent = {"method": method, "on_fallback": said.append}, {"encode": 0.0, "score": 0.0}
    frames, size, _ = quality.run_trial(samples, candidates("libx265", "fast", False)[0], 26, info, str(work), spent, state=state)
    return frames, state, said


def test_the_stand_in_holds_one_picture_and_a_cut_inside_the_hold_has_none(place):
    """What it tests: the file stores no picture between seconds 40 and 102, and a sample cut there has none in its span."""
    film, tmp = place
    info = probe.probe(str(film))
    times = quality._picture_times(info, "0%150")
    assert len(times) == (150 - 62) * 24 and not [t for t in times if HOLD[0] <= t < HOLD[1] - 0.001]
    assert in_the_hold(info, tmp / "work").frames == 0


def test_one_sample_moves_to_where_the_pictures_go_on_and_one_to_before_the_hold(place):
    """What it tests: of four samples two lie in the hold: the first is cut where the pictures go on, the second right before the hold; all four have pictures and none overlaps another."""
    film, tmp = place
    info, samples = cut(film, tmp / "work")
    assert samples.moved == [{"at": 57.0, "to": 102.0}, {"at": 90.0, "to": 36.0}]
    assert len(samples) == 4 and all(s.frames >= 60 for s in samples), [s.frames for s in samples]
    places = sorted(s.at for s in samples)
    assert all(later - earlier >= LENGTH for earlier, later in zip(places, places[1:])), places
    assert all(not HOLD[0] <= s.at < HOLD[1] - 0.05 for s in samples), places
    assert [quality._decoded_in_span(s.path, s.start) for s in samples] == [s.frames for s in samples], "each decodes to the pictures it counts"
    assert not [p.name for p in (tmp / "work").iterdir() if ".moved" in p.name], "no spare cut is left behind"


def test_a_sample_is_left_out_only_when_no_place_nearby_is_free(place):
    """What it tests: with 25 samples packed closely, those in the hold find both places taken and are left out; no sample is doubled and every one kept has pictures."""
    film, tmp = place
    info, samples = cut(film, tmp / "work", count=25)
    assert samples.moved and all(m["to"] is None for m in samples.moved), samples.moved
    assert len(samples) + len(samples.moved) == 25 and all(s.frames > 0 for s in samples)
    places = sorted(s.at for s in samples)
    assert all(later - earlier >= LENGTH for earlier, later in zip(places, places[1:])), places


def test_a_file_without_a_hold_is_cut_as_before(place):
    """What it tests: nothing is moved and nothing is asked of the source when every sample has pictures."""
    film, tmp = place
    plain = film.with_name("Night Train.mp4")
    held_picture(plain, seconds=60, hold=(70, 80))   # the hold lies past the end: an ordinary file
    asked = []
    original = quality.nearest_pictures
    quality.nearest_pictures = lambda *a, **k: asked.append(a) or original(*a, **k)
    try:
        info, samples = cut(plain, tmp / "work")
    finally:
        quality.nearest_pictures = original
    assert samples.moved == [] and len(samples) == 4 and not asked


def test_when_the_source_cannot_be_asked_the_sample_stays_as_it_was(place, monkeypatch):
    """What it tests: if looking for the next picture fails, nothing is moved or left out: the samples come back uncounted, as before."""
    film, tmp = place

    def fails(info, interval):
        raise ToolError("ffprobe exited with code 1", "made-up failure")
    monkeypatch.setattr(quality, "_picture_times", fails)
    info, samples = cut(film, tmp / "work")
    assert samples.moved == [] and len(samples) == 4 and sorted(s.frames == 0 for s in samples) == [False, False, True, True]


@real
def test_both_sample_methods_score_every_sample(place):
    """What it tests: a trial on the moved samples scores every picture with either method, and the one-process method is kept (no fallback)."""
    film, tmp = place
    for method in ("combined", "separate"):
        work = tmp / f"work-{method}"
        work.mkdir()
        info, samples = cut(film, work)
        frames, state, said = trial(info, samples, work, method)
        assert len(frames) == sum(s.frames for s in samples) > 240, method
        assert state["method"] == method and "fallback" not in state and not said, state.get("fallback")


@real
def test_a_sample_that_gives_no_picture_is_left_out_instead_of_failing_the_job(place):
    """What it tests: a sample from inside the hold as 0.15.2 cut it (uncounted, no picture) no longer ends the trial with a tool error: it is found empty and the others are scored."""
    film, tmp = place
    info, samples = cut(film, tmp / "work")
    bad = in_the_hold(info, tmp / "work")
    mixed = [samples[0], bad, samples[3]]
    frames, state, said = trial(info, mixed, tmp / "work", "separate")
    assert bad.empty is True and len(frames) == samples[0].frames + samples[3].frames
    assert not said, "the method was the per-sample one already"


def test_a_sample_whose_pictures_were_never_counted_is_counted_by_the_recount(place):
    """What it tests: the recount no longer passes over a count of 0: a sample with pictures gets its count, one without is marked empty."""
    film, tmp = place
    info, samples = cut(film, tmp / "work")
    good, bad = samples[0], in_the_hold(info, tmp / "work")
    pictures, good.frames = good.frames, 0
    assert quality.recount_samples([good, bad], info, None, {}) is True
    assert good.frames == pictures and good.empty is False and bad.empty is True


@real
def test_the_search_of_a_whole_job_ends_and_names_what_it_moved(place):
    """What it tests: a job on the file runs its sample search to the end with the one-process method, and its details name the two moved samples."""
    film, tmp = place
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": LENGTH, "hardware": "cpu", "vmaf_floor": 60.0})
    job_id = db.add_job(str(film), root=str(film.parent.parent), kind="test", options={"test_depth": "samples"})
    pipeline.Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    job = db.get_job(job_id)
    assert job["status"] == "done", job["message"]
    assert job["detail"]["samples_moved"] == [{"at": 57.0, "to": 102.0}, {"at": 90.0, "to": 36.0}]
    assert "sampling_fallback" not in job["detail"] and "samples_short" not in job["detail"]


class NoDatabase:
    def update_job(self, *args, **kwargs):
        pass


@real
def test_the_further_samples_of_a_long_file_are_scored_where_the_job_failed(place, monkeypatch):
    """What it tests: the step that ended with "ffmpeg exited with code 187": 25 further samples of a file with a hold are cut, those in the hold are moved or left out, and the rest are scored."""
    film, tmp = place
    info = probe.probe(str(film))
    monkeypatch.setattr(pipeline, "LONG_FILE_SECONDS", 60)   # the made-up file counts as long
    p = pipeline.Pipeline.__new__(pipeline.Pipeline)
    p.s = {"vmaf_target": 60.0, "vmaf_floor": 50.0, "sample_margin": 0.5, "sample_seconds": LENGTH, "min_savings_pct": 0}
    p.db, p.job, p.detail, p.cancel, p.workdir, p.test = NoDatabase(), {"id": 1, "path": str(film)}, {}, None, str(tmp / "work"), False
    p._margin_missed, p._results, p._last_write, p._marked = None, [], 0.0, ""
    said = []
    p._trial_state = {"method": "combined", "on_fallback": said.append}
    p.work, p._rate_mark = Work(None, "test"), None
    cand = candidates("libx265", "fast", False)[0]
    best = quality.SearchResult(cand, 26, quality.Score(70.0, 50.5, 45.0, 864), 600, [])   # a close call: 0.5 above the floor
    assert p._extra_samples(info, best) is best
    extra, moved = p.detail["extra_samples"], p.detail["samples_moved"]
    assert 0 < extra["samples"] < 25 and extra["samples"] + len(moved) == 25, (extra["samples"], moved)
    assert extra["rounds"] and extra["rounds"][0]["passed"] is True and extra["rounds"][0]["bytes"] > 0
    assert all(HOLD[0] <= m["at"] < HOLD[1] for m in moved) and moved == sorted(moved, key=lambda m: m["at"])
    assert not said and p._trial_state["method"] == "combined", said


def test_the_details_page_names_the_moved_samples():
    """What it tests: the details have a line for the moved samples, with each place and where it went or that it was left out."""
    assert 'd.samples_moved && d.samples_moved.length ? h("div", { class: "msg", id: "samples-moved" }' in APP
    assert '`${clock(x.at)} ${x.to === null ? "left out, no place nearby" : `moved to ${clock(x.to)}`}`' in APP
