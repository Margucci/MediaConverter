"""Accounts, sign-in sessions and roles.

Every /api route needs a signed-in user, except signing in itself and the container
health probe. Three roles:

  admin     everything, including settings and other users
  operator  queue, run and cancel work; no settings, no users
  viewer    read only

A fresh installation has one account, `username` / `password`, which must set a new
password before anything else works. A forgotten admin password is reset from outside
the web UI, by someone who controls the container:

  docker exec <container> python -m vc.auth reset-admin
  or the environment variable VC_RESET_ADMIN=<any new value, such as today's date>

Both put the `username` account back to its default password with a forced change.
The variable acts once per value, so leaving it in place does not reset again.

Passwords are stored as scrypt hashes. Session tokens are random, kept only as SHA-256
hashes, and sent in an HttpOnly, SameSite=Strict cookie.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import sys
import threading
import time

ROLES = ("viewer", "operator", "admin")
RANK = {role: i for i, role in enumerate(ROLES)}
DEFAULT_USER, DEFAULT_PASSWORD = "username", "password"
COOKIE = "vc_session"
SESSION_SECONDS = 14 * 24 * 3600
MIN_PASSWORD = 8
MAX_PASSWORD = 256          # bounds the work a sign-in request can ask for
MAX_USERNAME = 64

# scrypt cost: 64 MB and about a tenth of a second per check.
_N, _R, _P = 2 ** 16, 8, 1
_MAXMEM = 128 * 1024 * 1024


class AuthError(Exception):
    """A request that cannot be honoured. `status` is the HTTP status to answer with."""

    def __init__(self, status: int, message: str, code: str = ""):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


# passwords ----------------------------------------------------------------
# Each check takes 64 MB while it runs. Without a limit, a burst of sign-in requests could ask for
# all of it at once; with one, they queue.
_hashing = threading.BoundedSemaphore(4)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    with _hashing:
        digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=32)
    return "$".join(["scrypt", str(_N), str(_R), str(_P), base64.b64encode(salt).decode(), base64.b64encode(digest).decode()])


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        with _hashing:
            got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                                 maxmem=_MAXMEM, dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


_DUMMY = hash_password(secrets.token_urlsafe(16))  # checked when the user does not exist, so both cases take as long


def check_new_password(password: str, username: str = "") -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise AuthError(400, f"The password needs at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise AuthError(400, f"The password can have at most {MAX_PASSWORD} characters.")
    if password.lower() in (DEFAULT_PASSWORD, DEFAULT_USER) or (username and password.lower() == username.lower()):
        raise AuthError(400, "Choose a password other than the default or the user name.")


def check_username(name: str) -> str:
    name = (name or "").strip()
    if not 1 <= len(name) <= MAX_USERNAME or any(c.isspace() or ord(c) < 32 for c in name):
        raise AuthError(400, f"A user name has 1 to {MAX_USERNAME} characters and no spaces.")
    return name


# sign-in throttling ---------------------------------------------------------
class Throttle:
    """Slows repeated failed sign-ins. Kept in memory: a restart clears it.

    After FREE failures the next attempt must wait, and the wait doubles with each
    further failure up to LIMIT. Counted per address and user name together, so someone
    guessing from one machine does not lock the real user out from another, and per
    address alone at a higher count, so one machine cannot try many names quickly.
    """
    FREE, FIRST_WAIT, LIMIT, FORGET = 5, 30.0, 900.0, 3600.0
    ADDRESS_FREE = 20

    def __init__(self):
        self._lock = threading.Lock()
        self._fails: dict[tuple, tuple[int, float, float]] = {}  # key -> (count, blocked until, last failure)

    def _keys(self, address: str, username: str) -> list[tuple[tuple, int]]:
        return [(("pair", address, username.lower()), self.FREE), (("address", address), self.ADDRESS_FREE)]

    def wait(self, address: str, username: str, now: float | None = None) -> float:
        """Seconds until another attempt is allowed; 0 when it may go ahead."""
        now = time.time() if now is None else now
        with self._lock:
            return max([0.0] + [self._fails[k][1] - now for k, _ in self._keys(address, username) if k in self._fails])

    def failed(self, address: str, username: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            for key in [k for k, v in self._fails.items() if now - v[2] > self.FORGET]:
                del self._fails[key]
            for key, free in self._keys(address, username):
                count = self._fails.get(key, (0, 0.0, 0.0))[0] + 1
                over = count - free + 1  # the FREE-th failure in a row starts the waiting
                until = now + min(self.LIMIT, self.FIRST_WAIT * 2 ** (over - 1)) if over >= 1 else 0.0
                self._fails[key] = (count, until, now)

    def succeeded(self, address: str, username: str) -> None:
        with self._lock:
            self._fails.pop(("pair", address, username.lower()), None)


throttle = Throttle()


# accounts -------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'viewer',
    must_change INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    last_login REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,              -- SHA-256 of the cookie value
    user_id INTEGER NOT NULL,
    created REAL NOT NULL,
    expires REAL NOT NULL
);
"""


