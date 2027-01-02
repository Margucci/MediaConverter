# Working on MediaConverter

This file is for whoever continues development, human or AI coding agent, with any tool. It says what
the project is, how to work on it, and where the rest of the knowledge is kept. Nothing here depends on
a particular assistant or vendor. Keep it current: update it in the same change that makes it out of date.

## What this is

A Docker image that converts a video library to HEVC (AV1 optional) with GPU acceleration, choosing the
encoder settings per file by measurement against a VMAF target and verifying every output before it
replaces anything. Web UI on port 7645. The owner runs it on a TrueNAS server with an NVIDIA GPU and
positions it as a Tdarr alternative fitted to their own needs.

| Read this | For |
|---|---|
| [docs/requirements.md](docs/requirements.md) | What the owner asked for and the decisions already made, with reasons |
| [docs/architecture.md](docs/architecture.md) | Modules, data, how a file is processed, the two ffmpeg builds |
| [docs/tuning.md](docs/tuning.md) | Every tuned number, the data behind it, and results from real hardware |
| [docs/testing.md](docs/testing.md) | How to test, what the tests cover, and what has never been tested |
| [docs/backlog.md](docs/backlog.md) | Work that is queued, on hold, or decided against |
| [docs/test-profiles.md](docs/test-profiles.md) | The format of a test profile and of an import list (a profile with `keep`): how a run is described and pasted into the Test bench or the Library |
| [docs/data/](docs/data/README.md) | Anonymized Test bench results the tuning rests on |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each version |

## Rules of the project

1. **The repository and the image are public.** Security findings that are not fixed yet go to the owner
   directly, never into the repository. Nothing private goes into code, tests, commits, pull
   requests, issue text or CI logs: no personal names, employer, e-mail addresses, host names, server
   paths, compose files with real paths, and no media titles, file names or track titles. Test data is
   committed only after it has been through the app's redacted export (see docs/data/README.md).
2. **Build only when the owner says so.** Requests are collected in docs/backlog.md and built together in
   as few releases as possible. A push to `develop` or `main` builds and publishes an image, so work in
   progress lives on another branch until a build is approved.
3. **Tune from measurements.** A threshold, margin or default is changed because data from the owner's
   real files says so, and the change names that data (docs/tuning.md). Learned quality settings must not change
   quality margins on its own until the owner's data confirms the pattern.
4. **Never weaken a test to make it pass.** No skipped, disabled or loosened test without the owner's word.
5. **Say what was and was not tested.** Most GPU paths cannot be run in CI. Each release states plainly
   what was only tested on CPU encoders or synthetic files (docs/testing.md keeps the list).
6. **Quality comes first.** An original is replaced only by an output that passed every check and is
   smaller. When in doubt the original is kept and the reason recorded.

## Layout

```
vc/            the application (Python 3.12, FastAPI, SQLite); see docs/architecture.md
web/           the UI: plain HTML, CSS and JavaScript, no build step
tests/         pytest; each test's docstring or name says what it tests
docs/          this handoff: requirements, architecture, tuning, testing, backlog, data
Dockerfile, docker-compose.yml, .github/workflows/build.yml
VERSION, CHANGELOG.md
```

## Run and test

```
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
pytest -q                                   # needs an ffmpeg with libx265 and libvmaf first on PATH
VC_DATA_DIR=./data VC_MEDIA_ROOTS=/path/to/videos uvicorn vc.api:app --port 7645
```

A new installation creates the account `username` / `password` and demands a user name and a password of
the owner's choosing at first sign-in. Details, the fast subsets and the hardware-only gaps are in
docs/testing.md.

Python packages are pinned with checksums. Edit `requirements.in` or `requirements-dev.in`, then
regenerate on Python 3.12 with `pip-compile --generate-hashes --strip-extras --allow-unsafe
--output-file=requirements.txt requirements.in` (and the same for the dev file). Dependabot proposes
updates weekly as pull requests; `tests/test_dependencies.py` checks the files stay exact.

## Branches and releases

- `main` is released code; the image tag `latest` is built from it. `develop` builds the tag `develop`.
- Work is merged into `main` by pull request from `develop` after CI passes.
- CI (`.github/workflows/build.yml`) runs the tests and builds the image on pushes to `main` and
  `develop`, on version tags and on pull requests. Other branches build nothing. A pull request builds
  the image without publishing it. After the image of `main` is pushed, the job tags the commit with the
  version (`v0.22.0`); the app's update notice announces a version only once that tag exists, so never
  make such a tag by hand before the image is out.

Release checklist:

1. Bump `VERSION` (semantic versioning; the project is 0.x).
2. Add the version to `CHANGELOG.md` with a `### Highlights` section of 2 to 6 bullets (a test enforces
   it; Settings > About shows highlights for older versions and the full entry for the newest, and the
   update notice shows the highlights of every version newer than the one running).
3. Update `README.md` (feature list, status table, anything a user does differently).
4. Update this file and `docs/`: move shipped items out of the backlog, record new findings and new gaps.
5. Run the full test suite. Check changed pages in a browser.
6. Push to `develop`, open the pull request, wait for CI (it runs the whole suite on Python 3.12), merge.
7. After the image job on `main`: the tag `v<version>` exists (the last step of the job makes it).
   Without it no installation is told about the release.
8. Review the GitHub "About" description and topics against what the program now does.

## Conventions

- Plain, specific wording in the UI, logs and messages. A skipped or failed file always says why.
- Every path written to the log goes through `redact.quote()`, so redacted exports can find it.
- A setting that holds a folder has a name that ends in `_dir` and is added to `redact.user_roots`, the one
  list of the user's folders that every redacted export goes by (log export, Issues export, Test bench
  export). A redacted export once showed the app backup folder in its settings file because the list of
  folder settings did not have the newer setting; `Redactor.data` now codes by the name's ending as well,
  and `tests/test_a_redacted_export_codes_every_folder_named_in_settings.py` goes by `config.DEFAULTS`,
  so a free-text setting added later is tested without anyone listing it.
