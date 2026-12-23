# Test bench data

Results of Test bench runs on the owner's library, kept so that tuning can be checked or redone.

| File | Version | Run | Notes |
|---|---|---|---|
| `testbench-0.2.0.json` | 0.2.0 | 50 files chosen, Thorough, samples only, exported mid-run (14 done) | No encode and measure time split |
| `testbench-0.4.0.json` | 0.4.0 | 50 files, Thorough, samples only (30 done, 18 failed, 2 cancelled) | Run before HDR was excluded; about a third of the files are HDR |
| `testbench-0.5.0-2026-12-22.json` | 0.5.0 | 100 files from a scan of 28,071, Balanced, 15 at full depth (83 done, 17 failed) | SDR only. Run before the NVENC maximum was stated: 10 searches met the bitrate ceiling. 5 full-depth tests failed on header frame figures. `coverage` holds the trait combinations of the whole scan |

| `testbench-0.6.0-2026-12-22.json` | 0.6.0 | 14 files, all at full depth with the comparison of sample methods and presets, preset p7 (10 done, 2 failed, 2 skipped) | First run with the stated NVENC maximum: no ceiling. The two failures and two skips are the cases 0.7.0 changes: a variable frame rate source, samples that missed only the margin, and two files with an audio track Matroska cannot hold |

Each entry in `tests` is one job. `detail.search.trials` lists every trial encode: configuration, quality
level `q`, sample bytes, VMAF mean and 1% low. `detail.classification` holds the detector's measurements,
`detail.source` the header facts, `detail.timing` the time spent. `content_label` (animation or live
action) was added by hand before anonymizing and is the reference the detector thresholds were set against.

## Anonymized

These files contain no titles. Folder and file names are replaced by codes such as `[1a2b3c4d]` (the same
name always gets the same code within a file), track titles are removed, file sizes are rounded to the
megabyte, durations to the second and bitrates to the kilobit, and modification times are dropped.

## Adding a run

1. In the app: Test bench > **Export redacted**. That export is already anonymized as described above.
2. Search the file for anything that names content before committing it. The check that was used here:
   collect every word of four letters or more from the original paths and confirm none of them appears in
   the redacted file outside program messages.
3. Name it `testbench-<version>-<date>.json`, add a row to the table, and record what was learned from it
   in [../tuning.md](../tuning.md).

Never commit an unredacted export, a log bundle, or settings that contain real paths.
