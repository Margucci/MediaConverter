"""The Rundown's heading says at what hour the queue will be done, not only on which day.

What is tested: the heading gave the day alone ("Done around Mar 5"). The owner asked for the time as well, to the
nearest hour: the hour alone when the queue ends today ("Done around 8 PM"), "tomorrow at 8 PM" when
it ends the day after, and the date with the hour from then on ("Mar 5 at 8 PM"). The day is read
after the rounding, so a queue that ends at 11:40 PM today is done "tomorrow at 12 AM".

The wording is made by one function of the page, `doneAround(done, now, locale)`. It is run here
with Node.js on made-up times, in a named time zone and language so that the answer does not depend
on the machine; where Node.js is not installed these tests are skipped and say so, and the last test
still reads the page for the function and its use. What each test checks is stated in its first line.
"""
import json
import os
import shutil
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
FUNCTION = PAGE[PAGE.index("function doneAround(done, now, locale = []) {"):PAGE.index("\nfunction viewQueue() {")]
ZONE = "America/Toronto"
node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed to run the page's function")


def seconds(text: str, zone: str = ZONE) -> float:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(zone)).timestamp()


def around(done: str, now: str, locale: str = "en-US", zone: str = ZONE) -> str:
    """What the page writes behind "Done around" for a queue that ends at `done`, read at `now` (both local times of `zone`)."""
    script = FUNCTION + f"\nprocess.stdout.write(JSON.stringify(doneAround({seconds(done, zone)}, {seconds(now, zone)}, {json.dumps(locale)})));"
    ran = subprocess.run(["node", "-e", script], capture_output=True, text=True, env={**os.environ, "TZ": zone}, timeout=30)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout).replace("\u202f", " ")   # newer Node.js writes a narrow space before AM and PM


NOW = "2027-03-09 14:10"


@node
@pytest.mark.parametrize("done, said", [
    ("2027-03-09 19:55", "8 PM"),                    # today: the hour alone
    ("2027-03-09 14:20", "2 PM"),                    # within the hour: still the nearest hour
    ("2027-03-09 23:29", "11 PM"),                   # 29 minutes round down
    ("2027-03-10 19:55", "tomorrow at 8 PM"),        # the day after
    ("2027-03-10 00:10", "tomorrow at 12 AM"),
    ("2027-03-11 00:10", "Mar 11 at 12 AM"),         # from the second day on: the date
    ("2027-03-16 20:04", "Mar 16 at 8 PM"),
    ("2028-01-08 09:31", "Jan 8 at 10 AM"),
])
def test_the_hour_alone_today_tomorrow_the_day_after_and_the_date_from_then_on(done, said):
    """What it tests: each of the three forms the owner named, with the time rounded to the nearest hour."""
    assert around(done, NOW) == said


@node
@pytest.mark.parametrize("done, now, said", [
    ("2027-03-09 23:40", "2027-03-09 14:10", "tomorrow at 12 AM"),   # rounds past midnight: the day is read after the rounding
    ("2027-03-09 23:30", "2027-03-09 23:00", "tomorrow at 12 AM"),
    ("2027-03-10 23:45", "2027-03-09 14:10", "Mar 11 at 12 AM"),     # tomorrow's last minutes are the day after tomorrow's midnight
    ("2027-12-31 23:50", "2027-12-31 09:00", "tomorrow at 12 AM"),   # across the turn of the year
    ("2027-03-31 23:50", "2027-03-30 09:00", "Apr 1 at 12 AM"),      # across the end of a month
])
def test_the_day_is_read_after_the_rounding(done, now, said):
    """What it tests: a time that rounds up to midnight belongs to the next day, also at the end of a month and of a year."""
    assert around(done, now) == said


@node
@pytest.mark.parametrize("done, now, said", [
    ("2027-03-14 20:10", "2027-03-13 12:00", "tomorrow at 8 PM"),    # the night the clocks go forward: that day has 23 hours
    ("2027-03-15 08:10", "2027-03-13 23:50", "Mar 15 at 8 AM"),
    ("2027-11-07 20:10", "2027-11-06 12:00", "tomorrow at 8 PM"),    # the night the clocks go back: 25 hours
    ("2027-11-07 01:40", "2027-11-07 00:10", "2 AM"),
])
def test_a_day_with_a_clock_change_is_still_one_day(done, now, said):
    """What it tests: "tomorrow" is the next day of the calendar, not 24 hours on, so the nights the clocks change do not shift it."""
    assert around(done, now) == said


@node
def test_a_clock_of_24_hours_and_a_zone_at_a_half_hour():
    """What it tests: where the clock has 24 hours the hour is written with its minutes ("20:00"); in a zone half an hour off, the rounding goes to that zone's full hour."""
    assert around("2027-03-10 19:55", NOW, "en-GB") == "tomorrow at 20:00"
    assert around("2027-03-09 19:55", NOW, "de-DE") == "20:00"
    assert around("2027-03-09 19:20", "2027-03-09 14:10", "en-US", "Asia/Kolkata") == "7 PM"
    assert around("2027-03-09 19:40", "2027-03-09 14:10", "en-US", "Asia/Kolkata") == "8 PM"


def test_the_heading_uses_it_and_the_paused_heading_has_no_day():
    """What it tests: the running heading writes "Done around" with this function's answer, measured against the server's time; the paused heading still names no day or hour."""
    draw = PAGE[PAGE.index("function queueFinish(st) {"):PAGE.index("function doneAround(done, now, locale = []) {")]
    assert "const around = doneAround(done, st.time || Date.now() / 1000);" in draw
    assert "` · Estimated ${finishParts(left)} remaining · Done around ${around}`" in draw
    paused = draw[draw.index("if (st.settings.paused) {"):draw.index("const done = f.at + f.seconds")]
    assert "doneAround" not in paused and "Done around" not in paused
    assert "at.setMinutes(at.getMinutes() >= 30 ? 60 : 0, 0, 0);" in FUNCTION, "the nearest hour, by the browser's own clock"
    assert "if (days <= 0) return hour;" in FUNCTION and "if (days === 1) return `tomorrow at ${hour}`;" in FUNCTION
