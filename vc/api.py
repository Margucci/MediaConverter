"""HTTP API and static web UI."""
from __future__ import annotations

import json
import os
import time
from contextlib import asynccontextmanager

from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import threading

from . import (__version__, about, appbackup, audio, audiocheck, auth, catalog, classify, compare, config, files, folders, hardware, issues, learn, logexport,
               locations, log, monitor, scanner, serious, storage, telemetry, testbench, testprofile, tools, update)
from .db import ACTIVE, FINISHED, NO_BACKUP_ACK, Database
from .probe import probe
from .redact import quote
from .worker import Manager

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")

db: Database
manager: Manager
accounts: auth.Accounts
sampler = telemetry.Sampler()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db, manager, accounts
    os.makedirs(config.TEMP_DIR, exist_ok=True)
    # Before the log files are opened and the database is read: a restore that waited for this start is
    # carried out, and at the first start of another version the data is backed up as the earlier one left it.
    restored = appbackup.apply_pending()
    backed_up = appbackup.before_update()
    log.setup()
    logexport.clean(everything=True)   # a prepared log export does not outlive a restart
    appbackup.clean_temp()
    monitor.clean()
    monitor.STARTED = time.time()
    db = Database()
    appbackup.note_restored(db, restored)
    appbackup.note_start(db, backed_up)
    _apply_log_limits()
    _apply_cpu_limit()
    accounts = auth.Accounts(db)
    if accounts.ensure_default():
        log.log.info('No user accounts yet: created the default admin "%s". It must set a new password at first sign-in.', auth.DEFAULT_USER)
    if accounts.apply_reset_request(os.environ.get("VC_RESET_ADMIN")):
        log.log.warning('VC_RESET_ADMIN: the "%s" account was reset to its default password and must set a new one. '
                        "This value will not reset it again.", auth.DEFAULT_USER)
    log.log.info("Media Converter %s started. Encoders available: %s", __version__,
                 ", ".join(name for name, e in hardware.detect().items() if e["available"]) or "none")
    # The GPU self-tests (decoding, and whether each hardware encoder acts on half a step of its quality
    # level) run now on a thread of their own, so the answers are in the log from the start and no page
    # waits for them. (CPU encoders are tested when one is first used.)
    hardware.start_checks()
    locations.apply(db)   # the media folders an Admin chose join the ones named in VC_MEDIA_ROOTS
    manager = Manager(db)
    manager.player_files = compare.player.files
    manager.start()
    sampler.start()
    yield
    compare.player.close()
    sampler.stop()
    manager.stop()
    log.log.info("Media Converter stopped")


# The generated API pages are switched off: they would describe every route to anyone who can reach the port.
app = FastAPI(title="MediaConverter", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


# Other names this installation is reached by, as "host" or "host:port", comma separated. Only needed
# behind a proxy that replaces the Host header with its own.
PUBLIC_HOSTS = {h.strip().lower() for h in os.environ.get("VC_PUBLIC_HOSTS", "").split(",") if h.strip()}
MAX_BODY = 1024 * 1024  # bytes; the largest real request is a settings import of a few kilobytes
# Sent with every response. The page loads only its own files, cannot be framed by another site,
# and a file is never treated as something other than its stated type.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                               "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
}


def _refuse(status: int, detail: str, code: str = "", headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"detail": detail, "code": code}, status_code=status, headers={"Cache-Control": "no-store", **(headers or {})})


@app.middleware("http")
async def gate(request: Request, call_next):
    """Every /api route needs a signed-in user whose role allows the request."""
    # The path the router will match, taken from the same place the router takes it. request.url is
    # rebuilt from the Host header, which the client chooses, so it must not decide who gets in.
    path, method = request.scope["path"], request.method
    if path in monitor.PATHS or path in monitor.WRITES:
        return await _monitoring(request, call_next, path, method)
    if not path.startswith("/api/"):
        return await call_next(request)
    if method not in ("GET", "HEAD", "OPTIONS"):
        # Requests are small JSON. A body with no stated length, or a large one, is refused unread.
        length = request.headers.get("content-length", "")
        if "transfer-encoding" in request.headers or (length and not length.isdigit()):
            return _refuse(411, "Request refused: it must state its length.")
        # One route takes a file: an app backup to restore from. It is written to disk as it arrives (see the route).
        limit = appbackup.UPLOAD_BYTES if (method, path) == ("POST", "/api/backup/upload") else MAX_BODY
        if length and int(length) > limit:
            return _refuse(413, f"Request refused: larger than {limit // 1024 // 1024} MB." if limit > MAX_BODY else f"Request refused: larger than {MAX_BODY // 1024} KB.")
        # A page on another site must not be able to act with this browser's session. The cookie is
        # SameSite=Strict already; this also refuses a request whose stated origin is another host.
        # The origin is held against the Host header only. A forwarding header is not used: whoever sends
        # the request can set it. A proxy that rewrites Host is named in VC_PUBLIC_HOSTS instead.
        origin = request.headers.get("origin")
        hosts = {(request.headers.get("host") or "").lower(), *PUBLIC_HOSTS}
        if origin and urlsplit(origin).netloc.lower() not in hosts:
            return _refuse(403, "Request refused: it did not come from this application's own page.")
    if (method, path) in auth.OPEN:
        return await call_next(request)
    user = accounts.user_for(request.cookies.get(auth.COOKIE))
    if user is None:
        return _refuse(401, "Sign in to continue.", "signed_out")
    request.state.user = user
    if (method, path) not in auth.OWN:
        if user["must_change"] or user["needs_username"]:
            return _refuse(403, "Choose your user name and password before doing anything else." if user["needs_username"]
                           else "Set a new password before doing anything else.", "password_change_required")
        if not auth.allowed(user, method, path):
            return _refuse(403, f"Your role ({user['role']}) cannot do this.", "forbidden")
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-store")
    return response


async def _monitoring(request: Request, call_next, path: str, method: str):
    """The addresses of the monitoring (vc/monitor.py) are decided here and nowhere else.

    Only a GET that carries the key in force gets an answer from the two that read, and only a POST that
    carries it from the two that change something (monitor.WRITES: pause the queue, put finished files
    back in line). No session opens them, also not an Admin's: the cookie is not looked at. The key is
    read from its own header and from nothing else, and no other route reads that header, so it opens
    nothing but these four. Every refusal without the key is the answer any route gives without a
    session: it does not say whether monitoring is on. Only a holder of the key learns whether a
    permission is switched on.
    """
    if method != ("POST" if path in monitor.WRITES else "GET") or not monitor.allowed(db, request.headers.get(monitor.HEADER)):
        return _refuse(401, "Sign in to continue.", "signed_out")
    if path in monitor.WRITES:
        if not monitor.permitted(db, path):
            if path == monitor.PAUSE:
                return _refuse(403, "Pausing the queue with the monitoring key is not switched on in this app's Settings.", "pause_not_allowed")
            return _refuse(403, "Putting files back in line with the monitoring key is not switched on in this app's Settings.", "requeue_not_allowed")
        # The body is a few words. One with no stated length, or a long one, is refused unread.
        length = request.headers.get("content-length", "")
        if "transfer-encoding" in request.headers or not length.isdigit():
            return _refuse(411, "Request refused: it must state its length.")
        if int(length) > monitor.MAX_BODY:
            return _refuse(413, f"Request refused: larger than {monitor.MAX_BODY // 1024} KB.")
    wait = monitor.limits.enter(path)
    if wait is not None:
        return _refuse(429, "Too many requests. Try again later.", "too_many", {"Retry-After": str(int(wait) + 1)})
    refused = True
    try:
        if path in monitor.WRITES:
            request.state.monitor_body = await request.body()   # read here, where its length was checked; the route only looks at it
        response = await call_next(request)
        refused = response.status_code == 400
    finally:
        monitor.limits.leave(path, refused)
    response.headers["Cache-Control"] = "no-store"
    return response


# An answer that took this long is written to the log, so a page that hangs leaves a trace of which request
# it waited for. Named by method and route only: the address itself is the sender's text and can hold a name.
SLOW_SECONDS = 2.0
SLOW_REPEAT = 60.0   # seconds before the same route is written again; the answers in between are counted
SLOW_EXPECTED = {("POST", "/api/export/logs"), ("GET", "/api/export/logs"), ("GET", "/api/monitor/logs"),   # these write the export while the page waits
                 ("POST", "/api/backup/export"), ("POST", "/api/backup/upload"), ("POST", "/api/backup/inspect"), ("POST", "/api/backup/restore")}
_slow_lock = threading.Lock()
_slow_seen: dict[tuple[str, str], list[float]] = {}   # route -> [when last written, slow answers since then]


