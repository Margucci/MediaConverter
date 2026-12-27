"""The layout of 0.13.2 stays installed beside the new one, and the page can be switched in Settings.

What is tested: the request was "keep the current design and allow me to switch to the new one in the settings so
i can go back and forth in the app itself". /classic/ serves the old page with the version in the addresses of its
script and style sheet, and its files beside it; the new page has the Layout choice, remembers it in the browser
and leaves for /classic/ at once when Classic was chosen; the old page has the way back. So the old page keeps
working until it is removed: every route it calls and every field of the status answer it reads still exists,
it shows no setting that was removed, and it does not break on a result whose video was copied.
"""
import os
import re

from vc import __version__, api, config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
read = lambda *parts: open(os.path.join(ROOT, *parts), encoding="utf-8").read()  # noqa: E731
NEW, OLD, OLD_HTML = read("web", "app.js"), read("web", "classic", "app.js"), read("web", "classic", "index.html")


def test_the_classic_page_and_its_files_are_served(fresh):
    c, _ = fresh
    moved = c.get("/classic", follow_redirects=False)
    assert moved.status_code in (302, 307) and moved.headers["location"] == "/classic/"
    page = c.get("/classic/")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"
    assert f'href="app.css?v={__version__}"' in page.text and f'src="app.js?v={__version__}"' in page.text
    assert 'href="../favicon.svg"' in page.text, "icons and fonts are the new page's, one folder up"
    assert c.get("/classic/index.html").text == page.text
    for name, kind in (("app.js", "javascript"), ("app.css", "css")):
        got = c.get(f"/classic/{name}")
        assert got.status_code == 200 and kind in got.headers["content-type"], name
    assert "url(../fonts/" in read("web", "classic", "app.css") and "url(fonts/" not in read("web", "classic", "app.css")
    assert c.get("/fonts/ibm-plex-sans-latin-400-normal.woff2").status_code == 200
    assert "Classic" not in c.get("/").text, "the address of the app itself still serves the new page"


def test_the_choice_is_made_in_settings_and_remembered_in_the_browser():
    assert 'const LAYOUT_KEY = "vc-layout";' in NEW
    top = NEW[:NEW.index("const $ = ")]
    assert 'if (localStorage.getItem(LAYOUT_KEY) === "classic") location.replace("/classic/" + location.hash);' in top, "before anything is drawn"
    field = NEW[NEW.index("function layoutField() {"):NEW.index("// Settings > System, Updates")]
    assert 'localStorage.setItem(LAYOUT_KEY, "classic");' in field and 'location.href = "/classic/#settings";' in field
    assert 'h("option", { value: "classic" }, "Classic: the layout of version 0.13.2")' in field
    assert 'title === "Schedule and appearance" ? layoutField() : null' in NEW
    # and the way back, at the end of the old tab bar
    assert '<a href="../" id="to-new"' in OLD_HTML
    back = OLD[:OLD.index("const $ = ")]
    assert 'localStorage.setItem("vc-layout", "new");' in back and 'location.href = "/" + location.hash;' in back
    assert "<script>" not in OLD_HTML and "onclick=" not in OLD_HTML, "the page's content policy allows no inline script"


def test_every_route_the_classic_page_calls_still_exists():
    routes = [(r.path, r.methods) for r in api.app.routes if getattr(r, "methods", None)]

    def served(path: str, method: str) -> bool:
        path = path.split("?")[0]
        for pattern, methods in routes:
            if method in methods and re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", pattern), path):
                return True
        return False
    calls = re.findall(r'api\(\s*([`"])(/[^`"]*)\1(?:,\s*"([A-Z]+)")?', OLD)
    assert len(calls) > 60
    for _, path, method in calls:
        path = re.sub(r"\$\{[^}]*\}", "x", path).split("?")[0]          # a value put into the address
        path += "x" if path.endswith("/") else ""                         # ... or joined on behind it
        # "/jobs/<id>/<what>" names its last part at run time: pause, resume.
        tries = [path[:-1] + what for what in ("pause", "resume")] if re.fullmatch(r"/jobs/x/x", path) else [path]
        for one in tries:
            assert served("/api" + one, method or "GET"), f"{method or 'GET'} /api{one}"
    for link in set(re.findall(r'href: [`"](/api/[^`"?]+)', OLD)):
        assert served(re.sub(r"\$\{[^}]*\}", "x", link), "GET"), link


def test_the_status_answer_still_has_what_the_classic_page_reads(client):
    c, _ = client
    status = c.get("/api/status").json()
    # What the header and the Queue page read from the answer (elsewhere on the page "st" is another answer).
    queue = OLD[OLD.index("function renderHeader() {"):OLD.index("// ---------- history ----------")]
    read_by_page = set(re.findall(r"\bst\.([a-z_]+)\b", queue)) | set(re.findall(r"state\.status\.([a-z_]+)\b", OLD))
    assert {"stats", "active", "settings", "paused", "issues", "locations", "low_space", "system"} <= read_by_page, read_by_page
    for field in sorted(read_by_page - {"update"}):
        assert field in status, field
    settings = set(re.findall(r"\bst\.settings\.([a-z_]+)\b", queue))
    assert settings and settings <= set(status["settings"]), settings - set(status["settings"])


def test_the_classic_page_shows_no_removed_setting_and_survives_a_copied_video():
    keys = re.findall(r'\n    \["([a-z_]+)", "', OLD[OLD.index("const SETTING_FIELDS = ["):OLD.index("const FIELD = ")])
    assert len(keys) > 25 and set(keys) <= set(config.DEFAULTS), set(keys) - set(config.DEFAULTS)
    for gone in (*config.RETIRED, *config.JOB_ONLY):
        assert gone not in OLD, gone
    assert '["p6", "p6"]' not in OLD
    quality = OLD[OLD.index("function qualityText(job) {"):OLD.index("// Nothing but the sign-in")]
    assert 'd.result.video === "copied") return "video copied"' in quality and 'typeof d.result.vmaf_mean === "number"' in quality
    assert "if (!panel.isConnected) return;" in OLD
