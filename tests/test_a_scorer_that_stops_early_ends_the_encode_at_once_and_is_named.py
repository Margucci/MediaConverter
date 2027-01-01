"""When the scoring side of the one-process sample method stops early, the encode is ended at once and the scorer's own message is reported.

What is tested: in the one-process method an encode writes into a pipe that a second ffmpeg scores
(`tools.run_encode_into_score`). When the scorer ended with an error, nothing read the encoder's output
any more: the encoder stood still on a full pipe until a 30 second wait ran out, was then ended by the
app, and the failure was reported as the encoder's, "ffmpeg exited with code -9", with a line of its
progress report ("stream_0_0_q=20.0") for a reason. What the scorer had said was lost, so the note that
the sample method was given up named nothing. The owner agreed to show the real reason and to drop the wait.
  * a scorer that ends with an error at once: the run ends in seconds, is reported as the scoring's with
    its exit code, and its output holds the scorer's message and no progress line of the encoder;
  * a scorer that ends without an error before the encode is done: the same, with its own wording;
  * an encoder that fails by itself is still reported as the encoder's;
  * a run in which nothing goes wrong still returns its counts;
  * the note of the fallback carries the line that names the reason: libvmaf's first complaint when it
    made one, otherwise the last line that is not one ffmpeg closes every failed run with; no path of a sample.
Every clip is generated; nothing here names a real file. What each test checks is stated in its first line.
"""
import time
from types import SimpleNamespace

import pytest

from vc import hardware, quality, tools

real = pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")

# An encode that would write for minutes: far more than a pipe holds, so an encoder nobody reads from stands still.
LONG_ENCODE = ["-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=600", "-c:v", "libx264", "-preset", "ultrafast", "-qp", "10",
               "-f", "matroska", "pipe:1"]
SHORT_ENCODE = ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=2", "-c:v", "libx264", "-preset", "ultrafast", "-f", "matroska", "pipe:1"]


@real
def test_a_scorer_that_ends_with_an_error_is_reported_and_nothing_waits():
    """What it tests: the scorer compares the encode with a picture of another size and ends at once; the run ends within seconds instead of after the 30 second wait, names the scoring and its exit code, and carries libvmaf's message without a progress line."""
    score = ["-f", "matroska", "-i", "pipe:0", "-f", "lavfi", "-i", "testsrc2=size=1278x718:rate=30:duration=600",
             "-lavfi", "[0:v:0][1:v:0]libvmaf", "-f", "null", "-"]
    began = time.monotonic()
    with pytest.raises(tools.ToolError) as caught:
        tools.run_encode_into_score(LONG_ENCODE, score, 18_000)
    took = time.monotonic() - began
    assert took < 20, f"ended after {took:.0f} s: the encoder was left waiting"
    assert str(caught.value).startswith("ffmpeg (scoring) exited with code ") and "-9" not in str(caught.value)
    said = caught.value.stderr
    assert "stream_" not in said and "out_time" not in said
    why = quality.said_why(caught.value)
    assert why.startswith("libvmaf ERROR") and "(1278x718)" in why and "(1280x720)" in why and "must be the same size" in why, why


def test_a_scorer_that_ends_without_an_error_before_the_encode_is_done_is_named_too():
    """What it tests: the scorer takes one picture and ends content; the encoder is ended at once and the run says that the scoring ended first, not that the encoder failed."""
    score = ["-f", "matroska", "-i", "pipe:0", "-frames:v", "1", "-f", "null", "-"]
    began = time.monotonic()
    with pytest.raises(tools.ToolError) as caught:
        tools.run_encode_into_score(LONG_ENCODE, score, 18_000)
    assert time.monotonic() - began < 20
    assert str(caught.value) == "the scoring ended before the encode had finished"


