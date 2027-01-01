"""Ordinary video whose header calls its colours RGB is converted with the standard colour label.

What is tested: a file's video stream can state the colour matrix "gbr" (red, green and blue
planes) although its pictures are stored the way video normally is, as brightness and two colour
planes. The encoders refuse that label, so such a file failed within a minute ("-colorspace gbr").
Dropping the label from the encoder's options alone is wrong: the decoded pictures still carry it,
and ffmpeg then converts them through RGB, which changes every value and lowers the scores.

Now the header's label is replaced by the matrix the picture size implies (BT.709 from 720 lines
up on the shorter side, else BT.601, the rule of the compare page), and one filter
(`encoders.relabel`) says so first in every chain that decodes the file: the encode, the reference
of every quality score, the joined samples of the one-process method, the animation look, the
compare page. No picture data is changed: scores, sizes and the stored pictures are the same as for
a copy of the clip that is labelled right. Such a file is decoded on the CPU. A video whose pictures
really are RGB is kept with its reason. A file labelled right gets the arguments it got before.

The stand-ins are built by ffmpeg alone (`standins.plain_video`, `called_rgb`, `real_rgb`); the GPU
commands are checked as arguments, because this machine has no GPU. Every name is made up. What each
test checks is stated in its first line.
"""
import hashlib
import os
import subprocess
from dataclasses import replace

import pytest

from tests.standins import called_rgb, convert, plain_video, real_rgb
from vc import classify, compare, config, hardware, learn, pipeline, quality
from vc.encoders import GPU_DECODE, GPU_FRAMES, Candidate, candidates, frames_on_gpu, in_memory_only, relabel, video_args
from vc.probe import MediaInfo, mislabelled_rgb, probe, stores_rgb, use_picture_colours
from vc.tools import FFMPEG

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
WRONG_READING = 5.0   # points of VMAF the score falls by at least when the reference is read with the wrong label (measured: 12.2)
PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


@pytest.fixture()
def pair(place):
    """The same pictures twice: labelled right, and called RGB."""
    media, _ = place
    right = plain_video(media / "Harbour Lights.mp4")
    return right, called_rgb(right, media / "Night Train.mp4")


@pytest.fixture()
def hd_pair(place):
    """The same pictures twice at 720 lines, where the wrong label changes what ffmpeg reads (below that its fallback happens to be the right matrix)."""
    media, _ = place
    right = plain_video(media / "Harbour Lights HD.mp4", size="720x720", seconds=8, matrix="bt709", crf=16)
    return right, called_rgb(right, media / "Night Train HD.mp4")


def pictures(path):
    """Checksum over every decoded picture of the file, exactly as stored (no conversion)."""
    return subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v:0", "-f", "md5", "-"], capture_output=True, text=True, check=True).stdout.strip()


def facts(**more) -> MediaInfo:
    return MediaInfo(**{**dict(path="s.mkv", size=1, duration=7200.0, container="matroska", width=1920, height=1080, fps=30.0, bit_depth=8,
                               pix_fmt="yuv420p", color_space="bt709", gpu_decode=True, gpu_frames=True, gpu_measure=True, gpu_select=True), **more})


# ---- reading the header ----------------------------------------------------------------------------

def test_the_header_label_is_replaced_by_the_matrix_the_size_implies(pair, place):
    """What it tests: a 320x180 clip called RGB is read as BT.601 and says that it was relabelled; the copy labelled right is read as it is; a 1280x720 clip called RGB, and a portrait one of 720x1280, are read as BT.709."""
    right, wrong = pair
    media, _ = place
    assert (probe(right).color_space, probe(right).relabelled) == ("smpte170m", "")
    info = probe(wrong)
    assert (info.color_space, info.relabelled, info.pix_fmt) == ("smpte170m", "smpte170m", "yuv420p")
    for size in ("1280x720", "720x1280"):
        large = called_rgb(plain_video(media / f"a{size}.mp4", size=size, seconds=1, matrix="bt709", crf=30), media / f"b{size}.mp4")
        assert (probe(large).color_space, probe(large).relabelled) == ("bt709", "bt709"), size


def test_the_pictures_own_label_does_not_bring_the_wrong_one_back(pair):
    """What it tests: the pictures of such a file repeat the RGB label; the step that takes a differing label from the pictures leaves the corrected one alone and reports no change."""
    _, wrong = pair
    info = probe(wrong)
    assert use_picture_colours(info) == {} and info.color_space == "smpte170m"


