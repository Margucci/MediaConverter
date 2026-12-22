# Backlog

What is queued, waiting on data, on hold, or decided against. Shipped work is in CHANGELOG.md; remove an
item here when it ships. Nothing is built until the owner says so (see AGENTS.md).

## Next data to collect

The owner runs the Test bench on their server and exports the results. The next run should be on 0.5.0 or
later, SDR only, with a share at full depth. It answers:

- How much the 0.5.0 search changes save on a GPU (the time split in each job's details).
- Whether `-tier high` removed the 2160p bitrate ceiling.
- Sample-versus-whole-file pairs, to set a margin on the sample 1% low.
- Real values of the new held-frame and grain measures, to finish calibrating the animation detector.
- Later: one pass over the whole library for the best possible tuning.

## Waiting on that data

- Margin on the sample-stage 1% low (docs/tuning.md, Quality target).
- Animation detector: held-frame and grain limits, folder-name allowance.
- Audio thresholds on real content.
- GPU VMAF: needs a custom ffmpeg and libvmaf built with CUDA. The owner pinned the decision until the
  share of job time spent measuring is known from more data. Do not build it before then.
- Whether learned data may ever adjust quality margins. Not until the owner's data confirms the pattern.

## On hold

- Stop a configuration when the 1% low stops responding to more bitrate, and record per-sample 1% low and
  the worst frames per trial. Proposed from six files that were all HDR; revisit only if SDR files show it.
- HDR conversion. Needs a quality measure that can be trusted for HDR. The existing HDR10, Dolby Vision
  and HDR10+ code is kept, unused, behind the hidden setting `hdr_sources`.
- Dolby Vision and HDR10+ on real files, Intel and AMD encoders, AV1 on a GPU: never run on hardware.

## Ideas raised, not requested

- An opt-in CPU x265 retry when the GPU encoder cannot save space.
- A weekly CI job that opens a pull request when ffmpeg, libvmaf or the Dolby Vision tools publish a new
  version, so updates are tested and chosen rather than automatic. Advised against updating components
  inside a running container. The owner wants to revisit this later.
- Faster search options that were measured or estimated and not adopted: running two configurations at
  once, scoring later configurations on fewer samples first, one encode per trial instead of one per
  sample, a faster NVENC preset as a measured candidate.

## Planned changes of direction

- The Test bench will be removed once tuning is done. Do not build other features on top of it.
- After development ends, all learning must happen inside the app with no outside service.
- Standalone Windows and macOS versions after the Docker version is complete. Not started.
- A security test of a live installation before any exposure to the internet, only with the owner's
  written authorization.

## Decided against

- Renaming the project. Considered and cancelled; the name, repository and image stay as they are.
- A fixed low-bitrate skip threshold (contradicted by data, see docs/tuning.md).
- Skipping earlier transcodes by default.
- Repairing damaged picture or sound by re-encoding.
