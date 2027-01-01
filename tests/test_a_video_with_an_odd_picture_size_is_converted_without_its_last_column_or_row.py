"""A video with an odd picture width or height is converted without its last column or row of pixels.

What is tested: the encoders the app uses store colour at half the picture's width and height, so
they take even sizes only. The software encoders refuse an odd size, and the NVIDIA one rounds it up
by itself. On the owner's server the one-process sample method then compared a reference of the odd
size with an encode one pixel larger each way, which the scoring tool refuses, and the final check
"resolution" asked for the source's exact size, which no encode of such a file can have: an
odd-sized file worth converting could never be converted.

The owner's pick: trim to the even size. The last column and/or row is left out, only where the
size is odd, by one filter that stands first in every encode (`encoders.even_picture`); the
reference of every quality score gets the same filter; the check "resolution" of a conversion
expects the even size; and such a file is decoded on the CPU, because the GPU decoder hands back a
picture of the next even size. A file with an even size gets exactly the arguments it got before.

The whole conversion and the trials run on the CPU with a made-up clip built by ffmpeg alone
(`standins.odd_sized`); the GPU commands are checked as arguments, because this machine has no GPU.
What each test checks is stated in its first line.
"""
import array
import os
import subprocess

import pytest

from tests.standins import convert, odd_sized
from vc import config, hardware, quality
from vc.encoders import GPU_DECODE, GPU_FRAMES, Candidate, candidates, even_picture, even_size, frames_on_gpu, video_args
from vc.probe import MediaInfo, probe
from vc.tools import FFMPEG

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
ENCODER_LOSS = 12     # mean change of the brightness numbers (of 1,023) that the encoder alone makes on this clip (measured: 9.7)
APART = 1.5           # another cut of the source is at least this many times further away (measured: moved by a pixel 2.6, squeezed 1.6)


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def facts(**more) -> MediaInfo:
    return MediaInfo(**{**dict(path="s.mkv", size=1, duration=7200.0, container="matroska", width=1279, height=719, fps=30.0, bit_depth=8,
                               gpu_decode=True, gpu_frames=True, gpu_measure=True, gpu_select=True), **more})


def brightness(path, cut="", ten_bit=False):
    """The brightness numbers of the pictures 0, 24 and 48, times four for an 8-bit file, after the filter `cut`."""
    chain = "select='eq(n,0)+eq(n,24)+eq(n,48)'," + (cut + "," if cut else "") + ("format=gray10le" if ten_bit else "format=gray")
    out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-vf", chain, "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                         capture_output=True).stdout
    values = array.array("H" if ten_bit else "B")
    values.frombytes(out)
    return [v if ten_bit else 4 * v for v in values]


def distance(one, other):
    assert len(one) == len(other) and one
    return sum(abs(a - b) for a, b in zip(one, other)) / len(one)


@pytest.mark.parametrize("size, cut", [((1279, 719), ["crop=1278:718:0:0"]), ((1279, 720), ["crop=1278:720:0:0"]), ((1280, 719), ["crop=1280:718:0:0"]),
                                       ((1280, 720), []), ((1, 1), ["crop=0:0:0:0"])])
