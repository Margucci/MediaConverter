"""Import lists: test profiles whose verified outputs are kept in the output folder, to be looked at by hand.

What is tested: "keep" is accepted only on a full-depth profile; the Library's "Import list" keeps
the outputs whether or not the text says so; the preview says where they go and refuses a folder
that cannot take them; a kept output lands in a folder named after the list, under the same
folders as its file has in the library, and nowhere else whatever the list is called; the source,
the record of analyzed files and Statistics are left alone; a kept test is encoded as a conversion
would encode it; and an output a conversion would not have kept is marked. One test runs a whole
import with the CPU encoder. Every name in here is made up. What each test checks is stated in
its first line.
"""
import json
import os
import shutil
import subprocess
import threading

import pytest

from test_auth import member
from vc import config, hardware, pipeline, testprofile
from vc.pipeline import Pipeline, temp_name
from vc.tools import FFMPEG


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """24 seconds of test picture with sound."""
    path = tmp_path_factory.mktemp("list") / "clip.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=24", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=24", "-c:v", "libx264", "-preset", "veryfast", "-b:v", "3M", "-c:a", "aac", str(path)], check=True)
    return path


@pytest.fixture()
def library(client, clip, tmp_path):
    """The signed-in admin, a media folder with two files, and an output folder set in Settings."""
    c, media = client
    paths = {}
    for name in ("Films/Harbour Lights (1998)/Harbour Lights.mkv", "Shows/Night Train/Night Train S01E01.mkv"):
        target = media / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(clip, target)
        paths[target.stem] = str(target)
    out = tmp_path / "out"
    out.mkdir()
    assert c.put("/api/settings", json={"output_dir": str(out)}).status_code == 200
    return c, media, paths, out


def listed(paths, **parts) -> str:
    return json.dumps({"format": 1, "name": "Library sample 1", "goal": "Outputs to look at by hand", "depth": "full",
                       "media": [{"path": p} for p in paths], **parts})


def preview(c, text, keep=False):
    res = c.post("/api/tests/profile/preview", json={"text": text, "keep": keep})
    assert res.status_code == 200, res.text
    return res.json()


def test_keep_is_part_of_the_format_and_needs_full_depth():
    """What it tests: "keep": true parses on a full profile, is off when left out, and is refused on a samples profile or as anything but true or false."""
    media = ["/media/a.mkv"]
    assert testprofile.parse(listed(media, keep=True))["keep"] is True
    assert testprofile.parse(listed(media))["keep"] is False
    with pytest.raises(testprofile.ProfileError, match="depth"):
        testprofile.parse(listed(media, keep=True, depth="samples"))
    for bad in ("yes", 1, "true"):
        with pytest.raises(testprofile.ProfileError, match="true or false"):
            testprofile.parse(listed(media, keep=bad))


def test_the_preview_says_where_the_outputs_go(library):
    """What it tests: with "keep" the preview names the folder, made of the output folder and the list's name; without it nothing is kept."""
    c, media, paths, out = library
    plain = preview(c, listed(paths.values()))
    assert plain["keep"] is None
    kept = preview(c, listed(paths.values(), keep=True))
    assert kept["keep"]["folder"] == str(out / "Library sample 1") and kept["keep"]["problem"] == "" and kept["tests"] == 2
    assert kept["keep"]["needed"] == sum(os.path.getsize(p) for p in paths.values())
    assert not os.listdir(out), "a preview writes nothing"


def test_the_library_button_keeps_outputs_whatever_the_text_says(library):
    """What it tests: the "keep" flag of the request (Library > Import list) acts like "keep": true, and needs full depth like it."""
    c, media, paths, out = library
    assert preview(c, listed(paths.values()), keep=True)["keep"]["folder"] == str(out / "Library sample 1")
    res = c.post("/api/tests/profile/preview", json={"text": listed(paths.values(), depth="samples"), "keep": True})
    assert res.status_code == 400 and "depth" in res.json()["detail"]


