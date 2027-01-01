"""A redacted export shows no folder that was named in Settings.

What is tested: a redacted log export showed the app backup folder in plain text in its settings
file, while the watch folders beside it were coded: the list of settings that hold a folder did not
have the newer one. Now every folder named in Settings (output, backup of originals, app backup)
comes out as codes in all three redacted exports (the log export with its settings file, the Issues
list, the Test bench results), in the log's lines as well, whether the line quotes the folder or
not. A setting that is added later and takes free text is caught by the first test, which goes by
the list of settings itself, not by a list kept here. The unredacted export is the control: it
still shows the folders. Every name is made up. What each test checks is stated in its first line.
"""
import io
import json
import zipfile

from vc import api, config, issues, log
from vc.redact import Redactor

TELLING = ("Harbour Lights", "Keepsakes", "Spare Copies")   # folder names that must appear nowhere


def free_text_settings():
    """The settings that take any text: a string by default, without a list of allowed values or a time of day."""
    return sorted(k for k, v in config.DEFAULTS.items() if isinstance(v, str) and k not in config.CHOICES and k not in config.TIMES)


def folders(tmp_path):
    made = {"output_dir": tmp_path / "Harbour Lights" / "out", "backup_dir": tmp_path / "Keepsakes", "app_backup_dir": tmp_path / "Spare Copies" / "app"}
    for folder in made.values():
        folder.mkdir(parents=True)
    return {k: str(v) for k, v in made.items()}


def bundle(c, query=""):
    z = zipfile.ZipFile(io.BytesIO(c.get("/api/export/logs" + query).content))
    return {name: z.read(name).decode() for name in z.namelist()}


def test_every_setting_that_takes_free_text_is_coded_when_it_holds_a_folder():
    """What it tests: each setting that takes any text, given a folder, comes out as codes, so a folder setting added later cannot be left out; the values of the other settings stay readable."""
    assert {"output_dir", "backup_dir", "app_backup_dir"} <= set(free_text_settings())
    r = Redactor(["/media"], key=b"test")
    settings = {**config.DEFAULTS, **{k: f"/mnt/Harbour Lights/{k}" for k in free_text_settings()}}
    out = r.data({"settings": settings})["settings"]
    for key in free_text_settings():
        assert "Harbour" not in out[key] and out[key].startswith("/[") and out[key].count("/") == 3, key
    assert {k: out[k] for k in ("codec", "output_mode", "app_backup_time", "vmaf_target")} == {k: config.DEFAULTS[k] for k in ("codec", "output_mode", "app_backup_time", "vmaf_target")}
    assert r.data({"settings": {"app_backup_dir": ""}}) == {"settings": {"app_backup_dir": ""}}, "an empty setting stays empty"


def test_a_field_named_like_a_folder_is_coded_too():
    """What it tests: a value under a name that ends in _dir, _path or _folder is coded when it is an absolute path, and left alone when it is not a path."""
    r = Redactor([], key=b"test")
    out = r.data({"later_dir": "/mnt/Harbour Lights", "some_path": "/mnt/Harbour Lights/a.mkv", "a_folder": "/mnt/Harbour Lights", "note_dir": "not a path", "codec": "hevc"})
    assert "Harbour" not in json.dumps({k: out[k] for k in ("later_dir", "some_path", "a_folder")}) and out["some_path"].endswith(".mkv")
    assert (out["note_dir"], out["codec"]) == ("not a path", "hevc")


def test_the_redacted_log_export_shows_none_of_the_folders_named_in_settings(client, tmp_path):
    """What it tests: with the three folders set, changed in Settings (which writes them to the log) and named in an error line without quotes, the redacted export holds none of their names in any of its files; the full export still does."""
    c, media = client
    named = folders(tmp_path)
    assert c.put("/api/settings", json=named).status_code == 200
    log.log.error("App backup (daily) failed: [Errno 28] No space left on device: '%s/today.zip'", named["app_backup_dir"])
    log.log.error("Could not write under %s today", named["app_backup_dir"])
    full, redacted = bundle(c), bundle(c, "?redact=true")
    everything = "\n".join(redacted.values())
    for name in TELLING:
        assert name in full["settings.json"] and name in full["logs/mediaconverter.log"], "the control: the full export names the folders"
        assert name not in everything, name
    assert str(tmp_path) not in everything
    settings = json.loads(redacted["settings.json"])["settings"]
    for key in named:
        assert settings[key].startswith("/[") and settings[key] in redacted["logs/mediaconverter.log"], f"{key}: the setting and its log lines share one code"
    assert "No space left on device" in redacted["logs/mediaconverter.log"] and "Could not write under" in redacted["logs/mediaconverter.log"]


def test_the_issues_export_and_the_test_bench_export_show_none_of_them(client, tmp_path):
    """What it tests: an Issues entry whose message names the app backup folder without quotes, and the settings inside the Test bench export, come out without the folders' names."""
    c, media = client
    named = folders(tmp_path)
    assert c.put("/api/settings", json=named).status_code == 200
    path = str(media / "Night Train" / "Episode 01.mkv")
    issues.record(api.db, {"path": path, "id": 1, "kind": "convert"}, "tool_error", f"could not keep a copy under {named['app_backup_dir']} or under {named['backup_dir']}")
    body = c.get("/api/issues/export").text
    bench = c.get("/api/tests/export?redact=true").text
    for name in (*TELLING, "Night Train"):
        assert name not in body and name not in bench, name
    assert "could not keep a copy under" in body and str(tmp_path) not in body and str(tmp_path) not in bench
    assert "Spare Copies" in c.get("/api/tests/export").text, "the control: the full Test bench export names the folder"


def test_a_storage_location_chosen_in_the_app_counts_as_the_users_folder(client, tmp_path):
    """What it tests: a location an Admin gave a role is among the folders a redacted export hides, also where a line names it without quotes."""
    c, media = client
    place = tmp_path / "Harbour Lights"
    place.mkdir()
    api.db.set_meta("locations", {str(place): "storage"})
    from vc import redact
    assert str(place) in redact.user_roots(api.db) and issues.user_roots(api.db) == redact.user_roots(api.db)
    log.log.warning("Nothing was deleted under %s today", place)
    everything = "\n".join(bundle(c, "?redact=true").values())
    assert "Harbour Lights" not in everything and "Nothing was deleted under" in everything
