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
        self.path = path or os.path.join(config.DATA_DIR, "videoconverter.db")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)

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

    # jobs -----------------------------------------------------------------
    @staticmethod
    def _job(row) -> dict:
        job = dict(row)
        job["options"] = json.loads(job["options"])
        job["detail"] = json.loads(job["detail"])
        return job

    def add_job(self, path: str, root: str = "", options: dict | None = None) -> int | None:
        """Queue a file. Returns None when it is already queued, running, or finished unchanged."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        with self._lock:
            for row in self._exec("SELECT status, source_size, source_mtime FROM jobs WHERE path=? ORDER BY id DESC LIMIT 1", (path,)):
                if row["status"] == "queued" or row["status"] in ACTIVE:
                    return None
                if row["status"] in ("done", "skipped") and row["source_size"] == st.st_size and abs(row["source_mtime"] - st.st_mtime) < 2:
                    return None
            cur = self._exec(
                "INSERT INTO jobs(path, root, options, source_size, source_mtime, created) VALUES(?,?,?,?,?,?)",
                (path, root, json.dumps(options or {}), st.st_size, st.st_mtime, time.time()))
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

    def list_jobs(self, statuses: list[str] | None = None, limit: int = 200, offset: int = 0) -> list[dict]:
        sql, args = "SELECT * FROM jobs", []
        if statuses:
            sql += f" WHERE status IN ({','.join('?' * len(statuses))})"
            args += statuses
        sql += " ORDER BY CASE WHEN status IN ('analyzing','sampling','encoding','verifying','finalizing') THEN 0 WHEN status='queued' THEN 1 ELSE 2 END, CASE WHEN status='queued' THEN id END, COALESCE(finished, created) DESC LIMIT ? OFFSET ?"
        return [self._job(r) for r in self._exec(sql, (*args, limit, offset))]

    def delete_jobs(self, statuses: tuple[str, ...]) -> int:
        cur = self._exec(f"DELETE FROM jobs WHERE status IN ({','.join('?' * len(statuses))})", statuses)
        return cur.rowcount

    def delete_job(self, job_id: int) -> None:
        self._exec("DELETE FROM jobs WHERE id=?", (job_id,))

    def requeue_interrupted(self) -> None:
        self._exec(f"UPDATE jobs SET status='queued', progress=0, message='' WHERE status IN ({','.join('?' * len(ACTIVE))})", ACTIVE)

    def stats(self) -> dict:
        counts = {r["status"]: r["n"] for r in self._exec("SELECT status, COUNT(*) n FROM jobs GROUP BY status")}
        row = self._exec("SELECT COALESCE(SUM(source_size - output_size),0) saved, COALESCE(SUM(source_size),0) src, COUNT(*) n FROM jobs WHERE status='done'").fetchone()
        return {"counts": counts, "saved_bytes": row["saved"], "converted_source_bytes": row["src"], "converted": row["n"]}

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
