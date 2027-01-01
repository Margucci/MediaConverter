"""Good is green, a warning is yellow, an error is red: an original kept for a good reason is shown in green.

What is tested: the owner's colour rule for every status the app shows as text. "Kept original" used
to be yellow whatever the reason. A file kept because the settings ask for it, or because nothing is
to be gained (the saving is below the minimum, it is already converted, it is HDR and left untouched),
is a good result and is now green: a green square, since the check mark stays with conversions. A
file kept because of something the app cannot handle (a damaged source, an interlaced picture, a
reason the list does not know) stays yellow. Failures stay red. One list on the server decides
(learn.KEPT_AS_INTENDED); jobs, library rows, the file list and the reasons panel all read it. The
Statistics rings keep their own colours, by the owner's choice. The System page's notices about a
limit the app works within are warnings, and only what stops the work is red. The file names are
made up. What each test checks is stated in its first line.
"""
import os

import pytest

from vc import files, learn
from vc.db import Database

ROOT = os.path.dirname(os.path.dirname(__file__))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
CSS = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()

GOOD = {
    "Already converted by MediaConverter 0.16.0": "Already converted by this app",
    "HDR10 source; HDR is not converted, because the quality measure is not proven for HDR. Original kept": "HDR left untouched",
    "Source is AV1, which is already more efficient than HEVC": "Already AV1",
    "Source is already HEVC": "Already the target codec (by setting)",
    "Shorter than 20 seconds": "Too short",
    "Predicted saving 4.0% is below the 10% threshold; original kept": "Saving below the minimum",
    "No setting that meets the quality target would save 10% or more; original kept": "Saving below the minimum",
    "The encoded file saves 6.0%, below the 10% threshold; original kept": "Saving below the minimum",
    "Output that meets the quality target is not smaller than the source; original kept": "Output not smaller than the source",
}
WARNING = {
    "Source is damaged; original kept so the damage is not encoded into a new file. 3 errors": "Damaged source",
    "10-bit 2160p video labelled BT.2020 without a transfer label: it may be HDR that is not labelled, so it is left alone": "Possibly HDR without a label",
    "Interlaced video is not supported yet": "Interlaced video",
    "12-bit video is not supported": "Unsupported bit depth",
    "File has more than one video stream; original kept so none is dropped": "More than one video stream",
    "Cannot be written to a Matroska file as it is: track 3. Original kept.": "Cannot be written to Matroska",
    "The source's own picture times step back at 2 places (0:00:41, 0:01:37), as where a recording was joined. A conversion cannot keep "
    "every picture at its time in such a file, so the original is kept": "Picture times step back in the source",
    "The picture size could not be read from the file (it states 0x0), so it cannot be converted; original kept": "Other",
}
# Decided as warnings: a new kept reason must be added to one of the two lists, here and in learn.
WARNING_LABELS = {"Possibly HDR without a label", "Interlaced video", "Unsupported bit depth", "More than one video stream", "RGB video",
                  "Damaged source", "Cannot be written to Matroska", "Picture times step back in the source"}


@pytest.fixture()
def db(tmp_path):
    return Database(str(tmp_path / "jobs.db")), tmp_path


def finish(db, folder, name, status, message):
    file = folder / name
    file.write_bytes(b"x" * 100)
    job_id = db.add_job(str(file), force=True)
    db.update_job(job_id, status=status, message=message, detail={}, finished=2000.0 + job_id)
    return db.get_job(job_id)


def test_every_kept_reason_is_decided_as_good_or_as_a_warning():
    """What it tests: each kept reason the app knows is on exactly one side, so a new one cannot turn green, or stay yellow, by accident."""
    kept = {label for status, _, label in learn.CATEGORIES if status == "skipped"}
    assert learn.KEPT_AS_INTENDED <= kept, "every good reason is a reason the app can give"
    assert kept - learn.KEPT_AS_INTENDED == WARNING_LABELS
    assert not learn.kept_as_intended("Other") and not learn.kept_as_intended(""), "a reason nobody named is a warning"


@pytest.mark.parametrize("message,reason", list(GOOD.items()))
def test_a_file_kept_for_a_good_reason_is_marked_good(db, message, reason):
    """What it tests: the job's reason is the expected one and the job says it was kept as intended."""
    db, folder = db
    job = finish(db, folder, "Night Train.mkv", "skipped", message)
    assert (job["reason"], job["kept_ok"]) == (reason, True)