def public(row) -> dict:
    return {"id": row["id"], "username": row["username"], "role": row["role"], "must_change": bool(row["must_change"]),
            "created": row["created"], "last_login": row["last_login"]}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Accounts:
    """User and session storage on the application database."""

    def __init__(self, db):
        self.db = db
        with db._lock:
            db._conn.executescript(SCHEMA)

    # users
    def users(self) -> list[dict]:
        return [public(r) for r in self.db._exec("SELECT * FROM users ORDER BY username COLLATE NOCASE")]

    def _row(self, user_id: int):
        return self.db._exec("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()

    def _by_name(self, username: str):
        return self.db._exec("SELECT * FROM users WHERE username=?", (username,)).fetchone()

    def _admins(self) -> int:
        return self.db._exec("SELECT COUNT(*) AS n FROM users WHERE role='admin'").fetchone()["n"]

    def create(self, username: str, password: str, role: str, must_change: bool = True, default_ok: bool = False) -> dict:
        username = check_username(username)
        if role not in ROLES:
            raise AuthError(400, "The role must be admin, operator or viewer.")
        if not default_ok:
            check_new_password(password, username)
        if self._by_name(username):
            raise AuthError(409, "That user name is already taken.")
        self.db._exec("INSERT INTO users(username, password, role, must_change, created) VALUES(?,?,?,?,?)",
                      (username, hash_password(password), role, int(must_change), time.time()))
        return public(self._by_name(username))

    def update(self, user_id: int, acting_id: int, role: str | None = None, password: str | None = None) -> dict:
        """Change another user's role or set a new password for them (which they must then change)."""
        row = self._row(user_id)
        if not row:
            raise AuthError(404, "User not found.")
        if role is not None and role != row["role"]:
            if role not in ROLES:
                raise AuthError(400, "The role must be admin, operator or viewer.")
            if row["role"] == "admin" and self._admins() <= 1:
                raise AuthError(409, "This is the only admin. Make another user an admin first.")
            self.db._exec("UPDATE users SET role=? WHERE id=?", (role, user_id))
            self.end_sessions(user_id)  # the old role must not live on in an open session
        if password is not None:
            check_new_password(password, row["username"])
            self.db._exec("UPDATE users SET password=?, must_change=? WHERE id=?",
                          (hash_password(password), int(user_id != acting_id), user_id))
            self.end_sessions(user_id)
        return public(self._row(user_id))

    def delete(self, user_id: int, acting_id: int) -> None:
        row = self._row(user_id)
        if not row:
            raise AuthError(404, "User not found.")
        if user_id == acting_id:
            raise AuthError(409, "You cannot delete the account you are signed in with.")
        if row["role"] == "admin" and self._admins() <= 1:
            raise AuthError(409, "This is the only admin. Make another user an admin first.")
        self.end_sessions(user_id)
        self.db._exec("DELETE FROM users WHERE id=?", (user_id,))

    def change_own_password(self, user_id: int, current: str, new: str, keep_token: str = "", address: str = "") -> None:
        row = self._row(user_id)
        # Guessing the current password from a signed-in session is slowed like guessing at sign-in.
        name = "password-change:" + (row["username"] if row else "")
        waiting = throttle.wait(address, name)
        if waiting > 0:
            raise AuthError(429, f"Too many wrong passwords. Try again in {_span(waiting)}.", code=str(int(waiting) + 1))
        if not row or not verify_password((current or "")[:MAX_PASSWORD], row["password"]):
            throttle.failed(address, name)
            raise AuthError(403, "The current password is not correct.")
        throttle.succeeded(address, name)
        check_new_password(new, row["username"])
        if new == current:
            raise AuthError(400, "The new password must differ from the current one.")
        self.db._exec("UPDATE users SET password=?, must_change=0 WHERE id=?", (hash_password(new), user_id))
        self.end_sessions(user_id, except_token=keep_token)

    # sessions
    def login(self, username: str, password: str, address: str) -> tuple[str, dict]:
        """Returns (cookie value, user). Raises AuthError 401 on a wrong name or password, 429 when slowed."""
        username = (username or "").strip()[:MAX_USERNAME]
        password = password if isinstance(password, str) else ""
        waiting = throttle.wait(address, username)
        if waiting > 0:
            raise AuthError(429, f"Too many failed sign-ins. Try again in {_span(waiting)}.", code=str(int(waiting) + 1))
        # A name with a control character is nobody's. (SQLite's case-blind comparison stops at a NUL,
        # so "name\0anything" would otherwise be found as "name".)
        row = self._by_name(username) if username and not any(ord(c) < 32 or ord(c) == 127 for c in username) else None
        ok = verify_password(password[:MAX_PASSWORD], row["password"] if row else _DUMMY) and row is not None
        if not ok:
            throttle.failed(address, username)
            raise AuthError(401, "Wrong user name or password.")
        throttle.succeeded(address, username)
        token = secrets.token_urlsafe(32)
        now = time.time()
        self.db._exec("DELETE FROM sessions WHERE expires < ?", (now,))
        self.db._exec("INSERT INTO sessions(token, user_id, created, expires) VALUES(?,?,?,?)",
                      (_token_hash(token), row["id"], now, now + SESSION_SECONDS))
        self.db._exec("UPDATE users SET last_login=? WHERE id=?", (now, row["id"]))
        return token, public(self._row(row["id"]))

    def user_for(self, token: str | None) -> dict | None:
        if not token:
            return None
        now = time.time()
        row = self.db._exec("SELECT u.*, s.expires AS expires FROM sessions s JOIN users u ON u.id = s.user_id "
                            "WHERE s.token=? AND s.expires > ?", (_token_hash(token), now)).fetchone()
        if not row:
            return None
        if row["expires"] - now < SESSION_SECONDS / 2:  # in regular use a session does not run out
            self.db._exec("UPDATE sessions SET expires=? WHERE token=?", (now + SESSION_SECONDS, _token_hash(token)))
        return public(row)

    def logout(self, token: str | None) -> None:
        if token:
            self.db._exec("DELETE FROM sessions WHERE token=?", (_token_hash(token),))

    def end_sessions(self, user_id: int, except_token: str = "") -> None:
        self.db._exec("DELETE FROM sessions WHERE user_id=? AND token<>?", (user_id, _token_hash(except_token) if except_token else ""))

    # first start and resets
    def ensure_default(self) -> bool:
        """Create the default admin when there is no account at all. True when it was created."""
        if self.db._exec("SELECT COUNT(*) AS n FROM users").fetchone()["n"]:
            return False
        self.create(DEFAULT_USER, DEFAULT_PASSWORD, "admin", must_change=True, default_ok=True)
        return True

    def reset_admin(self) -> None:
        """Put the default admin account back: default password, admin role, forced change, signed out everywhere."""
        row = self._by_name(DEFAULT_USER)
        if row:
            self.db._exec("UPDATE users SET password=?, role='admin', must_change=1 WHERE id=?",
                          (hash_password(DEFAULT_PASSWORD), row["id"]))
            self.end_sessions(row["id"])
        else:
            self.create(DEFAULT_USER, DEFAULT_PASSWORD, "admin", must_change=True, default_ok=True)

    def apply_reset_request(self, value: str | None) -> bool:
        """Act on VC_RESET_ADMIN once per distinct value. True when a reset was done."""
        value = (value or "").strip()
        if not value or self.db.meta("reset_admin_applied") == value:
            return False
        self.reset_admin()
        self.db.set_meta("reset_admin_applied", value)
        return True


def _span(seconds: float) -> str:
    seconds = int(seconds) + 1
    return f"{seconds} seconds" if seconds < 90 else f"{round(seconds / 60)} minutes"


# what each role may call ------------------------------------------------------
OPEN = {("POST", "/api/auth/login"), ("GET", "/api/health")}
# Routes a signed-in user may always use, also before the default password is changed.
OWN = {("GET", "/api/auth/me"), ("POST", "/api/auth/logout"), ("POST", "/api/auth/password")}
ADMIN_PREFIXES = ("/api/users", "/api/settings", "/api/watch", "/api/ledger", "/api/statistics/reset",
                  "/api/logs", "/api/import")


def required_role(method: str, path: str) -> str:
    """The lowest role that may make this request. Reading needs viewer; changing work needs
    operator; settings, watch folders, records, logs and users need admin."""
    if method in ("GET", "HEAD", "OPTIONS"):
        # The log bundle names who signed in from where, and whatever was typed into the user name box.
        return "admin" if path.startswith(("/api/users", "/api/export/logs")) else "viewer"
    if path.startswith("/api/watch/") and path.endswith("/scan"):
        return "operator"
    if any(path == p or path.startswith(p + "/") for p in ADMIN_PREFIXES):
        return "admin"
    return "operator"


def allowed(user: dict, method: str, path: str) -> bool:
    need = required_role(method, path)
    if method == "PUT" and path == "/api/settings":
        need = "operator"  # the route itself lets an operator change nothing but "paused" (see may_change_settings)
    return RANK[user["role"]] >= RANK[need]


def may_change_settings(user: dict, keys: set) -> bool:
    """Pausing and resuming the queue is running work, although it is stored as a setting."""
    return user["role"] == "admin" or (user["role"] == "operator" and keys == {"paused"})


# command line -------------------------------------------------------------------
def main(argv: list[str]) -> int:
    from .db import Database
    if argv[:1] == ["reset-admin"] and len(argv) == 1:
        Accounts(Database()).reset_admin()
        print(f'The "{DEFAULT_USER}" account is an admin again with the password "{DEFAULT_PASSWORD}". '
              "It must set a new password at the next sign-in. Its open sessions were ended.")
        return 0
    if argv[:1] == ["list"] and len(argv) == 1:
        for user in Accounts(Database()).users():
            print(f'{user["username"]}\t{user["role"]}' + ("\tmust change password" if user["must_change"] else ""))
        return 0
    print("usage: python -m vc.auth reset-admin | list", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
