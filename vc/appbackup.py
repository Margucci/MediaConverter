"""App backup: the app's own data in one file, and the way back from it.

A backup is a zip with three kinds of entry:
- `manifest.json`: which version wrote it, when, why, which parts it holds, and a checksum.
- `data.db`: a SQLite snapshot taken with SQLite's online backup, so it is consistent while files
  are converted. A full backup holds every table; an export holds the tables of the chosen parts.
- `logs/…` and `redaction.key`: the log files, and the key that keeps the codes of redacted log
  exports the same after a reinstall (full backups only).

The same file serves the daily backup, "Back up now", the backup before a restore, the backup at the
first start of a new version, and "Export data". Rules that live here:
- Writing happens in a child process (`python -m vc.appbackup make …`), so no page waits for a copy
  of the database. The one exception is the backup before an update, made while the app starts and
  before the database is opened, when no page is served yet.
- A backup gets its name only after it was written completely and read back; a listed file is whole.
- Only files with the app's own name pattern are listed, downloaded or deleted. A request names a
  backup by that name and nothing else; a path is never taken from a request.
- A file to restore from is not trusted, whether uploaded or lying in the backup folder: its entries
  are checked by name and size, its database may hold plain tables and indexes only, and rows are
  copied column by column into the app's own tables. The file's own schema is never used.
- Parts are replaced, never merged. Settings and watch folders, accounts, statistics with the
  learned data, and the record of checked files change at once. History, queue and issues are
  numbered and point at each other, so they are replaced when the container starts next, as is
  everything in a full restore.
- Before any restore the present state is backed up; a restore whose backup fails is refused.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

from . import __version__, config

FORMAT = 1
APP = "MediaConverter"
KINDS = {"daily": "Daily", "manual": "Manual", "restore": "Before restore", "update": "Before update"}
NAME = re.compile(r"^mediaconverter-backup-(\d{8})-(\d{6})-(daily|manual|restore|update)\.zip$")
TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
# The parts a person can choose, in the order the pages show them.
PARTS = ("settings", "accounts", "statistics", "ledger", "history", "logs")
TITLES = {"settings": "Settings and watch folders", "accounts": "Accounts", "statistics": "Statistics and learned data",
          "ledger": "Record of checked files", "history": "History, queue and issues", "logs": "Logs"}
TABLES = {"settings": ("settings", "watch"), "accounts": ("users",), "statistics": ("outcomes", "savings"),
          "ledger": ("ledger",), "history": ("jobs", "issues", "backups"), "logs": ()}
# Notes the app keeps beside the settings (keys with an underscore in front) that belong to a part.
NOTES = {"settings": ("locations",), "statistics": ("stats_since", "learning_since", "outcomes_backfilled")}
AT_RESTART = ("history",)          # replaced when the container starts next
KNOWN_TABLES = {"jobs", "ledger", "savings", "outcomes", "settings", "watch", "issues", "backups", "catalog",
                "users", "sessions", "signin_failures", "sqlite_sequence", "sqlite_stat1"}
UPLOAD_BYTES = 50 * 1024 * 1024    # the largest file the page may send; a larger one is restored from the backup folder
DATA_BYTES = 8 * 1024 ** 3         # the largest database a backup may unpack to
KEEP_PREPARED = 3600.0             # seconds an export or an uploaded or unpacked backup is kept in the temp folder
LAST, GOOD, DAILY_TRY, VERSION_NOTE, RESTORED = "app_backup_last", "app_backup_good", "app_backup_daily_try", "app_version", "app_restore_last"


class Refused(Exception):
    """A backup or a restore that cannot be done, with the reason for the person."""


# places ---------------------------------------------------------------------------------------------
def default_folder() -> str:
    return os.path.join(config.DATA_DIR, "backups")


def folder(settings: dict) -> str:
    """Where backups go: the folder an Admin chose, or the app's own folder."""
    return str(settings.get("app_backup_dir") or "").strip() or default_folder()


def folder_problem(path: str) -> str:
    """Why `path` cannot be the app backup folder; "" when it can. The empty value means the app's own folder."""
    from . import folders
    if not str(path or "").strip():
        return ""
    return folders.problem(path, "app backup folder")


def _ready(path: str) -> None:
    """Make sure the folder is there and can be written to. Only the app's own folder is created."""
    if os.path.realpath(path) == os.path.realpath(default_folder()):
        os.makedirs(path, mode=0o700, exist_ok=True)
    if not os.path.isdir(path):
        raise Refused(f"The app backup folder ({path}) does not exist. Mount it into the container or choose another folder.")
    if not os.access(path, os.W_OK | os.X_OK):
        raise Refused(f"The app backup folder ({path}) cannot be written to.")


def _work(name: str) -> str:
    return os.path.join(config.TEMP_DIR, name)


def _pending_dir() -> str:
    return os.path.join(config.DATA_DIR, "restore")


def _db_path() -> str:
    return os.path.join(config.DATA_DIR, "mediaconverter.db")


def _log_dir() -> str:
    return os.path.join(config.DATA_DIR, "logs")


# the list ---------------------------------------------------------------------------------------------
def _made(name: str) -> float:
    found = NAME.match(name)
    return time.mktime(time.strptime(found.group(1) + found.group(2), "%Y%m%d%H%M%S"))


def listing(path: str) -> list[dict]:
    """The backups in the folder, newest first: only files that carry the app's own name."""
    found = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                match = NAME.match(entry.name)
                try:
                    if not match or not entry.is_file(follow_symlinks=False):
                        continue
                    found.append({"name": entry.name, "made": _made(entry.name), "kind": match.group(3),
                                  "label": KINDS[match.group(3)], "bytes": entry.stat().st_size})
                except (OSError, ValueError):
                    continue
    except OSError:
        return []
    return sorted(found, key=lambda f: (f["made"], f["name"]), reverse=True)


