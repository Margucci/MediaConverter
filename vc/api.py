"""HTTP API and static web UI."""
from __future__ import annotations

import json
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import threading

from . import __version__, about, audio, audiocheck, classify, config, dynamic, hardware, learn, log, scanner, telemetry, testbench
from .db import ACTIVE, FINISHED, Database
from .probe import probe
from .worker import Manager

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")

db: Database
manager: Manager
sampler = telemetry.Sampler()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db, manager
    os.makedirs(config.TEMP_DIR, exist_ok=True)
    log.setup()
    db = Database()
    log.log.info("Media Converter %s started. Encoders available: %s", __version__,
                 ", ".join(name for name, e in hardware.detect().items() if e["available"]) or "none")
    manager = Manager(db)
    manager.start()
    sampler.start()
    yield
    sampler.stop()
    manager.stop()
    log.log.info("Media Converter stopped")


app = FastAPI(title="MediaConverter", version=__version__, lifespan=lifespan)


def checked(path: str) -> str:
    """Reject anything outside the configured media roots."""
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


def summary(job: dict) -> dict:
    """Job without the bulky parts of its detail, for list views."""
    d = job["detail"]
    slim = {k: d[k] for k in ("source", "content", "prediction", "result", "live", "audio_offer", "timing", "test", "health") if k in d}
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
    encoders = hardware.detect(force=refresh)
    return {"version": __version__, "encoders": encoders, "search_depths": _depths(encoders), "libvmaf": hardware.has_libvmaf(), "audio_metric": audiocheck.available(),
            "dynamic_tools_missing": dynamic.missing_tools(), "gpu_decode": hardware.gpu_decode(force=refresh),
            "gpus": hardware.gpu_stats(), "media_roots": config.MEDIA_ROOTS, "running": manager.running_ids()}


@app.get("/api/status")
def status():
    """Everything the dashboard polls, in one call."""
    system = sampler.snapshot()
    return {"stats": db.stats(), "ledger": db.ledger_stats(), "gpus": system["gpus"], "system": system, "settings": db.settings(),
            "active": [db.get_job(i) for i in manager.running_ids()], "time": time.time()}


@app.get("/api/system/history")
def system_history(range: str = "2m"):
    """Utilisation over one of the dashboard's ranges, with the moments jobs changed stage."""
    return sampler.history(range)


@app.get("/api/jobs")
def jobs(view: str = "queue", limit: int = 200, offset: int = 0):
    if view == "tests":
        return [summary(j) for j in db.list_jobs(None, min(limit, 1000), offset, kind="test")]
    statuses = {"queue": ["queued", *ACTIVE], "history": list(FINISHED), "all": None}.get(view)
    return [summary(j) for j in db.list_jobs(statuses, min(limit, 1000), offset, kind=("convert", "check") if view == "history" else None,
                                             order=db.settings()["queue_order"])]


@app.get("/api/jobs/{job_id}")
def job(job_id: int):
    found = db.get_job(job_id)
    if not found:
        raise HTTPException(404, "job not found")
    return found


@app.post("/api/jobs")
def add_jobs(body: AddJobs):
    options = {k: v for k, v in body.options.items() if k in config.DEFAULTS}
    totals = {"found": 0, "added": 0}
    for path in body.paths:
        result = scanner.enqueue(db, checked(path), options, force=body.force)
        totals = {k: totals[k] + result[k] for k in totals}
    log.log.info("Queue request: %d of %d files added from %d path(s)", totals["added"], totals["found"], len(body.paths))
    return totals


@app.post("/api/checks")
def add_checks(body: CheckFiles):
    """Queue health checks. They report on a file and, when asked, repair container faults; they never re-encode."""
    options = {"check_depth": "thorough" if body.depth == "thorough" else "quick", "check_repair": bool(body.repair)}
    totals = {"found": 0, "added": 0}
    for path in body.paths:
        result = scanner.enqueue(db, checked(path), options, force=True, kind="check")
        totals = {k: totals[k] + result[k] for k in totals}
    log.log.info("Health check request: %d of %d files added from %d path(s)", totals["added"], totals["found"], len(body.paths))
    return totals


@app.post("/api/jobs/{job_id}/cancel")
def cancel(job_id: int):
    if not manager.cancel(job_id):
        raise HTTPException(409, "job is not queued or running")
    return {"ok": True}


@app.post("/api/jobs/{job_id}/retry")
def retry(job_id: int):
    found = db.get_job(job_id)
    if not found or found["status"] not in FINISHED:
        raise HTTPException(409, "only finished jobs can be retried")
    try:
        st = os.stat(found["path"])
    except OSError:
        raise HTTPException(404, "source file no longer exists")
    db.update_job(job_id, status="queued", progress=0, message="", detail={}, output_size=0, output_path="",
                  source_size=st.st_size, source_mtime=st.st_mtime, started=None, finished=None)
    return {"ok": True}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: int):
    found = db.get_job(job_id)
    if found and found["status"] in ACTIVE:
        raise HTTPException(409, "cancel the job first")
    db.delete_job(job_id)
    return {"ok": True}


@app.post("/api/jobs/clear")
def clear(which: str = "history"):
    statuses = {"history": FINISHED, "queued": ("queued",)}.get(which)
    if not statuses:
        raise HTTPException(400, "which must be history or queued")
    deleted = db.delete_jobs(statuses) + db.delete_jobs(statuses, kind="check")
    if which == "queued":
        deleted += db.delete_jobs(statuses, kind="test")
    return {"deleted": deleted}


