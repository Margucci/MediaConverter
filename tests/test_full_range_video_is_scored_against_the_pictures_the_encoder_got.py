"""8-bit full-range video is brought to 10 bits the same way for the encode and for every score.

What is tested: ffmpeg brings 8-bit values to 10 bits by 4 when the video uses the limited range, on
every path. For video that uses the full range (0 to 255, common in phone and web clips) it
multiplies by 4 on one path and by 1023/255 on another, depending on the layout the frames arrive in
and the layout asked for. The encode and the reference of a quality score take different paths, so a
correct encode was compared with pictures a hair brighter or darker than its own: the samples of
such a file read too low (the app then chose a higher quality than needed, or kept the file), and the
whole-file check read too high. Found on the owner's results as a steady gap between the two on
full-range files and none on the others.

Now the values of such a file are read as limited range for the one step to 10 bits
(`encoders.ten_bit`, `as_limited`) and called full range again after it: in the encode, on the
reference of every score and in the one-process sample method. No picture value changes beyond that
step: the pictures an encoder gets, the scores, the encoded size and the stored pictures are those of
a copy of the clip labelled limited range. Such a file is not kept on the GPU between decoder and
encoder, and its frames are selected after decoding. A file that is not 8-bit full range gets the
arguments it got before.

The stand-ins are built by ffmpeg alone (`standins.plain_video`, `range_flag`): one clip twice, with
the same stored values and the other range flag. The GPU commands are checked as arguments, because
this machine has no GPU; frames handed back by a GPU decoder are imitated by their layout (nv12).
Every name is made up. What each test checks is stated in its first line.
"""
import subprocess
from dataclasses import replace

import pytest

from tests.standins import convert, plain_video, range_flag
from vc import config, hardware, quality
from vc.encoders import AS_LIMITED, GPU_DECODE, GPU_FRAMES, Candidate, as_limited, candidates, frames_on_gpu, full_range_8bit, ten_bit, video_args
from vc.probe import MediaInfo, probe
from vc.tools import FFMPEG, FFMPEG_VMAF

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
OTHER_WAY = 0.3   # points of VMAF the score falls by at least when the reference goes to 10 bits the other way (measured: 0.8)
AGAIN = ["setparams=range=pc"]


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
    """The same stored values twice: labelled limited range, and labelled full range."""
    media, _ = place
    made = plain_video(media / "made.mp4", size="640x360", seconds=8, matrix="bt709", crf=14)
    return range_flag(made, media / "Harbour Lights.mp4", False), range_flag(made, media / "Night Train.mp4", True)


@pytest.fixture()
def long_pair(place):
    """The same again, small and long enough for a whole conversion (files under 20 seconds are not converted)."""
    media, _ = place
    made = plain_video(media / "made long.mp4", size="320x180", seconds=24, matrix="smpte170m", crf=10)
    return range_flag(made, media / "Harbour Lights long.mp4", False), range_flag(made, media / "Night Train long.mp4", True)


def facts(**more) -> MediaInfo:
    return MediaInfo(**{**dict(path="s.mp4", size=1, duration=7200.0, container="mov", width=1920, height=1080, fps=30.0, bit_depth=8,
                               pix_fmt="yuvj420p", color_range="pc", color_space="bt709", gpu_decode=True, gpu_frames=True, gpu_measure=True, gpu_select=True), **more})


def ten_bit_values(binary, src, filters):
    """Checksum of every picture's values after these filters, written out as 10-bit planes."""
    ran = subprocess.run([binary, "-v", "error", "-i", str(src), "-map", "0:v:0", "-vf", ",".join(filters), "-pix_fmt", "yuv420p10le", "-f", "md5", "-"],
                         capture_output=True, text=True, check=True)
    return ran.stdout.strip()


def pictures(path):
    return subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v:0", "-f", "md5", "-"], capture_output=True, text=True, check=True).stdout.strip()


# ---- which files -----------------------------------------------------------------------------------