- Settings live in `vc/config.py` (`DEFAULTS`, with allowed values in `CHOICES` and `RANGES`). A new
  setting needs a default there, a field in `SETTING_FIELDS` and a place on one page of `SETTINGS_PAGES`
  (`web/app.js`; a short line in `SHORT`, and `SHOWN_WHEN` if it applies only sometimes), and a changelog
  line. A value an older version stored that no longer exists is mapped in `config.carried_over`.
- Every `/api` route needs a signed-in session. Which role may call what is decided in one place,
  `vc/auth.py` (`required_role`, `allowed`). A new route that changes something must be covered there,
  and `tests/test_auth.py` walks every route to check it.
- A queue request may override only the settings in `config.JOB_OPTIONS`, through `config.job_options()`,
  which also checks each value. Do not merge request data into settings any other way.
- The sign-in gate reads `request.scope["path"]`, the path the router matches. Access decisions do not
  use `request.url`.
- User-supplied library paths are checked with `api.checked()` (inside the media folders, resolved through
  links) before anything touches them. Commands are run as argument lists, never through a shell.
- Never drop single frames with a `select` filter when measuring VMAF: the motion part of the score
  needs each scored frame's true neighbour. Wider spacing keeps groups of three neighbouring frames and
  lets libvmaf score the middle one (`quality.group_select`, `n_subsample=3`); both inputs must get the
  same expression. `tests/test_grouped_spacing.py` holds the result against every-frame scores.
- Every process for video work is started through `tools.run`, `tools.run_ffmpeg`, `tools.spawn` or
  `tools.run_encode_into_score`, inside the job's `tools.working(work)`. That is what pins it to the CPU
  limit, lets Pause stop it and Cancel reach it. Never call `subprocess` directly for such work. A
  thread a job starts must wrap its function in `tools.carried()` so it belongs to the same job.
- Thread counts for scoring come from `tools.scoring_threads()`, never from `os.cpu_count()`: the
  machine's count ignores the limit in Settings and a container quota (`vc/cpu.py`).
- Anything that waits on a process with a timeout must leave paused time out (`Work.paused_seconds()`,
  `Work.wait_while_paused()`), or a paused file is treated as stalled.
- A GPU path (decode, picking frames, encode frames kept on the GPU) is used only where its self-test in
  `hardware.gpu_decode()` passed, and falls back per file to the path without it, with the reason in
  the job's details.
- A test profile may set only the settings in `testprofile.ALLOWED`. A new setting is added there only
  if it is safe for one test to carry it; app-wide settings go in `testprofile.APP_WIDE`.
- A test writes outside the temp folder in one case only: a full test from an import list
  (`options.test_keep`, set by `testprofile.queue` and by nothing a request can reach). Its output goes
  through `Pipeline._keep_output`, which never moves, replaces or deletes the source and refuses a place
  outside the output folder. Folder names made from pasted text go through `testprofile.folder_name`.
- Progress of a run whose output clock is not the file's own (scoring, spaced passes) is counted in
  frames: pass `frames=` to `tools.run_ffmpeg` / `quality.vmaf_frames`. Time over duration misleads there.
- Every full encode carries `-fps_mode passthrough -enc_time_base:v demux`. Without the second, ffmpeg
  rounds each picture's time to the labelled frame rate, which moves pictures in a variable frame rate
  file. The "frame times" check in `_verify` holds this; do not remove either. Keep the `:v`: without it
  the ffmpeg build in the image also gives the audio encoder the container's time base.
- The checks run on the image's two ffmpeg builds (docs/testing.md). A difference between ffmpeg builds
  is settled in the app when the app is at fault and in a test's generated source when only the source
  differs; an expectation is never loosened for it.
- A library scan forgets every catalog row it does not find. `catalog.scan_all` therefore leaves out a
  media folder that is missing or lists no video file while rows of it are known; keep that guard in any
  new caller of `testbench.scan`.
- The Statistics page opens no video file: its rings are grouped from the catalog, the record of
  analyzed files and the queue (`catalog.library`). Names and their order in a ring come from the whole
  library, so a chosen folder never moves a name to another colour.
- The short job record for lists (`api.summary`) must carry everything a list shows, `waiting` and
  `waiting_attempt` included: a job standing in line keeps the status of the step it finished last.
- The side-by-side player (`vc/compare.py`) starts ffmpeg only through `compare.Player`, under its own
  `tools.Work`, so the CPU limit applies and shutdown ends it. It never takes a slot in the job lines.
  Its routes take a job id and nothing else that names a file; the paths come from `compare.pair()`,
  which checks them on every request. A new route under `/api/compare/` is Operator by the first rule
  in `auth.required_role`. Its log lines begin "Job N:" so a redacted export replaces file names in
  tool output. The pairing rules in the head of the module are each held by a test; change one only
  with `tests/test_player_pairing.py` open.
- A full encode that decodes or converts frames on the CPU runs inside `tools.encoding(on_cpu=True)`
  (decided by `encoders.frames_on_gpu`), so scoring that starts beside it leaves it 8 CPUs.
- A result that means the program should change is recorded with `issues.record()` or, for a job that
  goes on, `Pipeline.warn()`. Every kind is named once in `vc/issues.py` (`KINDS`). A damaged file or a
  "nothing saved" result is not an issue.
- Quality levels are numbers that may carry a half (`26.5`). Show them with `encoders.fmt_q()`; give an
  encoder a fraction only when it is in `encoders.FRACTIONAL` and `hardware.half_steps()` says it acts on one.
- Every NVENC command gets its level and maximum bitrate from `encoders.rate_limit()`. Never run NVENC
  in CQ mode without a stated maximum: the driver then applies a low one of its own (docs/tuning.md).
