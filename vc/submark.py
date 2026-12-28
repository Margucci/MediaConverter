"""One-time list: converted files whose first subtitle track may carry a "default" mark the original did not have.

Up to version 0.14.0 a conversion left the track marks to the ffmpeg program, which marks the first
subtitle track as default when an output has two or more and none is marked. A player then shows that
subtitle unasked. From 0.15.0 every mark is written as the source has it (probe.disposition_args) and
checked afterwards, so no new file is affected. This module finds the files written before, lists them
on the Issues page and clears the mark in place, without encoding anything again.

TO BE REMOVED AGAIN, in the build after the one that follows 0.15.0, once the list has been dealt with:
this file, its routes in vc/api.py (the block "/api/submark"), the two lines in the lifespan and in
/api/status there, the block "subtitle default mark" in web/app.js with its call in viewIssues, the
tests tests/test_subtitle_mark_*.py, and MKVToolNix in the Dockerfile and the workflow if nothing else
uses it by then. AGENTS.md has the same list.

A file is a candidate when it carries this app's tag (probe.TAG_MARKER) with a version up to 0.14.0, has
two or more subtitle tracks, and its first subtitle track is marked default while no other is. That is
also what a source looks like that marked its first subtitle itself, so an entry says "may be affected"
unless the original is still in the backup folder: then the original decides (first subtitle not marked
there: the mark is wrong; marked there: the file is right and is not listed).

Candidates come from the library scan (the tag is stored per file as `converted_by`) and from one walk
of the output folder, which the scan never reads. Nothing in a file changes without a click.
"""
from __future__ import annotations

import hashlib
import os
import threading
import time

from . import config, tools
from .log import log
from .probe import probe
from .redact import quote

META = "submark"                       # {"at": when the search ended, "items": [...]}
LAST_AFFECTED = (0, 14, 0)
TOOL = "mkvpropedit"
WAIT_FOR_SCAN = 2 * 3600               # the search waits this long for the first library scan, then looks at the output folder alone

_guard = threading.Lock()              # the list is read and written under it; one file is changed at a time
_state = {"searching": False, "checked": 0, "of": 0}
_stop = threading.Event()              # set when the app stops, so a search that still waits for the scan ends


