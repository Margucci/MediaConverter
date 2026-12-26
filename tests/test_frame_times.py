"""Every picture of a converted file keeps the time it has in the source.

What is tested: an encode used to round picture times to the grid of the labelled frame rate.
A file with a constant rate lost nothing; a file with a variable rate had pictures moved by up
to a frame, some onto the time of the picture before. The encode now keeps the source's own
time base, and verification has a check "frame times" that compares the two files' picture
times and fails above 3 ms. Three variable sources are converted with the CPU encoder and
must pass; the same conversion without the option must fail the check (so the check would
have caught the fault); a constant file must come out the same with and without the option.
The first tests need no ffmpeg. What each test checks is stated in its first line.
"""
import os
import subprocess
import threading

import pytest

from vc import config, hardware, pipeline
from vc.tools import FFMPEG, FFPROBE

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-b:v", "2M"]


# the comparison itself ----------------------------------------------------------------------------
def test_times_are_compared_in_the_order_pictures_are_shown():
    """What it tests: listings are in stored order (B-frames); sorted, and each counted from its first picture, they match."""
    source = [10.0, 10.125, 10.042, 10.083, 10.25, 10.167, 10.208]
    output = [0.0, 0.042, 0.083, 0.125, 0.167, 0.208, 0.25]
    assert pipeline.frame_times(output, source) == {"measured": True, "worst_ms": 0.0, "shared": 0, "frames": 7}


def test_a_moved_picture_is_measured():
    """What it tests: one picture 17 ms from its place gives a worst distance of 17 ms; two on one time are counted."""
    source = [0.0, 0.017, 0.033, 0.050, 0.092]
    found = pipeline.frame_times([0.0, 0.0, 0.042, 0.042, 0.083], source)
    assert found["measured"] and found["worst_ms"] == pytest.approx(17.0) and found["shared"] == 2


@pytest.mark.parametrize("output, source, why", [
    (None, [0.0, 0.04], "no listing"), ([0.0, 0.04], None, "no listing"), ([], [], "no listing"),
    ([0.0, 0.04, 0.08], [0.0, 0.04], "3 and 2 entries"),
])
def test_without_both_listings_nothing_is_measured(output, source, why):
    """What it tests: a missing listing, or listings that cannot be paired, give "not measured" with the reason."""
    found = pipeline.frame_times(output, source)
    assert found["measured"] is False and why in found["why"]


# whole conversions --------------------------------------------------------------------------------
def stretches(path):
    """22 s: 24 pictures a second with a stretch at 60 in the middle (taken from 120 a second)."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=120:d=22",
                    "-vf", "select='if(between(t,8,15),not(mod(n,2)),not(mod(n,5)))'", "-fps_mode", "vfr", *X264, str(path)], check=True)


def joined(path):
    """22 s: 23.976 pictures a second, then 29.97, joined without encoding again, in Matroska."""
    parts = []
    for name, rate in (("a", "24000/1001"), ("b", "30000/1001")):
        part = path.parent / f"{name}.mkv"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={rate}:d=11", *X264, str(part)], check=True)
        parts.append(part)
    listing = path.parent / "parts.txt"
    listing.write_text("".join(f"file '{p}'\n" for p in parts))
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(path)], check=True)
    for part in (*parts, listing):
        part.unlink()


def jitter(path):
    """22 s: about 30 pictures a second, each up to 10 ms early or late."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=22",
                    "-vf", "settb=1/90000,setpts='(N/30+0.010*sin(N*1.7))/TB'", "-fps_mode", "passthrough", "-enc_time_base", "1:90000",
                    *X264, "-video_track_timescale", "90000", str(path)], check=True)


def constant(path):
    """22 s at a constant 23.976 pictures a second."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24000/1001:d=22", *X264, str(path)], check=True)


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def convert(src, out):
    from vc.db import Database
    db = Database()
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "vmaf_floor": 60.0, "output_dir": str(out)})
    job_id = db.add_job(str(src), root=os.path.dirname(os.path.dirname(str(src))), force=True)
    pipeline.Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    return db.get_job(job_id)


def without_the_option(monkeypatch):
    """The encode as it was before: the option and its value are taken out of every ffmpeg command."""
    run = pipeline.run_ffmpeg

    def old(args, **kw):
        return run([a for i, a in enumerate(args) if a != "-enc_time_base:v" and not (i and args[i - 1] == "-enc_time_base:v")], **kw)
    monkeypatch.setattr(pipeline, "run_ffmpeg", old)


def packets(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,size", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return sorted(tuple(line.strip(",").split(",")[:2]) for line in out.split() if line.strip(","))


def gaps(path):
    times = sorted(float(t) for t, _ in packets(path))
    return [round(b - a, 3) for a, b in zip(times, times[1:])]


@real
@pytest.mark.parametrize("make, name", [(stretches, "stretches.mp4"), (joined, "joined.mkv"), (jitter, "jitter.mp4")])
def test_a_variable_frame_rate_file_keeps_its_picture_times(place, make, name):
    """What it tests: the conversion passes, the check measured every picture within 1 ms, and no two pictures share a time."""
    media, tmp = place
    make(media / name)
    job = convert(media / name, tmp / "out")
    assert job["status"] == "done", job["message"]
    check = next(c for c in job["detail"]["checks"] if c["name"] == "frame times")
    found = job["detail"]["frame_times"]
    assert check["ok"] and "every picture within" in check["detail"], check
    assert found["worst_ms"] <= 1.0 and found["shared"] == 0 and found["frames"] > 250, found
    # and read from the two files themselves, not from the listings the check used: the same gaps between pictures, to the millisecond
    before, after = gaps(media / name), gaps(job["output_path"])
    assert len(before) == len(after) and max(abs(a - b) for a, b in zip(before, after)) <= 0.0011
    assert len(set(before)) > 1, "the source really has more than one gap between pictures"


@real
def test_the_check_fails_a_conversion_that_rounds_the_times(place, monkeypatch):
    """What it tests: converted the old way, the joined file fails "frame times", the output is not kept and the source stays."""
    media, tmp = place
    joined(media / "joined.mkv")
    without_the_option(monkeypatch)
    job = convert(media / "joined.mkv", tmp / "out")
    assert job["status"] == "failed" and "frame times" in job["message"], job["message"]
    check = next(c for c in job["detail"]["checks"] if c["name"] == "frame times")
    assert not check["ok"] and "limit 3 ms" in check["detail"] and "share a time" in check["detail"], check
    assert job["detail"]["frame_times"]["worst_ms"] > 10
    assert (media / "joined.mkv").exists() and not list((tmp / "out").rglob("*.mkv"))


@real
def test_a_constant_frame_rate_file_comes_out_the_same(place, monkeypatch):
    """What it tests: with and without the option a constant file gives the same packets: same times, same sizes."""
    media, tmp = place
    constant(media / "steady.mkv")
    new = convert(media / "steady.mkv", tmp / "new")
    assert new["status"] == "done", new["message"]
    assert next(c for c in new["detail"]["checks"] if c["name"] == "frame times")["ok"]
    without_the_option(monkeypatch)
    old = convert(media / "steady.mkv", tmp / "old")
    assert old["status"] == "done", old["message"]
    assert packets(new["output_path"]) == packets(old["output_path"])
    assert old["detail"]["frame_times"]["worst_ms"] <= 1.0, "a constant file never had the fault"
