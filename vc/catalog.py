"""The library as a whole, for the Statistics page.

Reads what is already stored: the catalog (one row per video file, from the header scan), the
record of analyzed files and the waiting jobs. No video file is opened here. The scan that fills
the catalog is the Test bench's header scan (`testbench.scan`); this module runs it over every
media folder, once a day and on request, and keeps the time of the last finished scan.

When the Test bench is removed, its scan, `traits` and the label tables move here.
"""
from __future__ import annotations

import os
import threading
import time

from . import config, scanner, testbench
from .log import log
from .probe import probe
from .redact import quote

SLOTS = 4                       # named parts per ring; everything after that is "Other"
RESOLUTIONS = ["2160p", "1080p", "720p", "SD"]
KINDS = {"codec": "codec", "container": "container", "resolution": "resolution", "range": "range", "audio": "audio_format"}
STATES = ("new", "kept", "converted", "waiting", "failed")
SCAN_EVERY = 24 * 3600          # the library is listed again once a day
FIRST_SCAN_AFTER = 300          # seconds after start before the daily scan may run, so a restart is not a scan
CACHE_SECONDS = 60

_started = time.time()
_cache: dict = {}
_lock = threading.Lock()


def _range(name: str) -> str:
    return "Dolby Vision" if name.startswith("Dolby Vision") else name


def under(path: str, folder: str) -> bool:
    """Whether `path` is `folder` or lies inside it. An empty folder means everything."""
    return not folder or path == folder or path.startswith(folder.rstrip("/") + "/")


def folder_of(path: str, roots: list[str]) -> str:
    """The library folder a file belongs to: the first folder below its media root, or the root itself."""
    for root in sorted((r.rstrip("/") for r in roots), key=len, reverse=True):
        if path.startswith(root + "/"):
            first, _, rest = path[len(root) + 1:].partition("/")
            return f"{root}/{first}" if rest else root
    return ""


def library(rows: list[dict], ledger: dict[str, str], waiting: set[str], roots: list[str], folder: str = "") -> dict:
    """The rings. rows: db.catalog(roots). ledger: path -> outcome. waiting: paths of queued and running conversions.

    The names in a ring and their order come from the whole library, so choosing a folder or
    counting by size never moves a name to another colour.
    """
    readable = [r for r in rows if r["traits"]]
    rings = {}
    for ring, trait in KINDS.items():
        name = (lambda r, t=trait: _range(r["traits"].get(t, "unknown"))) if ring == "range" else (lambda r, t=trait: r["traits"].get(t, "unknown"))
        total: dict[str, int] = {}
        for r in readable:
            total[name(r)] = total.get(name(r), 0) + 1
        order = ([n for n in RESOLUTIONS if n in total] + sorted(n for n in total if n not in RESOLUTIONS)) if ring == "resolution" \
            else sorted(total, key=lambda n: (-total[n], n))
        named = order if len(order) <= SLOTS + 1 else order[:SLOTS]   # a single fifth name keeps its name, in the grey of "Other"
        parts = {n: [0, 0] for n in [*named, *(["Other"] if len(order) > len(named) else [])]}
        for r in readable:
            if under(r["path"], folder):
                part = parts[name(r) if name(r) in parts else "Other"]
                part[0] += 1
                part[1] += r["size"]
        rings[ring] = [{"name": n, "files": f, "bytes": b, "slot": i if i < SLOTS else "other"} for i, (n, (f, b)) in enumerate(parts.items())]
    status = {n: [0, 0] for n in STATES}
    inside = [r for r in rows if under(r["path"], folder)]
    for r in inside:
        state = "waiting" if r["path"] in waiting else ledger.get(r["path"], "new")
        part = status[state if state in status else "new"]
        part[0] += 1
        part[1] += r["size"]
    return {"files": len(inside), "bytes": sum(r["size"] for r in inside), "unread": sum(not r["traits"] for r in inside),
            "folders": sorted({f for f in (folder_of(r["path"], roots) for r in rows) if f}),
            "rings": rings, "status": [{"name": n, "files": f, "bytes": b} for n, (f, b) in status.items()]}


