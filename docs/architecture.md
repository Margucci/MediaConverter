# Architecture

Python 3.12, FastAPI served by uvicorn, SQLite in WAL mode, and a web UI in plain JavaScript with no build
step. One process. Port 7645. Everything the program keeps is under the data folder (`VC_DATA_DIR`,
`/config` in the image): the database, the log files, the redaction key and temporary samples.

## How a file is processed

`vc/pipeline.py` is the whole sequence for one job:

1. **Probe** (`probe.py`): ffprobe reads the streams into a `MediaInfo`. A stated video bitrate that,
   with the known audio, exceeds the file by more than 1% is replaced by one derived from the size.
   A display matrix (a picture stored turned, as phones do) is read by `probe.turn`: `rotation`,
   `display_matrix`, the stored size, and `width` and `height` as shown. Such a file is decoded into
   memory everywhere, where ffmpeg turns it upright; no step keeps its frames on the GPU (0.17.0).
   The size class of a picture (`learn.resolution`: 2160p, 1080p, 720p, SD) goes by the picture whichever
   way up it is. The quality model (`quality.model_arg`), the learned starting point, the probably-HDR
   rule and the traits in Statistics all ask it (0.17.1).
   A picture with an odd width or height is encoded without its last column and/or row
   (`encoders.even_picture`, first in every encode's filters and on the reference of every score), is
   decoded on the CPU in every step, and its conversion is checked against the even size
   (`detail.even_picture`; 0.20.0).
2. **Support check** (`pipeline.check_supported`): HDR, 10-bit 2160p labelled BT.2020 without a
   transfer label (`probe.unlabelled_wide_colour`), interlaced, more than 10-bit, several video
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
5. **Quality search** (`quality.py`): short samples are stream-copied from across the file. A sample
   whose span stores no picture (the source holds one picture there) is cut again at the nearest place
   that has pictures, clear of the other samples, or left out (`quality.nearest_pictures`; noted in
   `detail.samples_moved`). For each
   candidate encoder configuration (`encoders.py`, how many depends on the search depth) the search
   encodes the samples at a quality level, scores them with VMAF, predicts the level that should just
   pass, and repeats until the lowest passing whole level is found; then half a step further is tried
   when the trials around it predict a pass and the encoder acts on fractions. The smallest passing
   configuration wins. When none reaches target plus margin, `_without_margin` takes the smallest
   trial that reaches the target itself and the floor. For a file of 30 minutes or more whose sample
   1% low is less than 2.0 above the floor, `_extra_samples` scores 25 further samples at the chosen
   level and lowers it if they miss. A conversion ends there, original kept, when a round misses and the
   saving predicted at that level is already below the minimum (every level that could pass is larger).
   A trial is one encoder process and one scoring process for all samples
   (`_trial_combined`: samples decoded, trimmed, joined with a forced keyframe at each join, piped from
   the encoding ffmpeg through `tools.run_encode_into_score` into the measuring ffmpeg). If the frame
   counts on the two sides differ, or the tool fails, the trial is repeated with one process per sample
   (`_trial_separate`) and the rest of the job stays on that method. Every filter over a sample cuts at
   `Sample.cut_at`: the sample's start less the time its excerpt begins at, because ffmpeg counts a
   file's times from its first picture (0.18.0). A trial that ends with the encoder's "out of memory"
   is no such failure: it waits until another file leaves a step on the card
   (`Manager.wait_for_other_work`) and runs again, up to three times, and a search in which a
   configuration stayed unmeasured that way cannot end in a saving verdict (`Pipeline._kept_for_saving`;
   the job fails with the issue `gpu_memory`). A bitrate ceiling (bytes stop
   growing while quality is asked to rise) ends the search for the file.
6. **Encode** the whole file with the chosen settings, when the job's turn at the encoder comes (see
   Stages below). The same command writes the size and time of every encoded video packet (output
   average and peak bitrate), a packet listing of the source's video stream (its real bitrate) and a
   packet listing of every re-encoded audio track. If that command fails before the first picture it
   is run once more without the extra figures. Where the self-test allows, decoded frames stay on the
   GPU (`encoders.GPU_FRAMES`, `GPU_FRAME_FILTER`); if that encode fails it is run once more through
   memory and `detail.decode.encode_frames` says why.