@pytest.mark.parametrize("message,reason", list(WARNING.items()))
def test_a_file_kept_for_a_reason_to_look_at_stays_a_warning(db, message, reason):
    """What it tests: damaged, unsupported and unnamed reasons are not marked good."""
    db, folder = db
    job = finish(db, folder, "Harbour Lights.mkv", "skipped", message)
    assert (job["reason"], job["kept_ok"]) == (reason, False)


def test_only_kept_jobs_carry_the_mark(db):
    """What it tests: converted and failed jobs have no such mark; their colours are green and red as before."""
    db, folder = db
    assert "kept_ok" not in finish(db, folder, "Episode 01.mkv", "done", "Verified, 40% smaller")
    assert "kept_ok" not in finish(db, folder, "Episode 02.mkv", "failed", "Verification failed: frame count (made up)")


def test_library_rows_and_the_reasons_panel_read_the_same_list(db):
    """What it tests: the folder view's record carries the reason the mark is worked out from, and the reasons panel marks each kept bar good or not."""
    db, folder = db
    good, bad = folder / "Episode 03.mkv", folder / "Episode 04.mkv"
    for file, message in ((good, "Shorter than 20 seconds"), (bad, "Interlaced video is not supported yet")):
        file.write_bytes(b"x" * 100)
        db.ledger_put(str(file), "kept", message)
    states = db.folder_states([str(good), str(bad)])
    assert learn.kept_as_intended(learn.categorize("skipped", states[str(good)]["reason"]))
    assert not learn.kept_as_intended(learn.categorize("skipped", states[str(bad)]["reason"]))
    snap = files._build({"rows": [{"path": str(good), "size": 5, "traits": {"codec": "h264"}}, {"path": str(bad), "size": 7, "traits": {"codec": "h264"}}],
                         "ledger": {str(good): {"outcome": "kept", "reason": "Shorter than 20 seconds", "checked": 1.0},
                                    str(bad): {"outcome": "kept", "reason": "Interlaced video is not supported yet", "checked": 1.0}},
                         "waiting": set(), "verdicts": {}})
    assert {r["category"]: r["good"] for r in files.reasons(snap)} == {"Too short": True, "Interlaced video": False}
    listed = {f["name"]: (f["status"], f["kept_ok"]) for f in files.listing(snap, files.clean({}))["files"]}
    assert listed == {"Episode 03.mkv": ("kept", True), "Episode 04.mkv": ("kept", False)}, "the file list sends the mark to the page"


def test_the_page_draws_good_in_green_a_warning_in_yellow_and_a_failure_in_red():
    """What it tests: the status cell, the details' reason box, the Library row, the file list and the reasons bars each pick their colour from the mark."""
    assert 'h("span", { class: "st " + (job.kept_ok ? "kept" : "skip") }, "■ Kept original")' in PAGE, "a square, never the check mark"
    assert '"✓ Kept' not in PAGE
    assert '(job.status === "failed" ? "bad" : job.kept_ok ? "good" : "kept")' in PAGE
    assert '(e.kept_ok ? "kept" : FILE_STATE[e.status][0])' in PAGE
    assert '"fstate " + f.status + (f.kept_ok ? " good" : "")' in PAGE
    assert 'r.status === "failed" ? "var(--bad)" : r.good ? "var(--ok)" : "var(--warn)"' in PAGE
    assert ".st.ok{color:var(--ok)}.st.bad{color:var(--bad)}" in CSS and ".st.skip{color:var(--warn)}.st.kept{color:var(--ok)}" in CSS
    assert ".reason.bad{border-left-color:var(--bad)}.reason.good{border-left-color:var(--ok)}" in CSS
    assert ".fstate.kept{color:var(--warn)}.fstate.kept.good{color:var(--ok)}" in CSS


def test_a_limit_on_the_system_page_is_a_warning_and_a_stop_is_red():
    """What it tests: the notices about the container's CPU limit, GPU decoding and the audio metric are yellow; no quality measurement at all stays red."""
    notices = PAGE.split("const systemNotices = (s, sys) => [")[1].split("].filter(Boolean);")[0]
    lines = [line for line in notices.splitlines() if "class:" in line]
    assert len(lines) == 4
    look = {("libvmaf" if "libvmaf" in line else "limit"): [] for line in lines}
    for line in lines:
        look["libvmaf" if "without libvmaf" in line else "limit"].append('class: "st bad"' in line)
    assert look == {"libvmaf": [True], "limit": [False, False, False]}
    assert notices.count('class: "st skip"') == 3
