# Requirements and decisions

What the owner asked for, in the order it was decided. "Decided" means the owner chose it; reasons are
given where one was stated. Change these only with the owner's agreement.

## Purpose

A personal alternative to Tdarr: point it at files or folders, and it works out per file which settings
keep the picture visually indistinguishable from the source, converts, verifies, and only then replaces.

## Platform

- Docker image for TrueNAS Community Edition (25.10 now, 27 later), published on GHCR by GitHub Actions.
- GPU acceleration for NVIDIA, Intel and AMD. The owner's server has an RTX 3050 (HEVC encode, no AV1
  encode), about 500 GB of RAM and ZFS. AV1 encode can be tested on a separate RTX 4080 Super machine.
- One GPU. How many files are analyzed at once is a setting, default 1; one file encodes and one is
  verified at a time (see Queues).
- Standalone Windows and macOS versions are wanted eventually, after the Docker version is complete. Not started.

## Conversion

- Default codec HEVC, AV1 optional. Output container MKV. Original resolution is kept.
- Quality target: visually indistinguishable from the source, measured with VMAF (mean 96, worst 1% at
  least 92; both are settings).
- If the target is missed, other settings are tried. If the passing output is not smaller, the original is kept.
- Output goes to a separate folder while testing; the finished product replaces the original.
- Audio, subtitles, attachments, chapters and metadata are copied untouched by default.
- Audio may be re-encoded only as an option, only when the estimated saving is significant, with no
  noticeable loss and no loss of features: object audio (Atmos, DTS:X) and already-lossy tracks are always
  copied. Default is copy; "Automatic" is opt-in. Re-encoded audio is verified against the source.
- The library is live action and animation, SDR and HDR. The program classifies content and tests
  encoder configurations (B-frames, reference mode, look-ahead, adaptive quantization) per file.
- **HDR sources are not converted** (decided after the first large Test bench run): the public VMAF models
  are trained on SDR and the predictions for HDR files looked far too optimistic. Every HDR10, HLG,
  Dolby Vision and HDR10+ source is skipped with a reason. The HDR and Dolby Vision code stays in the
  program, unused, until a trustworthy HDR quality measure exists. The hidden setting `hdr_sources`
  (`skip` | `convert`) exists so the tests keep that code working.
- CPU encoding as a fallback is off by default.
- NVENC preset p5 is the standard (decided from a measurement: 1.7 times the encode speed of p7 for about
  2% more size), with the preset as a choice in Settings.
- A file with a track that an MKV file cannot hold is skipped by default, with the track named. Converting
  or leaving out such a track is offered as a setting. Nothing is dropped without the owner's choice.
- A re-encode is not a repair. Damaged sources are detected and left untouched; container faults can be
  repaired by a verified rebuild without re-encoding.

## Queues

Decided after a run in which the encoder was idle for a third of the time while files were verified.

- The next file is encoded while the previous one is verified. Two verifications do not run at once;
  they queue.
- Five in each queue: up to five analyzed files wait to encode and up to five finished encodes wait to
  be verified. One file encodes and one is verified at a time. A stage pauses when the queue after it
  is full, and encoding pauses when temporary space runs low.
- Verification of close calls and retries scores every 3rd frame first and every frame only if the
  result is within 0.2 of a limit. Files under ten minutes keep every frame.
- Converted audio is checked before the video is encoded.
- Before a long encode whose samples were borderline, extra samples are checked.
- Variable frame rate files are verified by frame count and duration.
- When samples reach the target of 96 but miss the extra 0.5 margin, the full encode is done and the
  whole-file check decides. Accepted: some such encodes will fail that check.

## Library handling

- Manual queue, watch folders and scheduled scans.
- Existing files are examined to see whether a re-encode would save space at the same quality. Every
  analyzed file is recorded so nothing is analyzed twice (no loops).
- Space saved is tracked. A Statistics page shows totals and breakdowns and has a reset.
- The Library browser can filter a folder's entries by name (the current folder only).
- The program learns from its own finished files (where the quality search ended for similar sources)
  and uses that as the starting point for new files. This works inside the program with no outside
  service. The owner's long-term rule: once development ends, all learning must be contained in the app.