- Long ffmpeg steps go through `tools.run_ffmpeg` or `tools.run_encode_into_score`, which carry the
  stall guard and cancellation. Do not start ffmpeg another way for work that can take minutes.
- A job takes its turn at the encoder and at verification through the manager's lines
  (`Pipeline._take_encode_place`, `_take_verify_place`, `_leave_verify`; `worker.Manager.enter_encode`
  and friends). Never encode or score a whole file outside them: one encode and one verification at a
  time is what the owner's hardware allows (docs/tuning.md, Queues).
- A warning the app has dealt with itself belongs in `issues.HANDLED` (listed only when the job does not
  finish); the result of the owner's own setting belongs in `issues.JOB_ONLY` (never listed).
- Time a new step of a job with `Pipeline._step(name)`, so it appears in `detail.timing.steps` with its
  load figures. The analysis of exported runs depends on those records.
- Nothing is ever left out of an output unless a setting the owner chose says so.
- **Nothing the app writes may take the place of a file that is not the job's own.** Before a job
  starts and again right before a file is moved into place, `Pipeline._check_places` checks the backup
  or output folder (`vc/folders.py`) and that the output's name is free; a conflict fails the job with
  the issue `name_conflict`. A backup's name comes from `folders.free_name`, never from a plain move
  onto an existing path. A new code path that moves, replaces or deletes a file goes through these.
- A fault of the setup (a folder that is missing or not on mounted storage) raises
  `Failed(..., remember=False)`: the file is not written to the record of analyzed files, so it is
  picked up again once the setup is right.
- Folders the app creates are made with `folders.make(path, like)`, which copies mode and owner from
  the matching library folder. Scans leave out the backup and output folders (`scanner.kept_out`): pass
  it to any new walk over the library.
- A change of settings that would start deleting originals (replace mode with an empty backup folder)
  needs `confirm_no_backup` on `PUT /api/settings` (`api.deletes_originals`). Keep any new way of
  writing those two settings behind the same check or a shown warning (the import's list of changes).
- The file list (`vc/files.py`) and the Statistics rings read one shared reading of the library
  (`catalog.shared`), so their counts agree; add a new count to that reading, not beside it. A file is
  named by `files.key_of(path)`, looked up in the reading: no route under `/api/library/file/` takes a
  path. Clear the reading with `catalog.forget_cache()` after a change a person just made, in the
  request that made it: the next request then reads the library itself and shows the change. A change
  made in the background (a finished file, the end of a scan) calls `catalog.renew_now(db)` in its own
  thread instead, never from a request. No request reads the library when a reading is there: an old
  one is handed out and one thread makes the next (`renewing` in the Statistics answer lets the page ask
  again). The rows of a reading are shared and carry no `facts`: never change one, and read facts from
  the database where they are needed. The library is read in pieces of `db.READ_ROWS`; a new statement
  over a whole table of the library's size belongs in pieces too, because every request waits for the
  connection's lock while one runs.
- **The monitoring addresses** are decided in `api._monitoring` alone, before the session gate: two
  that read (`monitor.PATHS`, GET) and two that each change one thing (`monitor.WRITES`, POST: pause the
  queue, put finished files back in line). Add no parameter that turns redaction off or widens an
  answer, and no other method. Every text the reading ones give out goes through `monitor.Strict`. A
  refusal without the key must stay byte for byte what any route answers without a session. The key's
  record is never in an app backup or an export (`set_meta(..., wiped=True)`, `appbackup.make`). Never
  log the key or a request's address with its query.
- **A monitoring address that changes something** needs the owner's word first, and then all of this:
  a permission of its own in the key's record (`monitor.PERMISSIONS`; off by default, switched by an
  Admin on the card, independent of the others), POST only, a body of stated length under
  `monitor.MAX_BODY` that is refused unless it has exactly the expected shape, a limit on how often it
  answers, a log line for every use, and no text of the sender's in any answer. It must do its work
  through the function the page's own button uses (`serious.pause`, `api.run_again`), so the key can
  never do what a signed-in person is refused, and it must not be able to undo itself or another (the
  pause cannot resume). It takes job numbers at most, never a path. Each has a test file of its own
  that walks every other route with the key; write that file with the address.
- **The app pauses the queue only for the errors named in `vc/serious.py`** (storage, encoder, three
  alike in a row), checked in `serious.after` once a job has failed and left the running lists. A single
  failed file never pauses. A pause is written by `serious.pause` alone (the reason in the note
  `queue_pause`), it never ends by itself, and `serious.follow` forgets the note once somebody resumes.
  The app's own pause and the monitoring key's are independent: neither switch may read the other.
- **Sound a file stores before its beginning is not copied** (`pipeline.stored_before_start`,
  `Pipeline._sound_before_start`): a command that copies audio from the source into a kept file carries
  `*self._prior`. Keep the option to files that hide more than `BEFORE_START`; on any other file it
  would take away the lead-in packet every AAC track stores. The check "start" (`pipeline.starts_late`)
  holds the result: it compares waits, never absolute times, takes a file's beginning from its earliest
  track (`MediaInfo.start`), and decodes the source's first picture before it fails anything
  (`first_shown`), because a recording's first packets may hold no picture.
- **A log line that names an account or a visitor's address** is written in a shape `redact.Accounts`
  knows (`redact.NAMED`, `WHO`, `BY`, `TYPED`, `FROM`), so the redacted log export can replace the name
  and the monitoring can drop the line. A static test walks every log call that is given an account
  name (`tests/test_the_monitoring_answers_hold_no_name_no_address_and_no_account.py`); a new shape is
  added to `redact.py` first.