def named(path: str, name: str) -> str:
    """The full path of the backup called `name`; Refused when there is none. The name is the only thing taken from a request."""
    if not isinstance(name, str) or not NAME.match(name) or not any(f["name"] == name for f in listing(path)):
        raise Refused("There is no such backup in the app backup folder.")
    return os.path.join(path, name)


def clean_up(path: str, days: float, keep: str = "", now: float | None = None) -> list[str]:
    """Delete backups older than `days` days, of every kind alike. 0 keeps all. The newest one and `keep` always stay."""
    if not days or days <= 0:
        return []
    files, removed = listing(path), []
    limit = (now or time.time()) - days * 86400
    for item in files[1:]:
        if item["made"] < limit and item["name"] != keep:
            try:
                os.remove(os.path.join(path, item["name"]))
                removed.append(item["name"])
            except OSError:
                pass
    return removed


# writing (child process, or the start of the app) ---------------------------------------------------------
def _counts(conn: sqlite3.Connection) -> dict:
    """What a snapshot holds, for the windows that show it."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    one = lambda sql: conn.execute(sql).fetchone()[0] or 0   # noqa: E731
    counts = {}
    if "settings" in have:
        counts["settings"] = one("SELECT COUNT(*) FROM settings WHERE key NOT LIKE '\\_%' ESCAPE '\\'")
    if "watch" in have:
        counts["watch_folders"] = one("SELECT COUNT(*) FROM watch")
    if "users" in have:
        counts["users"] = one("SELECT COUNT(*) FROM users")
    if "outcomes" in have:
        counts["results"] = one("SELECT COUNT(*) FROM outcomes")
    if "ledger" in have:
        counts["checked"] = one("SELECT COUNT(*) FROM ledger")
    if "jobs" in have:
        counts["finished"] = one("SELECT COUNT(*) FROM jobs WHERE status IN ('done','skipped','failed','cancelled')")
        counts["waiting"] = one("SELECT COUNT(*) FROM jobs WHERE status NOT IN ('done','skipped','failed','cancelled')")
    if "issues" in have:
        counts["issues"] = one("SELECT COUNT(*) FROM issues WHERE dismissed IS NULL AND resolved IS NULL")
    return counts


def _narrow(conn: sqlite3.Connection, parts: list[str]) -> None:
    """Leave only the chosen parts in a snapshot: an export holds nothing that was not ticked."""
    keep = {t for p in parts for t in TABLES[p]}
    if "statistics" in parts:
        keep.add("settings")   # the notes of the statistics lie beside the settings
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'").fetchall():
        if name not in keep:
            conn.execute(f'DROP TABLE "{name}"')
    if "settings" in keep:
        notes = ["_" + n for p in parts for n in NOTES.get(p, ())]
        marks = ",".join("?" * len(notes))
        if "settings" in parts:
            conn.execute(f"DELETE FROM settings WHERE key LIKE '\\_%' ESCAPE '\\' AND key NOT IN ({marks})", notes)
        else:
            conn.execute(f"DELETE FROM settings WHERE key NOT IN ({marks})", notes)


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def make(db_path: str, out_path: str, kind: str, parts: list[str], progress=None, data_version: str = "") -> dict:
    """Write one backup file and read it back. Returns its manifest with `bytes`. Raises on any failure; nothing is left at `out_path` then.

    `parts` are names of PARTS; all of them make a full backup. The snapshot is taken through a
    connection of its own that only reads, so the app's own connection is never held up and the
    database is copied exactly as it is: nothing here upgrades it. Left out of every backup: who is
    signed in, and the key of the read-only monitoring (vc/monitor.py).
    """
    parts = [p for p in PARTS if p in parts]
    full = len(parts) == len(PARTS)
    os.makedirs(config.TEMP_DIR, exist_ok=True)
    work = tempfile.mkdtemp(prefix="appbackup-", dir=config.TEMP_DIR)
    part_file = out_path + ".part"
    try:
        snapshot = os.path.join(work, "data.db")
        src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
        dst = sqlite3.connect(snapshot)
        try:
            page = src.execute("PRAGMA page_size").fetchone()[0]
            src.backup(dst, pages=512, progress=(lambda status, left, total: progress((total - left) * page, total * page)) if progress else None)
            have = {r[0] for r in dst.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("sessions", "signin_failures"):   # who is signed in now is no part of a backup
                if table in have:
                    dst.execute(f"DELETE FROM {table}")
            if "settings" in have:   # the key of the read-only monitoring is never part of a backup, also not of a full one
                dst.execute("PRAGMA secure_delete=ON")
                dst.execute("DELETE FROM settings WHERE key='_monitor'")
            if not full:
                _narrow(dst, parts)
            dst.commit()
            dst.execute("PRAGMA journal_mode=DELETE")   # one file, with nothing left beside it
            if not full:
                dst.execute("VACUUM")
            counts = _counts(dst)
        finally:
            src.close()
            dst.close()
        logs = []
        if "logs" in parts and os.path.isdir(_log_dir()):
            logs = sorted(n for n in os.listdir(_log_dir()) if n.startswith("mediaconverter.log") and os.path.isfile(os.path.join(_log_dir(), n)))
        manifest = {"app": APP, "format": FORMAT, "version": __version__, "data_version": data_version or __version__,
                    "made": time.time(), "kind": kind, "parts": parts, "full": full, "counts": {**counts, "log_files": len(logs)},
                    "sha256": _sha256(snapshot), "data_bytes": os.path.getsize(snapshot)}
        fd = os.open(part_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # it can hold the accounts: readable by the owner only
        with os.fdopen(fd, "wb") as fh, zipfile.ZipFile(fh, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, indent=1))
            zf.write(snapshot, "data.db")
            for name in logs:
                try:
                    zf.write(os.path.join(_log_dir(), name), "logs/" + name)
                except OSError:
                    pass   # a log file that was closed and removed meanwhile
            key = os.path.join(config.DATA_DIR, "redaction.key")
            if full and os.path.isfile(key):
                zf.write(key, "redaction.key")
        with zipfile.ZipFile(part_file) as zf:   # read back: every entry's checksum, and the database's own
            bad = zf.testzip()
            if bad:
                raise OSError(f"the written file does not read back ({bad})")
            digest = hashlib.sha256()
            with zf.open("data.db") as fh:
                for block in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != manifest["sha256"]:
                raise OSError("the written file does not read back (checksum)")
        os.replace(part_file, out_path)
        return {**manifest, "bytes": os.path.getsize(out_path)}
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            os.remove(part_file)
        except OSError:
            pass


def _child(argv: list[str]) -> int:
    """`python -m vc.appbackup make <database> <output> <kind> <parts>`: progress and the result as JSON lines."""
    if len(argv) != 5 or argv[0] != "make":
        print(json.dumps({"error": "usage: make <database> <output> <kind> <parts>"}), flush=True)
        return 2
    _, db_path, out_path, kind, parts = argv
    last = [0.0]

    def tell(done: int, total: int) -> None:
        if time.monotonic() - last[0] > 0.2:
            last[0] = time.monotonic()
            print(json.dumps({"progress": [done, total]}), flush=True)
    try:
        print(json.dumps({"done": make(db_path, out_path, kind, parts.split(","), tell)}), flush=True)
        return 0
    except Exception as exc:   # every reason is reported to the app, which shows it
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}" if not isinstance(exc, OSError) else (exc.strerror or str(exc))}), flush=True)
        return 1


# running a backup from the app ----------------------------------------------------------------------------
def _raw_size() -> int:
    total = 0
    for path in (_db_path(), _db_path() + "-wal"):
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
    try:
        total += sum(e.stat().st_size for e in os.scandir(_log_dir()) if e.is_file())
    except OSError:
        pass
    return total


def _space_problem(path: str) -> str:
    """Why there is not enough room for a backup; "" when there is. Asked before anything is written."""
    need = _raw_size() // 2 + 1024 * 1024   # a backup is about a fifth of the raw data; half leaves a margin
    try:
        free = shutil.disk_usage(path).free
    except OSError:
        return ""
    mb = lambda n: f"{max(1, round(n / 1024 / 1024)):,} MB"   # noqa: E731
    return f"Not enough space in {path}: {mb(free)} free, about {mb(need)} needed." if free < need else ""


def _file_name(kind: str, now: float | None = None) -> str:
    return f"mediaconverter-backup-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now or time.time()))}-{kind}.zip"


class Runner:
    """One backup at a time. Keeps what the pages show while one runs and notes how each ended."""

    def __init__(self):
        self._lock = threading.Lock()
        self.running: dict | None = None   # {"kind", "started", "done", "total"}

    def start(self, db, settings: dict, kind: str, by: str = "") -> bool:
        """Start a backup on a thread of its own. False when one is running already."""
        with self._lock:
            if self.running:
                return False
            self.running = {"kind": kind, "started": time.time(), "done": 0, "total": 0}
        threading.Thread(target=self._guarded, args=(db, settings, kind, by), name="vc-app-backup", daemon=True).start()
        return True

    def _guarded(self, db, settings, kind, by) -> None:
        try:
            self._run(db, settings, kind, by)
        except Exception:
            pass   # noted and logged by _run

    def run(self, db, settings: dict, kind: str, by: str = "") -> dict:
        """Make a backup and wait for it. Refused when one is running or when it fails."""
        with self._lock:
            if self.running:
                raise Refused("A backup is running. Try again when it has finished.")
            self.running = {"kind": kind, "started": time.time(), "done": 0, "total": 0}
        return self._run(db, settings, kind, by)

    def _run(self, db, settings: dict, kind: str, by: str) -> dict:
        from .log import log
        from .redact import quote
        path, started = folder(settings), time.time()
        if kind == "daily":
            db.set_meta(DAILY_TRY, started)
        try:
            _ready(path)
            problem = _space_problem(path)
            if problem:
                raise Refused(problem)
            out = os.path.join(path, _file_name(kind, started))
            done = self._child(_db_path(), out, kind, list(PARTS))
            note = {"at": started, "ok": True, "kind": kind, "name": os.path.basename(out), "bytes": done["bytes"], "by": by}
            db.set_meta(LAST, note)
            db.set_meta(GOOD, note)
            log.info("App backup (%s%s) written to %s: %d bytes in %.1f s", KINDS[kind].lower(), f", by {by}" if by else "", quote(out), done["bytes"], time.time() - started)
            for name in clean_up(path, float(settings.get("app_backup_days") or 0), keep=note["name"]):
                log.info("App backup %s deleted: older than %s days", quote(os.path.join(path, name)), settings.get("app_backup_days"))
            return note
        except Exception as exc:
            reason = str(exc) if isinstance(exc, Refused) else f"{type(exc).__name__}: {exc}"
            db.set_meta(LAST, {"at": started, "ok": False, "kind": kind, "error": reason, "by": by})
            log.error("App backup (%s) failed: %s", KINDS[kind].lower(), reason)
            raise exc if isinstance(exc, Refused) else Refused(reason) from exc
        finally:
            with self._lock:
                self.running = None

    def _child(self, db_path: str, out: str, kind: str, parts: list[str]) -> dict:
        """Write the file in a process of its own and follow its progress. The app's maintenance, not video work: no CPU limit applies."""
        proc = subprocess.Popen([sys.executable, "-m", "vc.appbackup", "make", db_path, out, kind, ",".join(parts)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env={**os.environ, "VC_DATA_DIR": config.DATA_DIR, "VC_TEMP_DIR": config.TEMP_DIR},
                                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        result = None
        try:
            for line in proc.stdout:
                try:
                    said = json.loads(line)
                except ValueError:
                    continue
                if "progress" in said and self.running:
                    self.running["done"], self.running["total"] = said["progress"]
                elif "done" in said or "error" in said:
                    result = said
            errors = proc.stderr.read()
            proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
        if result and "done" in result and proc.returncode == 0:
            return result["done"]
        raise Refused((result or {}).get("error") or (errors.strip().splitlines() or ["the backup process ended without a result"])[-1])


runner = Runner()


# the daily backup --------------------------------------------------------------------------------------
def _slot(settings: dict, now: float) -> float:
    """The latest moment at or before `now` at which the daily backup is due."""
    lt = time.localtime(now)
    hours, _, minutes = str(settings.get("app_backup_time") or "03:00").partition(":")
    at = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, int(hours), int(minutes), 0, 0, 0, -1))
    return at if at <= now else time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - 1, int(hours), int(minutes), 0, 0, 0, -1))


