# Tuning: the numbers and where they come from

Every tuned value in the program, the measurement behind it, and how sure it is. The raw results are in
[data/](data/README.md). All hardware results are from one server: RTX 3050 6 GB, HEVC NVENC, CPU VMAF.

The owner's rule: tune from measurements on real files, and say which data a change rests on. Figures
marked *provisional* rest on too few files or on synthetic material and should be revisited first.

## Quality target

| Value | Where | Basis |
|---|---|---|
| Mean VMAF 96, worst 1% at least 92 | settings `vmaf_target`, `vmaf_floor` | Owner's requirement "visually indistinguishable"; conventional thresholds, not yet checked by eye on the owner's screens |
| Sample margin 0.5 (samples must reach 96.5) | `sample_margin` | *Provisional.* One whole-file run: samples predicted a 1% low of 93.7 at the chosen level and the whole file measured 92.15, costing a second full encode. The mean was predicted well |

Observed: on animation the 1% floor is the binding limit; on low-bitrate live action the mean is.
A margin on the sample 1% low is the likely fix but needs sample-versus-whole-file pairs from Test bench
runs at full depth. None exist yet.

## Quality search

| Value | Where | Basis |
|---|---|---|
| 0.31 VMAF mean and 0.67 of the 1% low per quality step | `quality.MEAN_PER_Q`, `P1_PER_Q` | Medians over 429 pairs of adjacent trials in the 0.2.0 and 0.4.0 runs |
| Prediction from the file's own slope after two trials, halving from the fourth | `quality.search` | Simulation over slopes 0.2 to 1.0: never more trials than halving, same answer. Average 4.35 trials down to 2.9 at the measured slope |
| Samples scored on the exact asked length | `quality.extract_samples`, `trim_filter` | Stream-copied samples start at a keyframe and ran 1.37 to 1.48 times the asked length |
| Search depths: Fast 1 configuration and 4 samples, Balanced 2 and 6, Extended 3 and 8, Thorough all and 10 | `encoders.py`, `config.SEARCH_SAMPLES` | See configurations below |
| Default depth Balanced | `config.DEFAULTS` | 44 files: 26% less search time than Extended for output 1.2% larger on average (worst file 13%), no file lost |
| Stop when output bytes stop growing | `quality.search`, `CEILING_TOLERANCE` 0.01 | 2160p files on 0.2.0 and 0.4.0 produced identical bytes below about q 19. Cause found on 0.5.0, see "NVENC bitrate ceiling" below. Since 0.6.0 a ceiling ends the search for the file and is listed under Issues |
| Half a step tried only when predicted to pass | `quality.half_step_likely` | A half step moves the mean about 0.15 and the 1% low about 0.33 (half the per-step medians above), close to measurement noise, so it is tried once, after the whole-level answer, and only when the passing trial and the failing trial around it put the half step above both limits |
| One encode and one scoring process per trial | `quality._trial_combined`, setting `sample_method` | 0.5.0 run: a fit over 51 searches put the fixed cost at about 2.5 s of wall time per sample, estimated 20% of search time at 2160p and up to 50% at 1080p. *Not yet measured on a GPU as built* |

Time per trial on the test server with two jobs at once: about 70 s at 1080p and 200 to 270 s at 2160p.
Before the 0.5.0 changes a 1080p file took 12 to 24 minutes to search at Thorough and a 2160p file 50 to
78 minutes. On a CPU-only machine the 0.5.0 changes cut a synthetic file's search from 208 s to 82 s with
the same result. The gain on the owner's GPU has not been measured yet; the estimate from the data was
about half.

GPU decoding passed its bit-exact self-test on the RTX 3050 and did not shorten the search: decoding is
not the bottleneck. Neither the GPU encoder (about 45% busy) nor the CPU (about 30%) was saturated.

## NVENC bitrate ceiling

Measured on the RTX 3050 on 2026-12-21 with the image's own ffmpeg, one 60-second clip of a 2160p 10-bit
SDR source (31.8 Mb/s), the app's arguments, configuration "3 B-frames, middle reference":

| Arguments | q 26 | q 22 | q 17 | Level written |
|---|---|---|---|---|
| As in 0.5.0 (CQ mode, no maximum stated, `-tier high`) | 144 MB | 151 MB | 151 MB | |
| `-maxrate 300M -bufsize 600M`, automatic level | | | 453 MB | 6.1 |
| `-level 5 -maxrate 100M -bufsize 200M` | 155 MB | 261 MB | 453 MB | 5.0 |
| Constant QP 22 / 17, for comparison | | 228 MB | 412 MB | |

Conclusions: in CQ mode with no maximum stated the driver applies its own, about 20 Mb/s at 2160p24, and
it already trims q 26. `-tier high` alone does nothing. Stating `-maxrate` and `-bufsize` removes it and
keeps the same quality scale, so learned starting points stay usable (values learned at the ceiling
excepted). A large maximum with an automatic level gets the stream labelled level 6.1, which players may
refuse, so the level is stated too.

