"""What the app remembers about finished work, and what it does with it.

Every finished job leaves one row in the `outcomes` table: what the source was, what
the search chose, what the finished file scored and how long it took. Two things read it:

  * Statistics. Counts, savings and breakdowns since the last counter reset.
  * The learned start. A new file's quality search begins at the level that similar
    earlier files needed, instead of the same fixed level every time. The search still
    measures the file and still settles on the smallest setting that passes, so history
    changes how many trials that takes, not the answer. Test bench results count too.

Nothing here adjusts a quality target or margin.
"""
from __future__ import annotations

import math
import time
from statistics import median

MIN_NEIGHBOURS = 3      # fewer similar files than this and the fixed start is used
MAX_NEIGHBOURS = 9
MAX_BPP_RATIO = 2.0     # a file counts as similar when its bitrate per pixel is within this factor
AGREEMENT = 2           # similar files agree when their levels are within this many steps of their median

CATEGORIES = (  # first match wins
    ("skipped", "Already converted by", "Already converted by this app"),
    ("skipped", "may be HDR that is not labelled", "Possibly HDR without a label"),
    ("skipped", "HDR is not converted", "HDR left untouched"),
    ("skipped", "stores its pictures as RGB", "RGB video"),
    ("skipped", "Interlaced", "Interlaced video"),
    ("skipped", "-bit video", "Unsupported bit depth"),
    ("skipped", "Source is AV1", "Already AV1"),
    ("skipped", "more than one video stream", "More than one video stream"),
    ("skipped", "lossy transcode", "Earlier transcode (by setting)"),
    ("skipped", "bits per pixel", "Below the bitrate floor (by setting)"),
    ("skipped", "Source is already", "Already the target codec (by setting)"),
    ("skipped", "Source is damaged", "Damaged source"),
    ("skipped", "picture times step back", "Picture times step back in the source"),
    ("skipped", "Shorter than", "Too short"),
    ("skipped", "Predicted saving", "Saving below the minimum"),
    ("skipped", "No setting that meets", "Saving below the minimum"),
    ("skipped", "predicted to save", "Saving below the minimum"),
    ("skipped", "the predicted saving is already", "Saving below the minimum"),
    ("skipped", "The encoded file saves", "Saving below the minimum"),
    ("skipped", "Matroska file", "Cannot be written to Matroska"),
    ("skipped", "not smaller than the source", "Output not smaller than the source"),
    ("failed", "Source file no longer exists", "Source file gone"),
    ("failed", "the video memory was full", "Out of video memory"),
    ("failed", "Verification failed", "Verification failed"),
    ("failed", "quality target", "Quality target not reached"),
    ("failed", "no working", "No working encoder"),
    ("failed", "source changed", "Source changed during conversion"),
    ("failed", "source disappeared", "Source changed during conversion"),
)


# Reasons for keeping an original that are the right result: the app did what the settings ask, or the file needs
# nothing. The page shows these in green, as a good outcome; every other kept reason (a damaged source, a file the
# app cannot handle, a reason this list does not know) stays a warning. A new kept reason is a warning until it
# is named here.
KEPT_AS_INTENDED = frozenset({
    "Already converted by this app", "HDR left untouched", "Already AV1", "Earlier transcode (by setting)",
    "Below the bitrate floor (by setting)", "Already the target codec (by setting)", "Too short",
    "Saving below the minimum", "Output not smaller than the source",
})


def kept_as_intended(reason: str) -> bool:
    """Whether a kept original's reason (a label of CATEGORIES) is a good outcome and not a warning."""
    return reason in KEPT_AS_INTENDED


def categorize(status: str, message: str) -> str:
    if status == "done":
        return "Converted"
    for kind, needle, label in CATEGORIES:
        if kind == status and needle in message:
            return label
    return "Error" if status == "failed" else "Other"


VERDICTS = {"healthy": "Healthy", "repaired": "Repaired", "repairable": "Repairable", "damaged": "Damaged", "unreadable": "Unreadable"}


