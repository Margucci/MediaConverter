"""Test profiles: pasted text that describes a test run on the Test bench.

A profile is text from outside the app, so most of this file is about what it may not do: set
anything but an allow-list of checked settings, name files outside the media folders, raise the
CPU limit, or be imported by anyone but an admin. The rest checks the preview and the queueing
with small real video files. Every name in here is made up. What each test checks is stated in
its first line.
"""
import json
import shutil
import subprocess

import pytest

from conftest import sign_in
from test_auth import member
from vc import config, cpu, testprofile
from vc.pipeline import Pipeline
from vc.tools import FFMPEG


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """24 seconds of test picture with sound: long enough for a test to accept it."""
    path = tmp_path_factory.mktemp("profile") / "clip.mkv"
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24:duration=24", "-f", "lavfi", "-i",
                    "sine=frequency=440:duration=24", "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "300k", "-c:a", "aac", str(path)], check=True)
    return path


@pytest.fixture()
def library(client, clip):
    """The signed-in admin and a media folder holding three films and two episodes (copies of the clip)."""
    c, media = client
    paths = {}
    for name in ("Films/Harbour Lights (1998)/Harbour Lights.mkv", "Films/Paper Kites (2004)/Paper Kites.mkv", "Films/Salt Road (2011)/Salt Road.mkv",
                 "Shows/Night Train/Night Train S01E01.mkv", "Shows/Night Train/Night Train S01E02.mkv"):
        target = media / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(clip, target)
        paths[target.stem] = str(target)
    return c, media, paths


def profile(**parts) -> str:
    return json.dumps({"format": 1, "name": "Spacing check", "goal": "Hold wider spacings against every frame", **parts})


def refused(c, text: str) -> str:
    res = c.post("/api/tests/profile/preview", json={"text": text})
    assert res.status_code == 400, res.text
    assert c.post("/api/tests/profile/queue", json={"text": text}).status_code == 400, "what the preview refuses is never queued"
    return res.json()["detail"]


def test_a_profile_is_previewed_before_anything_is_queued(library):
    """What it tests: the preview names the goal, the files found, the settings that differ from the saved ones, and queues nothing."""
    c, media, paths = library
    text = profile(depth="full", settings={"verify_subsample": 1, "vmaf_target": 96},
                   media=[{"path": paths["Harbour Lights"]}, {"path": paths["Night Train S01E01"]}])
    shown = c.post("/api/tests/profile/preview", json={"text": text}).json()
    assert (shown["name"], shown["goal"], shown["depth"], shown["tests"]) == ("Spacing check", "Hold wider spacings against every frame", "full", 2)
    assert [f["path"] for f in shown["files"]] == [paths["Harbour Lights"], paths["Night Train S01E01"]]
    assert all(f["named"] == "by path" and "H.264" in f["about"] for f in shown["files"])
    assert shown["runs"] == [{"label": "", "settings": {"verify_subsample": 1, "vmaf_target": 96.0},
                              "differs": [{"key": "verify_subsample", "from": 0, "to": 1}]}], "a setting equal to the saved one is not listed as a difference"
    assert shown["missing"] == [] and shown["skipped"] == [] and not shown["too_many"]
    assert c.get("/api/tests").json()["jobs"] == [], "a preview queues nothing"
    assert c.get("/api/settings").json()["verify_subsample"] == 0, "and changes no setting"


