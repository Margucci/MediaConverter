"""Test profiles: a pasted description of a test run on the Test bench.

A profile names a goal, the media to test and the settings to test it with, as JSON
(docs/test-profiles.md describes the format). It is written outside the app, for example by
whoever analyzes the Test bench results, and pasted into the Test bench page by an admin.
Importing one shows a preview first; nothing is queued until the admin confirms.

What a profile can do is kept narrow on purpose, because it is text from outside:
  - It queues tests, which never change or replace a file of the library. With "keep", the
    verified outputs of full tests are put in a folder of their own inside the output folder
    (an import list: files to look at by hand); without it they are discarded.
  - It may set only the settings in ALLOWED, each checked like a setting typed into Settings, and
    they apply to its own tests only. The saved settings are never changed.
  - It names files only inside the media folders. It carries no commands and no ffmpeg arguments.
  - It may lower the CPU limit for its tests but never raise it above the saved one.
Settings that belong to the whole app (APP_WIDE) cannot apply to one run while other files run
beside it; a profile may state them, and the preview then lists them to be set by hand.
"""
from __future__ import annotations

import json
import os
import re
import shutil

from . import config, cpu, testbench
from .probe import MediaInfo, probe

FORMAT = 1
MAX_TEXT = 200_000      # characters of pasted text
MAX_FILES = 200
MAX_RUNS = 8
MAX_TESTS = 500         # files x runs

# Settings a profile may set for its own tests.
ALLOWED = (
    "codec", "hardware", "cpu_fallback", "nvenc_preset",
    "vmaf_target", "vmaf_floor", "sample_margin", "sample_seconds", "search_depth", "learned_start", "max_attempts",
    "verify_subsample", "content_override", "min_savings_pct",
    "audio_mode", "audio_offer_pct", "unsupported_tracks", "damaged_sources", "source_check",
    "skip_same_codec",
    "cpu_limit_pct", "cpu_scoring_reserve",
)
# Settings of the whole app: stated in a profile, they are shown to be set by hand and not applied.
APP_WIDE = ("concurrency", "queue_order", "schedule_enabled", "schedule_start", "schedule_end", "paused")
NAMES = {"concurrency": "Files analyzed at once", "queue_order": "Queue order", "schedule_enabled": "Only run during set hours",
         "schedule_start": "Schedule start", "schedule_end": "Schedule end", "paused": "Pause queue"}
# What a "pick" may filter on besides the traits of a scan (testbench.traits).
LENGTHS = ("min_minutes", "max_minutes")


def folder_name(text: str, fallback: str) -> str:
    """A profile's name or a run's label as one folder name: no separators, nothing that leads out of the folder it is made in."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(text or "")).strip(" .")
    return name[:80].strip(" .") or fallback


def kept_folder(output_dir: str, name: str, run: str = "") -> str:
    """Where the kept outputs of a profile's run go: <output folder>/<profile name>[/<run label>]."""
    return os.path.join(output_dir, folder_name(name, "import list"), *([folder_name(run, "run")] if run else []))


def folder_problem(folder: str) -> str:
    """Why kept outputs cannot go into this output folder; "" when they can."""
    folder = str(folder or "")
    real = os.path.realpath(folder) if folder else ""
    roots = [os.path.realpath(root) for root in config.MEDIA_ROOTS]
    if not real or not os.path.isdir(real):
        return f"The output folder ({folder or 'not set'}) does not exist. Set it in Settings or mount it into the container."
    if not os.access(real, os.W_OK | os.X_OK):
        return f"The output folder ({folder}) cannot be written to."
    if any(root == real or root.startswith(real.rstrip("/") + "/") for root in roots):
        return (f"The output folder ({folder}) is a media folder or holds one. Kept outputs mirror the library's folders, "
                "so they need an output folder that is not the library or above it.")
    return ""


def keep_check(settings: dict, profile: dict, files: list[dict]) -> dict:
    """Where a profile with "keep" puts its outputs, and whether that folder can take them.

    "problem" stops the import. "warning" does not: outputs are usually smaller than their
    sources, and an encode waits while the folder is short of room.
    """
    folder = str(settings.get("output_dir") or "")
    found = {"folder": kept_folder(folder, profile["name"]), "problem": folder_problem(folder), "warning": "", "needed": 0, "free": 0}
    if not found["problem"]:
        found["needed"] = sum(int(item.get("size") or 0) for item in files) * len(profile["runs"])
        try:
            found["free"] = shutil.disk_usage(os.path.realpath(folder)).free
        except OSError:
            found["free"] = 0
        if found["free"] < found["needed"]:
            found["warning"] = (f"The outputs can need up to {found['needed'] / 1e9:.1f} GB (the size of their sources), and the output folder "
                                f"has {found['free'] / 1e9:.1f} GB free. Outputs are usually smaller, and an encode waits while the folder is short of room.")
    return found