def reason(job: dict) -> str:
    """The reason History files a finished job under: the second filter beside its status.

    A conversion's is its category (the one Statistics counts), a health check's its verdict.
    """
    status, detail = job.get("status"), job.get("detail") or {}
    if status == "cancelled":
        return "Cancelled"
    if job.get("kind") == "check" and status == "done":
        return VERDICTS.get((detail.get("health") or {}).get("verdict"), "Checked")
    if status == "done" and detail.get("restored"):
        return "Original restored"
    if status == "done" and (detail.get("result") or {}).get("video") == "copied":
        return "Converted (video copied)"
    return categorize(status, job.get("message", ""))


def resolution(width: int, height: int) -> str:
    """The size class of a picture, whichever way up it is: 1080x1920 is 1080p, as 1920x1080 is.

    Every rule that goes by picture size asks here, so a portrait picture is treated as the same picture
    lying on its side. A landscape picture gets the class it always had.
    """
    wide, tall = max(width, height), min(width, height)
    tall = max(tall, round(wide * 9 / 16))  # a wide picture counts as the 16:9 frame it was cut from: 3840x1600 is 2160p
    return "2160p" if tall >= 1800 else "1080p" if tall >= 900 else "720p" if tall >= 650 else "SD"


def large_picture(width: int, height: int) -> bool:
    """Whether a picture is scored with the 4K quality model: the 2160p class, so 3840x2160 and 2160x3840 alike."""
    return resolution(width, height) == "2160p"


def scored_as_now(row: dict) -> bool:
    """Whether a stored result was scored with the quality model its picture gets today.

    Until 0.17.1 the model went by height and width as stored, so a portrait picture such as 1080x1920 was
    scored with the 4K model, which reads higher: the quality level such a file ended on is no guide for a
    file scored with the normal model. Rows since then say which model scored them; older rows say nothing
    and are held against the rule of their time.
    """
    then = row.get("scored_4k")
    if then is None:
        then = row["height"] >= 1800 or row["width"] >= 3200
    return bool(then) == large_picture(row["width"], row["height"])


def bits_per_pixel(bitrate: float, width: int, height: int, fps: float) -> float:
    pixels = width * height * (fps or 24)
    return bitrate / pixels if pixels else 0.0


def record(db, job: dict, settings: dict) -> None:
    """Write the outcome of a finished job. Cancelled jobs and jobs that never read their source leave nothing."""
    d, status = job.get("detail") or {}, job.get("status")
    src = d.get("source")
    if job.get("kind") == "check":  # a health check's outcome is its verdict
        if status == "done" and d.get("health"):
            src = src or {}
            db.add_outcome(finished=job.get("finished") or time.time(), kind="check", status=status, root=job.get("root", ""),
                           path=job.get("path", ""),
                           category=d["health"]["verdict"], src_codec=src.get("codec", ""), width=src.get("width", 0),
                           height=src.get("height", 0), hdr=src.get("hdr", ""), duration=src.get("duration", 0),
                           source_size=job.get("source_size", 0), verify_seconds=d["health"].get("seconds", 0))
        return
    if status not in ("done", "skipped", "failed") or not src:
        return
    pred, result, timing, attempts = d.get("prediction") or {}, d.get("result") or {}, d.get("timing") or {}, d.get("attempts") or []
    first = (attempts[0].get("vmaf") or {}) if attempts else {}
    db.add_outcome(
        finished=job.get("finished") or time.time(), kind=job.get("kind", "convert"), status=status,
        category=categorize(status, job.get("message", "")), root=job.get("root", ""), path=job.get("path", ""),
        src_codec=src.get("codec", ""), width=src.get("width", 0), height=src.get("height", 0), hdr=src.get("hdr", "sdr"),
        content=d.get("content", ""), duration=src.get("duration", 0),
        bpp=round(bits_per_pixel(src.get("video_bitrate", 0), src.get("width", 0), src.get("height", 0), src.get("fps", 0)), 5),
        fps=round(float(src.get("fps") or 0), 3),
        source_size=job.get("source_size", 0), output_size=job.get("output_size", 0) if status == "done" else 0,
        predicted_size=int(pred.get("predicted_size") or 0), scored_4k=int(large_picture(src.get("width", 0), src.get("height", 0))),
        out_codec=settings.get("codec", ""), encoder=result.get("encoder") or pred.get("encoder", ""),
        config=result.get("config") or pred.get("config", ""),
        target=float(settings.get("vmaf_target", 0)) + float(settings.get("sample_margin", 0)), floor=float(settings.get("vmaf_floor", 0)),
        search_q=pred.get("q"), final_q=result.get("q"), sample_mean=pred.get("sample_vmaf"), sample_p1=pred.get("sample_p1"),
        first_mean=first.get("mean"), first_p1=first.get("p1"), vmaf_mean=result.get("vmaf_mean"), vmaf_p1=result.get("vmaf_p1"),
        trials=sum(len(s.get("trials", [])) for s in d.get("search", [])), hinted=int(bool(d.get("learned_start"))),
        attempts=len(attempts), search_seconds=timing.get("search_seconds", 0), encode_seconds=timing.get("encode_seconds", 0),
        verify_seconds=timing.get("verify_seconds", 0), encode_fps=timing.get("encode_fps", 0))


