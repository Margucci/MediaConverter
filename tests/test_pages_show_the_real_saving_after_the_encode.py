"""Once a file's encode has ended, the pages show what it really saves, not the samples' prediction.

What is tested: the card of a file in work showed "predicted saving" until the file was finished, also
through the whole verification, although the encoded file's size was known by then (seen: a prediction
about twice the real saving, shown for minutes). The job now notes the real size when the encode ends
(detail.encoded), the short job record of the lists carries it, and the card and the details page read
it. What each test checks is stated in its first line.
"""
import os

from vc import api

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(HERE, "web", "app.js"), encoding="utf-8").read()


def test_the_short_job_record_of_the_lists_carries_the_real_size():
    """What it tests: the record the Queue page is drawn from holds detail.encoded beside the prediction, and leaves the bulky parts out as before."""
    job = {"id": 7, "status": "verifying", "detail": {"prediction": {"predicted_saving_pct": 14.6}, "search": [{"trials": []}],
                                                        "encoded": {"attempt": 1, "size": 918_000, "saving_pct": 8.2}}}
    short = api.summary(job)["detail"]
    assert short["encoded"] == {"attempt": 1, "size": 918_000, "saving_pct": 8.2} and short["prediction"] == {"predicted_saving_pct": 14.6}
    assert "search" not in short


def test_the_card_prefers_the_real_saving_to_the_prediction():
    """What it tests: the card's figure comes from one function that reads the real saving first and the prediction only while there is none; the card no longer reads the prediction itself."""
    rule = PAGE[PAGE.index("function savingText(d) {"):PAGE.index("function qualityText(job) {")]
    real, predicted = rule.index("return `real saving ${d.encoded.saving_pct}%`;"), rule.index("`predicted saving ${d.prediction.predicted_saving_pct}%`")
    assert rule.index('if (d.encoded && typeof d.encoded.saving_pct === "number")') < real < predicted
    card = PAGE[PAGE.index("const figures = [paused ? null"):PAGE.index("const note = [job.message, ...figures]")]
    assert "savingText(d)" in card and "predicted_saving_pct" not in card
    assert PAGE.count("`predicted saving ${") == 1, "another place writes the prediction on a card"


def test_the_details_page_names_the_encoded_size_beside_the_prediction():
    """What it tests: "Settings used" keeps the predicted size and saving and adds the encoded size with its saving; a copied video, which has no encode, gets no such row."""
    used = PAGE[PAGE.index('parts.push(h("h3", {}, "Settings used"), kv([["Encoder", used.encoder || first.encoder]'):PAGE.index("if (used !== first) parts.push(")]
    assert '["Predicted size", size(used)], ["Predicted saving", saving(used)],' in used
    assert '["Encoded size", d.encoded && !(d.video_copy && d.video_copy.used) ? `${bytes(d.encoded.size)} (${d.encoded.saving_pct}% smaller than the source' in used


def test_an_attempt_that_was_not_verified_does_not_claim_a_verification_time():
    """What it tests: in the list of encode attempts, the verification time is written only for an attempt that was verified."""
    assert "encode ${secs(a.encode_seconds)}${a.verify_seconds ? `, verification ${secs(a.verify_seconds)}` : \"\"}" in PAGE
    assert "${a.then ? `. ${a.then}` : \"\"}" in PAGE, "the reason an attempt was not verified is written after it"


def test_a_copy_made_after_an_encode_says_so():
    """What it tests: the details of a file whose video was copied after its encode saved too little do not claim that this was predicted."""
    assert "d.video_copy.after_encode" in PAGE and "the encoded video came out too large for the file to save enough" in PAGE
    assert "encoding the video again was predicted to make it no smaller" in PAGE, "the wording for a copy chosen from the prediction stays"