## Interface

- Web UI, light and dark mode, following the system by default. The look was chosen by the owner from
  options: a "control room" layout, IBM Plex Sans and IBM Plex Mono, a blue colour scheme. It
  deliberately uses no company branding.
- A dashboard panel shows GPU, encoder, decoder, VRAM, CPU and memory use over time on one timeline,
  with memory split into this app, ZFS cache and everything else.
- An About page: version, license, source link, changelog, settings export and import, log export in a
  full and a redacted form (file and folder names replaced by codes).
- The changelog shows the newest version in full and older versions as a few highlights that expand.
- Log size and age are limited by settings (default 100 MB or 30 days), the current size is shown, and
  a purge asks for confirmation. These sit on the About page beside the exports; the buttons there
  share one column and one size.
- The header shows a red dot and the number of encodes while something is encoding, without further words.
- Exports carry what an analysis of speed needs: processor and thread count, the load per step with its
  start and end, and separate times for the audio check and for scoring.

## Access

- Sign-in is required. A new installation has the account `username` / `password` and forces a user
  name and a password of the owner's choosing before anything else works; the name `username` may not stay.
- Three roles: Admin (everything, including users and settings), Operator (queue and run jobs; no
  settings, no users), Viewer (read only).
- A forgotten admin name or password is recovered in either of two ways the owner asked for: a command
  run inside the container (`python -m vc.auth reset-admin`), or a dated line in the compose file
  (`VC_RESET_ADMIN=2026-12-22`) that acts once per value. Both restore a temporary `username` account;
  naming an existing account at its setup step hands that account the new password.
- Repeated failed sign-ins are slowed down.
- Intended for a trusted network. Before any exposure to the internet the owner wants a security test;
  a VPN or reverse proxy was recommended over opening the port.

## Issues page

- A tab that lists files whose result means the program needs changing (bitrate ceiling, bitrate or
  frame mismatch between header and file, encoder errors, stalls). A wholly corrupted file or a "nothing
  saved" result does not qualify.
- The tab shows the count in red (`#ff5a5a` dark, `#d0101c` light, the owner's pick) and nothing at zero.
- An entry clears when a rerun finishes or when an Admin or Operator dismisses it. Viewers read only.
- One button exports the list without file names, to hand to whoever changes the program.
- A ceiling stops the search early with a prominent error that says to take it back to the developer.
- Warnings the app has already handled (a header that disagrees with the file, on a job that then
  finishes) stay on the job only, so the red count means a program change is needed.

## Quality steps

- When a file misses by a little, the next attempt should be sized to the miss, half a step where that
  is enough, in the whole-file retry and in the sample search alike (owner's request).
- Whether half steps are possible on the GPU must be visible in the log.

## Test bench

A development aid the owner intends to remove once tuning is done, so it is kept lean.

- Chooses files from folders the owner picks, runs the analysis without changing anything, and exports
  the results as JSON for tuning.
- The set must be representative: a scan reads every file's header, files are grouped by combination of
  traits, and every combination is tested before any is tested twice. A chosen share of the set runs at
  full depth (whole-file encode and verification).
- Temporary files are deleted after each test.
- The largest file of each resolution is always in the set (and, by the developer's reading, the
  highest-bitrate one), so the bitrate maximum can be set from what the biggest files really need, with a
  buffer on top. Test bench files are not played, so their encodes run with a maximum that cannot interfere.
- An option runs the same file's samples through several methods (sample method, encoder presets) to
  compare size, quality and time. Off by default.

## Working agreements

- Nothing is built, pushed to a building branch or merged until the owner says so; requests are queued
  and combined into as few builds as possible.
- Any task over five minutes gets an estimated completion time up front.
- Options for making processing faster are welcome, each with the time saved and the quality cost; none
  is adopted without the owner's approval.
- The version number, changelog and these documents are updated with every release.
