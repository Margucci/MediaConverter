"""When the video would not get smaller and the audio alone saves enough, the video is copied and only the audio converted.

What is tested: one film's video came out slightly larger after a long encode and check; all of its saving
came from a lossless audio track. The samples had already predicted a video larger than the source's. Such a file now has
its video copied as it is: no quality is lost and nothing needs scoring. The output's video packets must be
the source's, one for one, by size and checksum, at the same times; when that cannot be shown the copy is
thrown away and the file is encoded as before. What each test checks is stated in its first line.
"""
import pytest

from tests.standins import convert, hard_video_light_audio, video_md5
from vc import config, hardware
from vc.probe import probe

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


@real
def test_the_video_is_copied_bit_for_bit_and_the_audio_packed(place):
    """What it tests: the job is verified with the video copied; the output's video has the source's checksum, its audio is FLAC, and no quality score was spent."""
    media, tmp = place
    film = media / "Harbour Lights.mkv"
    hard_video_light_audio(film)
    before = video_md5(film)
    job = convert(film, tmp / "out", audio_mode="lossless")
    assert job["status"] == "done" and job["message"].endswith("(video copied, audio converted)"), job["message"]
    detail = job["detail"]
    assert detail["video_copy"]["used"] and detail["video_copy"]["predicted_growth"] >= 1.0
    assert detail["result"]["video"] == "copied" and "vmaf_mean" not in detail["result"] and not detail.get("attempts")
    rows = {c["name"]: c for c in detail["checks"]}
    assert all(c["ok"] for c in rows.values()), rows
    assert "are the source's own, by size and checksum" in rows["video packets"]["detail"] and rows["frame times"]["detail"].startswith("every picture within 0 ms")
    out = probe(job["output_path"])
    assert video_md5(job["output_path"]) == before and out.codec == "hevc" and out.audio[0].codec == "flac"
    assert out.converted_by, "the output carries the app's mark, so it is not looked at again"
    assert job["output_size"] < 0.5 * job["source_size"]


@real
def test_a_copy_that_moved_a_picture_is_thrown_away_and_the_file_encoded(place):
    """What it tests: for a file whose opening ffmpeg's copy moves by a frame, the copy fails its own check on frame times, and the usual encode runs and passes."""
    media, tmp = place
    film = media / "Harbour Lights.mkv"
    hard_video_light_audio(film, opening=True)
    job = convert(film, tmp / "out", audio_mode="lossless")
    assert job["status"] == "done" and "video copied" not in job["message"], job["message"]
    tried = job["detail"]["video_copy"]
    assert tried["used"] is False and tried["why"].startswith("frame times (pictures are up to 4"), tried
    assert job["detail"]["result"]["vmaf_mean"] >= 96 and all(c["ok"] for c in job["detail"]["checks"])
    assert probe(job["output_path"]).audio[0].codec == "flac"


@real
def test_audio_mode_copy_never_takes_this_path(place):
    """What it tests: with audio copied there is no audio saving, so the same file is judged as before and no copy is tried."""
    media, tmp = place
    film = media / "Harbour Lights.mkv"
    hard_video_light_audio(film)
    job = convert(film, tmp / "out")
    assert "video_copy" not in job["detail"] and "video copied" not in job["message"], job["message"]