- **File dates**: a finished file is stamped in `Pipeline._place` before it is moved (`filedates.stamp`).
  The record of processed files is written after it, with the date the file keeps. Anything that later
  changes the date of a file the app made must move that record and the library scan's row with it, or
  the app takes its own file for a changed one. (0.21.0 alone held a repair for earlier conversions;
  its code is at the tag `v0.21.0`.)
- **The colour figures** (`detail.colour`) are recorded and shown, and decide nothing. No verdict may
  read them until a limit has been set from real results and the owner agrees.
- **Full-range 8-bit video**: every encode chain goes through `encoders.ten_bit` and every reference of
  a score through `encoders.as_limited`; a new chain for a sample, an encode or a score uses them too,
  or samples and whole-file scores drift apart again. Such a file's frames are not kept on the GPU.
- **Retry is not offered for a finished conversion that replaced its original** (the page leaves the
  button out of History's rows, the server answers 409): the file at that place is the app's own
  output, and a Retry would clear the entry's scores and the original's date. Remove and both Clear
  buttons ask first (`confirmRemove`, `confirmClearHistory`, `confirmClearWaiting`); a new button that
  deletes records asks too and says that no video file is touched.
- **The Queue page keeps its height**: a file in work is drawn at its step's place (`placesOf`), the
  three lists below are five lines high whether full or empty, and the chart and the Memory bar cannot
  be folded away. A new part of that page gets a fixed height or goes below the Rundown. Check every
  page change at about 3,040, 1,691 and 390 pixels wide: the owner uses the first two.
- **The weekly ffmpeg check** (`.github/workflows/ffmpeg-check.yml`, `.github/scripts/ffmpeg_candidates.py`)
  may write an issue and nothing else: no commit, no push, no image, and no token near the programs it
  downloads. Moving to newer builds stays a person's change of the `Dockerfile` and `build.yml` together.
- Lists that can grow with the library are read page by page (`GET /api/jobs?paged=1`,
  `/api/library/files`). The page never fetches a whole list on its two-second refresh.
- `dev_mode` only hides development tools on the page (Test bench tab, Import list). It is not a
  permission: the routes behind them follow the roles as before.
- A player request that a newer one has overtaken ends with `compare.OVERTAKEN` (409), without a
  warning and without trying another way; only the newest request of a session may start processes.
- **Removing a file on request or by age happens in `vc/storage.py` and nowhere else.** A delete stays
  inside a location whose role is "storage" (`vc/locations.py`) and never touches a path that is a
  library folder, lies in one or holds one; the one exception is a job's own original in the backup
  folder (`delete_original`). A path is resolved through links up to its last part and that part is
  removed as what it is. The clean-up deletes only rows of the `backups` table that still match the
  file and whose converted file is in place. `restore` removes nothing before the original is whole in
  the library. Every removal is logged. Keep each of these when changing the module; each has a test.
- A test that asks the app to delete must point only at folders the test created (pytest's `tmp_path`,
  `tempfile.mkdtemp`). Never name a system path in such a request, not even to prove it is refused:
  the local runs are root.
- `config.MEDIA_ROOTS` is the one list of library folders. It is changed in place by `locations.apply`
  (start-up, a role change, a factory reset). Never rebind it, and read it at the time of use.
- A path in a location that is not library is checked with `api.located()`; `api.checked()` stays the
  check for anything that is converted, watched or analyzed.
- A setting whose change would start deleting files needs a confirmation flag on `PUT /api/settings`
  (`confirm_no_backup`, `confirm_cleanup`) and a line in the settings import's list of changes.
- The dismissal of the "Originals are deleted" warning is one stored note (`db.NO_BACKUP_ACK`). It is
  dropped in `Database.update_settings`, the one place settings are written, whenever the saved settings
  no longer delete originals (`config.deletes_originals`). Write settings no other way, or the warning
  would stay dismissed after deletion was turned off and on again.
- `render()` in `web/app.js` leaves a page alone while an input or a select on it holds the cursor. A
  handler of such a control that must change the page draws it itself and puts the cursor back
  (`redrawLibrary`, `redrawSettings`, `histRedraw`) or blurs the control first; calling `render()` from it does nothing.
- **No redraw wipes what is being typed or loses a click, and a setting saves when it is changed.** Every
  redraw of `main` goes through `keepTyped(draw)` (a field's unsaved text, its cursor and the focus are
  carried to the new field with the same id) and a handler's own redraw through `redrawKeeping(draw)`,
  which also waits for the release while a button is held down. A setting is saved by its own field when
  the field is left or Enter is pressed (`saveLimit`, the App backup fields, the settings pages); there
  is no Save button for a single value. A save that is refused shows the server's reason and puts the
  stored value back. Forms that belong together or cannot be undone keep their button and their
  confirmation (accounts, passwords, watch folders, import, restore, purge, factory reset). An input
  that takes text needs an `id`, or its text cannot be carried. `tests/test_a_redraw_never_wipes_what_is_typed.py`
  reads the page for these.
- `detail.prediction` is the search's first choice and is never rewritten by a retry: analyses compare it
  with the result. The setting of a later attempt that made the output is `detail.used`
  (`Pipeline._settings_used`); the page shows that one under "Chosen settings".
- The minimum saving is held twice: against the prediction before the encode, and against the encoded
  file's real size when the encode ends (`Pipeline._real_saving`), before the verification. Any new
  path that writes an output a conversion may keep (as the video copy does) calls it before verifying
  and before placing. It notes `detail.encoded`, which the pages show in place of the prediction and
  which `api.summary` must keep carrying. `detail.prediction` is still never rewritten.
- `locations.listing` writes each fixed role's reason for a person ("Can't be changed: ...", what locks
  it, what unlocks it). The page shows it as it is, and a refused change answers with the same text.
