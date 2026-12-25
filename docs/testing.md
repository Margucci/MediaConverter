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

### The ffmpeg build the checks use

CI downloads one dated static build and verifies its checksum (`.github/workflows/build.yml`). Until
0.9.0 it took the newest build on every run. On 2026-12-25 that build moved x265 from 4.3 to 4.4, and
one test failed although no code had changed: at the same quality level the new encoder wrote a file
40% smaller on the noisy test clip, and the two sample methods, which had agreed within 1%, were 6%
apart (`tests/test_sample_methods.py`, limit 3%). The same code passes with the build of 2026-12-20.

What this means and what is open:

- The image is not affected. It encodes with the Jellyfin build (x265 4.3 in 8.1.3) and uses the static
  build only for libvmaf. The Dockerfile still takes the newest static build.
- The suite was also run with the Jellyfin portable build 8.1.3 for encoding and probing and the static
  build for libvmaf, as the image is set up: 346 of 354 pass. Six of the 8 that differ are audio tests.
  For the four in `tests/test_audio_precheck.py` the cause is confirmed: their test tone comes out as
  a FLAC track of 126 kb/s from one build and 99 kb/s from the other, either side of the "already
  small" threshold of the audio plan, so the track is copied instead of converted. The two audio tests
  in `tests/test_pipeline.py` build the same kind of file. `tests/test_health.py` (the timestamp
  fault) and `tests/test_unlabelled_wide_colour.py` (the real file) have not been looked into. Moving
  the checks to that build is in docs/backlog.md.
- Before a newer x265 reaches the image, the CPU encoder's sample predictions need a look: the test
  above says a sample encoded on its own and the same sample inside one run no longer agree.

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
| `tests/test_import_list.py` | Import lists: `keep` in the format, the Library route's flag, the preview's folder check, safe folder names, where a kept output lands, outputs a conversion would not have kept, source and ledger untouched, one whole import with the CPU encoder | under a minute |
| `tests/test_lowest_moments.py` | The three lowest-scoring moments: ten seconds apart, the real frame numbers of a spaced pass, what a verification records | seconds |
| `tests/test_verification_progress.py` | Verification progress counted in frames: a 29.97 and a 23.976 fps file with a stand-in program, the frames each spacing writes, one real spaced pass on a 30 fps clip | seconds |
| `tests/test_test_profile.py` | Test profiles: the format, refused keys and values, media by path, test number and traits, files outside the media folders, runs, the CPU limit rule, preview and queue routes, the export | seconds |
| `tests/test_unlabelled_wide_colour.py` | 10-bit 2160p labelled BT.2020 without a transfer label is skipped; unlabelled and labelled files are not; catalog rows of earlier versions are read again | seconds |
| `tests/test_frame_times.py` | A clip whose frame rate changes keeps its picture times through a full encode; the "frame times" check passes on it, fails a rounded output, and says "not measured" where the listings cannot be paired | minutes |
| `tests/test_player_pairing.py` | The player's pairing: files whose pictures carry their frame number, in Matroska, MP4 and transport streams, at 23.976, 59.94 and a changing rate; the stream's two halves and both stills show the same picture at the start, between two pictures and at the end; sound from either side; a rounded output is noticed | minutes |
| `tests/test_player_files.py` | Which jobs can be played and the reason where not: output folder, replaced with and without a backup, tests, changed, missing and outside files, links | seconds |
| `tests/test_player_routes.py` | The player's routes: roles, answers without paths, numbers out of range, the take-over, tool errors without file names in a redacted log; with a real server: the ffmpeg process ends after a disconnect, an unread stream, a second open and at shutdown | about a minute |
| `tests/test_waiting_status.py` | A file standing in line is recorded as waiting and the list views are told: first encode, another attempt after a quality miss, waiting to be verified | seconds |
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
| Verification by spacing (0.8.0; margins 0.9.0) | The rule is tested with fixed scores, and the scores at spacing 6 and 12 with real video on the CPU. On the RTX 3050 (0.8.0): five whole files on every frame gave the figures in docs/tuning.md, and real passes at every 6th and 12th frame ran without a fallback. The 0.9.0 rule (0.2 after a wide pass, every 3rd final from 10,000 frames) has not run on a GPU; it changes which pass follows, not how a pass is scored |
| Frames picked on the GPU (0.8.0) | Run on the RTX 3050 in 0.8.0: self-test passed, 8-bit H.264 (398 frames per second at 1080p alone) and 10-bit HEVC sources, no fallbacks. Other cards untested; each tests itself at start-up |
| Encode frames kept on the GPU (0.8.0) | Run on the RTX 3050 in 0.8.0: self-test passed for 8-bit and 10-bit, every encode of two runs kept its frames on the GPU, none fell back. The retry through memory has only run with stand-in results |
| Max CPU usage (0.8.0), scoring reserve (0.9.0) | Run on a two-socket server at 39% (28 of 72 threads, no container limit): encodes beside scoring at 254 to 256 frames per second (1080p) and 71 to 81 (2160p). Temperature under pinning not measured. The reserve of 4 was measured there through a test profile; that scoring started beside a CPU-frame encode takes the smaller set is tested on a 4-thread machine only, and the 8 for that case is not measured. The container quota is read from stand-in cgroup files |
| Pause of one file (0.8.0) | Tried by hand on the RTX 3050: one pause during an encode and one during a verification, both resumed and finished with the right frame count, paused time recorded (13.6 and 10.7 s). Long stops untested |
| Test profiles (0.8.0) | Two profiles run on a real library (9 files) |
| Import list (0.9.0) | Automated tests with the CPU encoder on generated clips and a browser check. Not run on a GPU or a real library: the move into a real output folder (another filesystem than the temp folder is not involved: the output is written beside its destination), ownership of the kept file, and space on a real pool are unverified |
| Lowest-scoring moments (0.9.0) | Fixed scores and one CPU run. Whether the moments are the ones that look worst on real content is for the owner's check by eye |
| Verification progress in frames (0.9.0) | Stand-in program and one real spaced pass on a 30 fps clip on the CPU. Not seen on the GPU path (frames picked on the GPU report the same `frame=` counter) |
| Audio check before the encode (0.7.0) | Opus and FLAC from synthetic audio on the CPU. Whether the packet listings agree on real multichannel tracks, and with GPU decoding of the video in the same command, is untested; a mismatch falls back to measuring the output |
| NVENC preset p5 as default (0.7.0) | Measured on one whole 1080p file and on samples of 11 files (preset set by an imported settings file). 2160p speed and AV1 untested |
| More samples before a long encode (0.7.0) | Tested with fixed scores only; never run on a real long file |
| Frame times kept (0.10.0) | CPU encoders and generated clips whose frame rate changes. Not run with NVENC, Quick Sync or VAAPI: the option acts before the encoder, so the same result is expected, and the "frame times" check of the first real conversion shows it. Real variable frame rate sources not rerun |
| Side-by-side player (0.10.0) | Automated tests with small generated files on the CPU path, and a browser check in headless Chromium (open, moments, frame steps, divider, playing, sound switch, 1:1, seeker, leaving). Never run: the GPU path and its self-test, real 2160p files (start time, speed, the time to an exact frame), playing beside running jobs, Safari and Firefox, full screen, a reverse proxy or tunnel in between, a second window taking over in a real browser |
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