def test_a_folder_that_cannot_take_the_outputs_stops_the_import(library, tmp_path):
    """What it tests: a missing output folder, or one that is the library or above it, is named in the preview and nothing is queued."""
    c, media, paths, out = library
    text = listed(paths.values(), keep=True)
    from vc import api
    for folder, words in ((str(tmp_path / "gone"), "does not exist"), (str(media), "media folder"), (str(tmp_path), "media folder")):
        saved = c.put("/api/settings", json={"output_dir": folder})
        if words == "media folder":  # since 0.12.0 Settings does not save a media folder as the output folder
            assert saved.status_code == 400 and words in saved.json()["detail"]
            api.db.update_settings({"output_dir": folder})  # as it could arrive from an imported settings file
        else:
            assert saved.status_code == 200
        assert words in preview(c, text)["keep"]["problem"], folder
        res = c.post("/api/tests/profile/queue", json={"text": text})
        assert res.status_code == 400 and words in res.json()["detail"]
    assert api.db.list_jobs(kind="test") == []
    assert c.put("/api/settings", json={"output_dir": str(out)}).status_code == 200
    assert testprofile.folder_problem(str(media / "Films" / "converted")) != "", "a folder that does not exist yet"
    (media / "converted").mkdir()
    assert testprofile.folder_problem(str(media / "converted")) == "", "a folder inside the library is no danger: outputs get a folder of their own in it"


def test_too_little_room_is_a_warning_not_a_refusal(library, monkeypatch):
    """What it tests: less free space than the sources' total size is said in the preview; the import still goes ahead."""
    c, media, paths, out = library
    monkeypatch.setattr(testprofile.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10**6, 10**6 - 1000, 1000))
    found = preview(c, listed(paths.values(), keep=True))["keep"]
    assert found["problem"] == "" and "0.0 GB free" in found["warning"] and found["free"] == 1000
    assert c.post("/api/tests/profile/queue", json={"text": listed(paths.values(), keep=True)}).status_code == 200


def test_only_an_admin_imports_a_list(library):
    """What it tests: the keep flag opens nothing: an operator and a viewer are refused as for any profile."""
    c, media, paths, out = library
    for name, role in (("runner", "operator"), ("watcher", "viewer")):
        who = member(c, name, role)
        for route in ("preview", "queue"):
            assert who.post(f"/api/tests/profile/{route}", json={"text": listed(paths.values()), "keep": True}).status_code == 403


@pytest.mark.parametrize("name, folder", [("Library sample 1", "Library sample 1"), ("../../etc", "_.._etc"), ("..", "import list"),
                                           ("a/b\\c:d", "a_b_c_d"), (" .hidden. ", "hidden"), ("", "import list"), ("x" * 200, "x" * 80)])
def test_a_list_name_becomes_one_safe_folder_name(name, folder):
    """What it tests: separators and dots that lead out of a folder never survive; an empty result gets a plain name."""
    assert testprofile.folder_name(name, "import list") == folder
    assert os.sep not in testprofile.folder_name(name, "import list")


def job_for(db, src, root, options):
    job_id = db.add_job(str(src), root=str(root), options={"test_depth": "full", **options}, kind="test")
    return job_id, db.claim_next()


