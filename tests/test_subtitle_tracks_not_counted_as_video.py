"""Subtitle tracks are no longer counted as video when the video bitrate is worked out from the file's size.

What is tested: a file that states no video bitrate has it worked out as "everything that is not known audio".
Picture subtitle tracks state no size either, so a film with dozens of them had its video read about a fifth
larger than it was, and size and saving predictions were off by that much. Subtitle tracks are now measured from windows
of the file (or taken from their BPS tag) and taken off the figure.
"""
import subprocess

import pytest

from vc import audio
from vc.probe import probe
from vc.tools import FFMPEG, FFPROBE


def with_heavy_subtitles(path, tracks=5):
    """120 s of small video with AAC sound and `tracks` subtitle tracks that together weigh more than the video."""
    lines = []
    for n in range(480):   # four long lines a second... one every quarter second, each about 2 kB
        start = n * 0.25
        stamp = lambda t: f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"
        lines.append(f"Dialogue: 0,{stamp(start)},{stamp(start + 0.24)},Default,,0,0,0,,{'harbour lights ' * 130}{n}")
    script = path.parent / "lines.ass"
    script.write_text("[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: Default,Arial,20\n\n"
                      "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n" + "\n".join(lines) + "\n")
    cmd = [FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=120", "-f", "lavfi", "-i", "sine=d=120"]
    for _ in range(tracks):
        cmd += ["-i", str(script)]
    cmd += ["-map", "0:v", "-map", "1:a", *[x for n in range(tracks) for x in ("-map", f"{n + 2}:0")],
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-c:a", "aac", "-c:s", "ass", str(path)]
    subprocess.run(cmd, check=True)


def stream_bits(path, stream, seconds=120):
    out = subprocess.run([FFPROBE, "-v", "error", "-select_streams", stream, "-show_entries", "packet=size", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return sum(int(x) for x in out.replace(",", " ").split()) * 8 / seconds


def test_subtitles_are_taken_off_the_video_figure(tmp_path):
    """What it tests: before measuring, the video figure holds the subtitles (the fault); after, it is within 15% of the video's real bitrate."""
    film = tmp_path / "Harbour Lights.mkv"
    with_heavy_subtitles(film)
    info = probe(str(film))
    true_video = stream_bits(film, "v:0")
    subs = sum(stream_bits(film, f"s:{n}") for n in range(5))
    assert info.video_bitrate_derived and len(info.subtitles_unsized) == 5 and subs > 0.5 * true_video, (subs, true_video)
    assert info.video_bitrate > true_video + 0.8 * subs, "the stand-in must show the fault"
    audio.measure_missing_bitrates(info)
    assert info.subtitle_bitrate == pytest.approx(subs, rel=0.15) and info.subtitles_unsized == []
    assert info.video_bitrate == pytest.approx(true_video, rel=0.15)


def test_a_stated_video_bitrate_is_left_alone(tmp_path):
    """What it tests: when the file states its video bitrate, nothing is measured for subtitles and the figure does not move."""
    film = tmp_path / "Night Train.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=20", "-f", "lavfi", "-i", "sine=d=20",
                    "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(film)], check=True)
    info = probe(str(film))
    assert not info.video_bitrate_derived
    stated = info.video_bitrate
    audio.measure_missing_bitrates(info)
    assert info.video_bitrate == stated and info.subtitle_bitrate == 0
