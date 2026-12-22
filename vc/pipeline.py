"""The per-file conversion pipeline: analyze, sample, encode, verify, finalize."""
from __future__ import annotations

import math
import os
import re
import shutil
import time

from . import __version__, audio, audiocheck, classify, config, dynamic, hardware, health, issues, learn, quality, telemetry
from .db import ACTIVE
from .encoders import SPECS, Candidate, candidates, fmt_q, rate_limit, video_args
from .log import log
from .redact import quote
from .probe import TAG_MARKER, MediaInfo, previously_transcoded, probe
from .quality import whole
from .tools import Cancelled, ErrorLines, Stalled, ToolError, run_ffmpeg

CODEC_NAMES = {"hevc": "hevc", "av1": "av1"}
STALE_TAGS = ("BPS", "NUMBER_OF_BYTES", "NUMBER_OF_FRAMES", "DURATION", "_STATISTICS_WRITING_APP",
              "_STATISTICS_WRITING_DATE_UTC", "_STATISTICS_TAGS")


# A sample 1%-low closer than this to the floor forces the full-file check onto every frame.
CLOSE_CALL_MARGIN = 1.0


class Skip(Exception):
    """The file is left as it is, for a stated reason. Not an error."""


class Failed(Exception):
    """The conversion could not be completed. The original is untouched.

    `issue` names the kind of entry this failure leaves on the Issues list (see issues.KINDS),
    for failures that a change to the program could remove.
    """

    def __init__(self, message: str, issue: str = "", data: dict | None = None):
        super().__init__(message)
        self.issue, self.data = issue, data or {}


# Shares of the "sampling" stage: cutting the samples, then the search.
EXTRACT_SHARE = 0.04
# How far a configuration's bar has moved after x trials: 38% after one, 62% after two, 76% after
# three. The number of trials is not known in advance, so the bar slows instead of stopping.
TRIAL_DECAY = 0.62
# Sample scores must beat the chosen setting's by the whole-file miss plus this much before
# another sampled setting is taken as covering the miss.
COVER_MEAN, COVER_P1 = 0.15, 0.2
MAX_RETRY_STEPS = 4.0
SIZE_PER_Q = 0.11  # share by which the output grows per step of quality, when the file's own trials do not say


HDR_NAMES = {"hdr10": "HDR10", "hdr10plus": "HDR10+", "hlg": "HLG", "dv": "Dolby Vision"}


def check_supported(info: MediaInfo, s: dict, test: bool = False) -> None:
    """Raise Skip (or Failed) when this file is not converted under these settings. The file itself is not read."""
    codec = s["codec"]
    if info.width <= 0 or info.height <= 0:
        raise Skip(f"The picture size could not be read from the file (it states {info.width}x{info.height}), so it cannot be converted; original kept")
    if info.converted_by and not test:
        raise Skip(f"Already converted by MediaConverter {info.converted_by}")
    if info.hdr != "sdr" and s.get("hdr_sources", "skip") != "convert":
        raise Skip(f"{HDR_NAMES.get(info.hdr, 'HDR')} source; HDR is not converted, because the quality measure is not proven for HDR. Original kept")
    if dynamic.present(info):
        kind = dynamic.describe(info)
        if s["dynamic_hdr"] != "carry":
            raise Skip(f"{kind} source; original kept so the dynamic metadata is not lost. "
                       f"Converting these files can be turned on in Settings")
        reason = dynamic.unsupported(info, codec)
        if reason:
            raise Skip(f"{reason}; original kept")
    if info.interlaced:
        raise Skip("Interlaced video is not supported yet")
    if info.bit_depth > 10:
        raise Skip(f"{info.bit_depth}-bit video is not supported")
    if info.codec == "av1" and codec == "hevc":
        raise Skip("Source is AV1, which is already more efficient than HEVC")
    if info.extra_video:
        raise Skip("File has more than one video stream; original kept so none is dropped")
    if s["skip_transcoded"] and info.codec in ("hevc", "av1") and previously_transcoded(info.video_encoder):
        raise Skip(f"Already the product of a lossy transcode ({info.video_encoder}); a second generation would lose quality")
    if info.codec == CODEC_NAMES[codec]:
        if s["skip_same_codec"]:
            raise Skip(f"Source is already {codec.upper()}")
        pixels = info.width * info.height * (info.fps or 24)
        bpp = info.video_bitrate / pixels if pixels else 0
        floor = float(s["same_codec_min_bpp"])
        if floor and bpp < floor:
            raise Skip(f"Source is already {codec.upper()} at {bpp:.3f} bits per pixel, below the {floor:g} floor; little to gain")
    if info.duration < 20:
        raise Skip("Shorter than 20 seconds")
    if info.video_bitrate <= 0:
        raise Failed("could not determine the source video bitrate")


def temp_name(dest: str) -> str:
    """Where an output is written until it has passed verification."""
    folder, name = os.path.split(dest)
    return os.path.join(folder, f".{name}.vcpart")


def purge_leftovers(db) -> int:
    """Delete what an interrupted run left behind. Call at startup, before any job runs.

    A job normally removes its own work folder and unfinished output when it ends. A
    container restart or crash in the middle of a job skips that, so the next start does it:
    every work folder under the temp folder, and the unfinished output of each job that was
    running, with the intermediate files beside it. Returns the number of items removed.
    """
    removed = 0
    try:
        names = os.listdir(config.TEMP_DIR)
    except OSError:
        names = []
    for name in names:
        if name.startswith("job_"):
            shutil.rmtree(os.path.join(config.TEMP_DIR, name), ignore_errors=True)
            removed += 1
    settings = db.settings()
    for job in db.list_jobs(list(ACTIVE), 1000, 0):
        if job.get("kind") == "test":
            continue  # test output lives in the work folder, already gone
        try:
            temp = temp_name(Pipeline(db, job, settings, None)._destination())
        except Exception:
            continue
        for path in (temp, temp + ".audio"):
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
        if os.path.isdir(temp + ".dyn"):
            shutil.rmtree(temp + ".dyn", ignore_errors=True)
            removed += 1
    if removed:
        log.info("Startup: removed %d leftover temp item(s) from an interrupted run", removed)
    return removed


def source_facts(info: MediaInfo) -> dict:
    return {
        "codec": info.codec, "width": info.width, "height": info.height, "bit_depth": info.bit_depth,
        "fps": round(info.fps, 3), "duration": round(info.duration, 2), "video_bitrate": info.video_bitrate,
        "hdr": info.hdr, "encoder_tag": info.video_encoder, "audio_tracks": len(info.audio), "subtitle_tracks": len(info.subtitles),
        "attachments": info.attachments, "chapters": info.chapters,
        # Set when the file stated a bitrate its size cannot hold, and the size was used instead.
        **({"video_bitrate_stated": info.video_bitrate_stated} if info.video_bitrate_derived else {}),
    }