def test_queueing_gives_each_test_the_profiles_settings_and_leaves_the_saved_ones_alone(library):
    """What it tests: the tests carry the run's settings, the profile's name and goal; saved settings stay; the export names the profile."""
    c, media, paths = library
    text = "Here is the profile:\n```json\n" + profile(depth="full", settings={"verify_subsample": 1}, media=[{"path": paths["Paper Kites"]}]) + "\n```"
    done = c.post("/api/tests/profile/queue", json={"text": text}).json()
    assert done["queued"] == 1 and "Spacing check" in done["message"], "text around the JSON, such as a code fence, is tolerated"
    job = c.get("/api/tests").json()["jobs"][0]
    assert job["kind"] == "test" and job["path"] == paths["Paper Kites"]
    assert {k: job["options"][k] for k in ("verify_subsample", "test_depth", "test_profile", "test_goal", "test_run", "search_depth")} == {
        "verify_subsample": 1, "test_depth": "full", "test_profile": "Spacing check", "test_goal": "Hold wider spacings against every frame",
        "test_run": "", "search_depth": "thorough"}
    assert c.get("/api/settings").json()["verify_subsample"] == 0
    export = c.get("/api/tests/export").json()
    assert export["profiles"] == [{"name": "Spacing check", "goal": "Hold wider spacings against every frame", "runs": {"": 1}}]
    redacted = c.get("/api/tests/export?redact=true").json()
    assert redacted["profiles"][0]["name"] == "Spacing check" and "Paper Kites" not in json.dumps(redacted)
    assert redacted["tests"][0]["options"]["test_profile"] == "Spacing check"


def test_one_file_can_be_tested_under_several_named_runs(library):
    """What it tests: two runs queue the same file twice with different settings; importing the same profile again adds nothing."""
    c, media, paths = library
    text = profile(runs=[{"label": "reserve 4", "settings": {"cpu_scoring_reserve": 4}}, {"label": "reserve 12", "settings": {"cpu_scoring_reserve": 12}}],
                   settings={"search_depth": "fast"}, media=[{"path": paths["Salt Road"]}])
    done = c.post("/api/tests/profile/queue", json={"text": text}).json()
    assert done["queued"] == 2 and done["tests"] == 2
    jobs = c.get("/api/tests").json()["jobs"]
    assert sorted((j["options"]["test_run"], j["options"]["cpu_scoring_reserve"], j["options"]["search_depth"]) for j in jobs) == [
        ("reserve 12", 12, "fast"), ("reserve 4", 4, "fast")]
    again = c.post("/api/tests/profile/queue", json={"text": text}).json()
    assert again["queued"] == 0 and "2 already queued or running" in again["message"]
    assert len(c.get("/api/tests").json()["jobs"]) == 2


def test_a_file_waiting_to_be_converted_is_not_tested_beside_it(library):
    """What it tests: the room for several tests of one file does not reach a file that a conversion is queued for."""
    c, media, paths = library
    assert c.post("/api/jobs", json={"paths": [paths["Salt Road"]]}).status_code == 200
    done = c.post("/api/tests/profile/queue", json={"text": profile(media=[{"path": paths["Salt Road"]}, {"path": paths["Paper Kites"]}])}).json()
    assert done["queued"] == 1 and [j["path"] for j in c.get("/api/tests").json()["jobs"]] == [paths["Paper Kites"]]


def test_media_can_be_named_by_an_earlier_test_or_picked_by_what_it_is(library):
    """What it tests: "test" finds the file of a stored test; "pick" takes scanned files by trait and length, the same ones every time."""
    c, media, paths = library
    from vc import api, testbench
    first = c.post("/api/tests/profile/queue", json={"text": profile(media=[{"path": paths["Harbour Lights"]}])}).json()
    assert first["queued"] == 1
    number = c.get("/api/tests").json()["jobs"][0]["id"]
    testbench.scan(api.db, [str(media)])
    text = profile(name="Second look", media=[{"test": number}, {"pick": 2, "folder": str(media / "Shows"), "where": {"codec": "H.264", "max_minutes": 5}},
                                              {"pick": 1, "where": {"codec": ["HEVC", "AV1"]}}, {"test": 987654}])
    shown = c.post("/api/tests/profile/preview", json={"text": text}).json()
    assert [(f["path"], f["named"]) for f in shown["files"]] == [(paths["Harbour Lights"], f"as test {number}"),
                                                                 (paths["Night Train S01E01"], "picked by entry 2"), (paths["Night Train S01E02"], "picked by entry 2")]
    assert [(m["entry"], m["reason"]) for m in shown["missing"]] == [
        (3, "no scanned file matches (scan the folders on the Test bench first)"),
        (4, "no test with this number is stored here (cleared tests are gone)")]
    assert c.post("/api/tests/profile/preview", json={"text": text}).json()["files"] == shown["files"], "what was previewed is what is queued"


