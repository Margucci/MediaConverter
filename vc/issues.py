"""The Issues list: results that point at something the program should handle better.

A file lands here when its job met a problem that a change to the program could remove, for
example an encoder that stopped answering to the quality level, or a header that disagrees
with what the file decodes to. A damaged file, or a file that simply could not be made
smaller, does not belong here: nothing in the program is wrong in those cases.

One entry per file and kind. An entry leaves the list when someone dismisses it or when a
later run of the same file finishes without it. Every kind is named below, in one place,
with the plain wording the page shows.
"""
from __future__ import annotations

from . import __version__, config, redact

KINDS: dict[str, str] = {
    "ceiling": "Bitrate ceiling",
    "bitrate_mismatch": "Bitrate mismatch",
    "frame_mismatch": "Frame count or rate mismatch",
    "encoder_error": "Encoder error",
    "tool_error": "A tool failed",
    "stall": "A step stalled",
    "sampling_fallback": "Sampling method fell back",
    "verification": "Verification failed",
    "full_file_miss": "Whole-file quality miss",
}
ADVICE = "This needs a change to the program. Export this list from the Issues page and take it back to Claude."


def record(db, job: dict, kind: str, message: str, data: dict | None = None) -> None:
    """Add or refresh an entry. Never raises: the list must not change a job's result."""
    if kind not in KINDS:
        raise KeyError(kind)
    try:
        db.add_issue(job["path"], kind, message, {**(data or {}), "job_kind": job.get("kind", "convert")}, job.get("id"), __version__)
    except Exception:
        from .log import log
        log.exception("Job %s: the issue could not be recorded", job.get("id"))


def user_roots(db) -> list[str]:
    settings = db.settings()
    roots = [*config.MEDIA_ROOTS, settings.get("output_dir", ""), settings.get("backup_dir", ""), *(w["path"] for w in db.watches())]
    return sorted({r for r in roots if r}, key=len, reverse=True)


def listing(db, redacted: bool = False) -> list[dict]:
    """Open entries, newest first. With `redacted`, paths become stable stand-ins and messages lose file names."""
    rows = []
    hide = redact.Redactor(user_roots(db)) if redacted else None
    for row in db.issues():
        path = row["path"]
        entry = {"id": row["id"], "kind": row["kind"], "label": KINDS.get(row["kind"], row["kind"]), "message": row["message"],
                 "data": row["data"], "job": row["job"], "version": row["version"], "created": row["created"], "path": path}
        if hide:
            scope = hide.scope([path])
            entry["path"] = hide.path(path)
            entry["message"] = scope(entry["message"])
            entry["data"] = hide.data(entry["data"], scope)
        rows.append(entry)
    return rows


def export(db) -> dict:
    """What the export button downloads: the open entries without file names, ready to hand over."""
    return {"app": "Media Converter", "version": __version__, "redacted": True, "advice": ADVICE,
            "kinds": KINDS, "issues": listing(db, redacted=True)}
