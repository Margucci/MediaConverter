# Backlog

What is queued, waiting on data, on hold, or decided against. Shipped work is in CHANGELOG.md; remove an
item here when it ships. Nothing is built until the owner says so (see AGENTS.md).

## Next data to collect

The owner runs the Test bench on their server and exports the results (tests and logs). The run of
0.6.0 answered the ceiling, half-step, sample-method and preset questions (docs/tuning.md). The next run
is planned on 0.7.0 over every type of SDR file, with a share at full depth. It answers:

- What average and peak bitrate the largest and highest-bitrate files of each resolution really need.
  The limits in `encoders.HEVC_LEVELS` are to be replaced by that need plus a buffer (2160p rests on one
  file so far).
- Whether every 3rd frame reads the whole-file 1% low within 0.2 of every frame on NVENC output
  (`detail.coverage_check` of every job scored on every frame).
- Encode speed at p5 on 2160p files, and the load per step (`detail.timing.steps`) with the queues running.
- Whether the audio packet comparison holds on real tracks (the audio rows of the checks say "measured
  before the encode" when it did).
- How the files that failed or were skipped in the 0.6.0 run fare now: the variable frame rate source,
  the margin-only miss, the two files with a track Matroska cannot hold.
- More sample-versus-whole-file pairs, to judge whether the 0.5 sample margin is more than long files need.
- Real values of the held-frame and grain measures, to finish calibrating the animation detector.
- Entries on the Issues page: each one is a case the program did not handle well.
- Later: one pass over the whole library for the best possible tuning.

## Waiting on that data

- Measured bitrate limits per resolution (above).
- Margin on the sample-stage 1% low (docs/tuning.md, Quality target). Twenty pairs so far.
- The 0.2 margin of the 3rd-frame-first rule, and the 30 minutes and 25 samples of the extra-samples step.
- Animation detector: held-frame and grain limits, folder-name allowance.
- Audio thresholds on real content.
- Whether learned data may ever adjust quality margins. Not until the owner's data confirms the pattern.

## Open questions from the 0.5.0 run

- One file (variable frame rate suspected, H.264 from a phone or camera encoder, 36.9 Mb/s) scored VMAF
  86 at q 26 and 87 at q 14. Source and output frames may be paired wrongly. Not confirmed; needs a
  listing of frame times for one sample of such a file.
- One small HEVC file (632x472, 12 frames per second) failed every configuration within a second with
  "Error opening output files: Invalid argument". Cause unknown. Since 0.6.0 such a file reports the
  encoder error with its output and appears under Issues; the stated level may also have changed the result.
- Three jobs at once gave no more tests per hour than two (11.4 against 11.7). Since 0.7.0 that setting
  counts searches only; whether two searches beside one encode and one verification help is unmeasured.

## On hold

- Stop a configuration when the 1% low stops responding to more bitrate, and record per-sample 1% low and
  the worst frames per trial. The six HDR cases and the one SDR case seen so far were probably the
  bitrate ceiling holding the hard scenes; check after a run on 0.6.0 before building anything.
- HDR conversion. Needs a quality measure that can be trusted for HDR. The existing HDR10, Dolby Vision
  and HDR10+ code is kept, unused, behind the hidden setting `hdr_sources`.
- Dolby Vision and HDR10+ on real files, Intel and AMD encoders, AV1 on a GPU: never run on hardware.

## Ideas raised, not requested

- Scoring the whole file while it is encoded (`tools.run_encode_into_score`), which would need no line
  for verification. Not chosen; the owner picked the two lines.
- Keeping finished encodes across a restart. Today a file that waits in a line starts again from analysis.
- The half-step test result in the export's `system.json`; one figure instead of identical encode and
  measure seconds for the combined sample method.

- An opt-in CPU x265 retry when the GPU encoder cannot save space.
- A weekly CI job that opens a pull request when ffmpeg, libvmaf or the Dolby Vision tools publish a new
  version, so updates are tested and chosen rather than automatic. Python packages, the base image and
  the CI actions already arrive that way; the two ffmpeg builds still follow their publishers' current
  release. Advised against updating components inside a running container. The owner wants to revisit this.
- Choosing the Test bench set by library size (three files for each of the ten largest combinations, one
  for each of the next twenty). Declined for now: a run over every type is planned instead.
- Faster search options that were measured or estimated and not adopted: running two configurations at
  once, scoring later configurations on fewer samples first.

## Planned changes of direction

- The Test bench will be removed once tuning is done. Do not build other features on top of it. The
  comparison option and `detail.coverage_check` exist only for tuning.
- After development ends, all learning must happen inside the app with no outside service.
- Standalone Windows and macOS versions after the Docker version is complete. Not started.
- A security test of a live installation before any exposure to the internet, only with the owner's
  written authorization.

## Decided against

- Renaming the project. Considered and cancelled; the name, repository and image stay as they are.
- A fixed low-bitrate skip threshold (contradicted by data, see docs/tuning.md).
- Skipping earlier transcodes by default.
- Repairing damaged picture or sound by re-encoding.
- VMAF on the GPU (a custom ffmpeg and libvmaf with CUDA). Estimated at about 170 frames per second on
  the RTX 3050 against 193 measured on its CPU, and it needs an own ffmpeg build.
- Two verifications at once, or two scoring processes on one file. Scoring is limited by the CPU
  (docs/tuning.md, Queues).
- Running the container as a non-root user. The owner does not need it.
