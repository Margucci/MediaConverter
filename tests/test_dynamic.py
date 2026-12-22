"""Dolby Vision and HDR10+ carried across a real encode with the real tools.

Needs dovi_tool, hdr10plus_tool and MKVToolNix as well as ffmpeg with libx265 and libvmaf.
Where they are missing these tests skip; CI sets VC_REQUIRE_DYNAMIC_TOOLS so they cannot skip there.
"""
import json
import os
import subprocess
import threading
import warnings

import pytest

from vc import config, dynamic, hardware
from vc.probe import probe
from vc.tools import DOVI_TOOL, FFMPEG, HDR10PLUS_TOOL, MKVMERGE

MISSING = dynamic.missing_tools()
needs_tools = pytest.mark.skipif(bool(MISSING) or not hardware.has_libvmaf(), reason=f"needs libvmaf and {', '.join(MISSING) or 'the metadata tools'}")

FPS, SECONDS, SHOT = 24, 24, 48
FRAMES = FPS * SECONDS
HDR10 = ("log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:hdr10=1:repeat-headers=1:"
         "master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1):max-cll=1000,400")


def test_the_tools_are_installed_where_they_are_required():
    if os.environ.get("VC_REQUIRE_DYNAMIC_TOOLS") == "1":
        assert not MISSING and hardware.has_libvmaf()


def sh(*cmd):
    done = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    assert done.returncode in (0, 1) if cmd[0] == MKVMERGE else done.returncode == 0, f"{cmd[0]} failed:\n{done.stdout}\n{done.stderr}"
    return done.stdout


def dolby_vision_rpu(folder, name="rpu", max_cll=1000):
    """A profile 8.1 RPU with a new shot, and different brightness figures, every two seconds."""
    level6 = {"max_display_mastering_luminance": 1000, "min_display_mastering_luminance": 1,
              "max_content_light_level": max_cll, "max_frame_average_light_level": 400}
    shots = [{"start": start, "duration": SHOT,
              "metadata_blocks": [{"Level1": {"min_pq": 0, "max_pq": 2000 + 100 * i, "avg_pq": 800 + 50 * i}}]}
             for i, start in enumerate(range(0, FRAMES, SHOT))]
    out = folder / f"{name}.bin"
    for attempt in ({"cm_version": "V40", "length": FRAMES, "level6": level6, "shots": shots},
                    {"cm_version": "V40", "length": FRAMES, "level6": level6}):
        spec = folder / f"{name}.json"
        spec.write_text(json.dumps(attempt))
        done = subprocess.run([DOVI_TOOL, "generate", "-j", str(spec), "-o", str(out)], capture_output=True, text=True)
        if done.returncode == 0 and out.exists():
            if "shots" not in attempt:
                warnings.warn("dovi_tool rejected the per-shot test metadata; every frame carries the same values")
            return out
        problem = done.stdout + done.stderr
    raise AssertionError(f"dovi_tool generate failed:\n{problem}")


