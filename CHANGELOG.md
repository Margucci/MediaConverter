# Changelog

All notable changes are recorded here. Versions follow [Semantic Versioning](https://semver.org/).
The version number lives in the `VERSION` file and is shown in the web UI under About and Settings.

## [0.4.1] - 2026-12-21

### Highlights
- NVENC HEVC output is no longer held to the Main tier bitrate limit, which kept some 2160p files from
  reaching the quality floor at any setting.
- Balanced search depth now compares "3 B-frames" with "no B-frames", the pair that came within 1% of all
  five configurations on a library test set.
- GPU decoding is on by default on NVIDIA.
- Job details show how the quality search time divides between encoding and measurement, and the system
  timeline shows GPU decoder load.
- The changelog on the About page shows the latest version in full and earlier versions as highlights.

### Added
- Quality search time is split into encoding the samples and measuring them, in each job's details (new
  "Time" section) and in the Test bench export (`timing.search_encode_seconds`,
  `timing.search_measure_seconds`, and per configuration). This shows whether the encoder or the
  measurement limits the search.
- GPU decoder load on the system timeline (NVIDIA), as a fourth line beside GPU, GPU encoder and CPU, and
  in the table view. It is dashed so it can be told from the encoder line without relying on colour.
- The search stops for a configuration when the encoder has reached a bitrate ceiling: asking for more
  quality produced an output no larger (within 1%) than an earlier, lower-quality trial. The result says so
  instead of running further trials that cannot change anything.

### Changed
- `hevc_nvenc` encodes with the High tier. With the default Main tier the encoder caps the bitrate at the
  level's limit (25 Mb/s at 2160p24). On a Test bench run, 2160p outputs stopped growing below about q 19
  at 17 to 21 Mb/s whatever the configuration, three files failed the 1% floor and two passed with one
  configuration only. The tier changes the permitted maximum, not the bitrate used: that is still set by
  the quality level. UHD Blu-ray video is High tier, so a player that handles those handles this.
- NVENC HEVC configuration order is now: 3 B-frames, no B-frames, 4 B-frames (each as reference),
  5 B-frames, 3 B-frames without temporal AQ. On 14 library files with all five measured, "no B-frames" was
  the smallest on 7 and the best single choice, and it was last in the old order, so only Thorough tried
  it. The order is the same for animation and live action.
- GPU decoding (NVIDIA) is on by default. It is still used only after its self-test passes. With it the
  damage check during conversion is not available, because a GPU decoder does not report damaged data;
  "Health check before converting" replaces it and stays off by default. An installation where the
  setting was changed by hand keeps its value.
- About page: the latest version's changelog is shown in full. Earlier versions show their highlights and
  expand to the full entry.
- A Test bench job that fails in the search records its search time.

## [0.4.0] - 2026-12-21

Version 0.3.0 was not released on its own. Its changes are part of this release.

### Highlights
- Dolby Vision (profile 8.1) and HDR10+ sources can be converted with the metadata carried across and
  compared with the source. Off by default.
- Source health: damaged sources are detected and left untouched, health checks run from the Library, and
  container faults are repaired by a verified rebuild.
- Statistics page, and a quality search that starts where similar earlier files ended.
- Queue order by expected saving, analysis of the next file during the current encode, GPU decoding.
- System timeline with a scale, time ranges and job stage markers; memory split by this app and ZFS cache.
- About page, settings export and log export with a redacted variant.

### Added
- Source health. Three parts:
  - During every conversion the decoder's messages are collected while the whole source is read. A source
    with damaged picture or sound data is left untouched by default, so the damage is not encoded into a
    new file and the original is not replaced by it (Settings > Quality > Sources with damaged data). The
    job's details list what was found and where in the file.
  - Health checks from the Library: select files or a whole folder and run a quick check (every packet is
    read, about as fast as the disk) or a thorough check (every frame and sample is also decoded on the
    CPU). Each file ends as healthy, repairable, damaged or unreadable, with the faults and their
    positions. Results appear in History and are counted on the Statistics page.
  - Repair, optional with a check. Faults in the container (timestamps, index, structure) are repaired by
    rebuilding the file as MKV without re-encoding. The rebuilt file is accepted only if it has the same
    tracks, the same number of packets in every track and the same duration, and a second check finds
    nothing; otherwise it is discarded and the original stays. Damaged picture or sound data cannot be
    repaired by any tool and is reported as damaged.
  - Optional health check before each conversion (Settings > Hardware and audio, off by default).