def test_the_place_of_a_kept_output(library):
    """What it tests: <output folder>/<list name>[/<run label>]/<the file's folders in the library>/<name>.mkv, and always inside the output folder."""
    c, media, paths, out = library
    from vc import api
    db = api.db
    cases = [({"test_keep": True, "test_profile": "Library sample 1"}, out / "Library sample 1" / "Films" / "Harbour Lights (1998)" / "Harbour Lights.mkv"),
             ({"test_keep": True, "test_profile": "Preset check", "test_run": "p5 / slow"}, out / "Preset check" / "p5 _ slow" / "Films" / "Harbour Lights (1998)" / "Harbour Lights.mkv"),
             ({"test_keep": True, "test_profile": "../../../etc", "test_run": ".."}, out / "_.._.._etc" / "run" / "Films" / "Harbour Lights (1998)" / "Harbour Lights.mkv")]
    for options, expected in cases:
        job_id, job = job_for(db, paths["Harbour Lights"], media, options)
        p = Pipeline(db, job, db.settings(), None)
        assert p.keep and not p.measuring, "kept outputs are encoded as a conversion would encode them"
        assert p._destination() == str(expected)
        assert os.path.realpath(p._destination()).startswith(os.path.realpath(out) + os.sep)
        db._exec("DELETE FROM jobs")
    job_id, job = job_for(db, paths["Harbour Lights"], media, {})
    p = Pipeline(db, job, db.settings(), None)
    assert not p.keep and p.measuring and p._destination().startswith(config.TEMP_DIR), "an ordinary test still writes to scratch space only"
    job_id, job = job_for(db, paths["Night Train S01E01"], media, {"test_keep": True, "test_depth": "samples", "test_profile": "x"})
    assert not Pipeline(db, job, db.settings(), None).keep, "a samples test makes no output to keep"


def test_an_output_a_conversion_would_not_have_kept_is_marked(library):
    """What it tests: a kept output that saves less than the minimum, or is larger than its source, is kept and says what a conversion would have done."""
    c, media, paths, out = library
    from types import SimpleNamespace as NS
    from vc import api
    from vc.encoders import Candidate
    from vc.probe import probe
    db = api.db
    src = paths["Harbour Lights"]
    size = os.path.getsize(src)
    for out_size, words in ((int(size * 0.97), "skipped this file: the saving is below the 5% minimum"),
                            (size + 10, "kept the original: the output is not smaller than the source"), (int(size * 0.5), "")):
        db._exec("DELETE FROM jobs")
        job_id, job = job_for(db, src, media, {"test_keep": True, "test_profile": "Library sample 1"})
        p = Pipeline(db, job, {**db.settings(), "min_savings_pct": 5}, None)
        dest = p._destination()
        p.temp_out = p._temp_path(dest)
        with open(p.temp_out, "wb") as fh:
            fh.write(b"x" * 100)
        p._finish_test(probe(src), out_size, Candidate("libx265", "medium"), 24.0, NS(mean=96.5, p1=93.0))
        done = db.get_job(job_id)
        assert done["status"] == "done" and done["output_path"] == dest and os.path.getsize(dest) == 100
        assert "Output kept" in done["message"] and done["detail"]["result"]["kept"] == dest
        assert done["detail"]["result"].get("a_conversion_would_have", "") == words and (words in done["message"])
        assert not os.path.exists(temp_name(dest)) and os.path.getsize(src) == size
    assert db.ledger_stats() == {} and db.stats()["converted"] == 0


def test_a_kept_output_never_lands_on_its_source_and_a_changed_source_keeps_nothing(library):
    """What it tests: the move is refused when the place is the source itself or outside the output folder, and when the source changed during the test."""
    c, media, paths, out = library
    from vc import api
    db = api.db
    src = paths["Harbour Lights"]
    job_id, job = job_for(db, src, media, {"test_keep": True, "test_profile": "Library sample 1"})
    p = Pipeline(db, job, db.settings(), None)
    p.temp_out = str(out / ".part")
    before = os.path.getsize(src)
    for dest in (src, str(media / "elsewhere.mkv")):
        open(p.temp_out, "wb").close()
        with pytest.raises(pipeline.Failed, match="outside the output folder or is the source"):
            p._keep_output(src, dest)
    assert os.path.getsize(src) == before and not (media / "elsewhere.mkv").exists()
    os.utime(src, (1, 1))   # the source was changed while the test ran
    with pytest.raises(pipeline.Failed, match="source changed"):
        p._keep_output(src, p._destination())


