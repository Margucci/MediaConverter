"""Where a file's header and its pictures state a different colour matrix or range, the encode keeps the pictures' labels.

What is tested: a file can carry its colour labels twice, once in the container's header and once in the
video stream itself, and the two can disagree. The encode asked for the header's labels. The decoded
pictures carry the stream's, so ffmpeg converted the picture data from one to the other: a change to
every picture that nobody asked for, and a converting filter that cannot be put between frames kept on
the GPU. Now the encode asks for the pictures' own matrix and range in that one case, so nothing is
converted and the output is labelled as its pictures are.

The rule is narrow, and these tests hold it narrow: a file whose labels agree, or where only one side
states any, gets exactly the encode arguments it got before; primaries and transfer are never changed; a
file whose first pictures cannot be read is left alone. The whole conversions compare the output's
picture data with the source's, number for number, and one of them switches the rule off to show that the
comparison would notice a conversion. The last test holds the warning of the GPU fallback, which now
names the line that says why. Every name is made up; the clips are built with ffmpeg alone. What each
test checks is stated in its first line.
"""
import array
import subprocess

import pytest

from tests.standins import COLOUR_CLIPS, colour_labels, convert
from vc import config, hardware, pipeline
from vc import probe as probing
from vc.encoders import Candidate, video_args
from vc.probe import probe, use_picture_colours
from vc.tools import FFMPEG, FFPROBE

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
WIDTH, HEIGHT = 320, 240
LUMA = WIDTH * HEIGHT
PICTURE = LUMA * 3 // 2
ENCODER_LOSS = 16     # mean change of the brightness numbers (of 1,023) that the encoder alone makes: about 9 measured
CONVERTED = 25        # a conversion of matrix or range moves them by 30 and more


@pytest.fixture()
def place(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    return media, tmp_path


def stated(path, where):
    """The four colour labels of the header ("stream") or of the first decoded picture ("frame")."""
    names = ("color_range", "color_space", "color_transfer", "color_primaries")
    said = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", *(["-read_intervals", "%+#40"] if where == "frame" else []),
                           "-show_entries", f"{where}=" + ",".join(names), "-of", "default=nw=1", str(path)], capture_output=True, text=True).stdout
    found = {}
    for line in said.split():
        name, _, value = line.partition("=")
        found.setdefault(name, value)
    return [found.get(name, "") for name in names]


def numbers(path, pictures, fmt):
    """The decoder's own numbers for the first pictures: the format is the decoder's, so nothing is converted on the way."""
    out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-frames:v", str(pictures), "-f", "rawvideo", "-pix_fmt", fmt, "-"], capture_output=True).stdout
    values = array.array("H" if fmt.endswith("le") else "B")
    values.frombytes(out)
    return values


def brightness_change(source, output, full_range=False):
    """Mean distance between the 8-bit source's brightness numbers (times four) and the 10-bit output's, over three pictures a second apart."""
    was = numbers(source, 61, "yuvj420p" if full_range else "yuv420p")
    now = numbers(output, 61, "yuv420p10le")
    assert len(was) == len(now) == 61 * PICTURE, "both files give the same pictures"
    at = [n * PICTURE for n in (0, 30, 60)]
    return sum(abs(now[i] - 4 * was[i]) for start in at for i in range(start, start + LUMA)) / (LUMA * len(at))


def arguments(info):
    """The whole encode command's video part as one list: what goes before the input, the filters, the encoder's options."""
    made = video_args(Candidate("libx265", "medium"), 22, info)
    return [*made.pre_input, "|", *made.filters, "|", *made.codec]


