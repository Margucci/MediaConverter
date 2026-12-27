"""The details window of 0.14.0 opens with the result; the technical parts are folded.

What is tested: a converted file's result records the quality target and floor its scores were held to, so the
four figures (size, VMAF mean against the target, 1% low against the floor, time) can say so after the settings
change (a real conversion of a stand-in clip); a file whose video was copied shows "copied" where the scores
would be and never asks a score of it; a kept, failed or cancelled file shows its reason where the figures would
be; the Source and the settings used follow; every other section is folded with a one-line summary; a failed
verification is open from the start; "Open all" is remembered in the browser; "Quality steps" has moved into the
folded quality search; History's list does not break on a result without scores.
"""
import os
import subprocess

import pytest

from vc import config, hardware
from tests.standins import FFMPEG, convert

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
SHOW = PAGE[PAGE.index("const showJob = guard(async (id) => {"):PAGE.index("// ---------- issues ----------")]


@pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
def test_a_result_records_the_target_and_the_floor_it_was_held_to(tmp_path, monkeypatch):
    media, cfg = tmp_path / "media" / "Clips", tmp_path / "cfg"
    media.mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(cfg))
    monkeypatch.setattr(config, "TEMP_DIR", str(cfg / "tmp"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [str(tmp_path / "media")])
    film = media / "Night Train.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24:duration=24", "-c:v", "libx264", "-preset", "veryfast",
                    "-b:v", "1500k", str(film)], check=True)
    job = convert(film, tmp_path / "out", vmaf_target=94.0, vmaf_floor=88.0)
    assert job["status"] == "done", job["message"]
    result = job["detail"]["result"]
    assert (result["target"], result["floor"]) == (94.0, 88.0)
    assert result["vmaf_mean"] >= 94.0 and result["vmaf_p1"] >= 88.0


def test_the_window_opens_with_four_figures():
    figures = SHOW[SHOW.index("if (res) {"):SHOW.index("} else if (finishedBadly) {")]
    for label in ('fig("Size"', 'fig("VMAF mean", res.vmaf_mean, target !== null ? `target ${target}` : null)',
                  'fig("VMAF 1% low", res.vmaf_p1, floor !== null ? `floor ${floor}` : null)', 'fig("Time"'):
        assert label in figures, label
    assert "`${res.saving_pct}% smaller" in figures
    assert "search ${mins(tm.search_seconds)}" in figures and "encode ${mins(tm.encode_seconds)}" in figures and "verify ${mins(tm.verify_seconds)}" in figures
    # A record from before 0.14.0 has no target on it: the figure then stands without one, it does not guess.
    assert "res.target !== undefined && res.target !== null ? res.target : null" in figures


def test_a_copied_video_shows_no_score_anywhere():
    figures = SHOW[SHOW.index("if (res) {"):SHOW.index("} else if (finishedBadly) {")]
    assert 'const copied = res.video === "copied";' in figures and 'copied ? fig("Video", "copied"' in figures
    quality = PAGE[PAGE.index("function qualityText(job) {"):PAGE.index("// Nothing but the sign-in")]
    assert quality.index('d.result.video === "copied") return "video copied"') < quality.index("d.result.vmaf_mean.toFixed(1)")
    assert 'typeof d.result.vmaf_mean === "number"' in quality
    assert "if (d.video_copy && d.video_copy.used)" in SHOW and 'fold("Video copy", "tried and set aside' in SHOW


def test_a_kept_or_failed_file_shows_its_reason_where_the_figures_would_be():
    assert 'const finishedBadly = ["failed", "skipped", "cancelled"].includes(job.status);' in SHOW
    reason = SHOW[SHOW.index("} else if (finishedBadly) {"):SHOW.index("// Health checks: the report is the result")]
    assert '{ failed: "Why it failed", skipped: "Why the original was kept", cancelled: "Cancelled" }' in reason and "job.message" in reason
    assert SHOW.index('id: "result-reason"') < SHOW.index('h("h3", {}, "Source")') < SHOW.index('h("h3", {}, "Settings used"), kv(')


def test_everything_else_is_folded_with_a_summary():
    tech = SHOW[SHOW.index("// Technical details: folded sections."):]
    titles = ["Verification", "Lowest-scoring moments", "Quality search", "Source and file health", "Audio and tracks",
              "Time, steps and machine load", "Output bitrate", "Encode attempts", "Encoder output"]
    places = [tech.index(f'fold("{t}"') for t in titles]
    assert places == sorted(places)
    assert "`${d.checks.length} of ${d.checks.length} checks passed`" in tech and "`failed: ${failed.map((c) => c.name).join(\", \")}`" in tech
    assert "failed.length > 0);" in tech, "a failed verification is open from the start"
    assert 'stepNote ? h("div", { class: "msg" }, `Quality steps: ${stepNote}`)' in tech and '["Quality steps"' not in SHOW
    assert 'h("h3", { style: "margin:0" }, "Technical details"), toggle)' in tech


def test_open_all_is_remembered_in_the_browser():
    tech = SHOW[SHOW.index("// Technical details: folded sections."):]
    assert 'localStorage.setItem("vc-details-open", open ? "1" : "0");' in tech
    assert 'open: open || localStorage.getItem("vc-details-open") === "1" ? "" : null' in tech
    assert 'allOpen() ? "Close all" : "Open all"' in tech
