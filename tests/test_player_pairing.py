"""The side-by-side player pairs the two files frame for frame.

What is tested: every picture of the test files carries its own frame number as a row of
black and white blocks, in the original and in the file encoded from it. A stream started at
a position must begin on the picture that position names and show the same number in its
upper half (original) and lower half (optimized) for every picture that follows; the exact
stills of both files must show that number too. Checked for Matroska, MP4, a transport
stream (no index, starts at 1.4 s), 59.94 pictures a second and a variable frame rate, at the
start, in the middle and at the end. What each test checks is stated in its first line.
"""
import subprocess

import pytest

from vc import compare
from vc.tools import FFMPEG, FFPROBE

W, H, BITS = 320, 180, 16
BLOCK = W // BITS


def numbered(path, rate, seconds, first=0, more=()):
    """A clip whose picture number N (plus `first`) is drawn as 16 blocks, lowest bit on the left, with a tone as sound."""
    bars = f"geq=lum='if(mod(floor((N+{first})/pow(2,floor(X/{BLOCK}))),2),235,16)':cb=128:cr=128"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={rate}:d={seconds},{bars}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", "48",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", *more, str(path)], check=True)


def optimized(src, out):
    """Encoded the way the app encodes: every picture at its own time, HEVC in Matroska, sound copied."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "libx265", "-preset", "ultrafast",
                    "-x265-params", "log-level=error", "-crf", "24", "-fps_mode", "passthrough", "-enc_time_base", "demux", "-c:a", "copy", str(out)], check=True)


def numbers(data, width, height, rows):
    """The frame numbers drawn in each picture of raw 8-bit grey video, read on the given rows (fractions of the height)."""
    size, found = width * height, []
    assert len(data) % size == 0 and data, "whole pictures"
    for at in range(0, len(data), size):
        picture = data[at:at + size]
        found.append(tuple(sum(1 << k for k in range(BITS) if picture[int(height * row) * width + int((k + 0.5) * width / BITS)] > 128) for row in rows))
    return found


def grey(data, kind):
    # passthrough: every picture once. Left to itself ffmpeg fits them to one frame rate and drops or doubles some where the rate changes.
    return subprocess.run([FFMPEG, "-v", "error", "-f", kind, "-i", "pipe:0", "-map", "0:v:0", "-vf", "format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"],
                          input=data, capture_output=True, check=True).stdout


def played(a, b, at, audio=0):
    """Numbers (upper, lower) of every picture of a stream started at the snapped position `at`."""
    data = subprocess.run(compare.stream(a, b, at["t"], at["back"], audio), capture_output=True, check=True).stdout
    return numbers(grey(data, "mp4"), W, 2 * H, (0.25, 0.75))


def shown(f, at):
    """The number in the exact still of one file at the snapped position."""
    data = subprocess.run(compare.still(f, at["t"], at["back"]), capture_output=True, check=True).stdout
    assert data.startswith(b"\x89PNG")
    return numbers(grey(data, "image2pipe"), W, H, (0.5,))[0][0]


def times(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    found = sorted(float(x.strip(",")) for x in out.split() if x.strip(","))
    return [t - found[0] for t in found]


def joined(folder):
    """4 s at 23.976 pictures a second, then 4 s at 29.97, numbered through, joined without encoding again."""
    numbered(folder / "a.mkv", "24000/1001", 4)
    numbered(folder / "b.mkv", "30000/1001", 4, first=96)
    (folder / "parts.txt").write_text(f"file '{folder / 'a.mkv'}'\nfile '{folder / 'b.mkv'}'\n")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(folder / "parts.txt"), "-c", "copy", str(folder / "variable.mkv")], check=True)
    return folder / "variable.mkv"


KINDS = {
    "matroska": lambda d: numbered(d / "clip.mkv", 24, 8) or d / "clip.mkv",
    "mp4": lambda d: numbered(d / "clip.mp4", 25, 8) or d / "clip.mp4",
    "transport stream": lambda d: numbered(d / "clip.ts", 25, 8, more=("-f", "mpegts")) or d / "clip.ts",
    "59.94 a second": lambda d: numbered(d / "fast.mkv", "60000/1001", 5) or d / "fast.mkv",
    "variable frame rate": joined,
}


@pytest.fixture(scope="module", params=list(KINDS))
def files(request, tmp_path_factory):
    folder = tmp_path_factory.mktemp("pair")
    src = KINDS[request.param](folder)
    out = folder / "optimized.mkv"
    optimized(src, out)
    return compare.facts(str(src)), compare.facts(str(out)), times(src), request.param


def test_the_two_files_start_at_their_own_times(files):
    """What it tests: the facts read each file's first picture time; a transport stream's is not zero, the encoded file's is."""
    a, b, _, kind = files
    assert b["first"] == pytest.approx(0.0, abs=0.1)
    if kind == "transport stream":
        assert a["first"] > 1.0, "a transport stream written by ffmpeg starts at 1.4 s"