# the learned start ------------------------------------------------------------

def _range_class(hdr: str) -> str:
    return "SDR" if hdr == "sdr" else "HDR"


def predict(db, info, content: str, encoder: str, settings: dict) -> dict | None:
    """Quality level at which to start this file's search, from similar finished files. None when history is thin.

    Similar means: same encoder, same quality demands, same source codec, same resolution
    class, same SDR or HDR class, and a bitrate per pixel within a factor of two. Files of
    the same content type are preferred; the nearest by bitrate decide, by their median,
    and only when most of them needed nearly the same level.
    """
    if not settings.get("learned_start", True):
        return None
    target = float(settings["vmaf_target"]) + float(settings["sample_margin"])
    floor, res, rng = float(settings["vmaf_floor"]), resolution(info.width, info.height), _range_class(info.hdr)
    bpp = bits_per_pixel(info.video_bitrate, info.width, info.height, info.fps)
    if bpp <= 0:
        return None
    near = []
    for row in db.outcomes(db.meta("learning_since", 0.0)):
        if (row["search_q"] is None or row["encoder"] != encoder or row["src_codec"] != info.codec or row["bpp"] <= 0
                or abs(row["target"] - target) > 0.01 or abs(row["floor"] - floor) > 0.01
                or resolution(row["width"], row["height"]) != res or _range_class(row["hdr"]) != rng or not scored_as_now(row)):
            continue
        distance = abs(math.log(row["bpp"] / bpp))
        if distance <= math.log(MAX_BPP_RATIO):
            near.append((row["content"] != content, distance, row["search_q"]))
    if len(near) < MIN_NEIGHBOURS:
        return None
    same = [n for n in near if not n[0]]
    chosen = sorted(same if len(same) >= MIN_NEIGHBOURS else near)[:MAX_NEIGHBOURS]
    values = [q for _, _, q in chosen]
    middle = int(round(median(values)))
    agreeing = [q for q in values if abs(q - middle) <= AGREEMENT]
    # A start that is far off costs more trials than it saves, so the similar files have to agree with each other.
    if len(agreeing) < MIN_NEIGHBOURS or len(agreeing) < 0.6 * len(values):
        return None
    return {"q": middle, "based_on": len(agreeing), "lowest": min(agreeing), "highest": max(agreeing)}


def learned(db) -> dict:
    """What the history currently holds, grouped the way predictions are made."""
    rows = [r for r in db.outcomes(db.meta("learning_since", 0.0)) if r["search_q"] is not None and scored_as_now(r)]
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        key = (r["encoder"], r["src_codec"], resolution(r["width"], r["height"]), _range_class(r["hdr"]), r["content"])
        groups.setdefault(key, []).append(r)
    table = []
    for (encoder, codec, res, rng, content), members in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        qs = [m["search_q"] for m in members]
        gaps = [m["sample_p1"] - m["first_p1"] for m in members if m["sample_p1"] is not None and m["first_p1"] is not None]
        table.append({"encoder": encoder, "codec": codec, "resolution": res, "range": rng, "content": content, "files": len(members),
                      "median_q": median(qs), "lowest_q": min(qs), "highest_q": max(qs),
                      "usable": len(members) >= MIN_NEIGHBOURS,
                      "p1_gap": round(median(gaps), 2) if gaps else None, "p1_gap_files": len(gaps)})
    plain = [r["trials"] for r in rows if r["trials"] and not r["hinted"]]
    hinted = [r["trials"] for r in rows if r["trials"] and r["hinted"]]
    return {"since": db.meta("learning_since", 0.0), "files": len(rows), "from_tests": sum(r["kind"] == "test" for r in rows),
            "groups": table, "min_files": MIN_NEIGHBOURS,
            "trials_fixed_start": round(sum(plain) / len(plain), 1) if plain else None, "trials_fixed_files": len(plain),
            "trials_learned_start": round(sum(hinted) / len(hinted), 1) if hinted else None, "trials_learned_files": len(hinted)}


