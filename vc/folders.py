"""The folders the app writes into: the output folder and the backup folder.

Three rules live here, for every place that writes outside the temp folder:
- A folder that should be on the owner's storage must be there. A path that exists only inside
  the container (a dataset that is not mounted, a mistyped path) would take the files and lose
  them when the container is recreated: `problem()` says so before anything is written.
- A file that is already there is never overwritten by another file: `free_name()` finds a name
  beside it, and `pipeline` refuses an output whose name belongs to another file.
- A folder the app creates looks like the media folder it stands for: `make()` gives each new
  level the owner and permissions of the matching level of the source, so other programs that
  can read the library can read the outputs and backups too.
"""
from __future__ import annotations

import os

from . import config


def in_container() -> bool:
    """Whether the app runs in a container, where "/" is a layer that is thrown away with it."""
    return bool(os.environ.get("VC_CONTAINER")) or os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")


def on_container_storage(path: str) -> bool:
    """Whether `path` lies on the container's own layer: the same device as "/". Mounted storage has a device of its own."""
    return in_container() and os.stat(path).st_dev == os.stat("/").st_dev


def problem(path: str, what: str, create: bool = False) -> str:
    """Why `path` cannot be used as the output or backup folder ("" when it can). `what` names it in the sentence.

    The backup folder must exist: a backup folder that is missing usually means storage that is
    not there, and originals must not go anywhere else. With `create` (the output folder) a
    folder that does not exist yet passes when it can be created on mounted storage: the test is
    then made on the nearest folder above it that exists.
    """
    if not path or not os.path.isabs(path):
        return f"The {what} is not set to a full path."
    there = path
    if create and not os.path.lexists(path):
        while not os.path.lexists(there) and os.path.dirname(there) != there:
            there = os.path.dirname(there)
    if not os.path.isdir(there):
        return f"The {what} ({path}) does not exist. Create it on your storage, or mount it into the container."
    if not os.access(there, os.W_OK | os.X_OK):
        return f"The {what} ({path}) cannot be written to."
    real = os.path.realpath(path)
    for root in (os.path.realpath(r) for r in config.MEDIA_ROOTS if r):
        if root == real or root.startswith(real.rstrip("/") + "/"):
            # Files are placed below it as they lie below the media folder, so here they would land on the originals.
            return f"The {what} ({path}) is a media folder or holds one. Use a folder of its own; it may lie inside a media folder."
    try:
        if on_container_storage(there):
            return (f"The {what} ({path}) is inside the container and not on mounted storage, "
                    "so files written there would be lost when the container is recreated.")
    except OSError as exc:
        return f"The {what} cannot be read ({exc.strerror or exc})."
    return ""


def below_media(path: str) -> str:
    """The path below its media folder: "Shows/Night Train/Episode 01.mkv". "" for a path outside every media folder.

    With several media folders the folder's own name leads, so the same path in two of them stays apart.
    """
    roots = sorted((r.rstrip("/") for r in config.MEDIA_ROOTS if r), key=len, reverse=True)
    for root in roots:
        if path.startswith(root + "/"):
            rel = path[len(root) + 1:]
            return os.path.join(os.path.basename(root), rel) if len(roots) > 1 else rel
    return ""


def free_name(path: str) -> str:
    """`path` when nothing is there, otherwise the same name with a number: "Night Train (2).mkv"."""
    if not os.path.lexists(path):
        return path
    stem, ext = os.path.splitext(path)
    number = 2
    while os.path.lexists(f"{stem} ({number}){ext}"):
        number += 1
    return f"{stem} ({number}){ext}"


def make(path: str, like: str = "") -> None:
    """Create the folder `path` with every missing level above it.

    Each new level takes the owner and permissions of the matching level of `like` (the source's
    folder, walked upward in step), and of the nearest existing folder where there is none. A
    change the storage refuses (a dataset with access lists) is not an error.
    """
    missing = []
    here, model = os.path.abspath(path), os.path.abspath(like) if like else ""
    while here and not os.path.isdir(here):
        missing.append((here, model))
        parent = os.path.dirname(here)
        if parent == here:
            break
        here, model = parent, os.path.dirname(model) if model and model != "/" else ""
    for folder, model in reversed(missing):
        try:
            os.mkdir(folder)
        except FileExistsError:
            continue
        try:
            st = os.stat(model if model and os.path.isdir(model) else os.path.dirname(folder))
            os.chmod(folder, st.st_mode & 0o7777)
            os.chown(folder, st.st_uid, st.st_gid)
        except OSError:
            pass


# the folder picker in Settings ------------------------------------------------------------------------
# Filesystems that are not storage, and places in a container that are never a folder for media.
_NOT_STORAGE = {"proc", "sysfs", "tmpfs", "devtmpfs", "devpts", "mqueue", "overlay", "shm", "cgroup", "cgroup2", "nsfs", "tracefs",
                "debugfs", "securityfs", "pstore", "bpf", "configfs", "fusectl", "hugetlbfs", "autofs", "binfmt_misc", "ramfs", "squashfs"}
_NOT_OFFERED = ("/proc", "/sys", "/dev", "/run", "/etc", "/tmp", "/usr", "/var", "/boot")


def mount_points(lines) -> set[str]:
    """The mount points in a mountinfo listing that hold real storage and are not part of the system."""
    found = set()
    for line in lines:
        before, _, after = line.partition(" - ")
        try:
            point, kind = before.split()[4].replace("\\040", " "), after.split()[0]
        except IndexError:
            continue
        if kind in _NOT_STORAGE or point == "/" or any(point == s or point.startswith(s + "/") for s in _NOT_OFFERED):
            continue
        found.add(point)
    return found


def storage_roots(extra=()) -> list[str]:
    """Where the folder picker starts: the storage mounted into the container.

    In a container these are the mount points that hold real storage (the app's own data folder
    is left out). Outside one, where every folder is on real storage, the media folders and the
    folders already in use (`extra`) stand in. Nested mounts are listed under their parent.
    """
    found = set()
    if in_container():
        try:
            with open("/proc/self/mountinfo") as fh:
                found.update(mount_points(fh))
        except OSError:
            pass
    else:
        found.update(os.path.realpath(p) for p in extra if p)
    found.update(os.path.realpath(r) for r in config.MEDIA_ROOTS if r)
    data = os.path.realpath(config.DATA_DIR)
    usable = sorted(p for p in found if os.path.isdir(p) and not (p == data or p.startswith(data.rstrip("/") + "/")))
    return [p for p in usable if not any(p != q and p.startswith(q.rstrip("/") + "/") for q in usable)]


def listing(path: str, roots: list[str]) -> dict | None:
    """The folders inside `path`, by name. None when `path` is not a folder inside one of the roots.

    Only folder names are given: no files, no sizes, nothing hidden, and no link that leads out of the roots.
    """
    real = os.path.realpath(path)
    inside = lambda p: any(p == r or p.startswith(r.rstrip("/") + "/") for r in roots)  # noqa: E731
    if not inside(real) or not os.path.isdir(real):
        return None
    entries = []
    try:
        with os.scandir(real) as it:
            for e in it:
                try:
                    if e.name.startswith(".") or not e.is_dir() or (e.is_symlink() and not inside(os.path.realpath(e.path))):
                        continue
                except OSError:
                    continue
                entries.append({"name": e.name, "path": os.path.join(real, e.name)})
    except OSError:
        return None
    entries.sort(key=lambda x: x["name"].lower())
    return {"path": real, "parent": "" if real in roots else os.path.dirname(real), "entries": entries}
