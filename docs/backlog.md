# Backlog

What is queued, waiting on data, on hold, or decided against. Shipped work is in CHANGELOG.md; remove an
item here when it ships. Nothing is built until the owner says so (see AGENTS.md).

## Queued for the next build

New requests go here with the date; nothing is built until the owner says so.

Everything listed here until 2027-01-02 shipped in 0.21.0 and 0.22.0. Nothing is queued.

Known and left as it is in 0.22.0:
- A trimmed MP4 or MOV that also stores a subtitle before its beginning fails the check "start" after
  its encode, and the original is kept. Dropping the subtitle could lose a line that is still on screen
  when the file begins; finding such a file before the encode would save the encode.
- The repair of a damaged file by remuxing (`health.remux_args`) copies every packet, also the pictures
  and the sound a trimmed clip hides. No such file has been seen.

Noted, not approved:
- Taking the slope for the next setting of the further samples from their own rounds once there are two
  (the first samples' slope made the steps too short on the file that ran out of three rounds). It would
  save rounds and needs the owner's word.

## Next data to collect

From 0.22.0, on the owner's server:
- Trimmed clips: the line "store up to N s of sound before what the file presents" in the log, that
  such a file's check "start" passes, and that no other file fails "start" (a failure there that is not
  a trimmed clip is a fault of the check: the row's text holds both waits). Not yet run with NVENC.
- The pause at a serious error: every "Queue paused by the app" line, and whether its reason was one
  the owner would have paused for. "Three in a row" has no data behind it yet.
- The monitoring key's two permissions: each use is one log line beginning "Remote monitoring:".

From 0.21.0, on the owner's server:
- Full-range 8-bit video: the difference between a file's samples and its whole-file score should be
  near zero for "yuvj420p" sources now (it was up to 1.8 points, in one direction). The one-time pass
  writes the job numbers it queued again to the log ("Full-range video: ..."); how many of those then
  convert. None of this has run with NVENC or with frames decoded on the graphics card.
- The colour figures of every conversion (`detail.colour`: the two colour planes and the lowest 1% of
  pictures, in dB). A limit is to be set from these, and only then may a file fail on its colours.
- File dates: whether the media server notices a new conversion's date, and that `utime`
  works on the datasets (`detail.file_date`; "File dates: ..." in the log).
- The Statistics page: "slow answer" lines for it should be gone.
- The weekly ffmpeg check's first run on GitHub, and what its issue looks like.
- The monitoring: what an outside program reads from the two addresses behind the owner's own gate, and
  whether any log line is withheld that should pass (the manifest counts them).

From 0.20.0, on the owner's server:
- The first odd-sized file and the first file with a corrected colour label on the GPU: converted, and
  with which scores; both are decoded on the CPU, and the NVIDIA encoder has not been fed one yet. The
  details of the file that failed on "gbr" now show its stored pixel format: if it is RGB after all, the
  file is kept with that reason.
- How many files use more than three rounds of further samples, and what each extra round cost.
- Whether a retried file starts next in a long queue under "Biggest possible savings first".
- A redacted export: no folder of Settings in plain text.

From 0.19.0, on the owner's server:
- The note of a file whose one-process sample method is given up: it now carries what the scorer said.
  One file with an odd picture width and height fell back on 0.18.1 with the message lost; if the note names differing
  picture sizes, the piped stream is decoded to another size than the sample (a GPU decoder and an odd
  size are the guess), and the scorer's side of that method needs the fix, not the fallback.
- The hourly line "Queue finish estimate" with its three step sums against when the files really ended,
  on small clips above all; and whether the first start filled the frame rates and read the headers
  again without slowing the pages.
- The possible savings against what files saved, by source codec: sources that are HEVC already were
  still set too high (about 1.6 times) with the new method.

From 0.18.1, on the owner's server:
- Done: the file that failed its frame times on two pictures with one time was converted on a Retry,
  with frames decoded on the GPU (the second encode was within a millisecond; it passed on its third).
- How many files need that second encode. If they are many, finding the place before the first encode
  would save an encode each; it costs a packet listing of every MP4 and MOV file.
- The bar "Version X is installed" at the update after this one.
- The queue's finish estimate against what happens: the hourly log line "Queue finish estimate" (files
  waiting, hours of search, of encode and of verification, hours until done) held against when those
  files really ended.
  The estimate has run on made-up rows only. Known limits to look at: the newest finished files may be
  kept more or less often than the files still waiting (the order by possible savings converts the most
  rewarding files first), a file skipped for a reason its header does not show is counted as work, and
  pauses are not foreseen.