7. **Verify**, when the job's turn at verification comes: structure (duration, start, frame count,
   frame rate, every track, attachments, chapters, flags) and whole-file VMAF. "start" (0.22.0,
   `pipeline.starts_late`) holds how long after its beginning the output shows its first picture against
   the same wait in the source, with a tenth of a second allowed: the length check allows a thousandth
   of the length and the frame times are counted from each file's first picture, so neither sees a file
   that begins late as a whole. A source that stores sound before its beginning (a clip cut by copying:
   `pipeline.stored_before_start`) gets `-copypriorss:a 0`, so a copied audio track is written without
   it (`detail.before_start`). Frame count and rate are held
   against the frames the source decoded to during the encode; a header that disagrees is a warning,
   and a source labelled with one rate and averaging another (variable frame rate) is held to frame
   count and duration. When "frame times" alone fails and the source's own picture times step back at
   a keyframe (`pipeline.backward_steps`), the file is kept with that reason instead of failing
   (0.17.1). When no step back is found, the file is MP4 or MOV and a picture carries the very time of
   the picture stored before it (`pipeline.equal_times`), the same setting is encoded once more with
   the input option `pipeline.RETIME`, which moves that picture by one tick, and verified again
   (0.18.1; `detail.equal_times`); that encode is not counted as one of the attempts per file (0.19.0). `_confirm_audio` compares each re-encoded track's packet listing with the
   fingerprint from step 4 and measures the track on the output only when they differ. `_coverage`
   picks the frames to score: every frame for a file under ten minutes or when the setting says so,
   otherwise the widest spacing of `quality.SPACINGS` (12, 6, 3) that still scores `MIN_SCORED`
   (5,000) frames. A result at every 6th or 12th frame within 0.2 of a limit is scored again at every
   3rd frame. A result at every 3rd frame is final when it scored `FINAL_SCORED` (10,000) frames or more; with fewer, one
   within 0.2 of a limit is scored again at every frame. At spacing 6 and 12 `quality.group_select` keeps groups of three neighbouring
   frames in a period of 97 frames (so the kept positions drift through any fixed cadence) and libvmaf
   scores the middle of each group (`n_subsample=3`); where the self-test passed the frames are picked
   on the GPU before `hwdownload`, otherwise after decoding. The frame count is checked against the
   encode's own counts, not against what was scored. Progress is counted in frames written against
   `quality.frames_fed` (scoring retimes every frame to 40 ms, so time would mislead). The three
   lowest-scoring frames of the deciding pass, ten seconds apart, go to `detail.lowest_moments`
   (`quality.lowest_moments`). A quality miss retries: a configuration already
   measured on the samples that covers the miss, or a step of miss divided by the file's own slope,
   whichever predicts the smaller file; the minimum saving is checked again first.
   Since 0.15.2 the encoded file's real size is held against the minimum saving before any of this
   (`Pipeline._real_saving`, called when the encode ends, on every attempt and for a video copy): an
   output that saves too little is not verified. The size is noted in `detail.encoded` (attempt, size,
   saving, and the prediction it missed), which the pages show in place of the prediction. Where the
   converted audio alone saves enough, `_copy_instead` is asked once more with the real size. A Test
   bench job is never stopped by it.
8. **Finalize**: only a verified, smaller output is moved into place. Otherwise the original stays.

A test job (Test bench) runs steps 1 to 5, or all of them at full depth, and never writes to the library.
A full test from an import list (`options.test_keep`, set only by `testprofile.queue`) moves its verified
output to `<output folder>/<list name>[/<run label>]/<folders below the media folder>/` instead of
deleting it (`Pipeline._finish_test`, `_keep_output`) and encodes with the real bitrate maximum
(`Pipeline.measuring` is false). It still leaves the ledger, the savings and the source alone.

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
`detail.timing.steps`. Time spent paused is taken out and recorded as `paused_seconds`.

### CPU limit and pause

`vc/cpu.py` turns the settings `cpu_limit_pct` and `cpu_scoring_reserve` into CPU sets
(`cpu.limits()`): all CPUs video work may use, the smaller set for scoring (reserve 4 by default), and
a still smaller one (`scoring_tight`, at least 8 kept free) that scoring uses when it starts while a
full encode handles its frames on the CPU. The pipeline marks such an encode with
`tools.encoding(on_cpu=...)`, decided by `encoders.frames_on_gpu`; `tools.spawn` and
`tools.scoring_threads` pick the set at the moment a scoring process starts. CPUs are taken as whole
cores with both threads, alternating between sockets (read from `/sys/devices/system/cpu`). A cgroup
quota lower than the limit bounds the count and produces a notice. Nothing is limited when the setting
is 0 and there is no quota.

Each job has a `tools.Work`: the register of its running processes, its CPU sets and its pause state.
`tools.working(work)` makes it current for the job's thread (and pins that thread); `tools.spawn` and
`tools.run` start every process under it, pinned by setting the calling thread's affinity around
`Popen` so the child inherits it. `Work.pause()` sends SIGSTOP to the job's processes and holds new
ones; `resume()` sends SIGCONT. Timeouts and the stall guard subtract paused time. The manager keeps
the handles (`Manager.pause`, `resume`, `paused_ids`); the routes are `POST /api/jobs/{id}/pause` and
`/resume`, and `/api/status` lists the paused ids.

## Modules (`vc/`)

