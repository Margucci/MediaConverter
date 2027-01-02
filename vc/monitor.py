"""Monitoring for an outside program: the queue's state and the redacted log, read-only, and one permission to pause.

Two addresses that read, both GET only (PATHS):

  /api/monitor        a small JSON answer: what runs, what waits, what finished, failed or was kept since a
                      time, open Issues, how many warnings and errors the log holds, the machine's load
  /api/monitor/logs   one zip with the redacted log data of a period of at most 48 hours: the log lines of
                      that period, the files finished in it, the files in work, settings and system facts

It is off until an Admin creates a key in Settings. The key is made here, shown once, and kept only as its
SHA-256: it is 256 random bits, so nothing slower is needed. It is sent in the header X-Monitor-Key, never
in the address (addresses are logged along the way). It opens these two addresses and no other route; a
signed-in browser session does not open them. Every refusal is the answer every other route gives without
a session, so the answer does not say whether monitoring is on. The key ends after LIFETIME, is replaced
or removed with one press, is not part of an app backup or of any export, and a factory reset or a reset of
the built-in account removes it.

What leaves the house here is read by nobody first, so it is held to more than the redacted export an
Admin downloads (vc/logexport.py, vc/redact.py). On top of that redaction (`Strict`):

  * sign-in, password and user-account lines are left out of the log and counted
  * account names and network addresses are replaced wherever they stand
  * a log line of a job whose file names are not known here is withheld: the log is cut to a period, so
    the line that named the job's file may lie before it, and a cleared History does not know it either
  * a line that still holds a path after all that is withheld, not passed on
  * sizes and durations that could single out a release are made less exact (redact.coarse)

The two reading addresses change, start and delete nothing. The only values they write are the key's own
note: when it was last used, and how often.

Two more addresses each change one thing (WRITES), each under a permission of its own:

  /api/monitor/pause    POST with the key and a short reason: the queue is paused, as by the page's "Pause
                        queue". Files in work go on. It cannot resume the queue, and it takes nothing else.
  /api/monitor/requeue  POST with the key, job numbers and a short reason: each named finished file is put
                        back in line, exactly as the page's Retry does and under the same refusals (a
                        conversion that took its original's place is never run again). It takes numbers
                        of jobs the app already knows and nothing else: no path, no new file, no setting.

Each answers only while an Admin has switched its permission on in Settings (both off unless switched on,
neither depends on the other; kept in the key's own note, so they are in no backup and no export, and
removing the key ends them). A reason is the sender's text: it is cut to plain characters of one line
(`reason_text`) and written to the log; a pause's reason is also shown on the Queue page. A pause is
recorded by vc/serious.py, which also holds the app's own pauses; the two do not depend on each other.
A requeue is held to MAX_REQUEUE_JOBS numbers a request and REQUEUE_PER_DAY files in 24 hours, so a
program that goes round in a circle cannot keep a library encoding.
"""
from __future__ import annotations

import calendar
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import unicodedata
import zipfile
from collections import OrderedDict

from . import __version__, about, config, hardware, issues, learn, redact, serious, update
from . import log as applog
from .db import ACTIVE, FINISHED

PATHS = ("/api/monitor", "/api/monitor/logs")
PAUSE = "/api/monitor/pause"     # changes one thing: POST only, and only while its permission is on
REQUEUE = "/api/monitor/requeue" # the same for putting finished files back in line
WRITES = (PAUSE, REQUEUE)        # every address of the monitoring that changes something
PERMISSIONS = {PAUSE: "may_pause", REQUEUE: "may_requeue"}   # the name of each one's permission in the key's note
HEADER = "x-monitor-key"
PREFIX = "vcm_"
NOTE = "monitor"                 # the note in the database (Database.meta); never a setting, never in a backup
LIFETIME = 90 * 86400            # seconds a key is good for
MAX_HEADER = 200                 # a longer header value is refused unread
STATE_EVERY = 5.0                # seconds between two answers of /api/monitor
LOGS_EVERY = 60.0                # seconds between two answers of /api/monitor/logs; one is written at a time
PAUSE_EVERY = 30.0               # seconds between two requests to pause
MAX_PAUSE_BODY = 2048            # bytes of a request to pause; a longer one is refused unread
MAX_REASON = 200                 # characters of the reason that is kept
MAX_BODY = MAX_PAUSE_BODY        # the same limit for a request to requeue
REQUEUE_EVERY = 30.0             # seconds between two requests to requeue
MAX_REQUEUE_JOBS = 20            # job numbers one request may name
REQUEUE_PER_DAY = 100            # files the key may put back in line within 24 hours
DEFAULT_BACK = 86400             # /api/monitor without `since`
MAX_BACK = 31 * 86400            # how far back `since` may reach
MAX_PERIOD = 48 * 3600           # the longest period of one /api/monitor/logs
SKEW = 300                       # seconds `until` may lie ahead of this machine's clock
LISTED = 30                      # failed files and new Issues entries named in /api/monitor; the counts are whole
MAX_LOG_BYTES = 80 * 1024 * 1024  # log text of one period; more is refused, never cut
MAX_FINISHED = 5000              # finished files of one period; more is refused, never cut
FINISHED_PER_FILE = 250
WAITING_LISTED = 100
RECENT_KEPT = 200                # times of use kept for "requests in the last 24 hours"
STARTED = time.time()            # when the app started (set again in the API's lifespan)