- Queue order by expected saving (Settings > Hardware and audio > Queue order, off by default). The queue is
  ranked by each file's size times the share that similar earlier files saved, so the largest savings come
  first. Files the settings would leave untouched go last. Queued files show the expected saving.
- Look-ahead analysis (on by default). The next file's analysis and quality search run while the current
  file encodes and is verified, then it waits its turn for the encoder.
- GPU decoding on NVIDIA (Settings > Hardware and audio, off by default). The GPU decodes the source for
  encodes and for quality measurement. The app first decodes test clips on the CPU and on the GPU with each
  ffmpeg build and uses the GPU only if the pictures are identical bit for bit. A GPU decoder does not
  report damaged data, so the damage check during conversion is not available with it; the check before
  converting covers that.
- System panel timeline: GPU, GPU encoder and CPU load on one chart with a percent scale and a time ruler,
  a choice of the last 2 minutes, 15 minutes, hour or 24 hours, markers where each job stage began, values
  under the pointer, and a table view. History is kept in memory and starts again when the container does.
- Memory bar split into this app, ZFS cache, everything else and free. The "used" figure no longer counts
  the ZFS cache, which the system gives back on demand.
- Dolby Vision and HDR10+ sources can be converted (Settings > Quality > Dolby Vision and HDR10+ sources). Off by
  default and marked experimental. The metadata is read out of the source with `dovi_tool` and
  `hdr10plus_tool`, the picture is encoded as usual, the metadata is put back into the encoded video frame
  for frame, and the file is rebuilt with MKVToolNix using the encoded file's own timestamps. The finished
  file's metadata is then read out again and must match the source exactly (Dolby Vision byte for byte,
  HDR10+ value for value) or the original is kept. Supported: HDR10+, and Dolby Vision profile 8.1, alone
  or together, into HEVC output. Profiles 7 and 5, profile 8.4 and AV1 output are left untouched with the
  reason shown.
- About page: version, license, source repository, included software with the versions detected at run time,
  and this changelog.
- Export settings: every setting and watch folder as one JSON file.
- Export logs: one zip with the application log, the last 500 jobs in full, system details and the settings.
  A redacted variant replaces file and folder names with codes and removes track titles. The same name
  always gets the same code, so a file can still be followed through the log; the codes are keyed per
  installation so they cannot be matched against guessed names.
- Statistics page: files processed, converted, kept and failed, space saved, processing time and average
  quality; space saved per day; breakdowns by source codec, resolution, dynamic range, content type and
  library folder; why files were kept or failed; and the encoders used. "Reset counters" starts the counts
  again from zero. It also restarts the totals on the dashboard. History and the record of analyzed files
  are not affected.
- Learned search start (Settings > Quality, on by default). The app records what each finished file and
  each Test bench file needed, and starts the quality search for a new file at the level similar earlier
  files settled on: same encoder, quality target, source codec, resolution class and dynamic range, and a
  similar bitrate for the picture size. It is used only when at least three earlier files agree. The search
  still measures every file and settles on the same answer as before, so this changes how many trial
  encodes a file takes and not the result. The Statistics page lists what has been learned and has its own
  reset. Nothing leaves the installation.
- Application log: job starts, stages, results and tool error output are written to `logs/mediaconverter.log`
  in the data folder (rotating, five files of 2 MB) and to the container log.

### Changed
- A file being analyzed ahead appears on the Queue page beside the one encoding. Jobs interrupted by a
  container stop return to the queue instead of being marked cancelled.
- Test bench files that the current settings would skip outright (for example Dolby Vision while converting
  it is off) are left out of the set, and the selection message says how many and why.
- The image now includes `dovi_tool`, `hdr10plus_tool` and MKVToolNix.
- The skip message for Dolby Vision and HDR10+ sources names the setting that converts them.
- The `dovi_tool` and `hdr10plus_tool` downloads are checked against pinned SHA-256 sums when the image is built.
- The page header keeps the menu on one line at common window widths.

