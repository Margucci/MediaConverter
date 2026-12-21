"""Dolby Vision and HDR10+ dynamic metadata, carried across a re-encode and then proven unchanged.

Neither survives an encode on its own. The metadata rides inside the HEVC bitstream, one
unit per frame (a Dolby Vision RPU, an HDR10+ SEI message), and an encoder writes a new
bitstream. So the metadata is lifted out of the source before encoding, put back into the
encoded video frame for frame, and finally read out of the finished file again and compared
with what came out of the source. Only an exact match counts.

Supported: HDR10+, and Dolby Vision profile 8 with an HDR10-compatible base layer (8.1),
alone or together. Everything else is left untouched with a reason:
  profile 7   the enhancement layer is a second video stream that would be lost
  profile 5   the picture has no HDR10 fallback; its colour cannot be measured here
  profile 8.4 and others   not tested
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

from .probe import MediaInfo
from .tools import (DOVI_TOOL, FFMPEG, HDR10PLUS_TOOL, MKVEXTRACT, MKVMERGE, MKVPROPEDIT, ToolError, installed, run, run_ffmpeg,
                    run_piped, run_tool)

# Container colour properties copied from the encoded file to the rebuilt one: mkvmerge's
# name for the property when it identifies a file, and its option to set it.
COLOUR_PROPERTIES = (
    ("color_matrix_coefficients", "--color-matrix-coefficients"), ("color_range", "--color-range"),
    ("color_transfer_characteristics", "--color-transfer-characteristics"), ("color_primaries", "--color-primaries"),
    ("max_content_light", "--max-content-light"), ("max_frame_light", "--max-frame-light"),
    ("max_luminance", "--max-luminance"), ("min_luminance", "--min-luminance"),
    ("chromaticity_coordinates", "--chromaticity-coordinates"), ("white_color_coordinates", "--white-color-coordinates"),
)


def present(info: MediaInfo) -> bool:
    return info.hdr == "dv" or info.hdr10plus


def describe(info: MediaInfo) -> str:
    kinds = []
    if info.hdr == "dv":
        kinds.append("Dolby Vision")
    if info.hdr10plus:
        kinds.append("HDR10+")
    return " and ".join(kinds)


def missing_tools(info: MediaInfo | None = None) -> list[str]:
    """Programs this file needs that are not installed. With no file: all of them."""
    needed = [MKVMERGE, MKVEXTRACT, MKVPROPEDIT]
    if info is None or info.hdr == "dv":
        needed.append(DOVI_TOOL)
    if info is None or info.hdr10plus:
        needed.append(HDR10PLUS_TOOL)
    return [os.path.basename(tool) for tool in needed if not installed(tool)]


def unsupported(info: MediaInfo, codec: str) -> str | None:
    """Why this file's dynamic metadata cannot be carried, or None when it can."""
    kind = describe(info)
    if codec != "hevc":
        return f"{kind} can only be carried into HEVC output, not {codec.upper()}"
    if info.codec != "hevc":
        return f"{kind} in {info.codec.upper()} video is not supported"
    if info.hdr == "dv":
        if info.dv_profile == 7 or info.dv_el:
            return "Dolby Vision profile 7 has an enhancement layer that a re-encode would lose"
        if info.dv_profile == 5:
            return "Dolby Vision profile 5 has no HDR10 base layer, so its quality cannot be measured"
        if info.dv_profile != 8 or info.dv_compat != 1:
            return f"Dolby Vision profile {info.dv_profile}.{info.dv_compat} is not supported; only profile 8.1 is"
    missing = missing_tools(info)
    if missing:
        return f"{kind} needs {', '.join(missing)}, which {'is' if len(missing) == 1 else 'are'} not installed"
    return None


@dataclass
class Carried:
    """Metadata lifted out of a source file."""
    rpu: str = ""            # Dolby Vision RPU file
    hdr10plus: str = ""      # HDR10+ JSON file
    rpu_frames: int = 0
    hdr10plus_frames: int = 0