def next_daily(settings: dict, now: float | None = None) -> float | None:
    """When the next daily backup is due; None while it is switched off."""
    if not settings.get("app_backup_enabled"):
        return None
    now = now or time.time()
    lt = time.localtime(_slot(settings, now))
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, lt.tm_hour, lt.tm_min, 0, 0, 0, -1))


def due(db, settings: dict, now: float | None = None) -> bool:
    """Whether the daily backup should start now: switched on, its time has come, and it was not tried since.

    A day that was missed (the container was off) is made up for at the next start. An installation
    that has never tried one waits for its first time of day instead of backing up at once.
    """
    if not settings.get("app_backup_enabled") or runner.running:
        return False
    now = now or time.time()
    tried = db.meta(DAILY_TRY)
    if tried is None:
        db.set_meta(DAILY_TRY, now)
        return False
    return float(tried) < _slot(settings, now)


def state(db, settings: dict) -> dict:
    """Everything the App backup page shows."""
    path = folder(settings)
    files = listing(path)
    running = dict(runner.running) if runner.running else None
    return {"folder": path, "default_folder": default_folder(), "is_default": os.path.realpath(path) == os.path.realpath(default_folder()),
            "files": files, "bytes": sum(f["bytes"] for f in files), "running": running, "last": db.meta(LAST), "good": db.meta(GOOD),
            "next": next_daily(settings), "pending": pending(), "restored": db.meta(RESTORED), "upload_bytes": UPLOAD_BYTES}