class Pipeline:
    def __init__(self, db, job: dict, settings: dict, cancel, enter_encode=None):
        self.db = db
        # Called before the first full encode. Blocks until the encode stage has room, so that a file
        # analyzed ahead of time waits its turn. None when nothing limits the stage.
        self.enter_encode = enter_encode
        self._in_encode = False
        self._marked = ""
        self.job = job
        self.s = {**settings, **{k: v for k, v in job["options"].items() if k in config.DEFAULTS}}
        self.cancel = cancel
        # Test jobs measure and report. They never write to the library, the ledger or the savings totals.
        self.test = job.get("kind") == "test"
        self.test_full = self.test and job["options"].get("test_depth") == "full"
        # Only conversions are remembered in the record of analyzed files. Tests and health checks leave it alone.
        self.remember = job.get("kind", "convert") == "convert"
        self.detail: dict = {"test": {"depth": "full" if self.test_full else "samples"}} if self.test else {}
        self.workdir = os.path.join(config.TEMP_DIR, f"job_{job['id']}")
        self.temp_out = ""
        self._last_write = 0.0
        self._carried: dynamic.Carried | None = None  # Dolby Vision / HDR10+ metadata lifted from the source
        self._results: list[quality.SearchResult] = []   # every search of this job, for choosing a retry
        self._decoded_frames = 0                         # pictures the last full encode was given: what the source decodes to
        self._out_rates: dict = {}                       # average and peak bitrate of the last full encode's video
        self._extra_stats = True                         # write per-packet figures during a full encode (switched off if the tool refuses)
        self._trial_state = {"method": "separate" if self.s.get("sample_method") == "separate" else "combined",
                             "on_fallback": self._sampling_fell_back}

    # issues and warnings ------------------------------------------------------
    def issue(self, kind: str, message: str, data: dict | None = None) -> None:
        issues.record(self.db, self.job, kind, message, data)

    def warn(self, kind: str, text: str, data: dict | None = None) -> None:
        """A warning shown on the job (queue row and Details) and kept on the Issues list."""
        warnings = self.detail.setdefault("warnings", [])
        warnings[:] = [w for w in warnings if w["kind"] != kind] + [{"kind": kind, "label": issues.KINDS[kind], "text": text}]
        log.warning("Job %d warning (%s): %s", self.job["id"], issues.KINDS[kind], text)
        self.issue(kind, text, data)

    def _sampling_fell_back(self, reason: str) -> None:
        self.detail["sampling_fallback"] = reason
        self.warn("sampling_fallback", "The one-process sample method was given up for this file and each sample was encoded "
                  f"and scored on its own instead: {reason}", {"reason": reason})

    # reporting ------------------------------------------------------------
    def report(self, status: str | None = None, progress: float | None = None, message: str | None = None, force: bool = True):
        now = time.time()
        if not force and now - self._last_write < 1.0:
            return
        self._last_write = now
        fields: dict = {"detail": self.detail}
        if status is not None:
            fields["status"] = status
            if status != self._marked:  # one mark per stage on the dashboard timeline
                self._marked = status
                telemetry.mark(status.capitalize(), self.job["id"])
            log.info("Job %d %s: %s", self.job["id"], status, message or "")
        if progress is not None:
            fields["progress"] = round(progress, 4)
        if message is not None:
            fields["message"] = message
        self.db.update_job(self.job["id"], **fields)

    def _stage_progress(self, fraction: float, fps: float, speed: float):
        self.detail["live"] = {"fps": round(fps, 1), "speed": round(speed, 2)}
        self.report(progress=fraction, force=False)

    # entry point ------------------------------------------------------------
    def run(self) -> None:
        job_id = self.job["id"]
        log.info("Job %d started%s: %s", job_id, " (test)" if self.test else "", quote(self.job["path"]))
        try:
            os.makedirs(self.workdir, exist_ok=True)
            self._run()
        except Skip as exc:
            if self.remember:
                self.db.ledger_put(self.job["path"], "kept", str(exc), __version__)
            self.db.update_job(job_id, status="skipped", message=str(exc), detail=self.detail, finished=time.time(), progress=1)
        except Cancelled:
            self.db.update_job(job_id, status="cancelled", message="Cancelled", detail=self.detail, finished=time.time())
        except (Failed, ToolError, OSError, ValueError, RuntimeError) as exc:
            text = str(exc)
            if isinstance(exc, ToolError) and exc.stderr:
                self.detail["error_output"] = exc.stderr
                log.error("Job %d tool output:\n%s", job_id, exc.stderr)
            if isinstance(exc, Failed) and exc.issue:
                self.detail["needs_program_change"] = True
                self.issue(exc.issue, text, exc.data)
            elif isinstance(exc, Stalled):
                text = f"Original kept: {text}. {issues.ADVICE}"
                self.detail["needs_program_change"] = True
                self.issue("stall", text, {"output": (exc.stderr or "").splitlines()[-5:]})
            elif isinstance(exc, ToolError):
                self.issue("tool_error", text, {"output": (exc.stderr or "").splitlines()[-15:]})
            if self.remember:
                self.db.ledger_put(self.job["path"], "failed", text, __version__)
            self.db.update_job(job_id, status="failed", message=text, detail=self.detail, finished=time.time())
        finally:
            self.detail.pop("live", None)
            shutil.rmtree(self.workdir, ignore_errors=True)
            if self.temp_out and os.path.exists(self.temp_out):
                os.remove(self.temp_out)
            if self.temp_out:
                shutil.rmtree(self.temp_out + ".dyn", ignore_errors=True)
            done = self.db.get_job(job_id) or {}
            if done.get("status") == "done":
                try:  # this file ran clean: close what earlier runs of it recorded
                    self.db.resolve_issues(self.job["path"], job_id)
                except Exception:
                    log.exception("Job %d: earlier issues could not be closed", job_id)
            try:
                learn.record(self.db, done, self.s)
            except Exception:  # bookkeeping must never change a job's result
                log.exception("Job %d: the outcome could not be recorded", job_id)
            telemetry.mark({"done": "Finished", "skipped": "Kept", "failed": "Failed", "cancelled": "Cancelled"}.get(done.get("status"), "Ended"), job_id)
            level = log.error if done.get("status") == "failed" else log.info
            level("Job %d finished, %s: %s", job_id, done.get("status", "unknown"), done.get("message", ""))

    def _run(self) -> None:
        s, path = self.s, self.job["path"]
        codec = s["codec"]
        self.report("analyzing", 0, "Reading source")
        info = probe(path)
        self.detail["source"] = source_facts(info)
        self._check_supported(info, codec)
        self._check_container(info)
        if s["hw_decode"]:
            tested = hardware.gpu_decode()
            info.gpu_decode, info.gpu_measure = tested["available"], tested["measure"]
            if tested["applicable"]:
                self.detail["decode"] = {"encode": "GPU" if info.gpu_decode else "CPU", "measure": "GPU" if info.gpu_measure else "CPU", "self_test": tested["detail"]}
        if s["source_check"] in ("quick", "thorough") and not self.test:
            self.report("analyzing", 0, "Checking the source for damage" + (" (full decode)" if s["source_check"] == "thorough" else ""))
            report = health.check(info, s["source_check"], self.cancel, self._stage_progress)
            self.detail["health"] = report
            if report["verdict"] == "damaged" and s["damaged_sources"] != "convert":
                raise Skip("Source is damaged; original kept so the damage is not encoded into a new file. " + report["summary"].split(": ", 1)[1])

        content = s["content_override"]
        if content == "auto":
            result = classify.classify(info)
            content = result["content"]
            self.detail["classification"] = result
        self.detail["content"] = content
        animation = content == "animation"

        audio.measure_missing_bitrates(info)
        plan, audio_note = audio.resolve(info, s["audio_mode"], float(s["audio_offer_pct"]))
        if any(a["action"] == "opus" for a in plan) and not audiocheck.available():
            # An Opus track that cannot be measured is not written at all.
            for a in plan:
                if a["action"] == "opus":
                    a.update(action="copy", args=["copy"], saved_bytes=0, reason="copied: the audio quality metric is not available")
            audio_note = "Audio copied: the perceptual audio metric is not installed, so Opus output could not be verified"
        if audio_note:
            self.detail["audio_note"] = audio_note
        self.detail["audio_plan"] = [{k: a[k] for k in ("position", "codec", "title", "action", "reason", "saved_bytes")} for a in plan]
        est = audio.estimate(info)
        self.detail["audio_estimate"] = est
        self.detail["audio_offer"] = s["audio_mode"] == "copy" and est["transparent"]["saved_pct"] >= s["audio_offer_pct"]
        audio_saved = sum(a["saved_bytes"] for a in plan)

        self.report("sampling", 0, "Extracting samples")
        started = time.time()
        samples = quality.extract_samples(
            info, self.workdir, config.SEARCH_SAMPLES.get(s["search_depth"], 6), float(s["sample_seconds"]), cancel=self.cancel,
            on_sample=lambda done, count: self.report(progress=EXTRACT_SHARE * done / count, message=f"Extracting sample {done + 1} of {count}"))
        sample_bytes = sum(x.bytes for x in samples)  # the source bytes of the spans that are scored

        encoders = hardware.pick_encoders(codec, s["hardware"])
        if not s["cpu_fallback"] and len(encoders) > 1:
            encoders = [e for e in encoders if SPECS[e].vendor != "cpu"]
        if not encoders:
            raise Failed(f"no working {codec.upper()} encoder was found on this system")

        self.detail["search"] = []
        self.detail["attempts"] = []
        last_reason = "no encoder configuration reached the quality target on the samples"
        src_video_bytes = info.video_bitrate / 8 * info.duration
        # Largest sample output that still predicts the minimum saving for the whole file.
        # Tests measure regardless, so they search without a budget.
        budget = None
        if not self.test:
            budget = sample_bytes * (src_video_bytes + audio_saved - info.size * s["min_savings_pct"] / 100) / src_video_bytes
        self._no_saving = False
        self._ceiling: dict | None = None
        self._encoder_errors: list[tuple[str, str]] = []
        self._search_runs = 0
        for number, encoder in enumerate(encoders):
            start = learn.predict(self.db, info, content, encoder, s)
            if start:
                self.detail["learned_start"] = {"encoder": encoder, **start}
            best = self._search(encoder, samples, info, animation, budget, start["q"] if start else None, (number, len(encoders)))
            self.detail.setdefault("timing", {})["search_seconds"] = round(time.time() - started, 1)
            if best is None:
                continue
            if self.test and self.job["options"].get("test_compare"):
                self._compare_methods(encoder, samples, info, animation)
            predicted_video = src_video_bytes * best.sample_bytes / sample_bytes
            predicted_total = max(0.0, info.size - src_video_bytes + predicted_video - audio_saved)
            saving = 100 * (1 - predicted_total / info.size)
            self.detail["prediction"] = {"encoder": encoder, "config": best.candidate.label, "q": whole(best.q),
                                         "predicted_size": int(predicted_total), "predicted_saving_pct": round(saving, 1),
                                         "sample_vmaf": round(best.score.mean, 2), "sample_p1": round(best.score.p1, 2)}
            chosen = next((t for t in best.trials if t.q == best.q and t.peak_mbps is not None), None)
            if chosen:  # Test bench: the bitrate this file needs at the chosen setting, measured with no limit in the way
                self.detail["bitrate_need"] = {"from": "samples", "avg_mbps": chosen.avg_mbps, "peak_mbps": chosen.peak_mbps}
            if self.test and not self.test_full:
                self.db.update_job(self.job["id"], status="done", progress=1, detail=self.detail, finished=time.time(),
                                   message=f"Test (samples): predicted {saving:.0f}% saving at q {fmt_q(best.q)}, VMAF {best.score.mean:.1f}")
                return
            if saving < s["min_savings_pct"] and not self.test:
                raise Skip(f"Predicted saving {saving:.1f}% is below the {s['min_savings_pct']:g}% threshold; original kept")
            self._take_encode_place()
            outcome = self._encode_and_verify(info, best, plan)
            if outcome is True:
                return
            last_reason = outcome
        if self._no_saving and last_reason.startswith("no encoder configuration"):
            raise Skip(f"No setting that meets the quality target would save {s['min_savings_pct']:g}% or more; original kept")
        if self._ceiling and last_reason.startswith("no encoder configuration"):
            c = self._ceiling
            raise Failed(f"Original kept: the encoder reached a bitrate ceiling before the samples met the quality target. From q {fmt_q(c['q_above'])} "
                         f"to q {fmt_q(c['q'])} the output stayed at about {c['mbps']:g} Mb/s although more quality was asked for "
                         f"(stated maximum {c['limit_mbps']} Mb/s), so the search was ended early. {issues.ADVICE}", issue="ceiling", data=c)
        if self._encoder_errors and self._search_runs == len(self._encoder_errors) and last_reason.startswith("no encoder configuration"):
            label, output = self._encoder_errors[-1]
            self.detail["error_output"] = output
            line = (output.strip().splitlines() or ["no output"])[-1][:300]
            raise Failed(f"Original kept: the encoder failed on every configuration, so nothing could be measured. This is an encoder error, "
                         f"not a quality result. Last message: {line}. {issues.ADVICE}", issue="encoder_error",
                         data={"config": label, "output": output.splitlines()[-15:]})
        if "full file" in last_reason:
            self.issue("full_file_miss", f"Original kept: {last_reason}", {"attempts": self.detail.get("attempts", [])[-int(s["max_attempts"]):]})
        raise Failed(f"Original kept: {last_reason}")

    def _take_encode_place(self) -> None:
        if self.enter_encode is None or self._in_encode:
            return
        waited = self.enter_encode(lambda: self.report("sampling", 1, "Analysis finished. Waiting for the file ahead to finish"))
        self._in_encode = True
        if waited >= 1:
            self.detail.setdefault("timing", {})["wait_seconds"] = round(waited, 1)

    # stages -----------------------------------------------------------------
    def _check_supported(self, info: MediaInfo, codec: str) -> None:
        check_supported(info, {**self.s, "codec": codec}, self.test)

    def _check_container(self, info: MediaInfo) -> None:
        """Refuse, before any measuring, a file whose other tracks cannot be written to a Matroska file as they are.

        Two seconds of every audio, subtitle and attachment stream are copied into a scratch file,
        the way the conversion will copy them. A codec Matroska cannot hold fails here in a
        second instead of after the whole search.
        """
        if not (info.audio or info.subtitles or info.attachments):
            return
        cmd = ["-t", "2", "-i", info.path, "-map", "0:a?", "-map", "0:s?", "-map", "0:t?", "-ignore_unknown", "-c", "copy"]
        for pos, sub in enumerate(info.subtitles):
            if sub["codec"] == "mov_text":
                cmd += [f"-c:s:{pos}", "srt"]
        cmd += ["-max_muxing_queue_size", "4096", "-f", "matroska", os.path.join(self.workdir, "container_check.mkv")]
        try:
            run_ffmpeg(cmd, cancel=self.cancel)
        except Stalled:
            raise
        except ToolError as exc:
            # The reason is usually on the line before the last ("No wav codec tag found for codec ..."),
            # so the last two are shown, without ffmpeg's "[muxer @ address]" prefixes.
            lines = [re.sub(r"^\[[^\]]*\]\s*", "", ln.strip()) for ln in (exc.stderr or "").strip().splitlines() if ln.strip()] or [str(exc)]
            reason = "; ".join(dict.fromkeys(lines[-2:]))[:300]
            self.detail["error_output"] = exc.stderr
            raise Skip(f"An audio, subtitle or attachment track of this file cannot be written to a Matroska file as it is ({reason}); original kept")
        finally:
            leftover = os.path.join(self.workdir, "container_check.mkv")
            if os.path.exists(leftover):
                os.remove(leftover)

    def _search(self, encoder: str, samples: list[quality.Sample], info: MediaInfo, animation: bool, budget: float | None = None,
                hint: int | None = None, place: tuple[int, int] = (0, 1)):
        s = self.s
        target, floor = s["vmaf_target"] + s["sample_margin"], s["vmaf_floor"]
        cands = candidates(encoder, s["search_depth"], animation, s.get("nvenc_preset", ""))
        label = SPECS[encoder].label
        fine = False
        if s.get("half_steps", True):
            tested = hardware.half_steps(encoder)
            fine = tested["usable"]
            self.detail["quality_step"] = {"encoder": encoder, "step": 0.5 if fine else 1, "test": tested["detail"]}
            log.info("Job %d: quality steps of %s with %s (%s)", self.job["id"], "0.5" if fine else "1", label, tested["detail"])
        else:
            self.detail["quality_step"] = {"encoder": encoder, "step": 1, "test": "half steps are switched off in the settings"}
        limit = rate_limit(info, self.test) if SPECS[encoder].vendor == "nvidia" else None
        if limit:
            self.detail["rate_limit"] = limit
        span = sum(x.frames for x in samples) / max(1.0, info.fps or 24.0)  # seconds of video in one trial
        position = {"config": 0, "trials": 0}   # where the search is: configuration index, trials finished in it

        def progress(within: float = 0.0) -> float:
            """Share of the sampling stage that is done: encoders, then configurations, then trials inside one."""
            inside = 1 - TRIAL_DECAY ** (position["trials"] + max(0.0, min(1.0, within)))
            searched = (place[0] + (position["config"] + inside) / len(cands)) / place[1]
            return EXTRACT_SHARE + (1 - EXTRACT_SHARE) * min(0.995, searched)

        def where(cand: Candidate) -> str:
            return f"{label}, configuration {position['config'] + 1} of {len(cands)} ({cand.label})"

        def on_trial(cand: Candidate, trial):
            position["trials"] += 1
            self.report(progress=progress(), message=f"{where(cand)}: q {fmt_q(trial.q)} scored VMAF {trial.score.mean:.1f}, "
                                                     f"1% low {trial.score.p1:.1f}, {'passed' if trial.passed else 'missed'}")

        def on_step(cand: Candidate, q: float, done: int, count: int):
            within = done / count if count else 0.0
            self.report(progress=progress(within), force=done == 0,
                        message=f"{where(cand)}: trial {position['trials'] + 1} at q {fmt_q(q)}, {within:.0%} encoded and scored")

        best = first = None
        for index, cand in enumerate(cands):
            position.update(config=index, trials=0)
            self.report(progress=progress(), message=f"{where(cand)}: starting")
            self._search_runs += 1
            try:
                common = dict(on_trial=on_trial, on_step=on_step, cancel=self.cancel, max_bytes=budget, half_steps=fine,
                              state=self._trial_state, measuring=self.test)
                if first is None:
                    result = quality.search(samples, cand, info, self.workdir, target, floor, hint=hint, **common)
                else:  # later candidates only need the neighbourhood of the first answer
                    near = math.floor(first.q)
                    result = quality.search(samples, cand, info, self.workdir, target, floor, q_lo=near - 3, q_hi=near + 4, hint=near, **common)
            except Stalled:
                raise
            except ToolError as exc:
                output = exc.stderr or str(exc)
                self._encoder_errors.append((cand.label, output))
                log.error("Job %d: %s failed with %s:\n%s", self.job["id"], cand.label, label, output)
                self.detail["search"].append({"encoder": encoder, "config": cand.label, "error": output.splitlines()[-15:]})
                continue
            self._results.append(result)
            self.detail["search"].append(result.to_dict())
            timing = self.detail.setdefault("timing", {})  # where the search time goes: the encoder or the measurement
            timing["search_encode_seconds"] = round(timing.get("search_encode_seconds", 0) + result.encode_seconds, 1)
            timing["search_measure_seconds"] = round(timing.get("search_measure_seconds", 0) + result.score_seconds, 1)
            timing["sample_method"] = result.method
            if result.no_saving:
                self._no_saving = True
            if result.reached:
                first = first or result
                if best is None or result.sample_bytes < best.sample_bytes:
                    best = result
            if result.ceiling:
                # Asking for more quality stopped producing more bits. Other configurations meet the same
                # limit, so the search ends here with whatever has passed so far.
                last = result.trials[-1]
                above = min((t for t in result.trials[:-1] if t.q > last.q), key=lambda t: t.q)
                self._ceiling = {"encoder": encoder, "config": cand.label, "q": whole(last.q), "q_above": whole(above.q),
                                 "mbps": round(last.bytes * 8 / span / 1e6, 1) if span else 0,
                                 "limit_mbps": (limit or {}).get("max_mbps", 0), "vmaf": round(last.score.mean, 2), "p1": round(last.score.p1, 2)}
                self.detail["ceiling"] = self._ceiling
                log.warning("Job %d: bitrate ceiling with %s, %s: %s", self.job["id"], label, cand.label, self._ceiling)
                if best is not None:  # the job goes on with a setting that passed, but the ceiling is still worth knowing about
                    self.warn("ceiling", f"The encoder reached a bitrate ceiling during the search (about {self._ceiling['mbps']:g} Mb/s at "
                              f"q {fmt_q(last.q)}); the search was ended early and a setting that had passed was used.", self._ceiling)
                break
        return best

    def _compare_methods(self, encoder: str, samples: list[quality.Sample], info: MediaInfo, animation: bool) -> None:
        """Test bench: search the same samples again with other encoder presets and with the other sample method.

        Every variant looks for its own smallest setting that meets the target, so the rows compare
        size and time at equal quality. The first configuration only, and nothing is kept.
        """
        s = self.s
        target, floor = s["vmaf_target"] + s["sample_margin"], s["vmaf_floor"]
        fine = bool(self.detail.get("quality_step", {}).get("step") == 0.5)
        variants = [("p7", "combined"), ("p7", "separate")]
        if SPECS[encoder].vendor == "nvidia":
            variants += [("p6", "combined"), ("p5", "combined")]
        rows = []
        for number, (preset, method) in enumerate(variants):
            cand = candidates(encoder, "fast", animation, preset)[0]
            name = (f"preset {preset}, " if SPECS[encoder].vendor == "nvidia" else "") + ("one process per trial" if method == "combined" else "one process per sample")
            self.report(progress=number / len(variants), message=f"Comparison {number + 1} of {len(variants)}: {name}")
            state = {"method": method}
            row = {"name": name, "preset": preset if SPECS[encoder].vendor == "nvidia" else "", "method": method}
            try:
                found = quality.search(samples, cand, info, self.workdir, target, floor, cancel=self.cancel, half_steps=fine,
                                       state=state, measuring=True)
                row.update(method_used=found.method, q=None if found.q is None else whole(found.q), sample_bytes=found.sample_bytes,
                           vmaf=round(found.score.mean, 2) if found.score else None, p1=round(found.score.p1, 2) if found.score else None,
                           trials=len(found.trials), seconds=round(found.seconds, 1), ceiling=found.ceiling,
                           **({"fallback": state["fallback"]} if state.get("fallback") else {}))
            except Stalled:
                raise
            except ToolError as exc:
                row["error"] = (exc.stderr or str(exc)).splitlines()[-3:]
            rows.append(row)
            self.detail["comparison"] = rows
        self.report(progress=1, message="Comparison finished")

    def _temp_path(self, dest: str) -> str:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        return temp_name(dest)

    def _destination(self) -> str:
        src = self.job["path"]
        stem = os.path.splitext(os.path.basename(src))[0] + ".mkv"
        if self.test:  # scratch space only; removed when the test ends
            return os.path.join(self.workdir, "output", stem)
        if self.s["output_mode"] == "replace":
            return os.path.join(os.path.dirname(src), stem)
        root = self.job["root"]
        rel_dir = os.path.relpath(os.path.dirname(src), root) if root and src.startswith(root.rstrip("/") + "/") else ""
        return os.path.normpath(os.path.join(self.s["output_dir"], rel_dir, stem))

    def _encode_and_verify(self, info: MediaInfo, best, plan: list[dict]):
        """Full encodes until one verifies. Returns True, or the reason the encoder failed."""
        s, cand = self.s, best.candidate
        dest = self._destination()
        self.temp_out = self._temp_path(dest)
        log.info("Job %d writing to %s", self.job["id"], quote(dest))
        q = best.q
        tried: set[tuple[str, float]] = set()
        for attempt in range(1, int(s["max_attempts"]) + 1):
            spec = cand.spec
            tried.add((cand.label, float(q)))
            if dynamic.present(info) and self._carried is None:
                # Read once, before the first full encode: if it cannot be read there is no point encoding.
                self.report("analyzing", 0, f"Reading {dynamic.describe(info)} metadata from the source")
                self._carried = dynamic.extract(info, os.path.join(self.workdir, "dynamic"), self.cancel)
                self.detail["dynamic_hdr"] = {"kind": dynamic.describe(info), "dolby_vision_frames": self._carried.rpu_frames,
                                              "hdr10plus_frames": self._carried.hdr10plus_frames}
            self.report("encoding", 0, f"Encoding with {spec.label}, {cand.label}, q {fmt_q(q)} (attempt {attempt})")
            t0 = time.time()
            self._encode_full(info, cand, q, plan)
            t1 = time.time()
            self._check_audio(info, plan)
            carrying = 0.0
            if self._carried is not None:
                t2 = time.time()
                self.report("encoding", 1, f"Putting the {dynamic.describe(info)} metadata into the encoded video")
                dynamic.inject(self.temp_out, self._carried, self.cancel)
                carrying = time.time() - t2
                self.detail.setdefault("timing", {})["metadata_seconds"] = round(carrying, 1)
            sub, coverage = self._coverage(best, attempt)
            self.report("verifying", 0, f"Verifying output, {coverage.split(':')[0]}")
            checks, score = self._verify(info, plan, sub, coverage)
            timing = self.detail.setdefault("timing", {})
            took_encode, took_verify = round(t1 - t0, 1), round(time.time() - t1 - carrying, 1)
            # The totals cover every attempt; each attempt also keeps its own.
            timing["encode_seconds"] = round(timing.get("encode_seconds", 0) + took_encode, 1)
            timing["verify_seconds"] = round(timing.get("verify_seconds", 0) + took_verify, 1)
            frames = self._decoded_frames or info.frames
            if frames and t1 > t0:
                timing["encode_fps"] = round(frames / (t1 - t0), 1)
            out_size = os.path.getsize(self.temp_out)
            entry = {"encoder": cand.encoder, "config": cand.label, "q": whole(q), "size": out_size,
                     "vmaf": score.to_dict() if score else None, "checks": checks,
                     "encode_seconds": took_encode, "verify_seconds": took_verify}
            if self._out_rates:
                entry["bitrate"] = self._out_rates
                if self.test:
                    self.detail["bitrate_need"] = {"from": "full encode", **self._out_rates}
            self.detail["attempts"].append(entry)
            self.detail["checks"] = checks
            failed = [c for c in checks if not c["ok"]]
            structural = [c for c in failed if c["name"] != "quality"]
            if structural:
                raise Failed("Verification failed: " + "; ".join(f"{c['name']} ({c['detail']})" for c in structural),
                             issue="verification", data={"checks": structural})
            if not failed:
                if self.test:
                    self._finish_test(info, out_size, cand, q, score)
                    return True
                if out_size >= info.size:
                    raise Skip("Output that meets the quality target is not smaller than the source; original kept")
                self._finalize(info, dest, out_size, cand, q, score)
                return True
            step = self._next_attempt(cand, q, score, out_size, best.step, tried)
            if step is None:
                break
            entry["then"] = step["why"]
            log.info("Job %d: %s", self.job["id"], step["why"])
            saving = 100 * (1 - step["size"] / info.size)
            if not self.test and attempt < int(s["max_attempts"]) and saving < s["min_savings_pct"]:
                raise Skip(f"The whole file missed the quality target at q {fmt_q(q)}, and the setting that should meet it is predicted to "
                           f"save {saving:.1f}%, below the {s['min_savings_pct']:g}% threshold; original kept")
            cand, q = step["cand"], step["q"]
        return f"{cand.spec.label} did not reach the quality target on the full file"

    def _file_slopes(self, cand: Candidate, q: float) -> tuple[float, float, float]:
        """What one step of q changes on this file, from its own sample trials near q: mean, 1% low, and size (as a share)."""
        trials = sorted((t for r in self._results if r.candidate == cand for t in r.trials if abs(t.q - q) <= 3), key=lambda t: t.q)
        lo, hi = (trials[0], trials[-1]) if len(trials) >= 2 else (None, None)
        if lo is None or hi.q == lo.q:
            return quality.MEAN_PER_Q, quality.P1_PER_Q, SIZE_PER_Q
        steps = hi.q - lo.q
        mean = (lo.score.mean - hi.score.mean) / steps
        p1 = (lo.score.p1 - hi.score.p1) / steps
        size = math.log(lo.bytes / hi.bytes) / steps if lo.bytes > 0 and hi.bytes > 0 else SIZE_PER_Q
        return (min(1.5, mean) if mean >= 0.1 else quality.MEAN_PER_Q, min(3.0, p1) if p1 >= 0.15 else quality.P1_PER_Q,
                min(0.4, size) if size >= 0.02 else SIZE_PER_Q)

    def _next_attempt(self, cand: Candidate, q: float, score, out_size: int, unit: float, tried: set) -> dict | None:
        """The setting to try after the whole file missed the target, sized to the miss. None when nothing is left.

        Two ways to make up the shortfall are costed and the smaller predicted output wins:
          * a setting that was already tried on the samples, in any configuration, whose sample
            scores beat the failed setting's by the shortfall and a little more;
          * the same configuration, lowered by the shortfall divided by what a step moved the
            scores on this file's own samples, rounded up to a whole unit (half a step where
            the encoder takes one).
        """
        s = self.s
        miss_mean, miss_p1 = max(0.0, s["vmaf_target"] - score.mean), max(0.0, s["vmaf_floor"] - score.p1)
        missed = " and ".join(part for part in (f"the mean by {miss_mean:.2f}" if miss_mean else "", f"the 1% low by {miss_p1:.2f}" if miss_p1 else "") if part)
        options = []
        sampled = next((t for r in self._results if r.candidate == cand for t in r.trials if t.q == q), None)
        if sampled is not None and sampled.bytes > 0:
            need_mean = sampled.score.mean + miss_mean + (COVER_MEAN if miss_mean else 0.0)
            need_p1 = sampled.score.p1 + miss_p1 + (COVER_P1 if miss_p1 else 0.0)
            for r in self._results:
                for t in r.trials:
                    if (r.candidate.label, float(t.q)) not in tried and t.bytes > 0 and t.score.mean >= need_mean and t.score.p1 >= need_p1:
                        options.append({"cand": r.candidate, "q": t.q, "size": int(out_size * t.bytes / sampled.bytes),
                                        "how": f"its samples scored {t.score.mean:.2f} and {t.score.p1:.2f}, enough to cover the miss"})
        mean_per_q, p1_per_q, size_per_q = self._file_slopes(cand, q)
        steps = max(miss_mean / mean_per_q, miss_p1 / p1_per_q)
        steps = min(MAX_RETRY_STEPS, max(unit, math.ceil(steps / unit - 1e-9) * unit))
        lower = q - steps
        if lower >= cand.spec.q_min and (cand.label, float(lower)) not in tried:
            options.append({"cand": cand, "q": lower, "size": int(out_size * math.exp(size_per_q * steps)),
                            "how": ("half a step" if steps == 0.5 else f"{steps:g} step{'s' if steps != 1 else ''}")
                                   + " lower, from the miss and this file's own samples"})
        if not options:
            return None
        pick = min(options, key=lambda o: o["size"])
        pick["why"] = (f"q {fmt_q(q)} missed {missed} on the whole file. Next: {pick['cand'].label} at q {fmt_q(pick['q'])} ({pick['how']}), "
                       f"predicted size {pick['size'] / 1e9:.2f} GB")
        return pick

    def _check_audio(self, info: MediaInfo, plan: list[dict]) -> None:
        """Measure every re-encoded audio track and put the original back where one fails.

        The plan is changed in place, so a later attempt copies those tracks from the start.
        """
        self._audio_rows = []
        changed = [a for a in plan if a["action"] != "copy"]
        if not changed:
            return
        self.report("verifying", 0, "Verifying audio")
        failed = []
        for act in changed:
            pos = act["position"]
            result = audiocheck.check(act["action"], info.path, self.temp_out, pos, info.audio[pos].channels, info.duration)
            label = "FLAC" if act["action"] == "flac" else "Opus"
            if result["ok"]:
                self._audio_rows.append({"name": f"audio track {pos + 1} {label}", "ok": True, "detail": result["detail"]})
            else:
                failed.append(act)
                self._audio_rows.append({"name": f"audio track {pos + 1} {label}", "ok": True,
                                         "detail": f"rejected ({result['detail']}); original track kept"})
                act.update(action="copy", args=["copy"], saved_bytes=0, reason=f"{label} rejected: {result['detail']}")
            act["check"] = {k: v for k, v in result.items() if k != "ok"}
        self.detail["audio_plan"] = [{k: a.get(k) for k in ("position", "codec", "title", "action", "reason", "saved_bytes", "check")}
                                     for a in plan]
        if failed:
            self._restore_audio(info, {a["position"] for a in failed}, len(plan))

    def _restore_audio(self, info: MediaInfo, positions: set[int], tracks: int) -> None:
        """Rebuild the output with the source's own audio in the given track positions. Nothing is re-encoded."""
        fixed = self.temp_out + ".audio"
        cmd = ["-i", self.temp_out, "-i", info.path, "-map", "0:v:0"]
        for pos in range(tracks):
            cmd += ["-map", f"{1 if pos in positions else 0}:a:{pos}"]
        cmd += ["-map", "0:s?", "-map", "0:t?", "-map_metadata", "0", "-map_chapters", "0", "-c", "copy",
                "-max_muxing_queue_size", "4096", "-default_mode", "passthrough", "-f", "matroska", fixed]
        try:
            run_ffmpeg(cmd, cancel=self.cancel)
            os.replace(fixed, self.temp_out)
        finally:
            if os.path.exists(fixed):
                os.remove(fixed)

    def _coverage(self, best, attempt: int) -> tuple[int, str]:
        """How many frames the full-file quality check scores, and why.

        The search always picks the smallest output that still passes, so the chosen
        setting sits close to a limit by design. When that limit is the worst-1% floor
        there is no margin, and a tail statistic is the one that fewer frames estimate
        worst, so those files are checked on every frame whatever the setting says. So
        is every retry. Files limited by the mean keep the 0.5 sample margin and are
        checked at the selected coverage.
        """
        sub = max(1, int(self.s["verify_subsample"]))
        if sub == 1:
            return 1, "every frame"
        chosen = f"every {sub}{'rd' if sub == 3 else 'th'} frame"
        if attempt > 1:
            return 1, f"every frame: retry after a failed quality check (setting: {chosen})"
        margin = best.score.p1 - float(self.s["vmaf_floor"])
        if margin < CLOSE_CALL_MARGIN:
            return 1, (f"every frame: the sample 1% low was {best.score.p1:.2f}, within {CLOSE_CALL_MARGIN:g} "
                       f"of the floor (setting: {chosen})")
        return sub, chosen

    def _finish_test(self, info: MediaInfo, out_size: int, cand: Candidate, q: float, score) -> None:
        """Record what a full test encode achieved, then discard the output."""
        os.remove(self.temp_out)
        self.temp_out = ""
        saving = 100 * (1 - out_size / info.size)
        self.detail["result"] = {"encoder": cand.encoder, "config": cand.label, "q": whole(q),
                                 "vmaf_mean": round(score.mean, 2), "vmaf_p1": round(score.p1, 2), "saving_pct": round(saving, 1)}
        self.db.update_job(self.job["id"], status="done", progress=1, output_size=out_size, detail=self.detail, finished=time.time(),
                           message=f"Test (full): verified, {saving:.0f}% saving at q {fmt_q(q)}, VMAF {score.mean:.1f}. Output discarded")

    def _encode_full(self, info: MediaInfo, cand: Candidate, q: float, plan: list[dict]) -> None:
        va = video_args(cand, q, info, measuring=self.test)
        out_stats, src_stats = os.path.join(self.workdir, "encoded_packets.txt"), os.path.join(self.workdir, "source_packets.txt")

        def command(stats: bool) -> list[str]:
            cmd = [*va.pre_input, "-i", info.path, "-map", f"0:{info.v_index}", "-map", "0:a?", "-map", "0:s?", "-map", "0:t?",
                   "-map_metadata", "0", "-map_chapters", "0", "-ignore_unknown"]
            if va.filters:
                cmd += ["-vf", ",".join(va.filters)]
            cmd += [*va.codec, "-fps_mode", "passthrough"]
            cmd += audio.ffmpeg_args(plan) if plan else []
            cmd += ["-c:s", "copy"]
            for pos, sub in enumerate(info.subtitles):
                if sub["codec"] == "mov_text":  # MP4 timed text has no Matroska form
                    cmd += [f"-c:s:{pos}", "srt"]
            cmd += ["-c:t", "copy", "-metadata", f"{TAG_MARKER}={__version__}"]
            retagged = [("v:0", True)] + [(f"a:{a['position']}", a["action"] != "copy") for a in plan]
            for spec_, changed in retagged:
                if changed:
                    for tag in STALE_TAGS:
                        cmd += [f"-metadata:s:{spec_}", f"{tag}="]
            if stats:  # size and time of every encoded video packet, for the output's average and peak bitrate
                cmd += ["-stats_mux_pre:v:0", out_stats, "-stats_mux_pre_fmt:v:0", "{t} {size}"]
            # passthrough: a track is marked default only when the source marked it, instead of the muxer guessing
            cmd += ["-max_muxing_queue_size", "4096", "-default_mode", "passthrough", "-f", "matroska", self.temp_out]
            if stats:
                # A second output that only counts: the source's video packets, copied to nowhere. Their sizes
                # add up to what the video stream really takes in the file, whatever its header says.
                # (The packet figures above exist only for encoded streams, so this one is a packet listing.)
                cmd += ["-map", f"0:{info.v_index}", "-c", "copy", "-f", "framecrc", src_stats]
            return cmd

        errors = ErrorLines()
        self._out_rates = {}
        try:
            ran = run_ffmpeg(command(self._extra_stats), duration=info.duration, on_progress=self._stage_progress, cancel=self.cancel, errors=errors)
        except Stalled:
            raise
        except ToolError as exc:
            if not self._extra_stats or errors.position > 0:
                raise
            # It failed before the first picture: perhaps this ffmpeg build refuses the extra figures. Once more without them.
            log.warning("Job %d: the encode failed at once with the bitrate figures switched on (%s); trying without them",
                        self.job["id"], ((exc.stderr or "").strip().splitlines() or [str(exc)])[-1][:200])
            self._extra_stats = False
            errors = ErrorLines()
            ran = run_ffmpeg(command(False), duration=info.duration, on_progress=self._stage_progress, cancel=self.cancel, errors=errors)
        self._decoded_frames = int(ran.get("frames") or 0)
        if ran.get("stalls"):
            self.warn("stall", "The full encode stopped making progress once and was started again; the second run finished.")
        if self._extra_stats:
            self._read_packet_stats(info, out_stats, src_stats)
        self._source_read(errors, hardware_decode="-hwaccel" in va.pre_input)

    def _read_packet_stats(self, info: MediaInfo, out_stats: str, src_stats: str) -> None:
        """Turn the per-packet figures of a full encode into the output's bitrates and the source's real video bitrate."""
        try:
            with open(out_stats, errors="replace") as fh:
                rows = []
                for line in fh:
                    parts = line.split()
                    try:
                        rows.append((float(parts[0]), int(parts[1])))
                    except (ValueError, IndexError):
                        continue
            self._out_rates = quality._profile(rows)
            source_bytes = 0
            with open(src_stats, errors="replace") as fh:
                for line in fh:  # "stream, dts, pts, duration, size, checksum"; lines beginning "#" describe the stream
                    parts = line.split(",")
                    if len(parts) >= 6 and not line.startswith("#"):
                        try:
                            source_bytes += int(parts[4])
                        except ValueError:
                            continue
        except OSError:
            return
        finally:
            for path in (out_stats, src_stats):
                if os.path.exists(path):
                    os.remove(path)
        if source_bytes <= 0 or info.duration <= 0:
            return
        measured = int(source_bytes * 8 / info.duration)
        self.detail["source"]["video_bitrate_measured"] = measured
        assumed = info.video_bitrate
        if assumed and abs(measured - assumed) > 0.10 * measured:
            basis = "worked out from the file's size" if info.video_bitrate_derived else "stated in the file's header"
            self.warn("bitrate_mismatch", f"The app worked with a video bitrate of {assumed / 1e6:.2f} Mb/s ({basis}); reading the whole file "
                      f"measured {measured / 1e6:.2f} Mb/s. Size and saving predictions for this file were off by that much.",
                      {"assumed": assumed, "measured": measured, "stated": info.video_bitrate_stated or None, "derived": info.video_bitrate_derived})

    def _source_read(self, errors: ErrorLines, hardware_decode: bool) -> None:
        """Act on what the decoder reported while the whole source was read for the encode."""
        if hardware_decode:
            # A hardware decoder conceals damage without reporting it, and what it does print is
            # about the hardware. Its silence proves nothing and its messages are not about the file.
            self.detail["source_health"] = {"depth": "conversion", "decoder": "hardware", "verdict": "unknown", "damage": [], "timestamps": [],
                                            "notes": [], "summary": "Not checked during the encode: the GPU decoder does not report damaged data"}
            return
        report = health.during_conversion(errors, "software")
        self.detail["source_health"] = report or {"depth": "conversion", "decoder": "software", "verdict": "healthy", "damage": [], "timestamps": [],
                                                  "notes": [], "summary": "Healthy: the decoder reported nothing while reading the whole file"}
        if report and report["verdict"] == "damaged":
            log.warning("Job %d source is damaged: %s", self.job["id"], report["summary"])
            if self.s["damaged_sources"] != "convert" and not self.test:
                raise Skip("Source is damaged; original kept so the damage is not encoded into a new file. "
                           + report["summary"].split(": ", 1)[1])

    def _verify(self, info: MediaInfo, plan: list[dict], sub: int = 1, coverage: str = "every frame"):
        s = self.s
        checks: list[dict] = []

        def check(name: str, ok: bool, detail: str):
            checks.append({"name": name, "ok": bool(ok), "detail": detail})

        out = probe(self.temp_out)
        tol = max(0.5, info.duration * 0.001)
        check("duration", abs(out.duration - info.duration) <= tol, f"{out.duration:.2f}s vs {info.duration:.2f}s")
        check("video codec", out.codec == CODEC_NAMES[s["codec"]], out.codec)
        check("resolution", (out.width, out.height) == (info.width, info.height), f"{out.width}x{out.height}")
        # The frame rate and the frame count are held against what the source decodes to: the pictures the
        # encoder was given. A header can state a rate or a count the file does not have.
        decoded = self._decoded_frames
        measured_fps = decoded / info.duration if decoded and info.duration > 0 else 0.0
        near = lambda a, b: abs(a - b) <= 0.01 * max(1.0, b)
        header_fps_ok = near(out.fps, info.fps)
        if measured_fps and not near(info.fps, measured_fps):
            check("frame rate", header_fps_ok or near(out.fps, measured_fps),
                  f"{out.fps:.3f} vs {measured_fps:.3f} measured ({decoded} frames in {info.duration:.2f}s); the header states {info.fps:.3f}")
            self.warn("frame_mismatch", f"The file's header states {info.fps:.3f} frames per second, but it decodes to {decoded} frames in "
                      f"{info.duration:.2f} seconds ({measured_fps:.3f} per second). The decoded figures were used.",
                      {"stated_fps": round(info.fps, 3), "measured_fps": round(measured_fps, 3), "decoded_frames": decoded})
        else:
            check("frame rate", header_fps_ok, f"{out.fps:.3f} vs {info.fps:.3f}")
        check("bit depth", out.bit_depth == 10, f"{out.bit_depth}-bit")
        check("audio tracks", len(out.audio) == len(info.audio), f"{len(out.audio)} of {len(info.audio)}")
        if len(out.audio) == len(info.audio):
            for act, a_in, a_out in zip(plan, info.audio, out.audio):
                same = (a_in.channels == a_out.channels and a_in.language == a_out.language
                        and a_in.title == a_out.title and a_in.flags == a_out.flags)
                if act["action"] == "copy":
                    same = same and a_in.codec == a_out.codec and a_in.profile == a_out.profile
                check(f"audio track {act['position'] + 1}", same, f"{a_out.codec} {a_out.channels}ch {a_out.language}")
        checks.extend(getattr(self, "_audio_rows", []))
        check("subtitle tracks", len(out.subtitles) == len(info.subtitles), f"{len(out.subtitles)} of {len(info.subtitles)}")
        check("attachments", out.attachments == info.attachments, f"{out.attachments} of {info.attachments}")
        check("chapters", out.chapters == info.chapters, f"{out.chapters} of {info.chapters}")
        if self._carried is not None:
            if info.hdr == "dv":
                check("Dolby Vision signalling", (out.hdr, out.dv_profile, out.dv_compat) == ("dv", info.dv_profile, info.dv_compat),
                      f"profile {out.dv_profile}.{out.dv_compat}" if out.hdr == "dv" else "missing")
            checks.extend(dynamic.verify(self.temp_out, self._carried, os.path.join(self.workdir, "dynamic"), self.cancel))
        if info.hdr != "sdr":
            check("HDR signalling", (out.color_transfer, out.color_primaries) == (info.color_transfer, info.color_primaries),
                  f"{out.color_transfer}/{out.color_primaries}")
            if info.has_static_hdr_metadata:
                check("HDR10 metadata", out.has_static_hdr_metadata, "present" if out.has_static_hdr_metadata else "missing")

        score = None
        if all(c["ok"] for c in checks):  # only spend the time on a full comparison when the structure is right
            frames = quality.vmaf_frames(self.temp_out, info.path, info, self.workdir, subsample=sub,
                                         on_progress=self._stage_progress, cancel=self.cancel,
                                         duration=info.duration, ref_stream=str(info.v_index))
            score = quality.pool(frames)
            count = decoded or info.frames
            if count:
                # Every frame is decoded and counted even when only some are scored.
                scored, expected = len(frames) * sub, quality.frames_fed(count, sub)
                shown = scored if sub == 1 else f"about {round(scored * count / max(1, expected))}"
                check("frame count", abs(scored - expected) <= max(2 * sub, count * 0.002),
                      f"{shown} scored vs {count} {'decoded from the source' if decoded else 'stated by the source'}")
                if decoded and info.frames and not info.frames_derived and abs(info.frames - decoded) > max(2, decoded * 0.002):
                    self.warn("frame_mismatch", f"The file's header states {info.frames} frames, but it decodes to {decoded}. The decoded count was used.",
                              {"stated_frames": info.frames, "decoded_frames": decoded})
            check("quality coverage", True, coverage)
            check("quality", score.passes(s["vmaf_target"], s["vmaf_floor"]),
                  f"VMAF mean {score.mean:.2f} (target {s['vmaf_target']:g}), 1% low {score.p1:.2f} (floor {s['vmaf_floor']:g})")
        return checks, score

    def _finalize(self, info: MediaInfo, dest: str, out_size: int, cand: Candidate, q: float, score) -> None:
        self.report("finalizing", 0, "Moving output into place")
        self._place(info.path, dest)
        src = info.path
        # Record both names so neither the output nor (in folder mode) the untouched source is analyzed again.
        self.db.ledger_put(dest, "converted", "", __version__)
        if os.path.exists(src) and os.path.abspath(src) != os.path.abspath(dest):
            self.db.ledger_put(src, "converted", f"output at {dest}", __version__)
        self.db.record_saving(dest, self.job["root"], info.size, out_size)
        self.detail["result"] = {"encoder": cand.encoder, "config": cand.label, "q": whole(q),
                                 "vmaf_mean": round(score.mean, 2), "vmaf_p1": round(score.p1, 2),
                                 "saving_pct": round(100 * (1 - out_size / info.size), 1)}
        self.db.update_job(self.job["id"], status="done", progress=1, output_size=out_size, output_path=dest,
                           message=f"Verified, {100 * (1 - out_size / info.size):.0f}% smaller", detail=self.detail,
                           finished=time.time())

    def _place(self, src: str, dest: str) -> None:
        """Move the finished temp file to its destination: the output folder, or over the original."""
        try:
            st = os.stat(src)
        except OSError as exc:
            raise Failed(f"source disappeared during conversion: {exc}")
        if st.st_size != self.job["source_size"] or abs(st.st_mtime - self.job["source_mtime"]) > 2:
            raise Failed("source changed during conversion; output discarded")
        try:  # keep ownership and permissions of the original
            os.chmod(self.temp_out, st.st_mode & 0o7777)
            os.chown(self.temp_out, st.st_uid, st.st_gid)
        except OSError:
            pass
        if self.s["output_mode"] == "replace":
            backup = self.s["backup_dir"]
            if backup:
                root = self.job["root"]
                rel = os.path.relpath(src, root) if root and src.startswith(root.rstrip("/") + "/") else os.path.basename(src)
                target = os.path.join(backup, rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.move(src, target)
                os.replace(self.temp_out, dest)
            else:
                os.replace(self.temp_out, dest)  # atomic when the name is unchanged
                if os.path.abspath(dest) != os.path.abspath(src):
                    os.remove(src)
        else:
            os.replace(self.temp_out, dest)
        self.temp_out = ""


class HealthCheck(Pipeline):
    """A health check job: read or decode the whole file, report, and repair container faults when asked to."""

    def _run(self) -> None:
        options, path = self.job["options"], self.job["path"]
        depth = "thorough" if options.get("check_depth") == "thorough" else "quick"
        self.report("analyzing", 0, "Reading source")
        try:
            info = probe(path)
        except Exception as exc:
            report = {"depth": depth, "verdict": "unreadable", "damage": [{"message": str(exc)[:300], "count": 1, "near": None}],
                      "timestamps": [], "notes": []}
            report["summary"] = health.describe(report)
            self.detail["health"] = report
            self.db.update_job(self.job["id"], status="done", progress=1, message=report["summary"], detail=self.detail, finished=time.time())
            return
        self.detail["source"] = source_facts(info)
        self._take_encode_place()  # a full decode is as heavy as an encode; one at a time
        self.report("verifying", 0, "Decoding the whole file" if depth == "thorough" else "Reading every packet")
        report = health.check(info, depth, self.cancel, self._stage_progress)
        self.detail["health"] = report
        dest, size = "", 0
        if report["verdict"] == "repairable" and options.get("check_repair"):
            dest = self._destination()
            self.temp_out = self._temp_path(dest)
            self.report("finalizing", 0, "Rewriting the file without re-encoding")
            rows = health.repair(info, self.temp_out, depth, self.cancel, self._stage_progress)
            self.detail["checks"] = rows
            if all(r["ok"] for r in rows):
                size = os.path.getsize(self.temp_out)
                self._place(path, dest)
                report["verdict"] = "repaired"
                report["summary"] = health.describe(report)
            else:
                failed = ", ".join(r["name"] for r in rows if not r["ok"])
                report["summary"] += f". A repair was written but did not pass its checks ({failed}); original kept"
                dest = ""
        self.db.update_job(self.job["id"], status="done", progress=1, message=report["summary"], detail=self.detail,
                           output_path=dest, output_size=size, finished=time.time())