In the 0.5.0 Test bench run (data/testbench-0.5.0-2026-12-22.json) 10 of 98 searches met the ceiling and
7 of those failed. The cap scaled with picture size and frame rate at roughly 0.14 to 0.16 bits per pixel:
about 21 Mb/s at 2160p24, 15 to 17 Mb/s at 1080p60, 1.4 Mb/s at 840x656. It therefore applies at every
resolution, and 1% low figures measured near that rate before 0.6.0 are understated.

| Value | Where | Basis |
|---|---|---|
| Up to 1080p: level 4.1, 50 Mb/s. Larger: level 5.1, 160 Mb/s; 5.2 / 240, 6.1 / 480, 6.2 / 800 only when picture size or frame rate needs it. High tier, buffer twice the maximum | `encoders.HEVC_LEVELS`, `rate_limit` | *Provisional.* The owner's choice: generous now (160 Mb/s is about 144 GB for two hours), to be replaced by measured need plus a buffer. Only level 5.0 with 100 Mb/s was run on hardware. Untested: level 4.1 on small pictures, 5.1 and above, AV1 NVENC, High-tier playback on the owner's players |
| Test bench encodes: 300 Mb/s, automatic level | `encoders.MEASURING_MAX_MBPS` | So the limit cannot shape what is measured; those outputs are discarded, so the level label does not matter |
| A header frame rate outside 1 to 300 is replaced by frame count over duration (else 30) before the level is chosen | `encoders.sane_fps` | Ceiling files in the 0.5.0 run stated 62.5, 200, 1000 and 1000 frames per second; the last two would have asked for a level no player takes. Rates up to 300 are believed and only raise the level |

How the real limits get set: every Test bench set now includes the largest and the highest-bitrate file
of each resolution, and each search and full encode records average and peak output bitrate
(`detail.search[].trials[].peak_mbps`, `detail.attempts[].bitrate`). From a run on 0.6.0 or later, take
the highest peak per resolution at the chosen quality level and add a buffer.

## Half quality steps

`-cq` of hevc_nvenc and av1_nvenc and `-crf` of libx265 are fractional in ffmpeg 8 (NVENC passes 1/256
steps to the driver); libsvtav1, Quick Sync and VAAPI take whole numbers. Whether a given GPU and driver
act on the fraction is tested at start-up by `hardware.half_steps`: a noisy 1280x720 clip is encoded at
q 26, 26.5 and 27, and half steps are used only when the three sizes strictly descend. The log says
"Half steps: possible with ..." or "Half steps: NOT possible with ...". With CPU x265 the sizes were
2,476,885 / 2,178,752 / 1,632,787 bytes. *The result on the RTX 3050 is not known at release.*

## Sample method: one process per trial

On a synthetic clip with CPU x265 at q 24, joining the samples (combined) against one process per sample
(separate): 567 frames both ways, bytes within 0.5%, mean VMAF 97.30 against 97.33, but 1% low 95.26
against 94.06. Cause: the first frame of every separate process scores about 4 points lower (93.6 to 94.4
against 98 to 99.5 for a forced keyframe inside a running encoder), and with few frames per sample those
first frames are the 1% low. So the combined method reads the sample 1% low somewhat higher than every
earlier version did. The whole-file check is unchanged; the possible cost is an extra retry.
*Not measured on NVENC.* The Test bench option "Compare sample methods and presets" records both methods
(and presets p6 and p5) for the same file in `detail.comparison`: use it before trusting or changing the
sample margin.

## Retry after a quality miss

| Value | Where | Basis |
|---|---|---|
| Use a sampled trial that covers the miss by the shortfall plus 0.15 (mean) or 0.2 (1% low) | `pipeline.COVER_MEAN`, `COVER_P1`, `_next_attempt` | One 0.5.0 full-depth test: sample 1% low 92.19, whole file 91.96; the fixed two-step retry cost 20% more bytes (saving 19.9% predicted, 0.2% final) while another sampled configuration covered the miss at 1.6% more bytes. *Provisional: one file* |
| Otherwise step = miss divided by the file's own slope, rounded up to the encoder's step, at most 4 | `_file_slopes`, `MAX_RETRY_STEPS` | Same file: 2.6 points of 1% low per step against the 0.67 median, so a fixed step is wrong in both directions |
| Size change per step about 11%, used to predict a retry's saving | `pipeline.SIZE_PER_Q` | *Provisional.* Estimate; the retry is not encoded when its predicted saving is under the minimum |

## Stalls and progress

