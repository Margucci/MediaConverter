"""Text marked on a page stays marked when the page is drawn again.

What is tested: the Queue page is drawn again every two seconds, and each drawing replaces the elements
the text stands in. A selection made with the pointer was dropped by the browser at the next drawing, so
the image's address in the update notice's install steps could not be marked and copied (the owner's
report). The page now notes a selection before a drawing as two places (the nearest element with an id
above each end, the way down from it, the offset) and sets it again on the new elements, with its
direction, when the same text is selected afterwards; where the content under it has changed it is
dropped as before.

The functions of the page are run here with Node.js on a small stand-in for the page's tree (elements,
texts, a selection that reads its text in document order); where Node.js is not installed those tests
are skipped and say so, and the last tests still read the page for the functions and their use. The
behaviour in a real browser was checked by hand (docs/testing.md). What each test checks is stated in
its first line.
"""
import json
import os
import shutil
import subprocess

import pytest

PAGE = open(os.path.join(os.path.dirname(__file__), "..", "web", "app.js"), encoding="utf-8").read()
FUNCTIONS = PAGE[PAGE.index("function selectionPlace(node, offset) {"):PAGE.index("function keepTyped(draw) {")]
node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed to run the page's functions")

# A stand-in for the page: el(id, ...children) and text nodes, `main` as the root, a selection with an anchor and a
# focus whose text is what lies between them in document order. `build(words)` makes the update notice's shape anew.
STAND_IN = r"""
const T = (s) => ({ nodeType: 3, data: s, get length() { return this.data.length; }, childNodes: [] });
const el = (id, ...kids) => { const e = { nodeType: 1, id: id || "", childNodes: kids }; for (const k of kids) k.parentNode = e; return e; };
const under = (root, n) => { for (let at = n; at; at = at.parentNode) if (at === root) return true; return false; };
const main = el("");
main.contains = (n) => under(main, n);
const texts = (n, out = []) => { if (n.nodeType === 3) out.push(n); else n.childNodes.forEach((k) => texts(k, out)); return out; };
const byId = (n, id) => (n.nodeType === 1 && n.id === id ? n : n.childNodes.map((k) => byId(k, id)).find(Boolean));
const document = { getElementById: (id) => byId(main, id) || null };
const sel = { rangeCount: 0, isCollapsed: true, anchorNode: null, focusNode: null, anchorOffset: 0, focusOffset: 0, sets: 0,
  setBaseAndExtent(a, ao, f, fo) { Object.assign(this, { anchorNode: a, anchorOffset: ao, focusNode: f, focusOffset: fo, rangeCount: 1, isCollapsed: a === f && ao === fo }); this.sets += 1; },
  removeAllRanges() { Object.assign(this, { anchorNode: null, focusNode: null, anchorOffset: 0, focusOffset: 0, rangeCount: 0, isCollapsed: true }); },
  toString() {
    if (!this.rangeCount) return "";
    const all = texts(main), pos = (n, o) => [all.indexOf(n), o];
    let [a, b] = [pos(this.anchorNode, this.anchorOffset), pos(this.focusNode, this.focusOffset)];
    if (a[0] > b[0] || (a[0] === b[0] && a[1] > b[1])) [a, b] = [b, a];
    return all.slice(a[0], b[0] + 1).map((t, i, list) => t.data.slice(i === 0 ? a[1] : 0, i === list.length - 1 ? b[1] : undefined)).join("");
  } };
const window = { getSelection: () => sel };
const build = (address, extra) => {
  const steps = el("fold-notice-steps", el("", T("Install steps")), el("", el("", T("Fetch the new image: "), el("image-address", T(address)), T(". ")), el("", T("Reload this page."))));
  main.childNodes = [...(extra ? [el("", T("Another notice"))] : []), el("update-notice", el("", T("Version 9 is available. ")), steps), el("rundown", T("2 in queue"))];
  main.childNodes.forEach((k) => { k.parentNode = main; });
};
const addressText = () => document.getElementById("image-address").childNodes[0];
"""


