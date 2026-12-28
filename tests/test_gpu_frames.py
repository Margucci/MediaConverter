"""Keeping the full encode's frames on the GPU: when it is used, and the way back when it fails.

This machine has no GPU, so the commands are checked as text and the ffmpeg calls are replaced.
What the hardware does with them is decided by the start-up test on the server itself, which
these tests drive with made-up answers. What each test checks is stated in its first line.
"""
import pytest

from vc import hardware, pipeline, quality
from vc.encoders import GPU_DECODE, GPU_FRAME_FILTER, GPU_FRAMES, Candidate, video_args
from vc.pipeline import Pipeline
from vc.probe import MediaInfo
from vc.tools import ToolError


def source(**facts) -> MediaInfo:
    return MediaInfo(**{**dict(path="/media/s.mkv", size=10**9, duration=1440.0, container="matroska", width=1920, height=1080, fps=24.0,
                               codec="hevc", v_index=0), **facts})


def test_the_encoder_is_fed_from_the_gpu_only_when_both_switches_are_on():
    """What it tests: with proven GPU frames the frames never leave the GPU; otherwise the command is today's, unchanged."""
    cand = Candidate("hevc_nvenc", "x")
    on = video_args(cand, 24, source(gpu_decode=True, gpu_frames=True))
    assert on.pre_input == GPU_FRAMES and on.filters == [GPU_FRAME_FILTER]
    assert "-pix_fmt" not in on.codec, "the encoder takes the GPU's frames as they are; a pixel format would pull them back to memory"
    today = video_args(cand, 24, source(gpu_decode=True))
    assert today.pre_input == GPU_DECODE and today.filters == [] and today.codec[today.codec.index("-pix_fmt") + 1] == "p010le"
    assert video_args(cand, 24, source(gpu_frames=True)).pre_input == [], "GPU decoding switched off wins"
    assert [x for x in on.codec if x != "-pix_fmt"] == [x for x in today.codec if x not in ("-pix_fmt", "p010le")], "every encoder option is the same"
    cpu = video_args(Candidate("libx265", "x"), 24, source(gpu_decode=True, gpu_frames=True))
    assert cpu.pre_input == [] and cpu.filters == [], "a CPU encoder is never fed from the GPU"


def test_sample_trials_never_keep_their_frames_on_the_gpu(monkeypatch, tmp_path):
    """What it tests: trials are encoded the proven way whatever the file's switch says, so the search tunes for the pictures the encode gets."""
    calls = []
    monkeypatch.setattr(quality, "run_ffmpeg", lambda cmd, **kw: calls.append(cmd) or {"frames": 1})
    monkeypatch.setattr(quality.os.path, "getsize", lambda path: 1)
    quality.encode_video_only("sample.mkv", str(tmp_path / "t.mkv"), Candidate("hevc_nvenc", "x"), 24, source(gpu_decode=True, gpu_frames=True), start=1.5)
    assert "-hwaccel_output_format" not in calls[0] and GPU_FRAME_FILTER not in " ".join(calls[0])


def self_test(monkeypatch, answer):
    """Run the start-up test with every ffmpeg call answered by `answer(cmd)` (a hash, or an exception to raise)."""
    monkeypatch.setattr(hardware, "_decode", None)
    monkeypatch.setattr(hardware, "detect", lambda force=False: {"hevc_nvenc": {"available": True}})
    monkeypatch.setattr(hardware, "FFMPEG", "/enc/ffmpeg")
    monkeypatch.setattr(hardware, "FFMPEG_VMAF", "/vmaf/ffmpeg")
    calls = []

    class Done:
        def __init__(self, text):
            self.stdout = text

    def fake_run(cmd, timeout=0):
        calls.append(cmd)
        said = answer(cmd)
        if isinstance(said, Exception):
            raise said
        return Done(said)

    monkeypatch.setattr(hardware, "run", fake_run)
    return hardware.gpu_decode(), calls


def test_the_start_up_test_passes_everything_when_every_picture_matches(monkeypatch):
    """What it tests: identical hashes switch on GPU selection and GPU frames for both bit depths, and an encode that way is tried for each."""
    tested, calls = self_test(monkeypatch, lambda cmd: "MD5=same")
    assert tested["available"] and tested["measure"] and tested["select"] and tested["frames"] == {8: True, 10: True}
    kept = [c for c in calls if GPU_FRAME_FILTER in " ".join(c) and "hevc_nvenc" in c]
    assert len(kept) == 2 and all(c[c.index("-i") - 1] == "cuda" for c in kept), "a real encode from GPU frames, 8-bit and 10-bit clip"
    select = [c for c in calls if c[0] == "/vmaf/ffmpeg" and "select=" in " ".join(c)]
    assert len(select) == 4, "each clip selected on the GPU and after decoding"
    assert any("hwdownload,format=nv12" in " ".join(c) for c in select) and any("hwdownload,format=p010le" in " ".join(c) for c in select)


