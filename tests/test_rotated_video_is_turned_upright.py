"""A video stored on its side or upside down comes out the way it is shown.

What is tested: a phone clip is often stored turned, with a mark in the header (a display matrix)
that tells the player to turn it. ffmpeg turns such pictures by itself, but only where frames pass
through memory, and the converted file then carries no mark. Frames that stay on the GPU are never
turned. The app used to ignore the mark, so an encode with its frames kept on the GPU stored the
pictures unturned and lost the mark, and a quality pass that selects its frames on the GPU compared
both files as stored and could pass such an output.

Now the mark is read with the file. A turned file is never encoded with its frames kept on the GPU
and never scored with frames selected there, so every step sees the picture as it is shown; the
size is stated as shown; and the check "rotation" holds that the output is shown the same way. The
whole conversions here run on the CPU and compare the output's pictures with the source as a player
shows it, with the source as stored as the control. The GPU commands are checked as arguments,
because this machine has no GPU. Every name is made up; the clips are built with ffmpeg alone.
What each test checks is stated in its first line.
"""
import array
import json
import subprocess
import sys

import pytest

from tests.standins import convert, turned
from vc import compare, config, hardware, quality
from vc.encoders import GPU_DECODE, GPU_FRAMES, Candidate, video_args
from vc.pipeline import shown_alike
from vc.probe import MediaInfo, probe
from vc.tools import FFMPEG, FFPROBE

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
STORED = (240, 320)
SHOWN = {0: (240, 320), 90: (320, 240), 180: (240, 320), 270: (320, 240)}
PIXELS = 240 * 320
PICTURE = PIXELS * 3 // 2
ENCODER_LOSS = 16     # mean change of the brightness numbers (of 1,023) that the encoder alone makes
TURNED_AWAY = 60      # a picture compared with itself turned differs by far more


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def mark(path):
    """What the file's header says about turning: (stored width, stored height, rotation or None)."""
    said = json.loads(subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(path)],
                                     capture_output=True, text=True).stdout)["streams"][0]
    turns = [sd["rotation"] for sd in said.get("side_data_list", []) if "rotation" in sd]
    return said["width"], said["height"], (turns[0] if turns else None)


def brightness(path, fmt, as_stored=False):
    """The brightness numbers of the pictures at 0, 1 and 2 seconds, as a player shows them or as they are stored."""
    out = subprocess.run([FFMPEG, "-v", "error", *(["-noautorotate"] if as_stored else []), "-i", str(path), "-frames:v", "61",
                          "-f", "rawvideo", "-pix_fmt", fmt, "-"], capture_output=True).stdout
    values = array.array("H" if fmt.endswith("le") else "B")
    values.frombytes(out)
    assert len(values) == 61 * PICTURE
    return [values[n * PICTURE:n * PICTURE + PIXELS] for n in (0, 30, 60)]


def change(source, output, as_stored=False):
    """Mean distance between the 8-bit source's brightness numbers (times four) and the 10-bit output's."""
    was, now = brightness(source, "yuv420p", as_stored), brightness(output, "yuv420p10le")
    return sum(abs(b - 4 * a) for one, other in zip(was, now) for a, b in zip(one, other)) / (3 * PIXELS)


def facts(**more) -> MediaInfo:
    return MediaInfo(**{**dict(path="s.mov", size=1, duration=7200.0, container="mov", width=1920, height=1080, fps=30.0, bit_depth=8,
                               gpu_decode=True, gpu_frames=True, gpu_measure=True, gpu_select=True), **more})


@pytest.mark.parametrize("degrees", [0, 90, 180, 270])
def test_the_turn_is_read_and_the_size_is_stated_as_shown(tmp_path, degrees):
    """What it tests: the header's mark is read as 0, 90, 180 or 270 degrees; width and height are the shown ones; the stored ones are kept beside them; a plain file has no mark."""
    info = probe(turned(tmp_path / "Night Train.mp4", degrees, seconds=2))
    assert info.display_matrix is bool(degrees) and info.rotation == degrees
    assert (info.width, info.height) == SHOWN[degrees] and (info.stored_width, info.stored_height) == STORED


