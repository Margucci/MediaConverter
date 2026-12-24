"""Scoring every 6th or 12th frame: which frames are kept, and that their scores are the real ones.

The first tests are about the selection itself. Then one real run with libvmaf on the CPU: the
frames scored at every 6th and 12th frame must get exactly the scores an every-frame run gives
them. The last tests cover selecting on the GPU, with the ffmpeg call replaced because this
machine has no GPU: the command that would run, and the fallback when it fails. What each test
checks is stated in its first line.
"""
import subprocess
from collections import Counter

import pytest

from vc import quality
from vc.encoders import GPU_DECODE, GPU_FRAMES
from vc.probe import MediaInfo, probe
from vc.tools import FFMPEG, Cancelled, Stalled, ToolError


def kept(total: int, spacing: int) -> list[int]:
    return [n for n in range(total) if quality._in_group(n, spacing)]


@pytest.mark.parametrize("spacing", [6, 12])
def test_every_scored_frame_keeps_the_frame_before_and_the_frame_after_it(spacing):
    """What it tests: the kept frames come in threes, the scored one is the middle of three neighbours, and it is every third kept frame."""
    frames = kept(97 * 40, spacing)
    scored = quality.scored_frames(97 * 40, spacing)
    assert scored == frames[::3], "libvmaf scores every 3rd frame it is given: those must be the middle frames"
    have = set(frames)
    for n in scored[1:-1]:
        assert n - 1 in have and n + 1 in have, n
    assert len(frames) == 3 * len(scored)


@pytest.mark.parametrize("spacing", [6, 12])
def test_the_scored_frames_move_along_so_no_frame_pattern_is_favoured(spacing):
    """What it tests: over many periods the scored frames fall equally on every position of a 4, 6, 8 or 12 frame encoder pattern."""
    scored = quality.scored_frames(97 * spacing * 24, spacing)
    for pattern in (4, 6, 8, 12):
        seen = Counter(n % pattern for n in scored)
        assert len(seen) == pattern and max(seen.values()) - min(seen.values()) <= len(scored) * 0.01, (pattern, seen)
    gaps = Counter(b - a for a, b in zip(scored, scored[1:]))
    assert set(gaps) == {spacing, spacing + 1}, "one step in each period is one frame longer: that is the shift"


def test_the_filter_expression_says_what_the_python_copy_says(tmp_path):
    """What it tests: ffmpeg's select with the expression keeps exactly the frames the Python copy of the rule keeps (300 real frames)."""
    for spacing in (6, 12):
        out = subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x36:rate=25:duration=12",
                              "-vf", f"select='{quality.group_select(spacing)}',showinfo", "-f", "null", "-"],
                             capture_output=True, text=True, check=False)
        assert out.returncode == 0, out.stderr[-300:]
    shown = subprocess.run([FFMPEG, "-v", "info", "-f", "lavfi", "-i", "testsrc2=size=64x36:rate=25:duration=12", "-vf",
                            f"select='{quality.group_select(12)}',showinfo", "-f", "null", "-"], capture_output=True, text=True).stderr
    times = [round(float(line.split("pts_time:")[1].split()[0]) * 25) for line in shown.splitlines() if "pts_time:" in line]
    assert times == kept(300, 12)


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """13 seconds of moving, noisy test picture and a lossy 10-bit encode of it."""
    folder = tmp_path_factory.mktemp("grouped")
    ref, dis = str(folder / "ref.mkv"), str(folder / "dis.mkv")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=13", "-vf", "noise=alls=12:allf=t",
                    "-c:v", "libx264", "-preset", "ultrafast", "-qp", "12", ref], check=True)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", ref, "-c:v", "libx265", "-preset", "ultrafast", "-crf", "34",
                    "-x265-params", "log-level=error", "-pix_fmt", "yuv420p10le", dis], check=True)
    return ref, dis, str(folder)


def test_frames_scored_at_a_wide_spacing_get_the_scores_of_an_every_frame_run(clip):
    """What it tests: real libvmaf. Every 6th and every 12th frame score the frames the rule names, each with exactly its every-frame score."""
    ref, dis, folder = clip
    info = probe(ref)
    every = quality.vmaf_frames(dis, ref, info, folder)
    assert len(every) == 312 and max(every) - min(every) > 1, "the clip must not be flat, or equal scores would prove nothing"
    for spacing in (6, 12):
        note: dict = {}
        got = quality.vmaf_frames(dis, ref, info, folder, subsample=spacing, note=note)
        want = quality.as_spaced(every, spacing)
        assert len(got) == len(want) == quality.scored_count(312, spacing)
        assert max(abs(a - b) for a, b in zip(got, want)) < 1e-6, spacing
        assert note == {"selected": "after decoding"}, "no GPU here, so the frames are selected after decoding"


