"""Looks for newer releases of the two ffmpeg builds the image installs, for the weekly workflow (ffmpeg-check.yml).

The Dockerfile and the test workflow name the same two builds, each with a checksum (docs/testing.md, "The ffmpeg
builds the checks use"). Nothing here changes the repository: `find` compares the names with the newest releases,
`apply` downloads the newer files, works out their checksums and rewrites the two files in the runner's own copy, so
the whole test suite and an image build can run on them, and `report` writes the text of the issue that proposes the
change to a person. Installing it stays a person's commit.

    python .github/scripts/ffmpeg_candidates.py find candidates.json
    python .github/scripts/ffmpeg_candidates.py apply candidates.json
    python .github/scripts/ffmpeg_candidates.py report candidates.json <tests: passed|failed|not run> <image: built|failed|not run> <test output file>

Only the standard library is used, so it runs before anything is installed.
"""
import calendar
import hashlib
import json
import os
import pathlib
import re
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DOCKERFILE = ROOT / "Dockerfile"
WORKFLOW = ROOT / ".github" / "workflows" / "build.yml"
JELLYFIN = "jellyfin/jellyfin-ffmpeg"
STATIC = "BtbN/FFmpeg-Builds"
STATIC_FILE = re.compile(r"ffmpeg-N-\d+-g[0-9a-f]+-linux64-gpl\.tar\.xz")
STATIC_TAG = re.compile(r"autobuild-(\d{4})-(\d{2})-(\d{2})-(\d{2})-(\d{2})")


def pins(dockerfile: str, workflow: str) -> dict:
    """What the two files name today."""
    def arg(name):
        return re.search(rf"(?m)^ARG {name}=(\S+)$", dockerfile).group(1)
    return {"jellyfin": arg("JELLYFIN_FFMPEG_VERSION"), "jellyfin_deb_sha256": arg("JELLYFIN_FFMPEG_SHA256"),
            "jellyfin_portable_sha256": re.search(r'echo "([0-9a-f]{64})  jf\.tar\.xz"', workflow).group(1),
            "static_url": arg("VMAF_FFMPEG_URL"), "static_sha256": arg("VMAF_FFMPEG_SHA256")}