| Module | Does |
|---|---|
| `api.py` | Every HTTP route, the sign-in gate, path checks, startup and shutdown |
| `auth.py` | Accounts, scrypt password hashes, sessions, roles, sign-in throttle, the reset command |
| `config.py` | Environment, setting defaults, allowed values and ranges, `clean_setting()` |
| `db.py` | SQLite: jobs, ledger of analyzed files, savings, outcomes, settings, watch folders, Test bench catalog, users, sessions |
| `worker.py` | The job manager: how many files are analyzed at once, the lines for the encoder and for verification, queue order, schedule, the possible savings of every waiting file (in both queue orders), the wait for other work on the card |
| `pipeline.py` | One job from probe to finalize; health checks |
| `probe.py` | ffprobe into `MediaInfo` |
| `encoders.py` | Encoder definitions, the candidate configurations per encoder and content type, the NVENC level and maximum bitrate (`rate_limit`), which encoders take half steps |
| `hardware.py` | Which encoders work on this machine, GPU readings, the GPU self-tests (decode, picking frames, encode frames kept on the GPU), the half-step self-test. The self-tests run on a thread of their own from the start of the app (`start_checks`); pages read `checks_known()` and never wait |
| `quality.py` | Sample cutting, trial encodes (combined or separate), VMAF measurement at every frame or at a spacing, the search, bitrate profile of an encode |
| `issues.py` | The Issues list: the kinds, recording, listing, the redacted export |
| `classify.py` | Animation or live action |
| `audio.py`, `audiocheck.py` | Audio plan and estimate; audio verification with Zimtohrli |
| `cpu.py` | The CPU limit: which CPUs video work may use, the smaller set for scoring, the container quota |
| `compare.py` | The side-by-side player: which two files a finished job can be played from, the paired stream and the exact stills, the one player and its processes |
| `health.py` | Detects damaged sources, classifies the fault, repairs container faults by a verified remux |
| `update.py` | The update notice (reads the published `VERSION` and `CHANGELOG.md` and, for a newer version, `VERSION` at that version's tag, which the release job makes once the image is pushed; sends nothing about the installation, installs nothing) and the state "Prepare for update" |
| `mpeg4.py` | Reads the picture headers of an MPEG-4 Part 2 stream: which entries hold a picture of their own, for the check "pictures" and the Thorough health check |
| `logexport.py` | The log export: the whole stored log, every finished file, files in work and the waiting line, written to disk and split into parts with a manifest |
| `recheck.py` | One-time pass at start-up: conversions an earlier version kept as damaged or failed on frame times for a fault of the program are queued again |
| `learn.py` | The outcomes table: statistics (also narrowed to one library folder and grouped by folder), learned starting point for the search, possible savings of a waiting file (`saving_model`, `expected_share`, `expected_saving`: earlier files of the same source codec and range, weighed by nearness in bits per pixel, picture size and frame rate and thirty times more in the same folder; gathered in cells so a queue of thousands is weighed in a fraction of a second) |
| `eta.py` | When the queue will be done (0.18.1): mean seconds of search, encode and verification by kind of file and band of pixels held, from the newest hundred finished files of each in the outcomes table, applied to the stored facts and size of every waiting file and summed per step; the time is the largest of the three sums (0.19.0; the first method used one rate per kind and "steps at once"). Worked out in the worker's estimate loop at most once a minute; `/api/status` hands out the stored figure as `finish` |
| `catalog.py` | The library as a whole for the Statistics page: the rings grouped from the stored catalog, the record and the queue; the library scan (hourly and on request); `state_of`, the one rule for a file's state in the Status ring and the file list with its guard for a missing media folder; one file's entry read again after a conversion |
| `scanner.py` | Finds video files for manual adds and watch folders; leaves out the backup and output folders (`kept_out`) |
| `locations.py` | Storage locations and their roles: which folders are locations, the role of each (library, storage, none yet), the roles that are set by themselves, and keeping `config.MEDIA_ROOTS` in step |
| `storage.py` | Everything that removes or moves a file on request or by age: listing storage with sizes, delete, the original of a job (download, delete), Restore original, the backup clean-up, the low space check |
| `folders.py` | The folders the app writes to: the check of a backup or output folder (exists or can be created, writable, not a media folder, on storage mounted into the container), a file's path below its media folder, a free name for a backup, creating folders with the library folder's mode and owner, and the folder picker's listing |
| `files.py` | The file list behind the Statistics rings: one row per file from the shared reading of the library, filters, sorting and pages, the choices for the filter menus, and everything known about one file |
| `telemetry.py` | System utilization history, CPU temperature from the host's sensors, job stage marks for the dashboard timeline |
| `testbench.py` | Header scan kept in the database, trait combinations, the representative test set |
| `testprofile.py` | Test profiles and import lists: parsing and checking the pasted text, resolving its media, the preview and the tests to queue; `keep`, the folder names of kept outputs and the check of the output folder |
| `appbackup.py` | The app's own backup: the daily, manual, before-restore and before-update backups, the list, clean-up by age, "Export data" by part, the check of a backup file, restore by part at once or at the next start |
| `about.py`, `redact.py` | About data; the plain settings file (its route stays, and its list of changes is what a restore of the settings part shows and applies); redaction of exports (the log is redacted file by file with a carried state) |
| `log.py` | Log files limited by size and age, usage figure, purge |
| `monitor.py` | Monitoring for an outside program (0.21.0): the key (made, checked, ended), the two reading addresses' answers, how often they answer, and `Strict`, the filter every text of those answers passes; since 0.22.0 the two permissions, the bodies of the two writing addresses and the day's count of requeued files |
| `serious.py` | The queue's pause at a serious error (0.22.0): what counts as one, the pause with its reason, and the note the Queue page shows; also records a pause asked for with the monitoring key |
| `filedates.py` | The date of a converted file (0.21.0): the original's plus one minute, stamped on the finished file before it is moved into place |
| `tools.py` | Running ffmpeg and the other tools, with progress, cancellation and the stall guard; the encode-into-score pipe; a job's `Work` handle (CPU pinning, pause) |

## Two ffmpeg builds

The image carries jellyfin-ffmpeg (encoding and probing; it bundles the GPU driver stacks) and a static
BtbN build (VMAF and audio checks; `VC_FFMPEG_VMAF`), because jellyfin-ffmpeg has no libvmaf. Both are
fixed by version and checksum in the Dockerfile and are the builds the checks run on (docs/testing.md). Neither has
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

Storage: deleting (`/api/storage/...`), a job's `DELETE .../original` and `POST .../restore`, choosing a
location's role and the factory reset need Admin. Downloading (`GET /api/storage/download`,
`GET /api/jobs/<job>/original`) needs Operator, because it hands out a whole media file. Browsing any
location is open to every role.