def test_only_an_odd_width_or_height_loses_a_pixel(size, cut):
    """What it tests: the filter names the even size and starts at the top left corner; the even dimension keeps every pixel; an even picture gets no filter at all."""
    info = facts(width=size[0], height=size[1])
    if size == (1, 1):
        assert even_size(info) == (0, 0)   # such a file is refused earlier, by its size; the helper only has to stay a number
        return
    assert even_picture(info) == cut and even_size(info) == (size[0] // 2 * 2, size[1] // 2 * 2)


@pytest.mark.parametrize("encoder", ["libx265", "libsvtav1", "hevc_nvenc", "av1_nvenc", "hevc_qsv", "hevc_vaapi"])
def test_the_trim_stands_first_in_every_encoders_filters(encoder):
    """What it tests: for every encoder the first filter of an odd-sized file's encode is the trim, so every later filter and the encoder see the even picture."""
    assert video_args(Candidate(encoder, "standard", {}), 24, facts()).filters[0] == "crop=1278:718:0:0"


def test_a_file_with_an_even_size_gets_the_arguments_it_got_before():
    """What it tests: an even-sized file has no trim in its filters and keeps its frames on the GPU where that was proven, as before."""
    cand = Candidate("hevc_nvenc", "standard", {})
    plain = video_args(cand, 24, facts(width=1280, height=720))
    assert plain.pre_input == GPU_FRAMES and plain.filters == ["scale_cuda=format=p010le"] and frames_on_gpu(cand, facts(width=1280, height=720))
    assert video_args(Candidate("libx265", "standard", {}), 24, facts(width=1280, height=720)).filters == []


@pytest.mark.parametrize("size", [(1279, 719), (1279, 720), (1280, 719)])
def test_an_odd_sized_file_is_decoded_on_the_cpu_for_the_encode(size):
    """What it tests: with every GPU path proven, the encode of an odd-sized file has no GPU decoding and no frames kept on the GPU; the trim works on frames in memory."""
    cand, info = Candidate("hevc_nvenc", "standard", {}), facts(width=size[0], height=size[1])
    va = video_args(cand, 24, info)
    assert not frames_on_gpu(cand, info) and va.pre_input == [] and "-hwaccel" not in va.pre_input
    assert va.filters == even_picture(info) and not any("cuda" in f for f in va.filters) and "p010le" in va.codec
    assert va.pre_input != GPU_DECODE and va.pre_input != GPU_FRAMES


@pytest.mark.parametrize("spacing", [1, 3, 6, 12])
def test_the_reference_of_a_score_is_trimmed_the_same_way_and_read_on_the_cpu(monkeypatch, tmp_path, spacing):
    """What it tests: at every spacing the scoring command has no GPU decoding for an odd-sized file, the reference carries the trim and the encode's side does not."""
    calls = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        log = cmd[cmd.index("-lavfi") + 1].split("log_path=")[1].split(":n_threads")[0]
        with open(log, "w") as fh:
            fh.write('{"frames": [{"metrics": {"vmaf": 95.0}}, {"metrics": {"vmaf": 94.0}}]}')
        return {"frames": 2, "stalls": 0}

    monkeypatch.setattr(quality, "run_ffmpeg", fake)
    quality.vmaf_frames("out.mkv", "src.mkv", facts(), str(tmp_path), subsample=spacing)
    graph = calls[-1][calls[-1].index("-lavfi") + 1]
    encoded, reference = graph.split(";")[0], graph.split(";")[1]
    assert len(calls) == 1 and "-hwaccel" not in calls[-1] and "hwdownload" not in graph
    assert "crop=1278:718:0:0," in reference and reference.startswith("[1:") and "crop" not in encoded
    calls.clear()
    quality.vmaf_frames("out.mkv", "src.mkv", facts(width=1280, height=720, gpu_measure=False, gpu_select=False), str(tmp_path), subsample=spacing)
    assert "crop" not in calls[-1][calls[-1].index("-lavfi") + 1], "an even-sized file's reference is compared whole"


@real
@pytest.mark.parametrize("size", ["321x181", "321x180", "320x181"])
def test_both_sample_methods_score_an_odd_sized_clip(tmp_path, size):
    """What it tests: the one-process method and the per-sample method both encode and score samples of a clip that is odd in width, in height or in both, with every picture scored and about the same result."""
    info = probe(odd_sized(tmp_path / "Night Train.mkv", size, seconds=12))
    assert f"{info.width}x{info.height}" == size
    samples = quality.extract_samples(info, str(tmp_path), 2, 2.0)
    cand = candidates("libx265", "fast", False)[0]
    means = {}
    for method in ("combined", "separate"):
        state = {"method": method}
        frames, _, _ = quality.run_trial(list(samples), cand, 26, info, str(tmp_path), {"encode": 0, "score": 0}, state=state)
        assert state["method"] == method and "fallback" not in state, "the method ran as asked, without being given up"
        assert len(frames) == sum(s.frames for s in samples) and min(frames) > 50
        means[method] = sum(frames) / len(frames)
    assert abs(means["combined"] - means["separate"]) < 1.0


@real
def test_an_odd_sized_file_is_converted_and_only_its_last_column_and_row_are_gone(place):
    """What it tests: a whole conversion of a 321x181 clip ends converted at 320x180 with every check passed and no sample method given up; the output's pictures are the source's without the last column and row, not the source moved or squeezed."""
    media, tmp = place
    src = odd_sized(media / "Harbour Lights.mkv")
    job = convert(src, tmp / "out")
    detail = job["detail"]
    assert job["status"] == "done", job["message"]
    assert detail["even_picture"] == {"source": "321x181", "output": "320x180"}
    assert "sampling_fallback" not in detail and not detail.get("warnings")
    checks = {c["name"]: c for c in detail["checks"]}
    assert all(c["ok"] for c in checks.values()), [c for c in checks.values() if not c["ok"]]
    assert checks["resolution"]["detail"] == "320x180 (the source's 321x181 without its last column or row)"
    assert os.path.exists(src), "the source is left alone: the output went to the output folder"
    out = [os.path.join(root, name) for root, _, names in os.walk(tmp / "out") for name in names]
    assert len(out) == 1
    made = probe(out[0])
    assert (made.width, made.height) == (320, 180)
    now = brightness(out[0], ten_bit=True)
    same = distance(now, brightness(src, "crop=320:180:0:0"))
    assert same < ENCODER_LOSS, "the top left 320x180 of the source, as it was"
    assert distance(now, brightness(src, "crop=320:180:1:1:exact=1")) > APART * same, "not the picture moved by a pixel"
    assert distance(now, brightness(src, "scale=320:180")) > APART * same, "not the picture squeezed to the even size"
