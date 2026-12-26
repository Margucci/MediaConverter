"""Tests that switching to "Replace original" with no backup folder needs a confirmation.

Replace mode with an empty backup folder deletes each original once its new file has passed
every check. The Settings page asks before it saves that; the server refuses the save unless
the confirmation comes with it, so no other caller can get there by accident. Covered: the
switch to replace mode, clearing the backup folder while replace mode is on, a save that does
not lead there, the settings import's warning, and the default of the source check (Quick).
"""
import pytest

from vc import config


@pytest.fixture()
def app(client):
    signed_in, _media = client
    return signed_in


def test_switching_to_replace_with_no_backup_folder_is_refused_until_confirmed(app):
    answer = app.put("/api/settings", json={"output_mode": "replace"})
    assert answer.status_code == 409
    assert "deletes every original" in answer.json()["detail"] and "Nothing was saved" in answer.json()["detail"]
    assert app.get("/api/settings").json()["output_mode"] == "directory"

    saved = app.put("/api/settings", json={"output_mode": "replace", "confirm_no_backup": True})
    assert saved.status_code == 200 and saved.json()["output_mode"] == "replace"
    assert "confirm_no_backup" not in saved.json()   # the confirmation is not a setting


def test_clearing_the_backup_folder_in_replace_mode_is_refused_until_confirmed(app, tmp_path):
    backup = tmp_path / "originals"
    backup.mkdir()
    # With a backup folder, replace mode needs no confirmation.
    assert app.put("/api/settings", json={"output_mode": "replace", "backup_dir": str(backup)}).status_code == 200

    assert app.put("/api/settings", json={"backup_dir": ""}).status_code == 409
    assert app.get("/api/settings").json()["backup_dir"] == str(backup)
    assert app.put("/api/settings", json={"backup_dir": "", "confirm_no_backup": True}).status_code == 200
    assert app.get("/api/settings").json()["backup_dir"] == ""


def test_other_saves_are_not_asked_about(app, tmp_path):
    # An output folder the test may write to: the default one cannot be created on every machine,
    # and the switch back to output-folder mode below checks it.
    assert app.put("/api/settings", json={"output_dir": str(tmp_path / "out")}).status_code == 200
    # Already deleting originals (confirmed once): later saves of other settings go through.
    assert app.put("/api/settings", json={"output_mode": "replace", "confirm_no_backup": True}).status_code == 200
    assert app.put("/api/settings", json={"vmaf_target": 95}).status_code == 200
    assert app.put("/api/settings", json={"output_mode": "replace"}).status_code == 200
    # Clearing the backup folder in output-folder mode deletes nothing.
    assert app.put("/api/settings", json={"output_mode": "directory"}).status_code == 200
    assert app.put("/api/settings", json={"backup_dir": ""}).status_code == 200


def test_a_confirmation_that_is_not_a_plain_yes_does_not_count(app):
    for value in ("yes", 1, None, "true"):
        assert app.put("/api/settings", json={"output_mode": "replace", "confirm_no_backup": value}).status_code == 409


def test_settings_import_says_when_originals_would_be_deleted(app):
    export = {"settings": {**app.get("/api/settings").json(), "output_mode": "replace", "backup_dir": ""}}
    plan = app.post("/api/import/settings", json={"data": export}).json()
    assert plan["deletes_originals"] is True and plan["applied"] is False

    same = app.post("/api/import/settings", json={"data": {"settings": app.get("/api/settings").json()}}).json()
    assert same["deletes_originals"] is False


def test_the_source_check_is_quick_unless_someone_saved_another_value(app):
    assert config.DEFAULTS["source_check"] == "quick"
    assert app.get("/api/settings").json()["source_check"] == "quick"
    # A saved value stays as it is.
    assert app.put("/api/settings", json={"source_check": "off"}).status_code == 200
    assert app.get("/api/settings").json()["source_check"] == "off"