_lock = threading.Lock()         # the key's note is read and written under it
_refused = 0                     # refused requests not yet added to the note (a stranger's request writes nothing)
_refused_logged = 0.0
_refused_since_line = 0
_used_logged_day = ""
_used_since_line = 0


class Bad(Exception):
    """A request whose period cannot be used. The text is for the caller and never repeats what was sent."""


class TooLarge(Exception):
    """A period that holds more than one answer may carry."""


# ---- the key ---------------------------------------------------------------------------------------

def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()


def create(db, by: str, now: float | None = None) -> dict:
    """Make a new key and turn monitoring on. An earlier key ends at once. The key is in the answer and nowhere else."""
    global _refused
    now = now or time.time()
    key = PREFIX + secrets.token_urlsafe(32)
    with _lock:
        _refused = 0
        # The permissions belong to the monitoring, not to one key: a key that replaces another keeps them as the card
        # shows them, and the count of files put back in line with them, or a new key would be a way round the day's
        # limit. Removing the key removes the note and everything in it.
        before = db.meta(NOTE) or {}
        db.set_meta(NOTE, {"hash": _hash(key), "created": now, "created_by": by, "expires": now + LIFETIME,
                           "last_used": None, "used": 0, "recent": [], "refused": 0, "may_pause": bool(before.get("may_pause")),
                           "may_requeue": bool(before.get("may_requeue")), "requeued": list(before.get("requeued") or [])}, wiped=True)
    return {"key": key, **state(db, now)}


def _set_may(db, name: str, on: bool) -> bool | None:
    with _lock:
        note = db.meta(NOTE)
        if not note:
            return None
        if bool(note.get(name)) == bool(on):
            return False
        db.set_meta(NOTE, {**note, name: bool(on)}, wiped=True)
    return True


def set_may_pause(db, on: bool) -> bool | None:
    """Switch the permission to pause the queue on or off. None when there is no key: there is nothing to permit.
    Otherwise whether this changed anything."""
    return _set_may(db, "may_pause", on)


def set_may_requeue(db, on: bool) -> bool | None:
    """The same for the permission to put finished files back in line. It never touches the permission to pause."""
    return _set_may(db, "may_requeue", on)


def permitted(db, path: str) -> bool:
    """Whether a request with the key in force may use this address of WRITES now."""
    with _lock:
        note = db.meta(NOTE)
    return bool(note) and bool(note.get(PERMISSIONS[path]))


def may_pause(db) -> bool:
    """Whether a request with the key in force may pause the queue now."""
    return permitted(db, PAUSE)


def may_requeue(db) -> bool:
    """Whether a request with the key in force may put finished files back in line now."""
    return permitted(db, REQUEUE)


def _plain(text: str, missing: str) -> str:
    """The sender's text as one line of plain characters: everything that is not a letter, a digit, punctuation
    or a space becomes a space (line ends, control and formatting characters), runs of spaces become one, and it
    is cut to MAX_REASON characters. Raises Bad with `missing` when nothing is left."""
    plain = "".join(c if unicodedata.category(c)[0] in "LNPS" or c == " " else " " for c in text[:4 * MAX_REASON])
    plain = " ".join(plain.split())[:MAX_REASON].strip()
    if not plain:
        raise Bad(missing)
    return plain


