"""The Classic layout of 0.14.0 is removed.

What is tested: the folder of the second layout and its switch in Settings are gone; an address that
still points at it (an open tab, a bookmark) lands on the page instead of an error; a browser that
remembered "classic" drops that note at the first load, so it shows the one layout there is. The helper
the status line took over from Classic (`positionText`) is still in the page. What each test checks is
stated in its first line.
"""
import pathlib

import pytest

WEB = pathlib.Path(__file__).parent.parent / "web"
APP = (WEB / "app.js").read_text(encoding="utf-8")


def test_the_second_layout_is_not_installed():
    """What it tests: web/classic does not exist and the page has no Layout choice."""
    assert not (WEB / "classic").exists()
    assert "layoutField" not in APP and "set-layout" not in APP and "Classic: the layout of version 0.13.2" not in APP


def test_a_browser_that_remembered_classic_forgets_it():
    """What it tests: the page's first lines remove the remembered layout and no longer leave for /classic/."""
    head = APP[:APP.index("const $ = ")]
    assert 'localStorage.removeItem("vc-layout")' in head and "location.replace" not in head


@pytest.mark.parametrize("address", ["/classic", "/classic/", "/classic/index.html"])
def test_an_old_address_lands_on_the_page(client, address):
    """What it tests: each address of the removed layout redirects to the page; its script and style sheet are gone."""
    c, _ = client
    answer = c.get(address, follow_redirects=False)
    assert answer.status_code in (302, 307) and answer.headers["location"] == "/"
    assert c.get("/classic/app.js").status_code == 404 and c.get("/classic/app.css").status_code == 404


def test_the_position_text_taken_from_classic_stays():
    """What it tests: the status line under the progress bar still has its "X of Y" text."""
    assert "function positionText(" in APP or "const positionText" in APP