def note_slow(method: str, path: str, seconds: float, now: float | None = None) -> bool:
    """Write a slow answer to the log. False when it was only counted, or is of a route that is expected to take long."""
    if seconds < SLOW_SECONDS or (method, path) in SLOW_EXPECTED:
        return False
    now = time.time() if now is None else now
    with _slow_lock:
        seen = _slow_seen.setdefault((method, path), [0.0, 0])
        if now - seen[0] < SLOW_REPEAT:
            seen[1] += 1
            return False
        more, seen[0], seen[1] = int(seen[1]), now, 0
    log.log.warning("Slow answer: %s %s took %.1f s%s", method, path, seconds,
                    f" ({more} more slow answer(s) of this route since the last line)" if more else "")
    return True


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """Outermost: also covers the pages, the files they load and every refusal. Times every answer."""
    began = time.monotonic()
    try:
        response = await call_next(request)
    finally:
        took = time.monotonic() - began
        if took >= SLOW_SECONDS:
            # The route as it is written in this file ("/api/jobs/{job_id}"), never the address as it was sent.
            route = getattr(request.scope.get("route"), "path", "") or ("/api/..." if request.scope["path"].startswith("/api/") else "a file of the page")
            note_slow(request.method if request.method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE") else "?", route, took)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


@app.exception_handler(OverflowError)
async def number_out_of_range(request: Request, exc: OverflowError):
    """A number in the request that no record could have, such as an id of thirty digits."""
    return _refuse(400, "A number in the request is out of range.")


@app.exception_handler(auth.AuthError)
async def auth_error(request: Request, exc: auth.AuthError):
    return _refuse(exc.status, exc.message, exc.code if exc.status != 429 else "slow_down",
                   {"Retry-After": exc.code} if exc.status == 429 else None)


class SignIn(BaseModel):
    username: str = ""
    password: str = ""


class NewPassword(BaseModel):
    current: str = ""
    new: str | None = None        # may be left out by the default account when only its name is still to be chosen
    username: str | None = None   # the default account's own choice of name


class UserIn(BaseModel):
    username: str
    password: str
    role: str = "viewer"


class UserChange(BaseModel):
    role: str | None = None
    password: str | None = None


def _address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


@app.get("/api/health")
def health_probe():
    """For the container health check. Says nothing about the installation."""
    return {"ok": True}


@app.post("/api/auth/login")
def login(body: SignIn, request: Request):
    address = _address(request)
    try:
        token, user = accounts.login(body.username, body.password, address)
    except auth.AuthError as exc:
        if exc.status == 401:
            log.log.warning("Sign-in failed for %r from %s", body.username[:auth.MAX_USERNAME], address)
        raise
    log.log.info("Signed in: %s (%s) from %s", user["username"], user["role"], address)
    response = JSONResponse(user, headers={"Cache-Control": "no-store"})
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_SECONDS, httponly=True, samesite="strict", secure=_secure(request), path="/")
    return response


@app.post("/api/auth/logout")
def logout(request: Request):
    accounts.logout(request.cookies.get(auth.COOKIE))
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.COOKIE, path="/")
    return response


@app.get("/api/auth/me")
def me(request: Request):
    return request.state.user


@app.post("/api/auth/password")
def change_password(body: NewPassword, request: Request):
    user = request.state.user
    now = accounts.change_own_password(user["id"], body.current, body.new, keep_token=request.cookies.get(auth.COOKIE, ""),
                                       address=_address(request), username=body.username)
    if now["username"] != user["username"]:
        log.log.info('Account set up: "%s" is now %s (%s)', user["username"], now["username"], now["role"])
    else:
        log.log.info("Password changed: %s", user["username"])
    return {"ok": True, "user": now}


@app.get("/api/users")
def users():
    return {"users": accounts.users(), "roles": list(auth.ROLES), "min_password": auth.MIN_PASSWORD}


@app.post("/api/users")
def add_user(body: UserIn, request: Request):
    created = accounts.create(body.username, body.password, body.role, must_change=True)
    log.log.info("User created: %s (%s) by %s", created["username"], created["role"], request.state.user["username"])
    return created


@app.put("/api/users/{user_id}")
def change_user(user_id: int, body: UserChange, request: Request):
    acting = request.state.user
    changed = accounts.update(user_id, acting["id"], role=body.role, password=body.password)
    log.log.info("User changed: %s (%s%s) by %s", changed["username"], changed["role"],
                 ", new password set" if body.password is not None else "", acting["username"])
    return changed


@app.delete("/api/users/{user_id}")
def remove_user(user_id: int, request: Request):
    acting = request.state.user
    name = next((u["username"] for u in accounts.users() if u["id"] == user_id), str(user_id))
    accounts.delete(user_id, acting["id"])
    log.log.info("User deleted: %s by %s", name, acting["username"])
    return {"ok": True}


def _apply_log_limits() -> None:
    settings = db.settings()
    log.configure(settings["log_max_mb"], settings["log_max_days"])


def _apply_cpu_limit() -> None:
    """Work that belongs to no job follows the saved CPU limit; every job reads it when it starts."""
    limits = tools.configure(db.settings())
    log.log.info("CPU limit: %s, %d of %d threads for video work, %d of them for scoring%s", "none" if not limits.percent else f"{limits.percent}%",
                 len(limits.all), limits.total, len(limits.scoring), f". {limits.notice}" if limits.notice else "")


def job_options(options: dict, admin: bool = False) -> dict:
    """Per-job overrides from a request, limited to what a job may override and checked like settings."""
    try:
        return config.job_options(options, admin)
    except ValueError as exc:
        raise HTTPException(400, f"invalid option: {exc}")


def checked(path: str) -> str:
    """Reject anything outside the configured media roots."""
    if not isinstance(path, str) or not path or "\x00" in path or len(path) > 4096:
        raise HTTPException(400, "not a usable path")
    real = os.path.realpath(path)
    if not config.in_media_roots(real):
        raise HTTPException(400, "path is outside the media folders mounted into the container")
    if not os.path.exists(real):
        raise HTTPException(404, "path not found")
    return real


class AddJobs(BaseModel):
    paths: list[str]
    options: dict = {}
    force: bool = False  # queue files even when the ledger says they were analyzed before


class CheckFiles(BaseModel):
    paths: list[str]
    depth: str = "quick"   # quick: read every packet. thorough: decode everything
    repair: bool = False   # rewrite files whose only faults are in timestamps or the index, without re-encoding


class WatchIn(BaseModel):
    path: str
    interval_minutes: int = 60
    options: dict = {}


class PathIn(BaseModel):
    path: str


STEPS = ("analyzing", "sampling", "encoding", "verifying", "finalizing")


def by_step(jobs: list) -> list:
    """Files in work in the order the Queue page shows them: the last step first (finalizing, verifying, encoding,
    sampling, analyzing). One file encodes and one is verified at a time, so the file nearest its end is on top.
    A file that waits for a step comes after the one running it; within a step, the file that started first."""
    def place(job: dict):
        step = STEPS.index(job["status"]) if job["status"] in STEPS else -1
        return (-step, 1 if job["detail"].get("waiting") else 0, job.get("started") or 0, job["id"])
    return sorted((j for j in jobs if j), key=place)


def summary(job: dict) -> dict:
    """Job without the bulky parts of its detail, for list views.

    `waiting` must stay in: a job standing in line keeps the status and progress of its last step,
    and a list that does not know it is waiting shows that step as if it were running.
    """
    d = job["detail"]
    slim = {k: d[k] for k in ("source", "content", "prediction", "encoded", "result", "live", "audio_offer", "timing", "test", "health",
                              "warnings", "needs_program_change", "waiting", "waiting_attempt", "restored") if k in d}
    if isinstance(slim.get("timing"), dict) and "steps" in slim["timing"]:
        # The list of every step's start and end is read by the details window alone, which asks for the whole job. In a
        # list it was a quarter of each answer, sent again every two seconds.
        slim["timing"] = {k: v for k, v in slim["timing"].items() if k != "steps"}
    if "prediction" not in d and "result" not in d and job["status"] in FINISHED:
        # A file that was kept before any setting was chosen: the best score its samples reached, where any were scored.
        scores = [t["vmaf"] for run in d.get("search") or [] for t in run.get("trials") or [] if isinstance(t.get("vmaf"), (int, float))]
        if scores:
            slim["sample_best"] = max(scores)
    return {**{k: v for k, v in job.items() if k != "detail"}, "detail": slim}


def _depths(encoders: dict) -> dict:
    """Configurations each search depth tests on the encoder that would be used now."""
    from .encoders import SPECS, candidates
    settings = db.settings()
    usable = hardware.pick_encoders(settings["codec"], settings["hardware"])
    if not usable:
        return {}
    return {"encoder": SPECS[usable[0]].label,
            "levels": {d: {"configurations": len(candidates(usable[0], d, False)), "samples": n} for d, n in config.SEARCH_SAMPLES.items()}}


@app.get("/api/system")
def system(refresh: bool = False):
    """What this system can do. It never waits for the GPU self-tests: while they run (some twenty seconds
    after a start, or after "Re-test encoders") the answer says `checking` and carries what is known so
    far, and the page asks again. Only the encoder tests of a re-test are waited for."""
    encoders = hardware.detect(force=refresh)
    if refresh:
        hardware.start_checks(force=True)
    known = hardware.checks_known()
    if known["checking"]:
        hardware.start_checks()   # no run under way and no result: start one (does nothing while one runs)
    return {"version": __version__, "encoders": encoders, "search_depths": _depths(encoders), "libvmaf": hardware.has_libvmaf(), "audio_metric": audiocheck.available(),
            "gpu_decode": known["gpu_decode"], "half_steps": known["half_steps"], "checking": known["checking"],
            "cpu": tools.configure(db.settings()).public(), "defaults": dict(config.DEFAULTS),
            "gpus": hardware.gpu_stats(), "media_roots": config.MEDIA_ROOTS, "running": manager.running_ids()}


@app.get("/api/status")
def status():
    """Everything the dashboard polls, in one call."""
    system = sampler.snapshot()
    return {"stats": db.stats(), "ledger": db.ledger_stats(), "ledger_copies": db.ledger_copies(), "gpus": system["gpus"], "system": system, "settings": db.settings(),
            "issues": db.issue_count(), "issue_counts": db.issue_counts(),
            "locations": locations.listing(db, in_use=_library_in_use), "low_space": manager.low_space, "missing": manager.missing,
            "no_backup_ack": db.meta(NO_BACKUP_ACK) if config.deletes_originals(db.settings()) else None,
            "active": by_step([db.get_job(i) for i in manager.running_ids()]), "paused": manager.paused_ids(), "time": time.time(),
            "update": _update_state(), "finish": manager.queue_finish(db.settings()),
            "pause": serious.note(db, db.settings()), "version": __version__}   # the version: an open page learns that the app under it was updated


def _update_state() -> dict:
    """The update notice and the state of "Prepare for update", for every page."""
    settings = db.settings()
    preparing = update.preparing(db)
    if preparing:
        in_work = len(manager.running_ids())
        preparing = {**preparing, "in_work": in_work, "ready": in_work == 0}
    return {"notice": update.notice(db, settings), "building": update.building(db, settings), "preparing": preparing, "image": update.IMAGE}