def reason_text(body: bytes) -> str:
    """The reason of a request to pause, from its body: a JSON object with "reason" and nothing else. Raises Bad."""
    try:
        sent = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise Bad('Send a JSON object with one text: {"reason": "..."}.') from None
    if not isinstance(sent, dict) or set(sent) != {"reason"} or not isinstance(sent["reason"], str):
        raise Bad('Send a JSON object with one text: {"reason": "..."}.')
    return _plain(sent["reason"], "Give a reason: a few words on why the queue should stand.")


REQUEUE_SHAPE = 'Send a JSON object with job numbers and one text: {"jobs": [1, 2], "reason": "..."}.'


def requeue_request(body: bytes) -> tuple[list[int], str]:
    """The job numbers and the reason of a request to requeue: a JSON object with "jobs" and "reason" and nothing
    else. Raises Bad. A number is a whole number above nought, written as a number: no text, no fraction, no true
    or false, none twice, and at most MAX_REQUEUE_JOBS of them."""
    try:
        sent = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise Bad(REQUEUE_SHAPE) from None
    if not isinstance(sent, dict) or set(sent) != {"jobs", "reason"} or not isinstance(sent["reason"], str) or not isinstance(sent["jobs"], list):
        raise Bad(REQUEUE_SHAPE)
    jobs = sent["jobs"]
    if not jobs or len(jobs) > MAX_REQUEUE_JOBS:
        raise Bad(f"Name between 1 and {MAX_REQUEUE_JOBS} job numbers in one request.")
    if any(type(n) is not int or not 0 < n < 2 ** 53 for n in jobs) or len(set(jobs)) != len(jobs):
        raise Bad("A job number is a whole number above nought, and each is named once.")
    return list(jobs), _plain(sent["reason"], "Give a reason: a few words on why these files should run again.")


def requeue_room(db, now: float | None = None) -> int:
    """How many more files the key may put back in line now: REQUEUE_PER_DAY within 24 hours."""
    now = now or time.time()
    with _lock:
        note = db.meta(NOTE) or {}
    return max(0, REQUEUE_PER_DAY - sum(1 for t in note.get("requeued") or [] if t > now - 86400))


def note_requeued(db, count: int, now: float | None = None) -> None:
    """Count files that were put back in line with the key."""
    now = now or time.time()
    with _lock:
        note = db.meta(NOTE)
        if note and count > 0:
            kept = [t for t in note.get("requeued") or [] if t > now - 86400][-REQUEUE_PER_DAY:]
            db.set_meta(NOTE, {**note, "requeued": kept + [now] * count}, wiped=True)


def turn_off(db) -> bool:
    """Remove the key: monitoring is off. True when there was one."""
    global _refused
    with _lock:
        had = db.meta(NOTE) is not None
        db.forget_meta(NOTE)
        _refused = 0
    return had


def _limits() -> dict:
    """The limits as the card's directions and the text for an agent state them, so neither can drift from the code."""
    return {"state_every": int(STATE_EVERY), "logs_every": int(LOGS_EVERY), "pause_every": int(PAUSE_EVERY), "max_period_hours": MAX_PERIOD // 3600,
            "max_back_days": MAX_BACK // 86400, "max_reason": MAX_REASON, "requeue_every": int(REQUEUE_EVERY),
            "max_requeue_jobs": MAX_REQUEUE_JOBS, "requeue_per_day": REQUEUE_PER_DAY}


