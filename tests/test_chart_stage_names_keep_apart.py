"""The names of stage changes above the Queue page's chart no longer run into each other.

What is tested: every stage change has a line in the chart, and a name is written above it where there is
room. Room was judged by the distance between two lines alone (66 px). A name near the right edge is
written to the left of its line, and one written to the left ran into the name before it, written to the
right (seen: two "Sampling" on top of each other). Each name's whole width is now held against the end
of the name before it. The same rule is worked through here in Python on made-up positions, beside tests
of the page's source; the chart was checked in a browser (docs/testing.md). What each test checks is stated
in its first line.
"""
import os
import re

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()
RULE = PAGE[PAGE.index("const LABEL_CHAR = "):PAGE.index("function timeline(history, shown) {")]
CHAR, GAP = (float(re.search(name + r" = ([\d.]+)", RULE).group(1)) for name in ("LABEL_CHAR", "LABEL_GAP"))


def stage_labels(events, right_edge):
    """The page's rule, line for line (stageLabels in web/app.js)."""
    out, end = [], float("-inf")
    for at, label in events:
        width = len(label) * CHAR
        flip = at + 3 + width > right_edge
        start = at - 3 - width if flip else at + 3
        if start < end + GAP:
            continue
        out.append((label, start, start + width, flip))
        end = start + width
    return out


def test_the_page_holds_each_name_against_the_end_of_the_name_before_it():
    """What it tests: the page's function measures a name by its characters, turns it left at the right edge, and leaves it out when it would begin before the last name's end plus the gap."""
    assert "const width = e.label.length * LABEL_CHAR, flip = e.at + 3 + width > rightEdge;" in RULE
    assert "const from = flip ? e.at - 3 - width : e.at + 3;" in RULE
    assert "if (from < end + LABEL_GAP) continue;" in RULE and "end = from + width;" in RULE
    assert CHAR == 6.6 and GAP == 6, "one character of the 11 px fixed-width label is 6.6 px wide"
    assert '.chart .tick{fill:var(--muted);font:11px "IBM Plex Mono",monospace}' in open(os.path.join(HERE, "web", "app.css"), encoding="utf-8").read()
    chart = PAGE[PAGE.index("function timeline(history, shown) {"):PAGE.index("const foldArrow = ")]
    assert "stageLabels(history.events.map((e) => ({ at: x(e.t), label: e.label })), left + pw)" in chart
    assert "ex - lastLabel > 66" not in PAGE, "the old rule by the distance of the lines is gone"
    assert 'for (const e of history.events) chart.append(svg("line", { x1: x(e.t), x2: x(e.t)' in chart, "every change keeps its line"


def test_a_name_turned_left_at_the_edge_no_longer_covers_the_one_before_it():
    """What it tests: two "Sampling" 80 px apart near the right edge, the case that overlapped: the first is written, the second is left out; 130 px apart both are written and do not touch."""
    close = stage_labels([(400, "Sampling"), (480, "Sampling")], right_edge=500)
    assert [(label, flip) for label, _, _, flip in close] == [("Sampling", False)]
    apart = stage_labels([(350, "Sampling"), (480, "Sampling")], right_edge=500)
    assert [flip for _, _, _, flip in apart] == [False, True]
    assert apart[1][1] - apart[0][2] >= GAP


def test_no_two_names_ever_overlap_whatever_the_spacing():
    """What it tests: for every spacing from 1 to 200 px of five changes with names of different lengths, each written name begins at least the gap after the one before it ends."""
    names = ["Analyzing", "Sampling", "Encoding", "Verifying", "Finalizing"]
    for step in range(1, 201):
        written = stage_labels([(40 + n * step, name) for n, name in enumerate(names)], right_edge=600)
        assert written and written[0][0] == "Analyzing"
        for before, after in zip(written, written[1:]):
            assert after[1] - before[2] >= GAP, (step, before, after)