def test_files_outside_the_media_folders_cannot_be_named(library, tmp_path):
    """What it tests: a path outside the media folders, a link that leads out of them, a folder and a missing file are all reported, none queued."""
    c, media, paths = library
    outside = tmp_path / "private.mkv"
    shutil.copy(paths["Harbour Lights"], outside)
    (media / "link.mkv").symlink_to(outside)
    text = profile(media=[{"path": str(outside)}, {"path": str(media / "link.mkv")}, {"path": str(media / ".." / "private.mkv")},
                          {"path": "/etc/passwd"}, {"path": str(media / "Films")}, {"path": str(media / "Films" / "gone.mkv")},
                          {"pick": 1, "folder": str(tmp_path)}])
    shown = c.post("/api/tests/profile/preview", json={"text": text}).json()
    assert shown["files"] == [] and shown["tests"] == 0
    assert [m["reason"] for m in shown["missing"]] == ["not inside a media folder"] * 4 + ["no such file", "no such file", "the folder is not inside a media folder"]
    res = c.post("/api/tests/profile/queue", json={"text": text})
    assert res.status_code == 400 and "nothing to queue" in res.json()["detail"]
    assert c.get("/api/tests").json()["jobs"] == []


@pytest.mark.parametrize("settings, said", [
    ({"output_mode": "replace"}, 'a profile cannot set "output_mode"'),
    ({"output_dir": "/somewhere"}, 'a profile cannot set "output_dir"'),
    ({"backup_dir": "/somewhere"}, 'a profile cannot set "backup_dir"'),
    ({"log_max_mb": 0}, 'a profile cannot set "log_max_mb"'),
    ({"theme": "dark"}, 'a profile cannot set "theme"'),
    ({"ffmpeg_args": "-vf whatever"}, 'unknown setting "ffmpeg_args"'),
    ({"vmaf_target": 250}, "vmaf_target must be between 0 and 100"),
    ({"codec": "h264; rm -rf /"}, "codec must be one of"),
    ({"nvenc_preset": ["p7"]}, "nvenc_preset must be text"),
])
def test_a_profile_may_set_only_known_settings_with_valid_values(library, settings, said):
    """What it tests: where output goes, logs, appearance, unknown names and out-of-range values are refused, and the reason names the setting."""
    c, media, paths = library
    assert said in refused(c, profile(settings=settings, media=[{"path": paths["Harbour Lights"]}]))
    assert said in refused(c, profile(runs=[{"label": "a", "settings": settings}], media=[{"path": paths["Harbour Lights"]}]))


def test_the_allow_list_holds_nothing_that_decides_where_files_go_or_who_may_sign_in():
    """What it tests: the list itself. A setting added to it later has to be added to this test on purpose."""
    assert set(testprofile.ALLOWED) == {
        "codec", "hardware", "cpu_fallback", "nvenc_preset", "vmaf_target", "vmaf_floor", "sample_margin", "sample_seconds",
        "search_depth", "learned_start", "max_attempts", "verify_subsample", "content_override", "min_savings_pct", "audio_mode",
        "audio_offer_pct", "unsupported_tracks", "damaged_sources", "source_check", "skip_same_codec",
        "cpu_limit_pct", "cpu_scoring_reserve"}
    # every name is a setting of this version, or a choice a single job may make (the content type, since 0.14.0)
    assert set(testprofile.ALLOWED) | set(testprofile.APP_WIDE) <= set(config.DEFAULTS) | set(config.JOB_ONLY)
    assert not set(config.RETIRED) & set(testprofile.ALLOWED)
    assert not {"output_mode", "output_dir", "backup_dir"} & (set(testprofile.ALLOWED) | set(testprofile.APP_WIDE))