# before an update ---------------------------------------------------------------------------------------
def _stored(db_path: str, key: str):
    """One stored value, read without opening the database the app's way (which would upgrade it)."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
        try:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        finally:
            conn.close()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None


def before_update() -> dict | None:
    """At the first start of another version: back up the data as the earlier version left it.

    Called before the database is opened, so before any upgrade step has changed it. Returns what
    to note once the database is open ({"ok", …}); None when this version has run on the data
    before or there is no data yet. It never stops the app from starting.
    """
    db_path = _db_path()
    if not os.path.isfile(db_path) or os.path.getsize(db_path) == 0:
        return None
    earlier = _stored(db_path, "_" + VERSION_NOTE)
    if earlier == __version__:
        return None
    started = time.time()
    try:
        chosen = _stored(db_path, "app_backup_dir")
        path = (chosen.strip() if isinstance(chosen, str) else "") or default_folder()
        _ready(path)
        problem = _space_problem(path)
        if problem:
            raise Refused(problem)
        out = os.path.join(path, _file_name("update", started))
        done = make(db_path, out, "update", list(PARTS), data_version=str(earlier or "earlier than 0.16.0"))
        days = _stored(db_path, "app_backup_days")
        removed = clean_up(path, float(days if isinstance(days, (int, float)) else config.DEFAULTS["app_backup_days"]), keep=os.path.basename(out))
        return {"at": started, "ok": True, "kind": "update", "name": os.path.basename(out), "bytes": done["bytes"], "by": "",
                "path": out, "from": earlier, "removed": removed}
    except Exception as exc:
        return {"at": started, "ok": False, "kind": "update", "by": "", "from": earlier,
                "error": str(exc) if isinstance(exc, Refused) else f"{type(exc).__name__}: {exc}"}


def note_start(db, made: dict | None) -> None:
    """Once the database is open: record the backup made before the update, and that this version has now run on the data."""
    from .log import log
    from .redact import quote
    if made:
        note = {k: made[k] for k in ("at", "ok", "kind", "name", "bytes", "by", "error") if k in made}
        db.set_meta(LAST, note)
        if made["ok"]:
            db.set_meta(GOOD, note)
            log.info("New version: the data as %s left it was backed up to %s (%d bytes) before anything was changed",
                     f"version {made['from']}" if made.get("from") else "the earlier version", quote(made["path"]), made["bytes"])
        else:
            log.error("New version: the backup of the data before the update failed: %s", made["error"])
    if db.meta(VERSION_NOTE) != __version__:
        db.set_meta(VERSION_NOTE, __version__)


# export -------------------------------------------------------------------------------------------------
def _sweep(name: str) -> str:
    """The temp folder `name`, with everything older than an hour removed."""
    path = _work(name)
    os.makedirs(path, exist_ok=True)
    for entry in os.scandir(path):
        try:
            if time.time() - entry.stat().st_mtime > KEEP_PREPARED:
                shutil.rmtree(entry.path) if entry.is_dir(follow_symlinks=False) else os.remove(entry.path)
        except OSError:
            pass
    return path


def clean_temp() -> None:
    """At a start: nothing prepared for an export or a restore outlives the run that made it."""
    for name in ("appexport", "appimport", "apprestore"):
        shutil.rmtree(_work(name), ignore_errors=True)


def export(parts: list[str]) -> dict:
    """Write an export with the chosen parts to the temp folder. The answer names it by a token for the download."""
    chosen = [p for p in PARTS if p in (parts or [])]
    if not chosen or any(p not in PARTS for p in parts):
        raise Refused("Choose at least one part to export.")
    token = secrets.token_urlsafe(18)
    out = os.path.join(_sweep("appexport"), token + ".zip")
    done = runner._child(_db_path(), out, "export", chosen)
    return {"token": token, "name": f"mediaconverter-data-{time.strftime('%Y%m%d-%H%M%S')}.zip", "bytes": done["bytes"], "parts": chosen}


def exported(token: str) -> str | None:
    path = os.path.join(_work("appexport"), token + ".zip") if isinstance(token, str) and TOKEN.match(token) else ""
    return path if path and os.path.isfile(path) else None


def upload_place() -> tuple[str, str]:
    """A new place in the temp folder for an uploaded file: (token, path)."""
    token = secrets.token_urlsafe(18)
    return token, os.path.join(_sweep("appimport"), token + ".zip")


def uploaded(token: str) -> str:
    path = os.path.join(_work("appimport"), token + ".zip") if isinstance(token, str) and TOKEN.match(token) else ""
    if not path or not os.path.isfile(path):
        raise Refused("The uploaded file is no longer kept. Choose it again.")
    return path


def part_sizes(db) -> dict:
    """What each part holds now and about how large it is, for the Export data window. Read through a connection of its own."""
    conn = sqlite3.connect(f"file:{_db_path()}?mode=ro", uri=True, timeout=10)
    try:
        counts = _counts(conn)
        one = lambda sql: conn.execute(sql).fetchone()[0] or 0   # noqa: E731
        sizes = {
            "settings": one("SELECT COALESCE(SUM(LENGTH(key)+LENGTH(value)+8),0) FROM settings") + one("SELECT COALESCE(SUM(LENGTH(path)+LENGTH(options)+40),0) FROM watch"),
            "accounts": one("SELECT COALESCE(SUM(LENGTH(username)+LENGTH(password)+60),0) FROM users"),
            "statistics": one("SELECT COALESCE(SUM(LENGTH(path)+LENGTH(root)+LENGTH(category)+260),0) FROM outcomes") + one("SELECT COALESCE(SUM(LENGTH(path)+60),0) FROM savings"),
            "ledger": one("SELECT COALESCE(SUM(LENGTH(path)+LENGTH(reason)+60),0) FROM ledger"),
            "history": one("SELECT COALESCE(SUM(LENGTH(path)+LENGTH(detail)+LENGTH(options)+LENGTH(message)+LENGTH(COALESCE(facts,''))+160),0) FROM jobs")
                       + one("SELECT COALESCE(SUM(LENGTH(path)+LENGTH(message)+LENGTH(data)+80),0) FROM issues"),
        }
    finally:
        conn.close()
    log_files = [e for e in os.scandir(_log_dir()) if e.is_file()] if os.path.isdir(_log_dir()) else []
    sizes["logs"] = sum(e.stat().st_size for e in log_files)
    counts["log_files"] = len(log_files)
    return {"parts": [{"id": p, "title": TITLES[p], "bytes": int(sizes[p]), "at_restart": p in AT_RESTART,
                       "holds_paths": p in ("statistics", "ledger", "history", "logs")} for p in PARTS], "counts": counts}


# reading a backup ----------------------------------------------------------------------------------------
def _version(text: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", str(text))[:4])


def _plain_tables_only(path: str) -> None:
    """Refuse a database that holds anything but plain tables and indexes, or that does not read cleanly."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        for kind, name, sql in conn.execute("SELECT type, name, sql FROM sqlite_master").fetchall():
            if kind not in ("table", "index") or (kind == "table" and (name not in KNOWN_TABLES or not str(sql or "").upper().startswith("CREATE TABLE"))):
                raise Refused(f"This file is not an app backup: its database holds something the app never writes ({kind} {str(name)[:40]}).")
        if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise Refused("The database in this backup is damaged.")
    except sqlite3.Error as exc:
        raise Refused(f"The database in this backup cannot be read ({exc}).") from None
    finally:
        conn.close()


