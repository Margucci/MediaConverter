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
| Stop when output bytes stop growing | `quality.search` | 2160p files on 0.2.0 and 0.4.0 produced identical bytes below about q 19 (a bitrate ceiling near 16 to 21 Mb/s, also seen at 30 to 36 Mb/s on two 1080p files). Most likely the Main-tier level limit; 0.4.1 sets `-tier high`. Not yet confirmed on hardware |

Time per trial on the test server with two jobs at once: about 70 s at 1080p and 200 to 270 s at 2160p.
Before the 0.5.0 changes a 1080p file took 12 to 24 minutes to search at Thorough and a 2160p file 50 to
78 minutes. On a CPU-only machine the 0.5.0 changes cut a synthetic file's search from 208 s to 82 s with
the same result. The gain on the owner's GPU has not been measured yet; the estimate from the data was
about half.

GPU decoding passed its bit-exact self-test on the RTX 3050 and did not shorten the search: decoding is
not the bottleneck. Neither the GPU encoder (about 45% busy) nor the CPU (about 30%) was saturated.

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
  replaced by one derived from the file size minus known audio.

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