@app.get("/api/system/history")
def system_history(range: str = "2m"):
    """Utilisation over one of the dashboard's ranges, with the moments jobs changed stage."""
    return sampler.history(range)


def sub_choices(found: dict) -> dict:
    """History's second filter as the page lists it: warnings first, then reasons, each with key, label and count, most frequent first."""
    warnings = [{"key": "w:" + kind, "label": issues.KINDS.get(kind, kind), "count": n} for kind, n in found["warnings"].items()]
    reasons = [{"key": "r:" + label, "label": label, "count": n} for label, n in found["reasons"].items()]
    by_count = lambda row: (-row["count"], row["label"])
    return {"warnings": sorted(warnings, key=by_count), "reasons": sorted(reasons, key=by_count)}


@app.get("/api/jobs")
def jobs(view: str = "queue", limit: int = 200, offset: int = 0, paged: bool = False, name: str = "", status: str = "", sort: str = "", sub: str = ""):
    """One page of a job list, in the order the list is shown.

    With `paged` the answer is {"items", "total", "limit", "offset"}, so the page can show how many
    there are and fetch only the page on screen (a watch folder can queue thousands of files).
    Without it, the items alone as before. `view=waiting` is the line alone: the files not yet started,
    in the order they will be taken, with the ids of the first and the last one of the whole line.
    History can be narrowed and ordered, over the whole list and not only the page sent: `name` is
    text the file's path must contain, `status` one or more of done, skipped, failed and cancelled
    (comma separated), `sort=status` puts failed files first, then kept, cancelled and converted.
    `sub` is the second filter: "w:<kind>" for entries that carry that warning, "r:<reason>" for
    entries with that reason. The answer then also carries "all", the number of entries without the
    filters, and "subs", the warnings and reasons that occur for the chosen name and status, each
    with its label and count.
    """
    limit, offset = max(1, min(limit, 1000)), max(0, offset)
    if view == "tests":
        statuses, kind = None, "test"
    else:
        statuses = {"queue": ["queued", *ACTIVE], "waiting": ["queued"], "history": list(FINISHED), "all": None}.get(view)
        kind = ("convert", "check") if view == "history" else None
    order = "added" if view == "tests" else db.settings()["queue_order"]
    every, name = statuses, name.strip()[:200] if view == "history" else ""
    sub = sub.strip()[:200] if view == "history" else ""
    if view == "history":
        if sub and sub[:2] not in ("w:", "r:"):
            raise HTTPException(400, "sub must start with w: (a warning) or r: (a reason)")
        wanted = [s for s in (part.strip() for part in status.split(",")) if s]
        if any(s not in FINISHED for s in wanted):
            raise HTTPException(400, "status must be one or more of: " + ", ".join(FINISHED))
        if sort not in ("", "newest", "status"):
            raise HTTPException(400, "sort must be newest or status")
        statuses = wanted or statuses
        order = "status" if sort == "status" else order
    items = [summary(j) for j in db.list_jobs(statuses, limit, offset, kind=kind, order=order, name=name, sub=sub)]
    if not paged:
        return items
    found = {"items": items, "total": db.count_jobs(statuses, kind, name, sub), "limit": limit, "offset": offset}
    if view == "history":
        found["all"] = found["total"] if statuses == every and not name and not sub else db.count_jobs(every, kind)
        found["subs"] = sub_choices(db.sub_statuses(statuses, kind, name))
    if view == "waiting":   # the ends of the whole line, so a page knows which row cannot move further
        found["first"], found["last"] = db.queue_edges(order)
    return found


@app.get("/api/jobs/{job_id}")
def job(job_id: int):
    found = db.get_job(job_id)
    if not found:
        raise HTTPException(404, "job not found")
    # Whether the original and the optimized file can be played side by side: the details window shows, greys out or leaves out its button.
    settings = db.settings()
    return {**found, "compare": compare.availability(found, settings),
            # Where the original is: the details window offers Download, Delete and Restore only for one in the backup folder.
            "original": {k: v for k, v in storage.original(found, settings, locations.listing(db, settings)).items() if k != "path"}}


# The side-by-side player. A job id is all a request names: the two paths come from the job's record and are
# checked again each time (compare.pair). Operators and admins only (auth.required_role).
@app.exception_handler(compare.Refused)
async def player_refused(request: Request, exc: compare.Refused):
    return _refuse(exc.status, exc.message, exc.code)


def _played(job_id: int) -> dict:
    found = db.get_job(job_id)
    if not found:
        raise HTTPException(404, "job not found")
    return found


@app.post("/api/compare/{job_id}/open")
def player_open(job_id: int):
    """Take the player for the page that asks. Only one plays at a time: another page that had it stops."""
    return compare.player.open(_played(job_id), db.settings())


@app.get("/api/compare/{job_id}/start")
def player_start(job_id: int, session: str = "", t: float = 0.0):
    """The picture at or before `t` seconds: where a stream or a pair of stills begins."""
    return compare.player.start(_played(job_id), db.settings(), session, t)


@app.get("/api/compare/{job_id}/stream")
def player_stream(job_id: int, session: str = "", t: float = 0.0, back: float = 0.02, audio: int = -1, n: int = 0):
    """Both files from `t` on as one video: original in the upper half, optimized in the lower. Ends with the connection.

    `n` counts the page's stream requests, so that one arriving behind a newer one does not stop it.
    """
    body = compare.player.play(_played(job_id), db.settings(), session, t, back, audio if audio in (0, 1) else None, max(0, n))
    return StreamingResponse(body, media_type="video/mp4", headers={"Cache-Control": "no-store"})


@app.get("/api/compare/{job_id}/still")
def player_still(job_id: int, session: str = "", side: int = 0, t: float = 0.0, back: float = 0.02):
    """The exact picture of the original (side 0) or the optimized file (side 1) at `t`, at full resolution."""
    data = compare.player.picture(_played(job_id), db.settings(), session, side, t, back)
    return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})


def _present(paths: list[str]) -> tuple[list[str], list[str]]:
    """The paths that can be queued, and the ones that are no longer there.

    A file can be renamed, moved or deleted between the moment a list was shown and the click
    (a converted .mp4 becomes .mkv). Such a path is left out and the rest goes ahead. A path that
    is not usable at all (outside the media folders) still refuses the whole request, before
    anything is queued.
    """
    usable, missing = [], []
    for path in paths:
        try:
            usable.append(checked(path))
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            missing.append(path)
    return usable, missing


@app.post("/api/jobs")
def add_jobs(body: AddJobs):
    options = job_options(body.options)
    usable, missing = _present(body.paths)
    totals = {"found": 0, "added": 0, "processed": 0}   # processed: left out because the record of processed files knows them
    for path in usable:
        result = scanner.enqueue(db, path, options, force=body.force)
        totals = {k: totals[k] + result[k] for k in totals}
    log.log.info("Queue request: %d of %d files added from %d path(s)%s", totals["added"], totals["found"], len(body.paths),
                 f"; {len(missing)} path(s) left out because they are no longer there" if missing else "")
    return {**totals, "missing": len(missing)}


@app.post("/api/checks")
def add_checks(body: CheckFiles):
    """Queue health checks. They report on a file and, when asked, repair container faults; they never re-encode."""
    options = {"check_depth": "thorough" if body.depth == "thorough" else "quick", "check_repair": bool(body.repair)}
    usable, missing = _present(body.paths)
    totals = {"found": 0, "added": 0}
    for path in usable:
        result = scanner.enqueue(db, path, options, force=True, kind="check")
        totals = {k: totals[k] + result[k] for k in totals}
    log.log.info("Health check request: %d of %d files added from %d path(s)%s", totals["added"], totals["found"], len(body.paths),
                 f"; {len(missing)} path(s) left out because they are no longer there" if missing else "")
    return {**totals, "missing": len(missing)}


@app.post("/api/jobs/{job_id}/cancel")
def cancel(job_id: int):
    if not manager.cancel(job_id):
        raise HTTPException(409, "job is not queued or running")
    return {"ok": True}


@app.post("/api/jobs/{job_id}/pause")
def pause_job(job_id: int):
    """Stop a running file's work where it is. It keeps its place in line; a restart of the app forgets the pause."""
    if not manager.pause(job_id):
        raise HTTPException(409, "job is not running")
    return {"ok": True}


@app.post("/api/jobs/{job_id}/resume")
def resume_job(job_id: int):
    if not manager.resume(job_id):
        raise HTTPException(409, "job is not running")
    return {"ok": True}


@app.post("/api/jobs/{job_id}/start")
def start_job(job_id: int, request: Request):
    """Run one waiting file although the queue is paused or outside its hours. The rest of the line stays where it is.

    The file takes its turn like any other (the limits on files at once and on free space still apply) and
    runs to its end. Refused while an update is being prepared, when nothing new may start.
    """
    if update.preparing(db):
        raise HTTPException(409, "An update is being prepared, so no new file starts. Cancel \"Prepare for update\" first.")
    if not db.start_job(job_id):
        raise HTTPException(409, "This file is not waiting in the queue.")
    log.log.info("Job %d started by %s while the queue holds", job_id, request.state.user["username"])
    return {"ok": True}


class MoveJob(BaseModel):
    to: str


@app.post("/api/jobs/{job_id}/move")
def move_job(job_id: int, body: MoveJob, request: Request):
    """Put a waiting file at the top or the bottom of the queue. It keeps that place whatever the queue order is."""
    if body.to not in ("top", "bottom"):
        raise HTTPException(400, "to must be top or bottom")
    if not db.move_job(job_id, body.to):
        raise HTTPException(409, "This file is not waiting in the queue.")
    log.log.info("Job %d moved to the %s of the queue by %s", job_id, body.to, request.state.user["username"])
    return {"ok": True}


@app.post("/api/update/prepare")
def update_prepare(request: Request):
    """Start no new file and let the files in work finish, so the app can be updated without losing work. Admins only."""
    return {"preparing": update.prepare(db, request.state.user["username"])}