def test_a_kept_test_stops_at_once_when_the_output_folder_is_gone(library, tmp_path):
    """What it tests: the folder is checked again before any work, so a list does not encode for hours with nowhere to put the result."""
    c, media, paths, out = library
    from vc import api
    db = api.db
    assert c.post("/api/tests/profile/queue", json={"text": listed([paths["Harbour Lights"]], keep=True)}).status_code == 200
    db.update_settings({"output_dir": str(tmp_path / "gone")})
    job = db.claim_next()
    assert job["options"]["test_keep"] is True
    Pipeline(db, job, db.settings(), threading.Event()).run()
    done = db.get_job(job["id"])
    assert done["status"] == "failed" and "does not exist" in done["message"] and "kept there" in done["message"]


def test_an_interrupted_kept_test_leaves_no_unfinished_file_behind(library):
    """What it tests: after a restart the unfinished output of a kept test is removed from the output folder, as a conversion's is."""
    c, media, paths, out = library
    from vc import api
    db = api.db
    job_id, job = job_for(db, paths["Harbour Lights"], media, {"test_keep": True, "test_profile": "Library sample 1"})
    p = Pipeline(db, job, db.settings(), None)
    part = p._temp_path(p._destination())
    open(part, "wb").close()
    assert pipeline.purge_leftovers(db) >= 1 and not os.path.exists(part)


@pytest.mark.skipif(not hardware.has_libvmaf(), reason="ffmpeg with libvmaf is required")
def test_a_whole_import_keeps_the_verified_output_and_changes_nothing_else(library):
    """What it tests: a list queued through the Library route, run with the CPU encoder: the output is verified, kept under the list's name, and the source, ledger and Statistics are untouched."""
    c, media, paths, out = library
    from vc import api
    from vc.probe import probe
    db = api.db
    src = paths["Night Train S01E01"]
    before = (os.path.getsize(src), os.stat(src).st_mtime)
    text = listed([src], settings={"hardware": "cpu", "cpu_fallback": True, "search_depth": "fast", "sample_seconds": 3})
    queued = c.post("/api/tests/profile/queue", json={"text": text, "keep": True})
    assert queued.status_code == 200 and "outputs kept in" in queued.json()["message"]
    Pipeline(db, db.claim_next(), db.settings(), threading.Event()).run()
    (job,) = db.list_jobs(kind="test")
    assert job["status"] == "done", job["message"]
    dest = str(out / "Library sample 1" / "Shows" / "Night Train" / "Night Train S01E01.mkv")
    assert job["output_path"] == dest and job["detail"]["result"]["kept"] == dest and "Output kept" in job["message"]
    assert probe(dest).codec == "hevc" and os.path.getsize(dest) == job["output_size"]
    assert all(check["ok"] for check in job["detail"]["checks"])
    assert len(job["detail"]["lowest_moments"]["moments"]) >= 2, "the moments to look at come with the kept file"
    assert (os.path.getsize(src), os.stat(src).st_mtime) == before
    assert db.ledger_stats() == {} and db.stats()["converted"] == 0 and db.stats()["saved_bytes"] == 0
    assert db.add_job(src) is not None, "the file is still eligible for a real conversion"
    assert not [name for folder, _, names in os.walk(out) for name in names if name.endswith(".vcpart")]
    exported = c.get("/api/tests/export").json()
    assert exported["profiles"][0]["name"] == "Library sample 1" and exported["profiles"][0]["keep"] is True
    assert exported["tests"][0]["detail"]["lowest_moments"]["moments"] == job["detail"]["lowest_moments"]["moments"]
    redacted = c.get("/api/tests/export?redact=true").text
    assert "Night Train" not in redacted and "lowest_moments" in redacted, "the redacted export names neither the file nor the kept output's place"
    # and the kept output opens in the side-by-side player, from the record this real run wrote (tests/test_player_*.py have the rest)
    assert c.get(f"/api/jobs/{job['id']}").json()["compare"] == {"state": "ready"}
    opened = c.post(f"/api/compare/{job['id']}/open")
    assert opened.status_code == 200 and len(opened.json()["moments"]) == len(job["detail"]["lowest_moments"]["moments"])
    from vc import compare
    compare.player.close()