def run(script: str):
    ran = subprocess.run(["node", "-e", STAND_IN + FUNCTIONS + script], capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


@node
def test_the_same_text_is_marked_again_on_the_new_elements():
    """What it tests: after a drawing that builds the same content anew, the selection stands on the new text node with its offsets."""
    got = run("""
      build("registry.example/app:latest");
      const before = addressText();
      sel.setBaseAndExtent(before, 0, before, before.length);
      keepSelection(() => build("registry.example/app:latest"));
      const after = addressText();
      process.stdout.write(JSON.stringify({ text: String(sel), onNew: sel.anchorNode === after && sel.focusNode === after, notOld: after !== before, from: sel.anchorOffset, to: sel.focusOffset }));
    """)
    assert got == {"text": "registry.example/app:latest", "onNew": True, "notOld": True, "from": 0, "to": 27}


@node
def test_a_selection_made_backwards_keeps_its_direction():
    """What it tests: a selection dragged from right to left has its anchor at the right end afterwards too, so Shift and an arrow key go on from the same end."""
    got = run("""
      build("registry.example/app:latest");
      const before = addressText();
      sel.setBaseAndExtent(before, 20, before, 9);
      keepSelection(() => build("registry.example/app:latest"));
      process.stdout.write(JSON.stringify({ text: String(sel), anchor: sel.anchorOffset, focus: sel.focusOffset }));
    """)
    assert got == {"text": "example/app", "anchor": 20, "focus": 9}


@node
def test_a_selection_over_several_elements_is_kept():
    """What it tests: a selection that starts in one step of the list and ends in the next is set again from and to the same places."""
    got = run("""
      build("registry.example/app:latest");
      const steps = document.getElementById("fold-notice-steps").childNodes[1];
      sel.setBaseAndExtent(steps.childNodes[0].childNodes[0], 10, steps.childNodes[1].childNodes[0], 6);
      const before = String(sel);
      keepSelection(() => build("registry.example/app:latest"));
      process.stdout.write(JSON.stringify({ before, after: String(sel) }));
    """)
    assert got["before"] == "new image: registry.example/app:latest. Reload"
    assert got["after"] == got["before"]


@node
def test_content_drawn_above_the_marked_text_does_not_lose_it():
    """What it tests: the place goes by the nearest element with an id, so a notice that appears above the marked text leaves the selection where it was."""
    got = run("""
      build("registry.example/app:latest");
      const before = addressText();
      sel.setBaseAndExtent(before, 0, before, 8);
      keepSelection(() => build("registry.example/app:latest", true));
      process.stdout.write(JSON.stringify({ text: String(sel), onNew: sel.anchorNode === addressText() }));
    """)
    assert got == {"text": "registry", "onNew": True}


@node
def test_a_selection_is_dropped_when_the_text_under_it_has_changed():
    """What it tests: the selection is set again only when the same text is selected afterwards; other text at the same place is not marked in its stead."""
    got = run("""
      build("registry.example/app:latest");
      const before = addressText();
      sel.setBaseAndExtent(before, 0, before, before.length);
      keepSelection(() => build("another.example/thing:12345"));
      process.stdout.write(JSON.stringify({ text: String(sel), ranges: sel.rangeCount }));
    """)
    assert got == {"text": "", "ranges": 0}


@node
def test_nothing_is_set_when_the_place_is_gone_or_shorter():
    """What it tests: an element that is no longer on the page, or a text shorter than the offset, ends the selection without an error."""
    got = run("""
      build("registry.example/app:latest");
      let t = addressText();
      sel.setBaseAndExtent(t, 0, t, t.length);
      sel.sets = 0;
      keepSelection(() => { main.childNodes = [el("rundown", T("2 in queue"))]; main.childNodes[0].parentNode = main; sel.removeAllRanges(); });
      const gone = { sets: sel.sets, text: String(sel) };
      build("registry.example/app:latest");
      t = addressText();
      sel.setBaseAndExtent(t, 0, t, t.length);
      sel.sets = 0;
      keepSelection(() => { build("short"); sel.removeAllRanges(); });
      process.stdout.write(JSON.stringify({ gone, shorter: { sets: sel.sets, text: String(sel) } }));
    """)
    assert got == {"gone": {"sets": 0, "text": ""}, "shorter": {"sets": 0, "text": ""}}


@node
def test_no_selection_and_a_selection_outside_the_page_content_are_left_alone():
    """What it tests: a bare cursor and a selection in the header or a window are not noted, so a drawing sets nothing."""
    got = run("""
      build("registry.example/app:latest");
      const none = selectionNoted();
      const t = addressText();
      sel.setBaseAndExtent(t, 3, t, 3);
      const bare = selectionNoted();
      const outside = T("Media Converter"); el("header", outside);
      sel.setBaseAndExtent(outside, 0, outside, 5);
      sel.sets = 0;
      const header = selectionNoted();
      keepSelection(() => build("registry.example/app:latest"));
      process.stdout.write(JSON.stringify({ none, bare, header, sets: sel.sets, text: String(sel) === "" ? "" : "kept" }));
    """)
    assert got["none"] is None and got["bare"] is None and got["header"] is None
    assert got["sets"] == 0, "the selection outside the content is the browser's to keep: nothing there is replaced"


def test_every_drawing_of_a_page_notes_the_selection_and_sets_it_again():
    """What it tests: the one function every redraw of a page goes through notes the selection before the drawing and sets it again after it."""
    keep = PAGE[PAGE.index("function keepTyped(draw) {"):PAGE.index("function redrawKeeping(")]
    assert keep.index("const marked = selectionNoted();") < keep.index("draw();") < keep.index("selectAgain(marked);")
    assert keep.index("selectAgain(marked);") < keep.index("again.focus();"), "before the cursor is put back into a field, which has a selection of its own"


def test_the_lists_that_are_drawn_in_place_keep_a_selection_too():
    """What it tests: History's list and the Library's rows are replaced without a drawing of the whole page, and both do it through keepSelection."""
    assert "keepSelection(() => list.replaceChildren(...historyList().filter(Boolean)));" in PAGE
    assert "keepSelection(() => body.replaceChildren(...libRows(fresh)));" in PAGE


def test_the_address_in_the_install_steps_has_an_id_to_find_it_by():
    """What it tests: the marked address stands in an element with an id, so its place does not depend on what else the page shows above it."""
    steps = PAGE[PAGE.index("function installSteps(image) {"):PAGE.index("// What changed in the versions")]
    assert 'h("span", { class: "mono", id: "image-address" }, address)' in steps
