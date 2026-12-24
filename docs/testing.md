# Testing

## Automated tests

```
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
pytest -q
```

Needs an ffmpeg with libx265 and libvmaf first on `PATH` (a current static BtbN GPL build works; the
ffmpeg 6.1 packaged by Debian and Ubuntu gives wrong VMAF results). The full suite takes about 20 to 30
minutes on a few CPU cores because it encodes and measures real synthetic video. No GPU is needed. The
audio tests also need ffmpeg's libopus and the `zimtohrli` package from the requirements.

| File | Covers | Time |
|---|---|---|
| `tests/test_units.py` | Search logic, prediction, classifier rules, encoder lists, probe rules, Test bench selection | seconds |
| `tests/test_auth.py` | Sign-in, roles on every route, sessions, throttling, both reset methods | seconds |
| `tests/test_about.py` | About data, exports, redaction, settings import and validation, log limits | seconds |
| `tests/test_testbench.py` | Test bench scan cache, preview, queued set, redacted export | seconds |
| `tests/test_pipeline.py` | Whole conversions and test jobs on CPU encoders with real ffmpeg | minutes |
| `tests/test_health.py` | Damage detection and container repair on generated faults | minutes |
| `tests/test_account_setup.py` | First sign-in: user name and password, the stand-in account, hand-over after a reset, the per-account limit, the origin check, versioned page files | seconds |
| `tests/test_bitrate_limit.py` | NVENC level and maximum bitrate by picture size and frame rate, the measuring mode | seconds |
| `tests/test_half_steps.py` | Half-step self-test and its log lines, half steps in the search, whole numbers for encoders without fractions | seconds |
| `tests/test_stall_guard.py` | A step that stops making progress is stopped, retried once, then failed | seconds |
| `tests/test_retry_sizing.py` | Which setting a retry uses after a quality miss, and the saving recheck | seconds |
| `tests/test_issues.py` | Issues list: count, one entry per file and kind, roles, closing after a rerun, redacted export | seconds |
| `tests/test_cpu_temperature.py` | CPU temperature from stand-in sensor files | seconds |
| `tests/test_testbench_extremes.py` | Largest and highest-bitrate file per resolution in every set | seconds |
| `tests/test_dependencies.py` | Packages pinned to exact versions with checksums | seconds |
| `tests/test_sample_methods.py` | Combined against separate trials on real video: same frames, close sizes and scores, fallback on a mismatch | about a minute |
| `tests/test_search_outcomes.py` | Ceiling, encoder error on every configuration, unwritable tracks, no picture size, stall: how each is reported | about a minute |
| `tests/test_decoded_facts.py` | Wrong header frame count and rate become warnings; measured bitrates; search progress | minutes |
| `tests/test_stage_queues.py` | The lines for the encoder and for verification: five in each, one at a time, order, the space pause, a failed verification first in line, cancelling | seconds |
| `tests/test_verification_passes.py` | Which frames are scored: the spacing by length, the second pass at every 3rd frame and the third at every frame, short files, the setting "every frame", older coverage values, the frame count check, the record of every spacing | seconds |
| `tests/test_audio_precheck.py` | Re-encoded audio measured before the encode, confirmed by its packets after it, rejected before the encode, measured on the output when the packets cannot be compared | minutes |
| `tests/test_blocked_tracks.py` | A track Matroska cannot hold is named; skip, convert to FLAC, leave out; nothing changes without the setting | minutes |
| `tests/test_variable_frame_rate.py` | A source labelled 60 and averaging 48 frames per second converts and is held to frame count and duration | about a minute |
| `tests/test_margin_and_extra_samples.py` | Samples that miss only the margin; 25 more samples before a long encode and what they change | seconds |
| `tests/test_handled_warnings.py` | Which warnings reach the Issues list and which stay on the job | seconds |
| `tests/test_step_load.py` | Average load per step, the step record, the processor in the export | seconds |
| `tests/test_nvenc_preset.py` | p5 as default, the preset choice, older settings files | seconds |
| `tests/test_grouped_spacing.py` | Spacing 6 and 12 on real video: the scores of the scored frames equal their every-frame scores; the GPU command and its fallback (with the tool call replaced) | about a minute |
| `tests/test_gpu_frames.py` | Encode frames kept on the GPU: the arguments, the self-test with stand-in results, one retry through memory when that encode fails | seconds |
| `tests/test_cpu_limit.py` | Max CPU usage: threads for a percentage, whole cores over two sockets, the scoring reserve, a container quota, pinned child processes and job threads, the settings route | seconds |
| `tests/test_pause.py` | Pause and Resume of one file: its processes stop and continue, paused time is not a stall or a timeout, cancel while paused, the routes and roles | seconds |
| `tests/test_test_profile.py` | Test profiles: the format, refused keys and values, media by path, test number and traits, files outside the media folders, runs, the CPU limit rule, preview and queue routes, the export | seconds |
| `tests/test_unlabelled_wide_colour.py` | 10-bit 2160p labelled BT.2020 without a transfer label is skipped; unlabelled and labelled files are not; catalog rows of earlier versions are read again | seconds |
| `tests/test_database_threads.py` | Rows read and written by several threads through the one connection are always whole; claiming a job while pages read | seconds |