def prepare(source: str) -> dict:
    """Check a backup file and unpack its database to the temp folder, brought up to this version's tables.

    Returns {"id", "manifest", "path"}; `id` names the prepared copy for the restore that follows.
    Refused with the reason for anything that is not a whole backup of this or an earlier version.
    """
    from . import auth
    from .db import Database
    try:
        zf = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError):
        raise Refused("This file is not an app backup: it is not a zip file.") from None
    with zf:
        infos = zf.infolist()
        names = {i.filename for i in infos}
        if len(infos) > 2000 or "manifest.json" not in names or "data.db" not in names:
            raise Refused("This file is not an app backup: the list of contents or the database is missing.")
        for info in infos:
            name = info.filename
            plain_log = name.startswith("logs/") and re.fullmatch(r"mediaconverter\.log[A-Za-z0-9.\-]*", name[5:])
            if name not in ("manifest.json", "data.db", "redaction.key") and not plain_log:
                raise Refused("This file is not an app backup: it holds an entry the app never writes.")
        if zf.getinfo("manifest.json").file_size > 1024 * 1024 or zf.getinfo("data.db").file_size > DATA_BYTES:
            raise Refused("This file is not an app backup: an entry is larger than a backup can be.")
        try:
            manifest = json.loads(zf.read("manifest.json"))
        except ValueError:
            manifest = None
        if not isinstance(manifest, dict) or manifest.get("app") != APP or not isinstance(manifest.get("parts"), list):
            raise Refused("This file is not an app backup: its list of contents cannot be read.")
        if not isinstance(manifest.get("format"), int) or manifest["format"] > FORMAT or _version(manifest.get("version", "")) > _version(__version__):
            raise Refused(f"This backup was made by a newer version ({str(manifest.get('version'))[:20]}) than the one running ({__version__}). Update the app first.")
        parts = [p for p in PARTS if p in manifest["parts"]]
        token = secrets.token_urlsafe(18)
        work = os.path.join(_sweep("apprestore"), token)
        os.makedirs(work)
        try:
            digest, size, target = hashlib.sha256(), 0, os.path.join(work, "data.db")
            with zf.open("data.db") as src, open(target, "wb") as dst:
                for block in iter(lambda: src.read(1024 * 1024), b""):
                    size += len(block)
                    if size > DATA_BYTES:
                        raise Refused("This file is not an app backup: its database is larger than a backup can be.")
                    digest.update(block)
                    dst.write(block)
            if digest.hexdigest() != manifest.get("sha256"):
                raise Refused("This backup is damaged: its database does not match its checksum.")
            _plain_tables_only(target)
            if manifest.get("full"):
                os.makedirs(os.path.join(work, "logs"))
                for info in infos:
                    if info.filename.startswith("logs/"):
                        with zf.open(info) as src, open(os.path.join(work, "logs", os.path.basename(info.filename)), "wb") as dst:
                            shutil.copyfileobj(src, dst)
                if "redaction.key" in names and zf.getinfo("redaction.key").file_size <= 4096:
                    with open(os.path.join(work, "redaction.key"), "wb") as dst:
                        dst.write(zf.read("redaction.key"))
            # Bring the copy up to this version the way a start does, so every table has today's columns.
            upgraded = Database(target)
            auth.Accounts(upgraded)
            upgraded.set_meta(VERSION_NOTE, __version__)
            with upgraded._lock:
                upgraded._conn.execute("PRAGMA journal_mode=DELETE")
                upgraded._conn.close()
        except Refused:
            shutil.rmtree(work, ignore_errors=True)
            raise
        except (sqlite3.Error, OSError, zipfile.BadZipFile, ValueError) as exc:
            shutil.rmtree(work, ignore_errors=True)
            raise Refused(f"This backup cannot be read ({exc}).") from None
    manifest = {**manifest, "parts": parts, "full": bool(manifest.get("full")) and len(parts) == len(PARTS)}
    with open(os.path.join(work, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh)
    return {"id": token, "manifest": manifest, "path": os.path.join(work, "data.db")}


def prepared(token: str) -> tuple[str, dict]:
    """The folder and manifest of a prepared copy; Refused when it is no longer kept."""
    work = os.path.join(_work("apprestore"), token) if isinstance(token, str) and TOKEN.match(token) else ""
    try:
        with open(os.path.join(work, "manifest.json"), encoding="utf-8") as fh:
            return work, json.load(fh)
    except (OSError, ValueError):
        raise Refused("This backup is no longer kept ready. Open it again.") from None


def _backup_settings(conn: sqlite3.Connection) -> dict:
    """A snapshot's settings and watch folders in the shape of a settings export."""
    settings = {}
    for key, value in conn.execute("SELECT key, value FROM settings WHERE key NOT LIKE '\\_%' ESCAPE '\\' LIMIT 500").fetchall():
        try:
            settings[str(key)] = json.loads(value)
        except ValueError:
            continue
    watch = []
    for path, minutes, enabled, options in conn.execute("SELECT path, interval_minutes, enabled, options FROM watch LIMIT 500").fetchall():
        try:
            options = json.loads(options)
        except (ValueError, TypeError):
            options = {}
        watch.append({"path": path, "interval_minutes": minutes, "enabled": bool(enabled), "options": options if isinstance(options, dict) else {}})
    return {"version": "", "settings": settings, "watch_folders": watch}


def _locations(conn: sqlite3.Connection) -> dict | None:
    """The roles of the storage locations in a snapshot; None when it holds none."""
    from . import locations
    row = conn.execute("SELECT value FROM settings WHERE key=?", ("_" + locations.META,)).fetchone()
    try:
        found = json.loads(row[0]) if row else None
    except ValueError:
        return None
    if not isinstance(found, dict):
        return None
    return {str(p)[:4096]: r for p, r in list(found.items())[:200] if isinstance(p, str) and p.startswith("/") and r in locations.ROLES}


def report(db, token: str) -> dict:
    """What a prepared backup holds beside what is there now, part by part. Nothing is changed."""
    from . import about
    work, manifest = prepared(token)
    conn = sqlite3.connect(f"file:{os.path.join(work, 'data.db')}?mode=ro", uri=True)
    try:
        theirs = _counts(conn)
        plan = about.settings_import_plan(db, _backup_settings(conn)) if "settings" in manifest["parts"] else None
        admins = conn.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0] if "accounts" in manifest["parts"] else 0
    finally:
        conn.close()
    mine = sqlite3.connect(f"file:{db.path}?mode=ro", uri=True, timeout=10)
    try:
        ours = _counts(mine)
    finally:
        mine.close()
    n = lambda count, one, many=None: f"{count:,} {one if count == 1 else (many or one + 's')}"   # noqa: E731
    rows = []
    for part in manifest["parts"]:
        row = {"id": part, "title": TITLES[part], "at_restart": part in AT_RESTART}
        if part == "settings":
            keep = {w["path"] for w in [*plan["watch_folders"]["add"], *plan["watch_folders"]["update"]]}
            same = plan["watch_folders"]["same"]
            row.update(backup=f"{n(len(plan['changes']), 'setting')} differ{'s' if len(plan['changes']) == 1 else ''}, {n(len(keep) + same, 'watch folder')}",
                       present=f"The present settings and {n(ours.get('watch_folders', 0), 'watch folder')}",
                       changes=plan["changes"], left_out=plan["watch_folders"]["invalid"])
        elif part == "accounts":
            row.update(backup=n(theirs.get("users", 0), "user"), present=f"The present {n(ours.get('users', 0), 'user')}",
                       problem="" if admins else "This backup holds no Admin account, so its accounts cannot be restored.")
        elif part == "statistics":
            row.update(backup=n(theirs.get("results", 0), "finished file"), present=n(ours.get("results", 0), "finished file"))
        elif part == "ledger":
            row.update(backup=n(theirs.get("checked", 0), "file"), present=n(ours.get("checked", 0), "file"))
        elif part == "history":
            say = lambda c: f"{c.get('finished', 0):,} finished, {c.get('waiting', 0):,} waiting, {n(c.get('issues', 0), 'issue')}"   # noqa: E731
            row.update(backup=say(theirs), present=say(ours))
        else:
            row.update(backup=n(manifest.get("counts", {}).get("log_files", 0), "log file"), present="Added beside the present log files", full_only=True)
        rows.append(row)
    return {"id": token, "made": manifest.get("made"), "version": str(manifest.get("version", ""))[:20], "kind": manifest.get("kind"),
            "full": manifest["full"], "parts": rows, "settings_plan": plan}


