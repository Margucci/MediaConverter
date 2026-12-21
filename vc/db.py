"""SQLite storage for jobs, settings and watch folders."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

from . import config

ACTIVE = ("analyzing", "sampling", "encoding", "verifying", "finalizing")
FINISHED = ("done", "skipped", "failed", "cancelled")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    root TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'convert',
    status TEXT NOT NULL DEFAULT 'queued',
    progress REAL NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    options TEXT NOT NULL DEFAULT '{}',
    detail TEXT NOT NULL DEFAULT '{}',
    source_size INTEGER NOT NULL DEFAULT 0,
    source_mtime REAL NOT NULL DEFAULT 0,
    output_size INTEGER NOT NULL DEFAULT 0,
    output_path TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    started REAL,
    finished REAL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS jobs_path ON jobs(path);
CREATE TABLE IF NOT EXISTS ledger (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    outcome TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    checked REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS savings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    root TEXT NOT NULL DEFAULT '',
    source_size INTEGER NOT NULL,
    output_size INTEGER NOT NULL,
    finished REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outcomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    finished REAL NOT NULL,
    kind TEXT NOT NULL,                  -- convert | test
    status TEXT NOT NULL,                -- done | skipped | failed
    category TEXT NOT NULL DEFAULT '',   -- why a file was kept or failed, in a few words
    root TEXT NOT NULL DEFAULT '',
    src_codec TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    hdr TEXT NOT NULL DEFAULT 'sdr',
    content TEXT NOT NULL DEFAULT '',
    bpp REAL NOT NULL DEFAULT 0,         -- source video bits per pixel per frame
    duration REAL NOT NULL DEFAULT 0,
    source_size INTEGER NOT NULL DEFAULT 0,
    output_size INTEGER NOT NULL DEFAULT 0,
    out_codec TEXT NOT NULL DEFAULT '',
    encoder TEXT NOT NULL DEFAULT '',
    config TEXT NOT NULL DEFAULT '',
    target REAL NOT NULL DEFAULT 0,      -- mean VMAF demanded of the samples (target plus margin)
    floor REAL NOT NULL DEFAULT 0,
    search_q INTEGER,                    -- what the sample search chose
    final_q INTEGER,                     -- what the verified output used, after any retry
    sample_mean REAL, sample_p1 REAL,    -- sample scores at search_q
    first_mean REAL, first_p1 REAL,      -- whole-file scores of the first full encode, at search_q
    vmaf_mean REAL, vmaf_p1 REAL,        -- whole-file scores of the accepted output
    trials INTEGER NOT NULL DEFAULT 0,   -- sample trials the search ran
    hinted INTEGER NOT NULL DEFAULT 0,   -- the search started from a learned value
    attempts INTEGER NOT NULL DEFAULT 0,
    search_seconds REAL NOT NULL DEFAULT 0,
    encode_seconds REAL NOT NULL DEFAULT 0,
    verify_seconds REAL NOT NULL DEFAULT 0,
    encode_fps REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS outcomes_finished ON outcomes(finished);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS watch (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    interval_minutes INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 1,
    options TEXT NOT NULL DEFAULT '{}',
    last_scan REAL
);
"""


