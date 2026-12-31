"""The Issues list: results that point at something the program should handle better.

A file lands here when its job met a problem that a change to the program could remove, for
example an encoder that stopped answering to the quality level, or a header that disagrees
with what the file decodes to. A damaged file, or a file that simply could not be made
smaller, does not belong here: nothing in the program is wrong in those cases.

Every entry is an error or a warning (SEVERITIES), by what became of its job, as History shows it:
an error when the job failed, a warning when the job went on and finished. A warning of a job that
fails later becomes an error (Database.issues_of_failed_job). The page lists the two apart and the
tab counts them apart.

A warning the app has already dealt with (it used the decoded frame count instead of the header's,
or a stalled step ran through on its second try) stays on the job when that job finishes; see HANDLED.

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
    "gpu_memory": "Out of video memory",
    "tool_error": "A tool failed",
    "stall": "A step stalled",
    "sampling_fallback": "Sampling method fell back",
    "verification": "Verification failed",
    "full_file_miss": "Whole-file quality miss",
    "track_converted": "Track converted to fit Matroska",
    "track_dropped": "Track left out",
    "name_conflict": "Output name taken",
}
# Warnings the app deals with itself. They stay on the job (queue row and Details). They are put
# on the Issues list only when that job does not finish, so the count means "the program has to change".
HANDLED = ("frame_mismatch", "bitrate_mismatch", "stall")
# The owner's own choice in Settings, shown on the job and never listed.
JOB_ONLY = ("track_converted", "track_dropped")
ADVICE = "This needs a change to the program. Export this list from the Issues page and take it back to Claude."


SEVERITIES = {"error": "Errors", "warning": "Warnings"}   # in the order the page shows them


def record(db, job: dict, kind: str, message: str, data: dict | None = None, severity: str = "error") -> None:
    """Add or refresh an entry. Never raises: the list must not change a job's result.

    `severity` says what became of the job: "error" when it failed, "warning" when it went on and
    finished. It is what History shows in red and in yellow, and the page lists the two apart.
    """
    if kind not in KINDS:
        raise KeyError(kind)
    if severity not in SEVERITIES:
        raise KeyError(severity)
    try:
        db.add_issue(job["path"], kind, message, {**(data or {}), "job_kind": job.get("kind", "convert")}, job.get("id"), __version__, severity)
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
                 "severity": "warning" if row.get("severity") == "warning" else "error",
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