def stand_in(monkeypatch, tmp_path, fail=None):
    """Replace the ffmpeg call: note each command, write the score file a run would write, and fail where asked."""
    calls = []

    def fake(cmd, **kwargs):
        calls.append(cmd)
        if fail is not None and "-hwaccel_output_format" in cmd:
            raise fail
        log = cmd[cmd.index("-lavfi") + 1].split("log_path=")[1].split(":n_threads")[0]
        with open(log, "w") as fh:
            fh.write('{"frames": [{"metrics": {"vmaf": 95.0}}, {"metrics": {"vmaf": 94.0}}]}')
        return {"frames": 2, "stalls": 0}

    monkeypatch.setattr(quality, "run_ffmpeg", fake)
    return calls


def source(**facts) -> MediaInfo:
    return MediaInfo(**{**dict(path="s.mkv", size=1, duration=7200.0, container="matroska", width=1920, height=1080, fps=24.0,
                               gpu_measure=True, gpu_select=True, bit_depth=8), **facts})


def test_on_the_gpu_frames_are_dropped_before_they_are_copied_to_memory(monkeypatch, tmp_path):
    """What it tests: the command for a proven GPU: frames stay on the GPU, select comes before hwdownload, each side downloads in its own depth."""
    calls = stand_in(monkeypatch, tmp_path)
    note: dict = {}
    assert quality.vmaf_frames("out.mkv", "s.mkv", source(), str(tmp_path), subsample=12, note=note) == [95.0, 94.0]
    cmd = calls[0]
    assert cmd[:4] == GPU_FRAMES and cmd.count("-hwaccel_output_format") == 2, "both inputs"
    graph = cmd[cmd.index("-lavfi") + 1]
    d, r = graph.split(";")[0], graph.split(";")[1]
    assert d.index("select=") < d.index("hwdownload,format=p010le") and r.index("select=") < r.index("hwdownload,format=nv12")
    assert "n_subsample=3" in graph and note == {"selected": "on the GPU"}
    calls.clear()
    quality.vmaf_frames("out.mkv", "s.mkv", source(bit_depth=10), str(tmp_path), subsample=6)
    assert "hwdownload,format=p010le" in calls[0][calls[0].index("-lavfi") + 1].split(";")[1], "a 10-bit source is downloaded as 10-bit"


def test_a_file_the_gpu_cannot_select_from_is_selected_after_decoding(monkeypatch, tmp_path):
    """What it tests: when the GPU run fails, the same pass runs once more the plain way, and the reason is kept."""
    calls = stand_in(monkeypatch, tmp_path, fail=ToolError("ffmpeg exited with code 234", "Impossible to convert between the formats"))
    note: dict = {}
    assert quality.vmaf_frames("out.mkv", "s.mkv", source(), str(tmp_path), subsample=12, note=note) == [95.0, 94.0]
    assert len(calls) == 2 and "-hwaccel_output_format" in calls[0] and "-hwaccel_output_format" not in calls[1]
    assert calls[1][:2] == GPU_DECODE and "hwdownload" not in calls[1][calls[1].index("-lavfi") + 1]
    assert note == {"selected": "after decoding", "fallback": "Impossible to convert between the formats"}


@pytest.mark.parametrize("stop", [Cancelled(), Stalled("ffmpeg made no progress", "")])
def test_a_cancel_or_a_stall_is_not_mistaken_for_a_file_the_gpu_cannot_handle(monkeypatch, tmp_path, stop):
    """What it tests: only a failure of the command falls back; a cancelled or stalled run ends as cancelled or stalled."""
    calls = stand_in(monkeypatch, tmp_path, fail=stop)
    with pytest.raises(type(stop)):
        quality.vmaf_frames("out.mkv", "s.mkv", source(), str(tmp_path), subsample=12)
    assert len(calls) == 1


def test_the_gpu_is_left_out_where_it_was_not_proven_or_does_not_apply(monkeypatch, tmp_path):
    """What it tests: no proven selection, or a spacing that needs every frame, uses today's commands unchanged."""
    calls = stand_in(monkeypatch, tmp_path)
    quality.vmaf_frames("out.mkv", "s.mkv", source(gpu_select=False), str(tmp_path), subsample=12)
    quality.vmaf_frames("out.mkv", "s.mkv", source(), str(tmp_path), subsample=3)
    quality.vmaf_frames("out.mkv", "s.mkv", source(), str(tmp_path), subsample=1)
    quality.vmaf_frames("out.mkv", "s.mkv", source(gpu_measure=False, gpu_select=False), str(tmp_path), subsample=6)
    assert not any("-hwaccel_output_format" in c for c in calls)
    assert [c[:2] == GPU_DECODE for c in calls] == [True, True, True, False]
    graphs = [c[c.index("-lavfi") + 1] for c in calls]
    assert "n_subsample=3" in graphs[1] and "mod(n\\,97)\\,96" in graphs[1], "every 3rd frame keeps the drift drop"
    assert "select" not in graphs[2] and "n_subsample=1" in graphs[2]
