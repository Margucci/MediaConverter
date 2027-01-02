"""The install steps offer a button that copies the image's address.

What is tested: the owner asked for a button behind the address in the install steps, on the Queue page's
update notice and in Settings. Both places draw the same steps (`installSteps`), so the button stands in
both, and in the message "It is safe to update now" as well. A browser opens its clipboard to a page only
on https and on localhost; the app is often opened by its plain address in the home network, so the copy
has a second way (a field that is selected and copied) and says so when neither works.

`copyText` is run here with Node.js on stand-ins for the browser; where Node.js is not installed those
tests are skipped and say so, and the other tests read the page. The behaviour in a real browser, on
localhost and on a plain address, was checked by hand (docs/testing.md). What each test checks is stated
in its first line.
"""
import json
import os
import shutil
import subprocess

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()
STEPS = PAGE[PAGE.index("function installSteps(image) {"):PAGE.index("// What changed in the versions")]
FUNCTION = PAGE[PAGE.index("async function copyText(text, done) {"):PAGE.index("// A handler that asks the server.")]
node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed to run the page's function")

# Stand-ins: a browser with or without an open clipboard, the older copy command, the page's toast and its h().
STAND_IN = """
const log = { said: [], wrote: [], copied: [], fields: 0, removed: 0, focusBack: 0 };
const toast = (t) => log.said.push(t);
const button = { focus() { log.focusBack += 1; } };
let selected = null;
const h = (tag, attrs) => ({ tag, attrs, value: "", select() { selected = this; }, remove() { log.removed += 1; } });
const document = { activeElement: button, body: { append() { log.fields += 1; } },
  execCommand(what) { if (!OLD_WAY) throw new Error("not allowed"); if (OLD_WAY === "refuses") return false; log.copied.push([what, selected && selected.value]); return true; } };
const window = { isSecureContext: SECURE };
const navigator = CLIPBOARD === "none" ? {} : { clipboard: { writeText: async (t) => { if (CLIPBOARD === "refuses") throw new Error("denied"); log.wrote.push(t); } } };
"""


def copy(secure: bool, clipboard: str, old_way):
    head = f"const SECURE = {json.dumps(secure)}, CLIPBOARD = {json.dumps(clipboard)}, OLD_WAY = {json.dumps(old_way)};"
    tail = '\ncopyText("registry.example/app:latest", "The address was copied.").then((ok) => process.stdout.write(JSON.stringify({ ok, ...log })));'
    ran = subprocess.run(["node", "-e", head + STAND_IN + FUNCTION + tail], capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


@node
def test_on_https_or_localhost_the_browsers_clipboard_takes_the_text():
    """What it tests: with an open clipboard the text goes there, the page says so, and no field is made."""
    got = copy(True, "works", True)
    assert got["ok"] is True and got["wrote"] == ["registry.example/app:latest"]
    assert got["said"] == ["The address was copied."] and got["fields"] == 0


@node
@pytest.mark.parametrize("secure, clipboard", [(False, "works"), (False, "none"), (True, "none"), (True, "refuses")])
def test_on_a_plain_address_the_text_is_copied_the_older_way(secure, clipboard):
    """What it tests: without an open clipboard, or when it refuses, a field with the text is selected and copied, taken away again, and the button has the cursor back."""
    got = copy(secure, clipboard, True)
    assert got["ok"] is True and got["wrote"] == []
    assert got["copied"] == [["copy", "registry.example/app:latest"]]
    assert got["fields"] == 1 and got["removed"] == 1 and got["focusBack"] == 1
    assert got["said"] == ["The address was copied."]


@node
@pytest.mark.parametrize("old_way", ["refuses", None])
def test_when_no_way_works_the_page_says_to_copy_by_hand(old_way):
    """What it tests: a browser that allows neither way gets a plain message and no claim of a copy; the field is still taken away."""
    got = copy(False, "none", old_way)
    assert got["ok"] is False and got["copied"] == [] and got["removed"] == 1
    assert got["said"] == ["This browser did not allow the copy. Select the text and copy it by hand."]


def test_the_button_stands_behind_the_address_and_copies_what_is_shown():
    """What it tests: one value is both the address shown and the text copied, and the button follows the address in the first step."""
    assert 'const address = image || "ghcr.io/margucci/mediaconverter:latest";' in STEPS
    shown = STEPS.index('h("span", { class: "mono", id: "image-address" }, address)')
    button = STEPS.index('h("button", { type: "button", class: "quiet small copy", id: "copy-image-address"')
    assert shown < button < STEPS.index('h("li", {}, "Start the app again from it.')
    assert 'onclick: () => copyText(address, "The address was copied.") }, "Copy URL")' in STEPS


def test_the_queue_page_and_settings_draw_the_same_steps():
    """What it tests: the update notice, the message that it is safe to update, and Settings all call the one function, so the button is in each."""
    assert PAGE.count("installSteps(u.image)") == 3
    notices = PAGE[PAGE.index("function updateNotices(st) {"):PAGE.index("// When the queue will be done")]
    assert notices.count("installSteps(u.image)") == 2
    panel = PAGE[PAGE.index('id: "update-panel"'):PAGE.index('id: "update-panel"') + 2600]
    assert 'h("summary", {}, "Install steps"), installSteps(u.image)' in panel


def test_the_field_of_the_older_way_stands_outside_the_page_content():
    """What it tests: the field is put into the document's body, not the page's content, where a field with the cursor would hold up the next drawing."""
    assert "document.body.append(field);" in FUNCTION and "main.append" not in FUNCTION
    assert "field.remove();" in FUNCTION


def test_the_button_sits_on_the_line_of_the_address():
    """What it tests: the style sheet gives the button in the steps a height that fits a line of text."""
    assert "ol.steps button.copy{min-height:26px;margin-left:6px;vertical-align:baseline}" in STYLE