@pytest.mark.parametrize("more, full", [
    (dict(pix_fmt="yuvj420p", color_range="pc"), True),        # H.264 and HEVC from a phone: the decoder's layout name says it
    (dict(pix_fmt="yuv420p", color_range="pc"), True),         # VP9 and AV1 say it by the range alone
    (dict(pix_fmt="yuvj420p", color_range=""), True),          # a header that states no range, a layout that does
    (dict(pix_fmt="yuvj422p", color_range="pc"), True),
    (dict(pix_fmt="yuv420p", color_range="tv"), False),
    (dict(pix_fmt="yuv420p", color_range=""), False),
    (dict(pix_fmt="yuvj420p", color_range="tv"), False),       # the pictures' own label was taken (probe.use_picture_colours)
    (dict(pix_fmt="yuv420p10le", color_range="pc", bit_depth=10), False),   # no step from 8 to 10 bits
    (dict(pix_fmt="gbrp", color_range="pc"), False),           # RGB planes are kept as they are, with their reason
])
def test_a_file_is_full_range_when_its_8_bit_pictures_say_so(more, full):
    """What it tests: 8-bit brightness-and-colour video whose range is full, by the header's range or the layout's name; nothing else."""
    info = facts(**more)
    assert full_range_8bit(info) is full
    assert as_limited(info) == (AS_LIMITED if full else [])
    assert ten_bit(info, "p010le") == ([*AS_LIMITED, "format=p010le", *AGAIN] if full else [])