@app.post("/api/update/cancel")
def update_cancel(request: Request):
    update.cancel(db, request.state.user["username"])
    return {"preparing": None}


@app.post("/api/update/check")
def update_check_now():
    """Read the published version now. Admins only. The answer is what was found, also when the address could not be reached."""
    if not db.settings()["update_check"]:
        raise HTTPException(409, "The update check is turned off in Settings.")
    found = update.check(db)
    # "running" is read by the page's message: without it the message said "Running: undefined".
    return {"running": __version__, "latest": found["latest"], "building": found["building"], "error": found["error"],
            "notice": update.notice(db, db.settings())}


def run_again(job_id: int, by_agent: bool = False) -> int | tuple[int, str, str]:
    """Put a finished job back in line to run next. The one way a Retry happens: the page's button and the monitoring's
    requeue (vc/monitor.py) both come here, so neither can do what the other is refused.

    Returns how many Issues entries of the file were cleared, or the refusal as (status, a fixed word for it, the text)."""
    found = db.get_job(job_id)
    if not found:
        return 409, "not_found", "only finished jobs can be retried"
    if found["status"] not in FINISHED:
        return 409, "not_finished", "only finished jobs can be retried"
    # A finished conversion that took its original's place: the file at that place is the app's own output. A Retry would
    # clear the entry's scores and the original's date and then only find "already converted". Not once the original is back.
    placed = (found.get("detail") or {}).get("original") or {}
    if found["kind"] == "convert" and found["status"] == "done" and placed.get("replaced") and not placed.get("restored"):
        return 409, "converted", "This entry is a finished conversion: the file at its place is the converted one, and a new run would only find that it is converted already."
    try:
        st = os.stat(found["path"])
    except OSError:
        return 404, "source_gone", "source file no longer exists"
    # The owner's wish: a retried file runs next, whatever the queue order is (Database.QUEUE_ORDER).
    if not db.retry_job(job_id, st.st_size, st.st_mtime, by_agent=by_agent):
        return 409, "not_finished", "only finished jobs can be retried"
    # The owner's wish: a file that is run again leaves the Issues list at once. If the run meets the problem again, it is listed anew.
    cleared = db.clear_issues_of(found["path"])
    if cleared or by_agent:
        log.log.info("Job %d: run again %s; %d Issues entr%s of the file cleared", job_id,
                     "from outside with the monitoring key" if by_agent else "on request", cleared, "y" if cleared == 1 else "ies")
    return cleared


@app.post("/api/jobs/{job_id}/retry")
def retry(job_id: int):
    done = run_again(job_id)
    if isinstance(done, tuple):
        raise HTTPException(done[0], done[2])
    return {"ok": True, "issues_cleared": done}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: int):
    found = db.get_job(job_id)
    if found and found["status"] in ACTIVE:
        raise HTTPException(409, "cancel the job first")
    db.delete_job(job_id)
    return {"ok": True}


@app.post("/api/jobs/clear")
def clear(which: str = "history", name: str = "", status: str = "", sub: str = ""):
    """Clear History, or the waiting files. With `name`, `status` or `sub` (as the History list takes them), only the
    History entries that match are cleared, on every page of the list. Clearing an entry removes its details, and
    with them the way to its original in the backup folder (side by side, download, restore); the file itself stays."""
    statuses = {"history": FINISHED, "queued": ("queued",)}.get(which)
    if not statuses:
        raise HTTPException(400, "which must be history or queued")
    name, sub = name.strip()[:200], sub.strip()[:200]
    if name or status.strip() or sub:
        if which != "history":
            raise HTTPException(400, "only History can be cleared by filter")
        wanted = [s for s in (part.strip() for part in status.split(",")) if s]
        if any(s not in FINISHED for s in wanted):
            raise HTTPException(400, "status must be one or more of: " + ", ".join(FINISHED))
        if sub and sub[:2] not in ("w:", "r:"):
            raise HTTPException(400, "sub must start with w: (a warning) or r: (a reason)")
        deleted = db.delete_matching(wanted or list(FINISHED), ("convert", "check"), name, sub)
        log.log.info("History: %d entries matching a filter were cleared", deleted)
        return {"deleted": deleted}
    deleted = db.delete_jobs(statuses) + db.delete_jobs(statuses, kind="check")
    if which == "queued":
        deleted += db.delete_jobs(statuses, kind="test")
    return {"deleted": deleted}


class TestScan(BaseModel):
    paths: list[str] = []      # empty means every media folder


class TestSelect(BaseModel):
    paths: list[str] = []
    count: int = 50
    full_share: int = 0             # percent of the set run as a full encode and verification
    seed: int | None = None         # from a preview, so the same set is queued
    options: dict = {}


def _test_folders(paths: list[str]) -> list[str]:
    return [checked(p) for p in paths] or [r for r in config.MEDIA_ROOTS if os.path.isdir(r)]


def _test_request(body: TestSelect) -> tuple:
    share = body.full_share
    if not 0 <= share <= 100:
        raise HTTPException(400, "full_share must be between 0 and 100")
    options = {"search_depth": "thorough", **job_options(body.options)}
    return _test_folders(body.paths), max(1, min(body.count, 500)), share, options, body.seed


@app.post("/api/tests/scan")
def tests_scan(body: TestScan):
    """Read the header of every video file in the folders. Kept, so the next scan reads only what changed."""
    if testbench.state()["running"]:
        raise HTTPException(409, "a scan is already running")
    threading.Thread(target=testbench.scan, name="vc-testbench", daemon=True, args=(db, _test_folders(body.paths))).start()
    return {"ok": True}


@app.post("/api/tests/plan")
def tests_plan(body: TestSelect):
    """What a test set from the scanned files would cover. Nothing is queued."""
    return testbench.public(testbench.plan(db, *_test_request(body)))


@app.post("/api/tests/select")
def tests_select(body: TestSelect):
    """Queue a representative set of scanned files as tests. Originals are never modified."""
    if testbench.state()["running"]:
        raise HTTPException(409, "a scan is running; wait for it to finish")
    result = testbench.queue(db, *_test_request(body))
    if not result["files"]:
        raise HTTPException(409, "scan the folders first")
    return result


class ProfileText(BaseModel):
    text: str = ""
    keep: bool = False   # keep the verified outputs in the output folder, whether or not the text says so (the Library's "Import list")


@app.post("/api/tests/profile/preview")
def tests_profile_preview(body: ProfileText):
    """What a pasted test profile would queue: its goal, the files found, what is missing, the settings that differ. Changes nothing."""
    try:
        return testprofile.public(testprofile.preview(db, body.text, body.keep))
    except testprofile.ProfileError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/tests/profile/queue")
def tests_profile_queue(body: ProfileText, request: Request):
    """Queue a pasted test profile's tests. Its settings apply to those tests only; originals are never modified."""
    if testbench.state()["running"]:
        raise HTTPException(409, "a scan is running; wait for it to finish")
    try:
        result = testprofile.queue(db, body.text, body.keep)
    except testprofile.ProfileError as exc:
        raise HTTPException(400, str(exc))
    log.log.info("Test profile imported by %s: %s, %d tests queued over %d run(s)%s", request.state.user["username"],
                 json.dumps(result["name"]), result["queued"], len(result["runs"]), ", outputs kept" if result["keep"] else "")
    return result


@app.get("/api/tests")
def tests():
    return {"selection": testbench.state(), "jobs": [summary(j) for j in db.list_jobs(None, 1000, 0, kind="test")]}


@app.get("/api/tests/export")
def tests_export(redact: bool = False):
    """Full detail of every test, for tuning. redact=true replaces file and folder names with codes and removes track titles."""
    data = {"version": __version__, "redacted": redact, "settings": db.settings(), "encoders": hardware.detect(),
            "coverage": db.meta("testbench_coverage"), "tests": db.list_jobs(None, 1000, 0, kind="test")}
    # The test profiles these tests came from, so whoever reads the export knows what each run was for.
    profiles: dict = {}
    for job in data["tests"]:
        name = job["options"].get("test_profile")
        if name:
            entry = profiles.setdefault(name, {"name": name, "goal": job["options"].get("test_goal", ""), "runs": {}})
            if job["options"].get("test_keep"):
                entry["keep"] = True   # an import list: the verified outputs were kept in the output folder
            entry["runs"][job["options"].get("test_run", "")] = entry["runs"].get(job["options"].get("test_run", ""), 0) + 1
    data["profiles"] = list(profiles.values())
    if redact:
        from .redact import Redactor, coarse
        r = Redactor(about._user_roots(db))
        data["settings"] = r.data(data["settings"])
        data["tests"] = [coarse(r.job(job)) for job in data["tests"]]
    return data


@app.post("/api/tests/clear")
def tests_clear():
    return {"deleted": db.delete_jobs(("queued", *FINISHED), kind="test")}


class IssueIds(BaseModel):
    ids: list[int] | None = None   # None dismisses every open entry
    shown: dict[int, float] | None = None   # per entry, when it was found as the page drew it: one found again since stays open


@app.get("/api/issues")
def issue_list():
    """Files whose result points at something the program should handle better. Every role may read it."""
    return {"issues": issues.listing(db), "kinds": issues.KINDS, "advice": issues.ADVICE}


@app.post("/api/issues/dismiss")
def issue_dismiss(body: IssueIds, request: Request):
    count = db.dismiss_issues(body.ids, body.shown)
    log.log.info("Issues dismissed by %s: %d", request.state.user["username"], count)
    if body.shown is None or body.ids is None:
        return {"dismissed": count}
    # Of the entries the page named, those that were found again after it was drawn: still listed, and the page says so.
    newer = db.open_issues_among([i for i in body.ids if i in body.shown])
    if newer:
        log.log.info("Issues: %d entries were found again after the page was drawn and stay listed", newer)
    return {"dismissed": count, "newer": newer}