def key_of(path: str) -> str:
    return hashlib.blake2b(path.encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()


def affected_version(tag: str) -> bool:
    """Whether a file with this VC_VERSION tag was written before the marks were set outright."""
    try:
        return tuple(int(part) for part in tag.strip().split(".")[:3]) <= LAST_AFFECTED
    except ValueError:
        return False


def _first_only(subtitles: list[dict]) -> bool:
    marked = ["default" in (s.get("flags") or "").split(",") for s in subtitles]
    return len(marked) >= 2 and marked[0] and not any(marked[1:])


def look(db, path: str) -> dict | None:
    """The list entry for one file, or None when it is not a candidate (or cannot be read)."""
    try:
        info, stat = probe(path), os.stat(path)
    except Exception:
        return None
    if not affected_version(info.converted_by) or "matroska" not in (info.container or "") or not _first_only(info.subtitles):
        return None
    known = "maybe"
    for backup in db.backups_of(path):          # the original, while it is still in the backup folder
        try:
            original = probe(backup)
        except Exception:
            continue
        if len(original.subtitles) != len(info.subtitles):
            continue
        if "default" in (original.subtitles[0].get("flags") or "").split(","):
            return None                         # the original marks its first subtitle itself: this file is right
        known = "original"
        break
    return {"key": key_of(path), "path": path, "tracks": len(info.subtitles), "known": known,
            "forced": "forced" in (info.subtitles[0].get("flags") or "").split(","), "version": info.converted_by, "written": stat.st_mtime}


def candidates(db) -> list[str]:
    """Files that carry this app's tag from an affected version: from the library scan, and from one walk of the output folder."""
    paths = {r["path"] for r in db.catalog(list(config.MEDIA_ROOTS)) if affected_version(str((r.get("facts") or {}).get("converted_by") or ""))}
    settings = db.settings()
    out, backup = settings.get("output_dir") or "", settings.get("backup_dir") or ""
    if out and os.path.isdir(out) and not any(out == root or out.startswith(root.rstrip("/") + "/") for root in config.MEDIA_ROOTS):
        for folder, names, files in os.walk(out):
            if backup and (folder == backup or folder.startswith(backup.rstrip("/") + "/")):
                names[:] = []                   # originals: they carry no tag of this app
                continue
            paths.update(os.path.join(folder, name) for name in files if name.lower().endswith(".mkv"))
    return sorted(paths)


def search(db) -> list[dict]:
    """Look at every candidate once and store the list. Returns it."""
    paths = candidates(db)
    _state.update(searching=True, checked=0, of=len(paths))
    items = []
    try:
        for path in paths:
            entry = look(db, path)
            if entry:
                items.append(entry)
            _state["checked"] += 1
        with _guard:
            db.set_meta(META, {"at": time.time(), "items": items})
    finally:
        _state["searching"] = False
    log.info("Subtitle default mark: %d of %d files converted by version 0.14.0 or older may carry a mark the original did not have",
             len(items), len(paths))
    return items


def start(db) -> bool:
    """Search once per installation, on a thread of its own, after the first library scan. True when a search was started."""
    if db.meta(META) is not None or _state["searching"]:
        return False
    _state["searching"] = True
    _stop.clear()

    def work():
        began = time.time()
        try:
            while not float(db.meta("library_scanned_at", 0.0) or 0.0) and time.time() - began < WAIT_FOR_SCAN:
                if _stop.wait(30):
                    return                     # the app stops: searched at the next start
            search(db)
        except Exception as exc:               # tried again at the next start
            log.warning("Subtitle default mark: the search stopped: %r", exc)
        finally:
            _state["searching"] = False
    threading.Thread(target=work, name="vc-submark", daemon=True).start()
    return True


def stop() -> None:
    _stop.set()


def _items(db) -> list[dict]:
    return list((db.meta(META) or {}).get("items") or [])


def count(db) -> int:
    """How many files are listed: part of the Issues tab's number. One small row is read; asked with every status request."""
    return len(_items(db))


def listing(db) -> dict:
    stored = db.meta(META)
    items = sorted(_items(db), key=lambda i: i["path"].casefold())
    return {"state": "searching" if _state["searching"] else "ready" if stored is not None else "waiting",
            "checked": _state["checked"], "of": _state["of"], "tool": tools.installed(TOOL),
            "items": [{**i, "name": os.path.basename(i["path"]), "folder": os.path.dirname(i["path"])} for i in items]}


def _store(db, items: list[dict]) -> None:
    db.set_meta(META, {**(db.meta(META) or {}), "items": items})


def keep(db, keys: list[str]) -> int:
    """Take entries off the list without touching their files."""
    with _guard:
        items = _items(db)
        left = [i for i in items if i["key"] not in set(keys)]
        _store(db, left)
        return len(items) - len(left)


def clear(db, keys: list[str] | None = None) -> dict:
    """Clear the first subtitle track's default mark in the listed files with these keys.

    Without keys: every listed file whose first subtitle is not also forced (a forced default subtitle is
    more often meant, so those are cleared one by one only). A file that has changed since the search is
    looked at again and leaves the list when the mark is no longer there. A file in work is left for later.
    Returns {"cleared", "gone", "failed": [{"name", "reason"}], "left"}.
    """
    if not tools.installed(TOOL):
        raise RuntimeError(f"{TOOL} is not installed in this container, so no mark can be cleared here.")
    result = {"cleared": 0, "gone": 0, "failed": []}
    with _guard:
        items = _items(db)
        wanted = [i for i in items if (i["key"] in keys if keys is not None else not i["forced"])]
        busy = db.busy_paths()
        for item in wanted:
            path, name = item["path"], os.path.basename(item["path"])
            if path in busy:
                result["failed"].append({"name": name, "reason": "the file is in the queue or in work; try again when it is done"})
                continue
            if look(db, path) is None:          # deleted, replaced or already cleared by other means
                items = [i for i in items if i["key"] != item["key"]]
                result["gone"] += 1
                continue
            try:
                tools.run([TOOL, path, "--edit", "track:s1", "--set", "flag-default=0"], timeout=900)
                after = probe(path)
                if "default" in (after.subtitles[0].get("flags") or "").split(",") or len(after.subtitles) != item["tracks"]:
                    raise RuntimeError("the mark is still there after the change")
            except Exception as exc:
                reason = (getattr(exc, "stderr", "") or str(exc)).strip().splitlines()
                result["failed"].append({"name": name, "reason": (reason[-1] if reason else type(exc).__name__)[:200]})
                log.warning("Subtitle default mark: could not clear it in %s: %r", quote(path), exc)
                continue
            db.output_changed(path)             # the records know the file by its size and time
            _refresh(db, path)
            items = [i for i in items if i["key"] != item["key"]]
            result["cleared"] += 1
            log.info("Subtitle default mark cleared in %s (first of %d subtitle tracks; nothing was encoded again)", quote(path), item["tracks"])
        _store(db, items)
    return {**result, "left": len(items)}


def _refresh(db, path: str) -> None:
    from . import catalog                       # the library scan's row of this file: its size and time changed
    catalog.refresh_file(db, path)
