"""The daily app backup: when it is due, when the next one comes, and that it can be changed or switched off.

What is tested: a new installation backs up daily at 3:00 and keeps backups 14 days, by its default
settings; the daily backup is due once its time of day has passed and it was not tried since; a day that
was missed while the container was off is made up for; an installation that sees the setting for the
first time waits for its time of day instead of backing up at once; switched off, nothing is due and no
next time is named; the time, the days and the switch are settings with checked values; the worker asks
for it. Times are local times of the machine that runs the test. What each test checks is stated in its
first line.
"""
import os
import time

from vc import api, appbackup, config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def at(day: int, hour: int, minute: int = 0) -> float:
    """A local time on a made-up day of January 2026."""
    return time.mktime((2026, 1, day, hour, minute, 0, 0, 0, -1))


def test_the_defaults_are_daily_at_three_kept_fourteen_days_in_the_apps_own_folder(client):
    """What it tests: the four settings and their defaults, and that the default folder is `backups` in the app's data folder."""
    c, media = client
    assert {k: config.DEFAULTS[k] for k in ("app_backup_enabled", "app_backup_time", "app_backup_days", "app_backup_dir")} == {
        "app_backup_enabled": True, "app_backup_time": "03:00", "app_backup_days": 14, "app_backup_dir": ""}
    state = c.get("/api/backup").json()
    assert state["folder"] == os.path.join(config.DATA_DIR, "backups") == state["default_folder"] and state["is_default"] is True
    assert state["files"] == [] and state["running"] is None and state["next"] > time.time()


def test_the_backup_is_due_once_its_time_has_passed_and_only_once_a_day(client):
    """What it tests: not due before 3:00, due after it, not due again after it was tried, due again the next day."""
    c, media = client
    settings = api.db.settings()
    api.db.set_meta(appbackup.DAILY_TRY, at(10, 12))               # tried on the 10th at noon
    assert appbackup.due(api.db, settings, at(11, 2, 59)) is False
    assert appbackup.due(api.db, settings, at(11, 3, 0)) is True
    api.db.set_meta(appbackup.DAILY_TRY, at(11, 3, 0))
    assert appbackup.due(api.db, settings, at(11, 23)) is False
    assert appbackup.due(api.db, settings, at(12, 3, 1)) is True


def test_a_missed_day_is_made_up_for_at_the_next_start(client):
    """What it tests: the container was off at 3:00; at 9:00 the backup of that day is still due."""
    c, media = client
    api.db.set_meta(appbackup.DAILY_TRY, at(10, 3))
    assert appbackup.due(api.db, api.db.settings(), at(13, 9)) is True


def test_the_first_sight_of_the_setting_waits_for_its_time_of_day(client):
    """What it tests: an installation that has never tried a daily backup notes the moment and backs up at the next 3:00, not at once."""
    c, media = client
    api.db.set_meta(appbackup.DAILY_TRY, None)
    settings = api.db.settings()
    assert appbackup.due(api.db, settings, at(10, 15)) is False
    assert api.db.meta(appbackup.DAILY_TRY) == at(10, 15)
    assert appbackup.due(api.db, settings, at(10, 23)) is False and appbackup.due(api.db, settings, at(11, 3, 5)) is True


def test_the_next_time_is_named_and_follows_the_chosen_time_of_day(client):
    """What it tests: the page's "next" is the coming 3:00, or the coming chosen time after the setting was changed."""
    c, media = client
    settings = api.db.settings()
    assert appbackup.next_daily(settings, at(10, 1)) == at(10, 3) and appbackup.next_daily(settings, at(10, 4)) == at(11, 3)
    assert c.put("/api/settings", json={"app_backup_time": "22:30"}).status_code == 200
    settings = api.db.settings()
    assert appbackup.next_daily(settings, at(10, 4)) == at(10, 22, 30)
    api.db.set_meta(appbackup.DAILY_TRY, at(10, 4))
    assert appbackup.due(api.db, settings, at(10, 22, 29)) is False and appbackup.due(api.db, settings, at(10, 22, 30)) is True


def test_switched_off_nothing_is_due_and_no_next_time_is_named(client):
    """What it tests: with the daily backup off, no backup is due however long ago the last one was, and the page gets no next time."""
    c, media = client
    assert c.put("/api/settings", json={"app_backup_enabled": False}).status_code == 200
    api.db.set_meta(appbackup.DAILY_TRY, at(1, 3))
    assert appbackup.due(api.db, api.db.settings(), at(20, 9)) is False
    assert c.get("/api/backup").json()["next"] is None


def test_the_values_of_the_settings_are_checked(client, tmp_path):
    """What it tests: a time that is none, days outside the range and a folder that does not exist are refused; good values are saved."""
    c, media = client
    for bad in ({"app_backup_time": "25:00"}, {"app_backup_time": "soon"}, {"app_backup_days": -1}, {"app_backup_days": 4000},
                {"app_backup_dir": str(tmp_path / "not there")}, {"app_backup_dir": "relative/path"}, {"app_backup_dir": str(media)}):
        refused = c.put("/api/settings", json=bad)
        assert refused.status_code in (400, 422), (bad, refused.text)
    assert api.db.settings()["app_backup_time"] == "03:00" and api.db.settings()["app_backup_dir"] == ""
    place = tmp_path / "elsewhere"
    place.mkdir()
    good = c.put("/api/settings", json={"app_backup_time": "04:15", "app_backup_days": 30, "app_backup_dir": str(place)})
    assert good.status_code == 200, good.text
    state = c.get("/api/backup").json()
    assert state["folder"] == str(place) and state["is_default"] is False
    assert c.put("/api/settings", json={"app_backup_dir": ""}).status_code == 200, "empty means the app's own folder again"
    assert c.get("/api/backup").json()["is_default"] is True


def test_the_worker_asks_for_the_daily_backup():
    """What it tests: the worker's loop holds the one call that starts a due daily backup (the loop itself cannot be run in a test)."""
    worker = open(os.path.join(ROOT, "vc", "worker.py"), encoding="utf-8").read()
    assert "if appbackup.due(self.db, daily):" in worker and 'appbackup.runner.start(self.db, daily, "daily")' in worker
