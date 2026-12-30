"""Update notice and "Prepare for update". Nothing here installs anything.

The notice: a few times a day the app reads two public files of its own repository, VERSION and
CHANGELOG.md on the main branch, and when the version there is newer than the one running, the pages say so
to Admins with what changed. A version is announced only once its image can be downloaded: the main branch
names a version from the moment it is merged, and the image follows about half an hour later, after the
checks. The release job marks a published version with a tag (.github/workflows/build.yml), so the app
reads VERSION at that tag too, from the same address, and stays silent while there is none. Until then the
check is repeated every few minutes. The requests carry nothing about this installation (no identifier, no
settings, no file names; a generic client name). It runs on a thread of its own with a short time limit,
so an address that cannot be reached never slows a start or the queue; a failed check is tried again at the
next interval and is no error. The setting `update_check` turns it off.

Prepare for update: a state beside the queue's own pause. While it is on, no new file starts (not even one
that Start was pressed on), the files in work finish with their checks, and the pages then say it is safe
to update. It is stored, so the pages show it after a reload; the next start of the app ends it, and the
queue goes on unless the owner had paused it himself. It can be cancelled at any time.
"""
from __future__ import annotations

import re
import threading
import time
import urllib.error
import urllib.request

from . import __version__
from .log import log

SOURCE = "https://raw.githubusercontent.com/Margucci/MediaConverter/main/"
# The same file at a version's tag. The tag is made by the release job after the image is published.
PUBLISHED = "https://raw.githubusercontent.com/Margucci/MediaConverter/refs/tags/v{version}/VERSION"
EVERY = 6 * 3600          # seconds between checks
WHILE_BUILDING = 600      # seconds between checks while a newer version is merged and its image is not published yet
FIRST_AFTER = 120         # seconds after the start before the first check, so a start is never held up
TIMEOUT = 10
MAX_BYTES = 2_000_000
CHECKED, PREPARING = "update_check_result", "update_preparing"
IMAGE = "ghcr.io/margucci/mediaconverter:latest"
_started = time.time()
_busy = threading.Lock()


def numbers(version: str) -> tuple[int, ...]:
    """"0.14.0" as (0, 14, 0), for comparing. Anything after the numbers ("-rc1") is left out; no numbers give ()."""
    found = re.match(r"\s*v?(\d+(?:\.\d+)*)", str(version or ""))
    return tuple(int(part) for part in found.group(1).split(".")) if found else ()


def newer(candidate: str, than: str = __version__) -> bool:
    a, b = numbers(candidate), numbers(than)
    return bool(a) and bool(b) and a > b


def read(address: str) -> str:
    """One public file, as text. Every outbound request of the app is made here."""
    request = urllib.request.Request(address, headers={"User-Agent": "MediaConverter update check"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
        return answer.read(MAX_BYTES).decode("utf-8", "replace")


def fetch(name: str) -> str:
    """One public file of the repository's main branch, as text."""
    return read(SOURCE + name)


def published(version: str) -> bool:
    """Whether this version's image can be downloaded: its tag exists. Any other answer than "no such tag" raises."""
    plain = ".".join(str(n) for n in numbers(version))   # only the numbers go into the address
    try:
        return numbers(read(PUBLISHED.format(version=plain))[:40]) == numbers(version)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise


def entries(changelog: str, after: str = __version__) -> list[dict]:
    """The changelog's versions newer than `after`, newest first, each with its date and highlights as plain lines."""
    found = []
    for block in re.split(r"(?m)^## \[", changelog)[1:]:
        head, _, body = block.partition("\n")
        version, _, rest = head.partition("]")
        if not newer(version, after):
            continue
        section = re.search(r"(?ms)^### Highlights\s*\n(.*?)(?=^### |\Z)", body)
        points = [" ".join(p.split()) for p in re.split(r"(?m)^- ", section.group(1))[1:]] if section else []
        found.append({"version": version.strip(), "date": rest.strip(" -"), "highlights": [p.replace("**", "") for p in points][:8]})
    return sorted(found, key=lambda e: numbers(e["version"]), reverse=True)[:10]


def check(db) -> dict:
    """Read the published version now and store what was found. Never raises.

    "latest" is the newest version whose image can be downloaded. "building" names a newer version that is
    merged and not published yet: it is not announced, and a version announced before it stays announced.
    """
    result = {"at": time.time(), "running": __version__, "latest": "", "building": "", "entries": [], "error": ""}
    try:
        latest = fetch("VERSION").strip()[:40]
        if not numbers(latest):
            raise ValueError("the published version could not be read")
        if not newer(latest) or published(latest):
            result["latest"] = latest
            if newer(latest):
                result["entries"] = entries(fetch("CHANGELOG.md"))
                log.info("Update check: version %s is available (running %s)", latest, __version__)
        else:
            result["building"] = latest
            before = db.meta(CHECKED) or {}
            if before.get("running") == __version__ and newer(before.get("latest", "")):
                result["latest"], result["entries"] = before["latest"], before.get("entries", [])
            else:
                result["latest"] = __version__
            log.info("Update check: version %s is merged and its image is not published yet, so it is not announced (running %s)",
                     latest, __version__)
    except Exception as exc:   # no network, a proxy, a changed address: tried again later, never a fault of the app
        result["error"] = f"{type(exc).__name__}: {exc}"[:200]
        log.info("Update check: the published version could not be read (%s)", result["error"])
    db.set_meta(CHECKED, result)
    return result


def due(db, settings: dict) -> bool:
    if not settings.get("update_check") or time.time() - _started < FIRST_AFTER:
        return False
    last = db.meta(CHECKED) or {}
    every = WHILE_BUILDING if last.get("building") else EVERY   # the image follows the merge within the hour
    return time.time() - float(last.get("at") or 0) > every or last.get("running") != __version__


def check_soon(db) -> None:
    """Start a check on its own thread unless one is running."""
    if not _busy.acquire(blocking=False):
        return

    def work():
        try:
            check(db)
        finally:
            _busy.release()
    threading.Thread(target=work, name="vc-update-check", daemon=True).start()


def notice(db, settings: dict) -> dict | None:
    """What the pages show: the newer version and what changed, or None when there is none or the check is off."""
    last = db.meta(CHECKED) or {}
    if not settings.get("update_check") or not newer(last.get("latest", "")):
        return None
    return {"latest": last["latest"], "running": __version__, "checked": last.get("at"), "entries": last.get("entries", []), "image": IMAGE}


def building(db, settings: dict) -> str:
    """A newer version that is merged and whose image is not published yet, as the last check found it; "" when none."""
    last = db.meta(CHECKED) or {}
    found = last.get("building") or ""
    return found if settings.get("update_check") and last.get("running") == __version__ and newer(found) else ""


# prepare for update -------------------------------------------------------------------
def preparing(db) -> dict | None:
    return db.meta(PREPARING) or None


def prepare(db, by: str) -> dict:
    state = {"by": by, "at": time.time()}
    db.set_meta(PREPARING, state)
    log.warning("Prepare for update turned on by %s: no new file starts, the files in work finish", by)
    return state


def cancel(db, by: str) -> None:
    if preparing(db):
        db.set_meta(PREPARING, None)
        log.warning("Prepare for update cancelled by %s: the queue goes on as it was", by)


def ended_by_start(db) -> bool:
    """Called once when the app starts: a restart is what the preparation was for, so it ends here."""
    if not preparing(db):
        return False
    db.set_meta(PREPARING, None)
    paused = db.settings().get("paused")
    log.warning("Startup: the app was restarted after Prepare for update. %s", "The queue was paused before and stays paused."
                if paused else "The queue goes on by itself.")
    return True