- A stream copy made only to list or to check packets must not let ffmpeg make up decode times for the
  video. Matroska stores none; for a file that opens with a keyframe stored ahead of pictures shown
  before it, ffmpeg's made-up times overtake a true one, and it then reports a timestamp fault or, in
  any muxer that keeps times, rewrites the picture's time. Number the packets instead
  (`pipeline.SOURCE_LISTING_ORDER`, `health.VIDEO_ORDER`: `setts=pts=PTS:dts=N-...`; `pts=PTS` must be
  named, or the filter sets the picture time from the decode time). Never trust a "non monotonically
  increasing dts" or "Non-monotonic DTS" line about a Matroska video stream as a fact about the file.
- ffmpeg writes some messages as two lines with one level. `health.classify` gives a line without a
  level the level of the line before it; the app's own lines added to an `ErrorLines` carry `[error]`
  so they never take a warning's level. A new message that is no damage goes into `health.MINOR`.
- `vc/recheck.py` is a one-time pass for results an earlier version got wrong (note `recheck_0_13_2` in
  the database). When a later version corrects another wrong verdict, add a pass with a note of its
  own; narrow it to verdicts that rest on the corrected fault alone, and never start work from it.
- All database access goes through `Database._exec`, which reads every row before it releases the
  connection's lock, or happens inside `with db._lock`. Never hand a live sqlite cursor to code that
  runs outside the lock: all threads share one connection and its statement cache.
- A setting that is removed goes into `config.RETIRED` (a stored or sent value is left out without an
  error and an import lists it) or, when it lives on as a choice for one job only, into
  `config.JOB_ONLY` with its default. A removed choice of a setting that stays is mapped in
  `config.carried_over`. A test profile that names a removed setting is refused with the reason.
