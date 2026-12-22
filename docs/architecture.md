# Architecture

Python 3.12, FastAPI served by uvicorn, SQLite in WAL mode, and a web UI in plain JavaScript with no build
step. One process. Port 7645. Everything the program keeps is under the data folder (`VC_DATA_DIR`,
`/config` in the image): the database, the log files, the redaction key and temporary samples.

## How a file is processed

`vc/pipeline.py` is the whole sequence for one job:

1. **Probe** (`probe.py`): ffprobe reads the streams into a `MediaInfo`. A stated video bitrate that,
   with the known audio, exceeds the file by more than 1% is replaced by one derived from the size.
2. **Support check** (`pipeline.check_supported`): HDR, interlaced, more than 10-bit, several video
   streams, shorter than 20 seconds, no readable picture size, already converted, and the same-codec
   rules. Then `_check_container` copies two seconds of the other tracks into a Matroska scratch file, so
   a track Matroska cannot hold is refused before any measuring. A skipped file says why.
3. **Classify** (`classify.py`): animation or live action from decoded frames (flat-area share, share of
   held frames, grain). Above 1080p the picture alone never says animation.
4. **Audio plan** (`audio.py`, `audiocheck.py`): copy by default; in Automatic mode lossless tracks may
   go to Opus when the estimated saving passes the threshold, and the result is measured against the source.
5. **Quality search** (`quality.py`): short samples are stream-copied from across the file. For each
   candidate encoder configuration (`encoders.py`, how many depends on the search depth) the search
   encodes the samples at a quality level, scores them with VMAF, predicts the level that should just
   pass, and repeats until the lowest passing whole level is found; then half a step further is tried
   when the trials around it predict a pass and the encoder acts on fractions. The smallest passing
   configuration wins. A trial is one encoder process and one scoring process for all samples
   (`_trial_combined`: samples decoded, trimmed, joined with a forced keyframe at each join, piped from
   the encoding ffmpeg through `tools.run_encode_into_score` into the measuring ffmpeg). If the frame
   counts on the two sides differ, or the tool fails, the trial is repeated with one process per sample
   (`_trial_separate`) and the rest of the job stays on that method. A bitrate ceiling (bytes stop
   growing while quality is asked to rise) ends the search for the file.
6. **Encode** the whole file with the chosen settings. The same command writes the size and time of
   every encoded video packet (output average and peak bitrate) and a packet listing of the source's
   video stream (its real bitrate). If that command fails before the first picture it is run once more
   without the extra figures.
7. **Verify**: structure (duration, frame count, frame rate, every track, attachments, chapters, flags)
   and whole-file VMAF. Frame count and rate are held against the frames the source decoded to during
   the encode; a header that disagrees is a warning. A quality miss retries: a configuration already
   measured on the samples that covers the miss, or a step of miss divided by the file's own slope,
   whichever predicts the smaller file; the minimum saving is checked again first.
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
| `encoders.py` | Encoder definitions, the candidate configurations per encoder and content type, the NVENC level and maximum bitrate (`rate_limit`), which encoders take half steps |
| `hardware.py` | Which encoders work on this machine, GPU readings, the GPU-decode self-test, the half-step self-test |
| `quality.py` | Sample cutting, trial encodes (combined or separate), VMAF measurement, the search, bitrate profile of an encode |
| `issues.py` | The Issues list: the kinds, recording, listing, the redacted export |
| `classify.py` | Animation or live action |
| `audio.py`, `audiocheck.py` | Audio plan and estimate; audio verification with Zimtohrli |
| `dynamic.py` | Dolby Vision profile 8.1 and HDR10+ carry-over (currently unused, see requirements) |
| `health.py` | Detects damaged sources, classifies the fault, repairs container faults by a verified remux |
| `learn.py` | The outcomes table: statistics, learned starting point for the search, expected saving |
| `scanner.py` | Finds video files for manual adds and watch folders |
| `telemetry.py` | System utilization history, CPU temperature from the host's sensors, job stage marks for the dashboard timeline |
| `testbench.py` | Header scan kept in the database, trait combinations, the representative test set |
| `about.py`, `redact.py` | About data, settings export and import, log export, redaction |
| `log.py` | Log files limited by size and age, usage figure, purge |
| `tools.py` | Running ffmpeg and the other tools, with progress, cancellation and the stall guard; the encode-into-score pipe |

## Two ffmpeg builds

The image carries jellyfin-ffmpeg (encoding and probing; it bundles the GPU driver stacks) and a static
BtbN build (VMAF and audio checks; `VC_FFMPEG_VMAF`), because jellyfin-ffmpeg has no libvmaf. Neither has
the CUDA version of VMAF, so measurement runs on the CPU. Decoding for audio checks must use the BtbN build.

## Access control

Every `/api` route except sign-in and `/api/health` needs a session cookie (`vc_session`, HttpOnly,
SameSite=Strict; the database stores only a hash of the token). `auth.required_role()` maps method and
path to the least role: reading needs Viewer, acting on jobs needs Operator, and users, settings, watch
folders, the ledger, log management and imports need Admin. Requests that change something must come from
the same origin: the request's Origin must match its Host header or a name in `VC_PUBLIC_HOSTS`
(forwarded-host headers are not consulted). While an account still has a password it must change, or is
the stand-in account `username`, only the setup step works. Failed sign-ins are slowed per address and,
after ten in a row, per account from any address (`signin_failures` table); it is a wait, never a lock.

The page itself (`/`) is served by `api._page()` with the version added to the script and style
addresses and marked to be rechecked every time, so a new version never runs with old page files.

## Data model notes

- `jobs`: queue and history for conversions, tests and health checks (`kind`). `detail` is a JSON record
  of everything measured; the job dialog and the exports show it.
- `ledger`: one row per analyzed file (path, size, modification time, outcome) so scans skip it next time.
- `outcomes`: one compact row per finished file; the Statistics page and `learn.py` read only this.
- `catalog`: what a Test bench scan read from each file's header, reused while size and time are unchanged.
- `issues`: one row per file and kind (`UNIQUE(path, kind)`), with the message, figures, job and version.
  Recording the same kind again refreshes and reopens it. A job that ends "done" closes the entries
  earlier jobs left for its path; its own warnings stay.
- `settings`: key and JSON value; keys starting with `_` are internal state.

## Web UI (`web/`)

`app.js` renders every page from state with a small `h()` element helper and polls the API every two
seconds. Controls a role may not use are left out of the page; the server enforces the same rules. The
Settings page does not redraw while one of its inputs has focus.
