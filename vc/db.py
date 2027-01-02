"""SQLite storage for jobs, settings and watch folders."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

from . import config

ACTIVE = ("analyzing", "sampling", "encoding", "verifying", "finalizing")
READ_ROWS = 2000   # rows one statement of a whole-library reading takes; the lock is free for other requests between two
NO_BACKUP_ACK = "no_backup_ack"   # meta: who dismissed the standing warning that originals are deleted, and when
FINISHED = ("done", "skipped", "failed", "cancelled")

# A note on the comments below: an older SQLite (seen on 3.45; 3.53 does not) finds the end of the column before a dropped last column by
# looking back for a comma, also inside a comment. The app never drops a column, but a test that makes an older
# database does, so a comment that stands before a table's last column holds no comma.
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
    finished REAL,
    facts TEXT,                          -- what a look at the waiting file found, for ordering the queue
    estimate INTEGER,                    -- bytes this file is expected to save; NULL until looked at
    place REAL,                          -- set by Move to top (negative) or Move to bottom (positive); NULL = where the queue order puts it
    front REAL,                          -- set by Retry (the time of the press): ahead of every waiting file without one, earliest first; NULL otherwise
    reason TEXT,                         -- a finished job's reason for History's second filter (learn.reason); NULL until it finishes
    warned TEXT,                         -- the kinds of its warnings; a comma stands before and after each; empty for none
    start_now INTEGER NOT NULL DEFAULT 0 -- Start was pressed on this waiting file: it runs although the queue is paused
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS jobs_path ON jobs(path);
CREATE INDEX IF NOT EXISTS jobs_output_path ON jobs(output_path);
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
    path TEXT NOT NULL DEFAULT '',       -- the file, since 0.11.0; older rows have only root, the folder that was queued
    src_codec TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    hdr TEXT NOT NULL DEFAULT 'sdr',
    content TEXT NOT NULL DEFAULT '',
    bpp REAL NOT NULL DEFAULT 0,         -- source video bits per pixel per frame
    fps REAL NOT NULL DEFAULT 0,         -- source frame rate; 0 where it is not known (rows from before it was kept)
    duration REAL NOT NULL DEFAULT 0,
    source_size INTEGER NOT NULL DEFAULT 0,
    output_size INTEGER NOT NULL DEFAULT 0,
    predicted_size INTEGER NOT NULL DEFAULT 0,  -- whole-file size the sample search predicted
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
    encode_fps REAL NOT NULL DEFAULT 0,
    scored_4k INTEGER                    -- 1 when the 4K quality model scored it, 0 the normal one; empty before 0.17.1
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
CREATE TABLE IF NOT EXISTS issues (      -- files whose result points at something the program should handle better
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    kind TEXT NOT NULL,                  -- a key of issues.KINDS
    message TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}',     -- the figures behind the message
    job INTEGER,                         -- the job that found it
    version TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    severity TEXT,                       -- 'error': the job failed with it; 'warning': the job went on and finished
    dismissed REAL,                      -- when someone dismissed it
    resolved REAL,                       -- when a later run of the file passed
    UNIQUE(path, kind)
);
CREATE TABLE IF NOT EXISTS backups (     -- originals the app itself moved to the backup folder (only these are ever cleaned up by age)
    path TEXT PRIMARY KEY,               -- where the original lies now
    source TEXT NOT NULL,                -- where it was in the library
    output TEXT NOT NULL DEFAULT '',     -- the converted file that took its place
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    made REAL NOT NULL,                  -- when it was backed up
    job INTEGER
);
CREATE TABLE IF NOT EXISTS catalog (     -- what a Test bench scan read from each file's header
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    traits TEXT NOT NULL DEFAULT '{}',   -- empty when the file could not be read
    facts TEXT NOT NULL DEFAULT '{}'     -- the fields the support check needs
);
"""


class _Result:
    """What a statement returned, already read: its rows, and the counts a cursor would give."""
    __slots__ = ("_rows", "_next", "rowcount", "lastrowid")

    def __init__(self, rows: list, rowcount: int, lastrowid):
        self._rows, self._next, self.rowcount, self.lastrowid = rows, 0, rowcount, lastrowid

    def fetchone(self):
        if self._next >= len(self._rows):
            return None
        self._next += 1
        return self._rows[self._next - 1]

    def fetchall(self) -> list:
        rest, self._next = self._rows[self._next:], len(self._rows)
        return rest

    def __iter__(self):
        return iter(self.fetchall())