@app.get("/api/issues/export")
def issue_export():
    """The open entries with file and folder names replaced by codes, as a file to hand over."""
    body = json.dumps(issues.export(db), indent=2)
    return Response(body, media_type="application/json", headers=_download(f"mediaconverter-issues-{about.stamp()}.json"))


@app.get("/api/savings")
def savings(days: int = 30):
    return {**db.stats(), **db.savings_report(days)}


@app.get("/api/statistics")
def statistics(days: int = 30, folder: str = ""):
    """Finished work and the library, for the Statistics page. `folder` narrows both to one library folder.

    The folder is only compared with stored paths; nothing is opened by it.
    """
    folder = folder[:1024]
    # Asked before the figures are read: they are handed out as last worked out while a newer reading is made, and the page then asks again soon.
    renewing = catalog.renewing()
    found = learn.statistics(db, max(1, min(days, 3650)), folder, list(config.MEDIA_ROOTS), [w["path"] for w in db.watches()])
    # "Why files were kept or failed" is counted from the library's files, as the list behind each bar is (files.reasons).
    return {**found, "reasons": files.reasons(files.snapshot(db), folder, float(found["since"] or 0.0)),
            "library": catalog.summary(db, folder), "queue": db.queue_savings(folder),
            "renewing": renewing}


# The file list behind the Statistics rings. A file is named by a key from the list, never by a path: the key is
# looked up in the same snapshot the rings are counted from (vc/files.py). Reading is open to every role, as the
# History is; queuing work from a file's panel needs an operator, like every other way of queuing.
@app.get("/api/library/files")
def library_files(request: Request, sort: str = "name", down: int = 0, page: int = 1, size: int = files.PAGE):
    """One page of the library files that fit the filters, with the count and size of all that fit."""
    want = files.clean(dict(request.query_params))
    found = files.listing(files.snapshot(db), want, sort, bool(down), page, size)
    return {**found, "want": want, "scanned_at": db.meta("library_scanned_at", 0.0), "since": db.meta("stats_since", 0.0)}


@app.get("/api/library/choices")
def library_choices():
    """What the list's filter menus offer."""
    return {**files.choices(files.snapshot(db)), "folder": catalog.summary(db)["folders"], "status": list(files.STATES)}


def _listed(key: str) -> dict:
    found = files.snapshot(db)["by_key"].get(key) if isinstance(key, str) and len(key) == 24 else None
    if not found:
        raise HTTPException(404, "This file is no longer in the library list.")
    return found


@app.get("/api/library/file/{key}")
def library_file(key: str):
    """Everything on record about one file of the list."""
    f = _listed(key)
    info = files.information(db, f["path"])
    settings = db.settings()
    jobs = [{**summary(j), "detail": {**summary(j)["detail"], **{k: j["detail"][k] for k in ("search", "attempts") if k in j["detail"]}}} for j in info["jobs"]]
    return {"file": {k: v for k, v in f.items() if k != "find"}, "scan": info["catalog"], "record": info["ledger"], "jobs": jobs, "results": info["results"],
            "issues": [{**i, "label": issues.KINDS.get(i["kind"], i["kind"])} for i in info["issues"]],
            "present": os.path.isfile(f["path"]),
            "output": {"mode": settings["output_mode"], "backup": bool(settings["backup_dir"])}}


class FileWork(BaseModel):
    depth: str = "quick"   # for a health check: quick | thorough


@app.post("/api/library/file/{key}/convert")
def library_file_convert(key: str, request: Request):
    """Queue a conversion of this file, also when it was analyzed before: the owner asked for it by name."""
    f = _listed(key)
    result = scanner.enqueue(db, checked(f["path"]), {}, force=True)
    if not result["added"]:
        raise HTTPException(409, "This file is already waiting or in work, or it is no longer there.")
    catalog.forget_cache()
    log.log.info("Queue request by %s from the file list: 1 file added", request.state.user["username"])
    return {"added": 1, "mode": db.settings()["output_mode"]}


@app.post("/api/library/file/{key}/check")
def library_file_check(key: str, request: Request, body: FileWork | None = None):
    """Queue a health check of this file. It reports and changes nothing."""
    f = _listed(key)
    depth = "thorough" if body and body.depth == "thorough" else "quick"
    result = scanner.enqueue(db, checked(f["path"]), {"check_depth": depth, "check_repair": False}, force=True, kind="check")
    if not result["added"]:
        raise HTTPException(409, "This file is already waiting or in work, or it is no longer there.")
    log.log.info("Health check request by %s from the file list: 1 file added", request.state.user["username"])
    return {"added": 1, "depth": depth}


@app.post("/api/statistics/scan")
def statistics_scan():
    """List every media folder and read the header of each new or changed video file, in the background."""
    if not catalog.start_scan(db):
        raise HTTPException(409, "a scan is already running")
    return {"ok": True}


@app.post("/api/statistics/reset")
def statistics_reset(what: str = "counters"):
    """Start counting again from now. counters: totals and breakdowns. learning: the history the search start is taken from.

    Nothing is deleted from the analysis record, so no file is analyzed again because of a reset.
    """
    key = {"counters": "stats_since", "learning": "learning_since"}.get(what)
    if not key:
        raise HTTPException(400, "what must be counters or learning")
    db.set_meta(key, time.time())
    log.log.info("Statistics reset: %s", what)
    return {"ok": True}


@app.post("/api/ledger/clear")
def clear_ledger(outcome: str = ""):
    """Forget analysis records so files are checked again. outcome: kept, failed, converted, or empty for all.

    "copies" forgets only the sources that were converted into the output folder and are themselves
    unchanged: the files still to do after a switch from the output folder to replacing originals.
    """
    if outcome not in ("", "kept", "failed", "converted", "copies"):
        raise HTTPException(400, "unknown outcome")
    deleted = db.ledger_forget_copies() if outcome == "copies" else db.ledger_clear(outcome or None)
    catalog.forget_cache()  # the Conversions ring reads this record
    return {"deleted": deleted}


@app.post("/api/analyze")
def analyze(body: PathIn):
    """Inspect one file without converting it."""
    info = probe(checked(body.path))
    settings = db.settings()
    audio.measure_missing_bitrates(info)
    plan, note = audio.resolve(info, settings["audio_mode"], float(settings["audio_offer_pct"]))
    return {"info": info.to_dict(), "classification": classify.classify(info),
            "audio_estimate": audio.estimate(info), "audio_plan": plan, "audio_note": note}


def located(path: str, places: list[dict]) -> tuple[str, dict]:
    """A path inside any location, resolved through links, with the location it lies in. A link that leads out is refused."""
    if not isinstance(path, str) or not path or "\x00" in path or len(path) > 4096:
        raise HTTPException(400, "not a usable path")
    real = os.path.realpath(path)
    place = locations.where(real, places)
    if place is None:
        raise HTTPException(400, "path is outside the locations mounted into the container")
    if not os.path.exists(real):
        raise HTTPException(404, "path not found")
    return real, place


@app.get("/api/browse")
def browse(path: str = ""):
    """One folder of a location. In the library: folders and video files. Elsewhere: every file, folders with their totals.

    The answer carries the location's `role` and `root`; the page offers Convert only in a
    library and Delete only in storage. With no path: the library's media folders, as before.
    """
    if not path:
        return {"path": "", "parent": None, "entries": [{"name": r, "path": r, "dir": True, "size": 0} for r in config.MEDIA_ROOTS if os.path.isdir(r)]}
    real, place = located(path, locations.listing(db))
    if not os.path.isdir(real):
        raise HTTPException(400, "not a folder")
    parent = "" if real == place["path"] else os.path.dirname(real)
    if place["role"] != "library":
        return {"path": real, "parent": parent, "role": place["role"], "root": place["path"], **storage.listing(real, place)}
    real = checked(path)
    entries = []
    with os.scandir(real) as it:
        for e in it:
            if e.name.startswith("."):
                continue
            try:
                # A link is listed only when what it points at is inside the media folders too.
                if e.is_symlink() and not config.in_media_roots(e.path):
                    continue
                is_dir = e.is_dir()
                if not is_dir and os.path.splitext(e.name)[1].lower() not in config.VIDEO_EXTENSIONS:
                    continue
                entries.append({"name": e.name, "path": e.path, "dir": is_dir, "size": 0 if is_dir else e.stat().st_size})
            except OSError:
                continue  # a broken link, or a file that vanished while the folder was read
    entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    # What the app knows about each file, for the columns of the folder view: looked up by path, so a folder of a
    # large library answers as fast as one of a small library. The names are the ones the Statistics rings use.
    known = db.folder_states([e["path"] for e in entries if not e["dir"]])
    for e in entries:
        if e["dir"]:
            continue
        k = known.get(e["path"], {})
        traits = k.get("traits") or {}
        e["status"] = "waiting" if k.get("waiting") else k["outcome"] if k.get("outcome") in catalog.STATES else "new"
        # A file kept for a good reason is shown in green, any other kept file as a warning (learn.KEPT_AS_INTENDED).
        e["kept_ok"] = e["status"] == "kept" and learn.kept_as_intended(learn.categorize("skipped", k.get("reason") or ""))
        e["codec"], e["resolution"] = traits.get("codec", ""), traits.get("resolution", "")
    # The watch folders, so the folder view can mark a watched folder and offer to stop watching it.
    watches = [{k: w[k] for k in ("id", "path", "interval_minutes", "enabled")} for w in db.watches()]
    return {"path": real, "parent": parent, "role": "library", "root": place["path"], "entries": entries, "watches": watches}


# Storage locations (vc/locations.py) and what may be done in them (vc/storage.py).
@app.get("/api/locations")
def location_list():
    return {"locations": locations.listing(db, in_use=_library_in_use)}


class LocationRole(BaseModel):
    path: str
    role: str


