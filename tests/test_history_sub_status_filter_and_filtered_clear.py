"""History has a second filter, by warning or reason, and can clear only the entries its filters show.

What is tested: beside the status, History can be narrowed to the entries that carry one warning ("Sampling
method fell back") or have one reason ("HDR left untouched"). The choices offered are the ones that occur
for the chosen name and status, each with its count, and the filter works over the whole list, not the page.
"Clear these N" deletes exactly the entries the filters show, on every page, and nothing else. Every HDR
kind is one reason. A database from an older version gets the reasons of its finished entries at its first
start. The file names are made up. What each test checks is stated in its first line.
"""
import sqlite3

import pytest

from vc import learn
from vc.db import Database

HDR = "{} source; HDR is not converted, because the quality measure is not proven for HDR. Original kept"
FELL_BACK = {"warnings": [{"kind": "sampling_fallback", "label": "Sampling method fell back", "text": "made up"}]}


MEDIA = {}   # the folder the made-up files of the running test lie in


def finish(db, path, status, message="", detail=None, kind="convert"):
    file = MEDIA["root"] / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"x" * 100)
    job_id = db.add_job(str(file), force=True, kind=kind)
    db.update_job(job_id, status=status, message=message, detail=detail or {}, finished=1000.0 + job_id)
    return job_id


@pytest.fixture(autouse=True)
def media(tmp_path):
    MEDIA["root"] = tmp_path / "media"
    yield
    MEDIA.clear()


@pytest.fixture()
def history(client):
    """Twelve finished entries: four HDR kinds kept, two kept on size (one with a fallback warning), two converted (one with the warning), one failed, one gone, two checks."""
    from vc import api
    client, db = client[0], api.db
    for n, kind in enumerate(("HDR10", "HDR10+", "HLG", "Dolby Vision")):
        finish(db, f"Night Train/Episode 0{n + 1}.mkv", "skipped", HDR.format(kind))
    finish(db, "Night Train/Episode 05.mkv", "skipped", "Predicted saving 4.0% is below the 10% threshold; original kept", FELL_BACK)
    finish(db, "Harbour Lights/Episode 01.mkv", "skipped", "No setting that meets the quality target would save 10% or more; original kept")
    finish(db, "Harbour Lights/Episode 02.mkv", "done", "Verified, 40% smaller", FELL_BACK)
    finish(db, "Harbour Lights/Episode 03.mkv", "done", "Verified, 35% smaller")
    finish(db, "Harbour Lights/Episode 04.mkv", "failed", "Verification failed: frame count (made up)")
    finish(db, "Harbour Lights/Episode 05.mkv", "failed", "Source file no longer exists: it was deleted, moved or renamed before or during its turn")
    finish(db, "Harbour Lights/Episode 06.mkv", "done", "Unreadable: no video stream found", {"health": {"verdict": "unreadable"}}, kind="check")
    finish(db, "Harbour Lights/Episode 07.mkv", "done", "Healthy", {"health": {"verdict": "healthy"}}, kind="check")
    finish(db, "Harbour Lights/Episode 08.mkv", "queued")   # still waiting: never part of History
    return client, db