### Fixed
- Dashboard totals: "converted", "kept" and "failed" were counted from History, so clearing History set
  them to zero while the space recovered stayed. They are now counted from the permanent record, which
  only "Reset counters" on the Statistics page restarts. Earlier results are carried over once at the first
  start of this version.
- Memory use on a ZFS host: the cache was counted as used memory, so the panel showed the machine as
  nearly full.
- An MP4 source whose tracks carry no language failed verification with "audio track differs", because MKV
  records an unset language differently. Both are now read as "no language".
- Test bench selection on a library dominated by one codec picked only that codec: it served the most
  detailed groups holding the most data first, and a mostly-HEVC library has more such groups than a test
  set has places. The set is now balanced on every trait at once, source codec first, then resolution,
  dynamic range, bitrate, earlier transcodes and audio type.
- Work folders and unfinished outputs left by a container restart or crash in the middle of a job are
  removed at the next start. Before, only a job that ended normally cleaned up after itself.

### Removed
- `tools/Scan-MediaLibrary.ps1`, which is no longer needed.

## [0.2.0] - 2026-12-21

### Highlights
- Test bench: measures a varied set of library files without changing anything, with a JSON export.
- System utilization on the dashboard.
- Automatic audio mode with every re-encoded track measured against the source.
- Extended search depth, a choice of verification coverage, a name filter in the Library and an early
  exit for files that cannot save space.

### Added
- Test bench. The app reads a pool of files from the chosen folders, groups them by codec, resolution,
  dynamic range, bitrate tier and original versus earlier transcode, and queues a set that covers every group
  before repeating one. Test jobs run the normal quality search (and, at full depth, the full encode and
  verification) but never replace a source, write to the output folder, or touch the analysis record or the
  savings totals. Results are listed per file and per group, and can be exported as JSON.
- System utilization on the dashboard: CPU and RAM, plus GPU load and VRAM with a two-minute history.
  NVIDIA is read through `nvidia-smi` and also reports encoder load and temperature. AMD is read through sysfs.
  Intel GPU load is not reported.
- Browser tab icon (viewfinder brackets around a record dot).
- Per-job timing: search, encode and verification seconds, and encode speed in frames per second.
- The sample stage now reports progress inside each trial and says whether a sample is being encoded or
  scored. Scoring runs on the CPU, so an idle GPU during this stage is expected and is no longer shown as 0%.
- GPL-3.0 licence.
- Dependabot configuration for GitHub Actions, Python packages and the base image.

- Automatic audio mode. Decided per file: lossless tracks are re-encoded to high-bitrate Opus only when that
  saves at least the audio saving threshold (default 5% of the file); otherwise every track is copied.
  Atmos, DTS:X and already-lossy tracks are always copied. The default mode stays Copy.
- Audio verification. Every re-encoded audio track is measured against the source before the file is kept.
  FLAC must decode to identical samples (MD5 of the decoded PCM). Opus is compared on six 8-second windows,
  channel by channel: a perceptual score from Zimtohrli (approximate MOS, weakest channel must average 4.5
  and no window may fall below 4.0), level within 1 dB, and sync within 2 ms. A track that fails is replaced
  with the original track without re-encoding the video. If the metric is not installed, Opus is not written.
  The thresholds come from measurements on synthetic signals (Opus 160 kb/s stereo scored 4.9, 96 kb/s 4.8,
  48 kb/s 4.3, a channel swap 1.7), not from listening tests.
- Track title and flags (default, forced, commentary and the others a player acts on) are now verified for
  every audio track, and the default flag is written exactly as the source had it.
- Search depth "Extended": 3 configurations on 8 samples. The depth list shows the real number of
  configurations for the encoder in use.
- Library: a filter box narrows the current folder by name as you type.
- Test bench: folders to sample are chosen in Library ("Test selected folders"). Defaults are now 50 files
  from a pool of 1,000.
- Lossless audio tracks whose bitrate the container does not state are measured from three short windows
  before planning, so the audio estimate no longer reads zero for those files.

### Changed
- Settings: "Verify every Nth frame" is now a "Verification coverage" list: Full (every frame),
  Moderate (every 3rd) or Fast (every 5th). The default stays Full.