# queue order -------------------------------------------------------------------

DEFAULT_SHARE = 0.3  # share of a file expected to be saved before anything has finished. Only the ranking uses it.
NOTHING_SAVED = ("Saving below the minimum", "Output not smaller than the source", "Verification failed", "Quality target not reached")


def _saved_share(row: dict, min_pct: float) -> float | None:
    """Share of the source this finished file saved, or would have. None when the row says nothing about it."""
    if row["source_size"] <= 0:
        return None
    if row["kind"] == "convert" and row["status"] == "done":
        return max(0.0, 1 - row["output_size"] / row["source_size"])
    if row["category"] in NOTHING_SAVED:
        return 0.0
    if row["kind"] == "test" and row["status"] == "done" and row["predicted_size"] > 0:
        share = max(0.0, 1 - row["predicted_size"] / row["source_size"])
        return share if share * 100 >= min_pct else 0.0
    return None


def _bitrate_step(bpp: float) -> int:
    return round(math.log2(bpp)) if bpp > 0 else 0   # files within about a factor of two share a step


# How near an earlier file is to a waiting one (0.19.0). Held against the owner's finished files, the mean by kind
# alone came out 12% too high over all files and missed a file by 19 points of its size at the median; with nearer
# files weighing more it was 2% and 14 points. On the night after, with files the method had not seen, the gain was
# smaller: 17 to 16 points, 6% to 2%. The widths and weights are the ones of that comparison: change them only with
# a new one (docs/tuning.md).
NEAR_BPP = 0.4        # doublings of the bits per pixel at which an earlier file weighs 0.61 of a file with the same
NEAR_PIXELS = 0.7     # the same for the pixels of the picture
NEAR_FPS = 0.7        # and for the frame rate
SAME_FOLDER = 30.0    # an earlier file of the waiting file's own folder weighs this many times more
KIND_WEIGHT = 1.0     # the mean of the file's kind (the figure up to 0.18.1) counts as one more file, so a figure never rests on a trace of weight
CELLS = 8             # earlier files are gathered in cells of an eighth of a width: a queue of thousands is then weighed against cells, not rows
FAR = 5.0             # widths beyond which an earlier file weighs nothing worth adding (under four millionths)
UNKNOWN_FPS = 24.0    # as `bits_per_pixel` assumes


def _cell(bpp: float, width: int, height: int, fps: float) -> tuple[int, int, int] | None:
    """Where a file lies among the earlier ones: its bits per pixel, picture and frame rate, in eighths of a width. None when unknown."""
    pixels = (width or 0) * (height or 0)
    if not bpp or bpp <= 0 or pixels <= 0:
        return None
    return (round(math.log2(bpp) / NEAR_BPP * CELLS), round(math.log2(pixels) / NEAR_PIXELS * CELLS),
            round(math.log2(fps if fps and fps > 0 else UNKNOWN_FPS) / NEAR_FPS * CELLS))


def _folder(path: str) -> str:
    return path.rsplit("/", 1)[0] if path and "/" in path else ""


