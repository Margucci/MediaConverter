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
   a track Matroska cannot hold is found before any measuring. When that fails each track is tested
   alone and named; the setting `unsupported_tracks` decides: skip the file (default), convert (audio
   only: decoded and packed as FLAC, then measured like any converted track), or drop (negative `-map`
   in the encode, and the file is treated as if it never had the track). A skipped file says why.
3. **Classify** (`classify.py`): animation or live action from decoded frames (flat-area share, share of
   held frames, grain). Above 1080p the picture alone never says animation.
4. **Audio plan** (`audio.py`, `audiocheck.py`): copy by default; in Automatic mode lossless tracks may
   go to Opus when the estimated saving passes the threshold. `_precheck_audio` then encodes each such
   track alone into the work folder, measures it against the source, and either sets the track back to
   copy or replaces the estimated saving by the real one. It keeps a fingerprint of the track's packet
   listing (count and hash of every packet's time and size). The stand-alone file is deleted.
5. **Quality search** (`quality.py`): short samples are stream-copied from across the file. For each
   candidate encoder configuration (`encoders.py`, how many depends on the search depth) the search
   encodes the samples at a quality level, scores them with VMAF, predicts the level that should just
   pass, and repeats until the lowest passing whole level is found; then half a step further is tried
   when the trials around it predict a pass and the encoder acts on fractions. The smallest passing
   configuration wins. When none reaches target plus margin, `_without_margin` takes the smallest
   trial that reaches the target itself and the floor. For a long file on a close call,
   `_extra_samples` scores 25 further samples at the chosen level and lowers it if they miss.
   A trial is one encoder process and one scoring process for all samples
   (`_trial_combined`: samples decoded, trimmed, joined with a forced keyframe at each join, piped from
   the encoding ffmpeg through `tools.run_encode_into_score` into the measuring ffmpeg). If the frame
   counts on the two sides differ, or the tool fails, the trial is repeated with one process per sample
   (`_trial_separate`) and the rest of the job stays on that method. A bitrate ceiling (bytes stop
   growing while quality is asked to rise) ends the search for the file.
6. **Encode** the whole file with the chosen settings, when the job's turn at the encoder comes (see
   Stages below). The same command writes the size and time of every encoded video packet (output
   average and peak bitrate), a packet listing of the source's video stream (its real bitrate) and a
   packet listing of every re-encoded audio track. If that command fails before the first picture it
   is run once more without the extra figures.
7. **Verify**, when the job's turn at verification comes: structure (duration, frame count, frame
   rate, every track, attachments, chapters, flags) and whole-file VMAF. Frame count and rate are held
   against the frames the source decoded to during the encode; a header that disagrees is a warning,
   and a source labelled with one rate and averaging another (variable frame rate) is held to frame
   count and duration. `_confirm_audio` compares each re-encoded track's packet listing with the
   fingerprint from step 4 and measures the track on the output only when they differ. `_coverage`
   picks the frames to score: the selected coverage, or for close calls and retries every 3rd frame
   first and every frame only when that result is within 0.2 of a limit (files under ten minutes:
   every frame). A quality miss retries: a configuration already
   measured on the samples that covers the miss, or a step of miss divided by the file's own slope,
   whichever predicts the smaller file; the minimum saving is checked again first.
8. **Finalize**: only a verified, smaller output is moved into place. Otherwise the original stays.

A test job (Test bench) runs steps 1 to 5, or all of them at full depth, and never writes to the library.

### Stages

`worker.Manager` keeps a stage for every running job: `search`, `encode_wait`, `encode`, `verify_wait`,
`verify`, `finish`. A new job starts while fewer than `concurrency` jobs are searching and fewer than
`ENCODE_QUEUE` (5) analyzed files wait. `enter_encode` admits the head of the encoder line when no job
is encoding and fewer than `VERIFY_QUEUE` (5) outputs wait, and when the job's own space check passes
or no other output is waiting. `enter_verify` admits the head of the verification line when no job is
being verified. A job that fails verification re-enters the encoder line at its head. The job's database
status does not change while it waits; `detail.waiting` says "encode" or "verify" and the page shows
such jobs under "In line". Waiting outputs live in the job's work folder and are lost on a restart: the
job is queued again from analysis.

Every step is timed with `Pipeline._step`, which appends start, end, seconds and the average CPU, GPU
encoder and GPU decoder load (`telemetry.average`, from a 12-hour ring of samples) to
`detail.timing.steps`.

## Modules (`vc/`)

| Module | Does |
|---|---|
| `api.py` | Every HTTP route, the sign-in gate, path checks, startup and shutdown |
| `auth.py` | Accounts, scrypt password hashes, sessions, roles, sign-in throttle, the reset command |
| `config.py` | Environment, setting defaults, allowed values and ranges, `clean_setting()` |
| `db.py` | SQLite: jobs, ledger of analyzed files, savings, outcomes, settings, watch folders, Test bench catalog, users, sessions |
| `worker.py` | The job manager: how many files are analyzed at once, the lines for the encoder and for verification, queue order, schedule |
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
  earlier jobs left for its path. Kinds in `issues.HANDLED` are held back while the job runs and are
  recorded only if it does not end "done"; kinds in `issues.JOB_ONLY` are never recorded.
- `settings`: key and JSON value; keys starting with `_` are internal state.
- One connection serves every thread (web routes, the queue manager, each job). `Database._exec` runs
  a statement and reads all of its rows under one lock and returns them as a `_Result`; a cursor read
  after the lock is released can be reset by another thread that runs the same SQL.

## Web UI (`web/`)

`app.js` renders every page from state with a small `h()` element helper and polls the API every two
seconds. Controls a role may not use are left out of the page; the server enforces the same rules. The
Settings page does not redraw while one of its inputs has focus.