# restoring -------------------------------------------------------------------------------------------------
def _columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA {schema}.table_info({table})").fetchall()]


def _replace_tables(conn: sqlite3.Connection, tables) -> None:
    """Replace each named table of the main database with the rows of the attached one (`bk`), column by column."""
    for table in tables:
        cols = [c for c in _columns(conn, "main", table) if c in set(_columns(conn, "bk", table))]
        marks = ", ".join(f'"{c}"' for c in cols)
        conn.execute(f"DELETE FROM main.{table}")
        if cols:
            conn.execute(f"INSERT INTO main.{table}({marks}) SELECT {marks} FROM bk.{table}")


def _replace_notes(conn: sqlite3.Connection, names) -> None:
    for name in names:
        conn.execute("DELETE FROM main.settings WHERE key=?", ("_" + name,))
        conn.execute("INSERT INTO main.settings(key, value) SELECT key, value FROM bk.settings WHERE key=?", ("_" + name,))


def _swap(conn: sqlite3.Connection, snapshot: str, change) -> None:
    """Run `change(conn)` with the snapshot attached as `bk`, as one change that happens entirely or not at all."""
    conn.execute("ATTACH DATABASE ? AS bk", (snapshot,))
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            change(conn)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.execute("DETACH DATABASE bk")


