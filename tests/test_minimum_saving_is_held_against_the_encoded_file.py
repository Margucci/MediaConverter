"""The minimum saving is held against the encoded file's real size, right after the encode and before the verification.

What is tested: the minimum saving used to be held against predictions only. A prediction rests on a few
short samples; a file whose samples compress better than the rest came out well under it, was verified for
minutes and then replaced its original with less saved than the minimum. Now the size of the encoded file is
read the moment the encode ends. A file that saves less than the minimum is not verified and the original is
kept; where the audio alone saves enough, the video is copied instead; a copy is held to the same minimum
before its own verification. A Test bench job still runs to its end. What each test checks is stated in its
first line.
"""
import contextlib
import os
import subprocess
import types

import pytest

from tests.standins import convert, hard_video_light_audio
from vc import config, hardware, learn, pipeline
from vc.db import Database
from vc.tools import FFMPEG

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def clip(path, seconds=24):
    """A clean clip that an encode to the quality target makes far smaller."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=24:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=f=440:d={seconds}:r=48000", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "fast",
                    "-crf", "10", "-c:a", "aac", "-b:a", "96k", str(path)], check=True)


def padded(self, info, share):
    short = int(share * info.size) - os.path.getsize(self.temp_out)
    assert short > 0, "the stand-in must come out under the share asked for"
    with open(self.temp_out, "ab") as out:
        out.write(b"\0" * short)


def grown(monkeypatch, share):
    """Make every full encode come out at `share` of its source, as a file does whose samples were easier than the rest.

    The real encode runs first; bytes are then added to its output. Nothing reads them: the test is that
    such an output is never verified. Returns the list that counts the verifications that were started.
    """
    verified = []
    encode, verify = pipeline.Pipeline._encode_full, pipeline.Pipeline._verify

    def encode_full(self, info, *rest):
        encode(self, info, *rest)
        padded(self, info, share)

    def counted(self, *args):
        verified.append(1)
        return verify(self, *args)
    monkeypatch.setattr(pipeline.Pipeline, "_encode_full", encode_full)
    monkeypatch.setattr(pipeline.Pipeline, "_verify", counted)
    return verified


@real
def test_a_file_that_saves_enough_is_verified_and_its_real_size_is_noted(place):
    """What it tests: an ordinary conversion is verified as before, and the size noted after the encode is the size of the output."""
    media, tmp = place
    film = media / "Night Train.mkv"
    clip(film)
    job = convert(film, tmp / "out")
    assert job["status"] == "done", job["message"]
    noted = job["detail"]["encoded"]
    assert noted["size"] == job["output_size"] and noted["attempt"] == 1 and "predicted_saving_pct" not in noted
    assert noted["saving_pct"] == job["detail"]["result"]["saving_pct"] >= 10
    assert job["detail"]["attempts"][-1]["checks"] and "then" not in job["detail"]["attempts"][-1]


@real
def test_an_encode_that_saves_less_than_the_minimum_is_not_verified_and_the_original_stays(place, monkeypatch):
    """What it tests: predicted above the 10% minimum, encoded at 7% saved: no verification starts, nothing is left in the output folder, the original is untouched, and the reason names both figures."""
    media, tmp = place
    film = media / "Night Train.mkv"
    clip(film)
    before = film.read_bytes()
    verified = grown(monkeypatch, 0.93)
    job = convert(film, tmp / "out")
    assert job["status"] == "skipped", job["message"]
    assert job["message"].startswith("The encoded file saves 7.0%, below the 10% threshold (") and job["message"].endswith("; original kept")
    assert "% was predicted from the samples" in job["message"]
    assert not verified, "the output was verified although it was already known to save too little"
    assert film.read_bytes() == before
    assert not [p for p in (tmp / "out").rglob("*") if p.is_file()], "an output was left behind"
    detail = job["detail"]
    assert detail["encoded"]["saving_pct"] == 7.0 and detail["encoded"]["predicted_saving_pct"] == detail["prediction"]["predicted_saving_pct"] >= 10
    tried = detail["attempts"]
    assert len(tried) == 1 and tried[0]["vmaf"] is None and tried[0]["checks"] == [] and tried[0]["verify_seconds"] == 0
    assert tried[0]["then"].startswith("Not verified: The encoded file saves 7.0%") and tried[0]["encode_seconds"] > 0
    assert "result" not in detail and not detail.get("checks") and "video_copy" not in detail
    assert detail["timing"]["encode_seconds"] > 0 and "verify_seconds" not in detail["timing"]
    row = Database().ledger_row(str(film))
    assert row["outcome"] == "kept" and row["reason"] == job["message"], "the file would be analyzed again at the next scan"
    assert learn.categorize("skipped", job["message"]) == "Saving below the minimum"


@real
def test_an_encode_that_is_not_smaller_is_kept_without_a_verification_even_with_no_minimum(place, monkeypatch):
    """What it tests: with the minimum at 0%, an encode 2% larger than its source is not verified and the original is kept as "not smaller than the source"."""
    media, tmp = place
    film = media / "Night Train.mkv"
    clip(film)
    verified = grown(monkeypatch, 1.02)
    job = convert(film, tmp / "out", min_savings_pct=0)
    assert job["status"] == "skipped" and not verified, job["message"]
    assert job["message"].startswith("The encoded file is not smaller than the source (") and job["message"].endswith("; original kept")
    assert learn.categorize("skipped", job["message"]) == "Output not smaller than the source"
    assert job["detail"]["encoded"]["saving_pct"] == -2.0 and film.exists()


@real
def test_a_lower_minimum_of_the_owner_lets_the_same_file_through_to_its_verification(place, monkeypatch):
    """What it tests: with the minimum at 5%, the encode at 7% saved goes on to its verification (which then reads the whole output)."""
    media, tmp = place
    film = media / "Night Train.mkv"
    clip(film)
    verified = grown(monkeypatch, 0.93)
    job = convert(film, tmp / "out", min_savings_pct=5)
    assert verified == [1] and not job["message"].startswith("The encoded file saves"), job["message"]
    assert job["detail"]["encoded"]["saving_pct"] == 7.0 and job["detail"]["attempts"][0]["checks"]


@real
def test_a_copy_of_the_video_is_held_to_the_minimum_before_its_own_verification(place, monkeypatch):
    """What it tests: a video copy that comes out 5% smaller, under the 10% minimum, is thrown away without reading a packet listing, and the file is then judged as without the copy."""
    media, tmp = place
    film = media / "Harbour Lights.mkv"
    hard_video_light_audio(film)
    before = film.read_bytes()
    confirm, listed = pipeline.Pipeline._confirm_audio, []

    def confirm_audio(self, info, plan):
        took = confirm(self, info, plan)
        padded(self, info, 0.95)
        return took
    monkeypatch.setattr(pipeline.Pipeline, "_confirm_audio", confirm_audio)
    monkeypatch.setattr(pipeline.Pipeline, "_video_listing", lambda self, *a: listed.append(a) or ([], None))
    job = convert(film, tmp / "out", audio_mode="lossless")
    tried = job["detail"]["video_copy"]
    assert tried["used"] is False and tried["checks"] == [], tried
    assert tried["why"].startswith("With the video copied and the audio converted the file saves 5.0%, below the 10% threshold (")
    assert not listed, "the copy was verified although it was already known to save too little"
    assert job["status"] == "skipped" and "video copied" not in job["message"], job["message"]
    assert film.read_bytes() == before and not [p for p in (tmp / "out").rglob("*") if p.is_file()]


# The decision alone, on made-up sizes ---------------------------------------------------------

def job_with(tmp_path, out_size, minimum=10.0, prediction=14.6, test=False):
    job = pipeline.Pipeline.__new__(pipeline.Pipeline)
    job.temp_out = str(tmp_path / "out.mkv")
    with open(job.temp_out, "wb") as out:
        out.truncate(out_size)
    job.s, job.test = {"min_savings_pct": minimum, "max_attempts": 3}, test
    job.detail = {"prediction": {"predicted_saving_pct": prediction}, "attempts": []}
    return job, types.SimpleNamespace(size=1_000_000, frames=0)


def test_the_limit_is_the_minimum_itself(tmp_path):
    """What it tests: of a 1,000,000-byte source, an output of 900,000 bytes (10.0%) saves enough; 900,001 bytes do not; the note carries size, saving and the prediction it missed."""
    job, info = job_with(tmp_path, 900_000)
    assert job._real_saving(info, 1) == "" and job.detail["encoded"] == {"attempt": 1, "size": 900_000, "saving_pct": 10.0}
    job, info = job_with(tmp_path, 900_001)
    assert job._real_saving(info, 1) == ("The encoded file saves 9.9%, below the 10% threshold (0.9 MB against 1.0 MB; "
                                         "14.6% was predicted from the samples)"), "a figure under the threshold is never rounded up to it"
    job, info = job_with(tmp_path, 918_000)
    assert job._real_saving(info, 1).startswith("The encoded file saves 8.2%, below the 10% threshold")
    assert job.detail["encoded"] == {"attempt": 1, "size": 918_000, "saving_pct": 8.2, "predicted_saving_pct": 14.6}


def test_a_retry_is_held_against_the_size_it_was_planned_with(tmp_path):
    """What it tests: on a later attempt the reason names the saving that attempt was sized with, not the search's first prediction."""
    job, info = job_with(tmp_path, 950_000)
    said = job._real_saving(info, 2, planned=880_000)
    assert said.endswith("; 12.0% was predicted from the samples)") and job.detail["encoded"]["attempt"] == 2
    assert job.detail["encoded"]["predicted_saving_pct"] == 12.0


