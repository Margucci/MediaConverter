# Test profiles

A test profile describes one test run on the Test bench: what it is for, which files to test and
which settings to test them with. It is written outside the app, for example by whoever analyzes
the exported results, and pasted into **Test bench › Import profile** by an admin. The app shows a
preview (the goal, the files it found, what is missing or left out, the settings that differ from
the saved ones) and queues nothing until **Queue** is pressed.

An **import list** (since 0.9.0) is the same thing with one difference: the verified outputs are
kept in the output folder, to be looked at by hand. It is pasted into **Library › Import list**, or
it is a profile that says `"keep": true`. See "Keeping the outputs" below.

All file and folder names in this document are made up.

## What a profile can and cannot do

- It queues **tests**. A test never changes or replaces a file of the library; a full-depth test
  encodes into the temp folder and discards the output, or, with `keep`, moves the verified output
  into a folder of its own inside the output folder.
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
| `keep` | Optional, `true` or `false` (default). `true` keeps every verified output in the output folder. Only with `"depth": "full"`; with `"samples"` the profile is refused. |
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

## Keeping the outputs

```json
{
  "format": 1,
  "name": "Library sample 1",
  "goal": "A spread of the library encoded with the present settings, to check by eye",
  "depth": "full",
  "keep": true,
  "settings": { "search_depth": "balanced" },
  "media": [
    { "path": "/media/Films/Harbour Lights (1998)/Harbour Lights (1998).mkv" },
    { "path": "/media/Shows/Night Train/Season 01/Night Train S01E01.mkv" }
  ]
}
```

- `"keep": true` goes at the top level, beside `depth`. Pasting a profile into **Library › Import
  list** keeps the outputs whether or not the text says so (the request carries the flag); pasting
  it into **Test bench › Import profile** keeps them only when the text says so.
- Where an output goes: `<output folder>/<name>/<the file's folders below its media folder>/<file
  name>.mkv`. With several runs there is one more folder per run:
  `<output folder>/<name>/<run label>/...`. The output folder is the one in Settings, whatever
  "After a successful conversion" is set to: a kept test never replaces an original. For the example
  above with the output folder `/output`:
  `/output/Library sample 1/Films/Harbour Lights (1998)/Harbour Lights (1998).mkv`.
- `name` and run labels become folder names: the characters `< > : " / \ | ? *` and control
  characters become `_`, dots and spaces at either end are dropped, 80 characters at most. A name
  that leaves nothing becomes `import list` (a run label: `run`).
- An output of the same name from an earlier import of the same list is replaced.
- The preview names the folder. It refuses to queue when the output folder does not exist, cannot be
  written to, or is a media folder or above one, and it warns (without refusing) when less space is
  free than the total size of the sources. Each kept test checks the folder again before it starts.
- Only an output that passed verification is kept. A test that fails, is cancelled, or whose source
  changed while it ran keeps nothing.
- What differs from an ordinary test: a kept test is encoded with the real bitrate maximum, as a
  conversion would encode it, where an ordinary test states a maximum too high to matter so that the
  bitrate a file needs can be measured. So a kept test records no `detail.bitrate_need` for its full
  encode.
- What differs from a conversion: a test searches without the saving budget and does not skip a
  file whose saving is below the minimum or whose output is not smaller than the source. Such an
  output is kept as well and marked: `detail.result.a_conversion_would_have` says
  "skipped this file: the saving is below the N% minimum" or "kept the original: the output is not
  smaller than the source". The minimum is `min_savings_pct` of the test's own settings. A conversion
  holds the encoded file against that minimum before its verification (0.15.2); a test never does. Files the
  settings skip for another reason (HDR, interlaced, under 20 seconds and so on) are left out at the
  preview, as for any profile. A file this app converted before is
  not left out of a test.
- Nothing else is touched: no entry in the record of analyzed files, nothing in Statistics, and the
  original stays where it is.
- No setting is refused or ignored because of `keep`. The settings a profile may set are the list
  below, the same as without it.

## Settings a profile may set

`codec`, `hardware`, `cpu_fallback`, `nvenc_preset` (`p5` or `p7`), `vmaf_target`, `vmaf_floor`,
`sample_margin`, `sample_seconds`, `search_depth`, `learned_start`, `max_attempts`,
`verify_subsample` (0 automatic, 1 every frame), `content_override`, `min_savings_pct`, `audio_mode`,
`audio_offer_pct`, `unsupported_tracks`, `damaged_sources`, `source_check`, `skip_same_codec`,
`cpu_limit_pct` (lower only), `cpu_scoring_reserve`.

Removed in 0.14.0 and refused with the reason when a profile names them: `skip_transcoded`,
`same_codec_min_bpp` and `hw_decode`. A profile written for an earlier version must be edited; dropping
a setting silently would change what the test measures. The value `p6` of `nvenc_preset` is read as `p5`.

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
Test bench list and in both exports; a kept test also carries `test_keep: true`. The export also has
a `profiles` list: each profile's name, goal and the number of tests per run, and `keep: true` when
its outputs were kept. A kept test's job has `output_path` and `detail.result.kept` (where the output
is), and every verified test has `detail.lowest_moments`: `attempt`, `of` ("every frame" or "the
frames scored (every 12th frame)"), `apart_seconds`, and `moments`, up to three of
`{"seconds", "frame", "vmaf"}`, lowest first. The redacted export keeps these and still replaces file and
folder names with codes, so do not put titles into a profile's name, goal or run labels.

Code: `vc/testprofile.py`; tests: `tests/test_test_profile.py`.
