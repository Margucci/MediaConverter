"""Sound a trimmed clip stores before its beginning is not copied into the output, and a late first picture fails the verification.

What is tested: a clip cut by copying (an MP4 or MOV trimmed on a phone) keeps the sound from the keyframe
before the cut, and its edit list starts every track at the cut. The pictures before the cut were already
left out (see test_pictures_a_file_hides_itself_are_not_missing). The sound was not: a copied audio track
took the hidden packets along, Matroska has no edit list, so the output began with sound the source never
plays and showed its first picture that much later. A short clip then failed the check "duration"; a long
one passed it, because that check allows a thousandth of the length. Now such a file's copied audio is
written without what lies before the beginning, every other file is written exactly as before, and a new
check "start" holds the wait for the first picture against the source's, whatever the length. Every name
is made up; the stand-ins are built with ffmpeg alone. What each test checks is stated in its first line.
"""
import inspect
import subprocess

import pytest

from tests.standins import convert, starts_after_stored_pictures
from vc import config, hardware, pipeline
from vc.probe import MediaInfo, probe
from vc.tools import FFMPEG, FFPROBE

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def trimmed(media):
    """26 s stored from the keyframe at 4.0 s, presented from the cut at 4.4 s: 0.4 s of pictures and of sound are hidden."""
    film = media / "Harbour Lights.mov"
    starts_after_stored_pictures(film, seconds=26, start=4.4, keyint=120, rate=60)
    return film


def whole(media):
    """The same kind of file cut nowhere: it stores one packet of sound ahead, as every AAC track does."""
    film = media / "Night Train.mov"
    starts_after_stored_pictures(film, seconds=8, start=0, keyint=120, rate=60)
    return film


def first_times(path):
    """The time of each stream's first packet, by stream type."""
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,start_time", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return {kind: float(at) for kind, at in (line.split(",")[:2] for line in out.split())}


def test_the_hidden_sound_is_found_and_a_whole_file_has_none(place):
    """What it tests: the trimmed clip's audio track stores about 0.4 s before the beginning; an uncut file stores only its lead-in, far under the limit; a missing file gives no answer."""
    media, _ = place
    stored = pipeline.stored_before_start(str(trimmed(media)))
    sound = stored[probe(str(media / "Harbour Lights.mov")).audio[0].index]
    assert 0.38 < sound < 0.47, stored
    plain = pipeline.stored_before_start(str(whole(media)))
    assert all(seconds < 0.05 for seconds in plain.values()), plain
    assert pipeline.BEFORE_START == 0.1
    assert pipeline.stored_before_start(str(media / "not there.mov")) is None


def test_only_a_file_that_hides_sound_gets_the_option(place, monkeypatch):
    """What it tests: the trimmed clip's commands get "-copypriorss:a 0" and the details say how much was hidden; the uncut file gets nothing; a Matroska file is not even listed."""
    import threading

    from vc.db import Database
    media, tmp = place
    db = Database()
    db.update_settings({"hardware": "cpu", "output_dir": str(tmp / "out")})
    db.add_job(str(trimmed(media)), root=str(media.parent), force=True)
    run = pipeline.Pipeline(db, db.claim_next(), db.settings(), threading.Event())
    assert run._sound_before_start(probe(str(media / "Harbour Lights.mov"))) == ["-copypriorss:a", "0"]
    told = run.detail["before_start"]
    assert told["tracks"] == 1 and 0.38 < told["seconds"] < 0.47
    run.detail.pop("before_start")
    assert run._sound_before_start(probe(str(whole(media)))) == [] and "before_start" not in run.detail

    other = media / "Episode 01.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(media / "Night Train.mov"), "-c", "copy", str(other)], check=True)
    monkeypatch.setattr(pipeline, "stored_before_start", lambda path: pytest.fail("only an MP4 or MOV can hide sound this way"))
    assert run._sound_before_start(probe(str(other))) == []


def test_a_listing_that_cannot_be_read_changes_nothing(place, monkeypatch):
    """What it tests: when the first packets cannot be listed the file is written as before, and the check "start" is left to decide."""
    import threading

    from vc.db import Database
    media, tmp = place
    db = Database()
    db.update_settings({"hardware": "cpu", "output_dir": str(tmp / "out")})
    db.add_job(str(trimmed(media)), root=str(media.parent), force=True)
    run = pipeline.Pipeline(db, db.claim_next(), db.settings(), threading.Event())
    monkeypatch.setattr(pipeline, "stored_before_start", lambda path: None)
    assert run._sound_before_start(probe(str(media / "Harbour Lights.mov"))) == [] and "before_start" not in run.detail


def test_every_command_that_copies_sound_from_the_source_carries_the_option():
    """What it tests: the full encode, the copy of the video and the rebuild with the source's own audio all take the option; nothing else writes a kept file from the source."""
    for name in ("_encode_full", "_convert_audio_only", "_restore_audio"):
        assert "*self._prior" in inspect.getsource(getattr(pipeline.Pipeline, name)), name
    assert pipeline.Pipeline._prior == ()


@real
def test_a_trimmed_clip_begins_where_its_source_does(place):
    """What it tests: the conversion is verified; the output is as long as the source, its picture and its sound begin together, and the row "start" says so."""
    media, tmp = place
    film = trimmed(media)
    job = convert(film, tmp / "out")
    assert job["status"] == "done", job["message"]
    rows = {c["name"]: c for c in job["detail"]["checks"]}
    assert all(c["ok"] for c in rows.values()), rows
    assert rows["start"]["detail"] == "the first picture 0.00s after the file begins, 0.00s in the source"
    source, output = probe(str(film)), probe(job["output_path"])
    assert abs(output.duration - source.duration) < 0.06, (output.duration, source.duration)
    begins = first_times(job["output_path"])
    assert begins["video"] < 0.02 and begins["audio"] < 0.03, begins
    assert pipeline.stored_before_start(job["output_path"]) == {}
    assert job["detail"]["before_start"]["tracks"] == 1
    assert output.audio[0].codec == "aac", "the sound is still the source's own, copied"