def _library_in_use(folder: str) -> str:
    inside = lambda p: p == folder or p.startswith(folder.rstrip("/") + "/")  # noqa: E731
    if any(inside(os.path.realpath(w["path"])) for w in db.watches()):
        return f"A watch folder lies in {folder}. Remove it on the Watch folders page first."
    if any(inside(p) for p in db.busy_paths()):
        return f"Files from {folder} are in the queue or in work. Let them finish or remove them first."
    return ""


@app.put("/api/locations")
def location_role(body: LocationRole, request: Request):
    """Give a location its role: "library" or "storage". Admins only. A role that is set by itself cannot be changed."""
    try:
        locations.choose(db, os.path.realpath(body.path) if body.path else "", body.role, _library_in_use)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    catalog.forget_cache()
    log.log.info("Location %s: role set to %s by %s", body.path, body.role, request.state.user["username"])
    return {"locations": locations.listing(db, in_use=_library_in_use)}


@app.exception_handler(storage.Refused)
async def storage_refused(request: Request, exc: storage.Refused):
    return _refuse(409, str(exc), "refused")


class StorageDelete(BaseModel):
    paths: list[str]
    confirm: bool = False


@app.post("/api/storage/delete")
def storage_delete(body: StorageDelete, request: Request):
    """Delete files and folders in a storage location. Without `confirm`: how many files and bytes it would be, nothing removed."""
    if len(body.paths) > 5000:
        raise HTTPException(400, "too many paths in one request")
    settings = db.settings()
    answer = storage.delete(db, body.paths, settings, locations.listing(db, settings), request.state.user["username"],
                            running=manager.running_ids(), player_files=compare.player.files(), confirm=body.confirm)
    if answer["deleted"]:
        catalog.forget_cache()
    return answer


def _sent(path: str) -> FileResponse:
    """A whole file as a download. Sent in pieces, and a broken download can go on where it stopped (Range requests)."""
    return FileResponse(path, media_type="application/octet-stream", filename=os.path.basename(path),
                        headers={"Cache-Control": "no-store"})


@app.get("/api/storage/download")
def storage_download(path: str, request: Request):
    """Download one file from a storage location. Operators and admins."""
    real, place = located(path, locations.listing(db))
    if place["role"] != "storage" or locations.in_library(real) or not os.path.isfile(real):
        raise HTTPException(400, "Only a file in a location with the role Storage can be downloaded.")
    log.log.info("Storage: %s downloads %s", request.state.user["username"], quote(real))
    return _sent(real)


@app.get("/api/storage/cleanup")
def storage_cleanup_preview(days: float):
    """What the backup clean-up would delete now if it were set to `days` days. Nothing is removed."""
    settings = db.settings()
    plan = storage.cleanup_plan(db, settings, locations.listing(db, settings), days=days)
    return {"files": plan["files"], "bytes": plan["bytes"], "kept": plan["kept"]}


def _converted(job_id: int) -> dict:
    found = db.get_job(job_id)
    if not found:
        raise HTTPException(404, "job not found")
    return found


@app.get("/api/jobs/{job_id}/original")
def original_download(job_id: int, request: Request):
    """Download the original of a finished conversion from the backup folder. Operators and admins."""
    settings = db.settings()
    path = storage.download_path(_converted(job_id), settings, locations.listing(db, settings))
    log.log.info("Job %d: %s downloads the original", job_id, request.state.user["username"])
    return _sent(path)


@app.delete("/api/jobs/{job_id}/original")
def original_delete(job_id: int, request: Request):
    """Delete the original of a finished conversion from the backup folder for good. Admins only."""
    settings = db.settings()
    answer = storage.delete_original(db, _converted(job_id), settings, locations.listing(db, settings),
                                     request.state.user["username"], player_files=compare.player.files())
    return {"files": answer["files"], "bytes": answer["bytes"]}


@app.post("/api/jobs/{job_id}/restore")
def original_restore(job_id: int, request: Request):
    """Put the original back where it was and remove the converted file. Admins only. See storage.restore."""
    settings = db.settings()
    return storage.restore(db, _converted(job_id), settings, locations.listing(db, settings), request.state.user["username"],
                           player_files=compare.player.files(), after=catalog.forget_cache)


@app.get("/api/folders")
def pick_folder(path: str = "", use: str = "output"):
    """The folder picker beside the Output folder and Backup folder settings. Admins only (see auth.required_role).

    Lists folder names on the storage mounted into the container, so that a folder can be chosen
    by clicking. `use` is "output" or "backup": the answer says why the folder shown cannot be
    used for that, with the same check that runs when the setting is saved.
    """
    if use not in ("output", "backup", "appbackup") or not isinstance(path, str) or "\x00" in path or len(path) > 4096:
        raise HTTPException(400, "not a usable request")
    settings = db.settings()
    roots = folders.storage_roots([settings.get("output_dir", ""), settings.get("backup_dir", "")])
    if not path:
        return {"path": "", "parent": None, "entries": [{"name": r, "path": r} for r in roots], "problem": "Open a folder to choose it."}
    found = folders.listing(path, roots)
    if found is None:
        raise HTTPException(400, "That folder is not on the storage mounted into the container.")
    what = {"backup": "backup folder", "appbackup": "app backup folder"}.get(use, "output folder")
    return {**found, "problem": folders.problem(found["path"], what)}


@app.get("/api/settings")
def get_settings():
    return db.settings()


def _folder_problem(stored: dict, changes: dict) -> str:
    """Why the output or backup folder in `changes` cannot be saved; "" when nothing stands in the way.

    A folder is checked when it is set or changed, and when the output handling is switched to the
    mode that uses it. The same check runs again before every file (pipeline._check_places), since
    a folder that was fine when saved can be gone later.
    """
    new = {**stored, **changes}
    switched = "output_mode" in changes and changes["output_mode"] != stored.get("output_mode")
    backup, output = str(new.get("backup_dir") or "").strip(), str(new.get("output_dir") or "").strip()
    if backup and (backup != stored.get("backup_dir") or (switched and new.get("output_mode") == "replace")):
        problem = folders.problem(backup, "backup folder")
        if problem:
            return problem
    if "app_backup_dir" in changes and str(changes["app_backup_dir"] or "").strip() != str(stored.get("app_backup_dir") or "").strip():
        problem = appbackup.folder_problem(str(changes["app_backup_dir"] or ""))
        if problem:
            return problem
    if output != stored.get("output_dir") or (switched and new.get("output_mode") == "directory"):
        return folders.problem(output, "output folder", create=True)
    return ""


NO_BACKUP = ("Replace original with no backup folder deletes every original once its new file has passed all checks. "
             "A deleted original cannot be brought back by the app.")


def deletes_originals(stored: dict, new: dict) -> bool:
    """True when `new` would start deleting originals where `stored` did not: replace mode with no backup folder."""
    return config.deletes_originals(new) and not config.deletes_originals(stored)


@app.post("/api/settings/acknowledge-no-backup")
def acknowledge_no_backup(request: Request):
    """An Admin has read the standing warning that originals are deleted and dismisses it.

    Kept on the server, so it holds for every browser and across restarts, and only for as long
    as originals are deleted: `Database.update_settings` drops it when a backup folder is set
    or replace mode is left, and a factory reset drops it with the settings. It changes nothing
    about what happens to files, and the confirmation asked when a save turns deletion on stays.
    """
    if not config.deletes_originals(db.settings()):
        raise HTTPException(409, "Originals are not being deleted with the present settings, so there is nothing to acknowledge.")
    note = {"by": request.state.user["username"], "at": time.time()}
    db.set_meta(NO_BACKUP_ACK, note)
    log.log.warning("%s acknowledged that originals are deleted, not kept (Replace original with no backup folder); the warning on the Queue page is dismissed",
                    note["by"])
    return {"no_backup_ack": note}


class FactoryReset(BaseModel):
    confirm: str = ""
    keep_accounts: bool = True
    keep_learned: bool = True


@app.post("/api/factory-reset")
def factory_reset(body: FactoryReset, request: Request):
    """Bring the app back to how it was installed. Admins only; the word RESET must be typed.

    Cleared: settings, watch folders, queue, history, Test bench results, issues, statistics, the
    files already processed, the library scan and the logs. Never touched: media files, backups
    and outputs. Kept unless unticked: the user accounts, and the learned quality settings.
    Refused while a file is in work. Files this app converted are still recognized afterwards
    by the tag inside them (probe.TAG_MARKER), so none is converted a second time.
    """
    if body.confirm != "RESET":
        raise HTTPException(400, "Type RESET to confirm. Nothing was changed.")
    if manager.running_ids():
        raise HTTPException(409, "A file is in work. Let it finish or cancel it first. Nothing was changed.")
    if testbench.state()["running"]:
        raise HTTPException(409, "A library scan is running. Try again when it has finished. Nothing was changed.")
    if storage.restoring():
        raise HTTPException(409, "An original is being put back. Try again when it has finished. Nothing was changed.")
    who = request.state.user["username"]
    compare.player.close()
    counts = db.factory_reset(body.keep_learned)
    if not body.keep_accounts:
        accounts.clear_all()
    log.purge()
    locations.apply(db)
    catalog.forget_cache()
    storage.forget_sizes()
    _apply_log_limits()
    _apply_cpu_limit()
    log.log.warning("Factory reset by %s: settings, watch folders, queue, history, issues, statistics, the files already processed, the library scan "
                    "and the logs were cleared (%d jobs, %d processed files, %d watch folders). User accounts %s. Learned quality settings %s. "
                    "No media file, backup or output was touched.", who, counts["jobs"], counts["ledger"], counts["watch"],
                    "kept" if body.keep_accounts else "removed: the built-in account is back with its default password",
                    "kept" if body.keep_learned else "cleared")
    return {"ok": True, "signed_out": not body.keep_accounts, "cleared": counts}


CLEANS_UP = ("The backup clean-up deletes originals from the backup folder for good once they are older than the days set. "
             "A deleted original cannot be brought back by the app.")