def _restore_settings(db, snapshot: str) -> dict:
    """Settings and watch folders: every value is checked like a typed one; folders that cannot be watched here are left out."""
    from . import about, locations
    conn = sqlite3.connect(f"file:{snapshot}?mode=ro", uri=True)
    try:
        data, roles = _backup_settings(conn), _locations(conn)
    finally:
        conn.close()
    if roles is not None:
        db.set_meta(locations.META, roles)
        locations.apply(db)   # the library folders of the backup, before its watch folders are held against them
    plan = about.settings_import_plan(db, data)
    if plan["changes"]:
        db.update_settings({c["key"]: c["to"] for c in plan["changes"]})
    wanted = {w["path"]: w for w in [*plan["watch_folders"]["add"], *plan["watch_folders"]["update"]]}
    kept = {os.path.realpath(w["path"]) for w in data["watch_folders"] if isinstance(w.get("path"), str)}
    removed = 0
    for have in db.watches():
        if have["path"] not in kept:
            db.delete_watch(have["id"])
            removed += 1
    for item in plan["watch_folders"]["add"]:
        db.add_watch(item["path"], item["interval_minutes"], item["options"])
        if not item["enabled"]:
            added = next(w for w in db.watches() if w["path"] == item["path"])
            db.update_watch(added["id"], enabled=0)
    for item in plan["watch_folders"]["update"]:
        db.update_watch(item["id"], interval_minutes=item["interval_minutes"], enabled=int(item["enabled"]), options=item["options"])
    return {"settings": len(plan["changes"]), "watch_added": len(plan["watch_folders"]["add"]), "watch_updated": len(plan["watch_folders"]["update"]),
            "watch_removed": removed, "watch_left_out": len(plan["watch_folders"]["invalid"]), "wanted": len(wanted)}


def restore(db, token: str, parts: list[str] | None, everything: bool, by: str, settings: dict) -> dict:
    """Restore from a prepared backup. `everything` replaces all at the next start; otherwise the named parts.

    The present state is backed up first, and nothing is restored when that fails. Parts that can
    change at once do; the rest wait in the app's own folder for the next start (`apply_pending`).
    """
    from .log import log
    work, manifest = prepared(token)
    snapshot = os.path.join(work, "data.db")
    if everything:
        if not manifest["full"]:
            raise Refused("This file holds chosen parts only, so it cannot restore everything. Choose its parts instead.")
        chosen = list(PARTS)
    else:
        chosen = [p for p in PARTS if p in (parts or []) and p in manifest["parts"] and p != "logs"]
        if not chosen or len(chosen) != len(set(parts or [])):
            raise Refused("Choose the parts to restore from the ones this backup holds. Logs come back only with everything.")
    if "accounts" in chosen:
        conn = sqlite3.connect(f"file:{snapshot}?mode=ro", uri=True)
        try:
            if not conn.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]:
                raise Refused("This backup holds no Admin account, so its accounts cannot be restored. Nothing was changed.")
        finally:
            conn.close()
    try:
        before = runner.run(db, settings, "restore", by)
    except Refused as exc:
        raise Refused(f"Nothing was restored, because the present state could not be backed up first: {exc}") from None
    done = {"before": before["name"], "now": [], "at_restart": [], "signed_out": False}
    if everything:
        _set_pending(work, {"everything": True, "parts": chosen, "by": by, "asked": time.time(), "made": manifest.get("made"), "version": manifest.get("version")})
        done["at_restart"] = chosen
    else:
        now = [p for p in chosen if p not in AT_RESTART]
        if "settings" in now:
            done["settings"] = _restore_settings(db, snapshot)
        tables = [t for p in now if p != "settings" for t in TABLES[p]]
        notes = [n for p in now if p != "settings" for n in NOTES.get(p, ())]

        def change(conn):
            _replace_tables(conn, tables)
            _replace_notes(conn, notes)
            if "accounts" in now:
                conn.execute("DELETE FROM main.sessions")
                conn.execute("DELETE FROM main.signin_failures")
        if tables or notes:
            with db._lock:
                _swap(db._conn, snapshot, change)
        done["now"], done["signed_out"] = now, "accounts" in now
        later = [p for p in chosen if p in AT_RESTART]
        if later:
            _set_pending(work, {"everything": False, "parts": later, "by": by, "asked": time.time(), "made": manifest.get("made"), "version": manifest.get("version")})
            done["at_restart"] = later
    note = {"at": time.time(), "by": by, "made": manifest.get("made"), "now": done["now"], "at_restart": done["at_restart"], "before": before["name"]}
    db.set_meta(RESTORED, note)
    log.warning("Restore by %s from the backup of %s: replaced now: %s; replaced at the next start: %s. The present state was backed up first as %s.",
                by, time.strftime("%Y-%m-%d %H:%M", time.localtime(manifest.get("made") or 0)),
                ", ".join(TITLES[p] for p in done["now"]) or "nothing", ", ".join(TITLES[p] for p in done["at_restart"]) or "nothing", before["name"])
    return done


