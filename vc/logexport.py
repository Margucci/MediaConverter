"""The log export for troubleshooting, for a library of any size.

One export holds: the whole stored application log, every finished file's record in full (newest first),
the files in work in full, the waiting files as a count with the first of them in short form, system facts
and the settings. It is written to disk, never held in memory as a whole, and split into numbered parts
above a set size so that each part can be sent on its own. Every part is a complete zip that can be read
without the others and carries `manifest.json`, which says "part N of M", what every part holds and what
the export counts, so a missing part is noticed.

Layout:  manifest.json                    in every part
         README.txt                       part 1, redacted exports only
         system.json, settings.json       part 1
         logs/<file>                      the stored log, newest file first
         jobs/in-work.json                files in work, in full
         jobs/waiting.json                {"count", "by_kind", "first": [...short records...]}
         jobs/finished-00001.json ...     finished files in full, newest first, FINISHED_PER_FILE to a file
"""
from __future__ import annotations

import json
import os
import platform
import re
import secrets
import shutil
import threading
import time
import zipfile

from . import __version__, about, config, cpu, hardware, log, telemetry
from .db import ACTIVE, FINISHED

PART_BYTES = 20 * 1024 * 1024    # a part is closed once it has reached this size
FINISHED_PER_FILE = 250          # finished files to one jobs/finished-N.json
WAITING_LISTED = 100             # waiting files named in short form; the rest are a count
KEEP_SECONDS = 3600              # a prepared export can be downloaded for this long
TOKEN = re.compile(r"^[0-9a-f]{16}$")

_building = threading.Lock()     # one export is written at a time


def folder() -> str:
    return os.path.join(config.TEMP_DIR, "exports")


def clean(now: float | None = None, everything: bool = False) -> int:
    """Remove prepared exports that are older than KEEP_SECONDS (all of them at start). Returns how many."""
    now, removed = now or time.time(), 0
    try:
        names = os.listdir(folder())
    except OSError:
        return 0
    for name in names:
        path = os.path.join(folder(), name)
        try:
            old = everything or now - os.path.getmtime(path) > KEEP_SECONDS
        except OSError:
            continue
        if old and TOKEN.match(name):
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
    return removed


class _Parts:
    """Writes zip parts one after the other and starts the next when the open one is full."""

    def __init__(self, directory: str, part_bytes: int | None):
        self.directory, self.limit = directory, part_bytes
        self.parts: list[dict] = []
        self._zip: zipfile.ZipFile | None = None
        self._open()

    def _open(self) -> None:
        path = os.path.join(self.directory, f"part-{len(self.parts) + 1}.zip")
        self._zip = zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6)
        self.parts.append({"path": path, "files": []})

    def _room(self) -> None:
        """Start the next part when this one is full. An entry is never cut in two."""
        if self.limit and self.parts[-1]["files"] and self._zip.fp.tell() >= self.limit:
            self._zip.close()
            self._open()

    def text(self, name: str, text: str) -> None:
        self._room()
        self._zip.writestr(name, text)
        self.parts[-1]["files"].append(name)

    def file(self, name: str, path: str) -> None:
        """A file from disk, read in pieces."""
        self._room()
        self._zip.write(path, name)
        self.parts[-1]["files"].append(name)

    def close(self) -> None:
        self._zip.close()


def _short(job: dict) -> dict:
    return {key: job.get(key) for key in ("id", "kind", "path", "root", "created", "place")}


def build(db, redact: bool = False, part_bytes: int | None = PART_BYTES) -> dict:
    """Write an export to its own folder under the temp folder. Returns what `manifest.json` says, plus "id".

    part_bytes None writes one zip whatever its size.
    """
    with _building:
        clean()
        token = secrets.token_hex(8)
        directory = os.path.join(folder(), token)
        os.makedirs(directory, exist_ok=True)
        try:
            return _build(db, redact, part_bytes, token, directory)
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise


def system_facts(db, redact: bool) -> dict:
    """What `system.json` holds, before any redaction: the version, the machine, the tools and the totals."""
    return {"version": __version__, "exported": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "platform": platform.platform(),
            "redacted": redact, "components": about.components(), "encoders": hardware.detect(), "gpus": hardware.gpu_stats(),
            "cpu": telemetry.cpu_facts(), "cpu_limit": cpu.limits(db.settings()).public(),
            "half_steps": hardware.half_step_report(),   # per encoder: whether half a quality step acts, and the sizes that showed it
            "media_roots": list(config.MEDIA_ROOTS), "stats": db.stats(), "ledger": db.ledger_stats()}


