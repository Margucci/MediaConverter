"""The weekly check for newer ffmpeg builds proposes a change and installs nothing (0.21.0).

What is tested: .github/workflows/ffmpeg-check.yml runs once a week. Its script compares the two ffmpeg builds the
Dockerfile and the test workflow name with the newest releases, puts newer ones into the job's own copy of the two
files with the checksums of the files it downloaded, lets the tests and an image build run on them and writes an issue
with the result and the change as a diff. Tested here, on made-up release lists: which release counts as newer for each
of the two builds, that the rewritten files still name one and the same build in both places, that the issue's text
says what was found and that nothing was changed, and that the workflow can write nothing but an issue: no commit, no
push, no image, no token near the downloaded programs.
Not tested here: the two projects' real release lists and the run on GitHub itself (this session may not read other
repositories); the first real run shows that.
What each test checks is stated in its first line.
"""
import importlib.util
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).parent.parent
SCRIPT = ROOT / ".github" / "scripts" / "ffmpeg_candidates.py"
CHECK = (ROOT / ".github" / "workflows" / "ffmpeg-check.yml").read_text(encoding="utf-8")
BUILD = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")

spec = importlib.util.spec_from_file_location("ffmpeg_candidates", SCRIPT)
found = importlib.util.module_from_spec(spec)
spec.loader.exec_module(found)

JF = "https://github.com/jellyfin/jellyfin-ffmpeg/releases/download"
BT = "https://github.com/BtbN/FFmpeg-Builds/releases/download"
A, B = "a" * 64, "b" * 64
DOCKER = f"ARG JELLYFIN_FFMPEG_VERSION=8.1.3-2\nARG JELLYFIN_FFMPEG_SHA256={A}\nARG VMAF_FFMPEG_URL={BT}/autobuild-2026-11-30-12-45/ffmpeg-N-100-gabc1234-linux64-gpl.tar.xz\nARG VMAF_FFMPEG_SHA256={B}\n"
FLOW = (f"curl -fsSL {JF}/v8.1.3-2/jellyfin-ffmpeg_8.1.3-2_portable_linux64-gpl.tar.xz -o jf.tar.xz\n"
        f'echo "{"c" * 64}  jf.tar.xz" | sha256sum -c -\n'
        f"curl -fsSL {BT}/autobuild-2026-11-30-12-45/ffmpeg-N-100-gabc1234-linux64-gpl.tar.xz -o ff.tar.xz\n"
        f'echo "{B}  ff.tar.xz" | sha256sum -c -\n')


def jellyfin(version, deb=True, portable=True, **more):
    major = version.split(".")[0]
    names = ([f"jellyfin-ffmpeg{major}_{version}-bookworm_amd64.deb"] if deb else []) + ([f"jellyfin-ffmpeg_{version}_portable_linux64-gpl.tar.xz"] if portable else [])
    return {"tag_name": f"v{version}", "draft": False, "prerelease": False, **more, "assets": [{"name": n, "browser_download_url": f"{JF}/v{version}/{n}"} for n in names]}


def static(tag, name="ffmpeg-N-200-gdef5678-linux64-gpl.tar.xz"):
    return {"tag_name": tag, "assets": [{"name": n, "browser_download_url": f"{BT}/{tag}/{n}"} for n in (name, "ffmpeg-n8.0-latest-linux64-gpl-8.0.tar.xz", "ffmpeg-N-200-gdef5678-linux64-gpl-shared.tar.xz")]}


def test_the_script_reads_the_builds_the_two_files_name_today():
    """What it tests: the present version, address and three checksums are read from the real Dockerfile and test workflow, and they are the ones the files hold."""
    now = found.pins(DOCKERFILE, BUILD)
    assert f"ARG JELLYFIN_FFMPEG_VERSION={now['jellyfin']}" in DOCKERFILE and now["static_url"] in BUILD
    assert f'echo "{now["jellyfin_portable_sha256"]}  jf.tar.xz"' in BUILD and f'echo "{now["static_sha256"]}  ff.tar.xz"' in BUILD
    assert found.applied(DOCKERFILE, BUILD, {"pinned": now, "jellyfin": None, "static": None}) == (DOCKERFILE, BUILD), "nothing newer: nothing changes"


