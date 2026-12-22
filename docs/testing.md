# Testing

## Automated tests

```
pip install -r requirements.txt pytest httpx
pytest -q
```

Needs an ffmpeg with libx265 and libvmaf first on `PATH` (a current static BtbN GPL build works; the
ffmpeg 6.1 packaged by Debian and Ubuntu gives wrong VMAF results). The full suite takes about 15 to 20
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
| NVENC `-tier high` (0.4.1) | Not yet confirmed on hardware; it should lift the 2160p bitrate ceiling |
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
`tests/test_auth.py` keeps every rule that came out of it checked. Areas covered:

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
