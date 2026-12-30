"""The image installs the same two ffmpeg builds the checks run on.

What is tested: up to 0.15.2 the Dockerfile took the newest Jellyfin package and the newest static build on
the day an image was built, while the checks ran on two builds fixed by checksum. A release could so carry
an ffmpeg that no test had seen. Now the Dockerfile names the same Jellyfin version and the same static
build as the workflow, each with a checksum that is verified before anything is installed, and this file
fails when the two drift apart. Also: nothing "latest" is fetched any more; the Jellyfin build is still
installed as its Debian package, which is what brings the NVIDIA, Intel and AMD driver stacks; a pull
request builds the image without publishing it, so a fault in the Dockerfile shows before a merge; and
where the tests themselves run on a Jellyfin build, it is the version the image installs.
Not tested here: the image build itself (the pull request's job does that) and any GPU.
What each test checks is stated in its first line.
"""
import pathlib
import re
import subprocess

import pytest

from vc.tools import FFMPEG

ROOT = pathlib.Path(__file__).parent.parent
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")


def arg(name: str) -> str:
    return re.search(rf"(?m)^ARG {name}=(\S+)$", DOCKERFILE).group(1)


def test_the_jellyfin_build_is_the_version_the_checks_use():
    """What it tests: the version in the Dockerfile is the version of the Jellyfin build the workflow downloads for the tests."""
    used = re.search(r"jellyfin-ffmpeg/releases/download/v([\w.-]+)/jellyfin-ffmpeg_([\w.-]+)_portable_linux64-gpl\.tar\.xz", WORKFLOW)
    assert used and used.group(1) == used.group(2) == arg("JELLYFIN_FFMPEG_VERSION")
    assert "releases/download/v${JELLYFIN_FFMPEG_VERSION}/jellyfin-ffmpeg8_${JELLYFIN_FFMPEG_VERSION}-bookworm_amd64.deb" in DOCKERFILE
    assert "FROM python:3.12-slim-bookworm" in DOCKERFILE, "the package is the one built for the image's Debian release"


def test_the_static_build_is_the_very_file_the_checks_use():
    """What it tests: the address and the checksum of the static build are the same in the Dockerfile and in the workflow."""
    url = arg("VMAF_FFMPEG_URL")
    assert url in WORKFLOW and "/autobuild-" in url and "latest" not in url
    assert f'echo "{arg("VMAF_FFMPEG_SHA256")}  ff.tar.xz" | sha256sum -c -' in WORKFLOW


def test_both_downloads_are_verified_before_they_are_installed():
    """What it tests: each download is held against its checksum, and the install and the unpacking come after that line."""
    for name in ("JELLYFIN_FFMPEG_SHA256", "VMAF_FFMPEG_SHA256"):
        assert re.fullmatch(r"[0-9a-f]{64}", arg(name)), name
    package = DOCKERFILE.index('echo "${JELLYFIN_FFMPEG_SHA256}  /tmp/ff/jellyfin-ffmpeg.deb" | sha256sum -c -')
    assert package < DOCKERFILE.index("apt-get install -y --no-install-recommends /tmp/ff/jellyfin-ffmpeg.deb")
    static = DOCKERFILE.index('echo "${VMAF_FFMPEG_SHA256}  /tmp/ff/ffmpeg.tar.xz" | sha256sum -c -')
    assert static < DOCKERFILE.index("tar -xJf /tmp/ff/ffmpeg.tar.xz")
    assert "set -eux" in DOCKERFILE, "a failed checksum ends the build"


def test_nothing_newest_of_the_day_is_fetched_any_more():
    """What it tests: the Dockerfile names no "latest" download and no package repository that would hand out the newest version."""
    assert "releases/download/latest" not in DOCKERFILE and "master-latest" not in DOCKERFILE
    assert "repo.jellyfin.org" not in DOCKERFILE and "JELLYFIN_FFMPEG_PACKAGE" not in DOCKERFILE


def test_the_image_says_which_version_it_installed_and_stops_if_it_is_another():
    """What it tests: the build runs the installed encoder build and requires its version line to name the pinned version; the measuring build must have libvmaf."""
    assert '/usr/lib/jellyfin-ffmpeg/ffmpeg -hide_banner -version | head -n 1 | grep -F "version ${JELLYFIN_FFMPEG_VERSION%-*}-Jellyfin"' in DOCKERFILE
    assert "/opt/vmaf/ffmpeg -hide_banner -filters | grep -q libvmaf" in DOCKERFILE


def test_a_pull_request_builds_the_image_without_publishing_it():
    """What it tests: the workflow has a job for pull requests that builds the Dockerfile with `push: false`; only the job on a push publishes."""
    job = WORKFLOW[WORKFLOW.index("\n  image-builds:\n"):WORKFLOW.index("\n  image:\n")]
    assert "if: github.event_name == 'pull_request'" in job and "docker/build-push-action@" in job and "push: false" in job
    assert "packages: write" not in job and "docker/login-action" not in job
    publish = WORKFLOW[WORKFLOW.index("\n  image:\n"):]
    assert "if: github.event_name == 'push'" in publish and "push: true" in publish and "needs: test" in publish


def test_the_tests_run_on_the_version_the_image_installs():
    """What it tests: where the encoder build under the tests is a Jellyfin build (as in the workflow), its version is the Dockerfile's."""
    line = subprocess.run([FFMPEG, "-hide_banner", "-version"], capture_output=True, text=True).stdout.splitlines()[0]
    if "-Jellyfin" not in line:
        pytest.skip("the tests run on another ffmpeg build here; the workflow uses the Jellyfin build")
    assert f"version {arg('JELLYFIN_FFMPEG_VERSION').rsplit('-', 1)[0]}-Jellyfin" in line, line