def test_a_newer_jellyfin_release_counts_only_with_both_files_and_the_same_major_version():
    """What it tests: the newest full release above the present one is proposed when it has the image's package and the tests' portable build; a prerelease, a draft, a release without one of the files and an older one are not."""
    pick = lambda *releases: found.newer_jellyfin(list(releases), "8.1.3-2")
    assert pick(jellyfin("8.1.3-2"), jellyfin("8.1.2-5"), jellyfin("7.1.9-9")) is None
    assert pick(jellyfin("8.1.4-1"), jellyfin("8.2.0-1"), jellyfin("8.1.3-3"))["version"] == "8.2.0-1"
    assert pick(jellyfin("8.1.10-1"), jellyfin("8.1.9-3"))["version"] == "8.1.10-1", "numbers are compared as numbers"
    assert pick(jellyfin("8.2.0-1", prerelease=True), jellyfin("8.2.1-1", draft=True), jellyfin("8.1.5-1", deb=False), jellyfin("8.1.6-1", portable=False)) is None
    chosen = pick(jellyfin("8.1.4-1"))
    assert chosen == {"version": "8.1.4-1", "deb_url": f"{JF}/v8.1.4-1/jellyfin-ffmpeg8_8.1.4-1-bookworm_amd64.deb", "portable_url": f"{JF}/v8.1.4-1/jellyfin-ffmpeg_8.1.4-1_portable_linux64-gpl.tar.xz"}
    assert pick({"tag_name": "nightly", "assets": []}, {"tag_name": "v8.1.4-1; rm", "assets": []}) is None, "a tag that is no version is not read as one"


def test_a_new_major_version_is_named_and_not_tried():
    """What it tests: a release of another major version is reported beside whatever is proposed, with no files to download for it."""
    only = found.newer_jellyfin([jellyfin("9.0-1")], "8.1.3-2")
    assert only == {"other_major": "9.0-1"}
    both = found.newer_jellyfin([jellyfin("9.0-1"), jellyfin("9.0-2"), jellyfin("8.1.4-1")], "8.1.3-2")
    assert both["version"] == "8.1.4-1" and both["other_major"] == "9.0-2"
    assert found.candidates(found.pins(DOCKER, FLOW), [jellyfin("9.0-1")], [])["testable"] is False, "nothing to run the tests on"


def test_only_a_later_build_of_a_months_last_day_counts_for_the_static_build():
    """What it tests: upstream keeps each month's last build, so only such a build later than the present one is proposed; daily builds, the "latest" tag and earlier months are passed over, and only the plain 64-bit file is taken."""
    pinned = f"{BT}/autobuild-2026-11-30-12-45/ffmpeg-N-100-gabc1234-linux64-gpl.tar.xz"
    assert found.newer_static([static("latest"), static("autobuild-2027-01-04-12-50"), static("autobuild-2026-11-30-12-45"), static("autobuild-2026-10-31-12-40")], pinned) is None
    got = found.newer_static([static("autobuild-2027-01-04-12-50"), static("autobuild-2026-12-31-12-55"), static("autobuild-2026-12-30-12-55")], pinned)
    assert got == {"url": f"{BT}/autobuild-2026-12-31-12-55/ffmpeg-N-200-gdef5678-linux64-gpl.tar.xz", "built": "2026-12-31"}
    later = found.newer_static([static("autobuild-2027-02-28-13-00"), static("autobuild-2027-01-31-12-55"), static("autobuild-2026-12-31-12-55")], pinned)
    assert later["built"] == "2027-02-28", "the newest of them, and February ends on the 28th in 2027"
    assert found.newer_static([static("autobuild-2026-12-31-12-55", name="ffmpeg-N-200-gdef5678-linuxarm64-gpl.tar.xz")], pinned) is None


def test_the_rewritten_files_name_one_and_the_same_build_in_both_places():
    """What it tests: with newer builds the Dockerfile and the test workflow get the new version, address and checksums together, so the test that holds the two files together still passes on them; a line that is not found exactly once stops the proposal."""
    now = found.pins(DOCKER, FLOW)
    new = {"pinned": now, "jellyfin": {"version": "8.1.4-1", "deb_sha256": "d" * 64, "portable_sha256": "e" * 64},
           "static": {"url": f"{BT}/autobuild-2026-12-31-12-55/ffmpeg-N-200-gdef5678-linux64-gpl.tar.xz", "sha256": "f" * 64, "built": "2026-12-31"}}
    docker, flow = found.applied(DOCKER, FLOW, new)
    after = found.pins(docker, flow)
    assert after == {"jellyfin": "8.1.4-1", "jellyfin_deb_sha256": "d" * 64, "jellyfin_portable_sha256": "e" * 64, "static_url": new["static"]["url"], "static_sha256": "f" * 64}
    assert f"{JF}/v8.1.4-1/jellyfin-ffmpeg_8.1.4-1_portable_linux64-gpl.tar.xz" in flow and new["static"]["url"] in flow and f'echo "{"f" * 64}  ff.tar.xz"' in flow
    assert "8.1.3-2" not in docker + flow and "2026-11-30" not in docker + flow
    only_static = found.applied(DOCKER, FLOW, {**new, "jellyfin": None})
    assert "ARG JELLYFIN_FFMPEG_VERSION=8.1.3-2" in only_static[0] and "2026-12-31" in only_static[0]
    with pytest.raises(SystemExit):
        found.applied(DOCKER, FLOW.replace("jf.tar.xz\"", "other.tar.xz\""), new)