def _elementary(path: str, stream: str) -> list[str]:
    """ffmpeg command that writes one video stream to stdout as raw HEVC, untouched."""
    return [FFMPEG, "-hide_banner", "-nostdin", "-v", "error", "-i", path, "-map", stream, "-c", "copy",
            "-bsf:v", "hevc_mp4toannexb", "-f", "hevc", "-"]


def _rpu_frames(rpu: str) -> int:
    try:
        found = re.search(r"Frames:\s*(\d+)", run([DOVI_TOOL, "info", "-i", rpu, "--summary"], timeout=600).stdout)
        return int(found.group(1)) if found else 0
    except (ToolError, OSError):
        return 0


def _scene_info(path: str) -> list:
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("SceneInfo", [])


def _extract(path: str, stream: str, want_rpu: bool, want_hdr10plus: bool, folder: str, tag: str, cancel) -> Carried:
    os.makedirs(folder, exist_ok=True)
    found = Carried()
    if want_rpu:
        found.rpu = os.path.join(folder, f"{tag}.rpu.bin")
        run_piped(_elementary(path, stream), [DOVI_TOOL, "extract-rpu", "-", "-o", found.rpu], cancel)
        if not os.path.exists(found.rpu) or not os.path.getsize(found.rpu):
            raise ToolError("no Dolby Vision metadata could be read from the video stream")
        found.rpu_frames = _rpu_frames(found.rpu)
    if want_hdr10plus:
        found.hdr10plus = os.path.join(folder, f"{tag}.hdr10plus.json")
        run_piped(_elementary(path, stream), [HDR10PLUS_TOOL, "extract", "-o", found.hdr10plus, "-"], cancel)
        if not os.path.exists(found.hdr10plus):
            raise ToolError("no HDR10+ metadata could be read from the video stream")
        found.hdr10plus_frames = len(_scene_info(found.hdr10plus))
        if not found.hdr10plus_frames:
            raise ToolError("the HDR10+ metadata read from the video stream is empty")
    return found


def extract(info: MediaInfo, folder: str, cancel=None) -> Carried:
    """Lift the dynamic metadata out of the source. Reads the whole video stream once per kind."""
    return _extract(info.path, f"0:{info.v_index}", info.hdr == "dv", info.hdr10plus, folder, "source", cancel)


def _video_track(mkv: str) -> tuple[dict, dict]:
    """mkvmerge's description of the file's video track and of the container."""
    data = json.loads(run([MKVMERGE, "-J", mkv], timeout=300).stdout)
    for track in data.get("tracks", []):
        if track.get("type") == "video":
            return track, data.get("container", {}).get("properties", {})
    raise ToolError("the encoded file has no video track")