| Value | Where | Basis |
|---|---|---|
| A step with no change in frames, time or bytes for 600 s is stopped and retried once | `tools.STALL_SECONDS` (`VC_STALL_SECONDS`) | No stall has been observed; the "stuck" job of 2026-12-21 was a long search, not a hang. The value is a guard, not a measurement |
| Search progress: extraction 4%, then each configuration fills by `1 - 0.62^trials` | `pipeline.EXTRACT_SHARE`, `TRIAL_DECAY` | About 3 trials per configuration since 0.5.0; a fixed count sat at 98% whenever a search ran long |

## NVENC HEVC configurations

Wins across the 55 files tested at Thorough on 0.2.0 and 0.4.0 (a file where nothing passed has no winner):

| Configuration | Wins |
|---|---|
| No B-frames | 20 |
| 4 B-frames, each as reference | 11 |
| 3 B-frames, middle reference | 9 |
| 5 B-frames | 4 |
| 3 B-frames, no temporal AQ | 0 (removed in 0.5.0) |

The pair "3 B-frames, middle reference" plus "no B-frames" came within about 1% of the best of all five,
which is why Balanced tests those two. Stopping the comparison early when one configuration is far behind
would save only 2 to 6%.

## Animation detector

| Value | Where | Basis |
|---|---|---|
| Animation at flat-area share 0.42 or more, at 1080p and below | `classify.FLAT_SURE` | 64 hand-labelled files: 0 live-action files flagged, 4 of 19 animation files missed. At 0.35 it was 3 flagged and 1 missed |
| No animation verdict above 1080p from the picture alone | `classify.decide` | The flat-area share rises with resolution: live action reached 0.505 at 2160p against 0.401 at 1080p and below. Every labelled animation file was 1080p or smaller |
| Between 0.35 and 0.42, animation only if held frames are 0.25 or more | `FLAT_MAYBE`, `HELD_MIN` | *Provisional.* The held-frame and grain measures were added in 0.5.0 and are recorded per job; no real-file data exists for them yet |
| A folder name saying animation lowers the bar by 0.10 | `HINT_ALLOWANCE` | *Provisional.* Judgement, not data |

Since 0.4.1 a wrong verdict only changes one NVENC adaptive-quantization strength (and the x265 tune),
not which configurations are compared. The next Test bench export carries all three measures; recalibrate
from it.

## Skipping and bitrate

- No low-bitrate skip rule. An early idea was to skip live action under about 0.09 bits per pixel (0 of
  5 such files could save). The larger run contradicted it: files under 0.06 saved 67 to 81%, and an
  animation at 0.062 saved 43%. `same_codec_min_bpp` stays 0.
- Earlier transcodes are not skipped by default: they still saved 11 to 62%.
- Stated video bitrates can be wrong. In 4 test files and 536 of 9,572 scanned library files the stated
  bitrate times the duration exceeded the file size, by up to 3.3 times. Since 0.5.0 such a bitrate is
  replaced by one derived from the file size minus known audio. The 0.5.0 rule (over 95% of the file)
  fired on 16 jobs of which 9 were files that really are almost all video; since 0.6.0 the stated figure
  plus known audio must exceed the file by more than 1%, and a full encode measures the real figure.
- Header frame figures can be wrong. 5 of 15 full-depth tests on 0.5.0 failed verification only because
  the header's frame count or rate disagreed with the video. Since 0.6.0 the decoded count is the reference.

## HDR

Not converted (owner's decision). On the 0.4.0 run, 2160p HDR10 files were predicted to pass at 1.7 to
4.3 Mb/s, one from a 48 Mb/s source, which is not credible. Six 2160p HDR web files held a 1% low of 74
to 91 across the whole quality range while bytes doubled, wasting 7.7 of 20.9 job-hours. The public VMAF
models are trained on SDR. A stop rule for a 1% low that does not respond, and per-frame diagnostics, were
proposed and are on hold because every such file was HDR.

## Audio

Lossless tracks may go to Opus in Automatic mode when the estimated saving is at least 5% of the file
(`audio_offer_pct`). *Provisional:* thresholds and the Zimtohrli pass mark come from synthetic audio. The
owner's players and receiver handle multichannel Opus, so no compatibility track is added.

## Whole-file results on hardware

Only two so far, both on 0.1.0:

1. A 1080p30 H.264 file at 3.9 Mb/s: the best passing configuration predicted a file 27% larger, so the
   original was kept before any full encode. VMAF was nearly flat across the range (95.8 at q 26, 96.8 at q 19).
2. A 1080p H.264 animation remux at 30.6 Mb/s with four lossless audio tracks, eight subtitle tracks and
   38 attachments: the first full encode failed the 1% floor, the retry two steps higher passed at
   79% smaller (VMAF 97.2, 1% low 92.15) with every structural check passing.

## Library shape (for estimates)

From a header scan of the owner's library: about 91% HEVC by size, 59% at 2160p and 53% HDR. The SDR part
is about 8,000 files and 19 TB. Searching it was estimated at about 35 days at Extended depth and about 12
days at Balanced with the 0.5.0 changes, at two jobs at once, full encodes not included.