The side-by-side player's routes (`/api/compare/<job>/...`) need Operator whatever the method, because
they start video work; that rule is the first line of `auth.required_role`. They take a job id and never
a path.

### What the monitoring key may change (0.22.0)

Two addresses take POST and change one thing each (`monitor.WRITES`), decided in the same place as the
reading ones. Each has a permission in the key's own note (`monitor.PERMISSIONS`: `may_pause`,
`may_requeue`), off until an Admin switches it on (`PUT /api/settings/monitor-key/pause`, `.../requeue`)
and kept when the key is replaced. With the right key and the permission off the answer is 403 with a
code of its own; without the key it is the plain 401 as everywhere. A body must state its length, be
under 2 KB and have exactly the expected shape; the gate reads it and the route only looks at it
(`request.state.monitor_body`).

- `POST /api/monitor/pause` `{"reason"}`: `serious.pause(db, "monitor", "remote", reason)`, the same
  pause the page's button sets, with the reason kept as one plain line (`monitor.reason_text`). A second
  request changes nothing. There is no address that resumes.
- `POST /api/monitor/requeue` `{"jobs", "reason"}`: each number goes through `api.run_again(job,
  by_agent=True)`, the function behind the Retry button, so the same refusals hold (not finished, a
  conversion that took its original's place, source gone). The answer is `requeued`, `refused` (number
  and a fixed word) and `left_today`. `monitor.requeue_room` and `note_requeued` hold 100 files in 24
  hours; the times are in the key's note and pass to a replacing key.

The state (`GET /api/monitor`) carries `may_pause`, `may_requeue`, `requeue_left` and, while a pause
stands, `queue.paused_by` without the reason's text. The card's directions and the text for an agent
(`monitorSetup`, `agentText` in `web/app.js`) are built from the card's state and `limits`, so they
cannot drift from the code, and never hold the key.

### The pause at a serious error (0.22.0)

`serious.after(db, job_id, wait)` runs in the worker once a job has ended as failed and has left the
running lists (`Manager._run_job`). With the setting `pause_on_serious_error` on and the queue running
it looks, in this order, for: storage the file must be written to that is missing or not writable
(`storage_problem`: the backup folder and the file's own folder in replace mode, else the output
folder, and the temp folder), an encoder that no longer works (`encoder_problem`: a GPU encoder is
tested again up to three times, 15 seconds apart; a CPU-only setup tests nothing), and the last three
ended files all failed for one reason (`repeated`; files that were deleted or changed while they waited
and Test bench runs do not count, and the count starts anew when the queue is resumed). The first one
found pauses the queue (`serious.pause`) with a sentence for the Queue page (`/api/status` `pause`,
`pauseNotice`). Nothing ends the pause but a person.

### Read-only monitoring (0.21.0)