class ProfileError(ValueError):
    """The pasted text is not a profile this version accepts. The message says which part and why."""


def _only(found: dict, allowed: tuple, where: str) -> None:
    extra = [key for key in found if key not in allowed]
    if extra:
        raise ProfileError(f"{where}: unknown entry \"{extra[0]}\". Known entries: {', '.join(allowed)}")


def _text(value, where: str, limit: int, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise ProfileError(f"{where} must be text")
    value = value.strip()
    if len(value) > limit or any(ord(c) < 32 for c in value):
        raise ProfileError(f"{where} is longer than {limit} characters or holds control characters")
    return value


def _settings(found, where: str) -> tuple[dict, dict]:
    """A profile's settings, checked: (those applied to its tests, those of the whole app to set by hand)."""
    if found is None:
        return {}, {}
    if not isinstance(found, dict):
        raise ProfileError(f"{where} must be a list of setting names and values")
    own, by_hand = {}, {}
    for key, value in found.items():
        if key in config.RETIRED:
            raise ProfileError(f"{where}: the setting \"{key}\" was removed in version 0.14.0; take it out of the profile")
        if key not in ALLOWED and key not in APP_WIDE:
            known = key in config.DEFAULTS
            raise ProfileError(f"{where}: " + (f"a profile cannot set \"{key}\"" if known else f"unknown setting \"{key}\""))
        try:
            (own if key in ALLOWED else by_hand)[key] = config.clean_setting(key, value)
        except ValueError as exc:
            raise ProfileError(f"{where}: {exc}") from None
    return own, by_hand


def parse(text: str) -> dict:
    """The pasted text as a checked profile. ProfileError names the first thing that is wrong."""
    if not isinstance(text, str) or not text.strip():
        raise ProfileError("Nothing was pasted")
    if len(text) > MAX_TEXT:
        raise ProfileError(f"The text is longer than {MAX_TEXT:,} characters")
    start, end = text.find("{"), text.rfind("}")   # tolerate a code fence or a line of prose around the JSON
    try:
        data = json.loads(text[start:end + 1]) if start >= 0 and end > start else None
    except ValueError as exc:
        raise ProfileError(f"The text is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise ProfileError("The text holds no profile: it must be one JSON object, starting with { and ending with }")
    _only(data, ("format", "name", "goal", "depth", "keep", "settings", "runs", "media"), "The profile")
    if data.get("format") != FORMAT:
        raise ProfileError(f"\"format\" must be {FORMAT}: this version reads no other profile format")
    profile = {"name": _text(data.get("name"), "\"name\"", 80), "goal": _text(data.get("goal"), "\"goal\"", 600),
               "depth": data.get("depth", "samples")}
    if profile["depth"] not in ("samples", "full"):
        raise ProfileError("\"depth\" must be \"samples\" or \"full\"")
    if not isinstance(data.get("keep", False), bool):
        raise ProfileError("\"keep\" must be true or false")
    profile["keep"] = _keep(profile["depth"], data.get("keep", False))
    shared, by_hand = _settings(data.get("settings"), "\"settings\"")
    runs = data.get("runs") or [{"label": ""}]
    if not isinstance(runs, list) or len(runs) > MAX_RUNS:
        raise ProfileError(f"\"runs\" must be a list of at most {MAX_RUNS} runs")
    profile["runs"] = []
    for n, run in enumerate(runs, 1):
        if not isinstance(run, dict):
            raise ProfileError(f"Run {n} must be an object with a label and settings")
        _only(run, ("label", "settings"), f"Run {n}")
        label = _text(run.get("label"), f"Run {n}: \"label\"", 60, required=len(runs) > 1)
        own, more = _settings(run.get("settings"), f"Run {n}: \"settings\"")
        by_hand.update(more)
        profile["runs"].append({"label": label, "settings": {**shared, **own}})
    if len({run["label"] for run in profile["runs"]}) < len(profile["runs"]):
        raise ProfileError("Every run needs a label of its own")
    profile["by_hand"] = by_hand
    media = data.get("media")
    if not isinstance(media, list) or not media or len(media) > MAX_FILES:
        raise ProfileError(f"\"media\" must list between 1 and {MAX_FILES} entries")
    profile["media"] = [_entry(entry, n) for n, entry in enumerate(media, 1)]
    return profile


def _keep(depth: str, keep: bool) -> bool:
    if keep and depth != "full":
        raise ProfileError("Outputs can be kept only with \"depth\": \"full\": a samples test makes no whole output to keep")
    return keep


def _entry(entry, n: int) -> dict:
    where = f"Media entry {n}"
    if not isinstance(entry, dict):
        raise ProfileError(f"{where} must be an object with \"path\", \"test\" or \"pick\"")
    kinds = [kind for kind in ("path", "test", "pick") if kind in entry]
    if len(kinds) != 1:
        raise ProfileError(f"{where} must have exactly one of \"path\", \"test\" and \"pick\"")
    if kinds[0] == "path":
        _only(entry, ("path",), where)
        return {"path": _text(entry["path"], f"{where}: \"path\"", 4096)}
    if kinds[0] == "test":
        _only(entry, ("test",), where)
        if isinstance(entry["test"], bool) or not isinstance(entry["test"], int) or entry["test"] < 1:
            raise ProfileError(f"{where}: \"test\" must be the number of an earlier test")
        return {"test": entry["test"]}
    _only(entry, ("pick", "folder", "where"), where)
    count = entry["pick"]
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_FILES:
        raise ProfileError(f"{where}: \"pick\" must be a number of files from 1 to {MAX_FILES}")
    wanted = entry.get("where") or {}
    if not isinstance(wanted, dict):
        raise ProfileError(f"{where}: \"where\" must be a list of traits and values")
    _only(wanted, (*testbench.WEIGHTS, *LENGTHS), f"{where}: \"where\"")
    cleaned: dict = {}
    for key, value in wanted.items():
        if key in LENGTHS:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ProfileError(f"{where}: \"{key}\" must be a number of minutes")
            cleaned[key] = float(value)
        else:
            values = value if isinstance(value, list) else [value]
            if not values or not all(isinstance(v, str) and 0 < len(v) <= 80 for v in values):
                raise ProfileError(f"{where}: \"{key}\" must be a value or a list of values, as the Test bench names them")
            cleaned[key] = [v.lower() for v in values]
    folder = entry.get("folder")
    return {"pick": count, "folder": _text(folder, f"{where}: \"folder\"", 4096) if folder is not None else "", "where": cleaned}


def _inside(path: str) -> str:
    """The real path, when it lies inside a media folder; otherwise empty."""
    real = os.path.realpath(path)
    return real if config.in_media_roots(real) else ""


def _matches(row: dict, wanted: dict) -> bool:
    minutes = (row["facts"].get("duration") or 0) / 60
    if minutes < wanted.get("min_minutes", 0) or minutes > wanted.get("max_minutes", float("inf")):
        return False
    return all(str(row["traits"].get(key, "")).lower() in values for key, values in wanted.items() if key not in LENGTHS)


def _spread(rows: list[dict], count: int) -> list[dict]:
    """`count` rows spread evenly over the list (which is in path order), the same ones every time."""
    if len(rows) <= count:
        return rows
    return [rows[int((i + 0.5) * len(rows) / count)] for i in range(count)]


def resolve(db, profile: dict) -> dict:
    """Which files the profile's media entries name on this server: found, missing, and left out with the reason."""
    files: list[dict] = []
    missing: list[dict] = []
    seen: set[str] = set()

    def add(path: str, named: str) -> None:
        if path not in seen:
            seen.add(path)
            files.append({"path": path, "named": named})

    for n, entry in enumerate(profile["media"], 1):
        if "path" in entry:
            real = _inside(entry["path"])
            if not real:
                missing.append({"entry": n, "what": entry["path"], "reason": "not inside a media folder"})
            elif not os.path.isfile(real):
                missing.append({"entry": n, "what": entry["path"], "reason": "no such file"})
            elif os.path.splitext(real)[1].lower() not in config.VIDEO_EXTENSIONS:
                missing.append({"entry": n, "what": entry["path"], "reason": "not a video file"})
            else:
                add(real, "by path")
        elif "test" in entry:
            job = db.get_job(entry["test"])
            if not job or job.get("kind") != "test":
                missing.append({"entry": n, "what": f"test {entry['test']}", "reason": "no test with this number is stored here (cleared tests are gone)"})
            elif not _inside(job["path"]) or not os.path.isfile(job["path"]):
                missing.append({"entry": n, "what": f"test {entry['test']}", "reason": "its file no longer exists"})
            else:
                add(_inside(job["path"]), f"as test {entry['test']}")
        else:
            folders = [_inside(entry["folder"])] if entry["folder"] else [r for r in config.MEDIA_ROOTS if os.path.isdir(r)]
            what = f"{entry['pick']} from {entry['folder'] or 'the whole library'}"
            if not folders or not folders[0]:
                missing.append({"entry": n, "what": what, "reason": "the folder is not inside a media folder"})
                continue
            rows = [row for row in db.catalog(folders) if row["facts"] and row["path"] not in seen and _matches(row, entry["where"])]
            rows = [row for row in rows if not testbench.left_out(MediaInfo(path=row["path"], size=row["size"], container="", **row["facts"]), db.settings())]
            chosen = _spread(rows, entry["pick"])
            for row in chosen:
                add(row["path"], f"picked by entry {n}")
            if len(chosen) < entry["pick"]:
                missing.append({"entry": n, "what": what, "reason": (f"only {len(chosen)} scanned file{'' if len(chosen) == 1 else 's'} match" if rows
                                                                     else "no scanned file matches (scan the folders on the Test bench first)")})
    usable, skipped = [], []
    settings = db.settings()
    for item in files[:MAX_FILES]:
        try:
            info = probe(item["path"])
        except Exception:
            skipped.append({**item, "reason": "could not be read"})
            continue
        # Held against every run's settings: a file one run would skip teaches nothing in a comparison.
        reason = next((r for r in (testbench.left_out(info, {**settings, **run["settings"]}) for run in profile["runs"]) if r), "")
        if reason:
            skipped.append({**item, "reason": reason})
        else:
            found = testbench.traits(info)
            usable.append({**item, "about": testbench.combination(found), "traits": found, "minutes": round(info.duration / 60), "size": info.size})
    return {"files": usable, "missing": missing, "skipped": skipped}


def cap_problem(settings: dict, own: dict) -> str:
    """Why these run settings may not be used: the CPU limit may be lowered for a run, never raised."""
    if "cpu_limit_pct" not in own:
        return ""
    total = len(cpu.available())
    if cpu.threads_for(own["cpu_limit_pct"], total) > cpu.threads_for(settings["cpu_limit_pct"], total):
        now = f"{settings['cpu_limit_pct']}%" if settings["cpu_limit_pct"] else "no limit"
        asked = f"{own['cpu_limit_pct']}%" if own["cpu_limit_pct"] else "no limit"
        return f"cpu_limit_pct {asked} is above Max CPU usage in Settings ({now}). A profile may lower the limit for its tests, never raise it"
    return ""


def preview(db, text: str, keep: bool = False) -> dict:
    """What importing this text would queue. Nothing is changed. `keep` keeps the outputs whether or not the text says so (an import list)."""
    profile = parse(text)
    profile["keep"] = _keep(profile["depth"], profile["keep"] or bool(keep))
    settings = db.settings()
    for run in profile["runs"]:
        problem = cap_problem(settings, run["settings"])
        if problem:
            raise ProfileError(problem)
    found = resolve(db, profile)
    runs = [{"label": run["label"], "settings": run["settings"],
             "differs": [{"key": key, "from": settings[key], "to": value} for key, value in run["settings"].items() if settings[key] != value]}
            for run in profile["runs"]]
    by_hand = [{"key": key, "name": NAMES[key], "from": settings[key], "to": value, "differs": settings[key] != value}
               for key, value in profile["by_hand"].items()]
    tests = len(found["files"]) * len(runs)
    return {"name": profile["name"], "goal": profile["goal"], "depth": profile["depth"], "runs": runs, "by_hand": by_hand,
            "keep": keep_check(settings, profile, found["files"]) if profile["keep"] else None,
            "files": [{k: v for k, v in item.items() if k != "traits"} for item in found["files"]],
            "missing": found["missing"], "skipped": found["skipped"], "tests": tests,
            "too_many": tests > MAX_TESTS, "_found": found, "_profile": profile}


def public(result: dict) -> dict:
    return {key: value for key, value in result.items() if not key.startswith("_")}


def queue(db, text: str, keep: bool = False) -> dict:
    """Queue the profile's tests: every usable file once for every run. Originals are never modified."""
    result = preview(db, text, keep)
    profile, found = result["_profile"], result["_found"]
    if result["too_many"]:
        raise ProfileError(f"The profile asks for {result['tests']:,} tests; the most one profile may queue is {MAX_TESTS}")
    if not found["files"]:
        raise ProfileError("None of the profile's media was found on this server, so there is nothing to queue")
    if result["keep"] and result["keep"]["problem"]:
        raise ProfileError(result["keep"]["problem"])
    queued = 0
    for run in profile["runs"]:
        for item in found["files"]:
            root = next((r for r in config.MEDIA_ROOTS if item["path"].startswith(r.rstrip("/") + "/")), os.path.dirname(item["path"]))
            options = {"search_depth": "thorough", **run["settings"], "test_depth": profile["depth"], "test_group": item["about"],
                       "test_traits": item["traits"], "test_profile": profile["name"], "test_goal": profile["goal"], "test_run": run["label"]}
            if profile["keep"]:
                options["test_keep"] = True
            if db.add_job(item["path"], root=root, options=options, kind="test", run=f"{profile['name']}\x1f{run['label']}") is not None:
                queued += 1
    message = f"Profile \"{profile['name']}\": queued {queued:,} test{'' if queued == 1 else 's'}"
    if profile["keep"]:
        message += f", outputs kept in {result['keep']['folder']}"
    if queued < result["tests"]:
        message += f"; {result['tests'] - queued:,} already queued or running"
    testbench._set(message=message + ".")
    return {**public(result), "queued": queued, "message": message + "."}