def test_an_encoder_that_fails_by_itself_is_still_reported_as_the_encoder():
    """What it tests: an encode that cannot start ends with its own exit code and message, as before."""
    encode = ["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=30:duration=2", "-c:v", "libx264", "-preset", "no such preset", "-f", "matroska", "pipe:1"]
    with pytest.raises(tools.ToolError) as caught:
        tools.run_encode_into_score(encode, ["-f", "matroska", "-i", "pipe:0", "-f", "null", "-"], 60)
    assert str(caught.value).startswith("ffmpeg exited with code ") and "scoring" not in str(caught.value)
    assert "preset" in caught.value.stderr


def test_a_run_in_which_nothing_goes_wrong_returns_its_counts():
    """What it tests: sixty pictures are encoded and read by the scorer; the bytes that passed are counted and no progress line is kept as something the encoder said."""
    ran = tools.run_encode_into_score(SHORT_ENCODE, ["-f", "matroska", "-i", "pipe:0", "-f", "null", "-"], 60)
    assert ran["encoded"] == 60 and ran["scored"] == 60 and ran["bytes"] > 1000


CLOSING = ("[fc#0 @ 0x55d1] Error while filtering: Invalid argument\n[fc#0 @ 0x55d1] Task finished with error: Invalid argument\n"
           "[fc#0 @ 0x55d1] Terminating thread with error: Invalid argument\n[out#0/null @ 0x55d2] Nothing was written into output file, because at least one of its streams received no packets.")


def test_the_reason_is_libvmaf_s_first_complaint_or_the_last_telling_line():
    """What it tests: of a scorer's output the first line libvmaf itself wrote is the reason, whatever followed it; without one, the last line before ffmpeg's closing lines, with a sample's path taken out; nothing said gives nothing."""
    sizes = ("libvmaf ERROR when no scaling is set in the models, the reference (1279x719) and distorted (1280x720) pictures must be the same size\n"
             "[Parsed_libvmaf_5 @ 0x55d0] problem during vmaf_read_pictures.\nlibvmaf ERROR vmaf_predict_score_at_index(): no feature at index 0\n"
             "[Parsed_libvmaf_5 @ 0x55d0] problem getting pooled vmaf score.\n" + CLOSING)
    assert quality.said_why(tools.ToolError("x", sizes)) == ("libvmaf ERROR when no scaling is set in the models, the reference (1279x719) and "
                                                             "distorted (1280x720) pictures must be the same size")
    other = "[matroska,webm @ 0x55d3] Error opening input file /tmp/work/sample_00.mkv\n" + CLOSING
    assert quality.said_why(tools.ToolError("x", other), ("/tmp/work/sample_00.mkv",)) == "Error opening input file the file"
    assert quality.said_why(tools.ToolError("x")) == "" and quality.said_why(ValueError("x")) == ""


def test_the_note_of_the_fallback_names_the_reason_and_no_sample(monkeypatch):
    """What it tests: the one-process method fails with the scorer's output; the job goes on with the other method, and the note says the scoring's exit code and the line that names the reason, with the sample's path taken out."""
    output = "[Parsed_libvmaf_5 @ 0x55d0] Failed to configure output pad on /tmp/work/sample_00.mkv\n" + CLOSING

    def combined(*args, **kwargs):
        raise tools.ToolError("ffmpeg (scoring) exited with code 234", output)
    monkeypatch.setattr(quality, "_trial_combined", combined)
    monkeypatch.setattr(quality, "_trial_separate", lambda *args, **kwargs: ([95.0], 1000, {}))
    samples = [SimpleNamespace(path="/tmp/work/sample_00.mkv", frames=48, empty=False)]
    told = []
    state = {"method": "combined", "on_fallback": told.append}
    info = SimpleNamespace(path="/media/Night Train/Episode 01.webm")
    frames, size, _ = quality.run_trial(samples, SimpleNamespace(label="no B-frames"), 24, info, "/tmp/work", {"encode": 0.0, "score": 0.0}, state=state)
    assert (frames, size) == ([95.0], 1000) and state["method"] == "separate"
    assert state["fallback"] == "ffmpeg (scoring) exited with code 234 (Failed to configure output pad on the file)"
    assert told == [state["fallback"]]
