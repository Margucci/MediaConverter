"""The settings pages show each setting by its name, the chosen menu entry stays readable, and messages name pages that exist.

What is tested: three display faults found on the settings pages. The queue order setting showed a
sentence about Retry where its name belongs: the list of short lines takes a setting's other name as
its second entry, and a second help sentence had been put there. The chosen entry of the side menu
turned dark on dark while the pointer was on it, because the page's general rule for a link under
the pointer outweighed the menu's own. And one message sent the reader to "Settings > Common", a
page that is called General. The tests read the page's script, its style sheet and the program, so a
later entry of the same kind fails here. What each test checks is stated in its first line.
"""
import glob
import os
import re

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()
STYLE = open(os.path.join(HERE, "web", "app.css"), encoding="utf-8").read()


def short_lines() -> dict:
    """The entries of SHORT in the page's script: key to the list of its texts."""
    block = SCRIPT[SCRIPT.index("const SHORT = {"):]
    block = block[:block.index("\n};")]
    found = {}
    for key, texts in re.findall(r"^\s*(\w+): \[(.*)\],?\s*$", block, re.M):
        found[key] = re.findall(r'"((?:[^"\\]|\\.)*)"', texts)
    return found


def test_a_settings_other_name_is_a_name_not_a_sentence():
    """What it tests: the second entry of a setting's short line, which the page shows as the setting's name, is a short name for every setting: no full stop, at most 45 characters. The queue order keeps its own name and says in its help that a retried file runs next."""
    lines = short_lines()
    assert len(lines) > 15 and "queue_order" in lines
    for key, texts in lines.items():
        assert 1 <= len(texts) <= 2, key
        if len(texts) == 2:
            assert "." not in texts[1] and len(texts[1]) <= 45, (key, texts[1])
    assert len(lines["queue_order"]) == 1 and "Retry" in lines["queue_order"][0]
    field = re.search(r'\["queue_order", "([^"]+)"', SCRIPT)
    assert field.group(1) == "Queue order"


def test_the_chosen_menu_entry_keeps_its_colours_under_the_pointer():
    """What it tests: the rule that colours the chosen entry of the settings menu names the entry under the pointer too, and outweighs the page's general rule for a link under the pointer."""
    rule = re.search(r"([^{}]*)\{([^{}]*)\}", STYLE[STYLE.index(".setmenu a[aria-current=page]"):])
    selectors = [s.strip() for s in rule.group(1).split(",")]
    assert ".setmenu a[aria-current=page]" in selectors and ".setmenu a[aria-current=page]:hover" in selectors
    assert "color:var(--on-accent)" in rule.group(2) and "background:var(--accent)" in rule.group(2)
    general = "main a:not(.btn-link):hover"
    assert general in STYLE

    def weight(selector: str) -> tuple:
        return (len(re.findall(r"\.[\w-]+|\[[^\]]+\]|:(?!not)[\w-]+", selector)), len(re.findall(r"(?:^|[\s>(])([a-z]+)", selector)))
    assert weight(".setmenu a[aria-current=page]:hover") > weight(general)


def test_no_message_names_a_settings_page_that_does_not_exist():
    """What it tests: every "Settings > Name" written in the program, the page's script and the README names a page of the settings menu (or the Settings tab's own sections)."""
    pages = set(re.findall(r'\{ id: "\w+", title: "([^"]+)"', SCRIPT[SCRIPT.index("const SETTINGS_PAGES = ["):SCRIPT.index("const SETTINGS_ALIAS")]))
    assert {"General", "Quality and files", "Hardware and storage", "Users", "App backup", "System", "About"} <= pages
    texts = {"web/app.js": SCRIPT, "README.md": open(os.path.join(HERE, "README.md"), encoding="utf-8").read()}
    for path in glob.glob(os.path.join(HERE, "vc", "*.py")):
        texts["vc/" + os.path.basename(path)] = open(path, encoding="utf-8").read()
    named = 0
    for where, text in texts.items():
        for match in re.finditer(r"Settings > ([A-Z][^\n]{0,24})", text):
            named += 1
            assert any(match.group(1).startswith(page) for page in pages), (where, match.group(0))
    assert named >= 10