def test_settings_of_the_whole_app_are_shown_to_be_set_by_hand(library):
    """What it tests: files analyzed at once, queue order, schedule and pause are listed with the value asked for, and never applied."""
    c, media, paths = library
    text = profile(settings={"concurrency": 2, "queue_order": "added", "search_depth": "fast"}, media=[{"path": paths["Harbour Lights"]}])
    shown = c.post("/api/tests/profile/preview", json={"text": text}).json()
    assert shown["by_hand"] == [{"key": "concurrency", "name": "Files analyzed at once", "from": 1, "to": 2, "differs": True},
                                {"key": "queue_order", "name": "Queue order", "from": "added", "to": "added", "differs": False}]
    assert shown["runs"][0]["settings"] == {"search_depth": "fast"}
    c.post("/api/tests/profile/queue", json={"text": text})
    job = c.get("/api/tests").json()["jobs"][0]
    assert "concurrency" not in job["options"] and c.get("/api/settings").json()["concurrency"] == 1


def test_a_profile_may_lower_the_cpu_limit_but_never_raise_it(library, monkeypatch):
    """What it tests: with Max CPU usage at 50%, a profile asking for 25% is accepted and one asking for 75% or no limit is refused."""
    c, media, paths = library
    monkeypatch.setattr(cpu, "_AVAILABLE", tuple(range(72)))
    assert c.put("/api/settings", json={"cpu_limit_pct": 50}).status_code == 200
    one = [{"path": paths["Harbour Lights"]}]
    assert c.post("/api/tests/profile/preview", json={"text": profile(settings={"cpu_limit_pct": 25}, media=one)}).status_code == 200
    assert c.post("/api/tests/profile/preview", json={"text": profile(settings={"cpu_limit_pct": 50}, media=one)}).status_code == 200
    for higher in (75, 100, 0):
        said = refused(c, profile(runs=[{"label": "a", "settings": {"cpu_limit_pct": 25}}, {"label": "b", "settings": {"cpu_limit_pct": higher}}], media=one))
        assert "above Max CPU usage in Settings (50%)" in said and "never raise it" in said


def test_a_limit_lowered_after_queueing_still_holds_for_the_queued_test(tmp_path, monkeypatch):
    """What it tests: the saved limit is the ceiling when the job starts, whatever value the job was queued with."""
    monkeypatch.setattr(cpu, "_AVAILABLE", tuple(range(72)))
    monkeypatch.setattr(config, "TEMP_DIR", str(tmp_path))
    settings = {**config.DEFAULTS, "cpu_limit_pct": 25}

    def threads(own):
        job = {"id": 1, "path": "/media/x.mkv", "kind": "test", "options": {} if own is None else {"cpu_limit_pct": own}}
        return len(Pipeline(None, job, settings, None).work.limits.all)

    assert threads(None) == 18 and threads(50) == 18 and threads(0) == 18, "a higher value, or no limit, is cut to the saved 25%"
    assert threads(10) == 7, "a lower one is kept"