def test_real_rgb_is_told_apart_from_a_wrong_label(place, pair):
    """What it tests: a clip stored as red, green and blue planes is not relabelled and counts as RGB; the wrongly labelled clip counts as ordinary video."""
    media, _ = place
    rgb = probe(real_rgb(media / "Episode 01.mkv"))
    assert stores_rgb(rgb) and not mislabelled_rgb(rgb) and rgb.relabelled == "" and rgb.pix_fmt.startswith("gbr")
    assert not stores_rgb(probe(pair[1]))


# ---- the arguments ---------------------------------------------------------------------------------

def test_the_label_filter_stands_first_and_the_encoder_is_asked_for_the_standard_label():
    """What it tests: for every encoder the first filter of a relabelled file says its matrix, the encoder is asked for that matrix, and "gbr" appears nowhere; before an odd-size trim too."""
    for encoder in ("libx265", "libsvtav1", "hevc_nvenc", "av1_nvenc"):
        va = video_args(Candidate(encoder, "one"), 26, facts(color_space="bt709", relabelled="bt709"))
        assert va.filters[0] == "setparams=colorspace=bt709", encoder
        assert va.codec[va.codec.index("-colorspace") + 1] == "bt709" and "gbr" not in " ".join([*va.pre_input, *va.filters, *va.codec]), encoder
    odd = video_args(Candidate("libx265", "one"), 26, facts(width=1279, height=719, color_space="bt709", relabelled="bt709"))
    assert odd.filters[:2] == ["setparams=colorspace=bt709", "crop=1278:718:0:0"]


def test_a_file_labelled_right_gets_the_arguments_it_got_before():
    """What it tests: without a corrected label there is no such filter in the encode, in the score or in the joined samples."""
    info = facts()
    assert relabel(info) == [] and not in_memory_only(info)
    assert not any("setparams" in f for f in video_args(Candidate("hevc_nvenc", "one"), 26, info).filters)
    assert "setparams" not in quality._segments(0, [quality.Sample("a.mkv", 0.0, 1, 72)])


def test_such_a_file_stays_off_the_gpu():
    """What it tests: with every GPU path proven available, a relabelled file gets no GPU decoding and no frames kept on the GPU in the encode; the same file labelled right gets both."""
    wrong, right = facts(relabelled="bt709"), facts()
    cand = Candidate("hevc_nvenc", "one")
    assert frames_on_gpu(cand, right) and not frames_on_gpu(cand, wrong) and in_memory_only(wrong)
    pre = video_args(cand, 26, wrong).pre_input
    assert not any(x in pre for x in (*GPU_DECODE, *GPU_FRAMES)) and video_args(cand, 26, right).pre_input


def test_every_sample_of_the_one_process_method_says_its_matrix_first():
    """What it tests: each joined sample starts with the label filter, before its cut."""
    samples = [quality.Sample("a.mkv", 0.0, 1, 72), quality.Sample("b.mkv", 0.0, 1, 72)]
    graph = quality._segments(1, samples, relabel(facts(relabelled="smpte170m")))
    assert graph.count("setparams=colorspace=smpte170m,") == 2 and graph.startswith("[1:v:0]setparams=colorspace=smpte170m,")


# ---- the same pictures, the same scores ------------------------------------------------------------

@real
def test_trials_score_and_weigh_the_same_as_for_the_copy_labelled_right(hd_pair, place):
    """What it tests: at 720 lines, with both sample methods the wrongly labelled clip gives the same scores, picture for picture, and the same encoded size as the copy labelled right, without a fallback."""
    _, tmp = place
    cand = candidates("libx265", "fast", False)[0]
    got = {}
    for name, path in zip(("right", "wrong"), hd_pair):
        info = probe(path)
        assert info.color_space == "bt709"
        work = tmp / name
        work.mkdir()
        samples = quality.extract_samples(info, str(work), 2, 2.0)
        for method in ("combined", "separate"):
            state = {"method": method}
            frames, size, _ = quality.run_trial(samples, cand, 26, info, str(work), {"encode": 0, "score": 0}, state=state)
            got[name, method] = ([round(f, 3) for f in frames], size, state.get("fallback"))
    for method in ("combined", "separate"):
        assert got["wrong", method] == got["right", method] and got["wrong", method][2] is None, method


