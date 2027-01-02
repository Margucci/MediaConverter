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
| Samples that reach 96 but not 96.5 are encoded and the whole file decides | `pipeline._without_margin` | 0.6.0 run: one file's samples reached 96.1 to 96.2 in every configuration and the file was given up although the whole file would probably have passed. The owner accepted that some such encodes will fail the final check. The 1% floor has no margin and must still hold on the samples |
| At risk: sample 1% low less than 2.0 above the floor | `pipeline.EXTRA_SAMPLE_MARGIN` | Sample against whole file, 1% low: -0.46 to +0.22 (10 files, 0.5.0) and -0.96 to +0.16 (10 files, 0.6.0), which gave the earlier 1.0. In the 0.7.0 run (7 files at full depth under a CPU limit) the samples read up to 2.12 above the whole file on files of 90 minutes or more, one file with a margin of 1.86 missed the floor by 0.26, and 4 of 7 first attempts missed (by 0.26 to 1.60; all passed on the second). *Provisional:* the 2.0 rests on those few files |
| 25 more samples of 6 seconds before the encode of a file of 30 minutes or more that is at risk (row above) or missed only the margin; up to 6 rounds (3 until 0.19.0, 6 from 0.20.0) | `pipeline.EXTRA_SAMPLES`, `LONG_FILE_SECONDS`, `EXTRA_ROUNDS`, `_extra_samples` | 0.6.0 run: a 2160p film missed the floor by 0.90 on the whole file and the retry cost about two hours. 0.7.0 run, extra samples against the whole file on 4 files: -2.60, -0.54, +1.41, +2.00, so they do not predict the whole file reliably, but they probably prevented two misses. "Every file of 90 minutes or more" and 50 samples of 3 seconds were considered and not adopted. *Provisional:* the 30 minutes and the 25 are judgement. Six rounds since 0.20.0 (the owner's approval): of 64 files of the owner's library that went through the step, 34 ended after one round, 26 after two, 4 after three, and one of those four ran out a few hundredths under the target at a setting that still predicted a large saving. The rule in the next row ends the step when nothing worthwhile is left, so more rounds cost time only where a saving is still in reach (a round takes a few minutes on a long file) |
| Extra samples end when a round misses and the saving predicted at that setting is already below the minimum (0.11.0, conversions only) | `pipeline._extra_samples`, `saving_when` | Every setting that could still pass is larger than the one that just missed, so its predicted saving is an upper limit. Owner's 0.10.0 sample: files went through further rounds and a full encode to be kept for too small a saving. Not applied to tests, which are run to see the result. Tested with fixed scores only |

Observed: on animation the 1% floor is the binding limit; on low-bitrate live action the mean is.
Sample-versus-whole-file pairs now exist for 20 files (above). They do not yet justify a different margin:
the 1% low of the whole file read up to 0.96 lower than the samples on one file and higher on others.

## Quality model by picture size

| Rule | Where | Basis |
|---|---|---|
| The 4K model (`vmaf_4k_v0.6.1`) scores the 2160p class only: shorter side 1,800 or more, or longer side 3,200 or more. Everything else gets the default model | `quality.model_arg`, `learn.large_picture`, `learn.resolution` | Until 0.17.0 the rule was height 1,800 or more or width 3,200 or more, which is the same rule for landscape pictures and gave a portrait 1080x1920 the 4K model. On the owner's results the 4K model read several points higher than the default model on the same portrait pictures, so those files were compressed harder than the target asks. The limits themselves are unchanged and unmeasured: they were chosen so that cinema-wide 4K (3840x1600) counts as 4K |
| A result scored with the other model than its picture gets now does not set a starting point | `learn.scored_as_now`, column `outcomes.scored_4k` | The quality level a portrait file ended on under the 4K model is too high for the default model; starting there costs trials |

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
| One encode and one scoring process per trial | `quality._trial_combined` (the setting `sample_method` was removed in 0.8.0; the separate method remains as the fallback) | 0.5.0 run: a fit over 51 searches put the fixed cost at about 2.5 s of wall time per sample, estimated 20% of search time at 2160p and up to 50% at 1080p. Measured on the RTX 3050 in the 0.6.0 run: the separate method took 48% more time per trial for the same scores |

| A sample up to 2 pictures short stands | `quality.SHORT_ALLOWED` | The count check's own allowance; one overnight run listed a sample of an old MPEG-4 file one picture short |
| A short sample is cut again 10 s earlier | `quality.RECUT_LEAD` | One film lost a few dozen pictures of one sample at the cut while every picture of the file decodes; reproduced on a generated file with keyframe marks on ordinary pictures. The 10 s is a choice, not a measurement |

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
| Up to 1080p: level 4.1, 50 Mb/s. Larger: level 5.1, 160 Mb/s; 5.2 / 240, 6.1 / 480, 6.2 / 800 only when picture size or frame rate needs it. High tier, buffer twice the maximum | `encoders.HEVC_LEVELS`, `rate_limit` | *Provisional.* The owner's choice: generous now (160 Mb/s is about 144 GB for two hours), to be replaced by measured need plus a buffer. Levels 4.1 / 50 Mb/s and 5.1 / 160 Mb/s ran on the RTX 3050 in the 0.6.0 run: accepted, no ceiling in 12 searches, highest peaks 42.0 Mb/s at 1080p and 59.2 at 2160p (one demanding file). Untested: 5.2 and above, AV1 NVENC, High-tier playback on the owner's players |
| Test bench encodes: 300 Mb/s, automatic level | `encoders.MEASURING_MAX_MBPS` | So the limit cannot shape what is measured; those outputs are discarded, so the level label does not matter |
| A header frame rate outside 1 to 300 is replaced by frame count over duration (else 30) before the level is chosen | `encoders.sane_fps` | Ceiling files in the 0.5.0 run stated 62.5, 200, 1000 and 1000 frames per second; the last two would have asked for a level no player takes. Rates up to 300 are believed and only raise the level |

How the real limits get set: every Test bench set now includes the largest and the highest-bitrate file
of each resolution, and each search and full encode records average and peak output bitrate
(`detail.search[].trials[].peak_mbps`, `detail.attempts[].bitrate`). From a run on 0.6.0 or later, take
the highest peak per resolution at the chosen quality level and add a buffer. The 0.6.0 run had too few
2160p files for that; the planned run over every type of file is the basis.

## Half quality steps

`-cq` of hevc_nvenc and av1_nvenc and `-crf` of libx265 are fractional in ffmpeg 8 (NVENC passes 1/256
steps to the driver); libsvtav1, Quick Sync and VAAPI take whole numbers. Whether a given GPU and driver
act on the fraction is tested at start-up by `hardware.half_steps`: a noisy 1280x720 clip is encoded at
q 26, 26.5 and 27, and half steps are used only when the three sizes strictly descend. The log says
"Half steps: possible with ..." or "Half steps: NOT possible with ...". With CPU x265 the sizes were
2,476,885 / 2,178,752 / 1,632,787 bytes. On the RTX 3050 the test passes; in the 0.6.0 run a half step
was the final answer in 21 of 48 configurations and those outputs were 6.4% smaller than the whole step.

## Sample method: one process per trial

On a synthetic clip with CPU x265 at q 24, joining the samples (combined) against one process per sample
(separate): 567 frames both ways, bytes within 0.5%, mean VMAF 97.30 against 97.33, but 1% low 95.26
against 94.06. Cause: the first frame of every separate process scores about 4 points lower (93.6 to 94.4
against 98 to 99.5 for a forced keyframe inside a running encoder), and with few frames per sample those
first frames are the 1% low. So the combined method reads the sample 1% low somewhat higher than every
earlier version did. The whole-file check is unchanged; the possible cost is an extra retry.
On NVENC (0.6.0 run, comparison option) the two methods gave the same scores, with no offset in
the 1% low, and the combined method was about a third faster per trial. The Test bench option that
recorded both methods for the same file was removed in 0.8.0, with the setting: the question is answered.

## NVENC preset

| Value | Where | Basis |
|---|---|---|
| p5 by default; p7 selectable (p6 removed in 0.14.0, a stored p6 reads as p5) | `encoders.NVENC_PRESET`, setting `nvenc_preset` | Same 1080p episode encoded whole on the RTX 3050 with nothing else running, only the preset changed, both ending on the same configuration and level: 412.1 s at p7 (152.7 frames per second) against 243.1 s at p5 (258.9), 1.70 times as fast; output 4,151 MB against 4,140 MB; VMAF 97.82 / 1% low 92.36 against 97.78 / 92.28. On the samples of 11 files at equal VMAF, against p7: p6 +0.5% size, p5 +2.0% (-3.5 to +6.3). The preset made the sample search no faster. *One whole file at 1080p; 2160p speed and AV1 not measured* |

## Queues

One file encodes and one is verified at a time; five may wait before each (`worker.ENCODE_QUEUE`,
`VERIFY_QUEUE`, the owner's figures).

| Finding | Basis |
|---|---|
| The encoder waits for verification when a job holds one place from search to finish | 0.6.0 run at one job: the encoder was idle for 2.1 of 5.8 hours |
| Whole-file scoring is limited by the CPU, not by decoding or the GPU | Measured with nothing else running: 400 to 410 million pixels per second at every frame, at 1080p and at 2160p; 857 to 931 at every 3rd frame |
| A second verification at the same time, or two scoring processes on one file, brings almost nothing | Same measurements; hence one verification at a time and a line instead |
| More than two searches at once did not help on this server | 0.5.0 run: 11.4 tests per hour at three jobs against 11.7 at two |
| Before an encode: free space of predicted size times 1.1 plus 512 MB, or no other output waiting | `pipeline.SPACE_FACTOR`, `SPACE_RESERVE`. Judgement: up to seven outputs can exist at once |

## Verification coverage

| Value | Where | Basis |
|---|---|---|
| Files under 10 minutes: every frame | `pipeline.FIRST_PASS_MIN_SECONDS` | The 1% low of a short file rests on few frames. 0.7.0 run: every 3rd frame on a 66-second clip read the 1% low 0.89 and 1.44 low |
| Longer files: the widest of every 12th, 6th or 3rd frame that still scores 5,000 frames (10,000 until 0.11.0; see the row "5,000 scored frames" below) | `quality.SPACINGS`, `MIN_SCORED`, `spacing_for`, `pipeline._coverage` | 0.7.0 run under a CPU limit of 28 of 72 threads: scoring took 10.0 hours and was the bottleneck; a 2160p film at 60 frames per second took 189 minutes at every 3rd frame. Decoding limits the gain: on the RTX 3050 every 12th scored 148 frame pairs per second against a decoder limit near 169, so nothing wider than 12 is offered. Confirmed on 0.8.0: a 106-minute 2160p film verified at every 12th frame in 21 minutes with encodes beside it, against 129 minutes at every frame (1% low 92.75 against 92.82), and at the spacing the rule picks the largest error on five files was 0.114. The 10,000 is judgement (the 1% low then rests on 100 frames) |
| Groups of three neighbouring frames, the middle one scored | `quality.GROUPS`, `group_select`, `scored_frames`; libvmaf `n_subsample=3` | VMAF's motion part compares a frame with the one before it, so a frame scored after a dropped neighbour reads differently. With whole groups the scores of the scored frames equal their every-frame scores exactly: difference 0.0 on CPU test clips here, and identical on all 218 frames of 40 seconds of a 2160p film on the RTX 3050 (hand test, simpler form of the command). Spacing 3 keeps the earlier method (every 3rd frame with one frame in 97 left out), which differs from every frame by up to 0.5 per frame |
| Period of 97 frames | `quality.DRIFT_PERIOD` | A prime, so the kept positions do not line up with a repeating pattern in the source (duplicated frames of a pulldown, a fixed GOP). "Every 12th" keeps 8 groups in 97 frames and "every 6th" 16: `quality.scored_count` gives the real number |
| After every 6th or 12th frame: second pass at every 3rd frame when mean or 1% low is within 0.2 of its limit (0.3 until 0.9.0) | `pipeline.WIDE_PASS_MARGIN`, `_verify` | Five whole files of the owner's library scored on every frame with NVENC on the RTX 3050 (0.8.0, profile with `verify_subsample` 1; 1080p and 2160p, 22 to 124 minutes, 39,225 to 179,239 frames). 1% low against every frame: every 6th within 0.110, every 12th within 0.114; mean within 0.027 at every spacing; pass or fail the same at every spacing on all five. Of 40 whole-file results recorded since 0.5.0, 9 lay within 0.3 of a limit and 4 within 0.2, so 0.2 halves the second passes. *Five files of one library; one frame selection per file* |
| A result at every 3rd frame that scored 10,000 frames or more is final; with fewer, every frame when within 0.2 (0.9.0) | `pipeline.FIRST_PASS_MARGIN`, `quality.FINAL_SCORED` (its own number since 0.11.0), `_verify` | Same five files: every 3rd frame read the 1% low within 0.034 of every frame, and within 0.017 on the four files where it scored 20,000 frames or more. Cost of the pass it replaces: on the 124-minute 2160p film, every 12th read 92.005, every 3rd 92.136, and every frame took about two hours for 92.119. Trade-off: a file within about 0.1 of a limit can be judged the other way. Earlier basis for the 0.2 on short files: a public 720p film with x265, 1% low within 0.072, 0.24 at worst on excerpts of three to six minutes |
| 5,000 scored frames are enough to choose the spacing (0.11.0) | `quality.MIN_SCORED` | Owner's 24-file sample on 0.10.0, RTX 3050: verification took 272 of 314 minutes, and the four 2160p episodes scored at every 3rd frame (41,000 to 59,000 frames) took 91 of them. Three files with 5,100 to 6,500 frames scored at every 6th or 12th frame, held against every frame: 1% low +0.110, +0.054 and -0.076, inside the 0.2 that sends a close result to a second pass. Calculated effect on that run: 272 to about 164 minutes, about 185 with a few more second passes (not measured). Trade-off: three files are few; a result within 0.2 is scored again at every 3rd frame, and that result is final only with 10,000 frames, otherwise every frame decides |
| Frames picked on the GPU before the copy to memory | `quality.vmaf_frames`, `hardware.gpu_decode()["select"]` | RTX 3050, 40 seconds of a 59.5 frames-per-second 2160p film, 8-bit HEVC source against 10-bit output, one run each: every frame with 72 threads 121.1 s; every 3rd with 72 threads (0.7.0) 60.6 s; every 3rd with 28 threads 33.1 s; every 12th picked on the GPU with 28 threads 17.7 s. H.264 and 10-bit sources were not run; the shipped expression (shifting groups) has not run on a GPU |
| The setting "every frame" stays every frame | `_coverage` | The owner's choice is not overridden toward fewer frames |
| All spacings recorded whenever every frame is scored | `detail.coverage_check` (`every_3rd`, `every_6th`, `every_12th`, `first_pass`, `earlier_passes`) | To measure the margins on real NVENC output: each figure is taken from the every-frame scores with the frame selection a real pass uses |

That data came with 0.8.0 (the two rows above). More files scored on "Full: every frame" (a test
profile with `"verify_subsample": 1`) keep adding to `coverage_check`; files whose result lies within
0.2 of a limit are the ones that say most about the margins.

The frame time limit (`pipeline.FRAME_TIME_LIMIT`, 3 ms) is set between two measured groups. Without
`-enc_time_base:v demux`, three generated clips whose frame rate changes came out with pictures 12.6,
17.0 and 21.0 ms from their source times; with it, 0 to 0.5 ms, which is the rounding of the
container's millisecond clock. Constant frame rate files measure 0 to 0.5 ms either way. All on CPU
encoders. On the owner's RTX 3050 with NVENC (0.10.0, 24 files): at most 0.5 ms, and 0.04 ms on an MP4
averaging 24.951 frames per second. The option names the video stream since 0.11.0: without `:v` the
Jellyfin build also gave the audio encoder the container's time base (audio packet times rounded to the
millisecond, 19 of 1,201 packets of a test tone one millisecond off).

The lowest-scoring moments (`pipeline.LOWEST_MOMENTS` 3, `LOWEST_APART` 10 seconds) are judgement, not
measurement: three places to look at, far enough apart to be different scenes.

## CPU limit

| Value | Where | Basis |
|---|---|---|
| Scoring threads equal to the CPUs it may use | `tools.scoring_threads`, `quality.vmaf_frames` | libvmaf was started with the machine's 72 threads under a container limit of 28. A container CPU limit is a time quota: the threads used it up and every process stalled. Same 1080p file: 68 frames per second encoding beside a search, 192 without; 2160p 25 to 29 against 49. With 28 threads the same scoring run took 33.1 s against 60.6 s |
| Reserve of 4 threads for the encoder while scoring; 8 while an encode handles its frames on the CPU (0.9.0; 8 for all until then) | setting `cpu_scoring_reserve`, `cpu.limits`, `cpu.ENCODE_CPU_RESERVE`, `tools.encoding` | 0.8.0 runs at 28 of 72 threads with encode frames kept on the GPU. With reserve 8, a file scored alone used 21 threads, so 7 allowed threads were idle, and an encode with its frames on the GPU used about 1 thread. With reserve 4 (profile run): a 2160p encode at 73 frames per second with the encoder 99.9% busy beside searches; 2160p sample searches about 15% sooner than with 8, *not a clean comparison*; no difference at 1080p. *Not measured:* any reserve below 8 beside an encode that decodes or converts on the CPU, hence 8 there. Never more than a third of the limit |
| Whole cores with both threads, alternating sockets | `cpu.pick` | Reasoning, not measurement: 14 cores with both threads should heat less than 28 separate cores, and both sockets share the load. Temperature under pinning has not been measured (86 C was seen with no limit, 65 C at a container limit of 30) |

## Audio check before the encode

In the 0.6.0 run one file's predicted saving of 33.5% included 24.3 points from Opus tracks that were
rejected after the encode. Checking first costs one pass over the source's audio and saves the audio pass
after the encode (65 to 156 s per 1080p file with converted audio in that run). The same encoder with the
same settings produced identical packets alone and inside the full encode in the tests here (Opus, FLAC);
the comparison of the two packet listings is what allows the earlier measurement to stand for the output.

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

- The video is copied when its own predicted saving is under 5% and the audio alone reaches the minimum
  saving (`pipeline.COPY_BELOW` 0.05; before 0.15.0 only when the video was predicted no smaller). Basis:
  two of the owner's files on 0.14.0, one whose video came out slightly larger with all of its saving in the
  audio, and one where extra samples lowered the quality level until the video was predicted larger than
  the source, was encoded, missed and was kept although the audio alone would have saved enough.
  Two files are not a pattern: watch what the rule does on more.
- No low-bitrate skip rule. An early idea was to skip live action under about 0.09 bits per pixel (0 of
  5 such files could save). The larger run contradicted it: files under 0.06 saved 67 to 81%, and an
  animation at 0.062 saved 43%. The setting that carried it (`same_codec_min_bpp`) was removed in 0.14.0.
- Earlier transcodes are not skipped: they still saved 11 to 62%. The setting that could skip them
  (`skip_transcoded`) was removed in 0.14.0.
- Stated video bitrates can be wrong. In 4 test files and 536 of 9,572 scanned library files the stated
  bitrate times the duration exceeded the file size, by up to 3.3 times. Since 0.5.0 such a bitrate is
  replaced by one derived from the file size minus known audio. The 0.5.0 rule (over 95% of the file)
  fired on 16 jobs of which 9 were files that really are almost all video; since 0.6.0 the stated figure
  plus known audio must exceed the file by more than 1%, and a full encode measures the real figure.
- Header frame figures can be wrong. 5 of 15 full-depth tests on 0.5.0 failed verification only because
  the header's frame count or rate disagreed with the video. Since 0.6.0 the decoded count is the reference.

## Safety defaults

Not tuned from measurements: chosen so that a new installation cannot lose an original by default.

| Value | Where | Basis |
|---|---|---|
| Health check before converting: Quick (0.12.0; Off before) | setting `source_check` | GPU encoders do not report damaged video, so a damaged source could be converted and replaced. The owner's server already ran with Quick. The time it adds per file is not measured |
| Replace original with no backup folder needs a confirmation (0.12.0) | `api.deletes_originals` | The owner's decision. Replace mode with an empty backup folder deletes each original after verification |
| The backup folder must exist; the output folder may be created (0.12.0) | `folders.problem(..., create=)` | A backup folder that does not exist is most likely a dataset that is not mounted, and creating it would put the originals inside the container, where they are lost when it is recreated |

## HDR

Not converted (owner's decision). On the 0.4.0 run, 2160p HDR10 files were predicted to pass at 1.7 to
4.3 Mb/s, one from a 48 Mb/s source, which is not credible. Six 2160p HDR web files held a 1% low of 74
to 91 across the whole quality range while bytes doubled, wasting 7.7 of 20.9 job-hours. The public VMAF
models are trained on SDR. A stop rule for a 1% low that does not respond, and per-frame diagnostics, were
proposed and are on hold because every such file was HDR. The conversion code (HDR10, Dolby Vision,
HDR10+) was removed in 0.8.0; only detection and the skip remain.

10-bit 2160p video labelled BT.2020 with no transfer label is skipped as probable HDR
(`probe.unlabelled_wide_colour`). Files with no colour labels at all stay SDR: the owner looked through
the 42 such files a scan of their library found and judged them SDR.

## Audio

Lossless tracks may go to Opus in Automatic mode when the estimated saving is at least 5% of the file
(`audio_offer_pct`). *Provisional:* thresholds and the Zimtohrli pass mark come from synthetic audio. The
owner's players and receiver handle multichannel Opus, so no compatibility track is added.

## Whole-file results on hardware

Twenty sample-against-whole-file pairs from the 0.5.0 and 0.6.0 runs are in [data/](data/README.md) and
summarized under "Quality target". From the 0.6.0 run (14 files at full depth, RTX 3050, preset p7):

- No bitrate ceiling in 12 searches, including the file that met it on 0.5.0. Measured peaks: 59.2 Mb/s
  at 2160p, 23.0 at 1440p60, 32.2 at 1080p in a full encode and 42.0 in a trial. The limits of 50 and
  160 Mb/s stay; the 2160p figure rests on one demanding file.
- The retry sized to the miss worked: a 2160p film that missed the floor by 0.90 passed on the next
  attempt at a 54% saving.
- Four files did not finish for reasons the program caused and 0.7.0 changes: a variable frame rate
  source failed on its header rate, one file's samples missed only the margin, and two files had an
  audio track Matroska cannot hold (Nellymoser; AAC with faulty extradata).

The first two whole conversions, on 0.1.0:

1. A 1080p30 H.264 file at 3.9 Mb/s: the best passing configuration predicted a file 27% larger, so the
   original was kept before any full encode. VMAF was nearly flat across the range (95.8 at q 26, 96.8 at q 19).
2. A 1080p H.264 animation remux at 30.6 Mb/s with four lossless audio tracks, eight subtitle tracks and
   38 attachments: the first full encode failed the 1% floor, the retry two steps higher passed at
   79% smaller (VMAF 97.2, 1% low 92.15) with every structural check passing.

## The start of a conversion (0.22.0)

`pipeline.BEFORE_START` is 0.1 s, used twice: a source's copied audio loses what it stores before the
file's beginning only when more than that is hidden, and the check "start" fails an output whose first
picture comes more than that later than the source's. It is not measured on the owner's library. It
rests on two things: the sound an AAC encoder stores ahead of its first sample is 21 to 48 ms at the
usual sample rates, which must stay untouched, and the two clips of the owner's that showed the fault
hid several tenths of a second and more. A clip that hides less than 0.1 s keeps it and begins that
much late, which is what every MP4 with AAC sound has always done by its lead-in. Revisit the figure if
a file fails "start" by a small margin, or if low-sample-rate sound (whose lead-in is longer) turns up.

## The pause at a serious error (0.22.0)

`serious.IN_A_ROW` is 3, and a GPU encoder is tested `GPU_TRIES` 3 times `GPU_WAIT` 15 s apart before
the queue is paused for it. None of the three is measured: they are first values, to be set from the
log lines "Queue paused by the app" on a real queue.

## Full-range 8-bit video (0.21.0)

| Value | Where | Basis |
|---|---|---|
| The reference and the encode of an 8-bit 4:2:0 source with full-range levels are both brought to 10 bits from one limited-range labelled 8-bit picture | `encoders.full_range_8bit`, `as_limited`, `ten_bit`; `quality.vmaf_frames`, `_trial_combined` | ffmpeg's scaler takes such a picture from 8 to 10 bits by a factor of 4 on one path and about 4.014 on another. Which path a chain takes depends on the layout the frames arrive in, so the encoder and the reference of a score could get slightly different pictures, and in opposite directions for the samples and the whole file. On the owner's results the whole-file score of such sources stood about 1.4 to 1.8 points above the samples, while the median over all sources was 0.00. Reproduced with a CPU encoder: the samples read under and the whole file over the one value both give after the change, with identical encoded bytes |
| Such a file's frames are not kept on the GPU and not selected there | `encoders.frames_on_gpu`, `pipeline` | The chain needs its format steps in memory. *Provisional:* nothing of this has run with NVENC or a GPU decoder |
| Files kept while the score was out by this are queued again once | `recheck.full_range` | A search that read about a point and a half too low can have kept a file that converts. Never a file the app converted |

## Colour measurement (0.21.0)

VMAF reads brightness only: a generated clip with a clear tint scored the same to a few hundredths as
the right one. Since 0.21.0 the whole-file score also measures the two colour planes (PSNR, through
libvmaf's own feature in the same run; about 3% more scoring time on a short clip, and a colour-difference
feature was far slower). A right encode of a generated clip read about 44 dB on both planes, the tinted
one about 16. **No limit is set:** the figures are recorded (`detail.colour`, mean and lowest 1% of
pictures per plane) and shown. Set the limit from the figures of real conversions, then let it fail a
file, with the owner's word.

## Statistics figures (0.21.0)

| Value | Where | Basis |
|---|---|---|
| A reading of the library is handed out for 60 seconds and then renewed beside the pages, never inside a request | `catalog.CACHE_SECONDS`, `shared`, `_renew`, `renew_now` | Until 0.20.0 the first request after 60 seconds, and the first after every finished file, read the whole library itself. On a made-up library of 30,000 files with a record of the same size that took 0.6 to 0.8 seconds each time (the owner's log showed about 2 seconds), and every other request waited for it. Now that request takes under 10 ms, and the renewal about a third of a second in its own thread |
| The library is read 2,000 rows at a time | `db.READ_ROWS` | One statement over the whole table holds the database connection for its whole length; in pieces a small request beside it waited under 50 ms. The rows no longer carry the stored header facts, which the figures never used and which were half of the reading time |

## Library scan and log export

- The library is scanned every hour (`catalog.SCAN_EVERY`; daily up to 0.14.0). Basis: on the owner's
  library of about 28,000 files a scan with few changed files took 1 to 2 seconds; a new file costs one
  header read.
- A log export part is closed at about 20 MB (`logexport.PART_BYTES`), a default chosen without knowing
  the size limit of where the owner sends it; change it on his word. On real exports a converted file's
  record is roughly a dozen kilobytes and a kept file's a few, and they compress to about a tenth.
  30,000 made-up finished files of those sizes gave two parts of 28 MB together, written in 8 seconds
  (19 seconds redacted) on the 4-core test machine with about 30 MB of memory.

## Queue finish time and possible savings (0.19.0)

Both figures are estimates from stored results. Their numbers come from comparisons on exported results
of the owner's library and are to be changed only with a new comparison.

Finish time (`vc/eta.py`). The 0.18.1 method, one rate of seconds per million pixels for each kind of
file divided by the steps that ran at once, gave 0.33 and 0.36 of the real time on two stretches of
small clips and 0.80 to 1.19 on large files. Two causes: seconds per million pixels fall by a factor of
ten from the smallest files to the largest, because a search costs nearly the same whatever the length,
and the steps that run at once fall to little over one on small files, where the search is the
bottleneck. The method in use: bands by the pixels a file holds (under 2,000 million, then steps of a
factor 3), the mean seconds of each step from the newest 100 finished files of a kind and band (at
least 5, otherwise the band over all kinds, otherwise all files), the largest of the three sums. On
seven stretches of the log it was made with: 1.40, 0.78, 1.20, 0.96, 0.48, 0.95, 0.83 of real (the 0.48
is a stretch of twelve large 4K files). On the following night, learning only from before it: 0.89
over the night, 0.79 to 1.04 by stretch; the 0.18.1 method gave 0.97 there, since that night's files
resembled the newest ones. Not covered: more than one file analyzed at a time.

Possible savings (`learn.saving_model`). On 128 finished files with a shown figure, each estimated only
from files finished before it: the mean by kind (codec, size class, range, bitrate step) missed by 19.0
points of the file's size at the median and was 12% too high in total; weighing by nearness (widths of
0.4 doublings of bits per pixel and 0.7 of picture size and of frame rate) with a factor 30 for the
same folder gave 14 points and 2%; without the folder factor 17.8 points. Folder factors from 10 to 100
all helped; the widths were not fitted. On 254 files of the following night: 16.0 against 16.8 points,
2% against 6% too high, and worse on 18 files that were HEVC already (12.0 against 8.8). So the gain on
new files is about a point. Sources that are HEVC already stay about 1.6 times too high.

## Library shape (for estimates)

From a header scan of the owner's library: about 91% HEVC by size, 59% at 2160p and 53% HDR. The SDR part
is about 8,000 files and 19 TB. Searching it was estimated at about 35 days at Extended depth and about 12
days at Balanced with the 0.5.0 changes, at two jobs at once, full encodes not included.
