# Testing

## Automated tests

```
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
pytest -q
```

Needs an ffmpeg with libx265 and libvmaf first on `PATH` (a current static BtbN GPL build works; the
ffmpeg 6.1 packaged by Debian and Ubuntu gives wrong VMAF results). The full suite takes about 20 to 25
minutes on a few CPU cores because it encodes and measures real synthetic video. No GPU is needed.

| File | Covers | Time |
|---|---|---|
| `tests/test_units.py` | Search logic, prediction, classifier rules, encoder lists, probe rules, Test bench selection | seconds |
| `tests/test_auth.py` | Sign-in, roles on every route, sessions, throttling, both reset methods | seconds |
| `tests/test_about.py` | About data, exports, redaction, settings import and validation, log limits | seconds |
| `tests/test_testbench.py` | Test bench scan cache, preview, queued set, redacted export | seconds |
| `tests/test_pipeline.py` | Whole conversions and test jobs on CPU encoders with real ffmpeg | minutes |
| `tests/test_health.py` | Damage detection and container repair on generated faults | minutes |
| `tests/test_dynamic.py` | Dolby Vision and HDR10+ carry-over | CI only |
| `tests/test_account_setup.py` | First sign-in: user name and password, the stand-in account, hand-over after a reset, the per-account limit, the origin check, versioned page files | seconds |
| `tests/test_bitrate_limit.py` | NVENC level and maximum bitrate by picture size and frame rate, the measuring mode | seconds |
| `tests/test_half_steps.py` | Half-step self-test and its log lines, half steps in the search, whole numbers for encoders without fractions | seconds |
| `tests/test_stall_guard.py` | A step that stops making progress is stopped, retried once, then failed | seconds |
| `tests/test_retry_sizing.py` | Which setting a retry uses after a quality miss, and the saving recheck | seconds |
| `tests/test_issues.py` | Issues list: count, one entry per file and kind, roles, closing after a rerun, redacted export | seconds |
| `tests/test_cpu_temperature.py` | CPU temperature from stand-in sensor files | seconds |
| `tests/test_testbench_extremes.py` | Largest and highest-bitrate file per resolution in every set; the comparison option | seconds |
| `tests/test_dependencies.py` | Packages pinned to exact versions with checksums | seconds |
| `tests/test_sample_methods.py` | Combined against separate trials on real video: same frames, close sizes and scores, fallback on a mismatch | about a minute |
| `tests/test_search_outcomes.py` | Ceiling, encoder error on every configuration, unwritable tracks, no picture size, stall: how each is reported | about a minute |
| `tests/test_decoded_facts.py` | Wrong header frame count and rate become warnings; measured bitrates; search progress | minutes |

The Dolby Vision tests need `dovi_tool` and `hdr10plus_tool`, which CI installs at pinned versions with
checksums. Without them those tests skip. While changing code, run the fast files and the tests that
failed; run everything before a release.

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
| NVENC level and maximum bitrate (0.6.0) | The cause and the cure were measured by hand on the RTX 3050 (level 5.0, 100 Mb/s). The app's own table (4.1 / 50 Mb/s, 5.1 / 160 Mb/s and higher) has not run on hardware, nor has AV1 NVENC with a maximum |
| Half quality steps (0.6.0) | CPU x265 only. The app tests the GPU at start-up and logs the result |
| One process per trial (0.6.0) | CPU encoders only: speed on a GPU, forced keyframes at sample joins on NVENC, Quick Sync and VAAPI, and the effect on the sample 1% low are unmeasured |
| Packet figures during a full encode (0.6.0) | CPU decode only. With GPU decoding the command is untested; a failure before the first picture falls back to the plain command |
| CPU temperature (0.6.0) | Stand-in sensor files only; whether the container sees the host's sensors is unknown |
| Stall guard (0.6.0) | Simulated stalls only |
| GPU decode (NVIDIA) | Self-test passed on the RTX 3050; it did not shorten the search |
| Encode and score overlap (0.5.0) | No gain on CPU-only test machines; needs a GPU to show |
| AV1 on any GPU, Intel Quick Sync, AMD VAAPI | Never run on hardware |
| ZFS cache reading | Seen working on the owner's host |
| AMD and Intel GPU readings | Untested; Intel GPU load is not reported |
| Health check on real damaged files | Generated faults only |
| Dolby Vision and HDR10+ carry-over | Generated metadata on the CPU encoder only; currently unused |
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