While changing code, run the fast files and the tests that failed; run everything before a release.

Each test's name or docstring says what it tests. Never skip, disable or loosen a test to get a pass.

## Looking at the UI

Start the server with a scratch data folder and a folder of generated clips, then open the pages (by hand
or with a headless browser):

```
VC_DATA_DIR=/tmp/vc/config VC_MEDIA_ROOTS=/tmp/vc/media VC_TEMP_DIR=/tmp/vc/config/tmp uvicorn vc.api:app --port 7645
ffmpeg -f lavfi -i testsrc2=s=1920x1080:r=24 -f lavfi -i sine -t 30 -c:v libx264 -c:a aac /tmp/vc/media/clip.mkv
```

GPU readings can be faked for the dashboard by replacing `hardware.gpu_stats` before starting uvicorn.

## What CI cannot test

These have only been exercised on the owner's server or not at all. State them in each release.

| Area | State |
|---|---|
| HEVC NVENC encode | Verified on an RTX 3050: whole conversions and Test bench runs |
| NVENC level and maximum bitrate (0.6.0) | Confirmed on the RTX 3050 in the 0.6.0 run: levels 4.1 / 50 Mb/s and 5.1 / 160 Mb/s accepted, no ceiling in 12 searches. Levels above 5.1 and AV1 NVENC with a maximum have not run |
| Half quality steps (0.6.0) | Confirmed on the RTX 3050: the start-up test passes and half steps were chosen in 21 of 48 configurations. Other GPUs untested |
| One process per trial (0.6.0) | Confirmed with HEVC NVENC on the RTX 3050: same scores as separate processes, about a third less time per trial. Quick Sync, VAAPI and AV1 untested |
| Sized retry (0.6.0) | Seen working once on the RTX 3050: a 2160p film that missed the floor by 0.90 passed on the next attempt |
| Encode and verify queues (0.7.0) | CPU encoders and simulated stages only. Never run on a GPU, with large files, or with temporary storage near full |
| Verification by spacing (0.8.0) | The rule is tested with fixed scores, and the scores at spacing 6 and 12 with real video on the CPU. The margins 0.3 and 0.2 are not measured on NVENC output. `detail.coverage_check` in the exports is the evidence to collect |
| Frames picked on the GPU (0.8.0) | A simpler form of the command was run by hand on an RTX 3050 with an 8-bit HEVC source: identical scores. The shipped expression with shifting groups, H.264 and 10-bit sources have not run on a GPU. The self-test at start-up and the fallback per file are tested with stand-in results only |
| Encode frames kept on the GPU (0.8.0) | Never run on a GPU. Arguments, self-test logic and the retry through memory are tested with stand-in results |
| Max CPU usage (0.8.0) | Pinning tested on a 4-thread machine and with stand-in processor layouts (two sockets, hyper-threading). Not run on a two-socket server; whether NVENC, NVDEC or the driver object to a restricted CPU set is unknown; temperature under pinning not measured. The container quota is read from stand-in cgroup files |
| Pause of one file (0.8.0) | Stand-in processes and CPU encoders. Stopping and continuing a process that holds an NVENC or NVDEC session has not been run; whether the driver tolerates a long stop is unknown |
| Test profiles (0.8.0) | Automated tests and a browser check on generated clips; not used on a real library |
| Audio check before the encode (0.7.0) | Opus and FLAC from synthetic audio on the CPU. Whether the packet listings agree on real multichannel tracks, and with GPU decoding of the video in the same command, is untested; a mismatch falls back to measuring the output |
| NVENC preset p5 as default (0.7.0) | Measured on one whole 1080p file and on samples of 11 files (preset set by an imported settings file). 2160p speed and AV1 untested |
| More samples before a long encode (0.7.0) | Tested with fixed scores only; never run on a real long file |
| Variable frame rate (0.7.0) | A generated file with every fifth frame missing, CPU decode. The real case (a 59.94 file averaging 55.47) has not been rerun |
| Tracks Matroska cannot hold (0.7.0) | A generated FLV file with Nellymoser audio. The real AAC case (faulty extradata) has not been rerun; whether decoding such a track succeeds is unknown |
| Load per step in the export (0.7.0) | CPU figures only here; GPU encoder and decoder figures come from the same readings as the dashboard and are untested in this record |
| Packet figures during a full encode (0.6.0) | CPU decode only. With GPU decoding the command is untested; a failure before the first picture falls back to the plain command |
| CPU temperature (0.6.0) | Stand-in sensor files only; whether the container sees the host's sensors is unknown |
| Stall guard (0.6.0) | Simulated stalls only |
| GPU decode (NVIDIA) | Self-test passed on the RTX 3050; it did not shorten the search |
| Encode and score overlap (0.5.0) | No gain on CPU-only test machines; needs a GPU to show |
| AV1 on any GPU, Intel Quick Sync, AMD VAAPI | Never run on hardware |
| ZFS cache reading | Seen working on the owner's host |
| AMD and Intel GPU readings | Untested; Intel GPU load is not reported |
| Health check on real damaged files | Generated faults only |
| Animation detector thresholds | Set from 64 labelled files of one library; held-frame and grain limits are provisional |
| Audio thresholds | Synthetic audio only |