class TestSelect(BaseModel):
    paths: list[str] = []      # empty means every media folder
    count: int = 12
    pool: int = 300            # how many random files are read to choose from
    depth: str = "samples"     # samples | full
    options: dict = {}


@app.post("/api/tests/select")
def tests_select(body: TestSelect):
    """Pick a varied set of files and queue them as tests. Originals are never modified."""
    if body.depth not in ("samples", "full"):
        raise HTTPException(400, "depth must be samples or full")
    if testbench.state()["running"]:
        raise HTTPException(409, "a selection is already running")
    paths = [checked(p) for p in body.paths] or [r for r in config.MEDIA_ROOTS if os.path.isdir(r)]
    options = {"search_depth": "thorough", **{k: v for k, v in body.options.items() if k in config.DEFAULTS}}
    threading.Thread(target=testbench.select_and_queue, name="vc-testbench", daemon=True,
                     args=(db, paths, max(1, min(body.count, 200)), max(10, min(body.pool, 5000)), body.depth, options)).start()
    return {"ok": True}


@app.get("/api/tests")
def tests():
    return {"selection": testbench.state(), "jobs": [summary(j) for j in db.list_jobs(None, 1000, 0, kind="test")]}


@app.get("/api/tests/export")
def tests_export():
    """Full detail of every test, for tuning."""
    return {"version": __version__, "settings": db.settings(), "encoders": hardware.detect(),
            "tests": db.list_jobs(None, 1000, 0, kind="test")}


@app.post("/api/tests/clear")
def tests_clear():
    return {"deleted": db.delete_jobs(("queued", *FINISHED), kind="test")}


@app.get("/api/savings")
def savings(days: int = 30):
    return {**db.stats(), **db.savings_report(days)}


@app.get("/api/statistics")
def statistics(days: int = 30):
    return learn.statistics(db, max(1, min(days, 3650)))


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
    """Forget analysis records so files are checked again. outcome: kept, failed, converted, or empty for all."""
    if outcome not in ("", "kept", "failed", "converted"):
        raise HTTPException(400, "unknown outcome")
    return {"deleted": db.ledger_clear(outcome or None)}


@app.post("/api/analyze")
def analyze(body: PathIn):
    """Inspect one file without converting it."""
    info = probe(checked(body.path))
    settings = db.settings()
    audio.measure_missing_bitrates(info)
    plan, note = audio.resolve(info, settings["audio_mode"], float(settings["audio_offer_pct"]))
    return {"info": info.to_dict(), "classification": classify.classify(info),
            "audio_estimate": audio.estimate(info), "audio_plan": plan, "audio_note": note}


@app.get("/api/browse")
def browse(path: str = ""):
    if not path:
        return {"path": "", "parent": None, "entries": [{"name": r, "path": r, "dir": True, "size": 0} for r in config.MEDIA_ROOTS if os.path.isdir(r)]}
    real = checked(path)
    if not os.path.isdir(real):
        raise HTTPException(400, "not a folder")
    entries = []
    with os.scandir(real) as it:
        for e in it:
            if e.name.startswith("."):
                continue
            is_dir = e.is_dir()
            if not is_dir and os.path.splitext(e.name)[1].lower() not in config.VIDEO_EXTENSIONS:
                continue
            entries.append({"name": e.name, "path": e.path, "dir": is_dir, "size": 0 if is_dir else e.stat().st_size})
    entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    parent = os.path.dirname(real) if real not in [os.path.realpath(r) for r in config.MEDIA_ROOTS] else ""
    return {"path": real, "parent": parent, "entries": entries}


@app.get("/api/settings")
def get_settings():
    return db.settings()


@app.put("/api/settings")
def put_settings(changes: dict):
    try:
        saved = db.update_settings(changes)
        log.log.info("Settings changed: %s", ", ".join(f"{k}={json.dumps(saved[k])}" for k in changes))
        return saved
    except KeyError as exc:
        raise HTTPException(400, f"unknown setting {exc}")
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, f"invalid value: {exc}")


@app.get("/api/watch")
def watches():
    return db.watches()


@app.post("/api/watch")
def add_watch(body: WatchIn):
    path = checked(body.path)
    if not os.path.isdir(path):
        raise HTTPException(400, "not a folder")
    if any(w["path"] == path for w in db.watches()):
        raise HTTPException(409, "folder is already watched")
    options = {k: v for k, v in body.options.items() if k in config.DEFAULTS}
    return {"id": db.add_watch(path, body.interval_minutes, options)}


@app.put("/api/watch/{watch_id}")
def update_watch(watch_id: int, changes: dict):
    allowed = {k: changes[k] for k in ("interval_minutes", "enabled", "options") if k in changes}
    if "enabled" in allowed:
        allowed["enabled"] = int(bool(allowed["enabled"]))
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
    """The troubleshooting bundle. redact=true replaces file and folder names with codes and removes track titles."""
    name = f"mediaconverter-logs-{'redacted-' if redact else ''}{about.stamp()}.zip"
    return Response(about.log_export(db, redact), media_type="application/zip", headers=_download(name))


if os.path.isdir(WEB_DIR):
    @app.get("/")
    def index():
        return FileResponse(os.path.join(WEB_DIR, "index.html"))

    app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
