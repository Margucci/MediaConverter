"""Content classification: animation or live action.

Heuristic. Three measures are taken on decoded frames spread through the file:

  * flat_ratio: share of pixels identical to their neighbours on a 320x180 reduction.
    Animation has large areas of perfectly flat colour; film and digital video carry
    grain or sensor noise that breaks that up.
  * held_ratio: share of consecutive frame pairs that are the same picture. Drawn
    animation holds each drawing for two or more frames; a camera never repeats one.
  * grain: mean difference between neighbouring pixels on an unscaled crop, a reading
    of fine texture and noise. Recorded for calibration; it does not decide anything yet.

What the decision rests on (64 labelled files from two Test bench runs, 2026-12):

  * flat_ratio rises with resolution, because the reduction averages more source pixels
    and so removes more noise. Live action reached 0.505 at 2160p against 0.401 at 1080p
    and below, and every animated file in the set was 1080p or smaller. Above 1080p the
    picture alone therefore never says "animation".
  * At 1080p and below, 0.42 gave no false positive (4 of 19 animated files missed) and
    0.35 gave 3 false positives (1 missed). Between the two, flat_ratio cannot tell, so
    held frames decide. That part is provisional: held_ratio is new and not yet measured
    on a library. All three measures are stored with the job and in the exports so the
    thresholds can be set from results.

Folder names (anime, animation, cartoon) are a hint that lowers the bar. The result can
be overridden in Settings. A wrong call costs little: it changes one AQ strength on NVENC
and the x265 tune, not which configurations are tried.
"""
from __future__ import annotations

import re
import subprocess

from .encoders import relabel
from .probe import MediaInfo
from .tools import FFMPEG, run

W, H = 320, 180
FLAT_SURE = 0.42    # at or above: animation on flat colour alone (1080p and below)
FLAT_MAYBE = 0.35   # from here to FLAT_SURE: animation only if frames are held as well
HELD_MIN = 0.25     # provisional: a quarter of consecutive frames repeat the one before
HELD_DIFF = 0.35    # mean difference, in 8-bit levels, under which two frames are the same picture
HINT_ALLOWANCE = 0.10
PAIRS = 4           # consecutive frame pairs read at each point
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


def frame_difference(a: bytes, b: bytes) -> float | None:
    """Mean absolute difference between two reduced frames, or None when both are near black."""
    diff = lit = count = 0
    for i in range(0, W * H, 3):
        p = a[i]
        diff += abs(p - b[i])
        lit += p
        count += 1
    return diff / count if lit / count >= 20 else None


def grain(crop: bytes) -> float:
    """Mean difference between horizontal neighbours on an unscaled crop."""
    total = count = 0
    for y in range(0, H, 2):
        row = y * W
        for x in range(0, W - 1, 2):
            total += abs(crop[row + x] - crop[row + x + 1])
            count += 1
    return total / count if count else 0.0


def above_1080p(info: MediaInfo) -> bool:
    return info.width * info.height > 1920 * 1080 * 1.2


def measure(info: MediaInfo, points: int = 16) -> dict:
    """Median flat ratio and grain, and the share of held frames, over points spread through the file."""
    size = W * H
    # One picture per frame: the 320x180 reduction on top, an unscaled centre crop below.
    # Ordinary video whose header calls it RGB says its real matrix first: read as RGB, its grey picture is another one (encoders.relabel).
    lead = "".join(f + "," for f in relabel(info))
    graph = (f"{lead}split[a][b];[a]scale={W}:{H}:flags=area[s];"
             f"[b]crop='min(iw,{W})':'min(ih,{H})',scale={W}:{H}:flags=neighbor[c];[s][c]vstack,format=gray")
    ratios, grains = [], []
    held = pairs = 0
    for i in range(points):
        t = info.duration * (0.08 + 0.84 * (i + 0.5) / points)
        try:
            proc = run(
                [FFMPEG, "-v", "error", "-nostdin", "-ss", f"{t:.2f}", "-i", info.path, "-map", f"0:{info.v_index}",
                 "-frames:v", str(PAIRS + 1), "-vf", graph, "-f", "rawvideo", "-"],
                timeout=120, text=False, check=False)
        except subprocess.TimeoutExpired:
            continue
        data = proc.stdout
        frames = [data[k:k + 2 * size] for k in range(0, len(data) - 2 * size + 1, 2 * size)]
        if not frames:
            continue
        ratio = flat_ratio(frames[0][:size])
        if ratio is not None:  # fades and black frames say nothing
            ratios.append(ratio)
            grains.append(grain(frames[0][size:]))
        for a, b in zip(frames, frames[1:]):
            diff = frame_difference(a[:size], b[:size])
            if diff is None:
                continue
            pairs += 1
            held += diff < HELD_DIFF
    ratios.sort()
    grains.sort()
    return {"flat_ratio": ratios[len(ratios) // 2] if ratios else 0.0,
            "held_ratio": held / pairs if pairs else 0.0,
            "grain": grains[len(grains) // 2] if grains else 0.0,
            "frames": len(ratios), "pairs": pairs}


def decide(flat: float, held: float, hinted: bool, large: bool) -> tuple[str, str]:
    """(content, the rule that decided it)."""
    allowance = HINT_ALLOWANCE if hinted else 0.0
    if large:
        if hinted and flat >= FLAT_SURE - allowance:
            return "animation", "folder name and flat colour (above 1080p the picture alone does not decide)"
        return "live_action", "above 1080p flat colour is not a reliable sign of animation"
    if flat >= FLAT_SURE - allowance:
        return "animation", "flat colour" + (" and folder name" if hinted else "")
    if flat >= FLAT_MAYBE - allowance and held >= HELD_MIN:
        return "animation", "flat colour with held frames"
    return "live_action", "little flat colour" if flat < FLAT_MAYBE - allowance else "flat colour without held frames"


def classify(info: MediaInfo) -> dict:
    m = measure(info)
    hinted = bool(PATH_HINT.search(info.path))
    large = above_1080p(info)
    content, rule = decide(m["flat_ratio"], m["held_ratio"], hinted, large)
    return {"content": content, "flat_ratio": round(m["flat_ratio"], 3), "held_ratio": round(m["held_ratio"], 3),
            "grain": round(m["grain"], 2), "path_hint": hinted, "above_1080p": large, "rule": rule}
