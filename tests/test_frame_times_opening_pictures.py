"""The "frame times" check reads the source's picture times as they are stored, also at the opening of the file.

What is tested: two conversions of web downloads failed verification on 0.13.0 with "pictures are up to
40 ms from their time in the source (limit 3 ms)" after their whole encode (22.6 minutes for one). The
encodes were right. Both files open with a keyframe stored ahead of two pictures that are shown before
it. The list of the source's picture times is written by a stream copy, a copy orders packets by a decode
time, Matroska stores none, and ffmpeg's made-up one overtook the true time of an opening picture; ffmpeg
then rewrote that picture's time in the list (42 ms became 82). The copy now numbers the packets itself,
so nothing is rewritten.

A file with that opening is built here (cut at a keyframe that has two earlier pictures stored after
it), the old listing is shown to be wrong for it and the new one right, and a whole conversion with the
CPU encoder must pass with every picture where it is in the source. The check also says how many
pictures are off and where. What each test checks is stated in its first line.
"""
import os
import subprocess
import threading

import pytest

from vc import config, hardware, pipeline
from vc.tools import FFMPEG, FFPROBE

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


def opens_with_earlier_pictures(path):
    """24 s of HEVC at 24 pictures a second whose first stored picture is a keyframe at 125 ms; the pictures at 42 and 83 ms come after it in the file."""
    whole = path.parent / "whole.mkv"
    # radl=2: every keyframe after the first has two pictures that are shown before it and stored after it
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=26", "-f", "lavfi", "-i", "sine=d=26",
                    "-pix_fmt", "yuv420p10le", "-c:v", "libx265", "-preset", "ultrafast",
                    "-x265-params", "log-level=error:bframes=3:b-pyramid=1:keyint=48:min-keyint=48:open-gop=0:radl=2:scenecut=0",
                    "-c:a", "aac", str(whole)], check=True)
    # cut at the second keyframe, and move the picture times so the first one shown is at 42 ms
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(whole), "-ss", "1.9", "-map", "0", "-c", "copy",
                    "-bsf:v", "setts=pts=PTS-1975:dts=DTS-1975", str(path)], check=True)
    whole.unlink()


def stored(path, count=6):
    """Time in ms and keyframe mark of the first video packets, in the order they are stored."""
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-read_intervals", f"%+#{count}", "-show_entries", "packet=pts,flags",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout
    return [(int(line.split(",")[0]), "K" in line.split(",")[1]) for line in out.split()]


def shown(path):
    """Every picture's time in seconds, as the decoder gives them."""
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return sorted(float(line.strip(",")) for line in out.split() if line.strip(","))


def listed(path, *order):
    """The picture times a stream copy lists for the file, in ms, and what ffmpeg wrote while it did."""
    ran = subprocess.run([FFMPEG, "-hide_banner", "-v", "warning", "-i", str(path), "-map", "0:v:0", "-c", "copy", *order, "-f", "framecrc", "-"],
                         capture_output=True, text=True, check=True)
    return sorted(int(line.split(",")[2]) for line in ran.stdout.splitlines() if line and not line.startswith("#")), ran.stderr


# the comparison itself ----------------------------------------------------------------------------
def test_one_moved_picture_is_counted_and_placed():
    """What it tests: one picture 40 ms off gives a count of 1 and the time it has in the source; a clean pair gives neither."""
    source = [0.042 + n / 24 for n in range(240)]
    output = list(source)
    output[1] += 0.040
    found = pipeline.frame_times(output, source)
    assert found["worst_ms"] == pytest.approx(40.0, abs=0.01) and found["beyond"] == 1 and found["first_at"] == found["last_at"] == pytest.approx(0.042, abs=0.001)
    assert pipeline._where(found) == ": 1 of 240, at 0:00:00"
    clean = pipeline.frame_times(source, source)
    assert "beyond" not in clean and pipeline._where(clean) == ""


def test_a_moved_first_picture_is_still_one_picture():
    """What it tests: when the picture that moved is the first one, the count is 1 and not every other picture (each list is counted from its first entry)."""
    source = [0.042 + n / 24 for n in range(240)]
    output = sorted([source[0] + 0.040, *source[1:]])
    found = pipeline.frame_times(output, source)
    assert found["worst_ms"] == pytest.approx(40.0, abs=0.01) and found["beyond"] == 1 and found["first_at"] == 0.0


