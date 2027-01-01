"""A job number typed into History's filter box finds that job.

What is tested: the pages, the log and the exports name a job by its number, and the owner typed one
into History's filter box and got an empty list, because the box matched the file's path only. The
filter now also matches the job of that number when the text is a number (digits alone, with or
without "#" before them). A name can hold the same digits, so files whose path contains them stay in
the list as well. The same filter is what "Clear these" deletes by, so it is checked there too. The
page's part is read from web/app.js (no browser in the test run); the browser check is in
docs/testing.md. What each test checks is stated in its first line.
"""
import os

import pytest

from vc import api
from vc.db import job_number

APP_JS = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
PAGE = {"view": "history", "paged": 1, "limit": 200}


@pytest.fixture()
def history(client):
    """Twelve finished jobs, "Episode 01.mkv" to "Episode 12.mkv". Returns (client, {file name: job number})."""
    c, media = client
    numbers = {}
    for n in range(12):
        path = media / f"Episode {n + 1:02d}.mkv"
        path.write_bytes(b"x" * 16)
        job_id = api.db.add_job(str(path), root=str(media), force=True)
        api.db.update_job(job_id, status="done" if n % 2 else "skipped", message="", finished=1000.0 + n)
        numbers[path.name] = job_id
    return c, numbers


def listed(c, **filters):
    """History's answer with these filters."""
    return c.get("/api/jobs", params={**PAGE, **filters}).json()


def found(c, text):
    return {j["id"] for j in listed(c, name=text)["items"]}


def test_a_job_number_finds_its_job(history):
    """What it tests: the number of the last job, which no file name holds, lists that one job, and the total is 1."""
    c, numbers = history
    number = numbers["Episode 12.mkv"] + 1000   # a job whose number is in no name
    api.db._exec("UPDATE jobs SET id=? WHERE id=?", (number, numbers["Episode 12.mkv"]))
    answer = listed(c, name=str(number))
    assert [j["id"] for j in answer["items"]] == [number] and answer["total"] == 1 and answer["all"] == 12


@pytest.mark.parametrize("typed", ["#{n}", " {n} ", "# {n}"])
def test_the_number_may_carry_a_hash_sign_and_spaces(history, typed):
    """What it tests: "#", and spaces around the number, do not hide the job."""
    c, numbers = history
    number = numbers["Episode 05.mkv"] + 2000
    api.db._exec("UPDATE jobs SET id=? WHERE id=?", (number, numbers["Episode 05.mkv"]))
    assert found(c, typed.format(n=number)) == {number}


def test_files_whose_name_holds_the_digits_stay_in_the_list(history):
    """What it tests: "12" lists the job numbered 12 and the file "Episode 12.mkv" of another job, so a search for digits in a name still works."""
    c, numbers = history
    api.db._exec("UPDATE jobs SET id=5000 WHERE id=?", (numbers["Episode 12.mkv"],))   # the file with "12" in its name
    api.db._exec("UPDATE jobs SET id=12 WHERE id=?", (numbers["Episode 03.mkv"],))     # the job with the number 12
    assert found(c, "12") == {12, 5000}


def test_a_number_of_no_job_and_in_no_name_lists_nothing(history):
    """What it tests: a number that is neither a job's nor part of a path gives an empty list, not every entry."""
    c, _ = history
    answer = listed(c, name="987654")
    assert answer["items"] == [] and answer["total"] == 0 and answer["all"] == 12


def test_text_that_is_not_a_number_is_a_name_as_before(history):
    """What it tests: letters with digits match the path only, so "Episode 03" lists that one file whatever the job numbers are."""
    c, numbers = history
    assert found(c, "Episode 03") == {numbers["Episode 03.mkv"]}


def test_the_status_filter_still_narrows_a_number(history):
    """What it tests: a job number together with a status it does not have lists nothing."""
    c, numbers = history
    number = numbers["Episode 01.mkv"]   # ended as kept ("skipped")
    assert listed(c, name=f"#{number}", status="skipped")["total"] == 1
    assert listed(c, name=f"#{number}", status="failed")["total"] == 0


def test_clear_these_with_a_number_removes_what_the_list_showed(history):
    """What it tests: the filtered clear deletes by the same rule, so with a number it removes that job and leaves the rest."""
    c, numbers = history
    number = numbers["Episode 07.mkv"] + 3000
    api.db._exec("UPDATE jobs SET id=? WHERE id=?", (number, numbers["Episode 07.mkv"]))
    assert c.post("/api/jobs/clear", params={"which": "history", "name": str(number)}).json() == {"deleted": 1}
    assert listed(c)["total"] == 11 and found(c, str(number)) == set()


@pytest.mark.parametrize("text, number", [("62", 62), ("#62", 62), (" # 62 ", 62), ("0062", 62), ("62a", None), ("6 2", None), ("", None),
                                          ("#", None), ("-62", None), ("6.2", None), ("٦٢", None), ("9" * 19, None)])
def test_what_counts_as_a_job_number(text, number):
    """What it tests: digits alone, a "#" allowed before them; other signs, letters, other scripts' digits and numbers too long for an id are names."""
    assert job_number(text) == number


def test_the_box_says_that_it_takes_a_job_number():
    """What it tests: the filter box's hint and its label for screen readers name the job number."""
    assert 'placeholder: "Filter by file or folder name, or job number"' in APP_JS
    assert '"aria-label": "Filter History by file or folder name, or by job number"' in APP_JS
