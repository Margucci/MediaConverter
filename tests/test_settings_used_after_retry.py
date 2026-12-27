"""The details of a file whose output was made on a later attempt show the settings really used (0.13.1).

What is tested: the pipeline records the setting of the attempt that made the output
(detail.used) with the size the retry was sized with, and with sample scores only when that
very setting was measured on the samples; the search's first choice stays in detail.prediction;
the page reads detail.used, falls back to the last attempt for records written before 0.13.1,
names the first choice below, and shows the first choice alone when it made the output.

No encoder runs here: a pipeline is given the sample trials of a search.
"""
import os

from vc.encoders import candidates
from vc.pipeline import Pipeline
from vc.quality import Score, SearchResult, Trial

FIRST, SECOND = candidates("hevc_nvenc", "balanced", False)[:2]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
SOURCE = open(os.path.join(ROOT, "vc", "pipeline.py"), encoding="utf-8").read()


def trial(q, mean, p1, size):
    return Trial(q, Score(mean, p1, p1 - 5, 800), size, True)


def pipeline(results):
    p = Pipeline.__new__(Pipeline)
    p._results = results
    return p


def test_a_retry_at_a_setting_measured_on_the_samples_carries_its_sample_scores():
    trials = [trial(26, 96.69, 94.45, 136), trial(26.5, 96.56, 94.27, 126), trial(27, 96.49, 94.02, 111)]
    p = pipeline([SearchResult(FIRST, 26.5, trials[1].score, 126, trials)])
    used = p._settings_used(FIRST, 26, 2, 440_000_000, 2_200_000_000)
    assert used == {"encoder": "hevc_nvenc", "config": FIRST.label, "q": 26, "attempt": 2, "predicted_size": 440_000_000,
                    "predicted_saving_pct": 80.0, "sample_vmaf": 96.69, "sample_p1": 94.45}


def test_a_setting_worked_out_from_the_miss_has_no_sample_scores_to_show():
    trials = [trial(26, 96.9, 93.0, 110), trial(27, 96.5, 92.19, 100)]
    p = pipeline([SearchResult(FIRST, 27, trials[1].score, 100, trials)])
    used = p._settings_used(FIRST, 26.5, 2, 1_050_000_000, 3_000_000_000)
    assert used["q"] == 26.5 and used["predicted_saving_pct"] == 65.0
    assert "sample_vmaf" not in used and "sample_p1" not in used, "a figure is never made up for a setting that was not sampled"


def test_another_configuration_is_named_with_its_own_samples():
    first, second = [trial(27, 96.5, 92.19, 100)], [trial(27, 96.6, 92.52, 101.6)]
    p = pipeline([SearchResult(FIRST, 27, first[0].score, 100, first), SearchResult(SECOND, 27, second[0].score, 101.6, second)])
    used = p._settings_used(SECOND, 27, 3, None, 10**9)
    assert used == {"encoder": "hevc_nvenc", "config": SECOND.label, "q": 27, "attempt": 3, "sample_vmaf": 96.6, "sample_p1": 92.52}


def test_the_record_is_written_only_when_a_later_attempt_made_the_output():
    loop = SOURCE[SOURCE.index("planned = None"):SOURCE.index("def _settings_used")]
    assert 'if attempt > 1:' in loop and 'self.detail["used"] = self._settings_used(cand, q, attempt, planned, info.size)' in loop
    assert loop.index('self.detail["used"]') < loop.index("self._finalize("), "before the record is saved with the finished job"
    assert 'planned = step["size"]' in loop
    assert 'self.detail["prediction"]' not in loop, "the search's first choice is kept as it was"


def test_the_page_shows_the_settings_used_and_names_the_first_choice():
    reader = PAGE[PAGE.index("function settingsUsed(job) {"):PAGE.index("const showJob = guard(")]
    assert 'job.status !== "done" || tries.length < 2' in reader, "only a finished job whose output a later attempt made"
    assert "last.config === first.config && String(last.q) === String(first.q)) return null" in reader
    assert "if (d.used) return d.used;" in reader
    assert "(d.search || []).filter((s) => s.config === last.config)" in reader, "a record from before 0.13.1: its samples are looked up"
    shown = PAGE[PAGE.index('parts.push(h("h3", {}, "Settings used"), kv('):PAGE.index('else if (limitNote)')]   # the section's name since 0.14.0
    assert '["Configuration", used.config]' in shown and "`${used.q} (attempt ${used.attempt})`" in shown
    assert "The search's first choice was ${first.config} at q ${first.q}" in shown and "if (used !== first)" in shown
