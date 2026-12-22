# Architecture

Python 3.12, FastAPI served by uvicorn, SQLite in WAL mode, and a web UI in plain JavaScript with no build
step. One process. Port 7645. Everything the program keeps is under the data folder (`VC_DATA_DIR`,
`/config` in the image): the database, the log files, the redaction key and temporary samples.

## How a file is processed

`vc/pipeline.py` is the whole sequence for one job:

1. **Probe** (`probe.py`): ffprobe reads the streams into a `MediaInfo`. A stated video bitrate that the
   file size cannot hold is replaced by one derived from the size.
2. **Support check** (`pipeline.check_supported`): HDR, interlaced, more than 10-bit, several video
   streams, shorter than 20 seconds, already converted, and the same-codec rules. A skipped file says why.
3. **Classify** (`classify.py`): animation or live action from decoded frames (flat-area share, share of
   held frames, grain). Above 1080p the picture alone never says animation.
4. **Audio plan** (`audio.py`, `audiocheck.py`): copy by default; in Automatic mode lossless tracks may
   go to Opus when the estimated saving passes the threshold, and the result is measured against the source.
5. **Quality search** (`quality.py`): short samples are stream-copied from across the file. For each
   candidate encoder configuration (`encoders.py`, how many depends on the search depth) the search
   encodes the samples at a quality level, scores them with VMAF, predicts the level that should just
   pass, and repeats until the lowest passing level is found. The smallest passing configuration wins.
6. **Encode** the whole file with the chosen settings.
7. **Verify**: structure (duration, frame count, every track, attachments, chapters, flags) and
   whole-file VMAF. A miss retries at higher quality, up to the attempt limit.
8. **Finalize**: only a verified, smaller output is moved into place. Otherwise the original stays.

A test job (Test bench) runs steps 1 to 5, or all of them at full depth, and never writes to the library.

## Modules (`vc/`)

| Module | Does |
|---|---|
| `api.py` | Every HTTP route, the sign-in gate, path checks, startup and shutdown |
| `auth.py` | Accounts, scrypt password hashes, sessions, roles, sign-in throttle, the reset command |
| `config.py` | Environment, setting defaults, allowed values and ranges, `clean_setting()` |
| `db.py` | SQLite: jobs, ledger of analyzed files, savings, outcomes, settings, watch folders, Test bench catalog, users, sessions |
| `worker.py` | The job manager: concurrency, look-ahead analysis of the next file, queue order, schedule |
| `pipeline.py` | One job from probe to finalize; health checks |
| `probe.py` | ffprobe into `MediaInfo` |
| `encoders.py` | Encoder definitions and the candidate configurations per encoder and content type |
| `hardware.py` | Which encoders work on this machine, GPU readings, the GPU-decode self-test |
| `quality.py` | Sample cutting, trial encodes, VMAF measurement, the search |
| `classify.py` | Animation or live action |
| `audio.py`, `audiocheck.py` | Audio plan and estimate; audio verification with Zimtohrli |
| `dynamic.py` | Dolby Vision profile 8.1 and HDR10+ carry-over (currently unused, see requirements) |
| `health.py` | Detects damaged sources, classifies the fault, repairs container faults by a verified remux |
| `learn.py` | The outcomes table: statistics, learned starting point for the search, expected saving |
| `scanner.py` | Finds video files for manual adds and watch folders |
| `telemetry.py` | System utilization history and job stage marks for the dashboard timeline |
| `testbench.py` | Header scan kept in the database, trait combinations, the representative test set |
| `about.py`, `redact.py` | About data, settings export and import, log export, redaction |
| `log.py` | Log files limited by size and age, usage figure, purge |
| `tools.py` | Running ffmpeg and the other tools, with progress and cancellation |

## Two ffmpeg builds

The image carries jellyfin-ffmpeg (encoding and probing; it bundles the GPU driver stacks) and a static
BtbN build (VMAF and audio checks; `VC_FFMPEG_VMAF`), because jellyfin-ffmpeg has no libvmaf. Neither has
the CUDA version of VMAF, so measurement runs on the CPU. Decoding for audio checks must use the BtbN build.

## Access control

Every `/api` route except sign-in and `/api/health` needs a session cookie (`vc_session`, HttpOnly,
SameSite=Strict; the database stores only a hash of the token). `auth.required_role()` maps method and
path to the least role: reading needs Viewer, acting on jobs needs Operator, and users, settings, watch
folders, the ledger, log management and imports need Admin. Requests that change something must come from
the same origin. While an account still has a password it must change, only the password change works.

## Data model notes

- `jobs`: queue and history for conversions, tests and health checks (`kind`). `detail` is a JSON record
  of everything measured; the job dialog and the exports show it.
- `ledger`: one row per analyzed file (path, size, modification time, outcome) so scans skip it next time.
- `outcomes`: one compact row per finished file; the Statistics page and `learn.py` read only this.
- `catalog`: what a Test bench scan read from each file's header, reused while size and time are unchanged.
- `settings`: key and JSON value; keys starting with `_` are internal state.

## Web UI (`web/`)

`app.js` renders every page from state with a small `h()` element helper and polls the API every two
seconds. Controls a role may not use are left out of the page; the server enforces the same rules. The
Settings page does not redraw while one of its inputs has focus.
