"""The rings of the Statistics page: how the library is grouped.

What is tested: `catalog.library` groups the stored catalog rows (no file is opened) into the five
rings and the conversion states. The parts of a ring add up to the readable files; a chosen folder
and counting by size narrow the figures without moving a name to another colour; four names are
shown and the rest is "Other", while a single fifth name keeps its name; resolutions keep their
fixed order; every Dolby Vision kind is one part; a file whose header could not be read is counted
in the total and the states and left out of the other rings; and a file's state comes from the
record of analyzed files, with a queued or running conversion shown as waiting.
Every name and figure here is made up.
"""
from vc import catalog

ROOT = "/media"


def row(path, size=100, **traits):
    filled = {"codec": "HEVC", "container": "MKV", "resolution": "1080p", "range": "SDR", "audio_format": "AAC", **traits}
    return {"path": f"{ROOT}/{path}", "size": size, "mtime": 1.0, "traits": filled, "facts": {}}


def unread(path, size=100):
    return {"path": f"{ROOT}/{path}", "size": size, "mtime": 1.0, "traits": {}, "facts": {}}


def ring(found, name):
    return {p["name"]: (p["files"], p["bytes"], p["slot"]) for p in found["rings"][name]}


def test_the_parts_of_every_ring_add_up_to_the_readable_files():
    rows = [row("Shows/a/1.mkv", 10), row("Shows/a/2.mkv", 20, codec="H.264"), row("Films/b.mkv", 300, resolution="2160p", range="HDR10"),
            row("Films/c.mp4", 40, container="MP4", audio_format="AC-3"), unread("Films/broken.mkv", 5)]
    found = catalog.library(rows, {}, set(), [ROOT])
    assert found["files"] == 5 and found["bytes"] == 375 and found["unread"] == 1
    for name in ("codec", "container", "resolution", "range", "audio"):
        assert sum(p["files"] for p in found["rings"][name]) == 4, name
        assert sum(p["bytes"] for p in found["rings"][name]) == 370, name
    assert ring(found, "codec") == {"HEVC": (3, 350, 0), "H.264": (1, 20, 1)}, "most files first"
    assert found["folders"] == [f"{ROOT}/Films", f"{ROOT}/Shows"]


def test_a_chosen_folder_narrows_the_figures_and_keeps_every_name_in_its_place():
    rows = [row("Shows/a/1.mkv", 10), row("Shows/a/2.mkv", 20), row("Shows/a/3.mkv", 30, codec="H.264"), row("Films/b.mkv", 900, codec="H.264"),
            row("Films/c.mkv", 800, codec="MPEG-2")]
    whole = catalog.library(rows, {}, set(), [ROOT])
    films = catalog.library(rows, {}, set(), [ROOT], f"{ROOT}/Films")
    assert [p["name"] for p in whole["rings"]["codec"]] == [p["name"] for p in films["rings"]["codec"]] == ["H.264", "HEVC", "MPEG-2"]
    assert ring(films, "codec") == {"H.264": (1, 900, 0), "HEVC": (0, 0, 1), "MPEG-2": (1, 800, 2)}, "a name with nothing in the folder keeps its slot"
    assert films["files"] == 2 and films["bytes"] == 1700 and films["folders"] == whole["folders"], "the folder list is always the whole library"
    assert not catalog.under(f"{ROOT}/Films 2/x.mkv", f"{ROOT}/Films"), "a folder whose name only begins the same is another folder"


def test_four_names_are_shown_and_the_rest_is_other_but_a_single_fifth_name_keeps_its_name():
    def codecs(names):
        rows = [row(f"Shows/{name}/{n}.mkv", codec=name) for count, name in zip(range(len(names), 0, -1), names) for n in range(count)]
        return catalog.library(rows, {}, set(), [ROOT])["rings"]["codec"]
    five = codecs(["HEVC", "H.264", "MPEG-2", "AV1", "VC-1"])
    assert [(p["name"], p["slot"]) for p in five] == [("HEVC", 0), ("H.264", 1), ("MPEG-2", 2), ("AV1", 3), ("VC-1", "other")]
    six = codecs(["HEVC", "H.264", "MPEG-2", "AV1", "VC-1", "MPEG-4"])
    assert [(p["name"], p["files"], p["slot"]) for p in six] == [("HEVC", 6, 0), ("H.264", 5, 1), ("MPEG-2", 4, 2), ("AV1", 3, 3), ("Other", 3, "other")]


def test_resolutions_keep_their_order_and_dolby_vision_is_one_part():
    rows = [row("a.mkv", resolution="SD"), row("b.mkv", resolution="SD"), row("c.mkv", resolution="2160p", range="Dolby Vision with HDR10+"),
            row("d.mkv", resolution="720p", range="Dolby Vision"), row("e.mkv", resolution="1080p", range="HDR10")]
    found = catalog.library(rows, {}, set(), [ROOT])
    assert [p["name"] for p in found["rings"]["resolution"]] == ["2160p", "1080p", "720p", "SD"], "largest picture first, whatever the counts"
    assert ring(found, "range")["Dolby Vision"][0] == 2
    assert catalog.folder_of(f"{ROOT}/a.mkv", [ROOT]) == ROOT, "a file directly in a media folder belongs to that folder"
    assert catalog.folder_of("/elsewhere/a.mkv", [ROOT]) == ""


def test_a_files_state_comes_from_the_record_and_a_queued_conversion_is_waiting():
    rows = [row("Shows/1.mkv", 10), row("Shows/2.mkv", 20), row("Shows/3.mkv", 30), row("Shows/4.mkv", 40), unread("Shows/5.mkv", 50), row("Films/6.mkv", 60)]
    ledger = {f"{ROOT}/Shows/1.mkv": "kept", f"{ROOT}/Shows/2.mkv": "converted", f"{ROOT}/Shows/3.mkv": "failed", f"{ROOT}/Shows/5.mkv": "failed",
              f"{ROOT}/gone.mkv": "converted", f"{ROOT}/Films/6.mkv": "something new"}
    waiting = {f"{ROOT}/Shows/3.mkv", f"{ROOT}/Shows/4.mkv"}
    found = catalog.library(rows, ledger, waiting, [ROOT])
    status = {s["name"]: (s["files"], s["bytes"]) for s in found["status"]}
    assert status == {"new": (1, 60), "kept": (1, 10), "converted": (1, 20), "waiting": (2, 70), "failed": (0, 0), "damaged": (0, 0), "unreadable": (1, 50)}, \
        "a file queued again waits whatever its record says; a file that is gone is not counted; an unknown outcome counts as not looked at; " \
        "since 0.15.0 a file whose header cannot be read is Unreadable, whatever its record says"
    assert [s["name"] for s in found["status"]] == list(catalog.STATES)
    assert sum(s["files"] for s in found["status"]) == found["files"] == 6, "an unreadable file has a state too"