def cleans_sooner(stored: dict, changes: dict) -> bool:
    """True when `changes` would turn the backup clean-up on, or make it delete earlier than it does now."""
    try:
        new, old = float(changes.get("backup_days", stored.get("backup_days", 0)) or 0), float(stored.get("backup_days", 0) or 0)
    except (TypeError, ValueError):
        return False  # not a number: refused when it is saved
    return new > 0 and (old <= 0 or new < old)


@app.put("/api/settings")
def put_settings(changes: dict, request: Request):
    # Not settings: the page sends each once the person has confirmed that originals will be deleted.
    confirmed = isinstance(changes, dict) and changes.pop("confirm_no_backup", False) is True
    confirmed_cleanup = isinstance(changes, dict) and changes.pop("confirm_cleanup", False) is True
    if not auth.may_change_settings(request.state.user, set(changes)):
        raise HTTPException(403, f"Your role ({request.state.user['role']}) cannot change settings.")
    stored = db.settings()
    problem = _folder_problem(stored, changes)
    if problem:
        raise HTTPException(400, f"{problem} Nothing was saved.")
    if not confirmed and deletes_originals(stored, {**stored, **changes}):
        raise HTTPException(409, f"{NO_BACKUP} Nothing was saved: confirm it on the Settings page, or set a backup folder first.")
    if not confirmed_cleanup and cleans_sooner(stored, changes):
        raise HTTPException(409, f"{CLEANS_UP} Nothing was saved: confirm it on the Settings page.")
    try:
        saved = db.update_settings(changes)
    except KeyError as exc:
        raise HTTPException(400, f"unknown setting {exc}")
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, f"invalid value: {exc}")
    log.log.info("Settings changed by %s: %s", request.state.user["username"], ", ".join(f"{k}={json.dumps(saved[k])}" for k in changes if k in saved))
    if {"log_max_mb", "log_max_days"} & set(changes):
        _apply_log_limits()
    if {"cpu_limit_pct", "cpu_scoring_reserve"} & set(changes):
        _apply_cpu_limit()
    return saved


@app.get("/api/logs")
def log_usage():
    """How much log is on disk, how far back it goes, and the limits in force."""
    return log.usage()


@app.post("/api/logs/purge")
def log_purge(request: Request):
    removed = log.purge()
    log.log.info("Log purged by %s: %d file(s), %d bytes removed", request.state.user["username"], removed["files"], removed["bytes"])
    return removed


class SettingsImport(BaseModel):
    data: dict
    apply: bool = False


@app.post("/api/import/settings")
def import_settings(body: SettingsImport, request: Request):
    """Read a settings export. Without `apply` nothing changes: the answer lists what would.

    Only settings and watch folders are read. Accounts are not part of an export and cannot be imported.
    """
    try:
        report = about.settings_import_plan(db, body.data)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    stored = db.settings()
    # Shown in the list of changes before anything is applied, so pressing Apply is the confirmation.
    report["deletes_originals"] = deletes_originals(stored, {**stored, **{c["key"]: c["to"] for c in report["changes"]}})
    report["cleans_backups"] = cleans_sooner(stored, {c["key"]: c["to"] for c in report["changes"]})
    if not body.apply:
        return {**report, "applied": False}
    if report["changes"]:
        db.update_settings({c["key"]: c["to"] for c in report["changes"]})
        _apply_cpu_limit()
    for folder in report["watch_folders"]["add"]:
        db.add_watch(folder["path"], folder["interval_minutes"], folder["options"])
        if not folder["enabled"]:
            added = next(w for w in db.watches() if w["path"] == folder["path"])
            db.update_watch(added["id"], enabled=0)
    for folder in report["watch_folders"]["update"]:
        db.update_watch(folder["id"], interval_minutes=folder["interval_minutes"], enabled=int(folder["enabled"]), options=folder["options"])
    _apply_log_limits()
    log.log.info("Settings imported by %s: %d setting(s) changed (%s), %d watch folder(s) added, %d updated", request.state.user["username"],
                 len(report["changes"]), ", ".join(c["key"] for c in report["changes"]) or "none",
                 len(report["watch_folders"]["add"]), len(report["watch_folders"]["update"]))
    return {**report, "applied": True}


# App backup: the app's own data in one file (vc/appbackup.py). Every route here is an Admin's, reading included:
# a backup holds the accounts and every path. A backup is named by its file name from the list, an export or an
# upload by a token; no route takes a path.
@app.exception_handler(appbackup.Refused)
async def backup_refused(request: Request, exc: appbackup.Refused):
    return _refuse(409, str(exc))


@app.get("/api/backup")
def backup_state():
    """The backups in the app backup folder, the one that is running, how the last one ended and what waits for a restart."""
    settings = db.settings()
    return {**appbackup.state(db, settings), "in_work": len(manager.running_ids())}


@app.post("/api/backup/now")
def backup_now(request: Request):
    """Back up now: the same full backup as the daily one, also while files are converted and while the daily backup is off."""
    settings = db.settings()
    if not appbackup.runner.start(db, settings, "manual", request.state.user["username"]):
        raise HTTPException(409, "A backup is running. Try again when it has finished.")
    return appbackup.state(db, settings)


@app.get("/api/backup/file/{name}")
def backup_download(name: str):
    """Download one backup. The name must be one of the list's; nothing else of the address is read."""
    return FileResponse(appbackup.named(appbackup.folder(db.settings()), name), media_type="application/zip", headers=_download(name))


@app.get("/api/backup/parts")
def backup_parts():
    """What each part holds now and about how large it is, for the Export data window."""
    return appbackup.part_sizes(db)


class BackupParts(BaseModel):
    parts: list[str] = []


@app.post("/api/backup/export")
def backup_export(body: BackupParts, request: Request):
    """Write an export with the chosen parts. The answer names it by a token for the download that follows."""
    made = appbackup.export(body.parts[:20])
    log.log.info("Data exported by %s: %s (%d bytes)", request.state.user["username"], ", ".join(appbackup.TITLES[p] for p in made["parts"]), made["bytes"])
    return made


@app.get("/api/backup/export/{token}")
def backup_export_file(token: str):
    path = appbackup.exported(token)
    if not path:
        raise HTTPException(404, "This export is no longer kept. Export again.")
    return FileResponse(path, media_type="application/zip", headers=_download(f"mediaconverter-data-{about.stamp()}.zip"))


@app.post("/api/backup/upload")
async def backup_upload(request: Request):
    """Take a backup file from the page, to restore from. Written to the temp folder as it arrives, never held in memory.

    The gate has already refused a body without a stated length or one over the limit; the limit
    is held again here against what really arrives. Nothing in the file is used before it is checked.
    """
    token, path = appbackup.upload_place()
    size = 0
    try:
        with open(path, "wb") as fh:
            async for block in request.stream():
                size += len(block)
                if size > appbackup.UPLOAD_BYTES:
                    raise HTTPException(413, "Request refused: the file is larger than the page may send. Put it into the app backup folder and restore it from the list.")
                fh.write(block)
    except BaseException:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    return {"upload": token, "bytes": size}


class BackupSource(BaseModel):
    name: str = ""      # a backup of the list
    upload: str = ""    # or the token of an uploaded file


@app.post("/api/backup/inspect")
def backup_inspect(body: BackupSource):
    """Check a backup and say what it holds beside what is there now. Nothing is changed; the answer's id names it for the restore."""
    source = appbackup.uploaded(body.upload) if body.upload else appbackup.named(appbackup.folder(db.settings()), body.name)
    ready = appbackup.prepare(source)
    found = appbackup.report(db, ready["id"])
    stored = db.settings()
    changes = {c["key"]: c["to"] for c in (found["settings_plan"] or {}).get("changes", [])}
    return {**found, "bytes": os.path.getsize(source), "name": body.name if not body.upload else "",
            # Shown in the window before anything is restored, so pressing Restore is the confirmation.
            "deletes_originals": deletes_originals(stored, {**stored, **changes}), "cleans_backups": cleans_sooner(stored, changes),
            "in_work": len(manager.running_ids())}


class BackupRestore(BaseModel):
    id: str
    everything: bool = False
    parts: list[str] = []


@app.post("/api/backup/restore")
def backup_restore(body: BackupRestore, request: Request):
    """Restore from a checked backup: everything (at the next start of the container) or chosen parts.

    The present state is backed up first. Settings, accounts, statistics and the record of checked
    files are replaced at once; history, queue and issues at the next start.
    """
    who = request.state.user["username"]
    done = appbackup.restore(db, body.id, body.parts[:20], body.everything, who, db.settings())
    if "settings" in done["now"]:
        _apply_log_limits()
        _apply_cpu_limit()
    if done["now"]:
        catalog.forget_cache()
        storage.forget_sizes()
    return done


@app.delete("/api/backup/pending")
def backup_pending_cancel(request: Request):
    """Drop the restore that waits for the next start. What was replaced at once stays replaced."""
    if appbackup.cancel_pending():
        log.log.info("%s cancelled the restore that waited for the next start", request.state.user["username"])
    return appbackup.state(db, db.settings())


@app.get("/api/watch")
def watches():
    return db.watches()


def _interval(minutes) -> int:
    """Minutes between scans of a watch folder: a whole number from 1 minute to 30 days."""
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 43200:
        raise HTTPException(400, "interval_minutes must be a whole number from 1 to 43200")
    return minutes


@app.post("/api/watch")
def add_watch(body: WatchIn):
    path = checked(body.path)
    if not os.path.isdir(path):
        raise HTTPException(400, "not a folder")
    if any(w["path"] == path for w in db.watches()):
        raise HTTPException(409, "folder is already watched")
    return {"id": db.add_watch(path, _interval(body.interval_minutes), job_options(body.options, admin=True))}


