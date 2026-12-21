"""Content classification: animation or live action.

Heuristic. Animation has large areas of perfectly flat colour, so a high
share of pixels are identical to their neighbours. Film and digital video
carry grain or sensor noise that breaks that up. The measurement is made on
decoded frames, with path keywords as a secondary hint. The result is stored
with the job and can be overridden per job or per watch folder.
"""
from __future__ import annotations

import re
import subprocess

from .probe import MediaInfo
from .tools import FFMPEG

W, H = 320, 180
FLAT_THRESHOLD = 0.35  # provisional: calibrated on one animation title, not yet on live action
PATH_HINT = re.compile(r"(anime|animation|animated|cartoon)", re.I)


def flat_ratio(frame: bytes) -> float | None:
    """Share of pixels whose right and lower neighbours differ by at most 1 level.

    Near-black pixels are left out so letterbox bars and dark scenes do not count as flat colour.
    """
    flat = total = 0
    for y in range(0, H - 1, 2):
        row = y * W
        nxt = row + W
        for x in range(0, W - 1, 2):
            p = frame[row + x]
            if p < 20:
                continue
            if abs(p - frame[row + x + 1]) <= 1 and abs(p - frame[nxt + x]) <= 1:
                flat += 1
            total += 1
    return flat / total if total > 500 else None


def measure(info: MediaInfo, frames: int = 16) -> float:
    """Median flat ratio over frames spread through the file, ignoring near-black frames."""
    ratios = []
    for i in range(frames):
        t = info.duration * (0.08 + 0.84 * (i + 0.5) / frames)
        proc = subprocess.run(
            [FFMPEG, "-v", "error", "-nostdin", "-ss", f"{t:.2f}", "-i", info.path, "-map", f"0:{info.v_index}",
             "-frames:v", "1", "-vf", f"scale={W}:{H}:flags=area,format=gray", "-f", "rawvideo", "-"],
            capture_output=True, timeout=120)
        frame = proc.stdout
        if len(frame) < W * H:
            continue
        ratio = flat_ratio(frame)
        if ratio is not None:  # fades and black frames say nothing
            ratios.append(ratio)
    if not ratios:
        return 0.0
    ratios.sort()
    return ratios[len(ratios) // 2]


def classify(info: MediaInfo) -> dict:
    ratio = measure(info)
    hinted = bool(PATH_HINT.search(info.path))
    threshold = FLAT_THRESHOLD - (0.10 if hinted else 0.0)
    return {"content": "animation" if ratio >= threshold else "live_action",
            "flat_ratio": round(ratio, 3), "path_hint": hinted}
