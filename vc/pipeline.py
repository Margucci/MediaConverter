"""The per-file conversion pipeline: analyze, sample, encode, verify, finalize."""
from __future__ import annotations

import os
import shutil
import time

from . import __version__, audio, audiocheck, classify, config, dynamic, hardware, health, learn, quality, telemetry
from .db import ACTIVE
from .encoders import SPECS, Candidate, candidates, video_args
from .log import log
from .redact import quote
from .probe import TAG_MARKER, MediaInfo, previously_transcoded, probe
from .tools import Cancelled, ErrorLines, ToolError, run_ffmpeg

CODEC_NAMES = {"hevc": "hevc", "av1": "av1"}
STALE_TAGS = ("BPS", "NUMBER_OF_BYTES", "NUMBER_OF_FRAMES", "DURATION", "_STATISTICS_WRITING_APP",
              "_STATISTICS_WRITING_DATE_UTC", "_STATISTICS_TAGS")


# A sample 1%-low closer than this to the floor forces the full-file check onto every frame.
CLOSE_CALL_MARGIN = 1.0


class Skip(Exception):
    """The file is left as it is, for a stated reason. Not an error."""


class Failed(Exception):
    """The conversion could not be completed. The original is untouched."""


HDR_NAMES = {"hdr10": "HDR10", "hdr10plus": "HDR10+", "hlg": "HLG", "dv": "Dolby Vision"}