def hdr10plus_json(folder):
    """HDR10+ metadata in the tool's own JSON layout, with new figures every two seconds."""
    scenes = []
    for frame in range(FRAMES):
        scene = frame // SHOT
        scenes.append({
            "BezierCurveData": {"Anchors": [102, 205, 307, 410, 512, 614, 717, 819, 922], "KneePointX": 0, "KneePointY": 0},
            "LuminanceParameters": {
                "AverageRGB": 1000 + 10 * scene,
                "LuminanceDistributions": {"DistributionIndex": [1, 5, 10, 25, 50, 75, 90, 95, 99],
                                           "DistributionValues": [17, 2420 + scene, 100, 1, 5, 40, 210 + scene, 421 + scene, 1009 + scene]},
                "MaxScl": [17830 + scene, 16895, 14252]},
            "NumberOfWindows": 1, "TargetedSystemDisplayMaximumLuminance": 400,
            "SceneFrameIndex": frame % SHOT, "SceneId": scene, "SequenceFrameIndex": frame})
    path = folder / "hdr10plus.json"
    path.write_text(json.dumps({
        "JSONInfo": {"HDR10plusProfile": "B", "Version": "1.0"}, "SceneInfo": scenes,
        "SceneInfoSummary": {"SceneFirstFrameIndex": list(range(0, FRAMES, SHOT)), "SceneFrameNumbers": [SHOT] * (FRAMES // SHOT)},
        "ToolInfo": {"Tool": "hdr10plus_tool", "Version": "1.7.2"}}))
    return path


def build(folder, name, dolby_vision, hdr10plus):
    """An HDR10 file with B-frames, a FLAC track and the requested dynamic metadata injected by the tools themselves."""
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / "base.hevc"
    sh(FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={FPS}:d={SECONDS}", "-pix_fmt", "yuv420p10le",
       "-c:v", "libx265", "-preset", "veryfast", "-b:v", "3M", "-x265-params", HDR10, "-f", "hevc", video)
    sh(FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=f=440:d={SECONDS}", "-c:a", "flac", folder / "a.flac")
    if hdr10plus:
        sh(HDR10PLUS_TOOL, "inject", "-i", video, "-j", hdr10plus_json(folder), "-o", folder / "h.hevc")
        video = folder / "h.hevc"
    if dolby_vision:
        sh(DOVI_TOOL, "inject-rpu", "-i", video, "--rpu-in", dolby_vision_rpu(folder), "-o", folder / "d.hevc")
        video = folder / "d.hevc"
    media = folder / "media" / "Show"
    media.mkdir(parents=True)
    src = media / name
    sh(MKVMERGE, "-q", "-o", src, "--default-duration", f"0:{FPS}fps", video, "--language", "0:jpn", folder / "a.flac")
    return src


@pytest.fixture(scope="module")
def both(tmp_path_factory):
    return build(tmp_path_factory.mktemp("both"), "Both.mkv", True, True)


@pytest.fixture(scope="module")
def plus_only(tmp_path_factory):
    return build(tmp_path_factory.mktemp("plus"), "Plus.mkv", False, True)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path / "cfg" / "tmp"))
    return tmp_path / "out"


def run_job(src, out, **settings):
    from vc.db import Database
    from vc.pipeline import Pipeline
    db = Database()
    # HDR conversion is switched off for users (hdr_sources "skip"); these tests keep the dormant code working.
    db.update_settings({"search_depth": "fast", "sample_seconds": 3, "hardware": "cpu", "output_dir": str(out),
                        "hdr_sources": "convert", **settings})
    job_id = db.add_job(str(src), root=str(src.parent.parent))
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    return db.get_job(job_id)


def rows(job):
    return {c["name"]: c for c in job["detail"].get("checks", [])}


def read_back(path, folder):
    """The metadata as the tools read it from a finished file, independently of the app's own check."""
    folder.mkdir(exist_ok=True)
    info = probe(str(path))
    rpu = scenes = None
    if info.hdr == "dv":
        sh(DOVI_TOOL, "extract-rpu", path, "-o", folder / "rpu.bin")
        rpu = (folder / "rpu.bin").read_bytes()
    if info.hdr10plus:
        sh(HDR10PLUS_TOOL, "extract", path, "-o", folder / "plus.json")
        scenes = json.loads((folder / "plus.json").read_text())["SceneInfo"]
    return info, rpu, scenes


@needs_tools
def test_sources_with_dynamic_metadata_are_left_alone_by_default(both, env):
    info = probe(str(both))
    assert (info.hdr, info.dv_profile, info.dv_compat, info.hdr10plus) == ("dv", 8, 1, True)
    job = run_job(both, env)
    assert job["status"] == "skipped" and "Dolby Vision and HDR10+" in job["message"] and not env.exists()


@needs_tools
def test_dolby_vision_and_hdr10plus_are_carried_and_proven_identical(both, env, tmp_path):
    job = run_job(both, env, dynamic_hdr="carry")
    assert job["status"] == "done", (job["message"], job["detail"].get("error_output"), job["detail"].get("checks"))
    checks = rows(job)
    assert all(c["ok"] for c in checks.values()), checks
    assert {"Dolby Vision signalling", "Dolby Vision metadata", "HDR10+ metadata", "HDR10 metadata", "frame count", "quality"} <= set(checks)
    assert job["detail"]["dynamic_hdr"] == {"kind": "Dolby Vision and HDR10+", "dolby_vision_frames": FRAMES, "hdr10plus_frames": FRAMES}
    assert 0 < job["output_size"] < job["source_size"]

    source, src_rpu, src_scenes = read_back(both, tmp_path / "src")
    output, out_rpu, out_scenes = read_back(job["output_path"], tmp_path / "out")
    assert (output.hdr, output.dv_profile, output.dv_compat, output.hdr10plus) == ("dv", 8, 1, True)
    assert out_rpu == src_rpu and len(src_rpu) > FRAMES
    assert out_scenes == src_scenes and len(src_scenes) == FRAMES
    assert len({json.dumps(s["LuminanceParameters"]) for s in src_scenes}) == FRAMES // SHOT, "the test metadata changes from shot to shot"
    assert len(output.audio) == 1 and output.audio[0].language == "jpn" and abs(output.duration - source.duration) < 0.1
    assert not [p for p in os.listdir(os.path.dirname(job["output_path"])) if p != os.path.basename(job["output_path"])], "no work files left behind"


@needs_tools
def test_hdr10plus_alone_is_carried(plus_only, env, tmp_path):
    job = run_job(plus_only, env, dynamic_hdr="carry")
    assert job["status"] == "done", (job["message"], job["detail"].get("error_output"), job["detail"].get("checks"))
    checks = rows(job)
    assert checks["HDR10+ metadata"]["ok"] and "Dolby Vision metadata" not in checks
    output, out_rpu, out_scenes = read_back(job["output_path"], tmp_path / "out")
    assert output.hdr == "hdr10plus" and out_rpu is None and out_scenes == read_back(plus_only, tmp_path / "src")[2]


@needs_tools
def test_metadata_that_does_not_match_the_source_rejects_the_output(both, env, tmp_path, monkeypatch):
    """Put a different RPU into the encode than the one read from the source: the final comparison must catch it."""
    other = dolby_vision_rpu(tmp_path, "other", max_cll=4000)
    real = dynamic.inject

    def wrong(mkv, carried, cancel=None):
        return real(mkv, dynamic.Carried(rpu=str(other), hdr10plus=carried.hdr10plus), cancel)

    monkeypatch.setattr(dynamic, "inject", wrong)
    job = run_job(both, env, dynamic_hdr="carry")
    assert job["status"] == "failed" and "Dolby Vision metadata" in job["message"], job["message"]
    assert rows(job)["HDR10+ metadata"]["ok"] and "quality" not in rows(job)
    assert not env.exists() or not any(files for _, _, files in os.walk(env)), "nothing is written to the output folder"