@real
def test_without_the_filter_the_pictures_are_read_as_other_pictures(hd_pair, place):
    """What it tests: the control. One encode of the wrongly labelled clip is scored twice against its source: with the filter on the reference the score is that of the copy labelled right, without it ffmpeg reads the reference through RGB and the score is far lower."""
    right, wrong = hd_pair
    _, tmp = place
    cand = candidates("libx265", "fast", False)[0]
    mean = {}
    for name, info, reference in (("right", probe(right), probe(right)), ("with", probe(wrong), probe(wrong)), ("without", probe(wrong), replace(probe(wrong), relabelled=""))):
        out = str(tmp / f"{name}.mkv")
        quality.encode_video_only(info.path, out, cand, 30, info)
        frames = quality.vmaf_frames(out, info.path, reference, str(tmp), subsample=3)
        mean[name] = sum(frames) / len(frames)
    assert mean["with"] == mean["right"], mean
    assert mean["right"] - mean["without"] > WRONG_READING, mean


def test_the_animation_look_reads_the_same_pictures(hd_pair):
    """What it tests: the figures the animation detector takes from the wrongly labelled clip are those of the copy labelled right; read without the filter they are others (the control)."""
    right, wrong = hd_pair
    assert classify.measure(probe(wrong), 4) == classify.measure(probe(right), 4)
    assert classify.measure(replace(probe(wrong), relabelled=""), 4) != classify.measure(probe(right), 4)


def test_the_compare_page_shows_the_same_picture(hd_pair):
    """What it tests: the still picture the compare page cuts from the wrongly labelled clip is, byte for byte, the one from the copy labelled right, and its input says the matrix first."""
    stills = []
    for path in hd_pair:
        info = probe(path)
        f = compare.facts(path)
        f["relabel"] = info.relabelled
        stills.append(hashlib.md5(subprocess.run(compare.still(f, 3.0, 0.02, compare.matrix_for(info)), capture_output=True, check=True).stdout).hexdigest())
    assert stills[0] == stills[1]
    assert compare._input({**f, "relabel": "smpte170m"}, 3.0, 0.02)[1].startswith("setparams=colorspace=smpte170m,")
    assert "setparams" not in compare._input({**f, "relabel": ""}, 3.0, 0.02)[1]


# ---- the whole conversion --------------------------------------------------------------------------

@real
def test_the_whole_conversion_passes_and_stores_the_same_pictures(pair, place):
    """What it tests: the wrongly labelled clip is converted and verified; its output states the standard label and holds, picture for picture, what the conversion of the copy labelled right holds; the details say what was done; nothing is on Issues."""
    right, wrong = pair
    _, tmp = place
    jobs = {name: convert(path, tmp / f"out-{name}") for name, path in (("right", right), ("wrong", wrong))}
    job = jobs["wrong"]
    assert job["status"] == "done", job["message"]
    out = probe(job["output_path"])
    assert (out.color_space, out.relabelled, out.pix_fmt) == ("smpte170m", "", "yuv420p10le")
    assert job["detail"]["rgb_label"] == {"header": "gbr", "used": "smpte170m", "pix_fmt": "yuv420p"}
    assert job["detail"]["source"]["pix_fmt"] == "yuv420p" and "colour_labels" not in job["detail"]
    assert all(c["ok"] for c in job["detail"]["checks"]), [c for c in job["detail"]["checks"] if not c["ok"]]
    assert "fallback" not in str(job["detail"].get("sampling", "")) and not job.get("warned")
    assert jobs["right"]["status"] == "done" and "rgb_label" not in jobs["right"]["detail"]
    assert pictures(job["output_path"]) == pictures(jobs["right"]["output_path"])
    assert job["output_size"] == jobs["right"]["output_size"]


def test_a_video_that_really_is_rgb_is_kept_with_its_reason(place):
    """What it tests: a clip stored as RGB ends as a kept original that says why, files under its own reason, and is left out of Issues; the check that judges a waiting file says the same without reading it."""
    media, tmp = place
    src = real_rgb(media / "Episode 01.mkv")
    with pytest.raises(pipeline.Skip, match="stores its pictures as RGB \\(gbrp\\)"):
        pipeline.check_supported(probe(src), dict(config.DEFAULTS))
    job = convert(src, tmp / "out")
    assert job["status"] == "skipped" and "stores its pictures as RGB (gbrp)" in job["message"] and "original is kept" in job["message"]
    assert learn.categorize("skipped", job["message"]) == "RGB video" and not learn.kept_as_intended("RGB video")
    from vc.db import Database
    assert Database().issues() == [] and os.path.getsize(src) > 0


def test_the_details_say_what_was_done():
    """What it tests: the details page has a line for a corrected label that names the stored format and the label used, and says that no colour value was changed."""
    line = PAGE[PAGE.index('id: "rgb-label"'):PAGE.index('id: "even-picture"')]
    assert "d.rgb_label.pix_fmt" in line and "d.rgb_label.used" in line and "No colour value was changed." in line
