"""What the About page shows, and the two exports it offers."""
from __future__ import annotations

import io
import json
import os
import platform
import re
import time
import zipfile
from importlib import metadata

from . import __version__, audiocheck, config, cpu, hardware, log, telemetry
from .tools import FFMPEG, FFMPEG_VMAF, installed, run

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPOSITORY = "https://github.com/Margucci/MediaConverter"
LICENSE_NAME = "GNU General Public License v3.0"
LICENSE_NOTICE = ("This program is free software: you can redistribute it and/or modify it under the terms of the GNU General "
                  "Public License version 3. It is distributed without any warranty; see the license for details.")
EXPORT_JOBS = 500  # most recent jobs written to the log export

_cache: dict = {}


def _read(name: str) -> str:
    try:
        with open(os.path.join(ROOT, name), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def changelog() -> str:
    return _read("CHANGELOG.md")


def license_text() -> str:
    return _read("LICENSE")


def _ffmpeg(binary: str) -> dict:
    """Version and license of an ffmpeg build, as the binary itself reports them."""
    if binary not in _cache:
        version = terms = ""
        try:
            version = run([binary, "-hide_banner", "-version"], timeout=20).stdout.splitlines()[0]
            text = " ".join(run([binary, "-hide_banner", "-L"], timeout=20).stdout.split())
            kind = "LGPL" if "Lesser General Public" in text else "GPL" if "General Public" in text else ""
            number = "3" if "version 3 of the License" in text else "2.1" if "version 2.1 of the License" in text else "2" if "version 2 of the License" in text else ""
            terms = f"{kind}-{number}.0-or-later".replace("2.1.0", "2.1") if kind and number else kind
        except Exception:
            pass
        _cache[binary] = {"version": version.replace("ffmpeg version ", "").split(" Copyright")[0], "license": terms}
    return _cache[binary]


def _tool(binary: str) -> str:
    """Version a command-line tool reports, or a note that it is absent."""
    if binary not in _cache:
        version = "not installed"
        if installed(binary):
            try:
                found = re.search(r"v?(\d+(?:\.\d+)+)", run([binary, "--version"], timeout=20).stdout)
                version = found.group(1) if found else "installed"
            except Exception:
                version = "installed"
        _cache[binary] = version
    return _cache[binary]


def _package(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return ""


def components() -> list[dict]:
    """Third-party software the app runs on. Versions are read from what is installed."""
    encode, measure = _ffmpeg(FFMPEG), _ffmpeg(FFMPEG_VMAF)
    rows = [{"name": "FFmpeg (encoding and probing)", "version": encode["version"], "license": encode["license"]}]
    if FFMPEG_VMAF != FFMPEG:
        rows.append({"name": "FFmpeg (quality measurement)", "version": measure["version"], "license": measure["license"]})
    rows += [
        {"name": "libvmaf (inside FFmpeg)", "version": "available" if hardware.has_libvmaf() else "not available", "license": "BSD-2-Clause-Patent"},
        {"name": "Zimtohrli", "version": _package("zimtohrli") if audiocheck.available() else "not installed", "license": "Apache-2.0"},
        {"name": "Python", "version": platform.python_version(), "license": "PSF-2.0"},
        {"name": "FastAPI", "version": _package("fastapi"), "license": "MIT"},
        {"name": "Uvicorn", "version": _package("uvicorn"), "license": "BSD-3-Clause"},
        {"name": "NumPy", "version": _package("numpy"), "license": "BSD-3-Clause"},
        {"name": "IBM Plex fonts", "version": "", "license": "OFL-1.1"},
    ]
    return rows


def info() -> dict:
    return {"name": "Media Converter", "version": __version__, "repository": REPOSITORY, "issues": REPOSITORY + "/issues",
            "license": {"name": LICENSE_NAME, "spdx": "GPL-3.0", "notice": LICENSE_NOTICE, "text_available": bool(license_text())},
            "components": components(), "changelog": changelog(), "log_files": len(log.files())}


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def settings_export(db) -> dict:
    """Everything a user configured: settings and watch folders."""
    return {"app": "MediaConverter", "version": __version__, "exported": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "settings": db.settings(), "watch_folders": db.watches()}


def settings_import_plan(db, data: dict) -> dict:
    """What importing a settings export would change. Nothing is changed here.

    changes: settings whose value differs and is valid. unchanged: how many already match.
    unknown: names this version does not have. invalid: values this version does not accept.
    watch_folders: folders to add, existing ones whose interval, state or options differ,
    and ones that cannot be watched here (outside the media folders, or missing).
    """
    report = {"source_version": str(data.get("version", ""))[:40] if isinstance(data, dict) else "",
              "changes": [], "unchanged": 0, "unknown": [], "invalid": [],
              "watch_folders": {"add": [], "update": [], "same": 0, "invalid": []}}
    if not isinstance(data, dict) or not isinstance(data.get("settings"), dict):
        raise ValueError("this is not a settings export: it has no settings")
    current = db.settings()
    for key, value in list(data["settings"].items())[:500]:
        key = str(key)[:80]
        if key in config.RETIRED or key in config.JOB_ONLY:
            report.setdefault("retired", []).append(key)   # removed since the export was made: nothing to import
            continue
        if key not in config.DEFAULTS:
            report["unknown"].append(key)
            continue
        try:
            cleaned = config.clean_setting(key, value)
        except ValueError as exc:
            report["invalid"].append({"key": key, "value": str(value)[:200], "reason": str(exc)})
            continue
        if cleaned == current[key]:
            report["unchanged"] += 1
        else:
            report["changes"].append({"key": key, "from": current[key], "to": cleaned})
    folders = data.get("watch_folders")
    existing = {w["path"]: w for w in db.watches()}
    for folder in (folders if isinstance(folders, list) else [])[:500]:
        path = folder.get("path") if isinstance(folder, dict) else None
        if not isinstance(path, str) or not path or "\x00" in path or len(path) > 4096:
            report["watch_folders"]["invalid"].append({"path": str(path)[:300], "reason": "no usable folder path"})
            continue
        real = os.path.realpath(path)
        try:
            interval = max(1, min(int(folder.get("interval_minutes", 60)), 43200))
        except (TypeError, ValueError):
            interval = 60
        options = folder.get("options") if isinstance(folder.get("options"), dict) else {}
        try:
            options = config.job_options(options, admin=True)
        except ValueError as exc:
            report["watch_folders"]["invalid"].append({"path": path[:300], "reason": str(exc)})
            continue
        wanted = {"path": real, "interval_minutes": interval, "enabled": bool(folder.get("enabled", True)), "options": options}
        if not config.in_media_roots(real):
            report["watch_folders"]["invalid"].append({"path": path[:300], "reason": "outside the media folders of this installation"})
        elif not os.path.isdir(real):
            report["watch_folders"]["invalid"].append({"path": path[:300], "reason": "folder not found"})
        elif real in existing:
            have = existing[real]
            if (have["interval_minutes"], bool(have["enabled"]), have["options"]) == (interval, wanted["enabled"], options):
                report["watch_folders"]["same"] += 1
            else:
                report["watch_folders"]["update"].append({**wanted, "id": have["id"]})
        elif not any(real == w["path"] for w in report["watch_folders"]["add"]):
            report["watch_folders"]["add"].append(wanted)
    return report


EXPORT_LOG_BYTES = 25 * 1024 * 1024  # newest log files up to this much go into an export

REDACTED_NOTE = """This export is redacted.

File and folder names are replaced with codes in square brackets, for example
/[1a2b3c4d]/[5e6f7a8b]/[9c0d1e2f].mkv. The same name always gets the same code, in this
export and in later ones from the same installation, so a file can be followed across
log lines. Recognized file extensions are kept. Track titles are removed.

Not redacted: codecs, resolutions, bitrates, durations, encoder settings, quality
scores, hardware names, and program paths inside the application.

Read the files before sharing them. Redaction covers the paths this application handles;
it cannot recognize a name that appears somewhere it has never seen it.
"""


def _user_roots(db) -> list[str]:
    settings = db.settings()
    roots = [*config.MEDIA_ROOTS, settings["output_dir"], settings["backup_dir"], *(w["path"] for w in db.watches())]
    return sorted({r for r in roots if r}, key=len, reverse=True)


def log_export(db, redact: bool = False) -> bytes:
    """One zip for troubleshooting: the application log, recent jobs in full, system facts and the settings."""
    system = {"version": __version__, "exported": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "platform": platform.platform(),
              "redacted": redact, "components": components(), "encoders": hardware.detect(), "gpus": hardware.gpu_stats(),
              "cpu": telemetry.cpu_facts(), "cpu_limit": cpu.limits(db.settings()).public(),
              "half_steps": hardware.half_step_report(),   # per encoder: whether half a quality step acts, and the sizes that showed it
              "media_roots": config.MEDIA_ROOTS, "stats": db.stats(), "ledger": db.ledger_stats()}
    settings, jobs = settings_export(db), db.list_jobs(None, EXPORT_JOBS, 0)
    logs, taken, left_out = [], 0, 0
    for path in log.files():  # newest first
        try:
            size = os.path.getsize(path)
            if logs and taken + size > EXPORT_LOG_BYTES:
                left_out += 1
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                logs.append((os.path.basename(path), f.read()))
            taken += size
        except OSError:
            continue
    system["log_files_left_out"] = left_out  # older files beyond the export's size limit
    if redact:
        from .redact import Redactor
        r = Redactor(_user_roots(db))
        job_paths = {j["id"]: [j["path"], j["output_path"], j["root"]] for j in jobs}
        # Oldest file first, as one text, so a job that started in one file is still known in the next.
        mark = "\n\x00next file\x00\n"
        joined = r.log(mark.join(text for _, text in reversed(logs)), job_paths).split(mark)
        logs = [(name, text) for (name, _), text in zip(logs, reversed(joined))]
        system["media_roots"] = [r.path(p) for p in config.MEDIA_ROOTS]
        system, settings, jobs = r.data(system), r.data(settings), [r.job(j) for j in jobs]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        if redact:
            z.writestr("README.txt", REDACTED_NOTE)
        for name, text in logs:
            z.writestr("logs/" + name, text)
        z.writestr("system.json", json.dumps(system, indent=2))
        z.writestr("settings.json", json.dumps(settings, indent=2))
        z.writestr("jobs.json", json.dumps(jobs, indent=2))
    return buffer.getvalue()
