"""The saving lesson: no redraw of a page wipes something typed or chosen or loses a click, and settings save when changed.

What is tested: on 0.15.2 a number typed into a log limit was put back to the stored value by a late answer
that redrew the settings page, and the limits needed a separate "Save" button that was easy to miss. The
rule now holds for every page: (1) each redraw of the page's content goes through `keepTyped`, which
carries what was entered and not yet committed to the new field of the same id, with the cursor and the
focus; (2) a redraw asked for by a handler waits for a pressed pointer to be released (`redrawKeeping`),
as the periodic redraw already did; (3) a setting is saved when its field is left or Enter is pressed,
with no button of its own, and a refused save shows what is stored; (4) forms that belong together or
cannot be undone keep their button. The page has no build step and no test runner of its own, so its own
files are read here; the behaviour itself was checked in a browser (docs/testing.md). What each test
checks is stated in its first line.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
read = lambda *parts: open(os.path.join(ROOT, *parts), encoding="utf-8").read()  # noqa: E731
PAGE = read("web", "app.js")


def body(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end, PAGE.index(start))]


def test_every_redraw_of_a_page_goes_through_the_keeping_functions():
    """What it tests: each place that replaces the page's content is the keeping redraw, the sign-in gate, the player, or the emptying before a route."""
    lines = [line.strip() for line in PAGE.splitlines() if "main.replaceChildren(" in line]
    kept = [line for line in lines if "keepTyped(() => main.replaceChildren(" in line or "redrawKeeping(() => main.replaceChildren(" in line]
    assert len(kept) == 2, "render() and redrawSettings()"
    library = body("function redrawLibrary() {", "const BROWSE_EVERY")
    assert library.index("redrawKeeping(() => {") < library.index("main.replaceChildren(...viewLibrary()")
    others = [line for line in lines if line not in kept and "viewLibrary()" not in line]
    assert len(others) == 3, others
    assert any("viewFirstPassword() : viewSignIn()" in line for line in others), "the gate: nothing typed is on a page that is being replaced by it"
    assert any("viewCompare(id, from)" in line for line in others) and "main.replaceChildren();" in others
    assert "keepTyped(() => main.replaceChildren(...VIEWS[state.view]().filter(Boolean)));" in body("function render() {", "function keepTyped(")


def test_what_is_typed_is_carried_to_the_new_field_of_the_same_id():
    """What it tests: fields are marked while typed in, and a redraw gives the mark's value, tick, cursor and focus to the field that took its place."""
    assert 'main.addEventListener("input", (e) => { const t = e.target; if (t && t.dataset && "value" in t) t.dataset.typed = "1"; }, true);' in PAGE
    keep = body("function keepTyped(draw) {", "function redrawKeeping(")
    assert "main.querySelectorAll(\"[data-typed='1'][id]\")" in keep
    assert keep.index("const kept =") < keep.index("draw();") < keep.index("for (const k of kept)"), "read before the draw, written after it"
    assert 'if (k.type === "checkbox" || k.type === "radio") again.checked = k.checked; else again.value = k.value;' in keep
    assert "again.tagName !== k.tag || again.type !== k.type" in keep, "never into a field of another kind"
    assert "again.focus();" in keep and "again.setSelectionRange(k.start, k.end)" in keep
    assert 'again.dataset.typed = "1";' in keep, "it survives the redraw after this one too"


def test_a_committed_value_is_not_carried_so_a_refused_save_shows_what_is_stored():
    """What it tests: the mark is dropped when a field outside a form is committed and when a form is sent; a refused setting is drawn back from the stored value."""
    assert 'main.addEventListener("change", (e) => { const t = e.target; if (t && t.dataset && !t.form) delete t.dataset.typed; }, true);' in PAGE
    assert 'main.addEventListener("submit", (e) => { for (const t of (e.target && e.target.elements) || []) if (t.dataset) delete t.dataset.typed; }, true);' in PAGE
    settings = body("function viewSettings() {", "// ---------- statistics ----------")
    assert 'try { await api("/settings", "PUT", body); } catch (e) { redrawSettings(); throw e; }' in settings
    limits = body("function logPanel() {", "const systemNotices")
    assert "catch (err) { settle(); redraw(); throw err; }" in limits


def test_a_handlers_redraw_waits_for_a_pressed_pointer():
    """What it tests: `redrawKeeping` puts the redraw off while a pointer is down in the page, and the release runs it after the click."""
    keeping = body("function redrawKeeping(draw) {", "// A switch whose new state is certain")
    assert "if (pressed()) { redrawOnRelease = () => redrawKeeping(draw); return false; }" in keeping and "keepTyped(draw);" in keeping
    assert "if (redrawOnRelease) { const later = redrawOnRelease; redrawOnRelease = null; drawOnRelease = false; setTimeout(later, 0); }" in PAGE
    assert "redrawKeeping(() => main.replaceChildren(...viewSettings().filter(Boolean)));" in body("function redrawSettings() {", "function cpuThreads(")


def test_fields_that_can_be_typed_in_on_a_redrawn_page_have_an_id():
    """What it tests: a setting's field, the log limits and a watch folder's interval and switch each carry an id, without which nothing can be carried."""
    settings = body("function viewSettings() {", "// ---------- statistics ----------")
    assert 'const id = "set-" + key;' in settings
    for made in ('h("input", { id, type, checked: s[key]', 'input = h("input", { id, type: "number", min: 1, max: 100', 'input = h("select", { id, disabled: locked'):
        assert made in settings, made
    assert 'h("input", { id: "log-mb", type: "number"' in PAGE and 'h("input", { id: "log-days", type: "number"' in PAGE
    assert "id: `watch-min-${w.id}`" in PAGE and "id: `watch-on-${w.id}`" in PAGE


def test_settings_save_when_changed_and_have_no_button_of_their_own():
    """What it tests: the log limits have no "Save" button and no form any more; each saves on change after the pause that keeps a half-typed number out."""
    limits = body("function logPanel() {", "const systemNotices")
    assert "Save log limits" not in PAGE and 'h("form"' not in limits and "onsubmit" not in limits
    assert 'onchange: saveLimit("log_max_mb")' in limits and 'onchange: saveLimit("log_max_days")' in limits
    assert "oninput: saveLimit" not in limits, "never while a number is still being typed: the limits delete log files"
    assert "}), CPU_SAVE_AFTER) };" in limits and "if (!valid || wanted === state.status.settings[key]) { settle(); redraw(); return; }" in limits
    assert limits.count("Saved when you leave the field.") == 2
    settings = body("function viewSettings() {", "// ---------- statistics ----------")
    assert not re.search(r'"Save( settings| changes)?"', settings), "no settings page has a Save button"
    assert 'onchange: (e) => save(key, e.target.checked)' in settings


def test_forms_that_belong_together_or_cannot_be_undone_keep_their_button():
    """What it tests: adding a user, changing a password, a watch folder, the purge, the factory reset and a restore are still sent by a press, not by leaving a field."""
    for label in ('"Add user"', '"Purge log"', '"Change password"'):
        assert label in PAGE, label
    assert "Reset to factory settings" in PAGE or "Factory reset" in PAGE
    restore = body("function openRestore(", "// ---------- settings import ----------")
    assert 'id: "restore-go"' in restore, "a restore starts from its own button, after the window showed what is replaced"
    days = body("function viewSettings() {", "// ---------- statistics ----------")
    assert 'if (key === "app_backup_days" && value > 0' in days and "confirm(`Keep app backups for" in days, "deleting app backups sooner is asked first"