- Partial verification no longer scores a fixed stride. One frame in every 97 is dropped from both inputs so
  the scored frames move through the encoder's repeating frame pattern instead of landing on the same frame
  types. On a 5 B-frame test encode a fixed every-3rd stride read 0.9 VMAF high; with the drift it read
  within 0.1 of the every-frame result.
- A file whose sample 1%-low VMAF was within 1.0 of the floor is verified on every frame whatever the
  coverage setting, and so is every retry. The search always picks the smallest passing output, so files
  limited by the floor have no margin; files limited by the mean keep the 0.5 sample margin.
- The quality search stops as soon as a setting is below the quality target and already too large to give
  the minimum saving: every setting with more quality is larger still. Such files are recorded as skipped
  with that reason instead of running the whole search. Test jobs always run the full search.
- "Fall back to the CPU encoder when the GPU cannot reach the target" is now off by default. Installs that
  never changed the setting pick up the new default. The CPU encoder is still used when no GPU encoder works.
- README: added a notice that the project is under active development and should not be installed yet,
  a status table, and removed the registry sign-in step now that the image is public.
- CI: `packages: write` is granted to the image job only, and every action is pinned to a commit.
- Example paths in `tools/Scan-MediaLibrary.ps1` and the time zone in `docker-compose.yml` are now generic.

### Fixed
- When the video bitrate had to be derived from the file size, lossless audio with no stated bitrate was
  counted as video, which made the predicted saving too optimistic.

## [0.1.0] - 2026-12-20

First build.

### Highlights
- Conversion pipeline with a per-file quality search against a VMAF target and verification of every output.
- HEVC and AV1 on NVIDIA, Intel and AMD GPUs, with CPU encoders.
- Web UI with queue, library browser, watch folders, schedule and space-saved tracking.

### Added
- Conversion pipeline: analyze, sample, encode, verify, finalize.
- Per-file quality search. Short samples are encoded at several quality levels and scored with VMAF;
  the smallest setting whose mean and 1st-percentile VMAF meet the target is used.
- Encoder configuration search (B-frame count, B-frame reference mode, lookahead, adaptive quantization),
  with depth selectable as fast, balanced or thorough.
- Encoders: NVIDIA NVENC, Intel Quick Sync, VAAPI (AMD and Intel), and CPU (x265, SVT-AV1) as fallback.
  HEVC is the default codec, AV1 is selectable. Output is always 10-bit.
- Full-file verification before anything is kept: duration, resolution, frame rate, frame count, bit depth,
  every audio and subtitle track, attachments, chapters, HDR signalling, and whole-file VMAF.
- Failed verification retries at higher quality, then falls back to the CPU encoder.
  If the passing output is not smaller than the source, the original is kept.
- Already-compressed files (HEVC, including earlier NVENC transcodes) are analyzed like any other and
  re-encoded only when a verified saving exists. Optional rules can skip earlier transcodes (encoder tag) or
  same-codec sources below a bits-per-pixel floor without analysis.
- Analysis record (ledger): every file is remembered by path, size and modification time once it has been
  converted, kept or failed, so scans and watch folders never analyze or re-encode the same file twice.
  The record survives clearing the history and can be forgotten in whole or for failures only.
- Space-saved tracking: before and after size per file, a running total on the dashboard, and totals by
  library folder and by day. The totals are stored permanently and are not affected by clearing history.
- Files with more than one video stream are skipped so none is dropped.
- Content classification (animation or live action) that adjusts encoder settings.
- Audio: copied by default. Optional bit-exact PCM to FLAC, and optional lossless to Opus.
  Atmos, DTS:X and already-lossy tracks are always copied. Jobs flag when audio re-encoding would save
  a significant share of the file.
- Output to a separate folder (mirrored structure) or in-place replacement with optional backup folder.
- Queue with selectable concurrency, pause, cancel, retry, schedule window, and watch folders.
- Web UI (Control Room layout, Studio Blue colours) with light, dark and system themes.
- Docker image and GitHub Actions workflow publishing to GHCR (`ghcr.io/margucci/mediaconverter`).

### Not yet supported (files are skipped and left untouched)
- Dolby Vision and HDR10+ sources.
- Interlaced sources.
- 12-bit sources.

### Not yet tested on real hardware
- All GPU encode paths. Development and automated tests ran on the CPU encoders only.