@real
def test_without_the_option_the_late_picture_fails_the_check_start(place, monkeypatch):
    """What it tests: written as before, the clip passes "duration" (0.4 s is within its half second) and fails "start", which names the wait; the original stays."""
    media, tmp = place
    film = trimmed(media)
    size = film.stat().st_size
    monkeypatch.setattr(pipeline.Pipeline, "_sound_before_start", lambda self, info: [])
    job = convert(film, tmp / "out")
    assert job["status"] == "failed", job["message"]
    assert job["message"].startswith("Verification failed: start (the first picture 0.4"), job["message"]
    assert "later" not in job["message"] and "s late. Something stored before the source's beginning was carried into the output" in job["message"]
    assert "duration" not in job["message"], "the length alone did not show it"
    assert film.stat().st_size == size


def info(start, v_start):
    return MediaInfo(path="Night Train.mkv", size=1, duration=60.0, container="matroska,webm", v_index=0, start=start, v_start=v_start)


def test_the_wait_is_held_against_the_sources_own(monkeypatch):
    """What it tests: a tenth of a second is allowed, more fails; a source whose own video begins late is matched, not failed; files that state no start get no row."""
    monkeypatch.setattr(pipeline, "first_shown", lambda path, v_index: None)
    assert pipeline.starts_late(info(0.0, 0.0), info(0.0, 0.1)) == (True, "the first picture 0.10s after the file begins, 0.00s in the source")
    ok, said = pipeline.starts_late(info(0.0, 0.0), info(0.0, 0.67))
    assert not ok and said.startswith("the first picture 0.67s after the file begins, 0.00s in the source: 0.67s late.")
    assert pipeline.starts_late(info(99.5, 100.0), info(0.0, 0.5))[0], "a recording whose sound begins half a second before its picture"
    assert pipeline.starts_late(info(0.0, 0.5), info(0.0, 0.0))[0], "earlier than the source is not late"
    assert pipeline.starts_late(info(None, None), info(0.0, 0.0)) is None
    assert pipeline.starts_late(info(0.0, 0.0), info(0.0, None)) is None
    assert pipeline.starts_late(info(None, 7.0), info(None, 3.0))[0], "without a beginning to count from, the wait is nought"


def test_a_source_whose_first_packets_hold_no_picture_is_not_failed(monkeypatch):
    """What it tests: when the output seems late, the source's first shown picture is found by decoding; a recording that begins between two keyframes then passes, and only then is anything decoded."""
    asked = []

    def shown(path, v_index):
        asked.append(path)
        return 5.48

    monkeypatch.setattr(pipeline, "first_shown", shown)
    source = info(2.41, 2.72)   # by its packets the picture waits 0.31 s; its first keyframe comes at 5.48
    assert pipeline.starts_late(source, info(0.0, 3.07)) == (True, "the first picture 3.07s after the file begins, 3.07s in the source")
    assert asked == ["Night Train.mkv"]
    assert pipeline.starts_late(source, info(0.0, 0.31))[0] and len(asked) == 1, "nothing is decoded when the waits agree"
    ok, said = pipeline.starts_late(source, info(0.0, 3.5))
    assert not ok and "0.43s late" in said


def test_the_first_shown_picture_of_a_recording_cut_between_keyframes(place):
    """What it tests: on a transport stream that begins mid-group the first shown picture comes seconds after the stream's stated start, in the file's own time; a missing file gives no answer."""
    media, _ = place
    full, cut = media / "whole.ts", media / "Episode 01.ts"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=12", "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
                    "-c:v", "libx264", "-g", "100", "-bf", "2", "-preset", "ultrafast", "-c:a", "aac", "-f", "mpegts", str(full)], check=True)
    data = full.read_bytes()
    begin = (len(data) // 188 // 10) * 188   # a tenth in, on a packet boundary: between two keyframes
    cut.write_bytes(data[:188 * 3] + data[begin:])
    full.unlink()
    source = probe(str(cut))
    shown = pipeline.first_shown(str(cut), source.v_index)
    assert shown is not None and shown - source.v_start > 1.0, (shown, source.v_start)
    assert source.start is not None and source.start <= source.v_start
    assert pipeline.first_shown(str(media / "not there.ts"), 0) is None


def test_the_files_beginning_is_its_earliest_track_a_subtitle_too(place):
    """What it tests: the probe takes the beginning from the earliest of video, audio and subtitles (the container's own figure leaves subtitles out), and the video's own start beside it."""
    media, _ = place
    film = media / "Night Train.mkv"
    subs = media / "lines.srt"
    subs.write_text("1\n00:00:00,000 --> 00:00:01,000\none\n\n2\n00:00:03,000 --> 00:00:04,000\ntwo\n")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=25:duration=5", "-itsoffset", "1.2", "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=25:duration=5",
                    "-i", str(subs), "-map", "1:v", "-map", "2:s", "-c:v", "libx264", "-preset", "ultrafast", "-c:s", "srt", str(film)], check=True)
    found = probe(str(film))
    assert found.start == 0.0 and abs(found.v_start - 1.2) < 0.01, (found.start, found.v_start)