def test_a_turned_file_is_never_encoded_with_its_frames_kept_on_the_gpu():
    """What it tests: with every GPU path proven, a turned file is decoded into memory (where ffmpeg turns it) and a plain file gets exactly the arguments it got before."""
    cand = Candidate("hevc_nvenc", "standard", {})
    plain, on_its_side = video_args(cand, 24, facts()), video_args(cand, 24, facts(display_matrix=True, rotation=90))
    assert plain.pre_input == GPU_FRAMES and plain.filters == ["scale_cuda=format=p010le"] and "-pix_fmt" not in plain.codec
    assert on_its_side.pre_input == GPU_DECODE and "-hwaccel_output_format" not in on_its_side.pre_input
    assert not any("cuda" in f for f in on_its_side.filters) and "p010le" in on_its_side.codec
    assert video_args(cand, 24, facts(display_matrix=True, rotation=0)).pre_input == GPU_DECODE, "a flip is a display matrix too"


def test_a_turned_file_is_never_scored_with_frames_selected_on_the_gpu(monkeypatch, tmp_path):
    """What it tests: the spaced pass of a long turned file decodes both files into memory, so both are compared as shown; a plain file still selects on the GPU."""
    calls = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        log = cmd[cmd.index("-lavfi") + 1].split("log_path=")[1].split(":n_threads")[0]
        with open(log, "w") as fh:
            fh.write('{"frames": [{"metrics": {"vmaf": 95.0}}, {"metrics": {"vmaf": 94.0}}]}')
        return {"frames": 2, "stalls": 0}

    monkeypatch.setattr(quality, "run_ffmpeg", fake)
    for spacing in (12, 6):
        note: dict = {}
        quality.vmaf_frames("out.mkv", "s.mov", facts(display_matrix=True, rotation=180), str(tmp_path), subsample=spacing, note=note)
        cmd = calls.pop()
        assert "-hwaccel_output_format" not in cmd and "hwdownload" not in cmd[cmd.index("-lavfi") + 1]
        assert cmd[:2] == GPU_DECODE and note == {"selected": "after decoding"} and not calls
    quality.vmaf_frames("out.mkv", "s.mov", facts(), str(tmp_path), subsample=12)
    assert calls[0][:4] == GPU_FRAMES, "a file without a mark is scored as before"


@real
@pytest.mark.parametrize("degrees", [90, 180, 270])
def test_a_whole_conversion_comes_out_as_the_source_is_shown(place, degrees):
    """What it tests: the conversion is verified; the output states no turn and has the shown size; its pictures are the source's as a player shows it, not as stored; the details record the turn."""
    media, tmp = place
    film = turned(media / "Night Train.mp4", degrees)
    job = convert(film, tmp / "out", min_savings_pct=0)
    assert job["status"] == "done", job["message"]
    made = job["output_path"]
    assert mark(made) == (*SHOWN[degrees], None), "stored upright, in the size the source is shown in, with no mark left"
    row = {c["name"]: c for c in job["detail"]["checks"]}
    assert row["resolution"]["ok"] and row["rotation"]["ok"] and "none stated" in row["rotation"]["detail"]
    assert change(film, made) < ENCODER_LOSS, "the same pictures as a player shows of the source"
    assert change(film, made, as_stored=True) > TURNED_AWAY, "and the comparison would notice pictures that were not turned"
    src = job["detail"]["source"]
    assert (src["width"], src["height"], src["rotation"], src["stored_width"], src["stored_height"]) == (*SHOWN[degrees], degrees, *STORED)


