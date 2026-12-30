"""A job's warning is yellow in every list and in its details.

What is tested: the style sheet named the list's warning line twice. The later rule, written for the
two lines of the settings import that warn about deleting originals, coloured it red, so every list
(Queue, Recently finished, History) showed a verified file's warning in red while its details showed
the same warning in yellow. The import's lines now have a class of their own and stay red, because
they announce a step that deletes for good; the warning line is defined once, in the warning colour.
The first test holds the general rule: no class of the style sheet is given two different colours by
two plain rules, which is how the fault came about. What each test checks is stated in its first line.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(__file__))
CSS = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()


def plain_rules():
    """Every rule outside @media and @supports blocks, as (selector, declarations): the rules that apply on every screen."""
    text, depth, start, top = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S), 0, 0, []
    for at, ch in enumerate(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                top.append(text[start:at + 1])
                start = at + 1
    found = []
    for block in top:
        selectors, _, body = block.partition("{")
        if selectors.strip().startswith("@") or "{" in body:
            continue
        for selector in selectors.split(","):
            found.append((selector.strip(), body.rstrip("}")))
    return found


def colour(body):
    said = re.findall(r"(?:^|;)\s*color\s*:\s*([^;]+)", body)
    return said[-1].strip() if said else None


def test_no_class_is_given_two_colours_by_two_rules():
    """What it tests: a selector that states a text colour states it once; a second rule with another colour is the fault that turned the warnings red."""
    seen: dict[str, str] = {}
    for selector, body in plain_rules():
        said = colour(body)
        if said is None:
            continue
        assert seen.setdefault(selector, said) == said, f"{selector} is coloured {seen[selector]} by one rule and {said} by another"
    assert ".warnline" in seen and ".dangerline" in seen, "the check read the two classes this test is about"


def test_the_warning_line_is_yellow_and_the_details_box_too():
    """What it tests: the list's warning line and the details' warning box both use the warning colour, and both are what the page draws a job's warnings with."""
    rules = dict(plain_rules())
    assert colour(rules[".warnline"]) == "var(--warn)"
    assert "border:1px solid var(--warn)" in rules[".warnbox"]
    assert 'h("div", { class: "warnline" }, "⚠ " + job.detail.warnings.map((w) => w.label).join(", "))' in PAGE
    assert PAGE.count('class: "warnline"') == 1, "nothing else borrows the warning line's class"


def test_the_imports_deletion_lines_stay_red_under_their_own_class():
    """What it tests: the two lines that announce deleted originals in the import window use the class "dangerline", which is red."""
    rules = dict(plain_rules())
    assert colour(rules[".dangerline"]) == "var(--bad)"
    assert PAGE.count('h("p", { class: "dangerline", role: "alert" }') == 2
    assert "plan.deletes_originals ? h(\"p\", { class: \"dangerline\"" in PAGE and "plan.cleans_backups ? h(\"p\", { class: \"dangerline\"" in PAGE