@pytest.mark.parametrize("where", ["start", "a third in", "between two pictures", "two thirds in", "end"])
def test_a_stream_starts_on_the_named_picture_and_every_pair_matches(files, where):
    """What it tests: the first picture is the one at or before the position, upper and lower half agree on every picture, none is skipped."""
    a, b, all_times, _ = files
    last = len(all_times) - 1
    want = {"start": 0, "a third in": last // 3, "between two pictures": last // 2, "two thirds in": 2 * last // 3, "end": last}[where]
    # a position on the picture itself, or (between two pictures) 40% of the way to the next one
    t = all_times[want] + (0.4 * (all_times[want + 1] - all_times[want]) if where == "between two pictures" else 0.0)
    at = compare.snap(a, t)
    assert at["t"] == pytest.approx(all_times[want], abs=0.0015)
    assert (at["previous"] is None) == (want == 0) and (at["next"] is None) == (want == last)
    if want:
        assert at["previous"] == pytest.approx(all_times[want - 1], abs=0.0015)
    pairs = played(a, b, at)
    assert pairs[0] == (want, want), (where, pairs[:3])
    assert all(up == low for up, low in pairs), [p for p in pairs if p[0] != p[1]][:5]
    assert [up for up, _ in pairs] == list(range(want, want + len(pairs))), "one picture after the other, none missing or doubled"
    assert len(pairs) >= min(last - want + 1, 24), "the stream runs on to the end of the file"


@pytest.mark.parametrize("where", [0.0, 0.31, 0.77, 1.0])
def test_the_exact_stills_show_the_picture_the_stream_starts_on(files, where):
    """What it tests: at one position the still of the original, the still of the optimized file and the stream's first picture carry one number."""
    a, b, all_times, _ = files
    want = round(where * (len(all_times) - 1))
    at = compare.snap(a, all_times[want])
    assert shown(a, at) == shown(b, at) == want == played(a, b, at)[0][0]


def test_sound_can_come_from_either_file_or_be_left_out(files):
    """What it tests: the stream holds one stereo AAC track for side 0 and for side 1, and none when sound is off; the pictures are the same."""
    a, b, all_times, _ = files
    at = compare.snap(a, all_times[len(all_times) // 2])
    for audio, tracks in ((0, 1), (1, 1), (None, 0)):
        data = subprocess.run(compare.stream(a, b, at["t"], at["back"], audio), capture_output=True, check=True).stdout
        found = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name,channels", "-of", "csv=p=0", "-f", "mp4", "pipe:0"],
                               input=data, capture_output=True).stdout.decode().split()
        assert found == ["aac,2"] * tracks, (audio, found)
        assert numbers(grey(data, "mp4"), W, 2 * H, (0.25, 0.75))[0] == (len(all_times) // 2,) * 2


def test_a_file_with_rounded_times_is_noticed(files, tmp_path):
    """What it tests: an output whose picture times were rounded to a grid (as before 0.10.0) spaces its pictures differently, and that is told; a faithful output is not."""
    a, b, all_times, kind = files
    middle = all_times[len(all_times) // 2]
    assert compare.gaps_differ(a, b, middle) is False
    if kind != "variable frame rate":
        return
    old = tmp_path / "rounded.mkv"   # the old way: no -enc_time_base, so times fall on the grid of the labelled rate
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", a["path"], "-map", "0:v:0", "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error",
                    "-fps_mode", "passthrough", str(old)], check=True)
    assert compare.gaps_differ(a, compare.facts(str(old)), all_times[-20]) is True