def test_the_pair_is_one_clip_with_two_labels(pair):
    """What it tests: the stand-ins. Both decode to the same values; one is read as limited range, the other as full range in the layout "yuvj420p"."""
    limited, full = probe(pair[0]), probe(pair[1])
    assert (limited.pix_fmt, limited.color_range, full.pix_fmt, full.color_range) == ("yuv420p", "tv", "yuvj420p", "pc")
    assert full_range_8bit(full) and not full_range_8bit(limited)
    raw = [subprocess.run([FFMPEG, "-v", "error", "-i", p, "-map", "0:v:0", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout for p in pair]
    assert raw[0] == raw[1] and len(raw[0]) > 1_000_000


# ---- the values an encoder and a score get ----------------------------------------------------------

@pytest.mark.parametrize("binary", [FFMPEG, FFMPEG_VMAF], ids=["the encoding ffmpeg", "the scoring ffmpeg"])
def test_without_the_step_the_two_paths_give_other_values(pair, binary):
    """What it tests: the cause, as the control. Full-range pictures become other 10-bit values by way of p010le than directly, and the other way round when they arrive as nv12; limited-range pictures do not."""
    limited, full = pair
    for src, differ in ((limited, False), (full, True)):
        cpu = {layout: ten_bit_values(binary, src, [f"format={layout}"]) for layout in ("p010le", "yuv420p10le")}
        gpu = {layout: ten_bit_values(binary, src, ["format=nv12", f"format={layout}"]) for layout in ("p010le", "yuv420p10le")}
        assert (cpu["p010le"] != cpu["yuv420p10le"]) is differ and (gpu["p010le"] != gpu["yuv420p10le"]) is differ
        if differ:
            assert cpu["p010le"] == gpu["yuv420p10le"] and cpu["yuv420p10le"] == gpu["p010le"], "the two paths are swapped for frames from a GPU decoder"
    assert ten_bit_values(binary, full, ["format=p010le"]) == ten_bit_values(binary, limited, ["format=p010le"]), "one of the two is the limited-range result"


@pytest.mark.parametrize("binary", [FFMPEG, FFMPEG_VMAF], ids=["the encoding ffmpeg", "the scoring ffmpeg"])
@pytest.mark.parametrize("arrives", [[], ["format=nv12"]], ids=["decoded on the CPU", "as a GPU decoder hands it back"])
def test_with_the_step_every_path_gives_the_values_of_the_limited_range_copy(pair, binary, arrives):
    """What it tests: the encoder's filters for each 10-bit layout, and the reference's filters, all give the full-range clip the values the limited-range copy has, picture for picture."""
    limited, full = pair
    info = probe(full)
    want = ten_bit_values(binary, limited, ["format=yuv420p10le"])
    assert want == ten_bit_values(binary, limited, ["format=p010le"])
    for layout in ("p010le", "yuv420p10le", "p010"):
        assert ten_bit_values(binary, full, [*arrives, *ten_bit(info, layout)]) == want, layout
    assert ten_bit_values(binary, full, [*arrives, *as_limited(info), "format=yuv420p10le"]) == want, "the reference of a score"


# ---- the arguments ---------------------------------------------------------------------------------

def test_every_encoder_gets_the_step_before_its_10_bit_layout():
    """What it tests: the filters end with the step in the layout the encoder is asked for; for VAAPI it stands before the upload."""
    info = facts()
    for encoder, layout in (("hevc_nvenc", "p010le"), ("av1_nvenc", "p010le"), ("hevc_qsv", "p010le"), ("libx265", "yuv420p10le"), ("libsvtav1", "yuv420p10le")):
        va = video_args(Candidate(encoder, "x", ()), 24, info)
        assert va.filters[-4:] == [*AS_LIMITED, f"format={layout}", *AGAIN], encoder
        assert va.codec[va.codec.index("-pix_fmt") + 1] == layout
        assert va.codec[va.codec.index("-color_range") + 1] == "pc", "the output is still called full range"
    va = video_args(Candidate("hevc_vaapi", "x", ()), 24, info)
    assert va.filters[-5:] == [*AS_LIMITED, "format=p010", *AGAIN, "hwupload"]


def test_nothing_of_such_a_file_stays_on_the_gpu_between_decoder_and_encoder():
    """What it tests: the NVIDIA encoder gets frames through memory, where the step is made; decoding on the GPU stays, and the frames of a spaced score are selected after decoding."""
    info, cand = facts(), Candidate("hevc_nvenc", "x", ())
    assert not frames_on_gpu(cand, info)
    va = video_args(cand, 24, info)
    assert va.pre_input == GPU_DECODE and "scale_cuda=format=p010le" not in va.filters
    assert frames_on_gpu(cand, facts(pix_fmt="yuv420p", color_range="tv")), "a limited-range file keeps its frames on the GPU as before"
    ran = []
    quality_run, quality.run_ffmpeg = quality.run_ffmpeg, lambda cmd, **kw: ran.append(cmd) or (_ for _ in ()).throw(quality.ToolError("stop here", stderr="stop"))
    try:
        with pytest.raises(quality.ToolError):
            quality.vmaf_frames("out.mkv", "s.mp4", info, "/tmp", subsample=12)
    finally:
        quality.run_ffmpeg = quality_run
    assert len(ran) == 1 and ran[0][:len(GPU_DECODE)] == GPU_DECODE and ran[0][:len(GPU_FRAMES)] != GPU_FRAMES, "decoded on the GPU, not kept there"
    assert "hwdownload" not in ran[0][ran[0].index("-lavfi") + 1]


def test_the_scoring_graphs_read_both_sides_as_limited_range():
    """What it tests: the reference passes the same two filters before its 10-bit layout, and the encode is relabelled too, so libvmaf is handed two inputs of one range and converts neither."""
    ran = []
    keep, quality.run_ffmpeg = quality.run_ffmpeg, lambda cmd, **kw: ran.append(cmd) or (_ for _ in ()).throw(quality.ToolError("stop here", stderr="stop"))
    try:
        for info in (facts(gpu_measure=False), facts(gpu_measure=False, pix_fmt="yuv420p", color_range="tv")):
            with pytest.raises(quality.ToolError):
                quality.vmaf_frames("out.mkv", "s.mp4", info, "/tmp")
    finally:
        quality.run_ffmpeg = keep
    full, limited = (cmd[cmd.index("-lavfi") + 1] for cmd in ran)
    assert "[0:v:0]settb=AVTB,setpts=N*40000,setparams=range=tv,format=yuv420p10le[d]" in full
    assert "format=yuv420p,setparams=range=tv,settb=AVTB,setpts=N*40000,format=yuv420p10le[r]" in full
    assert "setparams" not in limited and "format=yuv420p," not in limited, "a limited-range file is scored by the graph it had"


def test_a_file_that_is_not_full_range_gets_the_arguments_it_got_before():
    """What it tests: for limited-range and for 10-bit files no filter is added and the frames stay on the GPU where they did."""
    for info in (facts(pix_fmt="yuv420p", color_range="tv"), facts(pix_fmt="yuv420p", color_range=""), facts(pix_fmt="yuv420p10le", color_range="pc", bit_depth=10)):
        for encoder in ("hevc_nvenc", "hevc_qsv", "libx265", "libsvtav1"):
            va = video_args(Candidate(encoder, "x", ()), 24, replace(info, gpu_frames=False))
            assert va.filters == [], (encoder, info.pix_fmt)
        assert video_args(Candidate("hevc_vaapi", "x", ()), 24, info).filters == ["format=p010", "hwupload"]
        assert video_args(Candidate("hevc_nvenc", "x", ()), 24, info).filters == ["scale_cuda=format=p010le"]


# ---- the same pictures, the same scores ------------------------------------------------------------

@real
def test_trials_and_the_whole_file_score_as_for_the_limited_range_copy(pair, place):
    """What it tests: with both sample methods and in a whole-file score, the full-range clip gives the scores, picture for picture, the encoded size and the stored pictures of the limited-range copy, and keeps its label."""
    _, tmp = place
    cand = candidates("libx265", "fast", False)[0]
    got = {}
    for name, path in zip(("limited", "full"), pair):
        info = probe(path)
        work = tmp / name
        work.mkdir()
        samples = quality.extract_samples(info, str(work), 2, 2.0)
        for method in ("combined", "separate"):
            state = {"method": method}
            frames, size, _ = quality.run_trial(samples, cand, 26, info, str(work), {"encode": 0, "score": 0}, state=state)
            got[name, method] = ([round(f, 3) for f in frames], size, state.get("fallback"))
        out = str(work / "whole.mkv")
        size = quality.encode_video_only(path, out, cand, 26, info)
        got[name, "whole"] = ([round(f, 3) for f in quality.vmaf_frames(out, path, info, str(work))], size, pictures(out))
        got[name, "label"] = probe(out).color_range
    for way in ("combined", "separate", "whole"):
        assert got["full", way] == got["limited", way], way
        assert len(got["full", way][0]) > 40
    assert got["full", "combined"][2] is None, "no fallback to the per-sample method"
    assert (got["limited", "label"], got["full", "label"]) == ("tv", "pc")


@real
def test_an_encode_by_way_of_p010le_scores_as_the_limited_range_copy_and_lower_the_other_way(pair, place):
    """What it tests: the path of the NVIDIA encoder, imitated. Pictures made by its filters are encoded and scored against the source: the score is that of the limited-range copy; with the reference brought to 10 bits the earlier way it is lower (the control)."""
    _, tmp = place
    mean = {}
    for name, path in zip(("limited", "full"), pair):
        info = probe(path)
        va = video_args(Candidate("hevc_nvenc", "x", ()), 26, info)
        out = str(tmp / f"{name}.mkv")
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", path, "-map", "0:v:0", "-vf", ",".join([*va.filters, "format=p010le", "format=yuv420p10le"]),
                        "-c:v", "libx265", "-preset", "fast", "-crf", "26", "-x265-params", "log-level=error", out], check=True)
        frames = quality.vmaf_frames(out, path, info, str(tmp))
        mean[name] = sum(frames) / len(frames)
        if name == "full":
            earlier = replace(info, pix_fmt="yuv420p", color_range="tv")   # read as before: no step on the reference
            assert not full_range_8bit(earlier)
            frames = quality.vmaf_frames(out, path, earlier, str(tmp))
            mean["earlier"] = sum(frames) / len(frames)
    assert mean["full"] == mean["limited"], mean
    assert mean["full"] - mean["earlier"] > OTHER_WAY, mean