def test_the_clips_state_what_their_names_say(place):
    """What it tests: the stand-ins themselves: header and first picture state the labels each clip is named for."""
    media, _ = place
    said = {kind: (stated(colour_labels(media / f"{kind}.mp4", kind, seconds=2), "stream"), stated(media / f"{kind}.mp4", "frame")) for kind in COLOUR_CLIPS}
    assert said["agree"][0][:2] == said["agree"][1][:2] == ["tv", "bt709"]
    assert (said["matrix"][0][1], said["matrix"][1][1]) == ("bt709", "smpte170m")
    assert (said["range"][0][0], said["range"][1][0]) == ("tv", "pc")
    assert said["header_only"][0][:2] == ["tv", "bt709"]
    assert said["picture_only"][1][:2] == ["tv", "bt709"]


def test_only_a_file_whose_two_labels_differ_is_changed(place):
    """What it tests: labels that agree, or that only one side states, leave the file's facts and its encode arguments exactly as they were."""
    media, _ = place
    for kind in ("agree", "header_only", "picture_only"):
        info = probe(colour_labels(media / f"{kind}.mp4", kind, seconds=2))
        facts, before = (info.color_range, info.color_space, info.color_transfer, info.color_primaries), arguments(info)
        assert use_picture_colours(info) == {}, kind
        assert (info.color_range, info.color_space, info.color_transfer, info.color_primaries) == facts, kind
        assert arguments(info) == before, f"{kind}: the encode command is the one it was"


def test_the_pictures_matrix_or_range_is_taken_and_nothing_else(place):
    """What it tests: a differing matrix changes the matrix alone, a differing range the range alone; primaries and transfer stay; the encode asks for the pictures' value."""
    media, _ = place
    for kind, name, flag, header, pictures in (("matrix", "color_space", "-colorspace", "bt709", "smpte170m"), ("range", "color_range", "-color_range", "tv", "pc")):
        info = probe(colour_labels(media / f"{kind}.mp4", kind, seconds=2))
        before = arguments(info)
        assert before[before.index(flag) + 1] == header, "the header's value was asked for"
        others = {n: getattr(info, n) for n in ("color_range", "color_space", "color_transfer", "color_primaries") if n != name}
        assert use_picture_colours(info) == {name: (header, pictures)}
        assert getattr(info, name) == pictures
        assert {n: getattr(info, n) for n in others} == others, "the other three labels are not touched"
        after = arguments(info)
        assert after[after.index(flag) + 1] == pictures
        # Since 0.21.0 an 8-bit source whose pictures use the full range also gets the one step to 10 bits
        # that is the same on every path (encoders.ten_bit). For the "range" clip that step is the
        # consequence of the label taken from the pictures, so it is set aside here and held by name.
        step = [a for a in after if a.startswith(("format=", "setparams=range="))]
        assert step == (["format=yuv420p", "setparams=range=tv", "format=yuv420p10le", "setparams=range=pc"] if kind == "range" else [a for a in before if a.startswith(("format=", "setparams=range="))])
        if kind == "range":
            after = [a for a in after if a not in step]
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        assert len(before) == len(after) and changed == [before.index(flag) + 1], "one value of the command changed, and nothing else"


def test_a_file_whose_pictures_cannot_be_read_is_left_alone(place, monkeypatch):
    """What it tests: no picture, an answer that is not a listing, or a tool that fails: the header's labels stay."""
    media, _ = place
    info = probe(colour_labels(media / "matrix.mp4", "matrix", seconds=2))

    class Said:
        def __init__(self, stdout):
            self.stdout = stdout

    def fails(*a, **k):
        raise OSError("no tool")

    for answer in (lambda *a, **k: Said('{"frames": []}'), lambda *a, **k: Said("not a listing"), lambda *a, **k: Said('{"frames": [{}]}'),
                   lambda *a, **k: Said('{"frames": [{"color_space": "unknown", "color_range": "unknown"}]}'), fails):
        monkeypatch.setattr(probing, "run", answer)
        assert use_picture_colours(info) == {}
        assert (info.color_range, info.color_space) == ("tv", "bt709")