class Database:
    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(config.DATA_DIR, "mediaconverter.db")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        columns = {r["name"] for r in self._conn.execute("PRAGMA table_info(jobs)")}
        if "kind" not in columns:  # databases created by 0.1.0
            self._conn.execute("ALTER TABLE jobs ADD COLUMN kind TEXT NOT NULL DEFAULT 'convert'")

    def _exec(self, sql: str, args: tuple = ()):
        with self._lock:
            return self._conn.execute(sql, args)

    # settings -------------------------------------------------------------
    def settings(self) -> dict:
        values = dict(config.DEFAULTS)
        for row in self._exec("SELECT key, value FROM settings"):
            if row["key"] in values:
                values[row["key"]] = json.loads(row["value"])
        return values

    def update_settings(self, changes: dict) -> dict:
        for key, value in changes.items():
            if key not in config.DEFAULTS:
                raise KeyError(key)
            default = config.DEFAULTS[key]
            if isinstance(default, bool):
                value = bool(value)
            elif isinstance(default, (int, float)):
                value = type(default)(value)
            else:
                value = str(value)
            self._exec("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, json.dumps(value)))
        return self.settings()

    # internal values that are not user settings (keys start with an underscore) ----
    def meta(self, key: str, default=None):
        row = self._exec("SELECT value FROM settings WHERE key=?", ("_" + key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_meta(self, key: str, value) -> None:
        self._exec("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   ("_" + key, json.dumps(value)))

    def add_outcome(self, **fields) -> None:
        cols = ", ".join(fields)
        self._exec(f"INSERT INTO outcomes({cols}) VALUES({','.join('?' * len(fields))})", tuple(fields.values()))

    def outcomes(self, since: float = 0.0, kind: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM outcomes WHERE finished >= ?", [since]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        return [dict(r) for r in self._exec(sql + " ORDER BY finished", tuple(args))]

    # jobs -----------------------------------------------------------------
    @staticmethod
    def _job(row) -> dict:
        job = dict(row)
        job["options"] = json.loads(job["options"])
        job["detail"] = json.loads(job["detail"])
        return job

    def add_job(self, path: str, root: str = "", options: dict | None = None, force: bool = False,
                kind: str = "convert") -> int | None:
        """Queue a file.

        Returns None when it is already queued or running, or when the ledger shows this exact
        file (same path, size and modification time) was analyzed before. force skips the ledger.
        """
        try:
            st = os.stat(path)
        except OSError:
            return None
        with self._lock:
            for row in self._exec("SELECT status FROM jobs WHERE path=? ORDER BY id DESC LIMIT 1", (path,)):
                if row["status"] == "queued" or row["status"] in ACTIVE:
                    return None
            if kind == "convert" and not force and self.ledger_seen(path, st.st_size, st.st_mtime):
                return None
            cur = self._exec(
                "INSERT INTO jobs(path, root, kind, options, source_size, source_mtime, created) VALUES(?,?,?,?,?,?,?)",
                (path, root, kind, json.dumps(options or {}), st.st_size, st.st_mtime, time.time()))
            return cur.lastrowid

    def claim_next(self) -> dict | None:
        with self._lock:
            row = self._exec("SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
            if row is None:
                return None
            self._exec("UPDATE jobs SET status='analyzing', progress=0, message='', started=? WHERE id=?", (time.time(), row["id"]))
            return self.get_job(row["id"])

    def get_job(self, job_id: int) -> dict | None:
        row = self._exec("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._job(row) if row else None

    def update_job(self, job_id: int, **fields) -> None:
        if "detail" in fields:
            fields["detail"] = json.dumps(fields["detail"])
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))

    def list_jobs(self, statuses: list[str] | None = None, limit: int = 200, offset: int = 0,
                  kind: str | None = None) -> list[dict]:
        sql, args, where = "SELECT * FROM jobs", [], []
        if statuses:
            where.append(f"status IN ({','.join('?' * len(statuses))})")
            args += statuses
        if kind:
            where.append("kind=?")
            args.append(kind)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY CASE WHEN status IN ('analyzing','sampling','encoding','verifying','finalizing') THEN 0 WHEN status='queued' THEN 1 ELSE 2 END, CASE WHEN status='queued' THEN id END, COALESCE(finished, created) DESC LIMIT ? OFFSET ?"
        return [self._job(r) for r in self._exec(sql, (*args, limit, offset))]

    def delete_jobs(self, statuses: tuple[str, ...], kind: str = "convert") -> int:
        cur = self._exec(f"DELETE FROM jobs WHERE kind=? AND status IN ({','.join('?' * len(statuses))})", (kind, *statuses))
        return cur.rowcount

    def delete_job(self, job_id: int) -> None:
        self._exec("DELETE FROM jobs WHERE id=?", (job_id,))

    def requeue_interrupted(self) -> None:
        self._exec(f"UPDATE jobs SET status='queued', progress=0, message='' WHERE status IN ({','.join('?' * len(ACTIVE))})", ACTIVE)

    def record_saving(self, path: str, root: str, source_size: int, output_size: int) -> None:
        """Permanent record of a completed conversion. Not affected by clearing history or the ledger."""
        self._exec("INSERT INTO savings(path, root, source_size, output_size, finished) VALUES(?,?,?,?,?)",
                   (path, root, source_size, output_size, time.time()))

    def stats(self) -> dict:
        """Dashboard totals. Savings count from the last statistics reset."""
        counts = {r["status"]: r["n"] for r in self._exec("SELECT status, COUNT(*) n FROM jobs WHERE kind='convert' GROUP BY status")}
        row = self._exec("SELECT COALESCE(SUM(source_size - output_size),0) saved, COALESCE(SUM(source_size),0) src, "
                         "COALESCE(SUM(output_size),0) out, COUNT(*) n FROM savings WHERE finished >= ?",
                         (self.meta("stats_since", 0.0),)).fetchone()
        return {"counts": counts, "saved_bytes": row["saved"], "converted_source_bytes": row["src"],
                "converted_output_bytes": row["out"], "converted": row["n"]}

    def savings_report(self, days: int = 30) -> dict:
        since = self.meta("stats_since", 0.0)
        by_root = [dict(r) for r in self._exec(
            "SELECT root, COUNT(*) files, SUM(source_size) source_bytes, SUM(output_size) output_bytes "
            "FROM savings WHERE finished >= ? GROUP BY root ORDER BY SUM(source_size - output_size) DESC", (since,))]
        by_day = [dict(r) for r in self._exec(
            "SELECT date(finished, 'unixepoch', 'localtime') day, COUNT(*) files, SUM(source_size) source_bytes, "
            "SUM(output_size) output_bytes FROM savings WHERE finished >= ? GROUP BY day ORDER BY day DESC",
            (max(since, time.time() - days * 86400),))]
        return {"by_root": by_root, "by_day": by_day}

    # ledger: every file that has been analyzed, so nothing is checked twice ----
    def ledger_seen(self, path: str, size: int, mtime: float) -> dict | None:
        row = self._exec("SELECT * FROM ledger WHERE path=?", (path,)).fetchone()
        if row and row["size"] == size and abs(row["mtime"] - mtime) < 2:
            return dict(row)
        return None

    def ledger_put(self, path: str, outcome: str, reason: str = "", version: str = "") -> None:
        try:
            st = os.stat(path)
        except OSError:
            return
        self._exec("INSERT INTO ledger(path, size, mtime, outcome, reason, version, checked) VALUES(?,?,?,?,?,?,?) "
                   "ON CONFLICT(path) DO UPDATE SET size=excluded.size, mtime=excluded.mtime, outcome=excluded.outcome, "
                   "reason=excluded.reason, version=excluded.version, checked=excluded.checked",
                   (path, st.st_size, st.st_mtime, outcome, reason, version, time.time()))

    def ledger_stats(self) -> dict:
        return {r["outcome"]: r["n"] for r in self._exec("SELECT outcome, COUNT(*) n FROM ledger GROUP BY outcome")}

    def ledger_clear(self, outcome: str | None = None) -> int:
        cur = self._exec("DELETE FROM ledger WHERE outcome=?", (outcome,)) if outcome else self._exec("DELETE FROM ledger")
        return cur.rowcount

    # watch folders ----------------------------------------------------------
    def watches(self) -> list[dict]:
        return [dict(r) | {"options": json.loads(r["options"]), "enabled": bool(r["enabled"])} for r in self._exec("SELECT * FROM watch ORDER BY path")]

    def add_watch(self, path: str, interval_minutes: int, options: dict | None = None) -> int:
        cur = self._exec("INSERT INTO watch(path, interval_minutes, options) VALUES(?,?,?)", (path, max(1, interval_minutes), json.dumps(options or {})))
        return cur.lastrowid

    def update_watch(self, watch_id: int, **fields) -> None:
        if "options" in fields:
            fields["options"] = json.dumps(fields["options"])
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE watch SET {cols} WHERE id=?", (*fields.values(), watch_id))

    def delete_watch(self, watch_id: int) -> None:
        self._exec("DELETE FROM watch WHERE id=?", (watch_id,))