def test_a_file_that_is_off_throughout_reads_differently():
    """What it tests: when the times drift over the whole file, the text names the stretch from the first to the last picture that is off."""
    source = [n / 24 for n in range(24 * 120)]
    output = [t * 1.001 for t in source]
    found = pipeline.frame_times(output, source)
    assert found["worst_ms"] > 100 and found["beyond"] > 2000, found
    assert pipeline._where(found).startswith(f": {found['beyond']:,} of 2,880, between 0:00:0") and pipeline._where(found).endswith("and 0:01:59")


# the listing --------------------------------------------------------------------------------------
@real
def test_the_stand_in_opens_like_the_files_that_failed(tmp_path):
    """What it tests: the first stored picture is a keyframe at 125 ms, the next two are the pictures of 83 and 42 ms, and every picture decodes."""
    film = tmp_path / "Harbour Lights.mkv"
    opens_with_earlier_pictures(film)
    assert stored(film, 3) == [(125, True), (83, False), (42, False)]
    times = shown(film)
    assert len(times) > 500 and times[:3] == pytest.approx([0.042, 0.083, 0.125], abs=0.0011)


@real
def test_a_plain_copy_rewrites_an_opening_time_and_the_numbered_copy_does_not(tmp_path):
    """What it tests: listed the old way one opening picture is about 41 ms from its place and ffmpeg says it changed a time; listed with the packets numbered, every time is the stored one."""
    film = tmp_path / "Harbour Lights.mkv"
    opens_with_earlier_pictures(film)
    true = [round(t * 1000) for t in shown(film)]
    plain, said = listed(film)
    assert "Non-monotonic DTS" in said, said
    assert max(abs((a - plain[0]) - (b - true[0])) for a, b in zip(plain, true)) >= 38
    numbered, said = listed(film, "-bsf:v", pipeline.SOURCE_LISTING_ORDER)
    assert "Non-monotonic" not in said and "Invalid DTS" not in said, said
    assert len(numbered) == len(true) and max(abs((a - numbered[0]) - (b - true[0])) for a, b in zip(numbered, true)) <= 1


# a whole conversion -------------------------------------------------------------------------------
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


@real
def test_a_file_with_that_opening_converts_and_passes_frame_times(place):
    """What it tests: the conversion is verified, the check measured every picture within 1 ms, the quick check found no fault, and the two files' own picture times agree."""
    media, tmp = place
    opens_with_earlier_pictures(media / "Harbour Lights.mkv")
    job = convert(media / "Harbour Lights.mkv", tmp / "out")
    assert job["status"] == "done", job["message"]
    check = next(c for c in job["detail"]["checks"] if c["name"] == "frame times")
    found = job["detail"]["frame_times"]
    assert check["ok"] and found["worst_ms"] <= 1.0 and found["shared"] == 0 and found["frames"] > 500 and "beyond" not in found, (check, found)
    assert job["detail"]["health"]["verdict"] == "healthy", job["detail"]["health"]
    # read from the two files themselves, not from the listings the check used
    before, after = shown(media / "Harbour Lights.mkv"), shown(job["output_path"])
    assert len(before) == len(after) and max(abs((a - after[0]) - (b - before[0])) for a, b in zip(after, before)) <= 0.0011


@real
def test_the_old_listing_fails_the_same_conversion(place, monkeypatch):
    """What it tests: with the packets not numbered, the same file fails "frame times" as it did on 0.13.0, and the text says it is one picture at the start."""
    media, tmp = place
    opens_with_earlier_pictures(media / "Harbour Lights.mkv")
    run = pipeline.run_ffmpeg

    def old(args, **kw):
        return run([a for i, a in enumerate(args) if a != pipeline.SOURCE_LISTING_ORDER and not (a == "-bsf:v" and args[i + 1] == pipeline.SOURCE_LISTING_ORDER)], **kw)
    monkeypatch.setattr(pipeline, "run_ffmpeg", old)
    job = convert(media / "Harbour Lights.mkv", tmp / "out")
    assert job["status"] == "failed" and "frame times" in job["message"], job["message"]
    found = job["detail"]["frame_times"]
    assert found["worst_ms"] >= 38 and found["beyond"] <= 2 and found["last_at"] < 0.2, found
    assert f"{found['beyond']} of {found['frames']}, at 0:00:00" in job["message"], job["message"]
    assert os.path.exists(media / "Harbour Lights.mkv") and not os.path.exists(tmp / "out" / "Clips" / "Harbour Lights.mkv")
