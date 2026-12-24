# Test profiles

A test profile describes one test run on the Test bench: what it is for, which files to test and
which settings to test them with. It is written outside the app, for example by whoever analyzes
the exported results, and pasted into **Test bench › Import profile** by an admin. The app shows a
preview (the goal, the files it found, what is missing or left out, the settings that differ from
the saved ones) and queues nothing until **Queue** is pressed.

All file and folder names in this document are made up.

## What a profile can and cannot do

- It queues **tests**. A test never changes or replaces a file of the library; a full-depth test
  encodes into the temp folder and discards the output.
- Its settings apply to its own tests only. The saved settings are never changed.
- It may set only the settings listed below, each checked like a value typed into Settings.
  It cannot set where output goes, backups, users, logs or the theme, and it carries no commands
  and no ffmpeg arguments. Anything unknown is refused and named.
- It may **lower** the CPU limit for its tests and never raise it above *Max CPU usage* in Settings.
  The saved limit is also applied again when each test starts.
- It names files only inside the media folders (paths are resolved through links first).
- Only an admin can import one.
- Limits: 200,000 characters, 200 media entries, 8 runs, 500 tests (files × runs).

## Format

One JSON object. Text around it (a sentence, a code fence) is ignored.

```json
{
  "format": 1,
  "name": "Spacing check",
  "goal": "Hold every 3rd, 6th and 12th frame against every frame on HEVC files of different lengths",
  "depth": "full",
  "settings": { "verify_subsample": 1 },
  "media": [
    { "path": "/media/Films/Harbour Lights (1998)/Harbour Lights (1998).mkv" },
    { "test": 4812 },
    { "pick": 2, "folder": "/media/Shows", "where": { "codec": "HEVC", "resolution": "1080p", "max_minutes": 70 } }
  ]
}
```

| Entry | Meaning |
|---|---|
| `format` | Always `1`. |
| `name` | Up to 80 characters. Stored with every test and written to the export. |
| `goal` | Up to 600 characters: what the run is meant to find out. Stored and exported too. |
| `depth` | `"samples"` (default): search on samples only. `"full"`: also encode and verify the whole file. |
| `settings` | Settings for every test of the profile (see the list below). Optional. |
| `runs` | Optional. Up to 8 runs, each `{"label": "...", "settings": {...}}`. Every file is tested once per run, with the profile's settings plus the run's. Use it to compare settings on the same files. |
| `media` | 1 to 200 entries, each one of the three kinds below. A file named twice is tested once. |

Media entries:

- `{"path": "/media/..."}`: one video file, by its path as the container sees it.
- `{"test": 4812}`: the file of an earlier test, by the test's number (the `id` in an export). Works
  while that test is still stored: export results instead of clearing them before a follow-up profile.
- `{"pick": 3, "folder": "/media/Films", "where": {...}}`: that many files from the Test bench's scan
  of the folder (the whole library when `folder` is left out). Scan the folders first. `where` filters
  by the traits the Test bench shows under "By trait", by name and value, for example
  `"codec": "HEVC"`, `"resolution": "2160p"`, `"bit_depth": "10-bit"`, `"audio": "lossless audio"`;
  a list of values means any of them. `min_minutes` and `max_minutes` filter by length. The files are
  spread evenly over the matches in path order, so the same profile picks the same files.

Files that a test cannot use (HDR, interlaced, under 20 seconds and so on) are listed as left out.

## Settings a profile may set

`codec`, `hardware`, `cpu_fallback`, `nvenc_preset`, `hw_decode`, `vmaf_target`, `vmaf_floor`,
`sample_margin`, `sample_seconds`, `search_depth`, `learned_start`, `max_attempts`,
`verify_subsample` (0 automatic, 1 every frame), `content_override`, `min_savings_pct`, `audio_mode`,
`audio_offer_pct`, `unsupported_tracks`, `damaged_sources`, `source_check`, `skip_transcoded`,
`skip_same_codec`, `same_codec_min_bpp`, `cpu_limit_pct` (lower only), `cpu_scoring_reserve`.

Names and allowed values are those of `vc/config.py` (`DEFAULTS`, `CHOICES`, `RANGES`). Tests use the
search depth `thorough` unless the profile sets another.

Settings of the whole app cannot belong to one run while other files run beside it: `concurrency`
(files analyzed at once), `queue_order`, `schedule_enabled`, `schedule_start`, `schedule_end` and
`paused`. A profile may state them; the preview then lists them under "Set by hand" with the value
asked for, and does not apply them.

## Comparing settings on the same files

```json
{
  "format": 1,
  "name": "Encoder reserve",
  "goal": "Compare 4, 8 and 12 CPU threads kept free of scoring on one long 4K file",
  "depth": "full",
  "settings": { "concurrency": 2 },
  "runs": [
    { "label": "reserve 4", "settings": { "cpu_scoring_reserve": 4 } },
    { "label": "reserve 8", "settings": { "cpu_scoring_reserve": 8 } },
    { "label": "reserve 12", "settings": { "cpu_scoring_reserve": 12 } }
  ],
  "media": [ { "path": "/media/Films/Salt Road (2011)/Salt Road (2011).mkv" } ]
}
```

The three tests of that file wait in the queue like any others and may run one after another or
overlap, depending on "Files analyzed at once". Here the profile states `concurrency`, so the
preview asks for it to be set by hand.

## In the results

Every test of a profile carries `test_profile`, `test_goal` and `test_run` in its `options`, in the
Test bench list and in both exports. The export also has a `profiles` list: each profile's name,
goal and the number of tests per run. The redacted export keeps these and still replaces file and
folder names with codes, so do not put titles into a profile's name, goal or run labels.

Code: `vc/testprofile.py`; tests: `tests/test_test_profile.py`.