def state(db, now: float | None = None) -> dict:
    """What the Settings card shows. Never the key, and never its hash."""
    now = now or time.time()
    with _lock:
        note = db.meta(NOTE)
        pending = _refused
    if not note:
        return {"on": False, "may_pause": False, "may_requeue": False, "lifetime_days": LIFETIME // 86400, "limits": _limits()}
    return {"on": True, "expired": now >= note["expires"], "created": note["created"], "created_by": note.get("created_by", ""),
            "expires": note["expires"], "last_used": note.get("last_used"), "used": note.get("used", 0),
            "used_24h": sum(1 for t in note.get("recent", []) if t > now - 86400), "refused": note.get("refused", 0) + pending,
            "may_pause": bool(note.get("may_pause")), "may_requeue": bool(note.get("may_requeue")),
            "requeued_24h": sum(1 for t in note.get("requeued") or [] if t > now - 86400),
            "lifetime_days": LIFETIME // 86400, "limits": _limits()}


def allowed(db, sent: str | None, now: float | None = None) -> bool:
    """Whether this header value is the key in force. A refused request is counted and writes nothing."""
    global _refused
    now = now or time.time()
    given = sent if sent and len(sent) <= MAX_HEADER else ""
    digest = _hash(given)                      # worked out whether or not a key exists: the time taken says nothing
    with _lock:
        note = db.meta(NOTE)
        right = bool(note) and bool(given) and hmac.compare_digest(digest, str(note.get("hash", "")))
        if right and now < note["expires"]:
            recent = [t for t in note.get("recent", []) if t > now - 86400][-(RECENT_KEPT - 1):]
            db.set_meta(NOTE, {**note, "last_used": now, "used": note.get("used", 0) + 1, "recent": [*recent, now],
                               "refused": note.get("refused", 0) + _refused}, wiped=True)
            _refused = 0
            _note_use(now)
            return True
        if note:
            _refused += 1
            _note_refusal(now, expired=right)
        return False


def _note_refusal(now: float, expired: bool) -> None:
    """One line an hour at most, and never the text that was sent. Called with the lock held."""
    global _refused_logged, _refused_since_line
    _refused_since_line += 1
    if now - _refused_logged < 3600:
        return
    applog.log.warning("Remote monitoring: %d request(s) were refused since the last line of this kind%s", _refused_since_line,
                       ": the key has expired, create a new one in Settings" if expired else " (no key, or not the key in force)")
    _refused_logged, _refused_since_line = now, 0


def _note_use(now: float) -> None:
    """One line a day. Called with the lock held."""
    global _used_logged_day, _used_since_line
    _used_since_line += 1
    day = time.strftime("%Y%m%d", time.localtime(now))
    if day != _used_logged_day:
        applog.log.info("Remote monitoring: read with the key (%d request(s) since the last line of this kind)", _used_since_line)
        _used_logged_day, _used_since_line = day, 0


class Limits:
    """How often the two addresses answer. Only requests with the right key are counted, so a stranger cannot use them up."""

    def __init__(self):
        self._guard = threading.Lock()
        self._last = {PATHS[0]: 0.0, PATHS[1]: 0.0, PAUSE: 0.0, REQUEUE: 0.0}
        self._writing = False

    def enter(self, path: str, now: float | None = None) -> float | None:
        """None: go ahead. Otherwise the seconds to wait."""
        now = now or time.time()
        every = {PATHS[0]: STATE_EVERY, PATHS[1]: LOGS_EVERY, PAUSE: PAUSE_EVERY, REQUEUE: REQUEUE_EVERY}[path]
        with self._guard:
            if path == PATHS[1] and self._writing:
                return LOGS_EVERY
            wait = self._last[path] + every - now
            if wait > 0:
                return wait
            self._last[path] = now
            if path == PATHS[1]:
                self._writing = True
        return None

    def leave(self, path: str, refused: bool = False) -> None:
        """The answer is out. A request that was refused for its own parameters did no work and does not count."""
        with self._guard:
            if path == PATHS[1]:
                self._writing = False
            if refused:
                self._last[path] = 0.0


limits = Limits()


# ---- the period of a request -----------------------------------------------------------------------

NUMBER = re.compile(r"^[0-9]{1,11}(\.[0-9]{1,6})?$")   # seconds since 1970 in plain digits: no sign, no exponent, no words


def period(params, now: float, logs: bool) -> tuple[float, float]:
    """(since, until) of a request, from its query as a list of (name, value). Raises Bad for anything else."""
    names = ("since", "until") if logs else ("since",)
    given: dict[str, float] = {}
    for name, value in params:
        if name not in names:
            raise Bad("Unknown parameter. This address takes: " + ", ".join(names) + ".")
        if name in given:
            raise Bad(f"Give {name} once.")
        if not NUMBER.match(value or ""):
            raise Bad(f"{name} is a time in seconds since 1970, in digits.")
        given[name] = float(value)
    until = given.get("until", now)
    if logs and "since" not in given:
        raise Bad("since is required.")
    since = given.get("since", now - DEFAULT_BACK)
    if until > now + SKEW:
        raise Bad("until lies in the future.")
    until = min(until, now)
    if since >= until:
        raise Bad("since must lie before until, and not in the future.")
    if logs and until - since > MAX_PERIOD:
        raise Bad(f"A period is at most {MAX_PERIOD // 3600} hours. Ask for a longer time in several requests.")
    if since < now - MAX_BACK:
        raise Bad(f"since may lie at most {MAX_BACK // 86400} days back.")
    return since, until


# ---- the log's lines -------------------------------------------------------------------------------

def stamp(line: str) -> float | None:
    """The time of a log record ("2027-01-02 03:04:05+0100 ..."), None for a line that continues one."""
    if not redact.RECORD.match(line):
        return None
    try:
        at = calendar.timegm((int(line[0:4]), int(line[5:7]), int(line[8:10]), int(line[11:13]), int(line[14:16]), int(line[17:19])))
        zone = line[19:24]
        if len(zone) == 5 and zone[0] in "+-" and zone[1:].isdigit():
            away = int(zone[1:3]) * 3600 + int(zone[3:5]) * 60
            return float(at - away if zone[0] == "+" else at + away)
        return float(time.mktime(time.strptime(line[:19], "%Y-%m-%d %H:%M:%S")))   # a line without a zone is this machine's time
    except (ValueError, OverflowError):
        return None


def _closed(path: str) -> float | None:
    """When a closed log file was closed, from its name; None for the file in use."""
    found = re.search(r"\.(\d{8})-(\d{6})(?:-\d+)?$", path)
    if not found:
        return None
    try:
        return time.mktime(time.strptime(found.group(1) + found.group(2), "%Y%m%d%H%M%S"))
    except (ValueError, OverflowError):
        return None


def _log_files(since: float) -> list[str]:
    """The stored log files that can hold a line from `since` on, oldest first."""
    names = []
    for path in reversed(applog.files()):
        closed = _closed(path)
        if closed is None or closed >= since - 2:
            names.append(path)
    return names


def _lines(path: str):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                yield line.rstrip("\n")
    except OSError:
        return


def log_counts(since: float, until: float) -> dict:
    """How many ERROR and WARNING records the log holds in the period, and the time of the newest of each. No text."""
    found = {"errors": 0, "warnings": 0, "last_error": None, "last_warning": None}
    for path in _log_files(since):
        for line in _lines(path):
            level = line[25:32]
            if level not in ("ERROR  ", "WARNING", "CRITICA"):
                continue
            at = stamp(line)
            if at is None or not since <= at <= until:
                continue
            kind = "warning" if level == "WARNING" else "error"
            found[kind + "s"] += 1
            found["last_" + kind] = max(found["last_" + kind] or 0, at)
    return found


# ---- stricter than the redacted export -------------------------------------------------------------

ACCOUNT = re.compile(r"^(Signed in|Signed out|Sign-in|User created|User changed|User deleted|No user accounts|VC_RESET_ADMIN)\b"
                     r"|password|passphrase|\baccount", re.IGNORECASE)
URL = re.compile(r"\b[A-Za-z][A-Za-z0-9+.\-]*://[^\s\"'<>]+")
PUBLIC = ("ghcr.io", "github.com", "api.github.com", "raw.githubusercontent.com")   # addresses every installation names alike
# Tags of a file that name its content, as tools print them ("    title           : ...").
TAGS = re.compile(r"^(\s*(?:title|filename|file_name|album|album_artist|artist|show|episode_id|comment|description|synopsis|network|genre|"
                  r"composer|copyright|publisher|handler_name|location|keywords|subject|author|performer|season_number|episode_sort)\s*[:=]\s*)(.+)$",
                  re.IGNORECASE)
PATHISH = re.compile(r"(?<![0-9A-Za-z_\]\)\.\-<])/[^\s\"'<>|]+")
WITHHELD_PATH = "(line withheld: it holds a path the redaction does not know)"


USER, ADDRESS, MIN_USER = redact.USER, redact.ADDRESS, redact.MIN_USER
BY, BY_WORDS, WHO, IPV4, IPV6 = redact.BY, redact.BY_WORDS, redact.WHO, redact.IPV4, redact.IPV6


class Strict:
    """What every text of a monitoring answer passes through after the ordinary redaction."""

    def __init__(self, redactor: redact.Redactor, names: list[str] | None = None):
        self.redactor = redactor
        self.accounts = redact.Accounts(names)

    @staticmethod
    def _url(match: re.Match) -> str:
        host = match.group(0).split("://", 1)[1].split("/", 1)[0].lower()
        return match.group(0) if host in PUBLIC else ADDRESS

    def _known_place(self, token: str) -> bool:
        """Whether a word that begins with a slash is safe to pass: a program location, a coded path, an address of the app, or no name at all."""
        if all(redact.CODED.match(part) for part in token.split("/") if part):
            return True
        token = token.rstrip(".,:;!?)]}")
        if len(token) <= 2 or not any(c.isalpha() for c in token):
            return True
        if token.startswith("//"):
            return token[2:].split("/", 1)[0].lower() in PUBLIC
        if token == "/api" or token.startswith("/api/"):
            return True
        if (token + "/").startswith(redact.SYSTEM_PREFIXES) and not any(token == r or token.startswith(r + "/") for r in self.redactor.user_roots):
            return True
        return all(redact.CODED.match(part) for part in token.split("/") if part)

    def line(self, line: str) -> str:
        """One line, after the ordinary redaction. A line that still holds a path is withheld."""
        if not line:
            return line
        line = URL.sub(self._url, line)
        line = self.accounts.line(line)
        line = TAGS.sub(lambda m: m.group(1) + redact.REDACTED, line)
        if any(not self._known_place(m.group(0)) for m in PATHISH.finditer(line)):
            return WITHHELD_PATH
        return line

    def text(self, text: str) -> str:
        return "\n".join(self.line(part) for part in text.split("\n")) if text else text

    def data(self, value):
        """A copy of a JSON-like structure with every text, and every key that is a path, passed through `line`."""
        if isinstance(value, dict):
            return {(self.redactor.path(k) if isinstance(k, str) and k.startswith("/") else k): self.data(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.data(v) for v in value]
        if isinstance(value, str):
            return self.text(value)
        return value


SCOPES_KEPT = 256


def cut_log(paths: list[str], since: float, until: float, redactor: redact.Redactor, strict: Strict, jobs: dict, write, limit: int = MAX_LOG_BYTES) -> dict:
    """Write the log lines of the period, redacted, through `write(text)`. Returns what was counted.

    `jobs`: {job number: (when the job was made, [its paths])} as the database knows them now. A record that
    names a job is passed only when the job's file names are known for that record: from a line inside the
    files read here that named them, or from the database when the job on record there existed at the
    record's time (job numbers start again after History is cleared). Otherwise the record is withheld, with
    its number left standing so the gap can be seen.
    """
    counted = {"lines": 0, "account_lines_left_out": 0, "job_lines_withheld": 0, "path_lines_withheld": 0, "bytes": 0}
    learned: dict[int, list[str]] = {}
    scopes: OrderedDict = OrderedDict()
    base = redactor.scope(redactor.user_roots)
    apply, read = None, 0     # apply None: the record these lines belong to is not passed on (also the start of the cut)

    def scope_of(job_id: int, at: float):
        known = learned.get(job_id)
        if known is None:
            made, paths_known = jobs.get(job_id, (None, None))
            if made is None or at < made - 5 or not any(paths_known):
                return None
            known = [p for p in paths_known if p]
        key = (job_id, len(known))
        if key not in scopes:
            scopes[key] = redactor.scope([*known, *redactor.user_roots])
            while len(scopes) > SCOPES_KEPT:
                scopes.popitem(last=False)
        scopes.move_to_end(key)
        return scopes[key]

    def put(text: str) -> None:
        counted["lines"] += 1
        counted["bytes"] += len(text) + 1
        write(text + "\n")

    for path in paths:
        for line in _lines(path):
            read += len(line) + 1
            at = stamp(line)
            if at is None:                      # continues the record before it
                if apply is not None:
                    passed = strict.line(apply(line))
                    counted["path_lines_withheld"] += passed == WITHHELD_PATH
                    put(passed)
                continue
            apply = None
            found = redact.JOB.search(line)
            job_id = int(found.group(1)) if found else None
            if job_id is not None:              # learn the job's names from any record read, also one before the period
                for match in redact.QUOTED.finditer(line):
                    try:
                        named = json.loads(match.group(0)) if match.group(1) is not None else match.group(2)
                    except ValueError:
                        continue
                    if "started" in line[: match.start()]:
                        learned[job_id] = []
                    if job_id in learned and named not in learned[job_id] and not redactor._is_system(named):
                        learned[job_id].append(named)
            if not since <= at <= until:
                continue
            if read > limit:
                raise TooLarge("The log of this period is larger than one answer may carry. Ask for a shorter period.")
            head, message = line[:33], line[33:]
            if ACCOUNT.search(message):
                counted["account_lines_left_out"] += 1
                continue
            if job_id is not None:
                apply = scope_of(job_id, at)
                if apply is None:
                    counted["job_lines_withheld"] += 1
                    put(f"{head}Job {job_id}: line withheld, its file is not known here")
                    continue
            else:
                apply = base
            passed = strict.line(apply(line))
            if passed == WITHHELD_PATH:
                counted["path_lines_withheld"] += 1
                passed, apply = head + WITHHELD_PATH, None
            put(passed)
    return counted


# ---- /api/monitor ----------------------------------------------------------------------------------

REASONS = frozenset({label for _, _, label in learn.CATEGORIES} | set(learn.VERDICTS.values())
                    | {"Converted", "Converted (video copied)", "Original restored", "Cancelled", "Checked", "Error", "Other"})


def _reason(value) -> str:
    """A finished file's reason as History files it. Only the program's own labels are passed."""
    return value if value in REASONS else "Other"


def summary(db, manager, sampler, since: float, now: float) -> dict:
    """The answer of /api/monitor. Counts, job numbers, times and the program's own labels: no path, no name, no message."""
    from .worker import in_schedule
    settings = db.settings()
    with _lock:
        note = db.meta(NOTE) or {}
    stages = manager.stages()
    paused = set(manager.paused_ids())
    running = []
    for job_id in sorted(stages):
        job = db.get_job(job_id)
        if job:
            running.append({"job": job_id, "kind": job.get("kind"), "step": stages[job_id], "status": job.get("status"),
                            "progress": job.get("progress"), "started": job.get("started"), "paused": job_id in paused})
    low = manager.low_space or None
    # Why the queue stands, when the app or this monitoring paused it: who, which kind and when. Never the text.
    stands = db.meta(serious.NOTE) if settings["paused"] else None
    rows = db.finished_since(since)
    by_status = {status: 0 for status in FINISHED}
    kept: dict[str, int] = {}
    failed, encodes = [], {}
    converted = {"files": 0, "source_bytes": 0, "output_bytes": 0, "estimated_files": 0, "estimated_saved_bytes": 0, "saved_bytes_of_estimated": 0}
    last = None
    for row in rows:
        by_status[row["status"]] = by_status.get(row["status"], 0) + 1
        last = max(last or 0, row["finished"] or 0) or last
        if row["status"] == "skipped":
            kept[_reason(row["reason"])] = kept.get(_reason(row["reason"]), 0) + 1
        elif row["status"] == "failed":
            failed.append({"job": row["id"], "finished": row["finished"], "reason": _reason(row["reason"])})
        elif row["status"] == "done" and row["kind"] == "convert" and row["output_size"]:
            converted["files"] += 1
            converted["source_bytes"] += row["source_size"] or 0
            converted["output_bytes"] += row["output_size"]
            if row["estimate"] is not None:
                converted["estimated_files"] += 1
                converted["estimated_saved_bytes"] += row["estimate"]
                converted["saved_bytes_of_estimated"] += (row["source_size"] or 0) - row["output_size"]
            tries = str(min(max(row["attempts"], 1), 4))
            encodes[tries] = encodes.get(tries, 0) + 1
    failed.sort(key=lambda f: f["finished"] or 0, reverse=True)
    new_issues = db.issues_since(since)
    latest = sampler.latest()
    gpus = [{"name": g.get("name"), "load": g.get("load"), "encoder_load": g.get("encoder_load"), "decoder_load": g.get("decoder_load"),
             "mem_used_mb": g.get("mem_used_mb"), "mem_total_mb": g.get("mem_total_mb"), "temp_c": g.get("temp_c")} for g in latest.get("gpus") or []][:4]
    return {
        "schema": 1, "version": __version__, "time": now, "started": STARTED, "since": since, "key_expires": note.get("expires"),
        "may_pause": bool(note.get("may_pause")), "may_requeue": bool(note.get("may_requeue")),
        "requeue_left": max(0, REQUEUE_PER_DAY - sum(1 for t in note.get("requeued") or [] if t > now - 86400)),
        "queue": {"paused": bool(settings["paused"]),
                  "paused_by": {"by": stands.get("by"), "kind": stands.get("kind"), "at": stands.get("at")} if stands else None,
                  "in_schedule": bool(in_schedule(settings)), "waiting": db.waiting_counts(),
                  "order": settings["queue_order"], "finish": manager.queue_finish(settings), "preparing_update": bool(update.preparing(db)),
                  "low_space": {"low": bool(low), "free": low.get("free") if low else None, "limit": low.get("limit") if low else None},
                  "library_missing": bool(manager.missing)},
        "running": running,
        "finished": {"count": by_status, "converted": converted, "encodes": encodes, "last": last},
        "failed": {"count": len(failed), "listed": failed[:LISTED]},
        "kept": kept,
        "issues": {"open": db.issue_counts(), "new": {"count": len(new_issues), "listed": new_issues[:LISTED]}},
        "log": log_counts(since, now),
        "machine": {"cpu": latest.get("cpu"), "ram_used": latest.get("ram_used"), "ram_total": latest.get("ram_total"), "gpus": gpus,
                    "encoders": sorted(name for name, e in hardware.detect().items() if e.get("available"))},
    }


# ---- /api/monitor/logs -----------------------------------------------------------------------------

def folder() -> str:
    return os.path.join(config.TEMP_DIR, "monitor")


def clean() -> int:
    """Remove what an interrupted answer left in the temp folder. At every start."""
    removed = 0
    try:
        names = os.listdir(folder())
    except OSError:
        return 0
    for name in names:
        try:
            os.unlink(os.path.join(folder(), name))
            removed += 1
        except OSError:
            pass
    return removed


def _short(job: dict) -> dict:
    return {key: job.get(key) for key in ("id", "kind", "path", "root", "created", "place")}


def logs(db, since: float, until: float, names: list[str]) -> tuple[str, str, dict]:
    """Write the zip of a period to the temp folder. Returns (its path, the name to send it under, its manifest).

    The caller sends the file and removes it. On any failure nothing is left behind.
    Always redacted: there is no argument that could turn that off.
    """
    from . import logexport
    os.makedirs(folder(), exist_ok=True)
    path = os.path.join(folder(), secrets.token_hex(8) + ".zip")
    redactor = redact.Redactor(redact.user_roots(db))
    strict = Strict(redactor, names)
    job = lambda j: strict.data(redact.coarse(redactor.job(j)))
    try:
        ids = db.finished_between(since, until)
        if len(ids) > MAX_FINISHED:
            raise TooLarge("More files finished in this period than one answer may carry. Ask for a shorter period.")
        files = []
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            def text(name: str, value) -> None:
                z.writestr(name, json.dumps(value, indent=1))
                files.append(name)

            system = logexport.system_facts(db, True)
            system["media_roots"] = [redactor.path(p) for p in config.MEDIA_ROOTS]
            text("system.json", strict.data(redactor.data(system)))
            text("settings.json", strict.data(redactor.data(about.settings_export(db))))
            text("issues.json", strict.data(issues.export(db)))
            text("jobs/in-work.json", [job(j) for j in db.list_jobs(list(ACTIVE), 1000, 0)])
            waiting = db.waiting_counts()
            text("jobs/waiting.json", {"count": sum(waiting.values()), "by_kind": waiting,
                                       "first": [job(_short(j)) for j in db.list_jobs(["queued"], WAITING_LISTED, 0)]})
            for n, at in enumerate(range(0, len(ids), FINISHED_PER_FILE), 1):
                text(f"jobs/finished-{n:05d}.json", [job(j) for j in db.jobs_by_id(ids[at:at + FINISHED_PER_FILE])])
            with z.open("logs/mediaconverter.log", "w") as out:
                counted = cut_log(_log_files(since), since, until, redactor, strict, db.job_files(), lambda line: out.write(line.encode("utf-8", "replace")))
            files.append("logs/mediaconverter.log")
            manifest = {"schema": 1, "version": __version__, "redacted": True, "since": since, "until": until, "written": time.time(),
                        "jobs": {"finished_in_period": len(ids), "in_work": len(db.list_jobs(list(ACTIVE), 1000, 0)), "waiting": sum(waiting.values())},
                        "log": counted, "files": files,
                        "left_out": "sign-in, password and user-account lines (counted in log.account_lines_left_out); lines of jobs whose file "
                                    "is not known here and lines that still held a path are withheld in place, and counted"}
            z.writestr("manifest.json", json.dumps(manifest, indent=1))
        return path, f"mediaconverter-monitor-{int(since)}-{int(until)}.zip", manifest
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
