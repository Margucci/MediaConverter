"""Statistics page, count by size: every panel shows sizes, also in the brackets and in "Why files were kept or failed".

What is tested: up to 0.15.2 the switch between files and size changed the rings' slices and shares, but
the figure in brackets beside each name stayed the number of files, and the panel "Why files were kept or
failed" had no size at all. Now the statistics route gives every reason the total size of its files (the
same files its list shows); by size the page draws that panel's bars, order and figures from the sizes,
with the file count in brackets, and each ring's brackets hold the size. By files everything reads as
before. Every name and size is made up. What each test checks is stated in its first line.
"""
import os
import time

import pytest

from vc import api, catalog

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()
TRAITS = {"codec": "HEVC", "container": "MKV", "resolution": "1080p", "range": "SDR", "audio_format": "AAC"}
BELOW = "Predicted saving 3.0% is below the 10% threshold; original kept"
HDR = "HDR is not converted (your setting); original kept"
FAILED = "Verification failed: frame count (made up)"
SIZES = {"Night Train/Episode 01.mkv": 700, "Night Train/Episode 02.mkv": 300, "Night Train/Episode 03.mkv": 200,
         "Harbour Lights/Part 1.mkv": 9000, "Harbour Lights/Part 2.mkv": 40, "Harbour Lights/Part 3.mkv": 5000}


def part(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


@pytest.fixture()
def library(client):
    """Six files: three small ones kept for a small saving, one large one kept as HDR, one small one failed, one converted."""
    c, media = client
    db, root = api.db, str(media)

    def record(name, outcome, reason=""):
        db._exec("INSERT INTO ledger(path, size, mtime, outcome, reason, version, checked) VALUES(?,?,?,?,?,?,?)",
                 (f"{root}/{name}", SIZES[name], 1.0, outcome, reason, "0.16.0", time.time()))

    db.catalog_put([{"path": f"{root}/{n}", "size": size, "mtime": 1.0, "traits": dict(TRAITS), "facts": {}} for n, size in SIZES.items()])
    for n in (1, 2, 3):
        record(f"Night Train/Episode {n:02d}.mkv", "kept", BELOW)
    record("Harbour Lights/Part 1.mkv", "kept", HDR)
    record("Harbour Lights/Part 2.mkv", "failed", FAILED)
    record("Harbour Lights/Part 3.mkv", "converted")
    catalog.forget_cache()
    yield c, root
    catalog.forget_cache()


def test_every_reason_carries_the_size_of_the_files_its_list_shows(library):
    """What it tests: a reason's `bytes` is the sum of the sizes of exactly the files that the bar's list holds."""
    c, root = library
    found = c.get("/api/statistics").json()
    got = {(r["status"], r["category"]): (r["files"], r["bytes"]) for r in found["reasons"]}
    assert got == {("skipped", "Saving below the minimum"): (3, 1200), ("skipped", "HDR left untouched"): (1, 9000), ("failed", "Verification failed"): (1, 40)}
    for r in found["reasons"]:
        want = {"status": "failed" if r["status"] == "failed" else "kept", "reason": r["category"], "since": found["since"], "limit": 100}
        files = c.get("/api/library/files", params=want).json()
        assert files["count"] == r["files"] and sum(f["size"] for f in files["files"]) == r["bytes"], r["category"]


def test_the_reasons_are_still_sent_most_files_first_and_a_folder_narrows_the_sizes_too(library):
    """What it tests: the route's own order is by files as before (the page sorts by size itself), and a chosen folder counts only its files' sizes."""
    c, root = library
    found = c.get("/api/statistics").json()["reasons"]
    assert [r["files"] for r in found] == sorted((r["files"] for r in found), reverse=True)
    inside = c.get("/api/statistics", params={"folder": f"{root}/Harbour Lights"}).json()["reasons"]
    assert {r["category"]: r["bytes"] for r in inside} == {"HDR left untouched": 9000, "Verification failed": 40}


def test_by_size_the_reasons_panel_is_drawn_from_the_sizes():
    """What it tests: with the switch on size the bar's length, the order and the leading figure are sizes, and the file count stands in brackets."""
    assert 'bySize = state.statsBy === "size"' in PAGE
    assert "value: bySize ? reasonSize(r) : r.files," in PAGE, "the bar's length follows the switch"
    assert "text: bySize ? `${bytes(reasonSize(r))} (${r.files.toLocaleString()})` : r.files.toLocaleString()" in PAGE, 'by size a bar reads like "9.0 KB (1)"'
    assert "if (bySize) reasons.sort((a, b) => b.value - a.value);" in PAGE, "by size the largest reason comes first"
    # The table behind the fold names the size beside the count.
    assert '"Size"' in PAGE[PAGE.index('h("div", { class: "label" }, "Why files were kept or failed")'):][:900]


def test_by_size_the_brackets_of_every_ring_hold_the_size():
    """What it tests: a ring's legend puts the part's size in the brackets when the page counts by size and the file count otherwise."""
    card = part("function ringCard(", "function barCard(")
    # Since 0.22.0 the figure stands in a column of its own beside the share, not in brackets, and a size has three figures
    # so that no line splits (the owner's pick); it still follows the switch, which is what this test holds.
    assert "const figure = (p) => (inSize ? bytes3(p.bytes) : p.files.toLocaleString());" in card
    assert 'h("span", { class: "pc" }, share(value(p), total)), h("span", { class: "sz" }, figure(p))' in card
    assert '(figureAs ? figureAs === "size" : sized) && parts.every((p) => p.bytes !== undefined)' in card, "a ring without sizes keeps the file count"
    # "Space saved by folder" is always drawn by saved size; its brackets follow the switch like the others.
    assert 'bySize ? "size" : "files"' in PAGE[PAGE.index('ringCard("Space saved by folder"'):][:900]
