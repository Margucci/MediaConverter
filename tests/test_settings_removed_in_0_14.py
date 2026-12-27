"""Five settings were removed in 0.14.0; what earlier versions stored, exported or still send is handled without an error.

What is tested: the removed names are "Skip HEVC and AV1 files already transcoded" (skip_transcoded), the
same-codec bitrate floor (same_codec_min_bpp), the "Decode on the GPU" switch (hw_decode), the content type as
an app-wide setting (content_override, kept as a choice for a single job) and the NVIDIA preset p6. A page or
file of an earlier version that still names them must keep working: a save leaves them out, an import lists
them as removed, a stored value is not read, a watch folder's options lose them, and a test profile that
names one is refused with the reason, because silently dropping it would change what the test measures.
"""
import json

import pytest

from vc import api, config, pipeline, testprofile

REMOVED = ("skip_transcoded", "same_codec_min_bpp", "hw_decode")


def test_none_of_them_is_a_setting_any_more(client):
    """What it tests: the settings the app answers with hold none of the removed names, and p6 is no choice."""
    c, _ = client
    settings = c.get("/api/settings").json()
    assert not {*REMOVED, "content_override"} & set(settings)
    assert config.CHOICES["nvenc_preset"] == ("p5", "p7") and set(config.RETIRED) == set(REMOVED)


def test_a_save_that_still_names_them_succeeds_and_stores_nothing_of_them(client):
    """What it tests: a page of an earlier version saving the removed settings beside a real one gets 200, the real one is saved, the others are not stored."""
    c, _ = client
    sent = {"skip_transcoded": True, "same_codec_min_bpp": 0.05, "hw_decode": False, "content_override": "animation", "min_savings_pct": 12}
    assert c.put("/api/settings", json=sent).status_code == 200
    assert c.get("/api/settings").json()["min_savings_pct"] == 12
    stored = {row["key"] for row in api.db._exec("SELECT key FROM settings")}
    assert not {*REMOVED, "content_override"} & stored


def test_values_an_earlier_version_stored_are_not_read(client):
    """What it tests: rows left in the database by 0.13 do not come back as settings and do not stop the settings from being read."""
    c, _ = client
    for key, value in (("skip_transcoded", True), ("hw_decode", False), ("content_override", "animation"), ("same_codec_min_bpp", 0.07)):
        api.db._exec("INSERT INTO settings(key, value) VALUES(?, ?)", (key, json.dumps(value)))
    assert not {*REMOVED, "content_override"} & set(c.get("/api/settings").json())


def test_an_export_of_an_earlier_version_imports_and_lists_them_as_removed(client):
    """What it tests: the import plan names the removed settings under "retired", not as unknown or invalid, and the rest of the file is applied."""
    c, _ = client
    exported = c.get("/api/export/settings").json()
    exported["settings"].update({"skip_transcoded": True, "same_codec_min_bpp": 0.05, "hw_decode": False, "content_override": "animation",
                                 "nvenc_preset": "p6", "min_savings_pct": 15})
    plan = c.post("/api/import/settings", json={"data": exported, "apply": False}).json()
    assert sorted(plan["retired"]) == sorted([*REMOVED, "content_override"]) and not plan["unknown"] and not plan["invalid"]
    assert c.post("/api/import/settings", json={"data": exported, "apply": True}).status_code == 200
    settings = c.get("/api/settings").json()
    assert settings["min_savings_pct"] == 15 and settings["nvenc_preset"] == "p5"


def test_a_watch_folder_keeps_working_with_options_of_an_earlier_version(client):
    """What it tests: options that name removed settings are dropped when a watch folder is added; the content type, a per-job choice, is kept."""
    assert config.job_options({"skip_transcoded": True, "hw_decode": False, "same_codec_min_bpp": 0.1, "content_override": "animation",
                               "codec": "av1"}, admin=True) == {"content_override": "animation", "codec": "av1"}


def test_the_content_type_is_still_a_choice_for_one_job(client):
    """What it tests: queuing files with a content type is accepted and stored on the job; a wrong value is refused."""
    c, media = client
    film = media / "Night Train" / "Episode 01.mkv"
    film.write_bytes(b"v" * 100)
    assert c.post("/api/jobs", json={"paths": [str(film)], "options": {"content_override": "animation"}}).json()["added"] == 1
    assert api.db.list_jobs(["queued"])[0]["options"] == {"content_override": "animation"}
    assert c.post("/api/jobs", json={"paths": [str(film)], "options": {"content_override": "cartoon"}}).status_code == 400


def test_a_profile_that_names_a_removed_setting_is_refused_with_the_reason():
    """What it tests: the profile check says the setting was removed in 0.14.0 instead of calling it unknown or dropping it."""
    for key in REMOVED:
        with pytest.raises(testprofile.ProfileError) as refused:
            testprofile._settings({key: True}, "run 1")
        assert f'"{key}" was removed in version 0.14.0' in str(refused.value)
    assert testprofile._settings({"content_override": "animation", "nvenc_preset": "p6"}, "run 1")[0] == {"content_override": "animation", "nvenc_preset": "p5"}


def test_a_same_codec_file_is_only_skipped_by_the_switch_that_stayed():
    """What it tests: the support check no longer reads a bitrate floor or an encoder tag; "Skip files already in the target codec" still skips."""
    import inspect
    text = inspect.getsource(pipeline.check_supported)
    assert "same_codec_min_bpp" not in text and "skip_transcoded" not in text and 'skip_same_codec' in text