def test_the_issue_says_what_was_found_and_that_nothing_was_changed():
    """What it tests: the issue's title names the newer builds, and its text gives the present and the newer ones, the outcome of the tests and of the image build, the change as a diff, the end of the test output, and that a person makes the change and no GPU was part of it."""
    now = found.pins(DOCKER, FLOW)
    new = {"pinned": now, "testable": True, "jellyfin": {"version": "8.1.4-1", "other_major": "9.0-2"}, "static": {"url": "x", "built": "2026-12-31"}}
    assert found.title(new) == "Newer ffmpeg builds: Jellyfin 8.1.4-1, static build of 2026-12-31, Jellyfin 9.0-2 (a new major version)"
    text = found.report(new, "passed", "built", "\n".join(f"line {i}" for i in range(100)), "-ARG A=1\n+ARG A=2\n")
    assert "Nothing was changed" in text and "a person makes it" in text
    assert "Jellyfin ffmpeg 8.1.4-1 (installed now: 8.1.3-2)" in text and "static build of 2026-12-31 (installed now: the build of 2026-11-30)" in text
    assert "the tests **passed**, and the image **built**" in text and "```diff\n-ARG A=1\n+ARG A=2\n```" in text
    assert "line 99" in text and "line 59" not in text, "only the end of the test output"
    assert "9.0-2 is a new major version. It was not tried" in text and "No GPU takes part" in text
    quiet = found.report({"pinned": now, "testable": False, "jellyfin": {"other_major": "9.0-2"}, "static": None}, "not run", "not run", "", "")
    assert "```diff" not in quiet and "9.0-2" in quiet


def test_only_release_files_of_the_two_projects_are_downloaded(tmp_path):
    """What it tests: an address that is not a release file of one of the two projects is refused before anything is fetched."""
    for url in ("https://example.org/ffmpeg.tar.xz", "https://github.com/someone/else/releases/download/v1/x.deb", "http://github.com/jellyfin/jellyfin-ffmpeg/releases/download/v1/x.deb"):
        with pytest.raises(SystemExit):
            found._download(url, tmp_path / "x")
    assert not (tmp_path / "x").exists()


def steps_of(text: str) -> list:
    """The workflow's steps as texts, in order (the file is read as text: no YAML reader is among the project's packages)."""
    body = text[text.index("    steps:\n") + len("    steps:\n"):]
    return ["      - " + part for part in body.split("\n      - ") if part.strip()][0:] if body.startswith("      - ") else []


def test_the_workflow_can_write_an_issue_and_nothing_else():
    """What it tests: it starts by schedule or by hand only; its token may read the repository and write issues; no step commits, pushes, tags or publishes; the checkout leaves no token behind, and the steps that run the downloaded programs are given none."""
    head = CHECK[:CHECK.index("jobs:")]
    assert re.search(r'(?m)^on:\n  schedule:\n    - cron: "[\d* ]+"\n  workflow_dispatch:\n\npermissions:\n  contents: read\n', head)
    assert not re.search(r"(?m)^  (push|pull_request|pull_request_target|issues|issue_comment|workflow_run):", head), "nothing outside starts it"
    assert re.findall(r"(?m)^  (\w+):\n    runs-on", CHECK) == ["look"]
    assert "    permissions:\n      contents: read\n      issues: write " in CHECK and CHECK.count(": write") == 1
    for word in ("git push", "git commit", "git tag", "packages:", "push: true", "docker push", "docker login", "pull-requests", "secrets."):
        assert word not in CHECK, word
    steps = steps_of(CHECK)
    assert len(steps) == 8 and "actions/checkout@" in steps[0] and "persist-credentials: false" in steps[0]
    used = re.findall(r"uses: (\S+)", CHECK)
    assert len(used) == 2 and all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", u) and u in BUILD for u in used), "the same pinned actions as the build"
    name = lambda step: re.search(r"name: (.+)", step).group(1) if "name: " in step else ""
    assert [name(s) for s in steps if "github.token" in s] == ["Compare the installed builds with the newest releases", "Is this proposal open already?", "Propose the change in an issue"]
    runs_downloads = [s for s in steps if name(s).startswith(("Put the newer", "Run the tests", "Build the image"))]
    assert len(runs_downloads) == 3 and all("env:" not in s and "TOKEN" not in s for s in runs_downloads)
    assert "docker build -t ffmpeg-candidate ." in CHECK, "the image is built in the job and goes nowhere"
    assert name(steps[-1]) == "Propose the change in an issue" and 'gh api -X POST "repos/$GITHUB_REPOSITORY/issues"' in steps[-1]
    for step in steps:
        run = step[step.index("run:"):] if "run:" in step else ""
        assert "${{" not in run, "values from outside reach the shell as variables, never as program text"