def saving_model(rows: list[dict], min_pct: float) -> dict:
    """What earlier files saved, ready to be asked for a waiting file (`expected_saving`).

    "exact", "broad" and "overall" are the average share saved by kind, as up to 0.18.1. "near" holds the
    same files gathered in cells for each source codec and range: by picture and frame rate, and under
    each of those by bits per pixel. "folders" holds the files of each folder the same way. Every cell is
    the sum of the shares in it and how many files they came from.
    """
    exact: dict[tuple, list[float]] = {}
    broad: dict[tuple, list[float]] = {}
    everything: list[float] = []
    near: dict[tuple, dict[tuple, list[float]]] = {}
    folders: dict[tuple, dict[tuple, list[float]]] = {}
    for row in rows:
        share = _saved_share(row, min_pct)
        if share is None or not scored_as_now(row):
            continue
        group = (row["src_codec"], _range_class(row["hdr"]))
        kind = (group[0], resolution(row["width"], row["height"]), group[1])
        exact.setdefault((*kind, _bitrate_step(row["bpp"])), []).append(share)
        broad.setdefault(kind, []).append(share)
        everything.append(share)
        cell = _cell(row["bpp"], row["width"], row["height"], row.get("fps") or 0)
        if cell is None:
            continue
        places = [near.setdefault(group, {})]
        folder = _folder(row.get("path") or "")
        if folder:
            places.append(folders.setdefault((folder, *group), {}))
        for place in places:
            held = place.setdefault(cell[1:], {}).setdefault(cell[0], [0.0, 0])
            held[0] += share
            held[1] += 1
    mean = lambda values: sum(values) / len(values)
    return {"exact": {k: mean(v) for k, v in exact.items() if len(v) >= MIN_NEIGHBOURS},
            "broad": {k: mean(v) for k, v in broad.items() if len(v) >= MIN_NEIGHBOURS},
            "overall": mean(everything) if len(everything) >= MIN_NEIGHBOURS else DEFAULT_SHARE,
            "near": near, "folders": folders, "weighed": {}}


def saving_table(db, settings: dict) -> dict:
    return saving_model(db.outcomes(db.meta("learning_since", 0.0)), float(settings["min_savings_pct"]))


def _weight(steps_squared: float) -> float:
    return math.exp(-steps_squared / (2.0 * CELLS * CELLS))


_BY_BPP = [_weight(step * step) for step in range(int(FAR * CELLS) + 1)]   # the weight by how many cells the bits per pixel are apart


def _weighed(sums: dict, which: tuple, cells: dict, at: tuple[int, int, int]) -> tuple[float, float]:
    """The shares in these cells and the files they came from, each weighed by how near its cell is to `at`.

    In two steps, since the weight is a product of one by picture and frame rate and one by bits per
    pixel. A long queue holds few pictures and frame rates: the earlier files are weighed once for each
    of those into one row by bits per pixel (kept in `sums` under `which`), and a waiting file then only
    runs along that row. Weighing every waiting file against every earlier one is seconds of work for
    each finished file on a queue of thousands; this is a fraction of a second.
    """
    far = FAR * CELLS
    row = sums.get((which, at[1], at[2]))
    if row is None:
        gathered: dict[int, list[float]] = {}
        for (p, f), by_bpp in cells.items():
            dp, df = p - at[1], f - at[2]
            if abs(dp) > far or abs(df) > far:
                continue
            weight = _weight(dp * dp + df * df)
            for b, (share, count) in by_bpp.items():
                held = gathered.setdefault(b, [0.0, 0.0])
                held[0] += weight * share
                held[1] += weight * count
        row = sums[(which, at[1], at[2])] = sorted((b, share, count) for b, (share, count) in gathered.items())
    shares = files = 0.0
    low, high = at[0] - far, at[0] + far
    for b, share, count in row:
        if b < low:
            continue
        if b > high:
            break
        weight = _BY_BPP[abs(b - at[0])]
        shares += weight * share
        files += weight * count
    return shares, files


def expected_share(table: dict, facts: dict, folder: str = "") -> float:
    """The share of its size a waiting file is expected to save.

    The mean of what earlier files of the same source codec and range saved, each weighed by how near it
    is in bits per pixel, picture size and frame rate, and many times more when it lies in the same
    folder: files of one folder, a season or one camera's clips, tend to end alike. The mean of the file's
    kind counts as one more file, which is also the whole figure while nothing near has finished: files
    of the same codec, resolution, range and bitrate step; then the same codec, resolution and range;
    then every file. With no history every file gets the same share, which ranks the queue by size.
    """
    kind = (facts["codec"], resolution(facts["width"], facts["height"]), _range_class(facts["hdr"]))
    by_kind = table["exact"].get((*kind, _bitrate_step(facts["bpp"])))
    if by_kind is None:
        by_kind = table["broad"].get(kind, table["overall"])
    cell = _cell(facts.get("bpp") or 0, facts.get("width") or 0, facts.get("height") or 0, facts.get("fps") or 0)
    if cell is None or "near" not in table:
        return by_kind
    group = (kind[0], kind[2])
    sums = table["weighed"]
    shares, files = _weighed(sums, group, table["near"].get(group, {}), cell)
    own = table["folders"].get((folder, *group)) if folder else None
    if own:   # its files are in "near" already: the rest of their weight is added
        more, of = _weighed(sums, (folder, *group), own, cell)
        shares += (SAME_FOLDER - 1) * more
        files += (SAME_FOLDER - 1) * of
    return (shares + KIND_WEIGHT * by_kind) / (files + KIND_WEIGHT)