@real
@pytest.mark.parametrize("kind,name,header,pictures", [("matrix", "color_space", "bt709", "smpte170m"), ("range", "color_range", "tv", "pc")])
def test_a_conversion_keeps_the_pictures_numbers_and_labels(place, kind, name, header, pictures):
    """What it tests: the whole conversion is verified; the output states the pictures' labels; its brightness numbers are the source's within the encoder's own loss; the details name the change."""
    media, tmp = place
    film = colour_labels(media / "Night Train.mp4", kind)
    job = convert(film, tmp / "out", min_savings_pct=0)
    assert job["status"] == "done", job["message"]
    assert job["detail"]["colour_labels"] == {name: {"header": header, "pictures": pictures}}
    made = job["output_path"]
    source, output = stated(film, "frame"), stated(made, "stream")
    assert output == source, "the output is labelled as the source's pictures are: range, matrix, transfer, primaries"
    assert stated(made, "frame") == source, "and its own pictures say the same"
    change = brightness_change(film, made, full_range=kind == "range")
    assert change < ENCODER_LOSS, f"the picture data was not converted (mean change {change:.1f} of 1,023)"


@real
def test_the_comparison_would_notice_a_conversion(place, monkeypatch):
    """What it tests: with the rule switched off, the same clip comes out with its picture data converted, and the comparison above sees it."""
    media, tmp = place
    film = colour_labels(media / "Night Train.mp4", "matrix")
    monkeypatch.setattr(pipeline, "use_picture_colours", lambda info: {})
    job = convert(film, tmp / "out", min_savings_pct=0)
    assert job["status"] == "done", job["message"]
    assert "colour_labels" not in job["detail"]
    change = brightness_change(film, job["output_path"])
    assert change > CONVERTED, f"asking for the header's matrix converts the pictures (mean change {change:.1f} of 1,023)"


@real
def test_a_file_whose_labels_agree_converts_as_before(place):
    """What it tests: a whole conversion of a clip whose labels agree records no change and keeps labels and picture data."""
    media, tmp = place
    film = colour_labels(media / "Night Train.mp4", "agree")
    job = convert(film, tmp / "out", min_savings_pct=0)
    assert job["status"] == "done", job["message"]
    assert "colour_labels" not in job["detail"]
    assert stated(job["output_path"], "stream") == stated(film, "stream") == stated(film, "frame")
    assert brightness_change(film, job["output_path"]) < ENCODER_LOSS


def test_the_fallback_warning_names_the_line_that_says_why():
    """What it tests: the reason given for the GPU fallback is the line before ffmpeg's closing lines, without the file's path; with no output, the error's own text."""
    said = "\n".join(["[hevc_nvenc @ 0x55] some notice",
                      "[graph 0 input from stream 0:0 @ 0x77] Changing video frame properties on the fly is not supported by all filters",
                      "Impossible to convert between the formats supported by the filter 'Parsed_null_0' and the filter 'auto_scale_0'",
                      "Error while filtering: Function not implemented",
                      "Task finished with error code: -38 (Function not implemented)",
                      "Nothing was written into output file, because at least one of its streams received no packets.",
                      "Conversion failed!"])
    why = pipeline.named_reason(said, "ffmpeg exited with code 218")
    assert "Impossible to convert between the formats" in why
    assert "Nothing was written" not in why and "Conversion failed" not in why
    assert "[graph" not in why, "the tool's own prefix in brackets is left out"
    assert pipeline.named_reason("Error opening input file /media/Clips/Night Train.mp4.\nConversion failed!", "x",
                                 ("/media/Clips/Night Train.mp4",)) == "Error opening input file the file."
    assert pipeline.named_reason("Conversion failed!", "x") == "Conversion failed!", "closing lines alone are still better than nothing"
    assert pipeline.named_reason("", "ffmpeg exited with code 218") == "ffmpeg exited with code 218"
    assert pipeline.named_reason(None, "ffmpeg exited with code 218") == "ffmpeg exited with code 218"
