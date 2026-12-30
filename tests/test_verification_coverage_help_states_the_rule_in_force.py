"""The help text of "Verification coverage" states the figures the code uses.

What is tested: the setting's explanation on the Settings page still gave the figures of an older
version (10,000 frames for the first spacing, a second pass within 0.3 of a limit) after the rule
had changed. The text is now held against the constants of the rule itself, so it cannot fall
behind again: the frames a first pass must score, the margin for a second pass at every 3rd
frame, the frames at which an every-3rd-frame result is final, the margin for a pass at every
frame, and the length under which every frame is scored. What each test checks is stated in its
first line.
"""
import os
import re

from vc import pipeline, quality

ROOT = os.path.dirname(os.path.dirname(__file__))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()


def help_text() -> str:
    line = next(line for line in PAGE.splitlines() if line.lstrip().startswith('["verify_subsample", "Verification coverage"'))
    return re.findall(r'"((?:[^"\\]|\\.)*)"\],?\s*$', line)[0]


def test_every_figure_in_the_text_is_the_one_in_the_code():
    """What it tests: each sentence of the text names the constant's present value."""
    text = help_text()
    assert f"every frame of a file under {pipeline.FIRST_PASS_MIN_SECONDS // 60} minutes" in text
    spacings = ", ".join(f"{n}th" if n != 3 else "3rd" for n in sorted(quality.SPACINGS, reverse=True))
    assert "(every 12th, 6th or 3rd frame)" in text and spacings == "12th, 6th, 3rd"
    assert f"that still scores {quality.MIN_SCORED:,} frames." in text
    assert f"A result at every 12th or 6th frame within {pipeline.WIDE_PASS_MARGIN:g} of a limit is scored again at every 3rd frame." in text
    assert f"A result at every 3rd frame is final once it scored {quality.FINAL_SCORED:,} frames;" in text
    assert f"with fewer, one within {pipeline.FIRST_PASS_MARGIN:g} of a limit is scored again at every frame." in text
    assert pipeline.FIRST_PASS_SUBSAMPLE == 3, "the second pass the text names"


def test_the_text_holds_no_other_figure():
    """What it tests: the numbers in the text are exactly the rule's, so a figure of an older version cannot stay behind."""
    said = sorted(re.findall(r"\d[\d,.]*\d|\d", help_text()))
    rule = sorted(["10", "12", "6", "3", "5,000", "0.2", "12", "6", "3", "3", "10,000", "0.2"])
    assert said == rule, said