def test_eight_bit_frames_that_arrive_with_other_values_stay_on_the_proven_path(monkeypatch):
    """What it tests: if the GPU's own 8 to 10 bit conversion gives other values, 8-bit sources go through memory and 10-bit ones still stay on the GPU."""
    def answer(cmd):
        text = " ".join(cmd)
        return "MD5=other" if GPU_FRAME_FILTER + ",hwdownload" in text and "h264.mkv" in text else "MD5=same"
    tested, calls = self_test(monkeypatch, answer)
    assert tested["frames"] == {8: False, 10: True} and tested["available"] and tested["select"]
    assert "8-bit sources" in tested["detail"] and "go through memory" in tested["detail"]


def test_a_card_that_cannot_run_the_gpu_filters_loses_only_those(monkeypatch):
    """What it tests: a failing GPU filter leaves plain GPU decoding in use and says what failed."""
    def answer(cmd):
        if "-hwaccel_output_format" in cmd:
            return ToolError("ffmpeg exited with code 1", "No such filter: 'scale_cuda'")
        return "MD5=same"
    tested, calls = self_test(monkeypatch, answer)
    assert tested["available"] and tested["measure"] and not tested["select"] and tested["frames"] == {8: False, 10: False}
    assert "No such filter" in tested["detail"]


def test_selection_that_differs_is_not_used(monkeypatch):
    """What it tests: frames selected on the GPU must be the same pictures as those selected after decoding."""
    def answer(cmd):
        text = " ".join(cmd)
        return "MD5=other" if "select=" in text and "hwdownload" in text else "MD5=same"
    tested, calls = self_test(monkeypatch, answer)
    assert not tested["select"] and tested["measure"] and "selected after decoding" in tested["detail"]


@pytest.fixture()
def encode(monkeypatch, tmp_path):
    """A pipeline at the full encode step with ffmpeg replaced: `fails(cmd)` says which commands fail."""
    def make(fails, **facts):
        p = Pipeline.__new__(Pipeline)
        p.workdir, p.temp_out, p.test, p.cancel = str(tmp_path), str(tmp_path / "out.mkv"), False, None
        there = tmp_path / "s.mkv"   # a job always names its source, and here the source is still there when ffmpeg fails
        there.write_bytes(b"x")
        p.job, p.detail, p._extra_stats, p._audio_stats = {"id": 7, "path": str(there)}, {"decode": {"encode_frames": "kept on the GPU"}}, False, {}
        p._stage_progress = lambda *a: None
        p._decoded_frames = 0   # as a new pipeline has it: no full encode has run yet
        p._source_read = lambda errors, hardware_decode: p.detail.update(hardware_decode=hardware_decode)
        calls = []

        def fake(cmd, **kwargs):
            calls.append(cmd)
            if fails(cmd):
                raise ToolError("ffmpeg exited with code 1", "line one\nImpossible to convert between the formats supported by the filter")
            return {"frames": 34560, "stalls": 0}

        monkeypatch.setattr(pipeline, "run_ffmpeg", fake)
        info = source(gpu_decode=True, gpu_frames=True, **facts)
        return p, info, calls
    return make


def test_the_full_encode_keeps_its_frames_on_the_gpu_when_that_works(encode):
    """What it tests: one run, from GPU frames through the GPU filter, and the frame count is taken from it."""
    p, info, calls = encode(lambda cmd: False)
    p._encode_full(info, Candidate("hevc_nvenc", "x"), 24, [])
    assert len(calls) == 1 and calls[0][:4] == GPU_FRAMES and calls[0][calls[0].index("-vf") + 1] == GPU_FRAME_FILTER
    assert p._decoded_frames == 34560 and p.detail["decode"]["encode_frames"] == "kept on the GPU" and p.detail["hardware_decode"] is True


def test_a_file_that_fails_on_the_gpu_is_encoded_again_the_proven_way(encode):
    """What it tests: the fallback per file: the second run passes frames through memory, and the job's record says why."""
    p, info, calls = encode(lambda cmd: "-hwaccel_output_format" in cmd)
    p._encode_full(info, Candidate("hevc_nvenc", "x"), 24, [])
    assert len(calls) == 2 and calls[1][:2] == GPU_DECODE and "-hwaccel_output_format" not in calls[1] and "-vf" not in calls[1]
    assert calls[1][calls[1].index("-pix_fmt") + 1] == "p010le"
    assert info.gpu_frames is False, "a retry of this file after a failed quality check does not try the GPU frames again"
    assert p.detail["decode"]["encode_frames"].startswith("through memory, after the encode on the GPU's own frames failed: Impossible to convert")
    assert p._decoded_frames == 34560


def test_a_failure_that_is_not_about_the_gpu_frames_still_fails(encode):
    """What it tests: when the proven path fails too, the job fails with that error; nothing is tried a third time."""
    p, info, calls = encode(lambda cmd: True)
    with pytest.raises(ToolError):
        p._encode_full(info, Candidate("hevc_nvenc", "x"), 24, [])
    assert len(calls) == 2
