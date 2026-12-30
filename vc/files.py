"""The file list behind the Statistics rings: which files a slice stands for, and what is on record about one file.

One reading of the stored library feeds the rings and this list (`catalog.shared`), so a slice
and the list it opens always show the same count. Nothing here opens a video file.

A file is named by a key, never by a path from a request: the key is a hash of the path and is
looked up in the snapshot, so no text from a request reaches the disk or a query as a path, and
no file name lands in an address.
"""
from __future__ import annotations

import hashlib
import os

from . import catalog, learn

RINGS = tuple(catalog.KINDS)                        # codec, container, resolution, range, audio
STATES = catalog.STATES                             # new, kept, converted, waiting, failed, damaged, unreadable
SORTS = ("name", "directory", "status", "codec", "resolution", "range", "audio", "size")
PAGE, LARGEST_PAGE, LONGEST_SEARCH = 100, 200, 200
KEPT_STATUS = {"kept": "skipped", "failed": "failed"}   # record outcome -> job status, for learn.categorize
VERDICTS = ("healthy", "repaired", "repairable", "damaged", "unreadable")


def key_of(path: str) -> str:
    return hashlib.blake2b(path.encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()


def _build(data: dict) -> dict:
    files, order = [], {ring: {} for ring in RINGS}
    ledger, waiting, verdicts = data["ledger"], data["waiting"], data["verdicts"]
    for r in data["rows"]:
        path, traits = r["path"], r["traits"]
        entry = ledger.get(path)
        state = catalog.state_of(r, entry, waiting, verdicts.get(path))   # the same rule as the Status ring
        directory, name = os.path.split(path)
        f = {"key": key_of(path), "path": path, "name": name, "directory": directory, "size": r["size"], "status": state,
             # A waiting file shows no reason: the one on record belongs to an earlier run.
             # The reason of the file's record in a few words; a waiting file shows no old reason.
             "reason": learn.categorize(KEPT_STATUS[entry["outcome"]], entry["reason"]) if state != "waiting" and entry and entry["outcome"] in KEPT_STATUS else "",
             "kept_ok": False, "checked": entry["checked"] if entry else 0, "health": verdicts.get(path, ("",))[0], "read": bool(traits),
             "find": path.casefold()}
        f["kept_ok"] = state == "kept" and learn.kept_as_intended(f["reason"])   # kept for a good reason: shown in green
        for ring, trait in catalog.KINDS.items():
            value = traits.get(trait, "unknown") if traits else ""
            f[ring] = catalog._range(value) if ring == "range" else value
            if traits:
                order[ring][f[ring]] = order[ring].get(f[ring], 0) + 1
        files.append(f)
    named = {}
    for ring, total in order.items():   # the same rule as catalog.library: whole library, four names, a single fifth keeps its name
        names = ([n for n in catalog.RESOLUTIONS if n in total] + sorted(n for n in total if n not in catalog.RESOLUTIONS)) if ring == "resolution" \
            else sorted(total, key=lambda n: (-total[n], n))
        named[ring] = names if len(names) <= catalog.SLOTS + 1 else names[:catalog.SLOTS]
    return {"files": files, "by_key": {f["key"]: f for f in files}, "named": named,
            "names": {ring: sorted(total, key=lambda n: (-total[n], n)) for ring, total in order.items()}}


def snapshot(db) -> dict:
    """One small record per library file, from the same reading of the library as the rings. Kept for the same minute."""
    return catalog.shared(db, "files", _build)


def clean(want: dict) -> dict:
    """The filters of a request, reduced to what the list understands. Unknown names and empty values are dropped."""
    kept = {}
    for name in ("folder", "q", "status", "reason", "health", *RINGS):
        value = want.get(name)
        if isinstance(value, str) and value.strip():
            kept[name] = value.strip()[:1024]
    if "q" in kept:
        kept["q"] = kept["q"][:LONGEST_SEARCH]
    if kept.get("status") not in (None, *STATES):
        del kept["status"]
    if kept.get("health") not in (None, *VERDICTS):
        del kept["health"]
    try:
        if float(want.get("since") or 0) > 0:
            kept["since"] = float(want["since"])
    except (TypeError, ValueError):
        pass
    if str(want.get("unread") or "").lower() in ("1", "true", "yes"):
        kept["unread"] = True
    return kept


def _matches(snap: dict, want: dict):
    tests = []
    if want.get("folder"):
        tests.append(lambda f, v=want["folder"]: catalog.under(f["path"], v))
    for word in want.get("q", "").casefold().split():      # every word must appear somewhere in the directory or the name
        tests.append(lambda f, v=word: v in f["find"])
    for field in ("status", "reason", "health"):
        if want.get(field):
            tests.append(lambda f, k=field, v=want[field]: f[k] == v)
    if want.get("since"):
        tests.append(lambda f, v=want["since"]: f["checked"] >= v)
    if want.get("unread"):
        tests.append(lambda f: not f["read"])
    for ring in RINGS:
        value = want.get(ring)
        if value == "Other":                               # what the ring calls Other: every name it does not show
            tests.append(lambda f, k=ring, n=frozenset(snap["named"][ring]): f["read"] and f[k] not in n)
        elif value:
            tests.append(lambda f, k=ring, v=value: f[k] == v)
    return lambda f: all(t(f) for t in tests)


def listing(snap: dict, want: dict, sort: str = "name", down: bool = False, page: int = 1, size: int = PAGE) -> dict:
    """One page of the files that fit every filter in `want`, with the count and size of all of them."""
    sort = sort if sort in SORTS else "name"
    size = max(1, min(int(size), LARGEST_PAGE))
    fits = _matches(snap, want)
    found = [f for f in snap["files"] if fits(f)]
    rank = {n: i for i, n in enumerate(catalog.RESOLUTIONS)}
    main = {"size": lambda f: f["size"], "resolution": lambda f: rank.get(f["resolution"], 9), "status": lambda f: (STATES.index(f["status"]), f["reason"])}
    found.sort(key=lambda f: (f["name"].casefold(), f["path"]))                # ties always fall back to the name, up
    if sort != "name" or down:
        found.sort(key=main.get(sort, lambda f: f[sort].casefold()), reverse=down)
    pages = max(1, -(-len(found) // size))
    page = max(1, min(int(page), pages))
    show = ("key", "name", "directory", "size", "status", "reason", "kept_ok", "health", "read", *RINGS)
    return {"files": [{k: f[k] for k in show} for f in found[(page - 1) * size:page * size]],
            "count": len(found), "bytes": sum(f["size"] for f in found), "page": page, "pages": pages, "size": size,
            "library": len(snap["files"])}


def choices(snap: dict) -> dict:
    """What the filter menus offer: the names of the whole library, most files first."""
    reasons: dict[str, int] = {}
    for f in snap["files"]:
        if f["reason"]:
            reasons[f["reason"]] = reasons.get(f["reason"], 0) + 1
    return {**{ring: [*snap["names"][ring], *(["Other"] if len(snap["names"][ring]) > len(snap["named"][ring]) else [])] for ring in RINGS},
            "reason": sorted(reasons, key=lambda n: (-reasons[n], n)),
            "health": [v for v in VERDICTS if any(f["health"] == v for f in snap["files"])]}


def reasons(snap: dict, folder: str = "", since: float = 0.0) -> list[dict]:
    """Why files were kept or failed, for the Statistics panel of that name: most files first, each with its files' size.

    Counted from the files themselves, through the same filters the list applies when a bar is opened
    (status, reason, folder, decided since the counters were reset). A bar and its list therefore show one
    number: a file counts once, under the reason of its latest record in today's words, and a file that
    waits for another try, was deleted or was replaced is in neither. Counting finished jobs instead (as up
    to 0.15.0) counted a retried file under a reason its list no longer showed.
    """
    found: dict[tuple[str, str], list[int]] = {}   # (state, reason) -> [files, their size together]
    for state in ("kept", "failed"):
        want = clean({"status": state, "folder": folder, "since": since})
        fits = _matches(snap, want)
        for f in snap["files"]:
            if f["reason"] and fits(f):
                sums = found.setdefault((state, f["reason"]), [0, 0])
                sums[0] += 1
                sums[1] += f["size"]
    # `bytes` is the size of those files as the library scan read it, for the page's switch between files and size.
    # `good`: a kept reason that is the right result (learn.KEPT_AS_INTENDED), for the page's colours.
    return [{"status": KEPT_STATUS[state], "category": category, "files": n, "bytes": size, "good": state == "kept" and learn.kept_as_intended(category)}
            for (state, category), (n, size) in sorted(found.items(), key=lambda kv: (-kv[1][0], kv[0]))]


def information(db, path: str) -> dict:
    """Everything on record about one file: the scan, the record of analyzed files, what the app did with it, its issues.

    `path` comes from the snapshot, never from the request. Conversions and health checks only:
    Test bench runs are left out here, by the owner's choice.
    """
    one = lambda sql: [dict(r) for r in db._exec(sql, (path,)).fetchall()]  # noqa: E731
    found = db.catalog([path])
    # A conversion is stored under its source; when the output has another name the file is found by that.
    jobs = [db._job(r) for r in db._exec("SELECT * FROM jobs WHERE (path=? OR output_path=?) AND kind IN ('convert','check') "
                                         "ORDER BY COALESCE(finished, created) DESC, id DESC", (path, path)).fetchall()]
    sources = sorted({path, *(j["path"] for j in jobs)})
    marks = ",".join("?" * len(sources))
    results = [dict(r) for r in db._exec(f"SELECT * FROM outcomes WHERE path IN ({marks}) AND kind IN ('convert','check') ORDER BY finished DESC",
                                         tuple(sources)).fetchall()]
    # A result whose job is still in History is shown once, as the job.
    kept = [r for r in results if not any(j["kind"] == r["kind"] and j["finished"] and abs(j["finished"] - r["finished"]) < 2 for j in jobs)]
    issues = [dict(r) for r in db._exec(f"SELECT id,kind,message,job,version,created,dismissed,resolved FROM issues WHERE path IN ({marks}) "
                                        "ORDER BY (dismissed IS NOT NULL OR resolved IS NOT NULL), created DESC", tuple(sources)).fetchall()]
    return {"catalog": found[0] if found else None, "ledger": (one("SELECT outcome, reason, version, checked FROM ledger WHERE path=?") or [None])[0],
            "jobs": jobs, "results": kept, "issues": issues}
