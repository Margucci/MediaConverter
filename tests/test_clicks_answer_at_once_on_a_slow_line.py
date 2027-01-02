"""A click on the page is answered at once also when every request to the server is slow.

What is tested: through a tunnel each request costs its own delay. The two-second refresh asked for its
data one request after another, so showing the chart or filling a page waited for up to four round trips;
a refresh was started although the last one had not ended; and a press whose button was replaced by a
redraw between down and up gave no click (about one press in ten on the Queue page). Now a refresh asks
for everything at once and only one runs at a time, the page is not drawn again while a pointer is down
inside it, the chart opens from what the page already holds, pause and resume are drawn before the server
answers, and a pressed button shows that it was taken. These are tests of the page's source; the timings
were measured in a browser with a delay added to every request (docs/testing.md). What each test checks is
stated in its first line.
"""
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(HERE, "web", "app.css"), encoding="utf-8").read()


def part(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


def test_a_refresh_asks_for_everything_at_the_same_time():
    """What it tests: the status, the list, the recent files, the chart and the Test bench are asked for together and awaited once; none is awaited by itself before the next is sent."""
    refresh = part("async function refreshOnce() {", "// One refresh runs at a time.")
    assert 'const asked = [api("/status").then(' in refresh and "await Promise.all(asked);" in refresh
    for request in ('asked.push(loadJobs(view));', 'asked.push(api("/jobs?view=history&limit=5").then(', 'asked.push(api("/system/history?range=" + range).then(',
                    'asked.push(api("/tests").then(', "asked.push(refreshBrowse());"):
        assert request in refresh, request
    before = refresh[:refresh.index("await Promise.all(asked);")]
    assert "await " not in before, "nothing waits before all requests are sent"


def test_only_one_refresh_runs_and_a_call_made_meanwhile_gets_a_run_of_its_own():
    """What it tests: the timer starts no refresh while one is under way; a handler's call made meanwhile is answered by a second run that starts after the first."""
    assert 'setInterval(() => { if (!document.hidden && !$("#dialog").open && !refreshRun) refresh(); }, 2000);' in PAGE
    once = part("let refreshRun = null, refreshNext = null;", "function route() {")
    assert "const run = refreshOnce().finally(() => { if (refreshRun === run) refreshRun = null; });" in once
    assert "if (!refreshNext) refreshNext = refreshRun.then(() => { refreshNext = null; return refresh(); });" in once


def test_a_page_that_is_opened_asks_at_once_and_does_not_wait_for_the_page_before_it():
    """What it tests: opening a page starts its own refresh although one of the page before is still under way, so the page is filled after one round trip."""
    once = part("let refreshRun = null, refreshNext = null;", "function route() {")
    assert "if (!refreshRun || atOnce === true) {" in once
    route = part("function route() {", 'window.addEventListener("hashchange", route);')
    assert route.rstrip().endswith("render();\n  refresh(true);\n}")


def test_a_list_that_arrives_for_a_page_that_was_left_is_dropped():
    """What it tests: a list of jobs asked for one page is not put on screen when another page was opened before it arrived."""
    load = part("async function loadJobs(view) {", "function pager(view, top = false) {")
    assert load.index("if (state.view !== view) return;") < load.index("state.jobs = found.items;")


def test_the_page_is_not_drawn_again_under_a_pressed_pointer():
    """What it tests: a press inside the page holds the redraw, the release lets it happen after its click, and a press that never ends stops counting after five seconds."""
    render = part("function render() {", "// A click needs the same element under the pointer")
    assert "if (!wasGated && pressed()) { drawOnRelease = true; return; }" in render
    press = part("// A click needs the same element under the pointer", "// A switch whose new state is certain")
    assert "const pressed = () => pressedAt && Date.now() - pressedAt < 5000;" in press
    assert 'main.addEventListener("pointerdown", () => { pressedAt = Date.now(); }, true);' in press
    assert 'for (const name of ["pointerup", "pointercancel"]) {' in press
    assert "if (drawOnRelease) { drawOnRelease = false; setTimeout(render, 0); }" in press


def test_the_chart_is_always_drawn_and_nothing_waits_for_a_heading():
    """What it tests: since 0.21.0 the chart cannot be hidden (the owner's pick with the Queue layout of three fixed places), so no heading opens it and no stored choice is read: it is drawn from what the page holds at every redraw. Until then this test held that its heading drew the page first and asked the server second."""
    assert "chartOpen" not in PAGE and '"vc-chart"' not in PAGE and 'id: "chart-fold"' not in PAGE
    side = part("function sidePanel(st) {", "// The last files that finished, on the Queue page")
    assert "...(shown.length ? timeline(history, shown) : [])];" in side


def test_pause_and_resume_are_drawn_before_the_server_answers():
    """What it tests: the queue's pause and a file's pause change the status the page holds and draw it, then ask; a status asked for before the press is dropped; a refused request is followed by a refresh."""
    ahead = part("function drawnAhead(change, request) {", "// One refresh asks for everything")
    assert "state.ahead = (state.ahead || 0) + 1;" in ahead and "if (state.status) { change(state.status); render(); }" in ahead
    assert "return request.then(refresh, (e) => { refresh(); throw e; });" in ahead
    assert 'drawnAhead((now) => { now.settings.paused = to; }, api("/settings", "PUT", { paused: to }))' in PAGE
    assert "api(`/jobs/${job.id}/${what}`, \"POST\")));" in PAGE and 'st.paused = what === "pause" ? [...(st.paused || []), job.id]' in PAGE
    refresh = part("async function refreshOnce() {", "// One refresh runs at a time.")
    assert 'api("/status").then((st) => { if (ahead === (state.ahead || 0)) state.status = st; })' in refresh


def test_a_pressed_button_shows_that_it_was_taken_until_the_answer_is_in():
    """What it tests: a handler that asks the server marks the pressed control busy at once and unmarks it when the request has ended, also when it failed; the style dims it."""
    guard = part("const guard = (fn) => async (...a) => {", "// A button that opens a short list of actions under it.")
    assert 'if (el) el.setAttribute("aria-busy", "true");' in guard and 'finally { if (el) el.removeAttribute("aria-busy"); }' in guard
    assert 'button[aria-busy="true"]{opacity:.6;cursor:progress}' in STYLE