def test_with_no_minimum_only_a_file_that_is_not_smaller_is_refused(tmp_path):
    """What it tests: at a minimum of 0%, one byte saved is enough; the same size or more is "not smaller than the source"."""
    job, info = job_with(tmp_path, 999_999, minimum=0)
    assert job._real_saving(info, 1) == ""
    for size in (1_000_000, 1_100_000):
        job, info = job_with(tmp_path, size, minimum=0)
        assert job._real_saving(info, 1) == "The encoded file is not smaller than the source (%.1f MB against 1.0 MB)" % (size / 1e6)


def stubbed(tmp_path, out_size, calls, audio_saved=0, copy_answer=None, **more):
    """A job whose encode writes `out_size` bytes at once and whose other steps only say that they ran."""
    job, info = job_with(tmp_path, 1, **more)
    best = types.SimpleNamespace(candidate=types.SimpleNamespace(spec=types.SimpleNamespace(label="CPU"), label="medium", encoder="libx265"),
                                 q=24.0, step=1.0)
    job.job, job.stages, job._holding, job._src_video_bytes = {"id": 1, "path": str(tmp_path / "in.mkv")}, None, "", 800_000
    job._out_rates, job._decoded_frames = None, 0
    job._destination = lambda: str(tmp_path / "dest.mkv")
    job._temp_path = lambda dest: job.temp_out
    job.report = lambda *a, **k: calls.append(("report", *a))

    @contextlib.contextmanager
    def step(name, **_):
        yield {"seconds": 12.5}
    job._step = step

    def encode_full(*_):
        with open(job.temp_out, "wb") as out:
            out.truncate(out_size)
    job._encode_full = encode_full
    job._confirm_audio = lambda *_: 0.4
    job._verify = lambda *_: calls.append(("verify",)) or ([{"name": "duration", "ok": True, "detail": ""}],
                                                             types.SimpleNamespace(mean=97.0, p1=94.0, to_dict=lambda: {"mean": 97.0, "p1": 94.0}), [])
    job._finalize = lambda info, dest, size, *_: calls.append(("finalize", size))
    job._finish_test = lambda info, size, *_: calls.append(("finish_test", size))
    if copy_answer is not None:
        job._convert_audio_only = lambda info, plan, share: calls.append(("copy", round(share, 3), job._copy_after_encode)) or copy_answer
    return job, info, best, [{"saved_bytes": audio_saved}] if audio_saved else []