# what waits for the next start -------------------------------------------------------------------------------
def _set_pending(work: str, note: dict) -> None:
    """Keep the prepared copy in the app's own folder until the next start. A restore that waited before is replaced."""
    target = _pending_dir()
    shutil.rmtree(target, ignore_errors=True)
    os.makedirs(target, mode=0o700)
    shutil.copy2(os.path.join(work, "data.db"), os.path.join(target, "data.db"))
    if note.get("everything"):
        if os.path.isdir(os.path.join(work, "logs")):
            shutil.copytree(os.path.join(work, "logs"), os.path.join(target, "logs"))
        if os.path.isfile(os.path.join(work, "redaction.key")):
            shutil.copy2(os.path.join(work, "redaction.key"), os.path.join(target, "redaction.key"))
    with open(os.path.join(target, "pending.json"), "w", encoding="utf-8") as fh:
        json.dump(note, fh)


def pending() -> dict | None:
    """The restore that waits for the next start, if any."""
    try:
        with open(os.path.join(_pending_dir(), "pending.json"), encoding="utf-8") as fh:
            note = json.load(fh)
        return note if isinstance(note, dict) and os.path.isfile(os.path.join(_pending_dir(), "data.db")) else None
    except (OSError, ValueError):
        return None


def cancel_pending() -> bool:
    waiting = pending() is not None
    shutil.rmtree(_pending_dir(), ignore_errors=True)
    return waiting


def apply_pending() -> dict | None:
    """At a start, before the database is opened: carry out the restore that waited for it.

    Returns what happened ({"ok", "parts", …}) for the log, None when nothing waited. A restore
    that fails leaves the present data as it is; either way nothing waits afterwards.
    """
    note = pending()
    if note is None:
        if os.path.isdir(_pending_dir()):
            shutil.rmtree(_pending_dir(), ignore_errors=True)
        return None
    source, live = os.path.join(_pending_dir(), "data.db"), _db_path()
    result = {"parts": [p for p in note.get("parts", []) if p in PARTS], "everything": bool(note.get("everything")), "by": str(note.get("by", ""))[:64],
              "made": note.get("made"), "ok": True}
    try:
        _plain_tables_only(source)
        if result["everything"]:
            os.makedirs(os.path.dirname(live), exist_ok=True)
            os.replace(source, live + ".restoring")
            for extra in ("-wal", "-shm"):
                try:
                    os.remove(live + extra)
                except OSError:
                    pass
            os.replace(live + ".restoring", live)
            logs = os.path.join(_pending_dir(), "logs")
            if os.path.isdir(logs):
                os.makedirs(_log_dir(), exist_ok=True)
                for name in sorted(os.listdir(logs)):
                    # Nothing that is there is overwritten: the backup's current file becomes a closed one of its own name.
                    target = os.path.join(_log_dir(), name if name != "mediaconverter.log" else f"mediaconverter.log.{time.strftime('%Y%m%d-%H%M%S')}-restored")
                    if not os.path.lexists(target):
                        shutil.copy2(os.path.join(logs, name), target)
            key = os.path.join(_pending_dir(), "redaction.key")
            if os.path.isfile(key):
                shutil.copy2(key, os.path.join(config.DATA_DIR, "redaction.key"))
                os.chmod(os.path.join(config.DATA_DIR, "redaction.key"), 0o600)
        else:
            tables = [t for p in result["parts"] if p in AT_RESTART for t in TABLES[p]]
            conn = sqlite3.connect(live, isolation_level=None, timeout=30)
            try:
                _swap(conn, source, lambda c: _replace_tables(c, tables))
            finally:
                conn.close()
    except Exception as exc:
        result.update(ok=False, error=str(exc) if isinstance(exc, Refused) else f"{type(exc).__name__}: {exc}")
    shutil.rmtree(_pending_dir(), ignore_errors=True)
    return result


def note_restored(db, result: dict | None) -> None:
    """Once the database is open: write what the start restored to the log and keep it for the page."""
    from .log import log
    if not result:
        return
    what = "everything" if result["everything"] else ", ".join(TITLES[p] for p in result["parts"])
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(result.get("made") or 0))
    if result["ok"]:
        log.warning("Start: restored %s from the backup of %s, as asked by %s", what, when, result["by"] or "an Admin")
    else:
        log.error("Start: the restore of %s from the backup of %s failed and nothing was changed: %s", what, when, result.get("error"))
    if result["ok"] and result["everything"]:
        from . import monitor
        monitor.turn_off(db)   # a whole database from a file: whatever it held, the read-only monitoring starts switched off
    db.set_meta(RESTORED, {"at": time.time(), "by": result["by"], "made": result.get("made"), "applied": result["parts"], "everything": result["everything"],
                           "ok": result["ok"], "error": result.get("error", "")})


if __name__ == "__main__":
    sys.exit(_child(sys.argv[1:]))
