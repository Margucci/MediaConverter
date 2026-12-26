"""Storage locations: the folders mounted into the container, and what each one is for.

A location is a media folder named in VC_MEDIA_ROOTS or a mount point that holds real storage.
Each has a role:

- "library": files there are converted, watched, health checked and counted in Statistics.
  Nothing is ever deleted there on request.
- "storage": files there can be browsed, downloaded and deleted. Nothing there is scanned or
  converted.
- "" (not chosen yet): the location can only be browsed.

Two roles are set by themselves: the media folders of VC_MEDIA_ROOTS are library, and the mount
that holds the output folder or the backup folder is storage. Every other location has no role
until an Admin chooses one. The app never guesses, because the two roles allow opposite things.

`config.MEDIA_ROOTS` stays the one list of library folders that the rest of the app reads. It is
changed in place here (`apply`), so every module that holds a reference follows.
"""
from __future__ import annotations

import os
import shutil

from . import config, folders

ROLES = ("library", "storage")
META = "locations"       # db.meta key: {path: role} as chosen by an Admin
_added: list[str] = []   # library folders in config.MEDIA_ROOTS that come from a choice, not from VC_MEDIA_ROOTS


def _inside(path: str, folder: str) -> bool:
    return bool(folder) and (path == folder or path.startswith(folder.rstrip("/") + "/"))


def given() -> list[str]:
    """The media folders named in VC_MEDIA_ROOTS: library by themselves, and not changeable in the app."""
    return [os.path.realpath(r) for r in config.MEDIA_ROOTS if r and r not in _added]


def mounted(settings: dict) -> list[str]:
    """Every folder that is a location: mounted storage (nested mounts under their parent) and the given media folders."""
    return folders.storage_roots([settings.get("output_dir", ""), settings.get("backup_dir", "")])


def listing(db, settings: dict | None = None) -> list[dict]:
    """Every location with its role: [{"path", "role", "fixed", "why", "free", "total"}], by path."""
    settings = settings or db.settings()
    chosen = db.meta(META, {}) or {}
    library = given()
    found = set(mounted(settings)) | {r for r in library if os.path.isdir(r)}
    places = [os.path.realpath(p) for p in (settings.get("output_dir", ""), settings.get("backup_dir", "")) if p]
    out = []
    for path in sorted(found):
        if path in library:
            role, fixed, why = "library", True, "Named as a media folder in the container's settings (VC_MEDIA_ROOTS)."
        elif chosen.get(path) == "library":
            role, fixed, why = "library", False, ""
        elif any(_inside(p, path) for p in places):
            role, fixed, why = "storage", True, "Holds the output folder or the backup folder."
        elif chosen.get(path) in ROLES:
            role, fixed, why = chosen[path], False, ""
        else:
            role, fixed, why = "", False, "No role chosen yet: it can only be browsed."
        entry = {"path": path, "role": role, "fixed": fixed, "why": why, "free": None, "total": None}
        try:
            usage = shutil.disk_usage(path)
            entry.update(free=usage.free, total=usage.total)
        except OSError:
            pass
        out.append(entry)
    return out


def apply(db) -> None:
    """Bring `config.MEDIA_ROOTS` in step with the roles: the given media folders, then every location chosen as library."""
    base = [r for r in config.MEDIA_ROOTS if r not in _added]
    known = {os.path.realpath(r) for r in base}
    chosen = [e["path"] for e in listing(db) if e["role"] == "library" and not e["fixed"] and e["path"] not in known]
    _added[:] = chosen
    config.MEDIA_ROOTS[:] = base + chosen


def where(path: str, places: list[dict]) -> dict | None:
    """The location a real path lies in: the deepest one, so a media folder inside a larger mount keeps its own role."""
    best = None
    for entry in places:
        if _inside(path, entry["path"]) and (best is None or len(entry["path"]) > len(best["path"])):
            best = entry
    return best


def in_library(path: str) -> bool:
    """Whether a real path is a library folder, lies in one, or holds one. Nothing on such a path is ever deleted on request."""
    return any(_inside(path, root) or _inside(root, path) for root in (os.path.realpath(r) for r in config.MEDIA_ROOTS if r))


def choose(db, path: str, role: str, in_use=lambda folder: "") -> list[dict]:
    """Give a location its role. ValueError says why it cannot be done.

    `in_use(folder)` returns why a library location cannot be taken out of the library right now
    ("" when it can): its watch folders and queued files would be left pointing at storage.
    """
    if role not in ROLES:
        raise ValueError("The role must be library or storage.")
    places = listing(db)
    entry = next((e for e in places if e["path"] == path), None)
    if entry is None:
        raise ValueError("That folder is not a location mounted into the container.")
    if entry["fixed"]:
        raise ValueError(f"The role of {path} is set by itself and cannot be changed here. {entry['why']}")
    if entry["role"] == "library" and role != "library":
        busy = in_use(path)
        if busy:
            raise ValueError(busy)
    chosen = dict(db.meta(META, {}) or {})
    chosen[path] = role
    db.set_meta(META, chosen)
    apply(db)
    return listing(db)