@app.put("/api/watch/{watch_id}")
def update_watch(watch_id: int, changes: dict):
    allowed = {k: changes[k] for k in ("interval_minutes", "enabled", "options") if k in changes}
    if "enabled" in allowed:
        allowed["enabled"] = int(bool(allowed["enabled"]))
    if "interval_minutes" in allowed:
        allowed["interval_minutes"] = _interval(allowed["interval_minutes"])
    if "options" in allowed:
        allowed["options"] = job_options(allowed["options"], admin=True)
    if allowed:
        db.update_watch(watch_id, **allowed)
    return {"ok": True}


@app.post("/api/watch/{watch_id}/scan")
def scan_watch(watch_id: int):
    for w in db.watches():
        if w["id"] == watch_id:
            result = scanner.enqueue(db, w["path"], w["options"], min_age=scanner.MIN_AGE_SECONDS)
            db.update_watch(watch_id, last_scan=time.time())
            return result
    raise HTTPException(404, "watch folder not found")


@app.delete("/api/watch/{watch_id}")
def delete_watch(watch_id: int):
    db.delete_watch(watch_id)
    return {"ok": True}


@app.get("/api/about")
def about_info():
    return about.info()


@app.get("/api/about/license", response_class=PlainTextResponse)
def about_license():
    text = about.license_text()
    if not text:
        raise HTTPException(404, "the license file is not part of this installation")
    return text


def _download(name: str) -> dict:
    return {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}


@app.get("/api/export/settings")
def export_settings():
    body = json.dumps(about.settings_export(db), indent=2)
    return Response(body, media_type="application/json", headers=_download(f"mediaconverter-settings-{about.stamp()}.json"))


@app.get("/api/export/logs")
def export_logs(redact: bool = False):
    """The troubleshooting bundle as one zip, whatever its size. redact=true replaces file and folder names with codes and removes track titles.

    The pages use the two routes below, which split a large export into parts.
    """
    made = logexport.build(db, redact, part_bytes=None)
    path, name = logexport.part(made["id"], 1)
    return FileResponse(path, media_type="application/zip", headers=_download(name))


@app.post("/api/export/logs/prepare")
def export_logs_prepare(redact: bool = False):
    """Write the troubleshooting bundle to the temp folder, in parts of about 20 MB. The answer lists the parts to download.

    Admins only, like every route under /api/export/logs. A prepared export can be downloaded for an hour.
    """
    return logexport.build(db, redact, logexport.PART_BYTES)


@app.get("/api/export/logs/{token}/{number}")
def export_logs_part(token: str, number: int):
    """One part of a prepared export. The token and the number are the only things read from the address."""
    found = logexport.part(token, number)
    if not found:
        raise HTTPException(404, "This export is no longer kept. Prepare it again.")
    return FileResponse(found[0], media_type="application/zip", headers=_download(found[1]))


# Read-only monitoring for an outside program (vc/monitor.py). The gate has checked the key; these two read and answer.
def _period(request: Request, logs: bool) -> tuple[float, float]:
    try:
        return monitor.period(request.query_params.multi_items(), time.time(), logs)
    except monitor.Bad as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/monitor")
def monitor_state(request: Request):
    """The queue's state and what happened since a time, as counts, job numbers and the program's own labels."""
    since, now = _period(request, logs=False)
    body = json.dumps(monitor.summary(db, manager, sampler, since, now), separators=(",", ":"))
    return Response(body, media_type="application/json")


@app.get("/api/monitor/logs")
def monitor_logs(request: Request):
    """The redacted log data of a period of at most 48 hours, as one zip. There is no way to ask for it unredacted."""
    since, until = _period(request, logs=True)
    try:
        path, name, _ = monitor.logs(db, since, until, [u["username"] for u in accounts.users()])
    except monitor.TooLarge as exc:
        raise HTTPException(413, str(exc))
    # Opened and removed at once: the data stays readable through the open file and no file is left, whatever becomes of the request.
    fh = open(path, "rb")
    try:
        size = os.fstat(fh.fileno()).st_size
        os.unlink(path)
    except OSError:
        fh.close()
        raise

    def body():
        try:
            while chunk := fh.read(256 * 1024):
                yield chunk
        finally:
            fh.close()
    return StreamingResponse(body(), media_type="application/zip", headers={**_download(name), "Content-Length": str(size)})


@app.post("/api/monitor/pause")
def monitor_pause(request: Request):
    """The one thing the monitoring key may change: pause the queue, with a reason. Files in work go on. It cannot
    resume the queue. The gate has checked the key, the permission and the length."""
    try:
        reason = monitor.reason_text(getattr(request.state, "monitor_body", b""))
    except monitor.Bad as exc:
        raise HTTPException(400, str(exc))
    changed = serious.pause(db, "monitor", "remote", reason)
    if changed:
        log.log.warning("Remote monitoring: the queue was paused from outside with the monitoring key. Reason given: %s. "
                        "Files in work go on; no new file starts until someone resumes the queue.", json.dumps(reason, ensure_ascii=False))
    else:
        log.log.info("Remote monitoring: a pause was asked for from outside while the queue was paused already. Nothing changed.")
    return {"paused": True, "changed": changed}


@app.post("/api/monitor/requeue")
def monitor_requeue(request: Request):
    """The other thing the monitoring key may change, under a permission of its own: put finished files back in line, by
    job number, exactly as the page's Retry does (`run_again`). The gate has checked the key, the permission and the length.
    The answer names each number as queued or refused with a fixed word; it holds no file name and none of the sender's text."""
    try:
        jobs, reason = monitor.requeue_request(getattr(request.state, "monitor_body", b""))
    except monitor.Bad as exc:
        raise HTTPException(400, str(exc))
    room = monitor.requeue_room(db)
    queued, refused = [], []
    for job_id in jobs:
        if len(queued) >= room:
            refused.append({"job": job_id, "why": "daily_limit"})
            continue
        done = run_again(job_id, by_agent=True)
        if isinstance(done, tuple):
            refused.append({"job": job_id, "why": done[1]})
        else:
            queued.append(job_id)
    monitor.note_requeued(db, len(queued))
    said = json.dumps(reason, ensure_ascii=False)
    if queued:
        log.log.warning("Remote monitoring: %d file(s) put back in line from outside with the monitoring key (job%s %s); %d refused. Reason given: %s.",
                        len(queued), "" if len(queued) == 1 else "s", ", ".join(str(n) for n in queued), len(refused), said)
    else:
        log.log.info("Remote monitoring: a requeue of %d job(s) was asked for from outside and none was queued (%s). Reason given: %s.",
                     len(jobs), ", ".join(sorted({r["why"] for r in refused})), said)
    return {"requeued": queued, "refused": refused, "left_today": max(0, room - len(queued))}


@app.get("/api/settings/monitor-key")
def monitor_key_state():
    """What the Settings card shows. Admins only (auth.required_role). Never the key."""
    return monitor.state(db)


@app.post("/api/settings/monitor-key")
def monitor_key_create(request: Request):
    """Make a key, or replace the one in force, and turn the monitoring on. The key is in this answer and is never shown again."""
    replaced = monitor.state(db)["on"]
    made = monitor.create(db, request.state.user["username"])
    log.log.warning("Remote monitoring: key %s by %s. It ends after %d days. The read-only monitoring addresses answer to it.",
                    "replaced" if replaced else "created", request.state.user["username"], monitor.LIFETIME // 86400)
    return made


@app.delete("/api/settings/monitor-key")
def monitor_key_remove(request: Request):
    """Remove the key: the monitoring is off."""
    if monitor.turn_off(db):
        log.log.warning("Remote monitoring: turned off by %s. The key was removed.", request.state.user["username"])
    return monitor.state(db)


class MayPause(BaseModel):
    on: bool


@app.put("/api/settings/monitor-key/pause")
def monitor_key_may_pause(body: MayPause, request: Request):
    """Switch the permission to pause the queue with the monitoring key on or off. Admins only, like the key itself."""
    changed = monitor.set_may_pause(db, body.on)
    if changed is None:
        raise HTTPException(409, "Create a key first: without one there is nothing that could pause the queue from outside.")
    if changed:
        log.log.warning("Remote monitoring: pausing the queue from outside was switched %s by %s. %s", "on" if body.on else "off", request.state.user["username"],
                        "A request with the monitoring key can now pause the queue; it cannot resume it or change anything else."
                        if body.on else "The monitoring key no longer pauses the queue.")
    return monitor.state(db)


@app.put("/api/settings/monitor-key/requeue")
def monitor_key_may_requeue(body: MayPause, request: Request):
    """Switch the permission to put finished files back in line with the monitoring key on or off. Admins only."""
    changed = monitor.set_may_requeue(db, body.on)
    if changed is None:
        raise HTTPException(409, "Create a key first: without one there is nothing that could queue files again from outside.")
    if changed:
        log.log.warning("Remote monitoring: putting finished files back in line from outside was switched %s by %s. %s", "on" if body.on else "off",
                        request.state.user["username"],
                        "A request with the monitoring key can now run finished files again by job number, as Retry does; it cannot add, cancel or delete a file."
                        if body.on else "The monitoring key no longer queues files again.")
    return monitor.state(db)


if os.path.isdir(WEB_DIR):
    def _page(folder: str = "") -> Response:
        """The page, with this version in the address of its script and style sheet.

        A browser or a cache in front of the app may keep those two files for a long time. With the
        version in their address, an upgraded app asks for addresses nothing has stored yet, and the
        page itself is marked to be checked every time, so it never points at the old ones.
        """
        with open(os.path.join(WEB_DIR, folder, "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        for name in ("app.css", "app.js"):
            html = html.replace(f'"{name}"', f'"{name}?v={__version__}"').replace(f'"/{name}"', f'"/{name}?v={__version__}"')
        return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/")
    def index():
        return _page()

    @app.get("/index.html")
    def index_file():
        return _page()

    # The second layout of 0.14.0 ("Classic", under /classic/) is gone. A tab or a bookmark that still points there
    # lands on the page; the place in the page (after "#") is kept by the browser.
    @app.get("/classic")
    @app.get("/classic/")
    @app.get("/classic/index.html")
    def classic_is_gone():
        return RedirectResponse("/")

    app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