def numbers(version: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def newer_jellyfin(releases: list, pinned: str) -> dict | None:
    """The newest full release above the pinned one that has both files the project uses: the Debian package for the
    image and the portable build for the tests. A release of another major version is named but not proposed: its
    package has another name, and a person should read its notes first."""
    major = numbers(pinned)[0]
    best, other = None, None
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        version = release.get("tag_name", "").removeprefix("v")
        if not re.fullmatch(r"\d+(\.\d+)*-\d+", version) or numbers(version) <= numbers(pinned):
            continue
        if numbers(version)[0] != major:
            other = max(other or version, version, key=numbers)
            continue
        files = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
        deb, portable = f"jellyfin-ffmpeg{major}_{version}-bookworm_amd64.deb", f"jellyfin-ffmpeg_{version}_portable_linux64-gpl.tar.xz"
        if deb in files and portable in files and (best is None or numbers(version) > numbers(best["version"])):
            best = {"version": version, "deb_url": files[deb], "portable_url": files[portable]}
    if best is None and other is None:
        return None
    return {**(best or {}), **({"other_major": other} if other else {})}


def static_day(text: str) -> tuple | None:
    found = STATIC_TAG.search(text)
    return tuple(int(n) for n in found.groups()) if found else None


def newer_static(releases: list, pinned_url: str) -> dict | None:
    """The newest build of the last day of a month that is later than the pinned one. Upstream deletes its daily builds
    after about two weeks and keeps each month's last one, so only such a build can still be downloaded later."""
    pinned, best = static_day(pinned_url), None
    for release in releases:
        day = static_day(release.get("tag_name", ""))
        if not day or day <= pinned or day[2] != calendar.monthrange(day[0], day[1])[1]:
            continue
        for asset in release.get("assets", []):
            if STATIC_FILE.fullmatch(asset["name"]) and (best is None or day > best["day"]):
                best = {"day": day, "url": asset["browser_download_url"]}
    return {"url": best["url"], "built": "%04d-%02d-%02d" % best["day"][:3]} if best else None


def candidates(now: dict, jellyfin_releases: list, static_releases: list) -> dict:
    found = {"pinned": now, "jellyfin": newer_jellyfin(jellyfin_releases, now["jellyfin"]), "static": newer_static(static_releases, now["static_url"])}
    found["testable"] = bool((found["jellyfin"] or {}).get("version") or found["static"])
    return found


def applied(dockerfile: str, workflow: str, found: dict) -> tuple:
    """The two files with the newer builds in them. Every replacement must hit exactly once, or nothing is proposed."""
    now = found["pinned"]

    def swap(text, old, new):
        if text.count(old) != 1:
            raise SystemExit(f"expected exactly one {old!r}")
        return text.replace(old, new)
    jf, st = found.get("jellyfin") or {}, found.get("static")
    if jf.get("version"):
        dockerfile = swap(dockerfile, f"ARG JELLYFIN_FFMPEG_VERSION={now['jellyfin']}", f"ARG JELLYFIN_FFMPEG_VERSION={jf['version']}")
        dockerfile = swap(dockerfile, f"ARG JELLYFIN_FFMPEG_SHA256={now['jellyfin_deb_sha256']}", f"ARG JELLYFIN_FFMPEG_SHA256={jf['deb_sha256']}")
        workflow = swap(workflow, f"download/v{now['jellyfin']}/jellyfin-ffmpeg_{now['jellyfin']}_portable_linux64-gpl.tar.xz",
                        f"download/v{jf['version']}/jellyfin-ffmpeg_{jf['version']}_portable_linux64-gpl.tar.xz")
        workflow = swap(workflow, f'echo "{now["jellyfin_portable_sha256"]}  jf.tar.xz"', f'echo "{jf["portable_sha256"]}  jf.tar.xz"')
    if st:
        dockerfile = swap(dockerfile, f"ARG VMAF_FFMPEG_URL={now['static_url']}", f"ARG VMAF_FFMPEG_URL={st['url']}")
        dockerfile = swap(dockerfile, f"ARG VMAF_FFMPEG_SHA256={now['static_sha256']}", f"ARG VMAF_FFMPEG_SHA256={st['sha256']}")
        workflow = swap(workflow, now["static_url"], st["url"])
        workflow = swap(workflow, f'echo "{now["static_sha256"]}  ff.tar.xz"', f'echo "{st["sha256"]}  ff.tar.xz"')
    return dockerfile, workflow


def title(found: dict) -> str:
    jf, st = found.get("jellyfin") or {}, found.get("static")
    parts = [f"Jellyfin {jf['version']}" if jf.get("version") else None, f"static build of {st['built']}" if st else None,
             f"Jellyfin {jf['other_major']} (a new major version)" if jf.get("other_major") else None]
    return "Newer ffmpeg builds: " + ", ".join(p for p in parts if p)


def report(found: dict, tests: str, image: str, output: str, diff: str) -> str:
    now, jf, st = found["pinned"], found.get("jellyfin") or {}, found.get("static")
    lines = ["The weekly check found newer releases of the ffmpeg builds the image installs. Nothing was changed: this issue proposes the change, and a person makes it.", ""]
    if jf.get("version"):
        lines.append(f"- Encoding and probing: Jellyfin ffmpeg {jf['version']} (installed now: {now['jellyfin']}).")
    if st:
        lines.append(f"- Scoring and the audio check: the static build of {st['built']} (installed now: the build of {'%04d-%02d-%02d' % static_day(now['static_url'])[:3]}).")
    if jf.get("other_major"):
        lines.append(f"- Jellyfin ffmpeg {jf['other_major']} is a new major version. It was not tried: its package has another name, and its release notes should be read first.")
    if found["testable"]:
        lines += ["", f"With the newer builds in place of the present ones, in the check's own copy of the repository: the tests **{tests}**, and the image **{image}**.",
                  "", "To install them, make this change (the checksums are of the files that were tested), let the checks run, and release as usual:", "", "```diff", diff.strip(), "```"]
        if output.strip():
            lines += ["", "<details><summary>End of the test output</summary>", "", "```", *output.strip().splitlines()[-40:], "```", "", "</details>"]
    lines += ["", "No GPU takes part in these checks: NVENC, Quick Sync and VA-API encoding with the newer build are tested only by a run on real hardware."]
    return "\n".join(lines) + "\n"


def _get(url: str) -> bytes:
    headers = {"User-Agent": "ffmpeg-check", "Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN") and url.startswith("https://api.github.com/"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as answer:
        return answer.read()


def _download(url: str, to: pathlib.Path) -> str:
    if not url.startswith(f"https://github.com/{JELLYFIN}/releases/download/") and not url.startswith(f"https://github.com/{STATIC}/releases/download/"):
        raise SystemExit(f"not a release file of the two projects: {url}")
    digest = hashlib.sha256()
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ffmpeg-check"}), timeout=600) as answer, open(to, "wb") as out:
        for block in iter(lambda: answer.read(1 << 20), b""):
            digest.update(block)
            out.write(block)
    return digest.hexdigest()


def main(argv: list) -> int:
    what, path = argv[1], pathlib.Path(argv[2])
    if what == "find":
        now = pins(DOCKERFILE.read_text(encoding="utf-8"), WORKFLOW.read_text(encoding="utf-8"))
        found = candidates(now, json.loads(_get(f"https://api.github.com/repos/{JELLYFIN}/releases?per_page=30")),
                           json.loads(_get(f"https://api.github.com/repos/{STATIC}/releases?per_page=100")))
        path.write_text(json.dumps(found, indent=1), encoding="utf-8")
        anything = bool(found["jellyfin"] or found["static"])
        print(title(found) if anything else "Both builds are the newest.")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                out.write(f"found={'true' if anything else 'false'}\ntestable={'true' if found['testable'] else 'false'}\ntitle={title(found) if anything else ''}\n")
        return 0
    found = json.loads(path.read_text(encoding="utf-8"))
    if what == "apply":
        jf, st, now = found.get("jellyfin") or {}, found.get("static"), found["pinned"]
        if jf.get("version"):
            jf["deb_sha256"] = _download(jf["deb_url"], ROOT / "candidate.deb")
            jf["portable_sha256"] = _download(jf["portable_url"], ROOT / "jf.tar.xz")
        else:   # the tests still need the present build
            portable = f"https://github.com/{JELLYFIN}/releases/download/v{now['jellyfin']}/jellyfin-ffmpeg_{now['jellyfin']}_portable_linux64-gpl.tar.xz"
            if _download(portable, ROOT / "jf.tar.xz") != now["jellyfin_portable_sha256"]:
                raise SystemExit("the present Jellyfin build does not have its checksum")
        if st:
            st["sha256"] = _download(st["url"], ROOT / "ff.tar.xz")
        elif _download(now["static_url"], ROOT / "ff.tar.xz") != now["static_sha256"]:
            raise SystemExit("the present static build does not have its checksum")
        dockerfile, workflow = applied(DOCKERFILE.read_text(encoding="utf-8"), WORKFLOW.read_text(encoding="utf-8"), found)
        DOCKERFILE.write_text(dockerfile, encoding="utf-8")
        WORKFLOW.write_text(workflow, encoding="utf-8")
        path.write_text(json.dumps(found, indent=1), encoding="utf-8")
        return 0
    if what == "report":
        output = pathlib.Path(argv[5]).read_text(encoding="utf-8", errors="replace") if len(argv) > 5 and pathlib.Path(argv[5]).exists() else ""
        diff = pathlib.Path(argv[6]).read_text(encoding="utf-8") if len(argv) > 6 and pathlib.Path(argv[6]).exists() else ""
        sys.stdout.write(report(found, argv[3], argv[4], output, diff))
        return 0
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