def test_the_size_is_held_after_the_encode_and_before_the_verification(tmp_path):
    """What it tests: the order of the steps: an encode at 8.2% saved ends the job as kept before any verification; one at 15% is verified and placed."""
    calls = []
    job, info, best, plan = stubbed(tmp_path, 918_000, calls)
    with pytest.raises(pipeline.Skip, match=r"^The encoded file saves 8\.2%, below the 10% threshold .*; original kept$"):
        job._encode_and_verify(info, best, plan)
    assert not [c for c in calls if c[0] in ("verify", "finalize")]
    assert job.detail["timing"] == {"encode_seconds": 12.5, "audio_check_seconds": 0.4}
    calls = []
    job, info, best, plan = stubbed(tmp_path, 850_000, calls)
    assert job._encode_and_verify(info, best, plan) is True
    assert [c for c in calls if c[0] != "report"] == [("verify",), ("finalize", 850_000)]


def test_a_test_bench_job_runs_to_its_end_whatever_it_saves(tmp_path):
    """What it tests: a Test bench job's encode is verified and recorded at 8.2% saved and even when it is larger than its source, as before."""
    for size in (918_000, 1_050_000):
        calls = []
        job, info, best, plan = stubbed(tmp_path, size, calls, test=True)
        assert job._encode_and_verify(info, best, plan) is True
        assert [c for c in calls if c[0] != "report"] == [("verify",), ("finish_test", size)]
        assert job.detail["encoded"]["size"] == size


def test_where_the_audio_alone_saves_enough_the_video_is_copied_instead(tmp_path):
    """What it tests: an encode whose video grew while a converted audio track saves 15% of the file: the video copy is asked for with the real growth, marked as following an encode, and the encode is not verified."""
    calls = []
    job, info, best, plan = stubbed(tmp_path, 930_000, calls, audio_saved=150_000, copy_answer=True)
    assert job._encode_and_verify(info, best, plan) is True
    # 1,000,000 bytes: 800,000 of video, 200,000 of other tracks of which 150,000 are saved; the encoded video is 930,000 - 50,000.
    assert [c for c in calls if c[0] != "report"] == [("copy", 1.1, True)]


def test_a_copy_that_cannot_be_used_leaves_the_file_kept_with_the_encode_s_figures(tmp_path):
    """What it tests: when that copy is not usable either, the original is kept with the encode's own reason and figures."""
    calls = []
    job, info, best, plan = stubbed(tmp_path, 930_000, calls, audio_saved=150_000, copy_answer=False)
    with pytest.raises(pipeline.Skip, match=r"^The encoded file saves 7\.0%"):
        job._encode_and_verify(info, best, plan)
    assert job.detail["encoded"]["size"] == 930_000 and not [c for c in calls if c[0] == "verify"]
    assert job.detail["attempts"][0]["then"].startswith("Not verified: The encoded file saves 7.0%")