Two addresses, `GET /api/monitor` and `GET /api/monitor/logs`, are the one exception to "every route
needs a session": they answer to a key in the header `X-Monitor-Key` (`monitor.PATHS`, decided in
`api._monitoring` alone, before the session gate). Off until an Admin makes a key under Settings >
Users (`/api/settings/monitor-key`, Admin by prefix). The key is 43 random characters behind `vcm_`,
shown once, stored as a SHA-256 hash in the meta note "monitor" with the time it ends (90 days), and
compared in constant time. A request without the right key, with the monitoring off, with another
method or with a session only gets exactly the 401 that any route gives without a session, so nothing
tells the two addresses from ones that do not exist; a wrong key is not counted against the limits.
`monitor.Limits` lets the state through every 5 seconds and the logs once a minute, one at a time
(429 with Retry-After otherwise). Unknown query parameters are refused (400): there is no parameter
that could widen an answer.

What goes out: `monitor.summary` (figures only: the queue, the files in work by step, what finished,
failed and was kept since a time, open issues by kind, the system's load, the version) and
`monitor.logs` (a zip written to disk: the log of the period, settings, issues, the jobs in work and
waiting, a manifest). Every text passes `monitor.Strict`, which is the redacted export's coding
(`redact.Redactor`) plus three things: a line that names an account is left out (`monitor.ACCOUNT`),
account names and visitors' addresses that still occur are replaced (`redact.Accounts`), and a line in
which something still looks like a path that is not a coded one is withheld and counted in the manifest.
A known limit: a bare file name without a folder in a line that names no job cannot be told from a word.

The key's record is written with `Database.set_meta(..., wiped=True)` and deleted from every app backup
(`appbackup.make`, with `secure_delete`), and a restore of the whole database turns the monitoring off
(`appbackup.note_restored`): a backup file must never carry a way in.

The page itself (`/`) is served by `api._page()` with the version added to the script and style
addresses and marked to be rechecked every time, so a new version never runs with old page files.

## Side-by-side player

`compare.pair(job, settings)` decides from the job's record alone which two files can be played:

| Job | Result |
|---|---|
| Conversion into the output folder, both files unchanged | Ready: `detail.original.path` (the source) against `output_path` |
| Conversion that replaced the original, backup folder set | Ready: the backup copy recorded in `detail.original.path` against `output_path` |
| Conversion whose original cannot be played (not kept, deleted, gone, changed) while the converted file can | Ready with `single`: the converted file by itself, button "View video" (0.16.0) |
| Kept original (status "skipped"), the file still the one the job read | Ready with `single` and `kept`: the original by itself, button "View video" (0.17.0). Gone, changed or outside the library: no button |
| Original restored, or neither file left | Greyed out with the reason |
| Replaced by a version before 0.10.0 (no `detail.original`) | Greyed out: where a backup went was not recorded |
| Full test that kept its output (import list) | Ready: the source against `output_path` |
| Test on samples only; full test that deleted its output | Greyed out, each with its reason |
| The converted file gone, changed in size, or outside the library, output and backup folders | Greyed out, naming which file (an original in that state gives `single` for a conversion) |
| Skipped, failed, cancelled, unfinished, health check, done without an output | No button |

`_place` writes `detail.original` (`{"replaced": bool, "path": str}`, path `""` when the original was not
kept). `GET /api/jobs/<id>` adds `compare: {state, reason}` for the details window, without paths, and
`single` with `why` when the converted file plays by itself.

Routes: `POST open` (reads both files once, returns length, frame rate, sizes, sound, the moments and a
session token; takes the player from any other page), `GET start` (the picture at or before a time,
half the gap before it, its neighbours, and whether the two files space their pictures differently
there), `GET stream`, `GET still`. A request with another page's token is refused with the code
`taken_over`. The stream's process is stopped by the response's generator when the connection ends, by
a watchdog after `compare.IDLE` seconds unread, and by `Player.close()` at shutdown.

How the two files are paired is in the head of `vc/compare.py`; each rule there was a wrong frame before
it was found, and `tests/test_player_pairing.py` holds them with files whose pictures carry their own
frame number. Do not replace `overlay` with `vstack`, the cut between two pictures with a cut on a
picture, or the absolute end of `-read_intervals` with a relative one.

In the page, the player is built once (`viewCompare`), kept in `cmp`, and left out of the two-second
redraw (`render` returns early while it is on screen). The `<video>` is attached to `<body>`, outside the
page's own area, and never shown: each new picture is drawn on a canvas from `requestVideoFrameCallback`,
whose `mediaTime` plus the stream's start time is the position. Pausing fetches the two stills and then
drops the video's source, which ends the server's process. Leaving the address calls `closeCompare`.

## Data model notes

- `jobs`: queue and history for conversions, tests and health checks (`kind`). `detail` is a JSON record
  of everything measured; the job dialog and the exports show it.
  A path can be queued once at a time; tests of a profile are the exception, one per named run
  (`db.add_job(..., run=...)`), never beside a conversion of the same file. A profile's tests carry
  `test_profile`, `test_goal` and `test_run` in their options.
- `ledger`: one row per analyzed file (path, size, modification time, outcome) so scans skip it next time.
  In output-folder mode a converted source is recorded as "converted" with the reason `output at <path>`
  although it is still in place; `db.ledger_copies` counts these and `ledger_forget_copies` clears them
  (Settings > System) so the files can be converted again in replace mode. A job that failed because of
  the setup (backup or output folder) writes no row.
- Temporary outputs are named `.<name>.mkv.<job id>.vcpart` beside their destination; leftovers are
  removed at start (`pipeline.purge_leftovers`).
- Backups and outputs are placed by the file's path below its media folder (`folders.below_media`),
  with the media folder's name first when there are several.
- `outcomes`: one compact row per finished file, with the file's path since 0.11.0 (empty on older rows, which count under the folder they were queued from); the Statistics page's figures and `learn.py` read only this.
- The catalog (`db.catalog`, filled by `testbench.scan`): one row per video file with the traits read from its header. The Test bench picks its sets from it and the Statistics rings are grouped from it (`catalog.library`). `catalog.scan_all` lists every media folder; the Test bench's own scan lists the folders chosen there. The time of the last library scan is the meta value `library_scanned_at`.
- `catalog`: what a Test bench scan read from each file's header, reused while size and time are unchanged.
- `issues`: one row per file and kind (`UNIQUE(path, kind)`), with the message, figures, job and version.
  Recording the same kind again refreshes and reopens it. A job that ends "done" closes the entries
  earlier jobs left for its path. Kinds in `issues.HANDLED` are held back while the job runs and are
  recorded only if it does not end "done"; kinds in `issues.JOB_ONLY` are never recorded. `severity`
  (0.18.0) is "error" when the entry's job failed and "warning" when it went on and finished; a job
  that fails turns its own warnings into errors. Rows of earlier versions are given a side at start.
- `MediaInfo.relabelled` (0.20.0): the matrix used in place of a header that calls ordinary
  video RGB. `encoders.relabel(info)` is the filter every decoding chain starts with for such a file;
  `detail.rgb_label` tells the details page; `detail.source.pix_fmt` records the stored format of every
  source from then on.
- `jobs.front` (0.20.0): the time of a press on Retry. It stands in `db.QUEUE_ORDER` after
  `start_now` and ahead of `place`, so a retried file runs next in either queue order and several run in
  the order pressed. Written by `Database.retry_job`; a move to the top sets it ahead of the waiting
  retried files, a move to the bottom and the app's own re-check clear it.
- `jobs.place` and `jobs.start_now` (0.14.0): a move to the top or bottom of the queue, and a press on
  Start while the queue is paused. `db.QUEUE_ORDER` is the one order the list and the worker read;
  `db.claim_next(order, started_only)` takes only started files while the queue is paused. Both marks
  are cleared when a file is queued again.
- Meta rows `update_check_result` (what the last update check read) and `update_preparing` (who turned
  "Prepare for update" on and when). The state ends at the next start of the app.
- A converted file's `detail.result` records the `target` and `floor` it was held to (0.14.0), and
  `{"video": "copied"}` without scores when the video was copied (`detail.video_copy` says why, or why a
  copy was thrown away).
- `detail.pictures` (0.14.0): the source's stored video packets against the output's pictures when they
  differ, with `missing`, `leading`, `first_at` and `last_at`. `detail.samples_short`: a list of the
  samples that gave fewer pictures than their packets, each with its place in the file.
  `detail.video_memory` (0.18.0): how often a sample trial found the video memory full (`times`) and
  how long the job waited for other work on the card (`waited_seconds`).
- `settings`: key and JSON value; keys starting with `_` are internal state.
- One connection serves every thread (web routes, the queue manager, each job). `Database._exec` runs
  a statement and reads all of its rows under one lock and returns them as a `_Result`; a cursor read
  after the lock is released can be reset by another thread that runs the same SQL.

## Storage locations and removing files

A location is a media folder of `VC_MEDIA_ROOTS` or a mount point with real storage. `locations.listing`
gives each its role: the given media folders are library and the mount holding the output or backup
folder is storage, both fixed; any other location has the role an Admin chose (stored under the internal
value `locations`) or none. `locations.apply` writes the library folders into `config.MEDIA_ROOTS` in
place, which the scanner, the catalog, the file list and `api.checked` all read. Each fixed role carries
its reason in words for the page ("why"), and a library chosen in the app carries what holds it while it
cannot be switched to storage ("held": a watch folder or queued files in it).

`GET /api/browse` serves every location: folders and video files in a library, every file with folder
totals elsewhere (`storage.listing`, folder totals kept for 20 seconds and added up within 2 seconds per
request). The page offers Convert in a library, Delete and Download in storage, nothing but browsing
where no role is chosen; the server enforces the same in `api.checked`, `storage._target` and the
download route.

The table `backups` holds every original the app moved to the backup folder (path, where it was, the
converted file, size, time, when, job). `Pipeline._place` writes it; versions before 0.13.0 are caught up
once from the job records (`Database.backfill_backups`). It is what the clean-up reads, and what marks a
job's original as deleted when its file is removed in the storage browser.

Restore original (`storage.restore`) runs in a thread of its own and reports through
`storage.original()`, which the details window polls: a large file between two datasets takes minutes.
The order of its steps is the safety property: copy, check, place, remove the converted file, remove
the backup.

The queue manager asks `storage.low_space` before it claims a file and keeps the answer in
`Manager.low_space` for the status the page reads. It runs `storage.clean_up` once an hour when
`backup_days` is above 0.

## App backup

`vc/appbackup.py`. A backup is one zip in the backup folder (`app_backup_dir`, default `backups` in the
data folder), named `mediaconverter-backup-<date>-<time>-<kind>.zip` in the server's local time:

| Entry | Holds |
|---|---|
| `manifest.json` | App name, format, app version, the database's data version, when it was made, kind, the parts it holds, whether it is full, row counts per part, the database's size and SHA-256 |
| `data.db` | A consistent copy of the database made with SQLite's online backup. In an export it holds only the tables of the chosen parts and is compacted. Sessions and sign-in failures are emptied |
| `logs/…`, `redaction.key` | Full backups only |

Kinds: `daily` (the worker asks `appbackup.due` on its tick; a missed day is made up for), `manual`,
`restore` (before every restore), `update` (at the first start of another version, before the database
is changed). `Runner` starts one child process at a time and keeps the result for the page (`state`).

Parts (`appbackup.PARTS`, each a set of tables in `TABLES` and stored notes in `NOTES`): settings and
watch folders; accounts; statistics and learned data; record of checked files; history, queue and
issues; logs. The first four are replaced at once inside one transaction. History, and "everything",
are noted in `restore/` in the data folder and applied by `apply_pending` at the next start, since job
numbers are referred to from other tables and from files in work. Logs come back only with everything.

Routes: `GET /api/backup` (state, list, settings, what waits), `POST now`, `GET file/<name>`,
`GET parts`, `POST export` and `GET export/<token>`, `POST upload`, `POST inspect`, `POST restore`,
`DELETE pending`. All Admin. The page is Settings > App backup (`backupPage` in `web/app.js`).

## File dates (0.21.0)

`Pipeline._place` stamps the finished file (`filedates.stamp`) with the source's modification time plus
`filedates.OFFSET` (60 seconds), never a time in the future, before it is moved into place, so the record
of analyzed files (path, size, modification time) is written with the date the file keeps. That covers
conversions in both output modes, the video copy and a health repair; `detail.file_date` records it.
The minute is the owner's idea: the file keeps its place in a library sorted by date, and a media server
still sees that it changed.

Files converted before 0.21.0 carry the date of their conversion. Version 0.21.0 alone held a repair for
them (a panel under Settings > Quality and files, one file first and then the rest), which took the
original's date from the job's record. It ran on the owner's server and was removed in the next version
at the owner's word; the tag `v0.21.0` holds its code and its tests.

## Colour measurement (0.21.0)

VMAF reads brightness only: an encode with wrong colours scores like a right one. With `colour={}`
`quality.vmaf_frames` adds `feature=name=psnr` to libvmaf, which writes the PSNR of each plane per scored
frame into the same log; the VMAF values are identical with and without it. `quality.colour_figures`
gives the mean of the two colour planes, their lowest 1% of pictures and the brightness plane, in dB.
The whole-file check stores them as `detail.colour` and the details window shows them as "recorded
only". Nothing reads them to decide anything: a limit comes from real results first (docs/tuning.md).

## Full-range 8-bit video (0.21.0)

ffmpeg brings 8-bit full-range 4:2:0 pictures ("yuvj420p", or range "pc") to 10 bits by slightly
different factors on different paths, so the pictures the encoder got and the reference of the score
differed by a hair, in opposite directions for samples and for the whole file. `encoders.full_range_8bit`
names such a source. For it every encode chain is `encoders.ten_bit` (to plain yuv420p, labelled limited,
to the 10-bit layout, labelled full again; no value is changed and `-color_range pc` stays) and every
reference starts with `encoders.as_limited`, with the distorted side labelled the same way. GPU decoding
stays on; frames are not kept on the GPU and not picked there for such a file. `detail.full_range`
records it. `recheck.full_range` is a one-time pass after the update: it reads the header of every file
that was kept after an analysis, and queues the 8-bit full-range ones again at the front. It never
queues a file this app converted, one that changed or is gone, or one with a later job.

## Web UI (`web/`)

`app.js` renders every page from state with a small `h()` element helper and polls the API every two
seconds. Controls a role may not use are left out of the page; the server enforces the same rules. The
Settings page does not redraw while one of its inputs has focus. It is built from three tables:
`SETTING_FIELDS` (every setting once: label, input, full help), `SHORT` (the one-line description) and
`SETTINGS_PAGES` (which page and group shows which keys); `SHOWN_WHEN` hides fields that do not apply.
The page is part of the address (`#settings/<page>`).

The Queue page (0.21.0) keeps its height. `placesOf` gives every file in work its place by step, Verify,
Encode and Analyze from top to bottom; a place without a file is a dashed box, and the three share the
height of the System panel beside them (`.worklist>.program{flex:1 1 0}`). Below them one grid row
(`.trio`) holds `lineList("verify")`, `lineList("encode")` and `recentPanel()`, each five lines of 37
pixels whether full or empty. The history chart is always drawn and the Memory bar has no fold: its
breakdown is the box over the bar (pointer, keyboard focus, tap). Several files at one place (more than
one analyzed at once, by setting) each get a card and the page grows. On a phone (`phone`, 640 pixels)
History is drawn by `jobCards` instead of the table.

A window opened with `openDialog({title, mono, actions, note}, ...)` has a header that stays in view
(`.dhead`); the job details, the Library's analysis window and the folder picker use it, and the file
panel has the same header. The Rundown and the History ask for one page (`loadJobs`, `pager`); the page
size is kept in the browser (`vc-page-size`). The file list (`#files?status=...&file=<key>`) keeps every
filter in the address and is not redrawn by the two-second refresh; `route()` reloads only what the
address changed. `devMode()` decides whether the Test bench tab and the Library's import buttons show.

Since 0.14.0 the tabs are Queue, History, Issues, Statistics, Library, Test bench (Development mode) and
Settings. `VIEWS` names the pages; `MOVED` sends the address of a page that moved to its new place
(`#watch` to `#library/watched`, `#about` to `#settings/about`), and `SETTINGS_ALIAS` does the same for
the settings pages that were merged. The Library has three views (`libraryViews`): Folders, All files
(the file list) and Watched. Its buttons act on the ticked rows, or on the open folder when nothing is
ticked (`libTarget`). `/api/browse` gives each file's status, codec and resolution by direct lookups
(`db.folder_states`), not from the Statistics snapshot, so a folder is current the moment it opens.

The Queue page draws a file in work with `programPanel` (two lines) and the waiting files with
`rundownTable` from `GET /api/jobs?view=waiting`, whose answer names the first and last file of the whole
line so the move buttons can be greyed out on any page. `updateNotices` draws the update notice and the
state of "Prepare for update" from `/api/status`. A menu is built with `menuButton`; while one is open
inside `main`, `render()` leaves the page alone. The details window (`showJob`) shows the result or the
reason first and builds every other part with `fold(title, summary, nodes, open)`.

Since 0.15.0 there is one layout; `/classic` only redirects to the page. On the Queue page a card's
second line (`.line2`) carries the captions (position, time left) and the status under the bar; the
cards come in the order of `api.by_step`; `recentPanel` lists the five files that finished last
(`GET /api/jobs?view=history&limit=5`, fetched with the page's refresh). The System panel (`sidePanel`)
pairs its gauges with `pair()`; the memory lines and the chart fold, each state kept in the browser
(`vc-memory`, `vc-chart`), and nothing is fetched for a closed chart. History's second filter
(`#histSub`) and "Clear these" send the same `name`, `status` and `sub` to `GET /api/jobs` and
`POST /api/jobs/clear`. The Statistics page draws the Status ring and the ring of space saved by watch
folder (`by_watch` in the statistics answer) with `ringCard`. The log export is prepared by
`prepareExport` and its parts are listed by `exportParts`.

Since 0.15.1: `refresh()` runs one `refreshOnce()` at a time, which sends the page's requests together;
the timer starts none while one runs, and `route()` starts its own at once. `render()` waits while a
pointer is down inside the page. `drawnAhead` draws a pause or resume before the server answers and
drops a status that was asked for before the press. The Queue page is the row of cards and System
panel, then `recentPanel()` across the page, then the Rundown; both panels fold through
`queueFoldHead` with their state in `state.queueOpen` (kept in the browser as `vc-queue-recent` and
`vc-queue-rundown` on a wide screen, closed at every load when the page was opened at phone width).
The update notice's folds are built by `keptFold`. The chart's stage names are placed by `stageLabels`.
The Statistics figures are loaded by `loadStats` beside the refresh; `loadingPanel` and the file list's
heading show a slow or failed load. The reasons panel draws one bar for each entry of `reasons` in the
statistics answer, which the server counts with `files.reasons`.

Inside the web process, `pipeline.packet_listing` and `pipeline.source_listing` read the per-packet
listings of a file (one line for each video packet) in time proportional to their length; see the rule
in AGENTS.md on work in the web process. `api.note_slow` logs answers that took over two seconds.