def page(client, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return client.get(f"/api/jobs?view=history&paged=1&limit=5&{query}").json()


def test_every_hdr_kind_is_one_reason():
    """What it tests: HDR10, HDR10+, HLG and Dolby Vision sources all give the reason "HDR left untouched"; an unlabelled one keeps its own."""
    for kind in ("HDR10", "HDR10+", "HLG", "Dolby Vision", "HDR"):
        assert learn.reason({"status": "skipped", "kind": "convert", "message": HDR.format(kind)}) == "HDR left untouched"
    assert learn.categorize("skipped", "10-bit 2160p video labelled BT.2020 without a transfer label: it may be HDR that is not labelled") == "Possibly HDR without a label"


def test_reasons_of_checks_cancelled_and_copied_entries():
    """What it tests: a check's reason is its verdict, a cancelled job's "Cancelled", a video copy and a restored original have their own, and messages that had no category now have one."""
    assert learn.reason({"status": "done", "kind": "check", "detail": {"health": {"verdict": "damaged"}}}) == "Damaged"
    assert learn.reason({"status": "cancelled", "kind": "convert"}) == "Cancelled"
    assert learn.reason({"status": "done", "kind": "convert", "detail": {"result": {"video": "copied"}}}) == "Converted (video copied)"
    assert learn.reason({"status": "done", "kind": "convert", "detail": {"restored": True}}) == "Original restored"
    assert learn.reason({"status": "done", "kind": "convert", "detail": {}}) == "Converted"
    later = "More samples showed that q 27 would miss the quality target. The setting that meets it (q 25) is predicted to save 3.0%, below the 10% threshold; original kept"
    assert learn.categorize("skipped", later) == "Saving below the minimum"
    assert learn.categorize("skipped", "Cannot be written to a Matroska file as it is: a made-up track. Original kept.") == "Cannot be written to Matroska"


def test_the_choices_are_what_occurs_with_counts(history):
    """What it tests: with no filter the answer lists one warning (2 entries) and every reason present with its count, most frequent first; waiting files are not counted."""
    client, _ = history
    found = page(client)
    assert found["total"] == found["all"] == 12
    assert found["subs"]["warnings"] == [{"key": "w:sampling_fallback", "label": "Sampling method fell back", "count": 2}]
    reasons = {r["label"]: r["count"] for r in found["subs"]["reasons"]}
    assert reasons == {"HDR left untouched": 4, "Saving below the minimum": 2, "Converted": 2, "Verification failed": 1, "Source file gone": 1,
                       "Unreadable": 1, "Healthy": 1}
    assert found["subs"]["reasons"][0] == {"key": "r:HDR left untouched", "label": "HDR left untouched", "count": 4}


def test_the_choices_follow_the_status_and_the_name(history):
    """What it tests: for "Kept original" only the kept reasons and the one kept entry with the warning are offered; a name narrows them further."""
    client, _ = history
    kept = page(client, status="skipped")["subs"]
    assert {r["label"]: r["count"] for r in kept["reasons"]} == {"HDR left untouched": 4, "Saving below the minimum": 2}
    assert kept["warnings"] == [{"key": "w:sampling_fallback", "label": "Sampling method fell back", "count": 1}]
    named = page(client, name="Harbour")["subs"]
    assert "HDR left untouched" not in {r["label"] for r in named["reasons"]} and named["warnings"][0]["count"] == 1


def test_a_warning_filter_keeps_the_main_status_and_spans_all_pages(history):
    """What it tests: the warning filter gives the kept and the converted entry that carry it; a reason filter gives its four entries although a page holds five; "all" stays the whole list."""
    client, _ = history
    warned = page(client, sub="w:sampling_fallback")
    assert warned["total"] == 2 and warned["all"] == 12 and {j["status"] for j in warned["items"]} == {"skipped", "done"}
    hdr = page(client, sub="r:HDR left untouched")
    assert hdr["total"] == 4 and all("HDR is not converted" in j["message"] for j in hdr["items"])
    both = page(client, status="done", sub="w:sampling_fallback")
    assert both["total"] == 1 and both["items"][0]["path"].endswith("Harbour Lights/Episode 02.mkv")
    assert page(client, sub="w:sampling")["total"] == 0, "a part of a kind's name matches nothing"
    assert client.get("/api/jobs?view=history&paged=1&sub=nonsense").status_code == 400


def test_clear_these_removes_only_what_the_filters_show(history):
    """What it tests: clearing by the HDR reason deletes those four entries and leaves the other eight and the waiting file; the answer says how many."""
    client, db = history
    done = client.post("/api/jobs/clear?which=history&sub=r:HDR left untouched")
    assert done.status_code == 200 and done.json() == {"deleted": 4}
    left = page(client)
    assert left["total"] == 8 and "HDR left untouched" not in {r["label"] for r in left["subs"]["reasons"]}
    assert db.count_jobs(["queued"]) == 1
    assert client.post("/api/jobs/clear?which=history&name=Harbour&status=failed").json() == {"deleted": 2}
    assert page(client)["total"] == 6
    assert client.post("/api/jobs/clear?which=history&sub=w:sampling_fallback").json() == {"deleted": 2}
    assert page(client)["total"] == 4


def test_a_filtered_clear_is_refused_for_the_queue_and_for_wrong_filters(history):
    """What it tests: the waiting files cannot be cleared by filter (400), a wrong status or filter is refused (400), and nothing was deleted by the refused requests."""
    client, _ = history
    assert client.post("/api/jobs/clear?which=queued&name=Harbour").status_code == 400
    assert client.post("/api/jobs/clear?which=history&status=queued").status_code == 400
    assert client.post("/api/jobs/clear?which=history&sub=x:y").status_code == 400
    assert page(client)["total"] == 12


def test_clear_history_without_a_filter_still_clears_everything(history):
    """What it tests: the plain "Clear history" request removes all twelve entries and keeps the waiting file."""
    client, db = history
    assert client.post("/api/jobs/clear?which=history").json() == {"deleted": 12}
    assert page(client)["total"] == 0 and db.count_jobs(["queued"]) == 1


def test_an_older_database_gets_its_reasons_at_the_first_start(tmp_path):
    """What it tests: finished entries written without reason and warnings (as by 0.14.0) have both after the database is opened again; a waiting file has none."""
    path = str(tmp_path / "old.db")
    db = Database(path)
    kept = finish(db, "Night Train/Episode 01.mkv", "skipped", HDR.format("HDR10"), FELL_BACK)
    (MEDIA["root"] / "Night Train" / "Episode 02.mkv").write_bytes(b"x")
    waiting = db.add_job(str(MEDIA["root"] / "Night Train" / "Episode 02.mkv"), force=True)
    raw = sqlite3.connect(path)
    raw.execute("UPDATE jobs SET reason=NULL, warned=NULL")
    raw.commit()
    raw.close()
    again = Database(path)
    rows = {r["id"]: (r["reason"], r["warned"]) for r in again._exec("SELECT id, reason, warned FROM jobs").fetchall()}
    assert rows[kept] == ("HDR left untouched", ",sampling_fallback,") and rows[waiting] == (None, None)


def test_a_kept_file_lists_its_best_sample_score(history):
    """What it tests: a kept entry with scored samples and no chosen setting carries "sample_best" in the list; one with no samples carries none."""
    client, db = history
    finish(db, "Night Train/Episode 09.mkv", "skipped", "No setting that meets the quality target would save 10% or more; original kept",
           {"search": [{"trials": [{"q": 27, "vmaf": 93.4}, {"q": 25, "vmaf": 95.81}]}, {"error": ["made up"]}]})
    items = {"/".join(j["path"].split("/")[-2:]): j for j in client.get("/api/jobs?view=history&limit=50").json()}
    assert items["Night Train/Episode 09.mkv"]["detail"]["sample_best"] == 95.81
    assert "sample_best" not in items["Night Train/Episode 01.mkv"]["detail"]