def inject(mkv: str, carried: Carried, cancel=None) -> None:
    """Put the metadata into the encoded file's video. The file is rebuilt in place.

    The video is taken out as a raw stream, the metadata is interleaved with it, and the
    result is muxed back with every other track, the chapters, the attachments and the
    tags from the encoded file. A raw stream has no timing, so each frame's timestamp is
    taken from the encoded file and applied again.
    """
    work = mkv + ".dyn"  # beside the output: these files are as large as the video
    os.makedirs(work, exist_ok=True)
    stream = os.path.join(work, "video.hevc")
    rebuilt = os.path.join(work, "rebuilt.mkv")
    try:
        track, container = _video_track(mkv)
        tid, props = track["id"], track.get("properties", {})
        timestamps = os.path.join(work, "timestamps.txt")
        run_tool([MKVEXTRACT, mkv, "timestamps_v2", f"{tid}:{timestamps}"], cancel)
        # Some encoders write Dolby Vision units of their own when the source has them (libx265 does).
        # Those are dropped here (NAL types 62 and 63), so the stream carries the source's metadata once.
        clean = "hevc_mp4toannexb,filter_units=remove_types=62|63" if carried.rpu else "hevc_mp4toannexb"
        run_ffmpeg(["-i", mkv, "-map", "0:v:0", "-c", "copy", "-bsf:v", clean, "-f", "hevc", stream], cancel=cancel)
        steps = []
        if carried.hdr10plus:
            steps.append(lambda src, dst: [HDR10PLUS_TOOL, "inject", "-i", src, "-j", carried.hdr10plus, "-o", dst])
        if carried.rpu:
            steps.append(lambda src, dst: [DOVI_TOOL, "inject-rpu", "-i", src, "--rpu-in", carried.rpu, "-o", dst])
        for number, command in enumerate(steps):
            nxt = os.path.join(work, f"video.{number}.hevc")
            run_tool(command(stream, nxt), cancel)
            os.remove(stream)
            stream = nxt

        cmd = [MKVMERGE, "-q", "-o", rebuilt]
        if container.get("timestamp_scale"):
            cmd += ["--timestamp-scale", str(container["timestamp_scale"])]
        cmd += ["--timestamps", f"0:{timestamps}", "--default-track-flag", f"0:{int(bool(props.get('default_track')))}",
                "--forced-display-flag", f"0:{int(bool(props.get('forced_track')))}"]
        if props.get("language"):
            cmd += ["--language", f"0:{props['language']}"]
        if props.get("track_name"):
            cmd += ["--track-name", f"0:{props['track_name']}"]
        for key, option in COLOUR_PROPERTIES:
            value = props.get(key, props.get(key.replace("color", "colour")))
            if value not in (None, ""):
                cmd += [option, f"0:{value}"]
        cmd += [stream, "--no-video", mkv]
        run_tool(cmd, cancel, ok=(0, 1))  # 1 means warnings; the result is checked in full afterwards
        if props.get("default_duration"):
            # mkvmerge derives the frame duration from the rounded timestamps; put the exact one back.
            run_tool([MKVPROPEDIT, "-q", rebuilt, "--edit", "track:v1", "--set", f"default-duration={props['default_duration']}"], cancel, ok=(0, 1))
        os.replace(rebuilt, mkv)
    finally:
        _remove_tree(work)


def _remove_tree(folder: str) -> None:
    import shutil
    shutil.rmtree(folder, ignore_errors=True)


def _same_file(a: str, b: str) -> bool:
    if os.path.getsize(a) != os.path.getsize(b):
        return False
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            x, y = fa.read(1 << 20), fb.read(1 << 20)
            if x != y:
                return False
            if not x:
                return True


def verify(mkv: str, carried: Carried, folder: str, cancel=None) -> list[dict]:
    """Read the metadata back out of the finished file and compare it with the source's. One row per kind."""
    rows = []
    try:
        got = _extract(mkv, "0:v:0", bool(carried.rpu), bool(carried.hdr10plus), folder, "output", cancel)
    except ToolError as exc:
        return [{"name": "dynamic metadata", "ok": False, "detail": f"could not be read back: {exc}"}]
    if carried.rpu:
        same = _same_file(carried.rpu, got.rpu)
        count = f"{got.rpu_frames:,} frames" if got.rpu_frames else f"{os.path.getsize(got.rpu):,} bytes"
        detail = f"{count}, identical to the source" if same else (
            f"differs from the source ({got.rpu_frames:,} frames against {carried.rpu_frames:,})" if got.rpu_frames != carried.rpu_frames
            else "differs from the source")
        rows.append({"name": "Dolby Vision metadata", "ok": same, "detail": detail})
    if carried.hdr10plus:
        ours, theirs = _scene_info(got.hdr10plus), _scene_info(carried.hdr10plus)
        if ours == theirs:
            detail = f"{len(ours):,} frames, identical to the source"
        elif len(ours) != len(theirs):
            detail = f"differs from the source ({len(ours):,} frames against {len(theirs):,})"
        else:
            first = next(i for i, (a, b) in enumerate(zip(ours, theirs)) if a != b)
            detail = f"differs from the source from frame {first:,}"
        rows.append({"name": "HDR10+ metadata", "ok": ours == theirs, "detail": detail})
    return rows