From 0.18.0, on the owner's server:
- Whether a log still holds "out of memory" from a sample trial, how often a trial waited
  (`detail.video_memory`) and for how long, and whether any file fails as "Out of video memory".
- Whether 60 fps HEVC files still fall back to the one-sample method ("Sampling method fell back"), and
  the sample counts in their details if they do.
- How long the header read of the whole queue takes in the order added.
- The Issues page on real entries: that the stored entries took the right side at the first start.

From 0.17.1, on the owner's server:
- Portrait clips converted with this version: the quality level they end on and the saving, against the
  portrait clips of earlier versions (which were scored with the 4K model), and how many are now kept
  because the saving is below the minimum.
- Whether the first portrait files search from the fixed start, and from a learned one after three.
- The "Resolution" ring of Statistics after the first start.
- The one file whose picture times step back: that a Retry ends as "Kept original" with two places
  named, and how many more such files the library holds.

From 0.17.0, on the owner's server:
- A turned clip (a phone video held sideways) converted on the GPU: that its details name the turn, that
  the log says it is decoded into memory, that the row "rotation" passes, and that it plays upright. No
  turned file has been converted on a GPU with this version.
- Whether any file converted by 0.8.0 to 0.16.0 plays sideways (see the changelog's upgrade notes), and
  whether the repair by a copy with the mark set works on it.
- The colours on real entries: green and yellow "Kept original" in History, and the bars of "Why files
  were kept or failed".
- The volume slider on the owner's browsers and devices, and a kept HDR original in the player.

From 0.16.0, on the owner's server:
- "Back up now" on the real database: the time it takes and the file's size, shown on the page; the
  "Before update" backup in the list after the first start; the daily backup after a night.
- A Retry of the trimmed clip that failed the check "pictures": whether it is verified, and what the
  rows "pictures", "frame times" and "duration" say.
- Whether the log still holds a line "the encode with its frames kept on the GPU failed", and the reason
  it now names; whether a job's details show "different colour labels" (`detail.colour_labels`), and
  that such a file is then encoded on the GPU's own frames.
- The Statistics reasons panel by size, History's "Finished" column and "View video" on real entries.

From 0.15.0, on the owner's server:
- The three files that failed or were kept for a track mark or for a video the copy would have saved:
  a Retry of each, and what History then says.
- From 0.15.2: how many files end as "The encoded file saves N%, below the M% threshold", how far each
  prediction was from the real size, and the encode time spent on them. If they are many, the
  prediction is what to improve (more or longer samples for files that vary), not the check.
- From 0.15.1: whether the log shows any line "Slow answer" while films are in work, and for which
  route. None is expected; a line names the request that still holds up the pages.
- From 0.15.1: the pages through the owner's tunnel (clicks, the chart, the tabs), and the Queue page's
  two panels on a real phone.
- A file whose video is copied under the new 5% rule: that History says "video copied".
- Whether any file ends as "Source file no longer exists", and that none of them was still there.
- A log export of the real library: the number of parts, their sizes and the time (logged), full and redacted.
- The Queue page, the System panel and the Statistics page in the owner's browsers and on a phone.
- The hourly scan: its time in the Statistics bar, with a large watch folder added.
- An old .avi (MPEG-4) file through the check "pictures" and the Thorough health check.

From 0.14.0, on the owner's server:
- Whether the check "pictures" fails any file, and what a Thorough health check then says of it (how
  many packets give no picture, and where).
- A film with a TrueHD track: its stated video bitrate in the details against the file, and whether a
  "bitrate mismatch" note still appears.
- A file whose video was copied: that History says "video copied" and the saving is the audio's.
- Start, Move to top and Move to bottom on the real queue; "Prepare for update" before the next install.
- That the update notice appears when the next version is published, and since 0.16.0 only once its
  image is out (the release after 0.16.0 is the first that shows it).
- Retry of the file that failed with "exited with code 187": its samples should now be moved; whether its
  full encode then passes the duration check on the GPU encoder (see "Open questions").
- Settings right after a start of the container: "GPU checks running" for some twenty seconds, then the results.
- The new layout in the owner's browsers and on a phone.

From 0.13.2, on the owner's server:
- The log line at the first start: how many files kept as damaged and how many failed on frame times
  were queued again, and how those files fare (converted, or kept for a reason that holds).
- The two conversions that failed on "frame times": they should verify with a distance near 0 ms. If one
  fails again, its message now says how many pictures are off and where.
- Whether any file is still judged "Damaged" by the quick check, and the lines it shows.

From 0.13.1, on the owner's server:
- That the Library list follows the location selector in the owner's browser.
- The details of a file whose output a second attempt made: "Chosen settings" should show that attempt.

From 0.13.0, on the owner's server (confirmed there on 2026-12-26: the locations and their roles, a
delete in storage, a download of an original, a restore of a 2.4 GB original in 5 seconds, one
conversion with three lossless tracks accepted as Opus, and the encode's progress bar):
- A further mount: that it shows the notice to choose its role.
- A restore of a file large enough that the copy lasts: that the details window follows it.
- The clean-up by age, the low space hold and the factory reset have not been used there yet.
- A download of an original through the owner's reverse proxy, broken off and continued.
- More files with lossless tracks through the new audio check: one file is not a pattern.

From 0.12.0, on the owner's server:

- Replace mode on one MP4 file: the MKV in place, the MP4 in the backup folder under its path below the
  media folder, and the History entry verified. Then an MP4 beside a different MKV of the same name:
  the job must fail with "Output name taken" on the Issues page and both files untouched.
- Whether the folder checks accept the real backup folder and refuse a folder inside the container,
  and what the folder picker lists as storage in the real container.
- Whether folders the app creates in the backup or output folder can be read by the other apps on the
  server (mode and owner taken from the library folder).
- How long a library scan takes (now in the log and on the Statistics page), and the file list on the
  real library: how fast a ring's list opens with 28,000 files.
- The time the Quick source check adds per file.

From 0.11.0, on the owner's server:

- Whether the library scan (hourly since 0.15.0) is noticeable beside an encode. (Seen: the first scan found about 28,000
  files and the rings were drawn.)
- A run of episodes and films with the 5,000-frame rule: how much verification time it saves (the
  calculation says 272 to about 164 minutes on the 24-file sample of 0.10.0) and how often a second
  pass at every 3rd frame is needed.
- A file where extra samples end early: the reason in its details names both figures.
- A conversion with an audio track re-encoded (Automatic audio): the audio row should read "measured
  before the encode, and the track in the output is the same N packets".
- A health check with repair on a transport stream file (.ts or .m2ts): the "Packets" check should pass.

Still open from 0.10.0:

- One file whose frame rate changes strongly, converted on NVENC (24 files passed the "frame times"
  check, one of them an MP4 averaging 24.951 frames per second).
- The side-by-side player at 2160p: how long a stream takes to start and whether it keeps up, how long
  the exact frame takes after a pause, playing beside running jobs, Safari and Firefox, and playing
  through the owner's reverse proxy.

The owner runs the Test bench on their server and exports the results (tests and logs). The run of
0.7.0 (7 files at full depth under a CPU limit) gave the figures behind 0.8.0 (docs/tuning.md). Since
0.8.0 a run is described by a test profile that is pasted into the Test bench
([test-profiles.md](test-profiles.md)). The next runs answer:

- First (0.9.0): an import list of about two dozen files spread over the library, run from
  Library > Import list, so the owner can check the kept outputs by eye, starting at each file's
  lowest-scoring moments. Its export also shows how the 0.9.0 verification rule behaves on real files
  (which passes ran, how close the results were to a limit).
- Files whose whole-file result lies within 0.2 of a limit, scored on every frame, to hold the margins
  against more than five files.
- CPU temperature under pinning, and an encode that handles its frames on the CPU beside scoring (the
  reserve of 8 for that case is not measured).
- What average and peak bitrate the largest and highest-bitrate files of each resolution really need.
  The limits in `encoders.HEVC_LEVELS` are to be replaced by that need plus a buffer (2160p peak so far
  69.9 Mb/s against a limit of 160).
- Whether the audio packet comparison holds on more real tracks (it did in the 0.7.0 run).
- How the files that failed or were skipped in the 0.6.0 run fare now: the variable frame rate source,
  the margin-only miss, the two files with a track Matroska cannot hold.
- More sample-versus-whole-file pairs, to judge the 0.5 sample margin and the 2.0 of the extra samples.
- Real values of the held-frame and grain measures, to finish calibrating the animation detector.
- Entries on the Issues page: each one is a case the program did not handle well.
- Later: one pass over the whole library for the best possible tuning.

## Waiting on that data

- Measured bitrate limits per resolution (above).
- Margin on the sample-stage 1% low (docs/tuning.md, Quality target).
- The reserve beside an encode that uses the CPU for its frames (8, carried over).
- The 2.0, the 30 minutes and the 25 samples of the extra-samples step.
- A retry that overshot on one file in the 0.7.0 run: compare the predicted and the measured slope on
  more files before changing the retry.
- Animation detector: held-frame and grain limits, folder-name allowance.
- Audio thresholds on real content.
- Whether the learned quality settings may ever adjust quality margins. Not until the owner's data confirms the pattern.

## The ffmpeg builds under the checks

- Since 0.11.0 the checks use the image's layout with two fixed builds, and since 0.16.0 the image
  installs the same two (docs/testing.md). Since 0.21.0 a weekly workflow proposes newer builds in an
  issue after running the tests and an image build on them; a newer ffmpeg still arrives only when
  someone changes the workflow and the Dockerfile together. Its first run on GitHub has not happened yet.
- x265 4.4 changes sizes at the same quality level and makes single samples disagree with a joined
  run. Look at the CPU encoder's sample method before the image's build moves to it.

## Open questions

- A turned video: only quarter and half turns are tested. A display matrix that flips the picture, or
  turns it by another angle, takes the same path through memory, where ffmpeg applies it; the check
  "resolution" then compares with the stored size, which is right for those. Not seen on a real file.
- Files converted by 0.8.0 to 0.16.0 cannot be checked for a lost turn afterwards by the app: where the
  original was replaced, nothing records how it was shown. The changelog says how to repair one by hand.
- A trimmed MP4 or MOV, the sound: the copied sound keeps the packets stored before the cut, so the
  output starts with that sound, the picture starts as much later, and the output runs longer than the
  original plays. Up to half a second the check "duration" allows it; beyond, it fails and the original
  is kept. In a bare ffmpeg run `-copypriorss:a 0` gave an output of the presented length and dropped
  the one sound packet that straddles the cut (about 0.02 s). The owner chose to leave this for now and
  to see figures first: how many library files hide a start, and by how much.
- A trimmed clip whose cut falls between two pictures: the two ffmpeg builds can begin one picture
  apart, the scoring then compares each picture with its neighbour, and quality fails falsely (seen on a
  generated clip: one picture more scored on one side, a score far below the target). The original is
  kept. Not solved; the fix belongs where the two listings are paired, not in the limits.
- A file that holds one picture for long (variable frame rate, stored with each picture's own length, as
  MP4 does): since 0.16.0 its samples are moved off the hold. Its full encode with the CPU encoder of the
  checks then writes the hold's length on another packet, a few pictures later, so the output states a
  longer duration than the source and the duration check refuses it; the original is kept. Seen on a
  generated file only. Whether a hardware encoder does the same is not known. If it does, the fix belongs
  in the full encode (state each packet's length from the picture times), not in the check.
- Samples moved off a hold keep clear of every other sample's place, also of one that will itself be
  moved. In a short file with many samples in one hold most are left out for that reason. Fine for long
  files, where samples are minutes apart; a smarter choice of the next free place is possible.

## Open questions from the 0.5.0 run

- One file (variable frame rate suspected, H.264 from a phone or camera encoder, 36.9 Mb/s) scored VMAF
  86 at q 26 and 87 at q 14. Source and output frames may be paired wrongly. Not confirmed; needs a
  listing of frame times for one sample of such a file.
- One small HEVC file (632x472, 12 frames per second) failed every configuration within a second with
  "Error opening output files: Invalid argument". Cause unknown. Since 0.6.0 such a file reports the
  encoder error with its output and appears under Issues; the stated level may also have changed the result.
- Three jobs at once gave no more tests per hour than two (11.4 against 11.7). Since 0.7.0 that setting
  counts searches only; whether two searches beside one encode and one verification help is unmeasured.

## On hold

- Stop a configuration when the 1% low stops responding to more bitrate, and record per-sample 1% low and
  the worst frames per trial. The six HDR cases and the one SDR case seen so far were probably the
  bitrate ceiling holding the hard scenes; check after a run on 0.6.0 before building anything.
- HDR conversion. Needs a quality measure that can be trusted for HDR. The earlier HDR10, Dolby Vision
  and HDR10+ code was removed in 0.8.0 (it is in the history up to 0.7.0); a new attempt starts from
  scratch, by the owner's decision.
- Intel and AMD encoders, AV1 on a GPU: never run on hardware.

## Ideas raised, not requested

- Job threads and the pages share one interpreter (see AGENTS.md, work in the web process). Two ways to
  make the pages independent of whatever a job thread does, neither asked for: a shorter switch interval
  of the interpreter, or reading the library snapshot without holding the database lock.

- Scoring the whole file while it is encoded (`tools.run_encode_into_score`), which would need no line
  for verification. Not chosen; the owner picked the two lines.
- Keeping finished encodes across a restart. Today a file that waits in a line starts again from analysis.
- One figure instead of identical encode and measure seconds for the combined sample method.
- Restore original for Operators. Built for Admins only, like everything that removes a file.
- A download button for library files. Downloads are offered in storage and for a job's original only.
- Deleting in a backup folder that lies inside a media folder from the storage browser. Today only the
  job's own Delete original and the clean-up act there, because the location's role is library.
- Showing hidden files (names that start with a dot) in the storage browser, so leftovers can be seen.
- A settings export that carries the roles of locations.
- A marker file written into the backup folder when it is saved and required before each use. It would
  catch what the folder check cannot see: a dataset that was destroyed or not mounted while an empty
  folder of the same name exists. Not asked for.
- "New folder" in the folder picker. Left out so the picker changes nothing on disk.
- A source file that was deleted while its job ran should say "the source file no longer exists" and
  stay off the Issues list.
- A "pause all" in the header. Not built: the owner chose a Pause button on each file's card.
- An opt-in CPU x265 retry when the GPU encoder cannot save space.
- (Built in 0.21.0 as a weekly workflow that opens an issue: a weekly check that proposes newer ffmpeg
  builds, so updates are tested and chosen rather than automatic. It opens no pull request, because
  that needs a repository setting which allows workflows to create them; with that setting on, the
  proposal could become a pull request. Advised against updating components inside a running container.)
- Choosing the Test bench set by library size (three files for each of the ten largest combinations, one
  for each of the next twenty). Declined for now: a run over every type is planned instead.
- Faster search options that were measured or estimated and not adopted: running two configurations at
  once, scoring later configurations on fewer samples first.

## Planned changes of direction

- The Test bench stays, behind Development mode (the owner's decision of 2027-01-01, which replaces the
  earlier plan to remove it once tuning is done): the owner has no AMD or Intel graphics card, so
  whoever tunes for one later needs it. It stays a tool for tuning: do not build other features on top
  of it. Test profiles and `detail.coverage_check` exist only for tuning.
- After development ends, all learning must happen inside the app with no outside service.
- Standalone Windows and macOS versions after the Docker version is complete. Not started.
- A security test of a live installation before any exposure to the internet, only with the owner's
  written authorization.

## Decided against

- Converting HDR, and research into it: not to be raised again until the owner asks.
- Easing off while a media server plays: nearly all playing is direct, without a conversion.
- Alerts sent by the app (a failed file, low space, a finished queue).
- A copy button on the two Docker Compose commands of the install steps.

- Renaming the project. Considered and cancelled; the name, repository and image stay as they are.
- A fixed low-bitrate skip threshold (contradicted by data, see docs/tuning.md).
- Skipping earlier transcodes by default.
- Repairing damaged picture or sound by re-encoding.
- VMAF on the GPU (a custom ffmpeg and libvmaf with CUDA). Estimated at about 170 frames per second on
  the RTX 3050 against 193 measured on its CPU, and it needs an own ffmpeg build.
- Two verifications at once, or two scoring processes on one file. Scoring is limited by the CPU
  (docs/tuning.md, Queues).
- Running the container as a non-root user. The owner does not need it.
- A CPU temperature limit. Declined: the temperature drops at once when the load does; the CPU limit in
  Settings is the control.