def expected_saving(table: dict, facts: dict, size: int, folder: str = "") -> int:
    """Bytes a waiting file is expected to save. A ranking aid for the queue; nothing is decided by it."""
    if facts.get("skip") or facts.get("error"):
        return 0
    return int(size * expected_share(table, facts, folder))


# statistics --------------------------------------------------------------------

def _breakdown(rows: list[dict], key) -> list[dict]:
    groups: dict[str, dict] = {}
    for r in rows:
        g = groups.setdefault(key(r) or "unknown", {"files": 0, "converted": 0, "kept": 0, "failed": 0, "source_bytes": 0, "saved_bytes": 0})
        g["files"] += 1
        g[{"done": "converted", "skipped": "kept", "failed": "failed"}[r["status"]]] += 1
        if r["status"] == "done":
            g["source_bytes"] += r["source_size"]
            g["saved_bytes"] += r["source_size"] - r["output_size"]
    return [{"name": name, **g} for name, g in sorted(groups.items(), key=lambda kv: (-kv[1]["saved_bytes"], -kv[1]["files"]))]


def in_folder(row: dict, folder: str) -> bool:
    """Whether an outcome belongs to the chosen library folder. Rows from before 0.11.0 carry no path,
    only the folder that was queued: such a row counts when that folder is the chosen one or lies inside it."""
    if not folder:
        return True
    where = row.get("path") or row.get("root") or ""
    return where == folder or where.startswith(folder.rstrip("/") + "/")


def health_counts(db, since: float, conversions: list[dict], folder: str = "") -> dict:
    """Health check verdicts since the last reset, and sources a conversion found damaged.

    A file counts once, with the verdict of its latest check, so the ring agrees with the file
    list it opens (files.latest_verdicts). Checks from before 0.11.0 name no file: each of those
    counts as one, and `without_name` says how many there are.
    """
    latest: dict[str, str] = {}
    nameless: list[str] = []
    for row in db.outcomes(since, "check"):   # oldest first
        if not in_folder(row, folder):
            continue
        if row["path"]:
            latest[row["path"]] = row["category"]
        else:
            nameless.append(row["category"])
    verdicts: dict[str, int] = {}
    for verdict in (*latest.values(), *nameless):
        verdicts[verdict] = verdicts.get(verdict, 0) + 1
    order = ("healthy", "repaired", "repairable", "damaged", "unreadable")
    return {"checked": sum(verdicts.values()), "verdicts": [{"verdict": v, "files": verdicts[v]} for v in order if v in verdicts],
            "without_name": len(nameless),
            "damaged_in_conversion": sum(r["category"] == "Damaged source" for r in conversions)}


def by_watch_folder(rows: list[dict], watched: list[str]) -> list[dict]:
    """Space saved by watch folder: one part for each outermost watch folder, with everything below it, and
    "Unwatched" for conversions of files outside every watch folder (files added by hand).

    A watch folder inside another one counts in the outer one. Every outermost watch folder is listed, also
    with nothing converted yet. `rows`: conversion outcomes; a row counts by where its source file lay.
    """
    folders = sorted({w.rstrip("/") or "/" for w in watched if w}, key=len)
    outer = [f for f in folders if not any(f != o and (f + "/").startswith(o.rstrip("/") + "/") for o in folders)]
    parts = {f: {"name": f, "watched": True, "files": 0, "source_bytes": 0, "saved_bytes": 0} for f in sorted(outer)}
    rest = {"name": "Unwatched", "watched": False, "files": 0, "source_bytes": 0, "saved_bytes": 0}
    for r in rows:
        if r["status"] != "done":
            continue
        path = r.get("path") or (r["root"].rstrip("/") + "/-" if r["root"] else "")
        part = next((parts[f] for f in outer if path == f or path.startswith(f.rstrip("/") + "/")), rest)
        part["files"] += 1
        part["source_bytes"] += r["source_size"]
        part["saved_bytes"] += r["source_size"] - r["output_size"]
    return [*parts.values(), *([rest] if rest["files"] else [])]