@pytest.mark.parametrize("text, said", [
    ("", "Nothing was pasted"),
    ("run this for me please", "holds no profile"),
    ("{not json}", "not valid JSON"),
    (json.dumps([1, 2]), "holds no profile"),
    (json.dumps({"format": 2, "name": "x", "goal": "y", "media": [{"test": 1}]}), '"format" must be 1'),
    (json.dumps({"format": 1, "goal": "y", "media": [{"test": 1}]}), '"name" must be text'),
    (json.dumps({"format": 1, "name": "x", "goal": "y", "media": []}), '"media" must list between 1 and 200'),
    (json.dumps({"format": 1, "name": "x", "goal": "y", "media": [{"test": 1}], "command": "reboot"}), 'unknown entry "command"'),
    (json.dumps({"format": 1, "name": "x", "goal": "y", "media": [{"path": "/a", "test": 1}]}), "exactly one of"),
    (json.dumps({"format": 1, "name": "x", "goal": "y", "media": [{"test": "9; drop"}]}), '"test" must be the number'),
    (json.dumps({"format": 1, "name": "x", "goal": "y", "media": [{"pick": 1, "where": {"owner": "me"}}]}), 'unknown entry "owner"'),
    (json.dumps({"format": 1, "name": "x", "goal": "y", "media": [{"pick": 5000}]}), '"pick" must be a number of files'),
    (json.dumps({"format": 1, "name": "x", "goal": "y", "depth": "everything", "media": [{"test": 1}]}), '"depth" must be'),
    (json.dumps({"format": 1, "name": "x", "goal": "y", "media": [{"test": 1}], "runs": [{"label": "a"}, {"label": "a"}]}), "label of its own"),
    (json.dumps({"format": 1, "name": "x", "goal": "y", "media": [{"test": 1}], "runs": [{"label": str(n)} for n in range(9)]}), "at most 8 runs"),
    (json.dumps({"format": 1, "name": "x" * 81, "goal": "y", "media": [{"test": 1}]}), "longer than 80 characters"),
    ("{" + "x" * 200_001 + "}", "longer than 200,000 characters"),
])
def test_text_that_is_not_a_profile_is_refused_with_the_reason(text, said):
    """What it tests: every malformed input gets a plain message naming what is wrong; nothing is guessed."""
    with pytest.raises(testprofile.ProfileError) as failure:
        testprofile.parse(text)
    assert said in str(failure.value)


def test_too_many_tests_are_refused(library):
    """What it tests: files times runs above 500 is shown in the preview and refused when queued."""
    c, media, paths = library
    monkeypatch_limit = testprofile.MAX_TESTS
    try:
        testprofile.MAX_TESTS = 3
        text = profile(runs=[{"label": "a"}, {"label": "b"}], media=[{"path": paths["Harbour Lights"]}, {"path": paths["Paper Kites"]}])
        assert c.post("/api/tests/profile/preview", json={"text": text}).json()["too_many"] is True
        res = c.post("/api/tests/profile/queue", json={"text": text})
        assert res.status_code == 400 and "the most one profile may queue" in res.json()["detail"]
    finally:
        testprofile.MAX_TESTS = monkeypatch_limit


def test_only_an_admin_may_preview_or_queue_a_profile(library):
    """What it tests: a profile sets settings for its tests, so an operator, who may queue ordinary tests, is refused; so is a signed-out caller."""
    c, media, paths = library
    operator, viewer = member(c, "runner", "operator"), member(c, "watcher", "viewer")
    text = profile(media=[{"path": paths["Harbour Lights"]}])
    for who in (operator, viewer):
        for route in ("preview", "queue"):
            assert who.post(f"/api/tests/profile/{route}", json={"text": text}).status_code == 403, route
    from fastapi.testclient import TestClient
    assert TestClient(c.app).post("/api/tests/profile/queue", json={"text": text}).status_code == 401
    assert c.get("/api/tests").json()["jobs"] == []
    assert sign_in(c).status_code == 200


def test_the_documented_example_is_a_valid_profile():
    """What it tests: the example in docs/test-profiles.md parses, so the documentation cannot drift from the format."""
    import pathlib
    import re
    text = (pathlib.Path(__file__).parent.parent / "docs" / "test-profiles.md").read_text()
    blocks = re.findall(r"```json\n(.*?)```", text, re.S)
    assert len(blocks) >= 2
    for block in blocks:
        parsed = testprofile.parse(block)
        assert parsed["name"] and parsed["media"]