def _like(text: str) -> str:
    """`text` as a literal inside a LIKE pattern (with ESCAPE '\\'): % and _ in file names are plain characters."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def job_number(text: str) -> int | None:
    """The job number typed into a filter box, or None when the text is not one: digits alone, a "#" before them allowed.

    Numbers SQLite cannot hold as an id are no job's number."""
    digits = text.strip().removeprefix("#").strip()
    if not digits.isascii() or not digits.isdigit() or len(digits) > 18:
        return None
    return int(digits)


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
        outcome_columns = {r["name"] for r in self._conn.execute("PRAGMA table_info(outcomes)")}
        if "predicted_size" not in outcome_columns:  # 0.4.0
            self._conn.execute("ALTER TABLE outcomes ADD COLUMN predicted_size INTEGER NOT NULL DEFAULT 0")
        if "path" not in outcome_columns:  # 0.11.0: the Statistics page counts by library folder
            self._conn.execute("ALTER TABLE outcomes ADD COLUMN path TEXT NOT NULL DEFAULT ''")
        if "scored_4k" not in outcome_columns:  # 0.17.1: which quality model scored the file; empty in older rows
            self._conn.execute("ALTER TABLE outcomes ADD COLUMN scored_4k INTEGER")
        if "fps" not in outcome_columns:  # 0.19.0: the possible savings weigh earlier files by frame rate too
            self._conn.execute("ALTER TABLE outcomes ADD COLUMN fps REAL NOT NULL DEFAULT 0")
        # After the column exists (it does not in a database from before 0.11.0 until the line above has run).
        self._conn.execute("CREATE INDEX IF NOT EXISTS outcomes_path ON outcomes(path)")  # 0.12.0: one file's results, for the file list
        if "estimate" not in columns:  # databases created before 0.4.0
            self._conn.execute("ALTER TABLE jobs ADD COLUMN facts TEXT")
            self._conn.execute("ALTER TABLE jobs ADD COLUMN estimate INTEGER")
        if "place" not in columns:
            self._conn.execute("ALTER TABLE jobs ADD COLUMN place REAL")
            self._conn.execute("ALTER TABLE jobs ADD COLUMN start_now INTEGER NOT NULL DEFAULT 0")
        if "front" not in columns:   # a retried file runs next, whatever the queue order
            self._conn.execute("ALTER TABLE jobs ADD COLUMN front REAL")
        if "reason" not in columns:  # 0.15.0: History's second filter
            self._conn.execute("ALTER TABLE jobs ADD COLUMN reason TEXT")
            self._conn.execute("ALTER TABLE jobs ADD COLUMN warned TEXT")
        self._conn.execute("CREATE INDEX IF NOT EXISTS jobs_reason ON jobs(reason)")
        if "severity" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(issues)")}:   # 0.18.0: errors and warnings
            self._conn.execute("ALTER TABLE issues ADD COLUMN severity TEXT")
        # An entry from before 0.18.0 takes the side of its job: an error when that job failed, a warning when it
        # went on. Where the job is no longer in the history, the kinds that only a failure lists are errors.
        self._conn.execute(
            "UPDATE issues SET severity = CASE "
            "WHEN (SELECT status FROM jobs WHERE jobs.id = issues.job) = 'failed' THEN 'error' "
            "WHEN (SELECT status FROM jobs WHERE jobs.id = issues.job) IS NOT NULL THEN 'warning' "
            "WHEN kind IN ('ceiling', 'sampling_fallback') THEN 'warning' ELSE 'error' END WHERE severity IS NULL")
        self._label_finished()
        # The list of the one-time subtitle mark tool of 0.15.0, which is gone since 0.15.1.
        self._conn.execute("DELETE FROM settings WHERE key='_submark'")

    def _label_finished(self) -> None:
        """Give every finished job that has none its reason and warnings: the entries a database held before 0.15.0."""
        while True:
            rows = self._conn.execute(f"SELECT * FROM jobs WHERE reason IS NULL AND status IN ({','.join('?' * len(FINISHED))}) LIMIT 500", FINISHED).fetchall()
            if not rows:
                return
            self._conn.execute("BEGIN")
            for row in rows:
                self._conn.execute("UPDATE jobs SET reason=?, warned=? WHERE id=?", (*self._labels(self._job(row)), row["id"]))
            self._conn.execute("COMMIT")

    @staticmethod
    def _labels(job: dict) -> tuple[str, str]:
        from . import learn   # learn knows the reasons; it does not import this module
        kinds = sorted({str(w.get("kind")) for w in (job.get("detail") or {}).get("warnings") or [] if w.get("kind")})
        return learn.reason(job), "," + ",".join(kinds) + "," if kinds else ""

    def _exec(self, sql: str, args: tuple = ()) -> "_Result":
        """Run one statement and read everything it returns while the lock is held.

        Every thread shares this one connection and its cache of prepared statements. A cursor
        handed out to be read after the lock is released can have its statement reset by another
        thread running the same SQL, and the row then reads as empty (a job without options, a
        setting without a value). So no live cursor ever leaves this method.
        """
        with self._lock:
            cur = self._conn.execute(sql, args)
            rows = cur.fetchall() if cur.description is not None else []
            return _Result(rows, cur.rowcount, cur.lastrowid)

    # settings -------------------------------------------------------------
    def settings(self) -> dict:
        values = dict(config.DEFAULTS)
        for row in self._exec("SELECT key, value FROM settings"):
            if row["key"] in values:
                values[row["key"]] = config.carried_over(row["key"], json.loads(row["value"]))
        return values

    def update_settings(self, changes: dict) -> dict:
        if not isinstance(changes, dict):
            raise ValueError("settings must be given as names and values")
        cleaned = {}
        for key, value in changes.items():  # check everything before anything is saved
            if key in config.RETIRED or key in config.JOB_ONLY:
                continue   # a setting of an earlier version: left out, so its pages and exports still save
            if key not in config.DEFAULTS:
                raise KeyError(key)
            cleaned[key] = config.clean_setting(key, value)
        for key, value in cleaned.items():
            self._exec("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, json.dumps(value)))
        saved = self.settings()
        if not config.deletes_originals(saved):
            # The acknowledgement of "originals are deleted" holds only for as long as they are: once a backup folder is
            # set or replace mode is left, it is gone, so the warning stands again the next time deletion is turned on.
            self._exec("DELETE FROM settings WHERE key=?", ("_" + NO_BACKUP_ACK,))
        return saved

    def factory_reset(self, keep_learned: bool) -> dict:
        """Empty everything the app has recorded or been told, except the accounts (auth.Accounts.clear_all does those).

        Gone: settings, watch folders, queue and history, Test bench results, issues, the files
        already processed, the library scan, the record of backups, statistics and the roles of
        storage locations. With `keep_learned` the results that steer the learned quality
        settings stay, without their file names and counted in no statistic.
        """
        keep = ["_outcomes_backfilled", "_reset_admin_applied", "_backups_backfilled",
                "_app_version", "_app_backup_last", "_app_backup_good", "_app_backup_daily_try"]   # app backups are not touched by a reset
        with self._lock:
            counts = {t: self._conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in ("jobs", "ledger", "savings", "issues", "catalog", "watch", "backups", "outcomes")}
            for table in ("jobs", "ledger", "savings", "issues", "catalog", "watch", "backups"):
                self._conn.execute(f"DELETE FROM {table}")
            if keep_learned:
                keep.append("_learning_since")
                self._conn.execute("UPDATE outcomes SET path=''")
            else:
                self._conn.execute("DELETE FROM outcomes")
            self._conn.execute(f"DELETE FROM settings WHERE key NOT IN ({','.join('?' * len(keep))})", keep)
        if keep_learned:
            self.set_meta("stats_since", time.time())  # the kept results count in no statistic
        return counts

    # internal values that are not user settings (keys start with an underscore) ----
    def meta(self, key: str, default=None):
        row = self._exec("SELECT value FROM settings WHERE key=?", ("_" + key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def forget_meta(self, key: str) -> None:
        self.set_meta(key, None, wiped=True)

    def set_meta(self, key: str, value, wiped: bool = False) -> None:
        """Store an internal value; None removes it. With `wiped` the bytes the earlier value took are overwritten with
        zeros as they are freed, so nothing of it stays in the file for a copy of the database to carry (vc/monitor.py)."""
        with self._lock:
            before = self._conn.execute("PRAGMA secure_delete").fetchone()[0] if wiped else None
            if wiped:
                self._conn.execute("PRAGMA secure_delete=ON")
            try:
                if value is None:
                    self._conn.execute("DELETE FROM settings WHERE key=?", ("_" + key,))
                else:
                    self._conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                                       ("_" + key, json.dumps(value)))
            finally:
                if wiped:
                    self._conn.execute(f"PRAGMA secure_delete={int(before)}")

    def add_outcome(self, **fields) -> None:
        cols = ", ".join(fields)
        self._exec(f"INSERT INTO outcomes({cols}) VALUES({','.join('?' * len(fields))})", tuple(fields.values()))

    def outcomes(self, since: float = 0.0, kind: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM outcomes WHERE finished >= ?", [since]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        return [dict(r) for r in self._exec(sql + " ORDER BY finished", tuple(args))]

    def forget_last_outcome(self, path: str, status: str) -> int:
        """Take the latest result of this file with this status out of Statistics: a verdict the program got wrong (vc/recheck.py)."""
        return self._exec("DELETE FROM outcomes WHERE id = (SELECT id FROM outcomes WHERE kind='convert' AND path=? AND status=? "
                          "ORDER BY finished DESC, id DESC LIMIT 1)", (path, status)).rowcount

    def backfill_outcomes(self, record) -> int:
        """Once: carry over what was finished before outcomes were kept.

        History rows go through `record`. Conversions whose history row was cleared survive only in
        the savings table, and are carried over with what that table knows about them. Only results
        older than the first outcome on record are touched, so nothing is counted twice.
        """
        if self.meta("outcomes_backfilled"):
            return 0
        first = self._exec("SELECT MIN(finished) FROM outcomes").fetchone()[0] or float("inf")
        added, known = 0, set()
        for job in self.list_jobs(list(FINISHED), 1_000_000, 0, kind="convert"):
            if job["status"] != "cancelled" and (job["finished"] or 0) < first and (job["detail"] or {}).get("source"):
                record(job)
                known.add(job["path"])
                added += 1
        for row in self._exec("SELECT * FROM savings WHERE finished < ? ORDER BY finished", (first,)).fetchall():
            if row["path"] not in known:
                self.add_outcome(finished=row["finished"], kind="convert", status="done", category="Converted", root=row["root"], hdr="",
                                 source_size=row["source_size"], output_size=row["output_size"])
                added += 1
        self.set_meta("outcomes_backfilled", True)
        return added

    def outcome_count(self) -> int:
        return self._exec("SELECT COUNT(*) FROM outcomes").fetchone()[0]

    # jobs -----------------------------------------------------------------
    @staticmethod
    def _job(row) -> dict:
        job = dict(row)
        job["options"] = json.loads(job["options"])
        job["detail"] = json.loads(job["detail"])
        job["facts"] = json.loads(job["facts"]) if job.get("facts") else None
        if job.get("status") == "skipped":
            from . import learn   # learn knows the reasons; it does not import this module
            # Kept for a good reason (the settings ask for it, or nothing is to be gained): the page shows it in green.
            job["kept_ok"] = learn.kept_as_intended(job.get("reason") or learn.reason(job))
        return job

    def add_job(self, path: str, root: str = "", options: dict | None = None, force: bool = False,
                kind: str = "convert", run: str | None = None) -> int | None:
        """Queue a file.

        Returns None when it is already queued or running, or when the ledger shows this exact
        file (same path, size and modification time) was analyzed before. force skips the ledger.
        `run` names a run of a test profile: the same file may then wait or run once for every
        run, beside other tests of it, so one file can be tested under several settings. It still
        never runs beside a conversion or a check of the same file.
        """
        try:
            st = os.stat(path)
        except OSError:
            return None
        with self._lock:
            for row in self._exec("SELECT status, kind, options FROM jobs WHERE path=? ORDER BY id DESC", (path,)):
                if row["status"] == "queued" or row["status"] in ACTIVE:
                    theirs = json.loads(row["options"] or "{}")
                    their_run = f"{theirs['test_profile']}\x1f{theirs.get('test_run', '')}" if "test_profile" in theirs else None
                    if run is None or kind != "test" or row["kind"] != "test" or their_run == run:
                        return None
            if kind == "convert" and not force and self.ledger_seen(path, st.st_size, st.st_mtime):
                return None
            cur = self._exec(
                "INSERT INTO jobs(path, root, kind, options, source_size, source_mtime, created) VALUES(?,?,?,?,?,?,?)",
                (path, root, kind, json.dumps(options or {}), st.st_size, st.st_mtime, time.time()))
            return cur.lastrowid

    # Waiting jobs in the order they will run. "savings" puts the biggest possible savings first;
    # files not looked at yet keep their place in line behind those that have an estimate.
    # The order waiting files are taken in, and shown in: the same text for both, or the Rundown would show one
    # order and the worker take another. A file somebody started goes first; then the files somebody pressed Retry
    # on (`front`, in the order of the presses), the files moved to the top (the latest move first), the files
    # nobody moved in the chosen queue order, and the files moved to the bottom. Each part is separated by ", "
    # and holds none itself: list_jobs splits the text there.
    QUEUE_ORDER = {"added": "start_now DESC, front IS NULL, front, COALESCE(place,0), id",
                   "savings": "start_now DESC, front IS NULL, front, COALESCE(place,0), estimate IS NULL, estimate DESC, id"}
    QUEUE_BACKWARDS = {"added": "start_now, front IS NULL DESC, front DESC, COALESCE(place,0) DESC, id DESC",
                       "savings": "start_now, front IS NULL DESC, front DESC, COALESCE(place,0) DESC, estimate IS NULL DESC, estimate, id DESC"}

    def claim_next(self, order: str = "added", started_only: bool = False) -> dict | None:
        """Take the next waiting file. With `started_only`, only one that Start was pressed on (the queue is paused)."""
        with self._lock:
            only = " AND start_now=1" if started_only else ""
            row = self._exec(f"SELECT * FROM jobs WHERE status='queued'{only} ORDER BY {self.QUEUE_ORDER.get(order, self.QUEUE_ORDER['added'])} LIMIT 1").fetchone()
            if row is None:
                return None
            self._exec("UPDATE jobs SET status='analyzing', progress=0, message='', started=? WHERE id=?", (time.time(), row["id"]))
            return self.get_job(row["id"])

    def move_job(self, job_id: int, to: str) -> bool:
        """Put a waiting file at the top or the bottom of the queue. One row is written, however long the queue is.

        The top is the top: while retried files wait in front of the line, a file moved to the top goes ahead of
        them too. A file moved to the bottom gives up the place a Retry gave it.
        """
        with self._lock:
            edge = self._exec("SELECT MIN(place) low, MAX(place) high, MIN(front) first FROM jobs WHERE status='queued' AND id != ?", (job_id,)).fetchone()
            place = min(edge["low"] or 0, 0) - 1 if to == "top" else max(edge["high"] or 0, 0) + 1
            front = edge["first"] - 1 if to == "top" and edge["first"] is not None else None
            return self._exec("UPDATE jobs SET place=?, front=? WHERE id=? AND status='queued'", (place, front, job_id)).rowcount > 0

    def retry_job(self, job_id: int, source_size: int, source_mtime: float) -> bool:
        """Put a finished job back in line to run next: ahead of every waiting file but those retried before it and one that was started.

        This holds whatever the queue order is. The time of the press is the place, so several retried files
        run in the order they were pressed. False when the job is not a finished one any more.
        """
        marks = ",".join("?" * len(FINISHED))
        return self._exec(
            "UPDATE jobs SET status='queued', place=NULL, front=?, start_now=0, progress=0, message='', detail='{}', output_size=0, output_path='', "
            f"source_size=?, source_mtime=?, started=NULL, finished=NULL WHERE id=? AND status IN ({marks})",
            (time.time(), source_size, source_mtime, job_id, *FINISHED)).rowcount > 0

    def start_job(self, job_id: int) -> bool:
        """Mark a waiting file to run although the queue is paused."""
        return self._exec("UPDATE jobs SET start_now=1 WHERE id=? AND status='queued'", (job_id,)).rowcount > 0

    def queue_edges(self, order: str = "added") -> tuple[int | None, int | None]:
        """Ids of the first and the last waiting file in the queue's order."""
        by = self.QUEUE_ORDER.get(order, self.QUEUE_ORDER["added"])
        back = self.QUEUE_BACKWARDS.get(order, self.QUEUE_BACKWARDS["added"])
        first = self._exec(f"SELECT id FROM jobs WHERE status='queued' ORDER BY {by} LIMIT 1").fetchone()
        last = self._exec(f"SELECT id FROM jobs WHERE status='queued' ORDER BY {back} LIMIT 1").fetchone()
        return (first["id"] if first else None, last["id"] if last else None)

    def get_job(self, job_id: int) -> dict | None:
        row = self._exec("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._job(row) if row else None

    def update_job(self, job_id: int, **fields) -> None:
        for key in ("detail", "facts"):
            if key in fields:
                fields[key] = json.dumps(fields[key])
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))
        if fields.get("status") in FINISHED or ("detail" in fields and "status" not in fields):
            # A job that has finished, or a finished one whose details changed (an original restored): what History files it under.
            job = self.get_job(job_id)
            if job and job["status"] in FINISHED:
                self._exec("UPDATE jobs SET reason=?, warned=? WHERE id=?", (*self._labels(job), job_id))

    def waiting(self, looked_at: bool, limit: int = 100000) -> list[dict]:
        """Queued jobs that have, or have not yet, been looked at for an estimate."""
        sql = f"SELECT * FROM jobs WHERE status='queued' AND facts IS {'NOT ' if looked_at else ''}NULL ORDER BY id LIMIT ?"
        return [self._job(r) for r in self._exec(sql, (limit,))]

    # for the queue's finish estimate (vc/eta.py): narrow reads, nothing else is needed of these rows
    def recent_outcomes(self, limit: int) -> list[dict]:
        """The newest results of conversions that were worked on, newest first: what kind of file each was and the seconds its steps took."""
        return [dict(r) for r in self._exec(
            "SELECT finished, status, width, height, hdr, bpp, source_size, search_seconds, encode_seconds, verify_seconds "
            "FROM outcomes WHERE kind='convert' AND COALESCE(search_seconds, 0) + COALESCE(encode_seconds, 0) + COALESCE(verify_seconds, 0) > 0 "
            "ORDER BY finished DESC, id DESC LIMIT ?", (limit,))]

    def waiting_sizes(self) -> list[tuple[int, str | None]]:
        """Every waiting file's size and the facts of its header, as stored (JSON text or nothing)."""
        return [(r["source_size"], r["facts"]) for r in self._exec("SELECT source_size, facts FROM jobs WHERE status='queued'")]

    def running_sizes(self) -> list[tuple[int, str | None, float | None]]:
        """The same for every file in work, with when it started."""
        return [(r["source_size"], r["facts"], r["started"]) for r in self._exec(f"SELECT source_size, facts, started FROM jobs WHERE status IN ({','.join('?' * len(ACTIVE))})", ACTIVE)]

    def forget_estimates(self) -> None:
        self._exec("UPDATE jobs SET facts=NULL, estimate=NULL WHERE status='queued'")

    def read_headers_again(self) -> int:
        """Have every waiting file's header read once more, keeping the figure it has until then. Returns how many files."""
        return self._exec("UPDATE jobs SET facts=NULL WHERE status='queued' AND facts IS NOT NULL").rowcount

    FPS_CHUNK = 2000

    def fill_outcome_fps(self) -> int:
        """Give earlier results the frame rate of their source, from the record of the job that made them. Returns how many were filled.

        Results from before the frame rate was kept have none. The job's record still holds it unless History
        was cleared; a result without one counts as 24 pictures a second wherever the rate is asked for.
        Read and written in pieces, so that no request waits behind it for long.
        """
        found: dict[str, float] = {}
        last = 0
        while True:
            try:
                rows = self._exec("SELECT id, path, json_extract(detail, '$.source.fps') AS fps FROM jobs "
                                  "WHERE id > ? AND kind != 'check' AND detail IS NOT NULL ORDER BY id LIMIT ?", (last, self.FPS_CHUNK)).fetchall()
            except sqlite3.Error:   # an SQLite without JSON functions, or a record that is not JSON: the rows stay as they are
                return 0
            if not rows:
                break
            last = rows[-1]["id"]
            for r in rows:
                if isinstance(r["fps"], (int, float)) and r["fps"] > 0:
                    found[r["path"]] = round(float(r["fps"]), 3)
        wanted = [r["path"] for r in self._exec("SELECT DISTINCT path FROM outcomes WHERE fps = 0 AND path != ''")]
        fill = [(found[path], path) for path in wanted if path in found]
        for start in range(0, len(fill), self.FPS_CHUNK):
            with self._lock:
                self._conn.execute("BEGIN")
                try:
                    self._conn.executemany("UPDATE outcomes SET fps=? WHERE path=? AND fps = 0", fill[start:start + self.FPS_CHUNK])
                finally:
                    self._conn.execute("COMMIT")
        return len(fill)

    def queue_savings(self, folder: str = "") -> dict:
        """The possible savings of the waiting conversions, added up: the figures the Rundown shows file by file.

        `files` wait, `unread` of them have no figure yet (their header has not been read), and `bytes` is
        the sum over the others; a file likely to be left untouched counts as nothing. `folder` narrows it
        to one library folder, as it narrows the page's other figures. One statement over the waiting rows.
        """
        where, args = "status='queued' AND kind='convert'", []
        if folder:
            where += " AND path LIKE ? ESCAPE '\\'"
            args.append(_like(folder.rstrip("/") + "/") + "%")
        row = self._exec(f"SELECT COUNT(*) n, COALESCE(SUM(estimate), 0) b, COALESCE(SUM(estimate IS NULL), 0) u FROM jobs WHERE {where}", tuple(args)).fetchone()
        return {"files": row["n"], "unread": row["u"], "bytes": row["b"]}

    def set_estimates(self, estimates: dict[int, int]) -> None:
        """Possible savings in bytes per job id, written in one transaction."""
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                self._conn.executemany("UPDATE jobs SET estimate=? WHERE id=? AND status='queued'", [(v, k) for k, v in estimates.items()])
            finally:
                self._conn.execute("COMMIT")

    @staticmethod
    def _job_filter(statuses, kind, name: str = "", sub: str = "") -> tuple[str, list]:
        """The WHERE part shared by a job list and its count: statuses, kinds, text the file's path must contain
        (or, when the text is a number, the job of that number: `job_number`), and `sub`, History's second filter: "w:<kind>" for a warning the job carries, "r:<reason>" for its reason."""
        args, where = [], []
        if statuses:
            where.append(f"status IN ({','.join('?' * len(statuses))})")
            args += statuses
        if kind:  # one kind, or several
            kinds = [kind] if isinstance(kind, str) else list(kind)
            where.append(f"kind IN ({','.join('?' * len(kinds))})")
            args += kinds
        if name:  # as typed: % and _ are letters here, not wildcards
            like = "%" + name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            number = job_number(name)
            if number is None:
                where.append("path LIKE ? ESCAPE '\\'")
                args.append(like)
            else:  # a number is also the job the pages and the log name by it; a name can hold the same digits
                where.append("(path LIKE ? ESCAPE '\\' OR id = ?)")
                args += [like, number]
        if sub.startswith("r:"):
            where.append("reason = ?")
            args.append(sub[2:])
        elif sub.startswith("w:"):
            where.append("instr(warned, ?) > 0")
            args.append("," + sub[2:] + ",")
        return (" WHERE " + " AND ".join(where) if where else ""), args

    def list_jobs(self, statuses: list[str] | None = None, limit: int = 200, offset: int = 0,
                  kind: str | tuple | None = None, order: str = "added", name: str = "", sub: str = "") -> list[dict]:
        """One page of jobs. `order` "status" is for History: failed first, then kept, cancelled and converted, newest first in each."""
        where, args = self._job_filter(statuses, kind, name, sub)
        sql = "SELECT * FROM jobs" + where
        if order == "status":
            sql += " ORDER BY CASE status WHEN 'failed' THEN 0 WHEN 'skipped' THEN 1 WHEN 'cancelled' THEN 2 WHEN 'done' THEN 3 ELSE 4 END, COALESCE(finished, created) DESC, id DESC LIMIT ? OFFSET ?"
        else:
            # waiting files in the order they are taken (QUEUE_ORDER), each part applied to waiting files only
            parts = self.QUEUE_ORDER.get(order, self.QUEUE_ORDER["added"]).split(", ")
            queued = ", ".join(f"CASE WHEN status='queued' THEN {part.removesuffix(' DESC')} END" + (" DESC" if part.endswith(" DESC") else "") for part in parts)
            sql += (" ORDER BY CASE WHEN status IN ('analyzing','sampling','encoding','verifying','finalizing') THEN 0 WHEN status='queued' THEN 1 ELSE 2 END, "
                    + queued + ", COALESCE(finished, created) DESC LIMIT ? OFFSET ?")
        return [self._job(r) for r in self._exec(sql, (*args, limit, offset))]

    # for the log export: a library of any size, read in pieces --------------------------------------
    def finished_ids(self) -> list[int]:
        """The ids of every finished job, newest first."""
        marks = ",".join("?" * len(FINISHED))
        return [r["id"] for r in self._exec(f"SELECT id FROM jobs WHERE status IN ({marks}) ORDER BY COALESCE(finished, created) DESC, id DESC", FINISHED)]

    def jobs_by_id(self, ids: list[int]) -> list[dict]:
        """These jobs in full, in the order asked for. An id that is gone meanwhile is left out."""
        if not ids:
            return []
        found = {r["id"]: self._job(r) for r in self._exec(f"SELECT * FROM jobs WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))}
        return [found[i] for i in ids if i in found]

    # for the read-only monitoring (vc/monitor.py): narrow reads of a period ----------------------------
    def finished_since(self, since: float) -> list[dict]:
        """What finished from `since` on, as figures: number, kind, status, reason, time, sizes, the possible saving it
        was given, and how many encodes a conversion took. No path."""
        marks = ",".join("?" * len(FINISHED))
        rows = []
        for r in self._exec(f"SELECT id, kind, status, reason, finished, source_size, output_size, estimate, "
                            f"CASE WHEN status='done' THEN detail ELSE NULL END AS detail FROM jobs "
                            f"WHERE status IN ({marks}) AND kind != 'test' AND finished >= ? ORDER BY finished, id", (*FINISHED, since)):
            row = dict(r)
            attempts = 0
            if row.pop("detail", None):
                try:
                    attempts = len(json.loads(r["detail"]).get("attempts") or [])
                except (ValueError, AttributeError, TypeError):
                    attempts = 0
            rows.append({**row, "attempts": attempts})
        return rows

    def finished_between(self, since: float, until: float) -> list[int]:
        """The numbers of the jobs that finished in the period, newest first."""
        marks = ",".join("?" * len(FINISHED))
        return [r["id"] for r in self._exec(f"SELECT id FROM jobs WHERE status IN ({marks}) AND finished >= ? AND finished <= ? "
                                            "ORDER BY finished DESC, id DESC", (*FINISHED, since, until))]

    def issues_since(self, since: float) -> list[dict]:
        """Issues entries found from `since` on, newest first: job number, kind, severity and time. No path and no message."""
        return [{"job": r["job"], "kind": r["kind"], "severity": "warning" if r["severity"] == "warning" else "error", "created": r["created"]}
                for r in self._exec("SELECT job, kind, severity, created FROM issues WHERE created >= ? ORDER BY created DESC, id DESC", (since,))]

    def job_files(self) -> dict[int, tuple[float, list[str]]]:
        """Every job's time of creation with its source, output and root folder, by number: job numbers start again
        after History is cleared, so a log line older than the job on record is not that job's."""
        return {r["id"]: (r["created"], [r["path"], r["output_path"], r["root"]]) for r in self._exec("SELECT id, created, path, output_path, root FROM jobs")}

    def waiting_counts(self) -> dict[str, int]:
        """How many jobs wait, by kind."""
        return {r["kind"]: r["n"] for r in self._exec("SELECT kind, COUNT(*) AS n FROM jobs WHERE status='queued' GROUP BY kind")}

    def job_paths(self) -> dict[int, list[str]]:
        """Every job's source, output and root folder, by id: what the log redaction must know of a job whose first lines are gone."""
        return {r["id"]: [r["path"], r["output_path"], r["root"]] for r in self._exec("SELECT id, path, output_path, root FROM jobs")}

    def finished_conversions(self, statuses: tuple[str, ...]) -> list[dict]:
        """Every conversion in History with one of these outcomes, oldest first. Not paged: for the app's own passes."""
        marks = ",".join("?" * len(statuses))
        return [self._job(r) for r in self._exec(f"SELECT * FROM jobs WHERE kind='convert' AND status IN ({marks}) ORDER BY id", tuple(statuses))]

    def kept_conversions(self, after: int, before: float, limit: int) -> list[dict]:
        """Conversions that ended as a kept original before the time `before`, by job number after `after`: a part of History for a pass of the app's own (vc/recheck.py)."""
        return [self._job(r) for r in self._exec("SELECT * FROM jobs WHERE kind='convert' AND status='skipped' AND id > ? AND finished < ? ORDER BY id LIMIT ?",
                                                 (after, before, limit))]

    # for the date of converted files (vc/filedates.py)
    def conversion_into(self, path: str, before: int) -> dict | None:
        """The newest finished conversion before job `before` whose output is this file."""
        row = self._exec("SELECT * FROM jobs WHERE kind='convert' AND status='done' AND output_path=? AND id < ? ORDER BY id DESC LIMIT 1", (path, before)).fetchone()
        return self._job(row) if row else None

    def job_in_line(self, path: str) -> bool:
        """Whether a job waits for this file or works on it."""
        marks = ",".join("?" * (len(ACTIVE) + 1))
        return self._exec(f"SELECT 1 FROM jobs WHERE path=? AND status IN ({marks}) LIMIT 1", (path, "queued", *ACTIVE)).fetchone() is not None

    def conversions_without_date(self, count: bool = False):
        """Finished conversions whose output has no note about its date yet, the newest job of each output only: their numbers
        in rising order, or how many. Reads rows only."""
        sql = ("SELECT j.id AS id FROM jobs j WHERE j.id IN (SELECT MAX(id) FROM jobs WHERE kind='convert' AND status='done' AND output_path != '' "
               "GROUP BY output_path) AND instr(j.detail, '\"file_date\"') = 0")
        if count:
            return self._exec(f"SELECT COUNT(*) AS n FROM ({sql})").fetchone()["n"]
        return sorted(r["id"] for r in self._exec(sql))

    def file_redated(self, path: str, size: int, was: float, now: float) -> None:
        """The app gave its own file another date: its records of the file follow, so the file is not taken for a changed one."""
        with self._lock:
            self._conn.execute("UPDATE ledger SET mtime=? WHERE path=? AND size=? AND ABS(mtime - ?) < 2", (now, path, size, was))
            self._conn.execute("UPDATE catalog SET mtime=? WHERE path=? AND size=? AND ABS(mtime - ?) < 2", (now, path, size, was))

    def later_job(self, path: str, job_id: int) -> bool:
        """Whether this file got another job after this one, of any kind but a test."""
        return self._exec("SELECT 1 FROM jobs WHERE path=? AND id > ? AND kind != 'test' LIMIT 1", (path, job_id)).fetchone() is not None

    def count_jobs(self, statuses: list[str] | None = None, kind: str | tuple | None = None, name: str = "", sub: str = "") -> int:
        """How many jobs `list_jobs` would give for the same statuses, kinds, name and second filter without a limit."""
        where, args = self._job_filter(statuses, kind, name, sub)
        return self._exec("SELECT COUNT(*) n FROM jobs" + where, tuple(args)).fetchone()["n"]

    def sub_statuses(self, statuses: list[str] | None = None, kind: str | tuple | None = None, name: str = "") -> dict:
        """What History's second filter can offer for these statuses, kinds and name: every warning and every reason
        that occurs, with how many entries carry it. A job counts once for each of its warnings."""
        where, args = self._job_filter(statuses, kind, name)
        reasons = self._exec("SELECT reason, COUNT(*) n FROM jobs" + where + " GROUP BY reason", tuple(args)).fetchall()
        both = where + (" AND " if where else " WHERE ") + "warned IS NOT NULL AND warned != ''"
        warnings: dict[str, int] = {}
        for row in self._exec("SELECT warned, COUNT(*) n FROM jobs" + both + " GROUP BY warned", tuple(args)).fetchall():
            for one in row["warned"].strip(",").split(","):
                warnings[one] = warnings.get(one, 0) + row["n"]
        return {"warnings": warnings, "reasons": {r["reason"]: r["n"] for r in reasons if r["reason"]}}

    def delete_matching(self, statuses: list[str], kind: str | tuple, name: str = "", sub: str = "") -> int:
        """Delete the finished jobs a filtered History list shows, on every page of it. Returns how many."""
        where, args = self._job_filter(statuses, kind, name, sub)
        return self._exec("DELETE FROM jobs" + where, tuple(args)).rowcount

    def delete_jobs(self, statuses: tuple[str, ...], kind: str = "convert") -> int:
        cur = self._exec(f"DELETE FROM jobs WHERE kind=? AND status IN ({','.join('?' * len(statuses))})", (kind, *statuses))
        return cur.rowcount

    def delete_job(self, job_id: int) -> None:
        self._exec("DELETE FROM jobs WHERE id=?", (job_id,))

    def requeue_interrupted(self) -> None:
        self._exec(f"UPDATE jobs SET status='queued', progress=0, message='' WHERE status IN ({','.join('?' * len(ACTIVE))})", ACTIVE)

    # issues ---------------------------------------------------------------
    def add_issue(self, path: str, kind: str, message: str, data: dict | None = None, job: int | None = None, version: str = "",
                  severity: str = "error") -> None:
        """Record an issue for a file. One entry per file and kind: a repeat replaces it and shows it again."""
        self._exec("INSERT INTO issues(path, kind, message, data, job, version, created, severity) VALUES(?,?,?,?,?,?,?,?) "
                   "ON CONFLICT(path, kind) DO UPDATE SET message=excluded.message, data=excluded.data, job=excluded.job, "
                   "version=excluded.version, created=excluded.created, severity=excluded.severity, dismissed=NULL, resolved=NULL",
                   (path, kind, message, json.dumps(data or {}), job, version, time.time(), severity))

    def issues(self, open_only: bool = True) -> list[dict]:
        sql = "SELECT * FROM issues" + (" WHERE dismissed IS NULL AND resolved IS NULL" if open_only else "") + " ORDER BY created DESC, id DESC"
        rows = [dict(r) for r in self._exec(sql)]
        for row in rows:
            row["data"] = json.loads(row["data"])
        return rows

    def issue_count(self) -> int:
        return self._exec("SELECT COUNT(*) FROM issues WHERE dismissed IS NULL AND resolved IS NULL").fetchone()[0]

    def issue_counts(self) -> dict:
        """Open entries by severity: {"error": n, "warning": n}."""
        counts = {"error": 0, "warning": 0}
        for severity, n in self._exec("SELECT severity, COUNT(*) FROM issues WHERE dismissed IS NULL AND resolved IS NULL GROUP BY severity"):
            counts["warning" if severity == "warning" else "error"] += n
        return counts

    def issues_of_failed_job(self, job_id: int) -> None:
        """The job failed: the open entries it had listed as warnings are errors from now on.

        An entry's severity says what became of its job, as History shows it, so a warning of a job that
        failed later does not stay among the warnings of jobs that finished.
        """
        self._exec("UPDATE issues SET severity='error' WHERE job=? AND severity='warning' AND dismissed IS NULL AND resolved IS NULL", (job_id,))

    def dismiss_issues(self, ids: list[int] | None = None, shown: dict[int, float] | None = None) -> int:
        """Dismiss the given entries, or every open one.

        There is one entry per file and kind, and a later run writes it anew under the same number. `shown`
        gives, for an entry, when it was found as the page drew it: an entry found again since then is
        another one, which nobody has seen, and is left open. Without a time an entry is dismissed as it is.
        """
        now = time.time()
        if ids is None:
            return self._exec("UPDATE issues SET dismissed=? WHERE dismissed IS NULL AND resolved IS NULL", (now,)).rowcount
        done = 0
        for issue_id in ids:
            seen = (shown or {}).get(issue_id)
            if seen is None:
                done += self._exec("UPDATE issues SET dismissed=? WHERE dismissed IS NULL AND resolved IS NULL AND id=?", (now, issue_id)).rowcount
            else:   # the time went to the page and came back as a number: the same to well under a millisecond
                done += self._exec("UPDATE issues SET dismissed=? WHERE dismissed IS NULL AND resolved IS NULL AND id=? AND ABS(created - ?) < 0.001",
                                   (now, issue_id, float(seen))).rowcount
        return done

    def open_issues_among(self, ids: list[int]) -> int:
        """How many of these entries are open."""
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        return self._exec(f"SELECT COUNT(*) FROM issues WHERE dismissed IS NULL AND resolved IS NULL AND id IN ({marks})", tuple(ids)).fetchone()[0]

    def clear_issues_of(self, path: str) -> int:
        """The file is run again on request: its open entries leave the list. If the run meets the problem again, `add_issue` shows the entry anew."""
        return self._exec("UPDATE issues SET dismissed=? WHERE path=? AND dismissed IS NULL AND resolved IS NULL", (time.time(), path)).rowcount

    def resolve_issues(self, path: str, before_job: int) -> int:
        """A run of this file passed: close what earlier runs recorded for it."""
        return self._exec("UPDATE issues SET resolved=? WHERE path=? AND resolved IS NULL AND (job IS NULL OR job<?)",
                          (time.time(), path, before_job)).rowcount

    def resolve_job_issues(self, job_id: int) -> int:
        """Close what this job recorded, when the cause was the program's and is corrected (vc/recheck.py)."""
        return self._exec("UPDATE issues SET resolved=? WHERE job=? AND resolved IS NULL", (time.time(), job_id)).rowcount

    def record_saving(self, path: str, root: str, source_size: int, output_size: int) -> None:
        """Permanent record of a completed conversion. Not affected by clearing history or the ledger."""
        self._exec("INSERT INTO savings(path, root, source_size, output_size, finished) VALUES(?,?,?,?,?)",
                   (path, root, source_size, output_size, time.time()))

    def stats(self) -> dict:
        """Dashboard totals. Savings count from the last statistics reset."""
        since = self.meta("stats_since", 0.0)
        # Counted from the outcome record, like the saving beside them, so clearing the history changes neither.
        counts = {r["status"]: r["n"] for r in self._exec(
            "SELECT status, COUNT(*) n FROM outcomes WHERE kind='convert' AND finished >= ? GROUP BY status", (since,))}
        row = self._exec("SELECT COALESCE(SUM(source_size - output_size),0) saved, COALESCE(SUM(source_size),0) src, "
                         "COALESCE(SUM(output_size),0) out, COUNT(*) n FROM savings WHERE finished >= ?",
                         (since,)).fetchone()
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

    def ledger_row(self, path: str) -> dict | None:
        row = self._exec("SELECT * FROM ledger WHERE path=?", (path,)).fetchone()
        return dict(row) if row else None

    def ledger_forget_copies(self) -> int:
        """Forget the sources that were converted into the output folder and are themselves unchanged.

        Output-folder mode records such a source as converted so that it is not analyzed again.
        After a switch to replacing originals these are the files still to do.
        """
        return self._exec("DELETE FROM ledger WHERE outcome='converted' AND reason LIKE 'output at %'").rowcount

    def ledger_copies(self) -> int:
        return self._exec("SELECT COUNT(*) n FROM ledger WHERE outcome='converted' AND reason LIKE 'output at %'").fetchone()["n"]

    def earlier_twins(self, job_id: int, folder: str, stem: str) -> list[dict]:
        """Jobs in work now, queued earlier than this one, for another file in the same folder with the same name before its extension."""
        marks = ",".join("?" * len(ACTIVE))
        rows = self._exec(f"SELECT * FROM jobs WHERE id < ? AND kind != 'test' AND status IN ({marks}) AND path LIKE ? ESCAPE '\\'",
                          (job_id, *ACTIVE, _like(folder.rstrip("/") + "/" + stem) + ".%")).fetchall()
        return [j for j in (self._job(r) for r in rows)
                if os.path.dirname(j["path"]) == folder.rstrip("/") and os.path.splitext(os.path.basename(j["path"]))[0] == stem]

    def ledger_put(self, path: str, outcome: str, reason: str = "", version: str = "") -> None:
        try:
            st = os.stat(path)
        except OSError:
            return
        self._exec("INSERT INTO ledger(path, size, mtime, outcome, reason, version, checked) VALUES(?,?,?,?,?,?,?) "
                   "ON CONFLICT(path) DO UPDATE SET size=excluded.size, mtime=excluded.mtime, outcome=excluded.outcome, "
                   "reason=excluded.reason, version=excluded.version, checked=excluded.checked",
                   (path, st.st_size, st.st_mtime, outcome, reason, version, time.time()))

    def ledger_forget(self, path: str) -> None:
        self._exec("DELETE FROM ledger WHERE path=?", (path,))

    def saving_forget(self, path: str) -> int:
        """Take back the newest recorded saving of one output: its original was put back, so nothing is saved."""
        return self._exec("DELETE FROM savings WHERE id=(SELECT id FROM savings WHERE path=? ORDER BY finished DESC LIMIT 1)", (path,)).rowcount

    # originals the app moved to the backup folder -----------------------------------------------------
    def backup_put(self, path: str, source: str, output: str, job: int | None, made: float | None = None, known_stays: bool = False) -> None:
        """Note a backup the app made. With `known_stays` a path that is already noted keeps its entry."""
        try:
            st = os.stat(path)
        except OSError:
            return
        then = "NOTHING" if known_stays else ("UPDATE SET source=excluded.source, output=excluded.output, size=excluded.size, "
                                              "mtime=excluded.mtime, made=excluded.made, job=excluded.job")
        self._exec(f"INSERT INTO backups(path, source, output, size, mtime, made, job) VALUES(?,?,?,?,?,?,?) ON CONFLICT(path) DO {then}",
                   (path, source, output, st.st_size, st.st_mtime, time.time() if made is None else made, job))

    def backups(self, before: float | None = None) -> list[dict]:
        if before is None:
            return [dict(r) for r in self._exec("SELECT * FROM backups ORDER BY made")]
        return [dict(r) for r in self._exec("SELECT * FROM backups WHERE made < ? ORDER BY made", (before,))]

    def backups_at(self, path: str) -> list[dict]:
        """The backups that are `path` or lie below it."""
        return [dict(r) for r in self._exec("SELECT * FROM backups WHERE path=? OR path LIKE ? ESCAPE '\\'", (path, _like(path.rstrip("/") + "/") + "%"))]

    def backup_forget(self, paths: list[str]) -> None:
        for path in paths:
            self._exec("DELETE FROM backups WHERE path=?", (path,))

    def backfill_backups(self) -> int:
        """Once: note the backups that versions before 0.13.0 made, from the job records that name them."""
        if self.meta("backups_backfilled"):
            return 0
        count = 0
        for row in self._exec("SELECT id, path, output_path, detail, finished FROM jobs WHERE status='done' AND kind='convert'"):
            placed = (json.loads(row["detail"] or "{}") or {}).get("original") or {}
            if placed.get("replaced") and placed.get("path") and os.path.isfile(placed["path"]):
                self.backup_put(placed["path"], row["path"], row["output_path"] or "", row["id"], made=row["finished"] or time.time(), known_stays=True)
                count += 1
        self.set_meta("backups_backfilled", True)
        return count

    def ledger_rows(self) -> dict[str, dict]:
        """Every analyzed file's record (outcome, reason, version, when), by path. Read in pieces of READ_ROWS, like `catalog`."""
        rows, after = {}, ""
        while True:
            found = self._exec("SELECT path, outcome, reason, version, checked FROM ledger WHERE path>? ORDER BY path LIMIT ?", (after, READ_ROWS)).fetchall()
            rows.update((r["path"], dict(r)) for r in found)
            if len(found) < READ_ROWS:
                return rows
            after = found[-1]["path"]

    def ledger_outcomes(self) -> dict[str, str]:
        """Every analyzed file's outcome (kept, converted, failed), by path."""
        return {r["path"]: r["outcome"] for r in self._exec("SELECT path, outcome FROM ledger").fetchall()}

    def waiting_paths(self) -> set[str]:
        """The files of conversions that are queued or running."""
        marks = ",".join("?" * (len(ACTIVE) + 1))
        return {r["path"] for r in self._exec(f"SELECT path FROM jobs WHERE kind='convert' AND status IN ({marks})", ("queued", *ACTIVE)).fetchall()}

    def folder_states(self, paths: list[str]) -> dict[str, dict]:
        """For the files named: what the library scan read, the record's outcome and whether a conversion waits.

        The Library page's folder view asks this for the files of one folder. Every lookup is by a
        key (path), so the time follows the folder's size and not the library's. A file the scan has
        not read yet is left out of the answer.
        """
        found: dict[str, dict] = {}
        marks_active = ",".join("?" * (len(ACTIVE) + 1))
        for at in range(0, len(paths), 400):
            part = paths[at:at + 400]
            marks = ",".join("?" * len(part))
            for r in self._exec(f"SELECT path, traits FROM catalog WHERE path IN ({marks})", part).fetchall():
                found.setdefault(r["path"], {})["traits"] = json.loads(r["traits"])
            for r in self._exec(f"SELECT path, outcome, reason FROM ledger WHERE path IN ({marks})", part).fetchall():
                found.setdefault(r["path"], {}).update(outcome=r["outcome"], reason=r["reason"])
            for r in self._exec(f"SELECT path FROM jobs WHERE path IN ({marks}) AND kind='convert' AND status IN ({marks_active})",
                                (*part, "queued", *ACTIVE)).fetchall():
                found.setdefault(r["path"], {})["waiting"] = True
        return found

    def busy_paths(self) -> set[str]:
        """The files of every job that is queued or running, whatever its kind."""
        marks = ",".join("?" * (len(ACTIVE) + 1))
        return {r["path"] for r in self._exec(f"SELECT path FROM jobs WHERE status IN ({marks})", ("queued", *ACTIVE)).fetchall()}

    def ledger_stats(self) -> dict:
        return {r["outcome"]: r["n"] for r in self._exec("SELECT outcome, COUNT(*) n FROM ledger GROUP BY outcome")}

    def ledger_clear(self, outcome: str | None = None) -> int:
        cur = self._exec("DELETE FROM ledger WHERE outcome=?", (outcome,)) if outcome else self._exec("DELETE FROM ledger")
        return cur.rowcount

    # Test bench catalog ----------------------------------------------------
    def catalog(self, folders: list[str], for_reading: bool = False) -> list[dict]:
        """What a Test bench scan found for the files under the folders, in path order.

        `for_reading`: rows for the shared reading of the library (catalog.shared), which is made for every page
        that counts files. They carry no `facts` (nothing there reads them, and parsing them was half the time
        of a reading), and rows whose `traits` text is equal share one parsed object: never change such a row."""
        rows: dict[str, dict] = {}
        parsed: dict[str, dict] = {}
        for folder in folders:
            base = folder.rstrip("/")
            # Everything from "base/" up to, not including, "base0": "0" is the character after "/".
            if for_reading:
                # In pieces of READ_ROWS, by path: one statement over a large library held this connection's lock for its
                # whole length, and every page request beside it waited that long.
                piece = self._exec("SELECT path, size, mtime, traits FROM catalog WHERE path=?", (base,)).fetchall()
                lower, above = base + "/", ">="
                while True:
                    for r in piece:
                        text = r["traits"]
                        traits = parsed.get(text)
                        if traits is None:
                            traits = parsed[text] = json.loads(text)
                        rows[r["path"]] = {"path": r["path"], "size": r["size"], "mtime": r["mtime"], "traits": traits}
                    if lower is None:
                        break
                    piece = self._exec(f"SELECT path, size, mtime, traits FROM catalog WHERE path{above}? AND path<? ORDER BY path LIMIT ?",
                                       (lower, base + "0", READ_ROWS)).fetchall()
                    lower, above = (piece[-1]["path"], ">") if len(piece) == READ_ROWS else (None, ">")
                continue
            found = self._exec("SELECT * FROM catalog WHERE path=? OR (path>=? AND path<?)", (base, base + "/", base + "0")).fetchall()
            for r in found:
                rows[r["path"]] = {"path": r["path"], "size": r["size"], "mtime": r["mtime"],
                                   "traits": json.loads(r["traits"]), "facts": json.loads(r["facts"])}
        return [rows[path] for path in sorted(rows)]

    def catalog_put(self, rows: list[dict]) -> None:
        with self._lock:
            self._conn.executemany("INSERT OR REPLACE INTO catalog(path,size,mtime,traits,facts) VALUES(?,?,?,?,?)",
                                   [(r["path"], r["size"], r["mtime"], json.dumps(r["traits"]), json.dumps(r["facts"])) for r in rows])

    def refile_catalog(self, resolution) -> int:
        """Once (0.17.1): give every scanned file the size class its picture has now. Returns how many changed.

        The class is stored when a file is scanned and a file that has not changed is not read again, so a
        portrait picture filed by its height would keep the wrong class in Statistics and the Library.
        """
        if self.meta("catalog_refiled"):
            return 0
        changed = []
        with self._lock:
            for r in self._conn.execute("SELECT path, traits, facts FROM catalog").fetchall():
                try:
                    traits, facts = json.loads(r["traits"]), json.loads(r["facts"])
                    now = resolution(int(facts["width"]), int(facts["height"]))
                except (ValueError, KeyError, TypeError):
                    continue   # a file the scan could not read has neither
                if traits.get("resolution") not in (None, now):
                    traits["resolution"] = now
                    changed.append((json.dumps(traits), r["path"]))
            self._conn.executemany("UPDATE catalog SET traits=? WHERE path=?", changed)
        self.set_meta("catalog_refiled", True)
        return len(changed)

    def catalog_forget(self, paths: list[str]) -> None:
        with self._lock:
            self._conn.executemany("DELETE FROM catalog WHERE path=?", [(p,) for p in paths])

    # watch folders --------------------------------------------------------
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