def statistics(db, days: int = 30, folder: str = "", roots: list[str] | None = None, watched: list[str] | None = None) -> dict:
    """Everything the Statistics page shows about finished work. Conversions only; tests are counted under learning.

    `folder` narrows every figure to one library folder. `by_folder` groups by library folder (the
    first folder below a media root, see catalog.folder_of) and always covers every folder.
    """
    from .catalog import folder_of
    since = db.meta("stats_since", 0.0)
    everything = db.outcomes(since, "convert")
    rows = [r for r in everything if in_folder(r, folder)]
    done = [r for r in rows if r["status"] == "done"]
    source, output = sum(r["source_size"] for r in done), sum(r["output_size"] for r in done)
    seconds = sum(r["search_seconds"] + r["encode_seconds"] + r["verify_seconds"] for r in rows)
    start = time.time() - days * 86400
    by_day: dict[str, dict] = {}
    for r in rows:
        if r["finished"] < start:
            continue
        day = by_day.setdefault(time.strftime("%Y-%m-%d", time.localtime(r["finished"])),
                                {"converted": 0, "kept": 0, "failed": 0, "saved_bytes": 0})
        day[{"done": "converted", "skipped": "kept", "failed": "failed"}[r["status"]]] += 1
        if r["status"] == "done":
            day["saved_bytes"] += r["source_size"] - r["output_size"]
    encoders: dict[str, list[dict]] = {}
    for r in done:
        encoders.setdefault(f"{r['encoder']} · {r['config']}" if r["config"] else r["encoder"] or "unknown", []).append(r)
    reasons: dict[tuple, int] = {}
    for r in rows:
        if r["status"] != "done":
            reasons[(r["status"], r["category"])] = reasons.get((r["status"], r["category"]), 0) + 1
    scored = [r for r in done if r["vmaf_mean"] is not None]
    return {
        "since": since, "days": days,
        "totals": {"processed": len(rows), "converted": len(done), "kept": sum(r["status"] == "skipped" for r in rows),
                   "failed": sum(r["status"] == "failed" for r in rows), "source_bytes": source, "output_bytes": output,
                   "saved_bytes": source - output, "saved_pct": round(100 * (source - output) / source, 1) if source else 0,
                   "processing_seconds": round(seconds), "video_seconds": round(sum(r["duration"] for r in done)),
                   "retried": sum(r["attempts"] > 1 for r in done),
                   "vmaf_mean": round(sum(r["vmaf_mean"] for r in scored) / len(scored), 2) if scored else None,
                   "vmaf_p1": round(sum(r["vmaf_p1"] for r in scored) / len(scored), 2) if scored else None},
        "by_day": [{"day": day, **values} for day, values in sorted(by_day.items())],
        "by_codec": _breakdown(rows, lambda r: r["src_codec"]),
        "by_resolution": _breakdown(rows, lambda r: resolution(r["width"], r["height"]) if r["height"] else ""),
        "by_range": _breakdown(rows, lambda r: r["hdr"]),
        "by_content": _breakdown(rows, lambda r: r["content"]),
        "by_root": _breakdown(rows, lambda r: r["root"]),
        "by_folder": _breakdown(everything, lambda r: folder_of(r.get("path") or (r["root"].rstrip("/") + "/-" if r["root"] else ""), roots or [])
                                or r["root"]),
        "by_watch": by_watch_folder(everything, watched or []),
        "folder": folder,
        "reasons": [{"status": status, "category": category, "files": n}
                    for (status, category), n in sorted(reasons.items(), key=lambda kv: -kv[1])],
        "encoders": [{"name": name, "files": len(members), "median_q": median(m["final_q"] for m in members if m["final_q"] is not None)
                      if any(m["final_q"] is not None for m in members) else None,
                      "fps": round(sum(m["encode_fps"] for m in members) / len(members), 1),
                      "saved_bytes": sum(m["source_size"] - m["output_size"] for m in members)}
                     for name, members in sorted(encoders.items(), key=lambda kv: -len(kv[1]))],
        "health": health_counts(db, since, rows, folder),
        "learned": learned(db),
    }