@real
def test_a_whole_conversion_of_a_full_range_clip_gives_the_file_of_the_limited_range_copy(long_pair, place):
    """What it tests: converted from start to end, the full-range clip passes every check, says in its details that it is full range, keeps that label, and holds the pictures the conversion of the limited-range copy holds."""
    _, tmp = place
    jobs = {name: convert(path, tmp / f"out-{name}") for name, path in zip(("limited", "full"), long_pair)}
    for name, job in jobs.items():
        assert job["status"] == "done", (name, job["message"])
        assert all(c["ok"] for c in job["detail"]["checks"]), [c for c in job["detail"]["checks"] if not c["ok"]]
    assert jobs["full"]["detail"]["full_range"] == {"pix_fmt": "yuvj420p", "color_range": "pc"}
    assert "full_range" not in jobs["limited"]["detail"]
    assert probe(jobs["full"]["output_path"]).color_range == "pc" and probe(jobs["limited"]["output_path"]).color_range == "tv"
    assert pictures(jobs["full"]["output_path"]) == pictures(jobs["limited"]["output_path"])
    assert jobs["full"]["output_size"] == pytest.approx(jobs["limited"]["output_size"], abs=64), "the two files differ by their label only"
    assert not jobs["full"]["detail"].get("sampling_fallback")
