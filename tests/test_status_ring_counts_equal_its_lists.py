"""The Status ring of the Statistics page and the lists it opens say the same numbers.

What is tested: the ring "Conversions" is now "Status" and has the parts Damaged and Unreadable beside
Failed. A library file is counted once, by what was found out about it last. The ring and the list a part
opens are worked out by one rule from one reading of the library, so every part's count equals the length
of its list; a file that was deleted leaves both at the next scan (the old Health checks ring went on
counting it, while its list did not show it); and the note "N could not be read" is the Unreadable part.
Also here: the scan runs hourly. Every name and figure is made up. What each test checks is stated in its
first line.
"""
import pytest

from vc import catalog, config, files
from vc.db import Database

ROOT = "/media"
TRAITS = {"codec": "HEVC", "container": "MKV", "resolution": "1080p", "range": "SDR", "audio_format": "AAC"}


def row(name, read=True, size=100):
    return {"path": f"{ROOT}/Shows/{name}", "size": size, "mtime": 1.0, "traits": dict(TRAITS) if read else {}, "facts": {}}


def entry(outcome, reason="", checked=100.0):
    return {"outcome": outcome, "reason": reason, "checked": checked}


def test_one_state_per_file_by_what_was_found_out_last():
    """What it tests: the rule itself, case by case: waiting first, an unreadable header next, then the newer of health verdict and conversion record."""
    state, r = catalog.state_of, row("a.mkv")
    assert state(r, None, set()) == "new"
    assert state(r, entry("converted"), {r["path"]}) == "waiting"
    assert state(row("b.mkv", read=False), entry("kept"), set()) == "unreadable", "a header the scan cannot read now"
    assert state(r, entry("kept"), set()) == "kept" and state(r, entry("converted"), set()) == "converted" and state(r, entry("failed"), set()) == "failed"
    assert state(r, None, set(), ("damaged", 50.0)) == "damaged" and state(r, None, set(), ("unreadable", 50.0)) == "unreadable"
    assert state(r, None, set(), ("healthy", 50.0)) == "new" and state(r, entry("kept"), set(), ("repairable", 500.0)) == "kept"
    assert state(r, entry("kept", checked=100.0), set(), ("damaged", 200.0)) == "damaged", "the check is newer than the record"
    assert state(r, entry("converted", checked=300.0), set(), ("damaged", 200.0)) == "converted", "the conversion is newer than the check"
    assert state(r, entry("kept", "Source is damaged; original kept so the damage is not encoded into a new file."), set()) == "damaged"
    assert state(r, "converted", set()) == "converted", "an outcome alone is taken as it is"


@pytest.fixture()
def library(tmp_path, monkeypatch):
    """Nine files: new, waiting, kept, converted, failed, damaged by a check, kept as damaged, unreadable by a check, unreadable in the scan."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "MEDIA_ROOTS", [ROOT])
    catalog.forget_cache()
    db = Database()
    names = ["new.mkv", "waiting.mkv", "kept.mkv", "converted.mkv", "failed.mkv", "check-damaged.mkv", "kept-damaged.mkv", "check-unreadable.mkv"]
    db.catalog_put([row(n) for n in names] + [row("scan-unreadable.mkv", read=False)])
    path = lambda n: f"{ROOT}/Shows/{n}"
    record = lambda name, outcome, reason="": db._exec(  # noqa: E731  (ledger_put reads the file itself, and these files are only names)
        "INSERT INTO ledger(path, size, mtime, outcome, reason, version, checked) VALUES(?,?,?,?,?,?,?)", (path(name), 1, 1.0, outcome, reason, "0.15.0", 1000.0))
    record("kept.mkv", "kept", "Predicted saving 3.0% is below the 10% threshold; original kept")
    record("converted.mkv", "converted")
    record("failed.mkv", "failed", "Verification failed: frame count (made up)")
    record("kept-damaged.mkv", "kept", "Source is damaged; original kept so the damage is not encoded into a new file. Made up.")
    for name, verdict in (("check-damaged.mkv", "damaged"), ("check-unreadable.mkv", "unreadable"), ("new.mkv", "healthy")):
        db.add_outcome(finished=5_000_000_000.0, kind="check", status="done", category=verdict, root=ROOT, path=path(name))
    monkeypatch.setattr(db, "waiting_paths", lambda: {path("waiting.mkv")})
    yield db
    catalog.forget_cache()


def counts(db):
    return {s["name"]: s["files"] for s in catalog.summary(db)["status"]}


def listed(db, **want):
    return files.listing(files.snapshot(db), files.clean(want))


def test_every_part_of_the_ring_equals_the_length_of_its_list(library):
    """What it tests: for each of the seven states the ring's count is the number of files its list shows, and the parts add up to the library."""
    ring = counts(library)
    assert ring == {"new": 1, "kept": 1, "converted": 1, "waiting": 1, "failed": 1, "damaged": 2, "unreadable": 2}
    for state, n in ring.items():
        assert listed(library, status=state)["count"] == n, state
    assert sum(ring.values()) == catalog.summary(library)["files"] == listed(library)["count"] == 9


def test_could_not_be_read_is_the_unreadable_part(library):
    """What it tests: the note's number is the Unreadable part's count, and its list names both the file the scan and the file a check could not read."""
    found = catalog.summary(library)
    assert found["unread"] == counts(library)["unreadable"] == 2
    assert {f["name"] for f in listed(library, status="unreadable")["files"]} == {"scan-unreadable.mkv", "check-unreadable.mkv"}
    assert {f["name"] for f in listed(library, status="damaged")["files"]} == {"check-damaged.mkv", "kept-damaged.mkv"}


def test_a_deleted_file_leaves_the_ring_and_the_list_together(library):
    """What it tests: once the scan no longer finds the unreadable file, the part reads one less and so does its list, although the old check result is still on record."""
    library.catalog_forget([f"{ROOT}/Shows/check-unreadable.mkv"])
    catalog.forget_cache()
    assert counts(library)["unreadable"] == 1 == listed(library, status="unreadable")["count"]
    assert any(r["path"].endswith("check-unreadable.mkv") for r in library.outcomes(0.0, "check")), "the result itself is kept"
    assert catalog.summary(library)["files"] == 8


def test_the_list_offers_the_new_states_and_keeps_the_health_filter(library):
    """What it tests: Damaged and Unreadable are states the list can be asked for; the health verdicts remain a filter of their own."""
    assert files.STATES[-2:] == ("damaged", "unreadable")
    assert files.clean({"status": "damaged"}) == {"status": "damaged"} and files.clean({"status": "nonsense"}) == {}
    assert listed(library, health="healthy")["count"] == 1 and listed(library, health="damaged")["count"] == 1
    assert files.choices(files.snapshot(library))["health"] == ["healthy", "damaged", "unreadable"]


def test_the_library_is_scanned_every_hour(library, monkeypatch):
    """What it tests: a scan is due an hour after the last one, not before, and not in the first minutes after a start."""
    assert catalog.SCAN_EVERY == 3600
    monkeypatch.setattr(catalog, "_started", 0.0)
    library.set_meta("library_scanned_at", 10_000.0)
    assert not catalog.due(library, now=10_000.0 + 3599) and catalog.due(library, now=10_000.0 + 3600)
    monkeypatch.setattr(catalog, "_started", 13_500.0)
    assert not catalog.due(library, now=13_700.0), "a restart is not a scan"