@real
def test_a_plain_file_gets_no_rotation_check(place):
    """What it tests: a file without a mark is converted as before: no "rotation" row, nothing about a turn in its details."""
    media, tmp = place
    job = convert(turned(media / "Harbour Lights.mp4", 0), tmp / "out", min_savings_pct=0)
    assert job["status"] == "done", job["message"]
    assert "rotation" not in [c["name"] for c in job["detail"]["checks"]] and "rotation" not in job["detail"]["source"]


@real
def test_an_output_that_lost_the_turn_fails_the_spaced_quality_pass(tmp_path):
    """What it tests: an output stored unturned and without the mark (what frames kept on the GPU produced) scores far below any target at every 12th frame, now that both files are compared as shown."""
    film = turned(tmp_path / "Night Train.mp4", 180, seconds=40)
    lost = str(tmp_path / "lost.mkv")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-noautorotate", "-i", film, "-c:v", "libx265", "-preset", "ultrafast", "-crf", "16",
                    "-pix_fmt", "yuv420p10le", lost], check=True)
    assert mark(lost) == (*STORED, None), "the stand-in is what the fault produced: same size, pictures unturned, no mark"
    info = probe(film)
    scores = quality.vmaf_frames(lost, film, info, str(tmp_path), subsample=12, duration=info.duration)
    assert scores and sum(scores) / len(scores) < 50, "upside down against upright cannot pass"
    good = str(tmp_path / "good.mkv")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", film, "-c:v", "libx265", "-preset", "ultrafast", "-crf", "16",
                    "-pix_fmt", "yuv420p10le", good], check=True)
    fine = quality.vmaf_frames(good, film, info, str(tmp_path), subsample=12, duration=info.duration)
    assert sum(fine) / len(fine) > 85, "the same pass accepts the output that was turned"


def test_the_rotation_check_holds_an_encode_and_a_copy_to_their_own_rule():
    """What it tests: an encode must state no turn (its pictures are already turned); a copied video stream must state the source's turn."""
    source = facts(display_matrix=True, rotation=90)
    assert shown_alike(source, facts(), copied=False)[0]
    ok, said = shown_alike(source, facts(display_matrix=True, rotation=90), copied=False)
    assert not ok and "already turned" in said, "a second turn would show the picture wrongly"
    assert shown_alike(source, facts(display_matrix=True, rotation=90), copied=True)[0]
    ok, said = shown_alike(source, facts(), copied=True)
    assert not ok and "the source states 90 degrees" in said, "a copy that lost the mark would be shown as stored"
    assert not shown_alike(source, facts(display_matrix=True, rotation=270), copied=True)[0]


@pytest.mark.parametrize("is_turned,ways", [(True, [False]), (False, [True])])
def test_the_player_shows_a_turned_file_through_memory(monkeypatch, is_turned, ways):
    """What it tests: the player starts a turned file's stream on the CPU way only, where ffmpeg turns the picture; other files still start on the GPU."""
    p = compare.Player()
    p.session = "page"
    view = {"src": {}, "out": {}, "audio": [False, False], "matrix": "bt709", "turned": is_turned}
    monkeypatch.setattr(p, "_held", lambda job, settings, session, t: view)
    monkeypatch.setattr(p, "gpu", lambda settings: True)
    started = []
    quick = [sys.executable, "-c", "import sys,time; sys.stdout.buffer.write(b'v'*70000); sys.stdout.flush(); time.sleep(60)"]
    monkeypatch.setattr(compare, "stream", lambda *a, **k: started.append(a[5]) or list(quick))
    try:
        p.play({"id": 7}, dict(config.DEFAULTS), "page", 0.0, 0.02, None, 1)
        assert started == ways
    finally:
        p._stop_all()


def test_the_details_name_the_turn():
    """What it tests: the details' source line says how the picture is stored and by how much it is turned for display."""
    import os
    page = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "web", "app.js"), encoding="utf-8").read()
    assert "turnedNote(src)" in page and "turned ${src.rotation}° for display" in page and "stored ${src.stored_width}×${src.stored_height}" in page
