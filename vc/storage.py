"""Files in storage: browsing with sizes, deleting, downloading, putting an original back, cleaning up backups, low space.

This is the one module that removes files because a person asked or because they are old. Its rules:

- A delete on request stays inside a location with the role "storage" (vc/locations.py), never
  on a path that is a library folder, lies in one or holds one, and never the app's own data.
  The one exception is a job's own original in the backup folder (`delete_original`), which the
  job's record names: the backup folder may lie inside a media folder.
- A path is resolved through links up to its last part, and that last part is removed as what it
  is: a link is removed as a link, never followed.
- Nothing is removed while it is in work (a temp file of a running job in the tree, a file open
  in the side-by-side player, a file being put back).
- The automatic clean-up deletes only originals the app itself backed up (the `backups` table),
  only while the file is still the one it put there (size and time) and only while the converted
  file is still in place, so it never removes the last copy.
- `restore` copies the original back before anything is removed: at every moment the original
  exists whole either in the backup folder or in the library.

Every file removed is written to the log.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import threading
import time

from . import __version__, config, locations
from .log import log
from .redact import quote

GIB = 1024 ** 3
SIZE_BUDGET = 2.0        # seconds one listing may spend adding up folders; the rest show no size
SIZE_KEEP = 20.0         # seconds a folder's total is reused
_TEMP = re.compile(r"^\..*\.(\d+)\.vcpart$")   # pipeline.temp_name: the temp file of job N
_sizes: dict[str, tuple[float, int, int]] = {}
_lock = threading.Lock()
_restores: dict[int, dict] = {}   # job id -> {"state": "copying" | "failed", "done", "size", "error"}


class Refused(Exception):
    """A request this module will not carry out; the message says why."""


def _inside(path: str, folder: str) -> bool:
    return bool(folder) and (path == folder or path.startswith(folder.rstrip("/") + "/"))


def _real(folder: str) -> str:
    return os.path.realpath(folder) if folder else ""


# sizes ------------------------------------------------------------------------------------------------
def tree(path: str, running=()) -> tuple[int, int, bool]:
    """(bytes, files, in work) of a file or folder tree. Links are counted as links and never followed."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0, 0, False
    if not stat.S_ISDIR(st.st_mode):
        found = _TEMP.match(os.path.basename(path))
        return st.st_size, 1, bool(found and int(found.group(1)) in running)
    total = files = 0
    busy = False
    stack = [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                            continue
                        total += e.stat(follow_symlinks=False).st_size
                        files += 1
                        found = _TEMP.match(e.name)
                        busy = busy or bool(found and int(found.group(1)) in running)
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files, busy


def _folder_size(path: str, deadline: float) -> tuple[int, int] | None:
    now = time.monotonic()
    with _lock:
        kept = _sizes.get(path)
    if kept and now - kept[0] < SIZE_KEEP:
        return kept[1], kept[2]
    if now > deadline:
        return None
    size, files, _ = tree(path)
    with _lock:
        _sizes[path] = (time.monotonic(), size, files)
        if len(_sizes) > 5000:
            for key in sorted(_sizes, key=lambda k: _sizes[k][0])[:2500]:
                _sizes.pop(key, None)
    return size, files


def forget_sizes() -> None:
    with _lock:
        _sizes.clear()


def listing(real: str, place: dict) -> dict:
    """One folder of a location that is not library: every file and folder, folders with the total below them."""
    entries, deadline = [], time.monotonic() + SIZE_BUDGET
    total = files = 0
    with os.scandir(real) as it:
        found = sorted(it, key=lambda e: e.name.lower())
    for e in found:
        if e.name.startswith("."):
            continue
        try:
            link = e.is_symlink()
            # A link is listed only when what it points at is in this location too.
            if link and not _inside(os.path.realpath(e.path), place["path"]):
                continue
            if e.is_dir():
                size = None if link else _folder_size(e.path, deadline)
                entries.append({"name": e.name, "path": e.path, "dir": True, "size": size[0] if size else None, "files": size[1] if size else None})
                if size:
                    total, files = total + size[0], files + size[1]
            else:
                size = e.stat().st_size
                entries.append({"name": e.name, "path": e.path, "dir": False, "size": size})
                total, files = total + size, files + 1
        except OSError:
            continue  # a broken link, or a file that vanished while the folder was read
    entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    complete = all(x["size"] is not None for x in entries)
    return {"entries": entries, "total": {"bytes": total, "files": files, "complete": complete}}


# what is in work --------------------------------------------------------------------------------------
def _busy_files(player_files=()) -> set[str]:
    with _lock:
        held = {p for r in _restores.values() if r.get("state") == "copying" for p in r.get("paths", ())}
    return held | {os.path.realpath(p) for p in player_files}


def _touches(target: str, files: set[str]) -> bool:
    return any(_inside(f, target) for f in files)


# deleting on request ----------------------------------------------------------------------------------
def _target(path: str, places: list[dict], settings: dict, backup_ok: bool = False) -> str:
    """The path that would be removed, or Refused. Resolved through links up to its last part."""
    if not isinstance(path, str) or not path or "\x00" in path or len(path) > 4096 or not os.path.isabs(path):
        raise Refused("not a usable path")
    name = os.path.basename(path.rstrip("/"))
    if name in ("", ".", ".."):
        raise Refused("not a usable path")
    target = os.path.join(os.path.realpath(os.path.dirname(path.rstrip("/"))), name)
    if not os.path.lexists(target):
        raise Refused("it is no longer there")
    backup, output, data = _real(settings.get("backup_dir", "")), _real(settings.get("output_dir", "")), os.path.realpath(config.DATA_DIR)
    if _inside(target, data) or _inside(data, target) or _inside(os.path.realpath(config.TEMP_DIR), target):
        raise Refused("it is part of the app's own data")
    place = locations.where(target, places)
    in_backup = bool(backup) and _inside(target, backup) and target != backup
    if backup_ok and in_backup:
        pass  # a job's own original in the backup folder, wherever that folder lies
    else:
        if place is None:
            raise Refused("it is outside the locations mounted into the container")
        if place["role"] != "storage":
            raise Refused("files can only be deleted in a location with the role Storage" if place["role"] else
                          f"no role has been chosen for {place['path']} yet, so nothing can be deleted there")
        if locations.in_library(target):
            raise Refused("it is part of the media library")
        if target == place["path"]:
            raise Refused("a whole location cannot be deleted")
    for folder, what in ((backup, "backup folder"), (output, "output folder")):
        if folder and _inside(folder, target):
            raise Refused(f"it is the {what} or holds it; open it and delete what is inside")
    return target


def _prune(folder: str, stops: list[str]) -> None:
    """Remove `folder` and the folders above it while they are empty, stopping below every folder in `stops`."""
    while folder and not any(folder == s or _inside(s, folder) for s in stops if s):
        try:
            os.rmdir(folder)
        except OSError:
            return
        log.info("Storage: removed the empty folder %s", quote(folder))
        folder = os.path.dirname(folder)


def _stops(target: str, places: list[dict], settings: dict) -> list[str]:
    place = locations.where(target, places)
    return [place["path"] if place else os.path.dirname(target), _real(settings.get("backup_dir", "")),
            _real(settings.get("output_dir", "")), *(os.path.realpath(r) for r in config.MEDIA_ROOTS if r)]


def _note_deleted(db, target: str) -> None:
    """Tell the records that the backups at or below `target` are gone: the jobs say so, and the clean-up forgets them."""
    rows = db.backups_at(target)
    for row in rows:
        job = db.get_job(row["job"]) if row.get("job") else None
        placed = (job or {}).get("detail", {}).get("original") or {}
        if job and placed.get("path") == row["path"]:
            job["detail"]["original"] = {**placed, "deleted": time.time()}
            db.update_job(job["id"], detail=job["detail"])
    db.backup_forget([r["path"] for r in rows])


def delete(db, paths: list[str], settings: dict, places: list[dict], who: str, running=(), player_files=(),
           confirm: bool = False, backup_ok: bool = False) -> dict:
    """Delete files and folders in storage. Without `confirm` nothing is removed: the answer says what would be.

    Returns {"files", "bytes", "refused": [{"path", "reason"}], "deleted": bool}. A path that cannot
    be deleted is left out with its reason and the rest goes ahead.
    """
    busy = _busy_files(player_files)
    todo, refused = [], []
    for path in paths:
        try:
            target = _target(path, places, settings, backup_ok)
            size, files, in_work = tree(target, set(running))
            if in_work or _touches(target, busy):
                raise Refused("a file there is in work or open in the player")
            todo.append((target, size, files))
        except Refused as exc:
            refused.append({"path": path, "reason": str(exc)})
    # A folder and something inside it, both ticked: the folder covers it.
    todo = [t for t in todo if not any(o[0] != t[0] and _inside(t[0], o[0]) for o in todo)]
    answer = {"files": sum(t[2] for t in todo), "bytes": sum(t[1] for t in todo), "refused": refused, "deleted": False}
    if not confirm:
        return answer
    done_files = done_bytes = 0
    for target, size, files in todo:
        try:
            if os.path.isdir(target) and not os.path.islink(target):
                shutil.rmtree(target)
            else:
                os.remove(target)
        except OSError as exc:
            refused.append({"path": target, "reason": f"it could not be removed ({exc.strerror or exc})"})
            log.warning("Storage: %s could not be deleted for %s: %s", quote(target), who, exc)
            continue
        done_files, done_bytes = done_files + files, done_bytes + size
        log.info("Storage: %s deleted %s on request (%d file(s), %d bytes)", who, quote(target), files, size)
        _note_deleted(db, target)
        _prune(os.path.dirname(target), _stops(target, places, settings))
    forget_sizes()
    return {"files": done_files, "bytes": done_bytes, "refused": refused, "deleted": True}


# a job's original ---------------------------------------------------------------------------------------
def original(job: dict, settings: dict, places: list[dict]) -> dict:
    """Where a finished conversion's original is, for the details window.

    state: "backup" (in the backup folder or in storage: it can be downloaded, deleted or put
    back), "restoring", "library" (output-folder mode: the original is the library file, which
    is never deleted here), "deleted", "restored", "gone" (no longer where the job left it) or
    "none" (nothing was kept, or not a finished conversion).
    """
    detail = job.get("detail") or {}
    placed = detail.get("original")
    if job.get("status") != "done" or job.get("kind") != "convert" or not placed:
        return {"state": "none"}
    with _lock:
        running = dict(_restores.get(job["id"]) or {})
    if running.get("state") == "copying":
        return {"state": "restoring", "done": running.get("done", 0), "size": running.get("size", 0)}
    failed = {"restore_error": running["error"]} if running.get("state") == "failed" else {}
    if placed.get("restored"):
        return {"state": "restored", "when": placed["restored"]}
    if placed.get("deleted"):
        return {"state": "deleted", "when": placed["deleted"]}
    if not placed.get("replaced"):
        return {"state": "library"}
    path = placed.get("path") or ""
    if not path:
        return {"state": "none"}
    try:
        st = os.stat(path)
    except OSError:
        return {"state": "gone", **failed}
    real = os.path.realpath(path)
    place = locations.where(real, places)
    backup = _real(settings.get("backup_dir", ""))
    if not stat.S_ISREG(st.st_mode) or not (_inside(real, backup) or (place and place["role"] == "storage" and not locations.in_library(real))):
        return {"state": "gone", **failed}
    return {"state": "backup", "path": real, "size": st.st_size, **failed}


def _backup_of(job: dict, settings: dict, places: list[dict]) -> dict:
    found = original(job, settings, places)
    if found["state"] != "backup":
        raise Refused({"library": "The original of this file is the library file itself; it is not deleted or moved from here.",
                       "deleted": "The original was already deleted.", "restored": "The original was already put back.",
                       "restoring": "The original is being put back right now.",
                       "gone": "The original is no longer in the backup folder."}.get(found["state"], "No original was kept for this file."))
    return found


def download_path(job: dict, settings: dict, places: list[dict]) -> str:
    return _backup_of(job, settings, places)["path"]


def delete_original(db, job: dict, settings: dict, places: list[dict], who: str, player_files=()) -> dict:
    found = _backup_of(job, settings, places)
    answer = delete(db, [found["path"]], settings, places, who, player_files=player_files, confirm=True, backup_ok=True)
    if answer["refused"]:
        raise Refused(f"The original was not deleted: {answer['refused'][0]['reason']}.")
    # Also where the backups table did not know the file (a record from an older version).
    fresh = db.get_job(job["id"])
    placed = fresh["detail"].get("original") or {}
    if not placed.get("deleted"):
        fresh["detail"]["original"] = {**placed, "deleted": time.time()}
        db.update_job(fresh["id"], detail=fresh["detail"])
    return answer


# putting an original back -------------------------------------------------------------------------------
def _restore_plan(db, job: dict, settings: dict, places: list[dict], player_files=()) -> dict:
    found = _backup_of(job, settings, places)
    backup, source, output = found["path"], job["path"], job.get("output_path") or ""
    if job.get("source_size") and found["size"] != job["source_size"]:
        raise Refused("The file in the backup folder is not the size the original had. Nothing was changed.")
    if not config.in_media_roots(source) or (output and not config.in_media_roots(output)):
        raise Refused("The file's place is no longer inside a media folder. Nothing was changed.")
    if not os.path.isdir(os.path.dirname(source)):
        raise Refused("The folder the original was in no longer exists. Nothing was changed.")
    same = bool(output) and os.path.abspath(output) == os.path.abspath(source)
    there = bool(output) and os.path.lexists(output)
    if there:
        st = os.stat(output)
        if not stat.S_ISREG(st.st_mode) or (job.get("output_size") and st.st_size != job["output_size"]):
            raise Refused("The converted file has changed since this conversion, so it is not removed. Nothing was changed.")
    if not same and os.path.lexists(source):
        raise Refused("Another file now has the original's name in the library. Nothing was changed.")
    waiting = {j["path"] for j in db.list_jobs(["queued", "analyzing", "sampling", "encoding", "verifying", "finalizing"], 100000)}
    if source in waiting or (output and output in waiting):
        raise Refused("The file is in the queue or in work. Remove it from the queue first.")
    busy = _busy_files(player_files)
    if {os.path.realpath(backup), os.path.realpath(source), os.path.realpath(output or source)} & busy:
        raise Refused("The file is open in the side-by-side player or is being put back already.")
    try:
        if shutil.disk_usage(os.path.dirname(source)).free < found["size"] + 64 * 1024 * 1024:
            raise Refused("There is not enough free space in the library folder to copy the original back. Nothing was changed.")
    except OSError:
        pass
    return {"backup": backup, "source": source, "output": output if there else "", "same": same, "size": found["size"]}


def _copy(src: str, dest: str, progress) -> None:
    """Copy a whole file with its times and permissions, and have it written out before returning."""
    done = 0
    with open(src, "rb") as fin, open(dest, "xb") as fout:
        while True:
            block = fin.read(8 * 1024 * 1024)
            if not block:
                break
            fout.write(block)
            done += len(block)
            progress(done)
        fout.flush()
        os.fsync(fout.fileno())
    st = os.stat(src)
    shutil.copystat(src, dest)
    try:
        os.chown(dest, st.st_uid, st.st_gid)
    except OSError:
        pass


def _restore_now(db, job: dict, plan: dict, settings: dict, places: list[dict], who: str, state: dict) -> None:
    backup, source, output = plan["backup"], plan["source"], plan["output"]
    temp = os.path.join(os.path.dirname(source), f".{os.path.basename(source)}.{job['id']}.vcrestore")
    log.info("Job %d: %s puts the original back from %s to %s", job["id"], who, quote(backup), quote(source))
    # 1. A whole copy beside its place. Until it is complete and in place, nothing else is touched.
    if os.path.lexists(temp):
        os.remove(temp)
    try:
        _copy(backup, temp, lambda done: state.update(done=done))
        if os.stat(temp).st_size != plan["size"]:
            raise OSError("the copy is not the size of the original")
        # 2. Into place. Over the converted file in one step when both have the same name; otherwise
        #    only onto a free name, and the converted file goes after the original is there.
        if plan["same"]:
            os.replace(temp, source)
        else:
            try:
                os.link(temp, source)   # refuses a name that is taken, which a rename would not
            except FileExistsError:
                raise
            except OSError:             # storage without hard links
                _rename_free(temp, source)
            if os.path.lexists(temp):
                os.remove(temp)
    except BaseException:
        try:
            if os.path.lexists(temp):
                os.remove(temp)
        except OSError:
            pass
        raise
    if output and not plan["same"]:
        try:
            os.remove(output)
            log.info("Job %d: removed the converted file %s", job["id"], quote(output))
        except OSError as exc:
            log.warning("Job %d: the original is back, but the converted file %s could not be removed: %s", job["id"], quote(output), exc)
    # 3. The records: not converted again by a watch folder or a plain add, and no saving counted.
    if output and not plan["same"]:
        db.ledger_forget(output)
    db.ledger_put(source, "kept", "The original was put back on request (Restore original). It is converted again only with Convert again.", __version__)
    db.saving_forget(output or source)
    # 4. Only now the backup goes: the original is whole in the library.
    try:
        if os.stat(source).st_size == plan["size"]:
            os.remove(backup)
            _prune(os.path.dirname(backup), _stops(backup, places, settings))
    except OSError as exc:
        log.warning("Job %d: the original is back, but its backup %s could not be removed: %s", job["id"], quote(backup), exc)
    db.backup_forget([backup])
    fresh = db.get_job(job["id"]) or job
    fresh["detail"]["original"] = {"replaced": True, "path": "", "restored": time.time(), "to": source}
    fresh["detail"]["restored"] = fresh["detail"]["original"]["restored"]
    db.update_job(fresh["id"], detail=fresh["detail"])
    forget_sizes()
    log.info("Job %d: the original is back in the library (%d bytes)", job["id"], plan["size"])


def _rename_free(temp: str, dest: str) -> None:
    if os.path.lexists(dest):
        raise FileExistsError(f"{dest} is taken")
    os.rename(temp, dest)


def restore(db, job: dict, settings: dict, places: list[dict], who: str, player_files=(), after=lambda: None, wait: float = 15.0) -> dict:
    """Put a conversion's original back where it was and remove the converted file.

    The copy runs in a thread of its own, because a large file between two datasets takes
    minutes. Returns {"state": "restored"} when it finished within `wait` seconds, otherwise
    {"state": "restoring"}: the details window follows it through `original()`.
    """
    plan = _restore_plan(db, job, settings, places, player_files)
    state = {"state": "copying", "done": 0, "size": plan["size"], "error": "",
             "paths": {os.path.realpath(plan["backup"]), os.path.realpath(plan["source"]), os.path.realpath(plan["output"] or plan["source"])}}
    with _lock:
        if (_restores.get(job["id"]) or {}).get("state") == "copying":
            raise Refused("The original is being put back right now.")
        _restores[job["id"]] = state

    def work():
        try:
            _restore_now(db, job, plan, settings, places, who, state)
            with _lock:
                _restores.pop(job["id"], None)
            after()
        except BaseException as exc:
            log.error("Job %d: the original could not be put back: %s. The backup and the converted file were left as they were.", job["id"], exc)
            state.update(state="failed", error=f"The original could not be put back ({getattr(exc, 'strerror', None) or exc}). "
                                               "The backup and the converted file were left as they were.")

    thread = threading.Thread(target=work, name=f"vc-restore-{job['id']}", daemon=True)
    thread.start()
    thread.join(wait)
    if state["state"] == "failed":
        raise Refused(state["error"])
    return {"state": "restoring" if thread.is_alive() else "restored"}


def restoring() -> bool:
    with _lock:
        return any(r.get("state") == "copying" for r in _restores.values())


# cleaning up old backups --------------------------------------------------------------------------------
def _cleanable(row: dict, settings: dict, places: list[dict]) -> str:
    """"" when this backup may be removed by age, else why not ("gone" when the file is no longer there)."""
    try:
        st = os.lstat(row["path"])
    except OSError:
        return "gone"
    if not stat.S_ISREG(st.st_mode) or st.st_size != row["size"] or abs(st.st_mtime - row["mtime"]) > 2:
        return "the file is not the one that was backed up"
    real = os.path.realpath(row["path"])
    place, backup = locations.where(real, places), _real(settings.get("backup_dir", ""))
    if not (_inside(real, backup) and real != backup) and not (place and place["role"] == "storage" and not locations.in_library(real)):
        return "it is not in the backup folder or in storage"
    if not row.get("output") or not os.path.isfile(row["output"]):
        return "the converted file is no longer in its place, so this may be the only copy"
    return ""


def cleanup_plan(db, settings: dict, places: list[dict], days: float | None = None, now: float | None = None) -> dict:
    """What the clean-up would delete with `days` (the stored setting when not given): {"files", "bytes", "rows", "kept"}."""
    days = float(settings.get("backup_days", 0) if days is None else days)
    plan = {"files": 0, "bytes": 0, "rows": [], "kept": 0, "gone": []}
    if days <= 0:
        return plan
    now = time.time() if now is None else now
    for row in db.backups(before=now - days * 86400):
        why = _cleanable(row, settings, places)
        if why == "gone":
            plan["gone"].append(row["path"])
        elif why:
            plan["kept"] += 1
        else:
            plan["rows"].append(row)
            plan["files"], plan["bytes"] = plan["files"] + 1, plan["bytes"] + row["size"]
    return plan


def clean_up(db, settings: dict, places: list[dict], player_files=(), now: float | None = None) -> dict:
    """Delete the originals the app backed up more than `backup_days` days ago. Off when the setting is 0."""
    now = time.time() if now is None else now
    plan = cleanup_plan(db, settings, places, now=now)
    busy = _busy_files(player_files)
    done = size = 0
    for row in plan["rows"]:
        path = row["path"]
        if os.path.realpath(path) in busy:
            continue
        try:
            os.remove(path)
        except OSError as exc:
            log.warning("Backup clean-up: %s could not be deleted: %s", quote(path), exc)
            continue
        done, size = done + 1, size + row["size"]
        log.info("Backup clean-up: deleted %s (%d bytes), backed up %.0f days ago", quote(path), row["size"], (now - row["made"]) / 86400)
        _note_deleted(db, path)
        _prune(os.path.dirname(path), _stops(path, places, settings))
    db.backup_forget(plan["gone"])
    if done or plan["kept"]:
        log.info("Backup clean-up: %d original(s) deleted (%d bytes); %d older one(s) kept because they could not be checked as safe to delete",
                 done, size, plan["kept"])
        forget_sizes()
    return {"files": done, "bytes": size, "kept": plan["kept"]}


def _device(path: str) -> int:
    return os.stat(path).st_dev


def _free(path: str) -> int:
    return shutil.disk_usage(path).free


# low space ----------------------------------------------------------------------------------------------
def low_space(settings: dict) -> dict | None:
    """The first place the app writes to that has less free space than the limit, or None.

    Checked: the work folder, and in replace mode the media folders (the new file is written
    beside the original) and the backup folder, in output-folder mode the output folder.
    """
    limit = float(settings.get("min_free_gb", 0) or 0) * GIB
    if limit <= 0:
        return None
    if settings.get("output_mode") == "replace":
        wanted = [*config.MEDIA_ROOTS, settings.get("backup_dir", "")]
    else:
        wanted = [settings.get("output_dir", "")]
    seen = set()
    for path in [*wanted, config.TEMP_DIR]:
        while path and not os.path.isdir(path) and os.path.dirname(path) != path:
            path = os.path.dirname(path)
        if not path or not os.path.isdir(path):
            continue
        try:
            device, free = _device(path), _free(path)
        except OSError:
            continue
        if device in seen:
            continue
        seen.add(device)
        if free < limit:
            return {"path": path, "free": free, "limit": int(limit)}
    return None