def summary(db, folder: str = "") -> dict:
    """What the Statistics page shows about the library, with the state of the scan.

    The grouping is kept for a minute: the page asks every 15 seconds and a library has thousands of rows.
    """
    found = shared(db, "rings\x00" + folder, lambda data: library(
        data["rows"], {path: entry["outcome"] for path, entry in data["ledger"].items()}, data["waiting"], data["roots"], folder))
    scan = testbench.state()
    return {**found, "folder": folder, "scanned_at": db.meta("library_scanned_at", 0.0), "left_out": int(db.meta("library_scan_left_out", 0) or 0),
            "scan_seconds": float(db.meta("library_scan_seconds", 0.0) or 0.0),
            "scan": {"running": bool(scan["running"]), "message": scan["message"] if scan["running"] else "",
                     "probed": scan["probed"], "pool": scan["pool"]}}


def shared(db, name: str, build):
    """A value worked out from the stored library, kept for a minute together with what it was worked out from.

    The rings and the file list behind them (vc/files.py) both come from here, from one reading of
    the catalog, the record of analyzed files and the waiting jobs. A slice and the list it opens
    therefore always show the same count. `build` is given {"rows", "ledger", "waiting", "roots"}.
    """
    now = time.time()
    with _lock:
        data = _cache.get("data")
        if not data or now - data["at"] >= CACHE_SECONDS:
            roots = list(config.MEDIA_ROOTS)
            data = _cache["data"] = {"at": now, "rows": db.catalog(roots), "ledger": db.ledger_rows(), "waiting": db.waiting_paths(),
                                     "roots": roots, "made": {}}
        if name not in data["made"]:
            data["made"][name] = build(data)
        return data["made"][name]


def forget_cache() -> None:
    with _lock:
        _cache.clear()


def _folders(db) -> tuple[list[str], list[str]]:
    usable, left_out = [], []
    for root in config.MEDIA_ROOTS:
        if os.path.isdir(root) and next(iter(scanner.video_files(root, leave_out=scanner.kept_out(db))), None) is not None:
            usable.append(root)
        elif db.catalog([root]):
            left_out.append(root)
    return usable, left_out


def scan_folders(db) -> list[str]:
    """The media folders a library scan may list.

    A scan forgets every known file that it does not find. A media folder that is missing or lists
    no video file while files of it are known (a dataset that is not mounted) is left out, so its
    files stay known, and the log and the Statistics page say so.
    """
    return _folders(db)[0]


def scan_all(db) -> bool:
    """List every media folder and read the header of each new or changed video file. False when a scan is already running."""
    if testbench.state()["running"]:
        return False
    folders, left_out = _folders(db)
    for root in left_out:
        log.warning("Library scan: %s is missing or lists no video file although files of it are known; "
                    "it was left out and its files stay known", quote(root))
    began = time.time()
    if folders:
        testbench.scan(db, folders)
        if testbench.state()["message"].startswith("Scan failed"):
            log.warning("Library scan failed after %s", _took(time.time() - began))
            return True
    took, found = time.time() - began, testbench.state()
    db.set_meta("library_scanned_at", time.time())
    db.set_meta("library_scan_left_out", len(left_out))
    db.set_meta("library_scan_seconds", round(took, 1))
    log.info("Library scan finished in %s: %d video file(s) in %d media folder(s), %d header(s) read now", _took(took),
             found["files"] if folders else 0, len(folders), found["pool"] if folders else 0)
    forget_cache()
    return True


def _took(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60} s" if seconds < 3600 else f"{seconds // 3600} h {seconds % 3600 // 60} min"


def start_scan(db) -> bool:
    """Run a library scan in the background. False when one is already running."""
    if testbench.state()["running"]:
        return False
    threading.Thread(target=scan_all, name="vc-library-scan", daemon=True, args=(db,)).start()
    return True


def due(db, now: float | None = None) -> bool:
    """Whether the daily scan should start: none finished in the last day, the app has been up a few minutes, none is running."""
    now = time.time() if now is None else now
    if now - _started < FIRST_SCAN_AFTER or testbench.state()["running"]:
        return False
    return now - float(db.meta("library_scanned_at", 0.0) or 0.0) >= SCAN_EVERY


def refresh_file(db, path: str, was: str = "") -> None:
    """Read one file's header again, after a conversion has put a new file in its place. Never raises.

    `was` is the source's path: when the new file has another name and the source is gone, its row goes too.
    """
    try:
        if was and was != path and not os.path.exists(was):
            db.catalog_forget([was])
            forget_cache()
        if not path or not any(under(path, root) for root in config.MEDIA_ROOTS):
            return
        stat = os.stat(path)
        try:
            info = probe(path)
        except Exception:
            info = None
        db.catalog_put([testbench._row(path, stat.st_size, stat.st_mtime, info)])
        forget_cache()
    except Exception as exc:
        log.info("Catalog: %s could not be read again after its conversion: %r", quote(path), exc)
