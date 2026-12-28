"""No track of an output is marked "default" unless the source marked it.

What is tested: a file with two or more audio tracks, or two or more subtitle tracks, none of them marked
default. Left to itself the ffmpeg program marks the first track of each kind default in the output. For
audio the verification noticed and failed the file after its whole encode; for subtitles only their number
was checked, so the output passed with a mark the source did not have. Every command that writes a kept
file now states each track's own marks, and the verification compares language, title and marks of every
subtitle track and names what differs. What each test checks is stated in its first line.
"""
import subprocess

import pytest

from tests.standins import convert
from vc import config, hardware, health, pipeline
from vc.probe import disposition_args, probe
from vc.tools import FFMPEG

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


def two_of_each(path, marks=("0", "0", "0", "forced+hearing_impaired"), seconds=12):
    """12 s of video with two audio and two subtitle tracks, their marks stated (audio 1, audio 2, subtitle 1, subtitle 2)."""
    lines = path.parent / "lines.srt"
    lines.write_text("1\n00:00:01,000 --> 00:00:03,000\nNight Train\n\n2\n00:00:06,000 --> 00:00:08,000\nHarbour Lights\n")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=24:d={seconds}", "-f", "lavfi", "-i", f"sine=f=440:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=f=660:d={seconds}", "-i", str(lines), "-i", str(lines), "-map", "0:v", "-map", "1:a", "-map", "2:a",
                    "-map", "3:s", "-map", "4:s", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-c:a", "aac", "-c:s", "srt",
                    "-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=fra", "-metadata:s:s:1", "title=Signs",
                    "-disposition:a:0", marks[0], "-disposition:a:1", marks[1], "-disposition:s:0", marks[2], "-disposition:s:1", marks[3],
                    str(path)], check=True)
    lines.unlink()
    return path


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def test_the_stand_in_has_no_default_track(place):
    """What it tests: the made-up source really has no track marked default, and its second subtitle keeps two other marks."""
    info = probe(str(two_of_each(place[0] / "Night Train.mkv")))
    assert [a.flags for a in info.audio] == ["", ""]
    assert [s["flags"] for s in info.subtitles] == ["", "forced,hearing_impaired"]
    assert disposition_args(info) == ["-disposition:a:0", "0", "-disposition:a:1", "0", "-disposition:s:0", "0",
                                      "-disposition:s:1", "forced+hearing_impaired"]


def test_a_plain_copy_shows_the_fault_and_the_stated_marks_cure_it(place):
    """What it tests: without the stated marks ffmpeg's copy marks the first audio and subtitle track default; with them every track is as in the source."""
    src = two_of_each(place[0] / "Night Train.mkv")
    info = probe(str(src))
    plain, stated = place[0] / "plain.mkv", place[0] / "stated.mkv"
    base = [FFMPEG, "-v", "error", "-y", "-i", str(src), "-map", "0", "-c", "copy"]
    subprocess.run([*base, "-default_mode", "passthrough", str(plain)], check=True)
    subprocess.run([*base, *disposition_args(info), "-default_mode", "passthrough", str(stated)], check=True)
    guessed, kept = probe(str(plain)), probe(str(stated))
    assert guessed.audio[0].flags == "default" and guessed.subtitles[0]["flags"] == "default", "the fault this version corrects"
    assert [a.flags for a in kept.audio] == ["", ""] and [s["flags"] for s in kept.subtitles] == ["", "forced,hearing_impaired"]


def test_the_repair_of_a_health_check_keeps_the_marks(place):
    """What it tests: the rewrite a health check makes of a repairable file states the marks too."""
    src = two_of_each(place[0] / "Night Train.mkv")
    out = place[0] / "repaired.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-y", *health.remux_args(probe(str(src)), str(out))], check=True)
    after = probe(str(out))
    assert [a.flags for a in after.audio] == ["", ""] and [s["flags"] for s in after.subtitles] == ["", "forced,hearing_impaired"]


def test_the_check_names_the_property_that_differs(place):
    """What it tests: against an output whose first audio and subtitle track gained a default mark, the rows fail and say "marks: none in the source, default in the output"."""
    src = two_of_each(place[0] / "Night Train.mkv")
    wrong = place[0] / "wrong.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-map", "0", "-c", "copy", "-default_mode", "passthrough", str(wrong)], check=True)
    info, out = probe(str(src)), probe(str(wrong))
    job = pipeline.Pipeline.__new__(pipeline.Pipeline)
    job._audio_rows, job.detail = [], {}
    rows: list[dict] = []
    job._check_tracks(info, out, [{"position": 0, "action": "copy"}, {"position": 1, "action": "copy"}], rows)
    by = {r["name"]: r for r in rows}
    assert not by["audio track 1"]["ok"] and "marks: none in the source, default in the output" in by["audio track 1"]["detail"]
    assert by["audio track 2"]["ok"]
    assert not by["subtitle marks"]["ok"] and by["subtitle marks"]["detail"] == "track 1 marks: none in the source, default in the output"
    rows.clear()
    job._check_tracks(info, info, [{"position": 0, "action": "copy"}, {"position": 1, "action": "copy"}], rows)
    assert all(r["ok"] for r in rows) and {r["name"]: r for r in rows}["subtitle marks"]["detail"].startswith("language, title and marks")


@real
def test_a_conversion_of_such_a_file_passes_with_its_marks_unchanged(place):
    """What it tests: a whole conversion of the file is verified, and the output's audio and subtitle marks, languages and titles are the source's."""
    media, tmp = place
    src = two_of_each(media / "Night Train.mkv", seconds=30)
    job = convert(src, tmp / "out", min_savings_pct=0)
    assert job["status"] == "done", job["message"]
    rows = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in rows.values()), rows
    assert rows["subtitle marks"]["detail"].startswith("language, title and marks")
    after = probe(job["output_path"])
    assert [a.flags for a in after.audio] == ["", ""]
    assert [(s["language"], s["title"], s["flags"]) for s in after.subtitles] == [("eng", "", ""), ("fra", "Signs", "forced,hearing_impaired")]