def check_supported(info: MediaInfo, s: dict, test: bool = False) -> None:
    """Raise Skip (or Failed) when this file is not converted under these settings. The file itself is not read."""
    codec = s["codec"]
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
        samples = quality.extract_samples(info, self.workdir, config.SEARCH_SAMPLES.get(s["search_depth"], 6),
                                          float(s["sample_seconds"]), cancel=self.cancel)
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
        self._no_saving = self._ceiling = False
        for encoder in encoders:
            start = learn.predict(self.db, info, content, encoder, s)
            if start:
                self.detail["learned_start"] = {"encoder": encoder, **start}
            best = self._search(encoder, samples, info, animation, budget, start["q"] if start else None)
            self.detail.setdefault("timing", {})["search_seconds"] = round(time.time() - started, 1)
            if best is None:
                continue
            predicted_video = src_video_bytes * best.sample_bytes / sample_bytes
            predicted_total = max(0.0, info.size - src_video_bytes + predicted_video - audio_saved)
            saving = 100 * (1 - predicted_total / info.size)
            self.detail["prediction"] = {"encoder": encoder, "config": best.candidate.label, "q": best.q,
                                         "predicted_size": int(predicted_total), "predicted_saving_pct": round(saving, 1),
                                         "sample_vmaf": round(best.score.mean, 2), "sample_p1": round(best.score.p1, 2)}
            if self.test and not self.test_full:
                self.db.update_job(self.job["id"], status="done", progress=1, detail=self.detail, finished=time.time(),
                                   message=f"Test (samples): predicted {saving:.0f}% saving at q {best.q}, VMAF {best.score.mean:.1f}")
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
            last_reason = ("the encoder reached its bitrate ceiling before the samples met the quality target "
                           "(asking for more quality no longer produced a larger output)")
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

    def _search(self, encoder: str, samples: list[quality.Sample], info: MediaInfo, animation: bool, budget: float | None = None,
                hint: int | None = None):
        s = self.s
        target, floor = s["vmaf_target"] + s["sample_margin"], s["vmaf_floor"]
        cands = candidates(encoder, s["search_depth"], animation)
        trials_done = [0]
        expected = 3 * len(cands)  # the first trial predicts the answer, so most configurations take about three

        def on_trial(cand: Candidate, trial):
            trials_done[0] += 1
            self.report(progress=min(0.98, trials_done[0] / expected),
                        message=f"{SPECS[encoder].label}: {cand.label}, q {trial.q} scored VMAF {trial.score.mean:.1f}")

        def on_step(cand: Candidate, q: int, phase: str, index: int, count: int):
            # Scoring runs on the CPU and takes most of a trial; the next sample is encoded
            # meanwhile. "encoding" shows only while scoring waits for the encoder.
            within = (index + (0.5 if phase == "score" else 0.0)) / count
            doing = "encoding" if phase == "encode" else "scoring (VMAF, CPU)"
            self.report(progress=min(0.98, (trials_done[0] + within) / expected),
                        message=f"{SPECS[encoder].label}: {cand.label}, q {q}, {doing} sample {index + 1} of {count}")

        best = first = None
        for cand in cands:
            self.report(message=f"{SPECS[encoder].label}: testing {cand.label}")
            try:
                if first is None:
                    result = quality.search(samples, cand, info, self.workdir, target, floor, on_trial=on_trial,
                                            on_step=on_step, cancel=self.cancel, max_bytes=budget, hint=hint)
                else:  # later candidates only need the neighbourhood of the first answer
                    result = quality.search(samples, cand, info, self.workdir, target, floor, q_lo=first.q - 3,
                                            q_hi=first.q + 4, on_trial=on_trial, on_step=on_step, cancel=self.cancel,
                                            max_bytes=budget, hint=first.q)
            except ToolError as exc:
                self.detail["search"].append({"encoder": encoder, "config": cand.label, "error": (exc.stderr or str(exc)).splitlines()[-1:]})
                continue
            self.detail["search"].append(result.to_dict())
            timing = self.detail.setdefault("timing", {})  # where the search time goes: the encoder or the measurement
            timing["search_encode_seconds"] = round(timing.get("search_encode_seconds", 0) + result.encode_seconds, 1)
            timing["search_measure_seconds"] = round(timing.get("search_measure_seconds", 0) + result.score_seconds, 1)
            if result.no_saving:
                self._no_saving = True
            if result.ceiling:
                self._ceiling = True
            if not result.reached:
                continue
            first = first or result
            if best is None or result.sample_bytes < best.sample_bytes:
                best = result
        return best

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
        s, cand, spec = self.s, best.candidate, best.candidate.spec
        dest = self._destination()
        self.temp_out = self._temp_path(dest)
        log.info("Job %d writing to %s", self.job["id"], quote(dest))
        q = best.q
        for attempt in range(1, int(s["max_attempts"]) + 1):
            if dynamic.present(info) and self._carried is None:
                # Read once, before the first full encode: if it cannot be read there is no point encoding.
                self.report("analyzing", 0, f"Reading {dynamic.describe(info)} metadata from the source")
                self._carried = dynamic.extract(info, os.path.join(self.workdir, "dynamic"), self.cancel)
                self.detail["dynamic_hdr"] = {"kind": dynamic.describe(info), "dolby_vision_frames": self._carried.rpu_frames,
                                              "hdr10plus_frames": self._carried.hdr10plus_frames}
            self.report("encoding", 0, f"Encoding with {spec.label}, q {q} (attempt {attempt})")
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
            timing["encode_seconds"], timing["verify_seconds"] = round(t1 - t0, 1), round(time.time() - t1 - carrying, 1)
            if info.frames and t1 > t0:
                timing["encode_fps"] = round(info.frames / (t1 - t0), 1)
            out_size = os.path.getsize(self.temp_out)
            self.detail["attempts"].append({"encoder": cand.encoder, "config": cand.label, "q": q, "size": out_size,
                                            "vmaf": score.to_dict() if score else None, "checks": checks})
            self.detail["checks"] = checks
            failed = [c for c in checks if not c["ok"]]
            structural = [c for c in failed if c["name"] != "quality"]
            if structural:
                raise Failed("Verification failed: " + "; ".join(f"{c['name']} ({c['detail']})" for c in structural))
            if not failed:
                if self.test:
                    self._finish_test(info, out_size, cand, q, score)
                    return True
                if out_size >= info.size:
                    raise Skip("Output that meets the quality target is not smaller than the source; original kept")
                self._finalize(info, dest, out_size, cand, q, score)
                return True
            if q - 2 < spec.q_min:
                break
            q -= 2
        return f"{spec.label} did not reach the quality target on the full file"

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

    def _finish_test(self, info: MediaInfo, out_size: int, cand: Candidate, q: int, score) -> None:
        """Record what a full test encode achieved, then discard the output."""
        os.remove(self.temp_out)
        self.temp_out = ""
        saving = 100 * (1 - out_size / info.size)
        self.detail["result"] = {"encoder": cand.encoder, "config": cand.label, "q": q,
                                 "vmaf_mean": round(score.mean, 2), "vmaf_p1": round(score.p1, 2), "saving_pct": round(saving, 1)}
        self.db.update_job(self.job["id"], status="done", progress=1, output_size=out_size, detail=self.detail, finished=time.time(),
                           message=f"Test (full): verified, {saving:.0f}% saving at q {q}, VMAF {score.mean:.1f}. Output discarded")

    def _encode_full(self, info: MediaInfo, cand: Candidate, q: int, plan: list[dict]) -> None:
        va = video_args(cand, q, info)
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
        # passthrough: a track is marked default only when the source marked it, instead of the muxer guessing
        cmd += ["-max_muxing_queue_size", "4096", "-default_mode", "passthrough", "-f", "matroska", self.temp_out]
        errors = ErrorLines()
        run_ffmpeg(cmd, duration=info.duration, on_progress=self._stage_progress, cancel=self.cancel, errors=errors)
        self._source_read(errors, hardware_decode="-hwaccel" in va.pre_input)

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
        check("frame rate", abs(out.fps - info.fps) <= 0.01 * max(1.0, info.fps), f"{out.fps:.3f} vs {info.fps:.3f}")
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
            if info.frames:
                # Every frame is decoded and counted even when only some are scored.
                scored, expected = len(frames) * sub, quality.frames_fed(info.frames, sub)
                shown = scored if sub == 1 else f"about {round(scored * info.frames / max(1, expected))}"
                check("frame count", abs(scored - expected) <= max(2 * sub, info.frames * 0.002), f"{shown} vs {info.frames}")
            check("quality coverage", True, coverage)
            check("quality", score.passes(s["vmaf_target"], s["vmaf_floor"]),
                  f"VMAF mean {score.mean:.2f} (target {s['vmaf_target']:g}), 1% low {score.p1:.2f} (floor {s['vmaf_floor']:g})")
        return checks, score

    def _finalize(self, info: MediaInfo, dest: str, out_size: int, cand: Candidate, q: int, score) -> None:
        self.report("finalizing", 0, "Moving output into place")
        self._place(info.path, dest)
        src = info.path
        # Record both names so neither the output nor (in folder mode) the untouched source is analyzed again.
        self.db.ledger_put(dest, "converted", "", __version__)
        if os.path.exists(src) and os.path.abspath(src) != os.path.abspath(dest):
            self.db.ledger_put(src, "converted", f"output at {dest}", __version__)
        self.db.record_saving(dest, self.job["root"], info.size, out_size)
        self.detail["result"] = {"encoder": cand.encoder, "config": cand.label, "q": q,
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