def _build(db, redact: bool, part_bytes: int | None, token: str, directory: str) -> dict:
    started, stamp = time.time(), about.stamp()
    system = system_facts(db, redact)
    settings = about.settings_export(db)
    redactor = None
    if redact:
        from .redact import Redactor
        redactor = Redactor(about._user_roots(db))
        system["media_roots"] = [redactor.path(p) for p in config.MEDIA_ROOTS]
        system, settings = redactor.data(system), redactor.data(settings)
    job = redactor.job if redactor else (lambda j: j)

    out = _Parts(directory, part_bytes)
    if redact:
        out.text("README.txt", about.REDACTED_NOTE)
    out.text("system.json", json.dumps(system, indent=2))
    out.text("settings.json", json.dumps(settings, indent=2))

    # The whole stored log, newest file first. Redacted: read oldest first, so a file named when its job
    # started is still known in the files that follow; each file is redacted on its own and written to a
    # scratch file, so only one log file is in memory at a time.
    names = log.files()                                   # newest first
    if redactor:
        from .redact import Accounts, account_names
        known = db.job_paths()                            # jobs whose first lines are no longer in the log
        state: dict = {}
        accounts = Accounts(account_names(db))            # account names and visitor addresses go too; read oldest first,
                                                          # so an account that is gone since is known from its own lines
        scratch = os.path.join(directory, "logs")
        os.makedirs(scratch, exist_ok=True)
        for path in reversed(names):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = accounts.text(redactor.log(f.read(), known, state))
            except OSError:
                continue
            with open(os.path.join(scratch, os.path.basename(path)), "w", encoding="utf-8") as f:
                f.write(text)
        for path in names:
            ready = os.path.join(scratch, os.path.basename(path))
            if os.path.exists(ready):
                out.file("logs/" + os.path.basename(path), ready)
        shutil.rmtree(scratch, ignore_errors=True)
    else:
        for path in names:
            try:
                out.file("logs/" + os.path.basename(path), path)
            except OSError:
                continue
    log_files = sum(name.startswith("logs/") for part in out.parts for name in part["files"])

    in_work = db.list_jobs(list(ACTIVE), 1000, 0)
    out.text("jobs/in-work.json", json.dumps([job(j) for j in in_work], indent=1))
    waiting = db.waiting_counts()
    first = db.list_jobs(["queued"], WAITING_LISTED, 0)
    out.text("jobs/waiting.json", json.dumps({"count": sum(waiting.values()), "by_kind": waiting, "first": [job(_short(j)) for j in first]}, indent=1))

    # Every finished file in full, newest first. The ids are listed once, so files that finish while the
    # export is written neither shift the pages nor appear twice.
    ids = db.finished_ids()
    for n, at in enumerate(range(0, len(ids), FINISHED_PER_FILE), 1):
        rows = db.jobs_by_id(ids[at:at + FINISHED_PER_FILE])
        out.text(f"jobs/finished-{n:05d}.json", json.dumps([job(j) for j in rows], indent=1))
    out.close()

    # Every part gets its final name and the manifest, which needs the number of parts.
    total = len(out.parts)
    base = f"mediaconverter-logs-{'redacted-' if redact else ''}{stamp}"
    parts = [{"part": n, "of": total, "name": base + (f"-part-{n}-of-{total}" if total > 1 else "") + ".zip", "files": p["files"]}
             for n, p in enumerate(out.parts, 1)]
    manifest = {"export": stamp, "version": __version__, "redacted": redact, "parts": total,
                "jobs": {"finished": len(ids), "in_work": len(in_work), "waiting": sum(waiting.values()),
                         "statuses": list(FINISHED)},
                "log_files": log_files, "left_out": "nothing: the whole stored log and every finished file are in this export",
                "contents": [{"part": p["part"], "name": p["name"], "files": p["files"]} for p in parts]}
    for p, written in zip(parts, out.parts):
        with zipfile.ZipFile(written["path"], "a", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps({"part": p["part"], "of": total, "name": p["name"], **manifest}, indent=1))
        os.replace(written["path"], os.path.join(directory, f"{p['part']}.zip"))
        p["bytes"] = os.path.getsize(os.path.join(directory, f"{p['part']}.zip"))
    with open(os.path.join(directory, "parts.json"), "w", encoding="utf-8") as f:
        json.dump([{"part": p["part"], "name": p["name"]} for p in parts], f)
    log.log.info("Log export written: %d part%s, %.1f MB, %d finished files, %d in work, %d waiting, %d log files, %sin %.1f s",
                 total, "" if total == 1 else "s", sum(p["bytes"] for p in parts) / 1e6, len(ids), len(in_work), sum(waiting.values()),
                 log_files, "redacted, " if redact else "", time.time() - started)
    return {"id": token, "redacted": redact, "parts": [{"part": p["part"], "of": total, "name": p["name"], "bytes": p["bytes"]} for p in parts],
            "jobs": manifest["jobs"], "log_files": log_files, "seconds": round(time.time() - started, 1)}


def part(token: str, number: int) -> tuple[str, str] | None:
    """(path on disk, download name) of one part of a prepared export, or None when it is gone."""
    if not TOKEN.match(token or ""):
        return None
    directory = os.path.join(folder(), token)
    try:
        with open(os.path.join(directory, "parts.json"), encoding="utf-8") as f:
            names = {p["part"]: p["name"] for p in json.load(f)}
    except (OSError, ValueError):
        return None
    path = os.path.join(directory, f"{int(number)}.zip")
    return (path, names[number]) if number in names and os.path.isfile(path) else None
