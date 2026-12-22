"""The Python packages the image installs are pinned: one exact version each, with checksums.

What each test checks is stated in its first line.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def pinned(name: str) -> dict[str, str]:
    """Package name to the requirement text, from a generated requirements file."""
    found = {}
    for block in re.split(r"\n(?=[A-Za-z0-9])", (ROOT / name).read_text()):
        if not block.startswith("#") and "==" in block:
            found[block.split("==", 1)[0].strip().lower()] = block
    return found


def asked(name: str) -> list[str]:
    lines = [ln.strip() for ln in (ROOT / name).read_text().splitlines()]
    return [re.split(r"[<>=!~\[ ]", ln, maxsplit=1)[0].lower() for ln in lines if ln and not ln.startswith(("#", "-"))]


def test_every_installed_package_has_one_exact_version_and_a_checksum():
    """What it tests: both generated files name exact versions with sha256 checksums and nothing looser."""
    for name in ("requirements.txt", "requirements-dev.txt"):
        packages = pinned(name)
        assert packages, name
        for package, block in packages.items():
            assert re.match(r"^[A-Za-z0-9._-]+==[0-9][^\s\\]*", block), (name, package)
            assert "--hash=sha256:" in block, (name, package)
        loose = [ln for ln in (ROOT / name).read_text().splitlines() if ln and ln[0].isalnum() and "==" not in ln]
        assert not loose, loose


def test_the_generated_files_cover_what_is_asked_for():
    """What it tests: each package named in the .in files is in its generated file, and shared packages agree on the version."""
    main, dev = pinned("requirements.txt"), pinned("requirements-dev.txt")
    assert set(asked("requirements.in")) <= set(main) and set(asked("requirements-dev.in")) <= set(dev)
    version = lambda block: block.split("==", 1)[1].split()[0]
    assert all(version(main[p]) == version(dev[p]) for p in set(main) & set(dev))


def test_the_image_and_the_checks_install_with_checksums_required():
    """What it tests: the image build and the GitHub test job both refuse a package that does not match its checksum."""
    assert "pip install --no-cache-dir --require-hashes -r requirements.txt" in (ROOT / "Dockerfile").read_text()
    assert "pip install --require-hashes -r requirements.txt -r requirements-dev.txt" in (ROOT / ".github/workflows/build.yml").read_text()