## Security testing

Version 0.5.0 added sign-in. Before that release the code was reviewed and a local copy was tested.
`tests/test_auth.py` keeps every rule that came out of it checked, and `tests/test_account_setup.py`
those of the 0.6.0 sign-in changes, which were reviewed and tried the same way. Areas covered:

| Area | Tried |
|---|---|
| No session | Every route with every method, odd Host headers and paths, static files, malformed cookies and sign-in bodies |
| Sessions | Token storage, cookie flags, reuse after sign-out, role change, password reset and deletion |
| Roles | Every route as Viewer, as Operator and as a user who must still change the password |
| Cross-site | Requests carrying a valid session and a foreign Origin |
| Paths | Browse, queue, analyze, check, watch and scan with paths outside the media folders, links, odd characters |
| File names | Names with shell syntax, option-like names, quotes, newlines and markup through conversion, test and health check |
| Pages | Markup in file names, user names and imported files |
| Settings import | Wrong types, out-of-range values, folders outside the media folders, very large and deeply nested files |
| Size | Large request bodies and bodies without a length |
| Guessing | Repeated wrong passwords at sign-in and in the password change form |

Repeat this after any change to `vc/auth.py`, the gate in `vc/api.py`, or how paths and job options are
taken from requests. Findings that are not yet fixed are reported to the owner directly and are not
written into this repository, because it is public. Tests against a live installation need the owner's
written authorization.