- Ordinary video whose header calls its colours RGB (matrix "gbr" with a `yuv...` pixel format) is read with
  the matrix its size implies (`probe.mislabelled_rgb`, `MediaInfo.relabelled`), and `encoders.relabel`
  must stand first in every chain that decodes the source or a sample of it: the encode, the reference of
  a score, the joined samples, the animation look, the compare page. Never only change the encoder's
  `-colorspace`: the decoded pictures still carry the label, and from 720 lines up ffmpeg then converts
  them through another matrix (a stand-in's score fell by 12 points). Such a file is decoded on the CPU
  (`encoders.in_memory_only`, which also holds for an odd size). A video whose pictures really are RGB
  (`probe.stores_rgb`) is kept with its reason.
- A file somebody pressed Retry on runs next, whatever the queue order is (the owner's wish): `jobs.front`
  holds the time of the press and stands in `db.QUEUE_ORDER` ahead of `place` and the chosen order, after
  `start_now`. Several retried files run in the order of the presses. `Database.retry_job` is the only
  writer of a Retry; the first pass of `recheck` puts a job back in line without `front`, the full-range
  pass with it. Move to top puts a file ahead of waiting retried files too, Move to bottom gives the
  place up. How a job came back is kept apart in `jobs.again` ("retry" for a press, "app" for a pass of
  the app's own, "agent" for the monitoring key; `Database.retry_job(by_app=, by_agent=)`), which the queue's lines show as a tag before the name
  (`againTag`) while the job waits and runs: never read `front` for that, since Move to top writes it too.
- The order of the waiting files is one SQL string, `db.QUEUE_ORDER`, read by the list (`db.jobs`) and
  by the worker (`db.claim_next`). Change the order there and nowhere else, or the Rundown stops
  showing what runs next. `place` holds a move to the top or bottom, `start_now` a press on Start.
- Nothing in the app installs anything or changes its own files. `vc/update.py` reads two public files
  (and, for a newer version, the version file at that version's tag, to learn whether its image is
  published) and stores what it read; it is the only code that makes an outbound request, every request
  goes through `update.read`, it sends nothing about the installation, and `update_check` turns it off. Keep it that way: a new outbound request needs the
  owner's word, a setting, and a line in the README's "Outbound requests".
- "Prepare for update" is a state of its own beside the queue's pause (`update.preparing`). While it is
  on, the worker claims no file and the Start route answers 409. Any new way to start work must check it.
- Page code: a menu is built with `menuButton(label, items)`; `render()` leaves `main` alone while an
  input or select there holds the cursor or one of its menus is open, so a handler of such a control
  redraws its own part. A callback that measures the page later (`requestAnimationFrame`) must return
  when its element is no longer on the page (`isConnected`), or two redraws in one frame chase each other.
- Every command that writes a kept file states each audio and subtitle track's marks outright with
  `probe.disposition_args(info)` (full encode, audio-only conversion, audio restore, health repair). Left
  to itself the ffmpeg program marks the first track of a kind "default" when none is; one stated value
  switches that guess off for the whole output. `_check_tracks` compares the marks afterwards.
- A tool that fails on a source may fail because the source is gone. Before a fallback, a retry or a
  failure is recorded, ask `Pipeline._still_there()`; a gone source ends the job as `Gone` ("Source file
  no longer exists": no Issues entry, no ledger entry). When the file's library folder itself is missing
  (`locations.missing_root`), the job goes back in line and the worker holds the queue (`Manager.missing`):
  an unmounted dataset must never mark files as gone. Once the app is moving the original itself
  (`Pipeline._placing`), a missing source is a real error again.
- A library file has one state, worked out by `catalog.state_of` from one reading of the library
  (`catalog.shared`: catalog rows, record, queue, latest health verdicts). The Status ring and the file
  list both call it; never count a state from another table, or a count and its list drift apart (a
  deleted file was counted and not listed that way up to 0.14.0).
- A finished job's reason and warnings are stored on its row when it finishes (`db._labels`,
  `learn.reason`, columns `reason` and `warned`), and History's second filter reads those columns. A new
  kept or failed message needs a line in `learn.CATEGORIES`; rows written by older versions are labelled
  at start (`db._label_finished`).
- The log export (`vc/logexport.py`) is written to disk under the temp folder, entry by entry, and split
  into parts. Keep it that way: never collect every job or the whole log in memory, and read finished
  jobs through `db.finished_ids` and `db.jobs_by_id`. Everything under `/api/export/logs`, reading and
  writing, is Admin (`auth.ADMIN_PREFIXES`). A change of the layout inside the zip is an upgrade note:
  the analysis of exported runs reads it.
- `vc/mpeg4.py` counts the coded pictures of an MPEG-4 Part 2 stream from its picture headers. It answers
  None for anything it cannot read for certain, and the callers then keep the plain packet count. Never
  turn an unreadable header into "no picture": that would excuse real damage.
- In a test, a second user must set their own password (`POST /api/auth/password`) before a role is
  tested: until then every route answers 403, and a test of "this role is refused" passes for the wrong
  reason. Pair each refusal with a request the role is allowed.
- The files in work are listed last step first by `api.by_step`; the page draws them in that order and
  numbers the cards by their place.
- **Nothing that runs in the web process may work through a file's packets or frames slowly.** Job
  threads share the interpreter with the pages. While one of them runs Python code without a pause, a
  request that reads many rows gets the interpreter back only every few milliseconds, once per row, and
  it holds the database lock while it reads (`Database._exec`): one slow loop froze every page for
  minutes in 0.15.0. Per-packet and per-frame data is read in time proportional to its length
  (`pipeline.packet_listing`, `pipeline.source_listing`): grow a list in place, never build it anew
  from itself (`x = [*x, item]`; a test searches the program for that pattern). Work that is heavier
  belongs in a child process.
- An answer that took over `api.SLOW_SECONDS` is logged by `api.note_slow`, named by the route as it is
  written in `vc/api.py`, never by the address as sent. Keep it that way: an address can hold a name.
  A route that is expected to take long goes into `api.SLOW_EXPECTED`.
- Page code, refresh: `refresh()` runs one `refreshOnce()` at a time; `refreshOnce` sends everything
  the open page needs together and awaits once. Add a new request to that list, never as an `await` of
  its own before it. Data that can take long (the Statistics figures, `loadStats`) is fetched beside
  the refresh, with its own "one at a time" flag, so it cannot hold up the header. `route()` calls
  `refresh(true)`, which does not wait for the run of the page before it.
- Page code, redraws: `render()` leaves `main` alone while a pointer is down inside it (`pressed()`)
  and draws on release; a redraw between down and up loses the click. A fold on a page that the
  refresh redraws (Queue, History, Test bench) keeps its open state in `state` (`keptFold`,
  `state.queueOpen`); a plain `<details>` there closes by itself. Marked text outlasts a redraw:
  `keepTyped` notes the selection and sets it again (`selectionNoted`, `selectAgain`), and a part of
  a page that is replaced in place does it through `keepSelection(draw)`. Give text that people copy
  an element with an `id`, so its place holds when content appears above it. A page that the refresh
  does not draw by itself (Issues, Statistics, Settings, Library) is drawn by `refreshOnce` when its
  data was set aside to be read anew (`state.issues = null`), or by the handler that changed it.
- Page code, copying: a button that copies calls `copyText(text, done)`, which has a second way for
  an app opened by a plain http address, where the browser's clipboard is closed to the page.
- Page code, loading: data that is not there yet is shown with `loadingPanel` or, in the file list,
  by `drawFilesHead`: "Loading…", after `SLOW_LOAD` "Still loading", and a failed request with its
  reason and "Try again". Never leave a page on "Loading…" after a request failed.
- The panel "Why files were kept or failed" is counted by `files.reasons` from the shared reading of
  the library, through the same filters as the list a bar opens. `learn.statistics` still returns
  `reasons` counted from finished jobs; the statistics route replaces it. Do not show the job count
  beside a list of files again.
- A sample is where the source has pictures. `quality.extract_samples` moves a sample whose span stores
  none (`nearest_pictures`) and names it in the list's `moved`; the pipeline keeps that in
  `detail.samples_moved`. A count of 0 on a `Sample` means "not counted", never "no picture": such a
  sample is counted by decoding (`recount_samples`) before anything is concluded from it.
- No request waits for the GPU self-tests. They run from `hardware.start_checks()`; a page reads
  `hardware.checks_known()` and shows "GPU checks running" while `checking` is true. Job threads may call
  `hardware.gpu_decode()`, which waits for a run under way.
- The Dockerfile and the workflow name the same two ffmpeg builds, each with a checksum. Change them in
  one commit; `tests/test_image_installs_the_ffmpeg_builds_the_checks_use.py` holds them together.
- **The app's own backup is `vc/appbackup.py` and nothing else writes, lists or restores one.** A backup
  is a zip with a manifest, a consistent copy of the database (SQLite's online backup, read through a
  second, read-only connection) and, when full, the logs and the redaction key. It is made in a child
  process (`appbackup._child`, started by `Runner`): the web process never copies the database in a
  Python loop. This is the app's own maintenance, not video work, so it does not go through `vc.tools`.
  One backup runs at a time. Files are written as `.part`, read back, renamed and kept owner-readable
  (they hold password hashes and every path).
- Backup routes (`/api/backup…`) are Admin for every method (`vc/auth.py`) and take a name from the
  app's own list or a token it issued, never a path (`appbackup.named`, `NAME`, `TOKEN`). Clean-up
  deletes only files that match the app's name pattern, never the newest one.
- A backup file is untrusted input, also one from the list: `prepare` checks the zip's entries, the
  manifest, the sizes and the checksum, opens the database read-only and refuses one that holds a
  trigger or a view (`_plain_tables_only`) or is newer than this version. A restore copies named columns
  of known tables (`TABLES`, `KNOWN_TABLES`) with SQL out of that checked copy; it never takes the
  file's own table definitions or runs anything from it. A new table belongs to exactly one part in `appbackup.TABLES`, or a restore silently
  leaves it behind; `tests/test_app_backup_file_holds_everything.py` fails when a table is in no part.
- A restore replaces a part and never merges rows. The present state is backed up first, and the
  restore is refused when that backup fails. Parts whose rows other rows point at by number (history,
  queue and issues) and a full restore are applied at the next start, before anything reads the
  database (`appbackup.apply_pending` in the lifespan, ahead of `before_update`). Sessions and sign-in
  failures are never carried in a backup.
- `appbackup.before_update` runs at start, before any step that changes the database for a new
  version, and compares the stored `_app_version` with the running one. Keep it first; a failure there
  never stops the start.
- **Pictures a file hides itself are not lost pictures.** An MP4 or MOV whose edit list starts after
  stored pictures marks their packets "discard"; `pipeline.outside_presentation` lists them by that mark
  alone and the check "pictures" and the frame times leave them out (`detail.pictures.unshown`). It
  answers None when the listing cannot be trusted, and the plain count then stands: never excuse a
  missing picture another way. Such a file is never taken by the video copy (`_convert_audio_only`),
  which would show the hidden pictures.
- **The encode asks for the pictures' colour matrix and range only where header and pictures both state
  one and differ** (`probe.use_picture_colours`, called once in `Pipeline._run` after the support
  checks; `detail.colour_labels`). Asking for the header's makes ffmpeg convert every picture. Keep the
  rule that narrow: every other file must get the encode arguments it got before, and primaries and
  transfer are never changed. `tests/test_colour_labels_follow_the_pictures.py` compares picture data
  number for number. The checks do not measure colour, so nothing after the encode would catch a
  mistake here.
- **A video's display matrix (its turn) is read with the file and never ignored** (`probe.turn`:
  `rotation`, `display_matrix`, `stored_width`, `stored_height`; `width` and `height` are the size as
  shown). ffmpeg turns a picture only where frames pass through memory, and the output then carries no
  mark. Frames that stay on the GPU are never turned. So a file with a display matrix never gets
  `GPU_FRAMES`: not in the encode (`encoders.frames_on_gpu`), not in a spaced quality pass
  (`quality.vmaf_frames`), not in the player (`view["turned"]`). Any new path that keeps frames on a GPU
  needs the same rule and a test. The check "rotation" (`pipeline.shown_alike`) holds that an encode
  states no turn and a copied video stream states the source's.
  `tests/test_rotated_video_is_turned_upright.py` compares the output's pictures with the source as a
  player shows it. Before 0.17.0 a turned file of ten minutes or more could replace its original unturned.
- **A file whose own picture times step backwards is kept, not failed** (the owner's choice). When "frame
  times" is the only check that failed, `pipeline.backward_steps` looks for keyframes timed before a
  picture stored ahead of them; ffmpeg's decoder takes decode times for picture times from the first
  such place on, so the encode cannot match the file. Keep it that narrow: it is asked only after the
  check failed (listing the packets reads a Matroska file whole), it excuses nothing when another check
  failed too, and no answer (None) or no place leaves the failure as it was. Do not widen it to "times
  differ, so the source must be odd".
- **Two neighbouring pictures with one time get a second encode, and only that** (0.18.1, approved by the
  owner). When "frame times" alone failed, no step back was found and the file is MP4 or MOV,
  `pipeline.equal_times` looks for a picture that carries the very time of the picture stored before it.
  If there is one, the same setting is encoded once more with `pipeline.RETIME` before `-i`, which moves
  such a picture by one tick. `RETIME` goes on no other encode: it has run in software only, and an
  input option on every file's encode needs the owner's word and a run on a GPU. That one encode is not
  one of the "Attempts per file" (0.19.0, the owner's pick: it repeats a setting, so it is no try at
  the quality target); the loop's `allowed` rises by one for it. A second failure fails as before. An open page learns of an update from `version` in `/api/status`
  (`reloadBar`); the page must never load again by itself.
- **The queue's finish estimate is worked out in the background, from stored rows only** (`vc/eta.py`,
  0.18.1). It reads every waiting row, so it runs in the worker's estimate loop at most once a minute
  and the status hands out the stored figure; never work it out in a request. It measures nothing and
  reads no file. A change to how it counts needs figures from the owner's log (the hourly line "Queue
  finish estimate" against when the queue really ended), not a guess. The method of 0.19.0 came from
  such figures: the first one (one rate per kind, divided by "steps at once") was two to three times
  too short on small clips. It now sums the mean seconds of search, encode and verification by kind of
  file and band of pixels held, and takes the largest sum; the band edges and the counts in `eta.py`
  are the ones that were tested on the owner's log, so change them only with a new comparison.
- **The possible savings weigh earlier files by nearness, in cells** (`learn.saving_model`,
  `learn.expected_share`; 0.19.0). The widths, the folder's factor and the weight of the kind's mean
  are the ones of a comparison on the owner's finished files: change them only with a new one. Earlier
  files are gathered in cells and weighed in two steps (`learn._weighed`); never weigh every waiting
  file against every earlier row, which is seconds of work in the web process for each finished file.
  The worker builds the table anew only when a result was added or a setting it rests on changed. A
  result keeps its source's frame rate (`outcomes.fps`; 0 in older rows, which counts as 24), and a
  waiting file's header facts hold it (`jobs.facts`). The figure ranks and informs; nothing about a
  conversion may be decided by it.
- **An odd picture width or height is trimmed by one filter, the same one everywhere** (the owner's
  pick). The encoders take even sizes only, so `encoders.even_picture(info)` leaves out the last column
  and/or row; it stands first in `video_args`' filters and on the reference of every quality score
  (`quality.vmaf_frames`, `_trial_combined`), so both sides of a comparison are the same pictures. A new
  encode or a new score of a source must carry it, or libvmaf refuses the pair for its sizes. Such a
  file is decoded on the CPU in every step (`encoders.odd_sized`): the GPU decoder hands back a picture
  of the next even size, and its colour rows for an odd height are unproven. The check "resolution" of
  a conversion expects `encoders.even_size(info)`; a video copy keeps the exact size. Never pad, and
  never scale to the even size. ffmpeg's crop filter rounds an odd size away by itself unless it is
  given `exact=1`: a test clip that must be odd needs it (`standins.odd_sized`).
- **A rule that goes by picture size asks `learn.resolution`, which treats a portrait picture as the same
  picture lying on its side.** Never compare a bare height or width with a size limit: a portrait
  1080x1920 was scored with the 4K quality model that way until 0.17.0, and compressed harder than the
  target asks. The model is named once, in `quality.model_arg`. A count of pixels is fine as it is. A
  finished job records which model scored it (`outcomes.scored_4k`), and `learn.scored_as_now` keeps a
  result scored with the other model out of the learned start; a change of the model rule must keep
  that true for the rows already stored. `tests/test_portrait_video_counts_as_its_landscape_size.py`
  holds landscape pictures to the classes and the model they always had.
- **Good is green, a warning is yellow, an error is red**, for every status shown as text, on every page
  (the owner's rule). Which kept reasons are good is decided in one place, `learn.KEPT_AS_INTENDED`: a
  new kept reason is a warning until it is named there, and `tests/test_kept_for_a_good_reason_is_green.py`
  makes every reason of `learn.CATEGORIES` take a side. Jobs carry `kept_ok`, library rows and the file
  list too, the reasons panel `good`. "Kept original" is a square, never a check mark. The Statistics
  rings keep their own colours (the owner's choice). Their legends are one grid of colour, name, share
  and figure, one line each: a name that does not fit is cut with its full text as the tooltip, never
  wrapped (`ringCard`, `.legend.lg`). Red is also kept for a line that announces a step
  that deletes for good (`.dangerline`).
- A class of `web/app.css` states its text colour once: a second rule with the same name recoloured
  every list's warning line for five versions. `tests/test_a_warning_has_one_colour_everywhere.py` reads
  the style sheet for it.
- `compare.pair()` answers `single` when a conversion's original cannot be played and the converted file
  can: the same player then gets the converted file for both halves and the page shows one picture
  ("View video"). A restored original stays unavailable, and a Test bench result never plays alone.
  A kept original (status "skipped") is `single` with `kept`: the original by itself, while it is still
  the file the job read; no button once it is not.
- The reason a GPU-frames encode fell back is taken from ffmpeg's output with `tools.named_reason`
  (`pipeline.named_reason` is the same function), which skips the lines every failed run closes with and
  takes file paths out. Use it wherever one line of a failed run goes into the log. For the note that
  the one-process sample method was given up, `quality.said_why` takes libvmaf's first complaint when
  there is one: what follows it is fall-out.
- **In `tools.run_encode_into_score` a process nobody reads from is ended at once.** When the scorer is
  gone, or ended with an error, the encoder is ended there (`end_encoder`) and the failure is reported
  as the scoring's, with what the scorer said; the encoder's own exit code is then that of being ended
  and is never reported. Up to 0.18.1 it was left to a 30 second wait and reported as "exited with code
  -9". A key of ffmpeg's progress report is never kept as something a tool said (`_PROGRESS_KEYS`,
  `stream_...`).
- **A sample's filter cuts at `Sample.cut_at`, never at `Sample.start`.** ffmpeg takes a file's start
  time off every time it reads from it, and a stream-copied excerpt can start above zero (an MP4 or MOV
  whose keyframe is stored ahead of pictures shown before it). `start` is the place as ffprobe lists it,
  for counting (`_decoded_in_span`); `cut_at` is the same place as an ffmpeg filter sees it. A new filter
  over a sample that trims by `start` loses the sample's first pictures on such files.
  `tests/test_a_sample_whose_excerpt_starts_above_zero_keeps_its_first_pictures.py` holds the three sites.
- **An encoder's "out of memory" is a full card, not a verdict.** `tools.out_of_video_memory` names it.
  A trial that meets it waits for other work on the card and runs again (`quality.run_trial`,
  `Pipeline._wait_for_video_memory`, `Manager.wait_for_other_work`); it never changes the sample method
  or recounts the samples for it. While a configuration of a search went unmeasured that way, no saving
  verdict may keep the file: every such verdict is raised through `Pipeline._kept_for_saving`. A new
  "would not save enough" ending must go through it too.
- **An Issues entry is an error or a warning by what became of its job** (`issues.SEVERITIES`): `warn()`
  records a warning, a failure an error, and `Database.issues_of_failed_job` turns a failed job's
  warnings into errors. The page lists the two apart and the tab counts them apart
  (`Database.issue_counts`). A new way to record an entry states its severity; the default is "error".
- There is one Issues row per file and kind, and a later run writes it anew under the same number
  (`Database.add_issue`). So the page dismisses by number together with the time the entry was found as
  it shows it (`shown` on `POST /api/issues/dismiss`), and an entry found again since stays open. A new
  button that dismisses goes through the page's `dismiss(entries)`. A Retry clears the file's open
  entries (`Database.clear_issues_of`): the owner's wish.
- The job number (`jobs.id`) is what the log, the redacted exports and the pages name an entry by. Keep
  it in every list a person may have to match with an export: the details' first line, History's and
  Issues' first column.
- Stand-in media that several tests need is built in `tests/standins.py`, with ffmpeg alone.
- No figure, title or path from a real library goes into code, tests, docs or commit messages. Use
  made-up ones ("Night Train", "Harbour Lights") or general wording; measured results that the owner
  agreed to publish are in `docs/tuning.md` and `docs/data/` without names.
