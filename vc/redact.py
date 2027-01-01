"""Redaction for exports that are shared outside the house.

File and folder names are replaced with short codes. The same name always gets the same
code, so a file can still be followed from one log line to the next and from one export
to the next. The codes are keyed with a random value that stays in the data folder, so a
code cannot be turned back into a name by guessing names and comparing.

Two things make this dependable rather than best-effort:
  * Every path the app writes to its log is written as a JSON string (see quote()), so
    any path in a log line can be found by its shape alone.
  * Text that the app does not write itself (tool error output, operating system error
    messages) always belongs to a job, and the names of that job's files are replaced
    wherever they appear in it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
from collections import OrderedDict

from . import config

KEY_FILE = "redaction.key"
REDACTED = "(redacted)"
TITLE_KEYS = {"title"}  # track titles name the content as surely as a file name does
PATH_KEYS = {"path", "output_path", "root", "output_dir", "backup_dir", "app_backup_dir", "kept"}
PATH_ENDINGS = ("_dir", "_path", "_folder")   # a setting or field named like this holds a folder or a file, also one added later
MIN_NAME = 4  # shorter names are only replaced as part of a whole path
# Extensions that say what kind of file something is without saying which file.
KEPT_EXTENSIONS = config.VIDEO_EXTENSIONS | {".srt", ".ass", ".ssa", ".sub", ".idx", ".sup", ".vcpart", ".json", ".hevc", ".bin", ".txt", ".log"}
# An absolute path in double quotes (how the app logs paths) or single quotes (how Python and the OS report them).
QUOTED = re.compile(r'"(/(?:[^"\\\n]|\\.)*)"' r"|'(/[^'\n]*)'")
RECORD = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")
JOB = re.compile(r"\bJob (\d+)\b")
SCOPES_KEPT = 256   # jobs whose names the log redaction keeps ready at once
CODED = re.compile(r"^\.?\[[0-9a-f]{8}\](\.[0-9A-Za-z]+)*$")
_APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Program and system locations. They are the same on every installation and are needed to read a traceback.
SYSTEM_PREFIXES = tuple({_APP_ROOT + "/", sys.prefix + "/", sys.base_prefix + "/", "/usr/", "/opt/", "/lib/", "/proc/", "/sys/", "/dev/"})


def user_roots(db) -> list[str]:
    """Every folder that holds the user's files or was chosen by the user, longest first: what a redacted export must not show.

    The media folders, the folders named in Settings (output, backup of originals, app backup), the watch
    folders and the storage locations an Admin gave a role. A folder setting added later belongs here too.
    """
    settings = db.settings()
    chosen = db.meta("locations", {}) or {}
    roots = [*config.MEDIA_ROOTS, *(str(settings.get(k) or "").strip() for k in ("output_dir", "backup_dir", "app_backup_dir")),
             *(w["path"] for w in db.watches()), *(chosen if isinstance(chosen, dict) else [])]
    return sorted({r for r in roots if r}, key=len, reverse=True)


def quote(path) -> str:
    """How a path is written into the log, so that it can be found again and redacted."""
    return json.dumps(str(path), ensure_ascii=False)


def _key() -> bytes:
    path = os.path.join(config.DATA_DIR, KEY_FILE)
    try:
        with open(path, "rb") as f:
            key = f.read().strip()
        if key:
            return key
    except OSError:
        pass
    key = secrets.token_hex(16).encode()
    try:
        os.makedirs(config.DATA_DIR, exist_ok=True)
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(key)
    except OSError:
        pass  # the codes then hold for this export only
    return key


class Redactor:
    def __init__(self, user_roots: list[str] | None = None, key: bytes | None = None):
        """user_roots: folders that hold the user's files. A path under one is always redacted."""
        self.key = key or _key()
        self.user_roots = [r.rstrip("/") for r in (user_roots or []) if r and r.startswith("/")]
        # Names of the mount points themselves are replaced only as part of a path: "media" and "config" are also words.
        self._structural = {part for root in [*self.user_roots, config.DATA_DIR, config.TEMP_DIR] for part in root.split("/") if part}

    # codes ------------------------------------------------------------------
    def code(self, text: str) -> str:
        return "[" + hmac.new(self.key, text.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()[:8] + "]"

    def name(self, name: str) -> str:
        """Code for one path component. A recognized extension is kept; names that differ only by it share a code."""
        if CODED.match(name):  # already a code: redacting twice must not change it
            return name
        stem, ext = os.path.splitext(name)
        if stem and ext.lower() in KEPT_EXTENSIONS:
            return self.code(stem) + ext
        return self.code(name)

    def path(self, path: str) -> str:
        return "/".join(self.name(part) if part else part for part in str(path).split("/"))

    def _is_system(self, path: str) -> bool:
        if any(path == root or path.startswith(root + "/") for root in self.user_roots):
            return False
        return path.startswith(SYSTEM_PREFIXES)

    # free text --------------------------------------------------------------
    def _quoted(self, match: re.Match) -> str:
        whole = match.group(0)
        if match.group(1) is not None:
            try:
                path = json.loads(whole)
            except ValueError:
                path = match.group(1)
            return whole if self._is_system(path) else quote(self.path(path))
        path = match.group(2)
        return whole if self._is_system(path) else "'" + self.path(path) + "'"

    def scope(self, paths: list[str]):
        """A function that redacts text which may mention these paths in any form, quoted or not."""
        table: dict[str, str] = {}

        def bare(name: str, code: str) -> None:
            if len(name) >= MIN_NAME and name not in self._structural:
                table.setdefault(name, code)

        for path in paths:
            if not path or not path.startswith("/"):
                continue
            parts = [p for p in path.split("/") if p]
            for i in range(len(parts), 0, -1):  # the path and every folder above it
                table.setdefault("/" + "/".join(parts[:i]), "/" + "/".join(self.name(p) for p in parts[:i]))
            for part in parts:
                bare(part, self.name(part))
            if parts:
                stem = os.path.splitext(parts[-1])[0]
                bare(stem + ".mkv", self.name(stem + ".mkv"))  # the output keeps the stem and becomes .mkv
                bare(stem, self.code(stem))
        if not table:
            return self.text
        # Longest first, so a whole path wins over the names inside it. Neither a path nor a
        # bare name may match inside a longer word: "/media" is not part of "/mediaconverter".
        keys = sorted(table, key=len, reverse=True)
        pattern = None

        def apply(text: str) -> str:
            # Quoted paths first: they are decoded and redacted whole. Then whatever mentions these files unquoted.
            nonlocal pattern
            if not text:
                return text
            text = self.text(text)
            if not any(k in text for k in keys):   # most strings name none of these files: no pattern is needed for them
                return text
            if pattern is None:                    # built at the first string that needs it; a job record often needs none
                pattern = re.compile("|".join(
                    rf"(?<![0-9A-Za-z_.\-]){re.escape(k)}(?![0-9A-Za-z_\-])" if k.startswith("/") else rf"(?<![0-9A-Za-z_]){re.escape(k)}(?![0-9A-Za-z_])"
                    for k in keys))
            return pattern.sub(lambda m: table[m.group(0)], text)
        return apply

    def text(self, text: str) -> str:
        """Redact every quoted path in the text, whatever it points at."""
        return QUOTED.sub(self._quoted, text) if text else text

    # structures -------------------------------------------------------------
    def data(self, value, apply=None, key: str = ""):
        """A copy of a JSON-like structure with paths, names and track titles redacted."""
        apply = apply or self.text
        if isinstance(value, dict):
            return {k: self.data(v, apply, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.data(v, apply, key) for v in value]
        if isinstance(value, str):
            if key in TITLE_KEYS:
                return REDACTED if value else value
            if value.startswith("/") and (key in PATH_KEYS or key.endswith(PATH_ENDINGS)):
                return self.path(value)
            return apply(value)
        return value

    def job(self, job: dict) -> dict:
        """A job record, redacted. Its output folder is worked out the way the pipeline does, in case no output was recorded."""
        path, root = job.get("path", ""), job.get("root", "")
        paths = [path, job.get("output_path", ""), root]
        if path and root and path.startswith(root.rstrip("/") + "/"):
            rel = os.path.relpath(os.path.dirname(path), root)
            paths += [os.path.normpath(os.path.join(base, rel, os.path.basename(path))) for base in self.user_roots]
        return self.data(job, self.scope([*paths, *self.user_roots]))

    def log(self, text: str, job_paths: dict[int, list[str]] | None = None, state: dict | None = None) -> str:
        """Redact log text. job_paths gives the paths of jobs whose first lines are no longer in the log.

        A record that names a job teaches the redactor every path quoted on it, so later
        unquoted mentions of the same files in that job's records are recognized.

        `state`: an empty dict the caller keeps while it passes a long log file by file, oldest first:
        what was learned in one file then holds in the next, and job_paths is read only once.
        """
        state = state if state is not None else {}
        if "known" not in state:
            state["known"] = {k: [p for p in v if p] for k, v in (job_paths or {}).items()}
            state["scopes"], state["base"], state["apply"] = OrderedDict(), self.scope(self.user_roots), None
        known, scopes, base = state["known"], state["scopes"], state["base"]
        out, apply = [], state["apply"] or base   # a file may begin in the middle of a record
        for line in text.split("\n"):
            if RECORD.match(line):  # a new record; lines without a timestamp continue the one before
                found = JOB.search(line)
                job_id = int(found.group(1)) if found else None
                if job_id is not None:
                    for match in QUOTED.finditer(line):
                        try:
                            path = json.loads(match.group(0)) if match.group(1) is not None else match.group(2)
                        except ValueError:
                            continue
                        if "started" in line[: match.start()]:  # ids start again when history is cleared
                            known[job_id] = []
                        if path not in known.setdefault(job_id, []) and not self._is_system(path):
                            known[job_id].append(path)
                            scopes.pop(job_id, None)
                    if job_id not in scopes:
                        scopes[job_id] = self.scope([*known.get(job_id, []), *self.user_roots])
                        while len(scopes) > SCOPES_KEPT:   # a library's log names tens of thousands of jobs; few are in work at once
                            scopes.popitem(last=False)
                    scopes.move_to_end(job_id)
                    apply = scopes[job_id]
                else:
                    apply = base
            out.append(apply(line))
        state["apply"] = apply
        return "\n".join(out)


def coarse(job: dict) -> dict:
    """A job record with the numbers that could single out one release made less exact.

    For results that are published, such as a Test bench export kept with the source code. An exact
    byte count or a duration to the millisecond can be matched against release listings; a size to
    the megabyte and a duration to the second serve the analysis just as well. The modification time is dropped.
    """
    out = {k: v for k, v in job.items() if k != "source_mtime"}
    if out.get("source_size"):
        out["source_size"] = round(out["source_size"], -6)
    source = (out.get("detail") or {}).get("source")
    if isinstance(source, dict):
        source = dict(source)
        if source.get("duration"):
            source["duration"] = float(round(source["duration"]))
        if source.get("video_bitrate"):
            source["video_bitrate"] = round(source["video_bitrate"], -3)
        out["detail"] = {**out["detail"], "source": source}
    return out
