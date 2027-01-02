# Changelog

All notable changes are recorded here. Versions follow [Semantic Versioning](https://semver.org/).
The version number lives in the `VERSION` file and is shown in the web UI under About and Settings.

## [0.22.0] - 2027-01-02

### Highlights
- **A trimmed clip begins where its source does.** A clip cut by copying (an MP4 or MOV trimmed on a
  phone) keeps the sound from the keyframe before the cut and hides it. A copied audio track took that
  sound along, so the converted file began with sound the source never plays and showed its first
  picture that much later. A short clip failed its verification for its length; a long one passed.
  The hidden sound is now left out, and a new check "start" fails any conversion whose first picture
  comes more than a tenth of a second later than the source's, whatever the length.
- **The queue pauses itself at a serious error and says why.** When the storage a file must be written
  to is missing or not writable, when the graphics card can no longer encode, or when three files in a
  row fail for the same reason, the app pauses the queue and the Queue page shows the reason in red. A
  single failed file never pauses it. On by default, under Settings > General > Safeguard.
- **The monitoring key can do two things, each only when you allow it.** Pause the queue, with a short
  reason that the Queue page shows; and run finished files again by job number, exactly as the Retry
  button does, which is meant for files whose fault an update has fixed. Both are off until an Admin
  switches them on under Settings > Users > Remote monitoring, neither needs the other, and the key
  still cannot add, cancel or delete a file, resume the queue or change a setting.
- **Step-by-step directions on the Remote monitoring card.** Written for somebody who has never set it
  up: in the app, the way in from outside without a tunnel, with a Cloudflare tunnel and with another
  reverse proxy, and a text to hand to any AI agent, with a button that copies it. The text holds the
  addresses, the header names and the limits, and never the key.
- **A file that came back into the queue is marked on its line.** "Retry" when someone pressed Retry,
  "App retry" when the app queued it again after a fix, "Agent retry" when the monitoring key did.
- **Statistics: four panels to a row, every entry on one line.** The ring panels stand four to a row on
  a wide window, a long name is cut with its full text on hover, and sizes are given to three figures
  with the exact size on hover.

### Upgrade notes
- Every conversion's checks have a new row, "start". It compares how long after its beginning each
  file shows its first picture. A recording that begins between two keyframes is measured by decoding
  before it is judged, so it is not failed for its own late picture.
- A clip that hides sound before its beginning loses the hidden packets of a copied audio track, and
  with them the one packet an AAC decoder uses to settle before the first sample. Files that hide
  nothing, or only that lead-in, are written exactly as before. A subtitle that begins before the file
  does is not dropped: such a file fails the check "start" and its original is kept.
- "Pause the queue at a serious error" is on after the update. A pause by the app never ends by itself:
  resume the queue on the Queue page once the cause is gone.
- Both permissions of the monitoring key are off after the update. They live in the key's own record:
  in no backup and no export, kept when the key is replaced, ended when the monitoring is turned off.
- The answer of `GET /api/monitor` gains `may_pause`, `may_requeue`, `requeue_left` and
  `queue.paused_by` (who paused, which kind, when; never the reason's text). Its `schema` stays 1.
  `/api/status` gains `pause`. A job's record gains `again`, and its details `before_start`.
- The monitoring's log no longer turns a number after "by" into "(user)". An account whose name is a
  number is still replaced.
- The panel "Dates of converted files" is gone with its two addresses; it was for the one repair after
  0.21.0. New conversions get their original's date plus one minute as before.
- Files that were retried before this update carry no mark: nothing recorded how they came back.
- Not run on a graphics card: the retest of the encoder before a pause, and a trimmed clip's encode.

### Added
- `pipeline.stored_before_start`, `Pipeline._sound_before_start` (`-copypriorss:a 0` on the full
  encode, the copy of the video and the rebuild with the source's own audio), `detail.before_start`.
- The check "start": `pipeline.starts_late`, `pipeline.first_shown`, `MediaInfo.start` and `v_start`.
- `vc/serious.py`: the three serious errors, the pause with its reason (`queue_pause`), and the setting
  `pause_on_serious_error`. `Database.last_ended`, `hardware.test_encoder`.
- `POST /api/monitor/pause` and `POST /api/monitor/requeue` (`monitor.WRITES`), each under its own
  permission (`PUT /api/settings/monitor-key/pause` and `.../requeue`, Admin). A pause takes a reason of
  at most 200 plain characters, once in 30 seconds. A requeue takes up to 20 job numbers and a reason,
  once in 30 seconds, at most 100 files in 24 hours, and answers each number with "requeued" or a fixed
  word for the refusal.
- `api.run_again`: the one function behind the Retry button and the monitoring's requeue.
- The column `jobs.again` ("retry", "app", "agent") and the tag before a file's name in the Rundown,
  the two waiting lists and the card of a file in work.
- The directions and the text for an agent on the Remote monitoring card (`monitorSetup`, `agentText`).

### Changed
- Statistics: the ring panels stand four to a row from 1,500 pixels, the legend is one grid of colour,
  name, share and figure, and the brackets are gone. File counts stay exact.
- `redact.Accounts` keeps a number after "by" everywhere.
- The Remote monitoring card says what the key may change, and lists the files queued again in the
  last 24 hours once that permission is on.

### Removed
- The repair of file dates of 0.21.0: `GET` and `POST /api/settings/file-dates`, the panel, and the
  warning about it before "Clear history" and "Remove". Its code is at the tag `v0.21.0`.

### Fixed
- The changelog of 0.21.0 named the state address `/api/monitor/state`; it is `GET /api/monitor`.

## [0.21.0] - 2027-01-02

### Highlights
- **The Queue page keeps its height.** Verify, Encode and Analyze each have a place that always stands,
  from top to bottom beside the System panel; an idle place is an empty outlined box. Below them one row
  holds three lists of five lines each: waiting to be verified, waiting to encode, and Recently finished.
  The lists and the Rundown start at the same height whether one file is in work or three with ten
  waiting. The history chart is always shown, and the Memory bar shows its breakdown on hover or a tap
  and has no fold-out any more. Built for a very wide window and for half of a wide one.
- **A converted file keeps the date of its original, plus one minute.** Until now a converted file was
  dated the day it was converted, so a media server listed old films as new. The extra minute lets a
  media server notice that the file changed. Files converted earlier can be given that date under
  Settings > Quality and files, one file first and the rest after a look at it.
- **Full-range 8-bit video is scored against what the encoder got.** For such sources the samples and
  the whole file could read about a point and a half apart, in opposite directions, so a search could
  keep a file that converts. Files kept that way are queued again once after the update, first in line.
  Files the app converted are never among them.
- **Read-only monitoring for an outside program, off by default.** With a key created under Settings >
  Users, two addresses give a redacted state of the app and a redacted piece of the log: no file names,
  no folders, no accounts, no visitor addresses. The key can read those two and nothing else, changes
  nothing, and can be replaced or turned off at any time.
- **Statistics opens at once.** The page's figures came from a reading of the whole library that a page
  request made itself once a minute and after every finished file, and everything else waited for it.
  The reading is now made beside the pages, and a request gets the last one at once.
- **History and Issues.** Remove, Clear history and Clear waiting ask first. A converted file no longer
  has a Retry in History, which used to erase its scores. The buttons of a row stand side by side, History
  has its page buttons above the list too and is a readable list on a phone, and the Issues page shows a
  file's folder under its name.

### Upgrade notes
- Once after this update the app reads the header of every file it kept after an analysis and queues
  the full-range 8-bit ones again at the front of the queue. It works in the background and writes the
  job numbers to the log ("Full-range video: ..."). A file that was converted, changed or removed since
  is left alone.
- The dates of earlier conversions are not touched by the update. The repair under Settings > Quality
  and files needs History: an entry that was removed or cleared has lost its original's date.
- The redacted log export shows "(user)" where an account was named and "(address)" for a visitor's
  address, and drops what was typed as the name at a failed sign-in. The full export is unchanged.
- The choices a browser stored for the folded chart and the folded memory breakdown are no longer read.
- New in a job's record and in the exports: `detail.colour`, `detail.file_date`, `detail.full_range`.
  The answers of the job lists no longer carry `timing.steps`; the single job's answer does.
- The colour figures decide nothing yet. They are recorded so that a limit can be set from real results.
- Monitoring stays off until a key is created. A whole restore of an app backup turns it off again; the
  key's record is in no backup and no export.
- A file with full-range 8-bit video is decoded by the graphics card as before, but its frames pass
  through memory. Neither this nor the colour measurement has run on a GPU yet.

### Added
- `vc/monitor.py` and `api._monitoring`: `GET /api/monitor` and `GET /api/monitor/logs`, opened by
  the header `X-Monitor-Key` alone, decided before the session gate; `POST` and `DELETE
  /api/settings/monitor-key`; the card "Remote monitoring" under Settings > Users. Limits: one state
  answer in 5 seconds, one log answer in 60, 48 hours of log per request; a key ends 90 days after it
  was created.
- `redact.Accounts`: account names, visitor addresses and typed names in the redacted log export.
- `vc/filedates.py`, `Database.file_redated`, `GET` and `POST /api/settings/file-dates`, the panel "Dates
  of converted files", and the date line in a job's details.
- `quality.vmaf_frames(colour=True)`: PSNR of the two colour planes in the whole-file score's own run;
  the line "Colour, recorded only" in a job's details.
- `encoders.full_range_8bit`, `as_limited`, `ten_bit`; the one-time pass `recheck.full_range`.
- `catalog.renew_now`, `renewing`; `renewing` in the Statistics answer; `db.READ_ROWS`.
- The button "Copy URL" behind the image's address in the install steps, on the Queue page and in
  Settings.
- A weekly workflow (`.github/workflows/ffmpeg-check.yml`) that looks for newer releases of the two
  ffmpeg builds, runs the tests and an image build on them, and opens an issue with the result. It
  commits and installs nothing.

### Changed
- Queue page: places by step (`placesOf`), the three lists (`lineList`, `recentPanel`), the chart and the
  memory figures without a fold. Below 1,100 pixels the lists stand in two columns, on a phone below one
  another.
- History: two pagers, row buttons on one line, a list of cards on a phone (`jobCards`), questions before
  Remove and both Clear buttons. Issues: the folder as the second line. The day chart of space saved is
  drawn at its panel's width.
- Statistics calls a file the app has not analyzed "Unanalyzed" and one it kept "Kept".
- The button that leaves the player says "Go back".
- `Database.catalog(for_reading=True)` and `ledger_rows` read in pieces and leave out the stored header
  facts.
- `POST /api/jobs/{id}/retry` answers 409 for a finished conversion that stands in its original's place.

### Fixed
- Text marked on a page was unmarked when the page drew itself again, so an address could not be copied.
- After a Retry pressed in the details window, the Issues page kept showing the file's entries until it
  was opened again.
- In Settings the queue order setting showed a help text as its name, the chosen entry of the side menu
  was unreadable under the pointer, and a message named a page "Common" that is called General.
- On a phone the History page was wider than the screen. The details called a file read by the graphics
  card "Healthy, unknown". Watched folders showed its last scan in another date format than the rest.

## [0.20.0] - 2027-01-01

### Highlights
- **Retry runs the file next, clears its Issues entries, and a job is found by its number.** A file
  that is retried goes to the front of the queue whatever the queue order is, behind a file that was
  started and behind files retried before it; while the queue is paused it waits there. Its warnings and
  errors leave the Issues list and the tab's count at once, and come back only if the new run meets the
  problem again. A job number typed into History's filter box lists that job.
- **Two kinds of video that always failed are converted.** A video with an odd picture width or height
  is encoded without its last column or row of pixels, since the encoders take even sizes only. A video
  whose header calls its colours RGB although its pictures are stored as ordinary video gets the standard
  colour label for its picture size; no colour value is changed. A video whose pictures really are RGB
  is kept, with the reason shown.
- **Further samples get up to six rounds instead of three.** A long file at risk has 25 more samples
  scored before its encode, and the setting is lowered after each miss. A file could run out of rounds a
  few hundredths under the target with a large saving still in reach, and ended as failed. The step
  still ends as soon as a round misses at a setting whose predicted saving is below the minimum.
- **"Done around" gives the hour, and Statistics shows what the queue may still save.** The heading
  reads "Done around 8 PM" when the queue ends today, "tomorrow at 8 PM" the day after, and "Mar 5 at
  8 PM" later, to the nearest hour. Under the space saved total stands a second, smaller figure: the
  possible savings of the files waiting in the queue.
- **Dismissing an Issues entry no longer removes a newer one for the same file.** There is one entry
  per file and kind, and a later run writes it anew. A press on Dismiss beside last night's line also
  removed today's warning before anyone had seen it. The page now dismisses what it showed, and says so
  when an entry was found again meanwhile.
- **Redacted exports code the app backup folder.** The settings file of a redacted log export showed it
  in plain text. Every folder named in Settings and every storage location chosen in the app is coded
  now, in all three redacted exports, in quoted and unquoted text.

### Upgrade notes
- A retried file now stands first in line. Move to top still puts a file ahead of it.
- A file with an odd picture size, and one whose colour label is corrected, are decoded on the CPU in
  every step, also where the graphics card decodes other files. Neither has run on a GPU yet.
- The output of an odd-sized video is one column and/or one row smaller than its source; the check
  "resolution" of such a conversion expects that size.
- The details of every new job record the stored pixel format of the source.
- The database gets one new column (`jobs.front`) at the first start.
- Files worth a Retry after this version: those that failed on an odd picture size, on the colour label
  "gbr", or for lack of rounds of further samples.

### Added
- `jobs.front` and `Database.retry_job`: the place a Retry gives, and the one write of a Retry.
- `encoders.even_picture`, `even_size`, `odd_sized`: the trim of an odd-sized picture, first in every
  encode and on the reference of every quality score.
- `probe.mislabelled_rgb`, `probe.stores_rgb`, `MediaInfo.relabelled`, `encoders.relabel`: the corrected
  colour label and the filter every decoding chain of such a file starts with. `encoders.in_memory_only`
  keeps both kinds of file off the GPU paths.
- `Database.queue_savings` and `queue` in the Statistics answer; `doneAround` on the page.
- `Database.clear_issues_of`, `open_issues_among`, and `shown` on `POST /api/issues/dismiss`.
- `redact.user_roots`: the one list of the user's folders for every redacted export.
- The kept reason "RGB video" (a warning).

### Changed
- `pipeline.EXTRA_ROUNDS` is 6. The bar of that step rises by half of what is left with every round, and
  its message names the round from the second on.
- `db.QUEUE_ORDER` puts retried files (`front`) after started files and ahead of moved ones.
- The Retry answer carries `issues_cleared`; the page answers "Next in line."
- "Dismiss all" dismisses the entries the page showed; one that arrived since stays listed.
- `Redactor.data` codes an absolute path under any name that ends in `_dir`, `_path` or `_folder`.

### Fixed
- A job number typed into History's filter box listed nothing: the filter read the path only.
- An odd-sized video failed with every encoder configuration on a software encoder; on the NVIDIA
  encoder its sample trials compared pictures of two sizes, and its check "resolution" could not pass.
- A video with the colour label "gbr" failed on the encoder's refusal of that label.
- The Issues export left a folder named in Settings readable where a message named it without quotes.

## [0.19.0] - 2027-01-01

### Highlights
- **The queue's finish time is far closer for small files.** Held against the owner's finished files, the
  figure of 0.18.1 was about a third of the real time on small clips: a search costs nearly the same for
  a short clip as for a film, and one rate per kind of file cannot show that. The estimate now takes the
  mean seconds of the search, the encode and the verification from the newest hundred finished files of
  the same kind and of about the same amount of picture, sums each step over the queue and takes the
  largest of the three sums, since one file is searched, one encoded and one verified at a time. On
  stretches of that log the new figure was between about a fifth short and two fifths long; on a night
  of large files it was about a tenth short, where the old one was nearly right.
- **While the queue is paused the heading still says how much time is left.** It reads "1,250 in queue ·
  Estimated 3D, 4H, 12M remaining", without the date, and stands still until the queue goes on. 0.18.1
  showed nothing there, which looked like a fault.
- **Possible savings go by the nearest earlier files.** Every earlier file of the same source codec and
  range counts, weighed by how near it is in bits per pixel, picture size and frame rate, and thirty
  times more when it lies in the waiting file's own folder. On the files the method was made with, the
  typical miss fell from 19 to 14 points of a file's size; on the night after it, from 17 to 16, and the
  total for all files from 6% to 2% too high. The gain is small, and sources that are HEVC already are
  still set too high. The figure only ranks the queue and informs; it decides nothing.
- **The encode that repairs shared picture times is no longer one of the attempts.** A file in which two
  pictures carry one time is encoded once more at the same setting (0.18.1). That encode used up one of
  the "Attempts per file", so such a file had one try fewer at the quality target.
- **A sample method that is given up says why, and at once.** When the scoring side of the one-process
  sample method stopped early, the app waited 30 seconds, ended the encoder itself and reported "ffmpeg
  exited with code -9" with a line of the encoder's progress as the reason. It now ends the encoder at
  once and reports what the scorer said.

### Upgrade notes
- At the first start, earlier results get the frame rate of their source from History, and the header
  of every waiting file is read once more in the background. Each waiting file keeps its figure until
  its header has been read; on a queue of thousands this takes some minutes. The log says how many.
- The possible savings of waiting files change with this version, and with them the order of a queue
  that runs "Biggest possible savings first".
- The hourly log line reads "Queue finish estimate: N waiting, A h of search, B h of encode, C h of
  verification, done in Z h (from M finished files)".
- `/api/status` carries `finish` also while the queue is paused.
- Results restored from a backup that an older version made hold no frame rate; such a result counts as
  24 pictures a second.

### Added
- `outcomes.fps`: the source's frame rate of every new result. `jobs.facts` of a waiting file holds
  `fps` too.
- `learn.saving_model`, `learn.expected_share`: the possible savings from earlier files gathered in
  cells and weighed in two steps, so that a queue of thousands is weighed in a fraction of a second.
- `eta.band`, `eta.means`, `eta.file_steps`: the finish estimate by kind, band and step.
- `quality.said_why`: the line of a failed tool's output that names the reason.

### Changed
- `eta.estimate` returns `steps` (the seconds of search, encode and verification) in place of
  `work_seconds` and `at_once`. `eta.rates`, `eta.file_seconds`, `eta.at_once` and
  `Database.recent_spans` are gone.
- The worker builds the table of earlier results anew only when a result was added or a setting it
  rests on changed, not on every pass.
- `named_reason` and `CLOSING_LINES` live in `vc/tools.py`; `pipeline.named_reason` still names it.
  "Task finished with error" counts as a closing line in either wording.

### Fixed
- `tools.run_encode_into_score` left an encoder whose scorer had gone to a 30 second wait, and reported
  the encoder's exit after it was ended by the app. The scorer's exit code and message are reported
  first now, a scorer that ends without an error before the encode is done is named as that, and a line
  of the encoder's progress ("stream_0_0_q=...") is no longer kept as something it said.
- A file whose repair encode for shared picture times was its last attempt failed although a try at
  the quality target was left to it by the setting.

## [0.18.1] - 2026-12-31

### Highlights
- **The Rundown says when the queue will be done.** Behind the count its heading reads, for example,
  "1,250 in queue · Estimated 3D, 4H, 12M remaining · Done around Mar 9". The figure is worked out from
  what the app has stored: for every waiting file the facts of its header and its size, and for every
  finished file how long its search, its encode and its verification took. Each waiting file is counted
  by how long finished files of its kind took, not by a rate of files per hour. It is a rough figure
  that follows the queue as files finish; there is none while the queue is paused or before five files
  have been worked on.
- **A file in which two pictures carry the same time is converted.** A recording can store two pictures
  next to each other with one picture time. ffmpeg's decoder takes that as a fault and goes by the
  decode times from there to the end of the file, which in a variable frame rate MP4 or MOV moves every
  later picture of the output. The check "frame times" refused such an output, rightly, the file failed,
  and a Retry failed the same way. When that check alone fails and the source holds such a place, the
  file is now encoded once more at the same setting with the second picture of each pair moved by one
  tick of the file's own clock, and verified again.
- **An open page says when the app was updated.** A tab left open goes on running the page of the version
  before, so what an update changed on the pages was missing until the tab was loaded again. A bar above
  every page now reads "Version X is installed" with a Reload button. The page never loads again by itself.
- **History shows the job number in place of the "#" column.** 0.18.0 added the job number beside the
  place in the list; the place is gone, and the job number is the one number of a row.

### Upgrade notes
- After installing this version, load an open tab again once by hand (Ctrl+F5): the bar is part of the
  new page, so it first appears at the update after this one.
- A file that failed with "Verification failed: frame times" alone on an earlier version can be retried.
  Its first encode fails that check again; the second is the one with the moved picture. The second
  encode counts as one of the "Attempts per file".
- `/api/status` carries `version` and `finish` (the seconds until the queue is done and when that figure
  was made, or nothing).
- The log holds a line "Queue finish estimate" once an hour, so the figure can be held against what
  happened.

### Added
- `pipeline.equal_times` lists where a picture carries the very time of the picture stored before it
  (packets only, no decoding), `pipeline.retimable` says whether the container is MP4 or MOV, and
  `pipeline.RETIME` is the input option of the second encode. `detail.equal_times` on a job: the number
  of places, the first of them, and whether an encode with the moved pictures followed.
- `reloadBar` on the page and `PAGE_VERSION`, read from the address of the page's script.
- `vc/eta.py`: the queue's finish estimate. A file's work is the pixels it holds (bytes x 8 over bits per
  pixel); finished files give the seconds of work per million pixels by size class and SDR or HDR; the
  sum over the waiting files is divided by how many steps ran at once on the newest finished jobs, and
  stretched by a daily schedule. `Database.recent_outcomes`, `recent_spans`, `waiting_sizes` and
  `running_sizes` read what it needs; `Manager._finish_estimate` works it out at most once a minute in
  the background loop that keeps the possible savings, and `Manager.queue_finish` hands it to the status.

### Changed
- `jobTable` (History) draws eight columns: the place in the list is no longer one of them.

### Fixed
- A source whose frame times failed because two neighbouring pictures share one time no longer ends as
  a failed verification after one encode. Not covered: three such pictures in a row, equal times that
  are not next to each other in the file, and a file with no attempt left; these fail as before, and
  the job's record says what was found.

## [0.18.0] - 2026-12-31

### Highlights
- **The Rundown shows each waiting file's possible savings in both queue orders.** The figure was shown
  only with the queue order that ranks by it, and was worded "expected saving". It is now kept and shown
  in the order added as well, and reads "possible savings": it is what similar earlier files saved,
  applied to this file's size, a rough guide and not a promise. A file the settings would leave alone
  still reads "likely left untouched".
- **The job number is on the page.** The log and the redacted exports name an entry by its job number
  and leave its file name out. The number now opens the file details ("Job 1234", ahead of the times),
  and it is the first column of History and of Issues, so an entry of an export can be found in the app.
- **Issues are listed in two sections, errors and warnings.** An entry is an error when its job failed
  and a warning when its job went on and finished, as History shows a failed entry in red and a warning
  in yellow. Errors come first. The tab shows a red number for errors and a yellow one for warnings, and
  each section can be dismissed by itself.
- **A sample trial that finds the video memory full waits and runs again.** When a search, an encode and
  a verification of large pictures share a card with little memory, a trial could end with the encoder's
  "out of memory". The setting was then dropped for the file, and the file could end as "no setting
  would save" although nothing had been measured. The trial now waits until another file's step on the
  card has ended and runs again, up to three times. If a setting still cannot be measured, the file
  fails as "Out of video memory" with the advice to retry it, instead of being kept for a saving that
  was never measured.
- **Samples of some 60 fps files no longer lose their first pictures.** A sample cut from an MP4 or MOV
  file whose video opens each group of pictures with pictures shown before the keyframe could start a
  few hundredths of a second above zero. ffmpeg counts a file's times from its first picture, so the
  trial cut such a sample one to three pictures late on both sides, the counts came up short and the
  file fell back to the slower one-sample-at-a-time method, with a warning. The cut now allows for where
  the sample's own times begin.

### Upgrade notes
- With the queue order "In the order added", the app now reads the header of every waiting file in the
  background, as it already did in the other order: light disk reads, no decoding, twenty files a pass.
- At its first start this version gives every stored Issues entry a side: an error when its job failed,
  a warning when its job ended another way. Where the job is no longer in the history, a bitrate
  ceiling and a sampling fallback are warnings and every other kind is an error.
- The answers of `/api/issues` and the redacted Issues export carry `severity` for each entry, and
  `/api/status` carries `issue_counts` beside the total `issues`.
- A file an earlier version kept as "no setting that meets the quality target would save" may have lost
  a setting to a full video memory. Its details then list an encoder error for that setting. Queue such
  a file again (with "Include files that were already analyzed") to have it measured.

### Added
- `Database.issue_counts`, `Database.issues_of_failed_job` and the column `issues.severity`;
  `issues.SEVERITIES`; the kind `gpu_memory` ("Out of video memory") and its History reason.
- `Manager.wait_for_other_work`: waits until another running file leaves a step that uses the card
  (search, encode, verification), at most two hours, and ends at once on Cancel or a stop. A file that
  is itself waiting there is not waited for, so two searching files cannot hold each other up.
- `tools.out_of_video_memory` names the encoder's and the driver's "out of memory"; the host's "Cannot
  allocate memory" is not meant.
- `detail.video_memory` on a job: how often a trial found the card full and how long it waited.

### Changed
- `quality.run_trial` asks the job (`state["on_memory"]`) before it runs a trial again after an
  out-of-video-memory error, at most `quality.MEMORY_RETRIES` times. Such an error is never answered
  with the change of sample method or with a recount of the samples: the samples are not at fault.
- A saving verdict (`Pipeline._kept_for_saving`) fails the job with the issue `gpu_memory` while an
  encoder configuration of the same search went unmeasured for lack of video memory.
- A `quality.Sample` records where its excerpt's times begin (`shift`, read by `quality.starts_at`), and
  every trial filter cuts at `Sample.cut_at`.
- The worker's estimate pass runs in both queue orders; only the order "savings" ranks by the figure.
- The Queue order setting reads "Biggest possible savings first".
- A waiting file whose header could not be read shows no figure in the Rundown.
- A warning of a job that fails later is listed as an error; a warning the app had dealt with is listed
  as a warning when its job ends as a kept original, and as an error when it fails.

### Fixed
- Samples whose excerpt starts above zero were cut one to three pictures late in every trial.
- A setting that ran out of video memory in a sample trial was dropped for the file, and the file could
  be kept as "no saving" on the settings that were left.

## [0.17.1] - 2026-12-30

### Highlights
- **A portrait video is scored like the landscape video of the same size.** The quality measure has a
  model of its own for 4K pictures, which reads several points higher on the same pictures. It was
  chosen by the picture's height, so a portrait clip of 1080x1920, which has the pixels of 1080p, was
  scored with the 4K model and compressed harder than the quality target asks for. The model now goes
  by the picture whichever way up it is: only a picture of the 2160p class is scored with the 4K model.
  A landscape file is scored exactly as before. See the upgrade notes for portrait files that are
  already converted.
- **Every rule that goes by picture size treats portrait the same way**, at every size: the size class
  in Statistics, the Library and the Test bench (720x1280 is 720p, not 1080p), the similar files a
  search starts from, the rule that leaves a probably-HDR file alone, and the colours the player assumes
  for a file without a label.
- **A file whose own picture times step backwards is kept, with the reason.** A recording joined from
  two takes can store a keyframe, and the pictures after it, with times that lie before pictures already
  shown. ffmpeg stops trusting such a file's picture times at the first such place and uses its decode
  times from there on, which moves the pictures of a variable frame rate file; the check "frame times"
  refused that output, rightly, and the file failed as something the program should change. No
  conversion can keep times that run backwards. Such a file now ends as "Kept original" with the number
  of places and where they are, and is not listed under Issues.

### Upgrade notes
- **Portrait files converted by earlier versions.** A portrait file whose longer side has 1,800 to 3,199
  pixels (1080x1920, 1440x2560) was scored with the 4K model by every earlier version, so its output
  passed at a lower real quality than the target. Since 0.17.0 this also applies to a clip
  that is stored on its side and shown as portrait; before 0.17.0 such a clip was scored by its stored,
  landscape size. The app cannot score a converted file again without its original. Where the original
  was kept (a backup folder, or output to another folder), queueing it again converts it at the right
  quality; where it was replaced without a backup, the converted file stays as it is.
- Portrait files are compressed less from this version on, so they save less space than before, and more
  of them will be kept as they are because the saving is below the minimum.
- Results learned from portrait files so far were found on the 4K model. They no longer set the quality
  level a search starts from or rank the queue; they still count in Statistics. The first portrait
  files after the update start their search from the fixed value until three similar results exist.
- At its first start this version files every scanned portrait file under its real size class, so the
  "Resolution" ring of Statistics moves files from 2160p and 1080p to smaller classes. No file is read
  for it.

### Changed
- `learn.resolution` gives a picture the class of the same picture lying on its side;
  `quality.model_arg` names the quality model in one place for whole-file scoring and for sample trials.
- Finished jobs record which model scored them (`outcomes.scored_4k`); `learn.scored_as_now` leaves out
  a result scored with the other model than the one its picture gets now.
- The player reads a file without a colour label as BT.709 when its shorter side has 720 lines or more.
- When "frame times" is the only check that failed, `pipeline.backward_steps` lists the source's packets
  (no decoding) and looks for keyframes timed before a picture stored ahead of them. With such a place
  the job ends kept (`detail.time_steps`, reason "Picture times step back in the source", shown as a
  warning); without one the failure stands as before.

### Fixed
- A portrait video of 1080p or 1440p size was scored with the 4K quality model.
- A file whose own picture times step backwards failed with "Verification failed: frame times" and was
  listed under Issues, although no change to the program can convert it.
- A portrait video was filed one or two size classes too high (720x1280 as 1080p, 480x854 as 720p).

## [0.17.0] - 2026-12-30

### Highlights
- **A video stored on its side or upside down comes out the way it is shown.** A phone clip is often
  stored turned, with a mark that tells the player to turn it. The app ignored that mark. An encode with
  its frames kept on the GPU stored the picture unturned and lost the mark, and for a file of ten minutes
  or more the first quality pass, which selects its frames on the GPU, compared both files unturned and
  could pass it: such a file could replace its original and play sideways or upside down. A turned file
  is now decoded into memory, where it is turned upright, in the encode and in every quality pass, and a
  new check "rotation" holds that the output is shown as the source is. See the upgrade notes for files
  converted by earlier versions.
- **Good is green, a warning is yellow, an error is red.** "Kept original" is a green square when the
  file was kept for a good reason: the saving is below the minimum, it is already converted, it is HDR
  and left untouched, the settings exclude it. A file kept because of something about it (a damaged
  source, an interlaced picture) stays yellow. A job's warning is yellow in every list, as in its details:
  the lists showed it in red. Notices about a limit the app works within are yellow too.
- **The player has a volume control, and a kept original can be played.** A slider beside the sound
  choice sets how loud the sound is, and the browser remembers it. The details of a "Kept original" file
  offer "View video", which plays the original.
- **No frame count warning for a trimmed clip.** Where the pictures a file hides itself explain the whole
  difference between the header's frame count and the decoded one, the warning "Frame count or rate
  mismatch" is no longer shown.

### Upgrade notes
- **Files converted by earlier versions.** A turned video of ten minutes or more that was encoded with an
  NVIDIA GPU (versions 0.8.0 to 0.16.0, Verification coverage on Automatic) may have been saved without
  its turn. Such a file plays sideways or upside down from start to end, so one look at it is enough;
  films and episodes are not stored turned, clips from phones and cameras often are. The picture data of
  such a file is intact and only the mark is missing, so it can be repaired without encoding again:
  `ffmpeg -display_rotation <degrees> -i file.mkv -c copy repaired.mkv`, with the angle that makes it
  play upright (90, 180 or 270). Shorter turned files could not pass: they failed verification and kept
  their originals, with "ffmpeg exited with code 234" or a quality far below the target.
- If Verification coverage was set to "Full: every frame" to guard against this, it can go back to
  "Automatic".
- A turned file is no longer encoded with its frames kept on the GPU, so its encode uses the CPU for
  decoding like any file did before 0.8.0. Its output is stored upright in the size it is shown in, and
  carries no mark. A video stream that is copied keeps its mark.
- "Kept original" now has two colours. Which reasons count as good is listed in the handoff notes
  (`learn.KEPT_AS_INTENDED`); the Statistics rings keep their own colours.

### Added
- The check "rotation" for a source or an output that states a turn: an encode must state none (its
  pictures are already upright), a copied video stream must state the source's.
- The details' source line names the turn and the size the picture is stored in.
- A volume slider in the player, kept in the browser. "Off" stays the one way to mute; the slider is
  disabled while the sound is off. On an iPhone or iPad, where a page cannot set the volume, a note
  points to the device's buttons.
- "View video" for a kept original, for operators and admins, while the file is still the one the job
  read. For an HDR original the player says that its colours look flat, because it does not convert HDR.

### Changed
- The picture size the app works with is the size a file is shown in: for a quarter turn, width and
  height are the stored ones swapped. Details, Statistics and the checks use it.
- The player decodes a turned file on the CPU, where it is turned upright.
- "Kept original" is green when the reason is a good one, in the Queue, Recently finished, History, the
  details, the Library and the file list behind the Statistics rings. The bars of "Why files were kept or
  failed" are green, yellow or red by the same rule.
- Settings > System: the notices about the container's CPU limit, GPU decoding that did not pass its
  self-test and a missing audio metric are warnings and yellow. A missing quality measure stays red.
- The help text of "Verification coverage" states the rule in force: 5,000 frames for the first spacing,
  a second pass within 0.2 of a limit, and an every-3rd-frame result that is final from 10,000 frames.

### Fixed
- A turned video could be saved without its turn (see the first highlight). Found on a real server by a
  file that failed safely: its original was untouched.
- On the path through memory a quarter-turned file failed the check "resolution" every time, because the
  output was compared with the stored size. Such files now convert.
- A job's warning was red in every list since 0.12.0: a style rule for the settings import's two
  deletion warnings used the same class name. Those two lines have their own class and stay red.
- The warning "Frame count or rate mismatch" appeared for every trimmed clip, whose header counts the
  pictures the file hides. Hidden pictures that explain only part of the difference still leave it.

## [0.16.0] - 2026-12-30

### Highlights
- **The app backs itself up.** Every day at 3:00 the app writes one file with everything needed to set
  it up again after a reinstall: settings, watch folders, accounts, history with details, the record of
  checked files, statistics, learned data, logs and the key of redacted exports. Backups are kept 14
  days. Time, days and folder can be changed and the daily backup switched off, on the new page
  Settings > App backup, which lists every backup with date, time, kind and size and a download for each.
  "Back up now" makes one at once. The app also backs up before a restore and at the first start of a
  new version. "Export settings" became "Export data" with a choice of what to include, and a backup or
  an export can be restored whole or part by part.
- **A trimmed clip no longer fails the check "pictures".** A clip trimmed on a phone stores the pictures
  from before the cut and hides them from every player. They were counted as lost. Pictures a file hides
  itself are no longer counted; pictures that are really missing fail the check as before.
- **Settings save when they are changed, and a page never wipes what is being typed.** The log limits no
  longer need their own Save button, a late answer from the server no longer puts a stored value back
  over a number half typed, and a click is not lost to a redraw. This holds on every page.
- **History shows when, Statistics counts by size everywhere, and a converted file can be played without
  its original.** Every History row carries its finish date and time, and the details open with when the
  file was added, started and finished. With "Size" chosen on Statistics, the figure in brackets on every
  ring is a size and "Why files were kept or failed" is drawn by size. Where the original no longer
  exists, "View side by side" becomes "View video".
- **Colour labels follow the pictures.** A file can state its colour matrix and range twice, in its
  header and in its video, and the two can disagree. The encode asked for the header's, which made
  ffmpeg convert every picture and, most likely, made the encode on the GPU's own frames fail and run
  again through memory. For such a file the encode now keeps the pictures' labels and converts
  nothing. Every other file is encoded exactly as before.
- **Fewer false failures and waits.** A sample cut where the source holds one picture is moved to where
  pictures are instead of failing with "ffmpeg exited with code 187". The update notice waits until the
  new image can be downloaded. Settings opens at once after a start. The image carries the same two
  ffmpeg builds the checks ran on.

### Upgrade notes
- **The first start of this version makes a backup** named "Before update" in the app's own folder
  (`backups` in the data folder, beside the database), before anything is changed. From then on a daily
  backup is made at 3:00 and kept 14 days. On the same disk as the data a backup guards against a bad
  update, a damaged database or a reset, not against losing the disk: choose another mounted folder on
  Settings > App backup for that. A folder that is not mounted yet is added to the compose file first
  (a `volumes:` line such as `- /mnt/tank/app-backups:/backups`), then `/backups` is chosen.
- A backup holds the accounts with their password hashes and every file path the app knows. The files
  are readable by their owner only, and listing, downloading and restoring them is for Admins.
- "Export settings" and "Import settings" left Settings > System. Both are on Settings > App backup as
  "Export data…" and "Import data…". A settings file exported by an older version (JSON) still imports there.
- A restore replaces a part; it never merges. Settings and watch folders, accounts, statistics with the
  learned data, and the record of checked files are replaced at once. History, queue and issues, and
  everything in a full restore, are replaced when the container starts next; the page says that a
  restore waits and offers to cancel it. Restoring the accounts signs everyone out. The present state
  is backed up first ("Before restore"), and nothing is restored when that backup fails.
- The log limits save when the field is left or Enter is pressed. There is no "Save log limits" button.
- A file that stores pictures outside what it presents (a trimmed MP4 or MOV) is no longer taken by the
  video copy, which would show those pictures; its video is encoded. Its output still begins with the
  sound stored before the cut, so it can run a fraction of a second longer than the original plays; past
  half a second the check "duration" fails and the original is kept.
- A job's details can hold `pictures.unshown` (pictures the source hides itself),
  `video_copy.tried` (false when a copy was not made) and `colour_labels` (the header's and the
  pictures' value where they differed). A log export carries them.
- The colour change is not confirmed on a GPU. Whether the warning "the encode with its frames kept on
  the GPU failed" stops for such files shows on a real server; the warning now names ffmpeg's reason.
- An installation that runs 0.15.2 or older still announces this version about half an hour early, one
  last time: the wait is part of the version that looks. Fetch the image once the release is published.
- The image's two ffmpeg builds no longer move by themselves. A newer build arrives only with a release
  that names it, after the checks ran on it. This release keeps the builds the checks have used since
  0.11.0 (Jellyfin 8.1.3-2 and the static build of the end of November 2026); the image of 0.15.2 may
  have carried newer ones.
- A job's details can hold a new entry `samples_moved`: each sample that was cut at another place, with
  where it was asked and where it went, or that it was left out. A log export carries it.
- "Re-test encoders" answers once the encoders are tested; the GPU checks follow in the background and
  their results appear by themselves.
- The repository gets a tag for each published version (`v0.16.0`). The app reads the version file at
  that tag, from the same address as before; see "Outbound requests" in the README.

### Added
- **Settings > App backup**: the list of backups (date and time, kind, size, Download, Restore), "Back
  up now" with the result and size, the daily backup's switch, time, days and folder with a folder
  browser, and "Export data…" and "Import data…". A failed backup is shown on every settings page with
  its reason and the last good backup, and the app tries again at the next daily time.
- Four kinds of backup, marked in the list: Daily, Manual, Before restore, Before update. All of them
  are deleted after the same number of days; the newest backup is never deleted, and files in the folder
  that the app did not name are never touched.
- "Export data": settings and watch folders, accounts, statistics and learned data, record of checked
  files, history with queue and issues, and logs can each be ticked. Parts that hold file paths or
  accounts say so. All six make a full backup.
- Restore from a backup of the list or from an uploaded file (up to 50 MB; a larger file is put into the
  backup folder and restored from the list). The file is checked first: anything that is not a whole
  backup of this or an earlier version is refused with the reason.
- History: a column "Finished" with date and time on every row. Details of a file: a first line with
  when it was added, started and finished; the steps table shows the date as well when a run crosses midnight.
- "View video": where a conversion's original cannot be played any more (not kept, deleted from the
  backup folder, gone), the details offer the converted file by itself in the same player.
- Statistics, by size: the size of each part in the brackets of every ring, and sizes for the bars, the
  order and the figures of "Why files were kept or failed", with the file count in brackets. The table
  behind the fold has a column "Size".
- Details of a file: a line that names the samples that were moved, each with its place and where it
  went, or that it was left out because no place nearby was free.
- Settings > System and "Check now" say when a newer version is merged and its image is still being
  built. The check is repeated every ten minutes until the image is published.
- The System panel says "GPU checks running" while the self-tests of GPU decoding and of half quality
  steps run.
- A pull request builds the image without publishing it, so a fault in the Dockerfile shows before a merge.

### Changed
- Colour: where the header and the first decoded picture both state a matrix or a range and the two
  differ, the encode asks for the picture's. Nothing changes when they agree or when either states
  none; primaries and transfer are never changed. The details name the two values.
- The warning of the fallback from frames kept on the GPU names the line of ffmpeg's output that says
  why, not the line every failed run ends with.
- The check "pictures" leaves out packets that the file's own reader marks as outside what the file
  presents, and names how many there were. "Frame times" is measured for such a file again.
- Every redraw of a page carries what was typed and not yet saved to the new field, with the cursor, and
  a redraw asked for while a button is held down waits for the release.
- Watch folders: a refused change of the interval or the switch puts the stored value back.
- Settings > System: the panel that held the exports is called "Logs" and links to the App backup page.
- A sample whose span stores no picture is cut again where the source's pictures go on, or a second
  before the picture that is held when that place would overlap another sample. Samples never overlap.
- The GPU self-tests start with the app on a thread of their own. A file that needs their answer waits
  for the run under way instead of starting a second one.
- The image installs the Jellyfin build as its Debian package of a fixed version from the project's
  releases, with a checksum, in place of the newest package of its repository. The package still brings
  the NVIDIA, Intel and AMD driver stacks. The static build for quality measurement is fetched by a
  fixed address with a checksum. A test fails when the Dockerfile and the checks name different builds.
- The release job marks a published version with a tag after the image is pushed.

### Fixed
- "Verification failed: pictures (N of the source's pictures are not in the output (N of them before the
  first picture that can be shown)…)" for a clip whose edit list starts after stored pictures.
- A number typed into a log limit was put back to the stored value before it could be saved, and a
  changed limit was lost when the separate Save button was not pressed.
- With "Size" chosen, the Statistics rings still showed file counts in brackets, and "Why files were kept
  or failed" ignored the switch.
- The App backup page and other settings pages no longer lose a click that falls between two redraws.
- "ffmpeg exited with code 187" in the step "More samples" (and in the search) for a file that holds one
  picture longer than a sample lasts.
- A sample whose pictures could not be counted from its packets is now counted by decoding before a
  trial is given up, and one that gives no picture is left out instead of failing the job.
- The update notice named a version whose image was not published yet, so an update in that window
  fetched the old image again.

## [0.15.2] - 2026-12-28

### Highlights
- **The minimum saving is held against the encoded file, not only against the prediction.** The
  predicted saving rests on a few short samples, and a file whose samples compress better than the rest
  comes out larger than predicted. Such a file was verified for minutes and then replaced its original
  with less saved than the minimum. The size is now read the moment the encode ends: a file that saves
  less than the minimum is not verified, and the original is kept with both figures in the reason.
- **A file in work shows what it really saves.** From the end of its encode the card says "real
  saving" in place of "predicted saving", also through the whole verification.

### Upgrade notes
- More files can end as kept with the reason "The encoded file saves N%, below the M% threshold": those
  whose encode came out under the minimum saving although the samples predicted enough. Their encode
  time is spent, their verification is not. The History filter lists them under "Saving below the
  minimum". Lower "Minimum saving" in Settings > Savings and audio to convert such files.
- An encode that is not smaller than its source is no longer verified before the original is kept. Its
  reason now reads "The encoded file is not smaller than the source".
- A job's details hold a new entry `encoded` (attempt, size, saving), and an encode attempt that was
  not verified has no score, no checks and a line that says why. A log export carries both.

### Added
- The details of a file show "Encoded size" with its saving beside the predicted size and saving.

### Changed
- The size of the encoded file is held against "Minimum saving" right after the encode and before the
  verification, on every attempt. A Test bench job runs to its end as before.
- Where such an encode saves too little while the converted audio alone saves enough, the video is
  copied and only the audio converted, as it already was when the prediction said so.
- A video copy is held to the same minimum before its own verification. A copy that saves less is not
  used, and the file is judged as it would have been without the copy.
- Settings: the note under "Minimum saving" says that it applies to the prediction and to the encoded
  file.

### Fixed
- A file predicted to save more than the minimum and encoded to less replaced its original (seen: a
  prediction about twice the real saving, with the minimum between the two).
- The card of a file being verified showed the predicted saving although the real one was known.

## [0.15.1] - 2026-12-28

### Highlights
- **The pages no longer freeze while a film is finished.** After every full encode, and twice when a
  copied video is verified, the app reads one line for each video packet of the file. Both readings
  copied their list for every packet, so a film took about a minute or more, and for that long every
  page waited: the Statistics page and its lists stayed on "Loading…", and with one of them open even
  the sign-in page did not come. Both readings now take a fraction of a second.
- **A click is answered at once on a slow line.** The page asks for everything it shows in one go
  instead of one request after another, never starts a second refresh while one is under way, and is
  not drawn again under a pressed button, which lost about one press in ten on the Queue page.
- **Every bar of "Why files were kept or failed" opens a list of exactly that many files.** The panel
  is counted from the library's files by the same rule as the lists; every reason has its own bar.
- **A page that loads slowly or not at all says so.** The Statistics page and the file lists show that
  they are still loading, or why they failed with "Try again", in place of an endless "Loading…". An
  answer that took over two seconds is written to the log.
- **Queue page**: "Recently finished" lies across the page above the Rundown, both open and close, and
  the Rundown's heading counts the files in the queue.
- The one-time list "Subtitle default mark" of 0.15.0 is removed, and MKVToolNix with it.

### Upgrade notes
- The image no longer contains MKVToolNix. The list "Subtitle default mark" on the Issues page, its
  routes and what it stored are gone; the Issues number counts issues only. A mark of that kind in a
  file that was not cleared with 0.15.0 can no longer be cleared from the app. Files converted by
  0.15.0 or later never get one.
- The panel "Why files were kept or failed" now counts library files, not finished jobs: a file counts
  once, under the reason of its latest result in today's words. A file that was tried again and waits,
  a file that was deleted and a second result of the same file no longer count. The totals at the top
  of the Statistics page still count the work that was done.
- The log can now contain lines "Slow answer: GET /api/... took N s". They name the route, never a
  file. One line per route and minute is written; the others are counted in the next line.
- The Library's view "Watched" is called "Watched folders". Its address is unchanged.

### Added
- Queue page: "Recently finished" and the Rundown each have a heading with an arrow that opens and
  closes the panel. On a wide screen the choice is kept per browser. On a phone both start closed every
  time the page is loaded, and a tap holds until the next load; nothing is stored from a phone or a
  narrow window, so the desktop's choice is never changed by it.
- Queue page: the Rundown's heading shows the number of waiting files as a tag ("676 IN QUEUE") in the
  style of the header's "3 IN WORK". It replaces "Rundown · N waiting" and stays visible, with Resume
  queue, Clear waiting and Add files, while the list is closed.
- Statistics and file lists: a load that takes more than five seconds says "Still loading"; a load that
  failed says what the server answered and offers "Try again".
- Log: a line for every answer that took over two seconds (see Upgrade notes).
- A button whose request is under way is dimmed until the answer is in.

### Changed
- "Recently finished" moved out of the column of cards and spans the page.
- The page's two-second refresh sends its requests together and awaits them once. A page that is opened
  starts its own refresh at once and is filled after one round trip.
- Pause and Resume, of the queue and of one file, are drawn before the server has answered; the refresh
  that follows shows what the server holds.
- The chart on the Queue page opens from the figures the page already has and fetches afterwards.
- The Statistics figures are fetched beside the refresh, one request at a time, so a slow answer no
  longer holds up the header and the other pages.
- Statistics, "Why files were kept or failed": every reason is a bar of its own that opens its list.
  The bar "Other reasons", which summed everything after the fifth and opened nothing, is gone.
- Library: the view "Watched" is named "Watched folders", also in the message after a folder was added.

### Fixed
- The whole app stopped answering for a minute or more at the end of a film's encode and during the
  verification of a copied video (see Highlights). Seen as: Statistics and file lists on "Loading…",
  a new tab that loads nothing, a log export that sits on "Writing…", a health request that takes half
  a minute. Conversions themselves were not affected.
- Update notice on the Queue page: "Install steps" and "What changed" closed by themselves within two
  seconds of being opened, because the page was drawn again with both closed. They stay as they are set.
- A press on a button of the Queue, History or Test bench page was lost when the page was drawn again
  between pointer down and up.
- A refresh was started every two seconds although the last one had not ended; on a slow line they
  piled up.
- Statistics, "Why files were kept or failed": a bar could show a number and open an empty list (a
  file that waits for another try; a result an older version had stored under "Other"); bars that open
  a list were 12 px shorter than the one that did not.
- A file list whose request failed stayed on "Loading…" with only a passing message.
- Chart on the Queue page: the name of a stage change near the right edge, written to the left of its
  line, could cover the name before it. Each name's whole width is now held against the one before it.
- The list of jobs asked for one page was put on screen when another page had been opened meanwhile.

### Removed
- The one-time list "Subtitle default mark" (`vc/submark.py`), its routes under `/api/submark`, its
  panel on the Issues page, its stored list and MKVToolNix in the image and in the test job.

## [0.15.0] - 2026-12-28

### Highlights
- **A track is marked "default" only when the source marked it.** With two or more audio or subtitle
  tracks and none marked, the ffmpeg program marked the first one itself. For audio the verification
  noticed after the whole encode and kept the original; for subtitles the output passed with a mark the
  source did not have, so a player could show a subtitle unasked. Every command that writes a kept file
  now states each track's own marks, and the verification compares language, title and marks of every
  subtitle track. A one-time list on the Issues page names files converted earlier that may carry such a
  mark and clears it in place, without encoding anything again.
- **The Queue page reads at a glance**: position and time left as captions under the progress bar with
  the status below, files in work ordered by step (the furthest first), a list of the five files that
  finished last, and a System panel that pairs its gauges and folds its chart away.
- **History has a second filter and a filtered clear.** Next to Status, "Sub-status" narrows the list to
  one warning or one reason, each with its count, and "Clear these" removes only the entries shown.
- **Statistics tells the state of every file once.** "Conversions" is now "Status" and counts damaged and
  unreadable files beside failed ones; ring and list always agree; space saved is shown by watch folder;
  the library is scanned every hour.
- **The log export holds the whole library.** Every finished file in full and the whole stored log,
  written to disk and split into parts of about 20 MB that can be sent one by one.
- **A file that is gone is not a failure.** A source deleted before or during its turn ends as "Source
  file no longer exists", and a library folder that is missing holds the queue instead of failing files.

### Upgrade notes
- The image now contains MKVToolNix: `mkvpropedit` clears a subtitle default mark in place for the list
  on the Issues page. The list is made once, in the background, after the first library scan; it is
  counted in the tab's red number and goes away when it is empty. Nothing in a file changes without a
  click. The list and the tool are planned to be removed again in a later version.
- The Classic layout and its switch are gone. A browser that had chosen Classic opens the one layout
  there is; an address under `/classic/` leads to the page.
- The library scan now runs every hour instead of once a day. A scan reads only files that are new or
  changed, so with few changes it takes seconds.
- The log export has a new layout inside the zip: `manifest.json`, `jobs/finished-00001.json` and so on
  (250 finished files each, newest first), `jobs/in-work.json`, `jobs/waiting.json` (a count and the
  first 100 in short form), `logs/`, `system.json`, `settings.json`. `jobs.json` is no longer written.
  Writing an export is an Admin's action (reading it already was).
- The usage chart's 24-hour range is gone; a browser that had chosen it shows one hour.
- A sample that is one or two pictures short now stands as it is and is no longer listed under
  Issues; a sample that is shorter is cut again from an earlier keyframe before another method is tried.

### Added
- Queue page: "Recently finished" lists the last five conversions and health checks with their result;
  a click opens the details. A file that ends within a second (an unreadable file, for example) is
  therefore seen on the page it was started from.
- Queue page: under a card's progress bar, the position ("00:35:58 of 00:43:20") at the left and the
  time left at the right, then the status in full strength with speed and predicted saving.
- Queue page, System panel: Memory and CPU temp share a row, as do Decoder and Encoder, and VRAM and GPU
  temp. A click on Memory opens its four lines; hovering the memory bar shows them in a box. "History"
  opens and closes the chart; while it is closed nothing is fetched for it. Both choices are kept per
  browser. The colour squares beside the gauges are gone.
- History: "Sub-status" lists the warnings and the reasons that occur for the chosen name and status,
  each with its count, and filters on the server over the whole list. Every kind of HDR source is one
  reason, "HDR left untouched". "Clear these N" removes the entries the filters show, on all pages,
  after a confirmation that says what goes with an entry (its details, side by side, the restore of its
  original) and what stays (the backup files, Statistics, the list of files already processed).
- Statistics: the ring "Space saved by folder" has one part for each watch folder with everything below
  it (a watch folder inside another counts in the outer one) and "Unwatched" for files converted outside
  every watch folder. A part opens that folder's converted files.
- Issues page: the one-time section "Subtitle default mark" (see Highlights) with "Clear the mark" and
  "Leave as it is" per file and "Clear all", which leaves out files whose first subtitle is also forced.
  An entry says "the original had none marked" when the original is still in the backup folder to
  compare with, otherwise "may be affected". A file whose original marks its first subtitle itself is
  not listed.
- Log export in parts: `POST /api/export/logs/prepare` writes the export under the temp folder and
  answers with its parts; each part is a complete zip named "part N of M" with a manifest that lists
  every part. The page downloads a single zip at once and lists the parts of a larger one. A prepared
  export is kept for an hour. `GET /api/export/logs` still answers with one zip, whatever its size.
- A file whose source is gone ends as "Source file no longer exists": its own reason in History, no
  Issues entry, no entry in the list of files already processed. The source is looked for at the start
  and again whenever a tool fails on it, before any fallback or retry.
- A library folder that is missing or lists nothing (a dataset that is not mounted) puts the file back
  in line and holds the queue, with a notice on the Queue page, until the folder is back.
- Old MPEG-4 (DivX, Xvid) files: entries that hold no picture of their own ("not coded") are read from
  the stream's own headers and no longer counted as missing pictures, in the check "pictures" and in the
  Thorough health check. A picture the stream says it holds and the decoder cannot give still fails. A
  stream whose headers cannot be read for certain is held to the check as it was.

### Changed
- Video is copied when its own predicted saving is under 5% and the audio alone reaches the minimum
  saving (before: only when the video was predicted no smaller). The same question is asked again when
  the search finds no setting, after extra samples lower the quality level, and before a retry encode.
- Samples: after cutting, the pictures each sample decodes to are counted. A sample that lost pictures
  at the cut is cut again from an earlier keyframe; one that stays empty is left out and never fails the
  file.
- The audio check before the encode moves the progress bar while the converted track is compared with
  the original, by the comparison's real progress, and no longer shows the encode's last speed.
- The files in work are listed by step: finalize at the top, then verify, encode, sample and analyze. A
  file waiting for a step stands directly below the one that has it.
- Statistics: "Conversions" is "Status" with the parts "Damaged" and "Unreadable"; the "Health checks"
  ring is removed (the verdicts stay as a filter of the file list). A file counts once, by what was
  found out about it last. The note "N could not be read" opens the Unreadable part's list and says the
  same number. The scan time reads in whole seconds ("took 2 s", "took 1 min 5 s").
- History shows the best sample score for a file that was kept, and a dash where there is none;
  "pending" only while a file is not finished.
- The result of an unreadable file states the reason ("Unreadable: no video stream found").
- Gauge names: "Decoder", "Encoder", "GPU temp", "CPU temp".
- The redacted export redacts the log file by file and builds a job's name pattern only when a text
  needs it, so its time and memory no longer grow with everything at once.

### Fixed
- "Check now" answered without the running version, so its message read "Running: undefined" and could
  never say that the running version is the newest.
- The log export held the 500 jobs at the head of the list, files in work and waiting files first: with
  500 or more files waiting, no finished file was in it. It also stopped at 25 MB of log text.
- The Health checks ring counted every file ever checked, also files deleted since, while its list
  showed only files of the last scan, so a count could be larger than its list.
- A source that disappeared between sampling and its encode went through two pointless encode fallbacks
  and ended as an encoder error on the Issues page.
- The Check now button was offered while the update check was switched off, where the server refuses it.

### Removed
- The Classic layout (`web/classic/`), its switch under Settings > General and the 24-hour range of the
  usage chart.

## [0.14.0] - 2026-12-27

### Highlights
- **A conversion with pictures missing no longer passes.** A source whose pictures cannot all be decoded
  lost the same pictures on both sides of the frame count check and was "Verified"; in replace mode with
  no backup folder its original was then deleted. A new check, "pictures", holds the output's pictures
  against the source's stored video packets and fails such a conversion. The original is kept.
- **A new page layout with six tabs**: Queue, History, Issues, Statistics, Library, Settings. Watch
  folders is a view of the Library, About is a page of Settings, the header is one line, a file in work is
  a two-line card and the details window opens with the result. The layout of 0.13.2 stays installed:
  Settings > General > Layout switches between New and Classic.
- **Start, Move to top and Move to bottom on every waiting file**, conversions and health checks alike.
  Start runs that one file while the queue stays paused.
- **An update notice with "Prepare for update".** The app tells Admins when a newer version is published
  and what changed. "Prepare for update" starts no new file, lets the files in work finish and then says
  that it is safe to update. Nothing is installed automatically.
- **Video is copied when only the audio would save.** When the samples predict a video no smaller than
  the source's and the audio alone saves enough, the video is copied as it is and only the audio is
  converted. The copy is proven packet for packet.
- **Bitrates measured where they were guessed**: TrueHD tracks and subtitle tracks are no longer counted
  as video, so size predictions for such files are right.

### Upgrade notes
- **The update check is on by default.** A few times a day the app reads two public files of this
  repository (`VERSION` and `CHANGELOG.md`) from raw.githubusercontent.com. Nothing about your
  installation is sent: no identifier, no settings, no file names. Turn it off under Settings > System
  with "Tell me when a newer version is available". With it off the app makes no outbound request.
- Browsers open in the new layout. Classic is under Settings > General > Layout; the choice is kept per
  browser. Classic is the 0.13.2 page and will be removed in a later version.
- Addresses of pages that moved lead to their new place: `#watch` to the Library's view "Watched",
  `#about` to Settings > About, `#settings/files` and `#settings/storage` to the pages they were merged
  into.
- Five settings are gone: "Skip HEVC and AV1 files already transcoded", the same-codec bitrate floor,
  the "Decode on the GPU" switch (GPU decoding is used wherever its self-test passes), the app-wide
  content type (still a choice for a single job) and the NVIDIA preset p6 (a stored p6 reads as p5).
  Nothing needs to be done: stored values are left out, and a settings file of an earlier version
  imports with the removed names listed.
- The new "pictures" check can fail a file that an earlier version converted. That is the purpose: its
  output would have been the file without those pictures. A Thorough health check of the file counts
  the pictures that cannot be decoded.
- "Include files that were already processed" is no longer a standing tick box on the Library page. The
  page asks once, and only when the folder or selection holds such files.

### Fixed
- Verification: the frame count check holds the output against the pictures decoded from the source,
  and the frame times check reported "not measured", a pass, when the two packet listings differed in
  length. A source in which some packets give no picture (a GPU decoder says nothing when it gives
  none) therefore passed with those pictures missing. The new check "pictures" pairs the source's
  stored video packets with the output's pictures by their times and names what is missing and where
  ("9 of the source's 576 pictures are not in the output, between 0:00:07 and 0:00:08", for example). Up to two
  pictures are allowed, as in the count check; pictures stored before the first one any player can show
  (a stream cut at an open keyframe) are named and allowed; a source that stores more than one packet
  per picture is held to its length and frame rate instead. With "Damaged sources: convert" the finding
  is recorded and the file converted all the same. Reproduced on a made-up file: "Verified" on 0.13.2,
  failed with the line above now.
- Thorough health check: packets that give no picture are counted and reported. The check counted only
  what the decoder said, and a decoder that silently gives nothing said nothing.
- Samples that give fewer pictures than they have packets were reported as one total. Each short sample
  is now recorded with its place in the file, the pictures its packets count and the pictures scored
  (`detail.samples_short`, shown under "Quality search" in the details, one line in the log).
- Bitrate of TrueHD and MLP tracks: ffprobe states no packet duration for them in Matroska, so the
  measurement skipped every packet and the track stayed at 0. It counted as video, its saving counted
  as nothing, and Automatic audio never offered to convert it. The bitrate is now measured from packet
  times.
- Subtitle tracks, and audio tracks that state no size, were counted as video when the video bitrate was
  worked out from the file's size. A film with many picture subtitle tracks had its video read too
  large, and a "bitrate mismatch" note followed. They are measured from windows of the file, or read
  from their statistics tag, and taken off.
- Health check: equal time stamps in a TrueHD or MLP track were reported as a timestamp fault and the
  file was called "Repairable". They are how these formats are packed in Matroska and are no fault.
- The one-time re-check of 0.13.2 wrote its line "queued again" through a logger of its own, which
  reached the container's output and not the log file or the export. Every module now writes through
  the app's log, and a test holds that.
- Queue page: a redraw could chase itself when two redraws fell into one frame, because the chart's
  width was measured on a panel that had already been replaced. The measurement is skipped for a panel
  that is no longer on the page.

### Added
- **Start** on a waiting file while the queue is paused (operators and Admins): that file is the only
  one the paused queue takes, it runs to its end with every check, and the rest of the line stays where
  it is. Several started files take their turns. `POST /api/jobs/{id}/start`.
- **Move to top** and **Move to bottom** on a waiting file. The Rundown and the worker read one order,
  so what the page shows is what runs next, also with the queue order "biggest expected saving first".
  The button that would change nothing is greyed out. `POST /api/jobs/{id}/move`.
- **Update notice** (Admins): on the Queue page with the version, what changed and "Prepare for
  update"; Settings > System has the switch, "Check now" and the same button. `vc/update.py`.
- **Prepare for update**: no new file starts, not even one Start was pressed on; the files in work
  finish; the page then shows the install steps and the header says "Safe to update". The next start of
  the app ends the state and the queue goes on, unless it had been paused before. It can be cancelled at
  any time. Everyone sees the state, Admins change it.
- **Video copy**: when the samples predict a video no smaller than the source's and the audio saving
  alone meets the minimum saving, the output is the source's video stream copied with the audio
  converted. The output's video packets must be the source's one for one, by size and checksum, at the
  same times; a copy that cannot be proven is thrown away and the file is encoded as before. History and
  the details say "video copied"; no score is shown because nothing was encoded.
- Library page: each file's status (waiting, converted, kept, failed, new), codec and resolution; a
  "Watched" mark on watched folders; the views Folders, All files and Watched; one bar with Convert,
  Health check and Watch that act on the ticked rows, or on the open folder when nothing is ticked.
- Details window: the result first (size, VMAF mean against its target, 1% low against its floor, time),
  or the reason for a file that failed or was kept; everything else in folded sections with a one-line
  summary each, "Open all" remembered per browser. A result records the target and floor it was held to.
- `/classic/`: the 0.13.2 page, served beside the new one.

### Changed
- Tabs: Queue, History, Issues, Statistics, Library, Test bench (Development mode only), Settings.
- Header: one line, "N in work" beside the status, one Account menu with Password and Sign out.
- Queue page: a file in work is a two-line card; the Rundown lists only the waiting files, with #, File,
  Folder, Size, Status and the row's buttons (one menu per row on a phone).
- Settings: General, Quality and files, Hardware and storage, Users, System, About. The exports, the
  settings import and the log tools moved from About to Settings > System. The menu shows how many
  values of a page differ from the defaults and nothing else.
- The Issues page opens with one line; the full explanation is behind "More".
- NVIDIA preset: p5 and p7 are offered. On samples p6 was within half a percent of p7 in size.

### Removed
- Settings `skip_transcoded`, `same_codec_min_bpp`, `hw_decode`, the app-wide `content_override` and
  the preset choice p6. A test profile that names one of them is refused with the reason, because
  dropping it silently would change what the test measures.
- The "Space recovered" figure in the Queue page's side panel (Statistics has it).

## [0.13.2] - 2026-12-26

### Highlights
- **Healthy files are no longer kept as "Damaged".** On the first large run in replace mode 22 of 37
  checked files were kept as damaged and none of them was: the quick check read the second line of a
  harmless ffmpeg notice, printed for picture subtitle tracks that start late in a file, as damage.
- **Right conversions no longer fail on "frame times".** Two finished encodes were thrown away with
  "pictures are up to 40 ms from their time in the source". The encodes were right; the list of the
  source's picture times had one opening picture wrong.
- **The files judged wrongly go back in line by themselves**, once, at the first start of this version.
- **Retry in the details window**, in its fixed header, for a file that failed, was kept or was cancelled.
- **History can be filtered by name and by status, and sorted by status**, over the whole list and not
  only the page on screen.

### Upgrade notes
- At the first start, every conversion still in History that an earlier version kept as "Damaged" for
  the notice alone, or failed on "frame times" alone, is queued again as its Retry button would do. The
  log says how many. Nothing starts by itself while the queue is paused. A file whose check found
  anything else stays as it is. Files whose History entry was removed are not found this way: add them
  with "Include files that were already processed".
- Nothing else to do.

### Fixed
- Source check (quick and thorough): ffmpeg writes "Could not find codec parameters for stream N ... /
  Consider increasing the value for the 'analyzeduration' ..." as one message of two lines, and only the
  first line carries its level. The second line was read as an error and counted as damage, so a file
  with a picture subtitle track whose first picture comes later than ffmpeg's opening read was kept as
  "Damaged" (once for each such track). A line without a level now has the level of the message it
  belongs to, and both lines are known as a routine notice.
- Source check: "pts (N) < dts (N) in stream 0", written by the copy the check makes, was counted as
  damage. It is a timing matter and is sorted with the timestamp faults.
- Source check: for Matroska and WebM files the check numbers the video packets itself instead of
  letting ffmpeg make up a decode time for each. Those containers store none, and for a file that opens
  with a keyframe stored ahead of pictures shown before it (web downloads cut at such a keyframe)
  ffmpeg's made-up times overtake a true one, which was reported as "non monotonically increasing dts"
  or "pts < dts": a timestamp fault on a file whose pictures are all where they belong. Sound and
  subtitle packets keep their stored times, so real faults there are still found.
- Verification, "frame times": the list of the source's picture times is written by a stream copy
  beside the encode. For the same kind of file ffmpeg rewrote the time of an opening picture in that
  list (42 ms became 82), so a right encode failed with "pictures are up to 40 ms from their time in the
  source (limit 3 ms)" after the whole file had been encoded. The copy now numbers the packets itself
  and nothing is rewritten. Reproduced on a made-up file with that opening: it failed with 41 ms before
  and passes with 0 ms now, and the two files' own picture times agree.
- Source check: "Streams end at ...; the header says ..." was shown for healthy files, because the end
  was read from ffmpeg's clock, which follows the track furthest behind (a subtitle track whose last
  line comes early). The check's position and its progress bar now count the pictures copied.

### Added
- The details window has a "Retry" button in its fixed header (operators and Admins) for a file that
  failed, was kept or was cancelled, and for a converted file whose original was put back. It does what
  the Retry button of a History row does. It is not offered for a converted file whose original was
  replaced, because the file at that place is then the app's own output.
- History page: a box to filter by file or folder name, a choice of status (all, converted or checked,
  kept original, failed, cancelled) and a choice of order (newest first, or by status: failed first, then
  kept, cancelled and converted). The server narrows and orders the whole list
  (`GET /api/jobs?view=history` takes `name`, `status` and `sort`), so a match on any page is found, the
  pages follow the chosen order, and the heading reads "12 of 340 entries". "Show all" removes the
  filters. The list stays current while the box or a choice holds the cursor.
- A failed "frame times" check says how many pictures are off and where ("1 of 34,560, at 0:00:00",
  or "between 0:00:00 and 0:23:59"), so one moved picture can be told from a file that is off
  throughout without another run (`detail.frame_times`: `beyond`, `first_at`, `last_at`).
- `vc/recheck.py`: the one-time pass described under Upgrade notes. For each conversion it queues again
  it also closes the Issues entry and takes the wrong result out of the figures on the Statistics page.

## [0.13.1] - 2026-12-26

### Highlights
- **The Library follows the location selector.** Choosing another location in 0.13.0 loaded it but left
  the old folders on screen until the page was left and opened again.
- **A locked role says why.** Settings > Storage marks a role that cannot be changed as "locked" and says
  what locks it and what would unlock it.
- **The details show the settings that made the output.** When a later attempt made the file, "Chosen
  settings" shows that attempt's settings and names the search's first choice below them.
- **The warning "Originals are deleted, not kept" can be dismissed** by an Admin. It comes back by itself
  the next time deletion is turned on.

### Upgrade notes
- Nothing to do. All four changes are on the pages; how files are converted, checked, backed up and
  deleted is unchanged.

### Added
- Queue page: the standing warning shown while output handling is "Replace original" with no backup
  folder has a button "I understand, dismiss" for Admins. The dismissal is kept on the server
  (`POST /api/settings/acknowledge-no-backup`), so it holds for every browser and user and across
  restarts, and it is written to the log with the name of who dismissed it. It ends by itself when a
  backup folder is set or replace mode is left, and with a factory reset, so the warning stands again
  the next time originals would be deleted. The confirmation asked when a save turns deletion on is
  unchanged.
- Settings > Storage, Locations: a role set by the container's set-up reads "locked", and the last
  column ("Why this role") says why: a media folder set in the container's settings is locked so the
  library cannot be switched to Storage, where files can be deleted; the storage that holds the backup
  folder, the output folder or both names them with their paths and says which folder to choose
  elsewhere to unlock it. A library chosen in the app says what holds it (a watch folder, queued files)
  while it cannot be switched to Storage. A refused change answers with the same reason.
- A finished job whose output was made on a later attempt records that attempt's setting
  (`detail.used`: encoder, configuration, quality parameter, attempt, the size the retry was sized with,
  and sample scores when that very setting was measured on the samples). The search's first choice
  stays in `detail.prediction`.

### Changed
- Details window, "Chosen settings": shows the settings of the attempt that made the output, with
  "(attempt N)" beside the quality parameter, and one line below that names the search's first choice,
  its sample scores and its prediction. Records written before this version are read from their last
  attempt and its samples; their predicted size is not shown, because it was not recorded.

### Fixed
- Library: choosing another location in the selector did not redraw the list. The page's general redraw
  leaves a page alone while a text box or a selector on it holds the cursor, and the selector holds it
  right after it is used. Opening a folder now draws the Library itself and puts the cursor back.
- Queue page: the link in the "Originals are deleted" warning led to the settings page "Files and
  audio"; the backup folder is on "Common".

## [0.13.0] - 2026-12-26

### Highlights
- **Storage locations with a role each.** The Library page has a location selector at the top left that
  lists every folder mounted into the container. A location is a *media library* (converted, watched,
  health checked, counted; nothing is deleted on request) or *storage* (browsed, downloaded and deleted;
  never scanned or converted). A newly mounted location can only be browsed until an Admin says which it
  is: the app does not guess.
- **Originals can be managed from the app.** Storage is browsed with folder sizes and totals; an Admin
  deletes ticked files after a confirmation that states the count and size. A finished conversion's
  details offer Download original, Restore original and Delete original while its original is in the
  backup folder. Restore copies the original back before anything is removed.
- **Automatic backup clean-up and low space protection**, both off by default: originals the app backed
  up can be deleted a set number of days later, and the queue can hold new files while free space is
  below a limit.
- **Opus audio is no longer turned down for time labels.** The audio check compares the sound itself by
  sample count; a correct re-encode reads 0 ms. Time labels and the track's start against the picture are
  judged on their own. The Audio line in the details says what was really done.
- **Factory reset** (Settings, System): clears what the app has recorded and been told, never a media
  file, a backup or an output.
- **Library and Statistics.** Select-all box, the open folder is read again every 5 seconds, "Add
  selected" skips a file that is gone, the ring legends show file counts ("27% (7,564)"), and an encode's
  progress is counted in video frames.

### Upgrade notes
- **This is the first version that deletes files on request or by age.** Deleting is for Admins, asks
  first, and stays inside locations with the role Storage and the backup folder. The automatic clean-up
  is off until a number of days is set under Settings > Storage, and it asks before it is turned on.
- **Nothing changes for an existing setup by itself.** The media folders named in `VC_MEDIA_ROOTS` are
  media libraries and the mount that holds the output folder or the backup folder is storage, both
  without a choice to make. Any further mount shows a notice to Admins until its role is chosen.
- **To add a location**, add one more line under `volumes:` in the container's configuration and redeploy.
- "Analysis record" is now called **Files already processed** and "Learned data" **Learned quality
  settings**. Nothing about either has changed but the name.
- The "Space saved" panel is gone from the History page; the Statistics page has the same figures.
- Originals backed up by 0.11.0 and 0.12.0 are noted from the history at the first start, so they can be
  restored, deleted and cleaned up like new ones. A backup whose history entry was cleared before the
  update is not known to the app: it is never cleaned up by age and can be deleted in the storage browser.

### Added
- **Storage locations** (`vc/locations.py`, `GET`/`PUT /api/locations`, Settings > Storage). Locations
  are the media folders of `VC_MEDIA_ROOTS` and the mount points that hold real storage, without the
  app's data folder. Roles are stored in the database; `config.MEDIA_ROOTS` stays the one list of library
  folders and is changed in place when a role changes. A library location cannot be taken out of the
  library while a watch folder lies in it or its files are queued. A role that is set by itself cannot
  be changed in the app.
- **Location selector on the Library page**, with the role and the free space beside it. In storage the
  list shows every file, each folder with the total below it and the total of the folder shown.
- **Delete in storage** (`POST /api/storage/delete`, Admins). Without `confirm` it answers with the file
  count, the size and what it refuses. Refused: anything outside a storage location, anything that is a
  library folder, lies in one or holds one, the app's own data, the backup or output folder itself, a
  folder holding the temp file of a running job, a file open in the side-by-side player. A link is
  removed as a link and never followed. Folders left empty are removed. Every deletion is logged.
- **Download from storage** (`GET /api/storage/download`, Operators and Admins), sent in pieces with
  Range support, so a broken download goes on where it stopped.
- **A conversion's original** (`GET`/`DELETE /api/jobs/{id}/original`, `POST /api/jobs/{id}/restore`).
  The details window offers the three buttons only while the original is in the backup folder, and says
  when it was deleted or put back; side by side is then off with the reason.
- **Restore original** copies the original from the backup folder to a temp file beside its place,
  checks its size, puts it in place (in one step over the converted file when both have the same name,
  otherwise onto the free name), removes the converted file, and removes the backup last. At every moment
  the original exists whole in the backup folder or in the library. The restored file is noted as
  processed, so a watch folder or a plain add does not convert it again, and its saving is taken out of
  the statistics. Refused, with nothing changed, when the backup or the converted file is not what the
  job left, when the name is taken or when the file is queued.
- **Backup clean-up** (`backup_days`, 0 = never). A table of the originals the app itself moved to the
  backup folder (`backups`) is the only source: a file is deleted only when it is listed there, older
  than the days set, still the same size and time, inside the backup folder or a storage location, and
  its converted file is still in place. Runs hourly. Turning it on or shortening it needs a confirmation
  that says how many originals would go now; a settings import that does so says it in its list.
- **Low space protection** (`min_free_gb`, 0 = no limit). No new file starts while the work folder or,
  by output handling, the media folders and backup folder or the output folder have less free space than
  the limit. The Queue page shows a warning; the queue goes on by itself.
- **Factory reset** (`POST /api/factory-reset`, Admins, the word RESET typed). Clears settings, watch
  folders, queue, history, Test bench results, issues, statistics, the files already processed, the
  library scan, location roles and logs. Two boxes, both ticked: keep user accounts, keep learned quality
  settings (kept without file names). Refused while a file is in work. A file the app converted is still
  recognized by the tag inside it, so none is converted twice.
- **Select-all box** in the Library list's header: every row shown, so with a name filter only the rows
  that match.
- **The open Library folder is read again every 5 seconds** while the page is on screen. Ticks, the name
  filter and the scroll position stay; a ticked file that is gone is unticked. Every folder opened is
  read from the storage.
- **File counts in the Statistics ring legends**, in brackets after the share. With a ring switched to
  size the share is by size and the count is still files.
- **Standing warnings on the Queue page**: originals are being deleted (replace mode with no backup
  folder), the queue is on hold for low space, a new location has no role.

### Changed
- **Audio check by sample count** (`vc/audiocheck.py`). Comparison windows are cut by counting samples,
  not by container time, so the reading is the shift of the sound itself; the limit stays 2 ms. The time
  labels are read from the same decode with the track's start taken out and may differ by up to 10 ms.
  The track's start against the picture is compared in the finished file (2 ms); a failure there puts the
  original track back without a new video encode. The log carries every window's reading.
- **Encode progress and time left are counted in video frames.** ffmpeg's own clock follows the stream
  furthest behind, so a subtitle track with no line yet held the bar at 0%. The same for a repair.
- **The backup folder is read again right before an original is replaced.** A folder set while the file
  was in work is used; a folder named at either moment wins over none.
- "Add selected" and "Check selected" leave out a file that is no longer there, queue the rest and say
  how many were left out. Before, the request stopped at the first missing file.
- The Audio line in a job's details is rewritten after the audio checks, so it no longer says tracks
  were re-encoded when the check turned them down.
- Clearer names: "Files already processed" and "Learned quality settings", each with a line that says
  what it is.

### Removed
- The "Space saved" panel at the top of the History page.

### Fixed
- Lossless tracks turned down for an "offset" of 3 to 4 ms that was a difference between two readings of
  the source's time labels (Matroska blocks that hold several audio frames under one time).
- A track that starts later than the file's first stream read as shifted by that amount in the audio
  check.
- An original deleted although a backup folder had been set while its file was in work.
- An encode's progress bar at 0% with no time left on files with a quiet subtitle track.
- "Add selected" queued only the files before the first one that had been renamed or removed.

## [0.12.0] - 2026-12-26

### Highlights
- **Replace mode never takes another file's name, and never replaces without its backup.** A file whose
  output name belongs to a different file (an MP4 beside an MKV of the same name) now fails with an entry
  on the Issues page instead of overwriting that file. The backup folder and the output folder are checked
  when they are saved and again before every file; a folder that is missing, not writable or not on
  mounted storage stops the file with its original untouched. An existing backup is never overwritten.
- **Statistics: every ring opens a list of its files.** A slice, a legend row, a reason bar or "could not
  be read" opens a list with a search field and filters; a file in it opens a panel with everything the
  app holds about it, and buttons to convert or health-check it.
- **Pages in the Rundown and the History**, 10 to 200 entries per page, read page by page from the server.
- **A folder picker** for the output and backup folder, and a **fixed header** in the details window with
  the file name, View side by side and Close.
- **Safer defaults.** Sources are health-checked before converting (Quick) unless the setting was saved
  otherwise, and choosing Replace original with no backup folder asks for confirmation.
- **Development mode** (Settings, System; off by default) shows or hides the Test bench tab and the
  Library's Import list. The side-by-side player no longer stops when the seeker is used quickly.

### Upgrade notes
- **The health check before converting now defaults to Quick.** An install that never saved this setting
  changes from Off to Quick with this version: every file is read once before its search. A saved value
  stays as it is.
- **The backup folder must exist** and must lie on storage mounted into the container. Until it does, a
  file in replace mode stops with a message and its original stays in place. The output folder may still
  be created by the app, below a folder that is on mounted storage.
- **The Test bench tab is hidden** until Development mode is switched on (Settings, System). Tests,
  results and running tests are kept.
- Backups and outputs are now placed by the file's path below its media folder. Before, the path was
  taken from the folder that was queued, so the same file could land in different places.

### Added
- **Name conflicts fail instead of overwriting** (`pipeline._check_places`, issue kind `name_conflict`,
  "Output name taken"). The output is always `<name>.mkv`. When that name belongs to another file, or an
  earlier job in the queue is producing it, the job fails before any work is done and again right before
  the move, the Issues page lists it, and the message says nothing was overwritten. The file's own
  earlier output is not a conflict. The temporary file carries the job's number, so two sources with the
  same name never share one.
- **Folder checks** (`vc/folders.py`): a full path; exists (the backup folder) or can be created below
  an existing folder (the output folder); writable; not a media folder and not a folder that holds one;
  inside a container, not on the container's own filesystem. `PUT /api/settings` answers 400 and saves
  nothing when a folder fails; the same check runs before each file. The image sets `VC_CONTAINER=1`. A failure of the setup is not
  written to the record of analyzed files, so the file is picked up again once the folder is right.
- **Backups are never overwritten**: a second backup of the same path is stored as "Name (2).ext". If
  the swap fails after the original was moved to the backup folder, the original is moved back.
- **Scans leave out the backup and output folders** when they lie inside a media or watched folder
  (`scanner.kept_out`), so backups are not queued as new files and do not count in the Statistics.
- **Clear output-folder marks** (Settings, System; `POST /api/ledger/clear?outcome=copies`). In
  output-folder mode a converted source is marked as done although it is still in place. The button
  clears those marks so the files can be converted again after a switch to Replace original. It is shown
  when such marks exist; the text under Output handling explains it.
- **Created folders match the library**: a folder the app creates for a backup or an output takes the
  permissions and owner of the matching folder in the library (`folders.make`). A refused change is not
  an error (datasets with access lists).
- **Confirmation before originals would be deleted.** Switching to Replace original with an empty backup
  folder, or clearing the backup folder while Replace original is on, asks first. The server refuses that
  save with 409 unless the confirmation comes with it (`confirm_no_backup`). A settings import that leads
  there says so in its list of changes.
- **Folder picker** (`GET /api/folders`, admins): Browse beside the output and the backup folder opens a
  list of folder names, starting from the storage mounted into the container. It lists folders only,
  never files, hidden folders or links that lead elsewhere, and says why a folder cannot be used. It
  does not create folders.
- **Fixed header in windows**: the details of a job, the Library's analysis window and the folder picker
  keep their title and buttons in view while the rest scrolls. A long name is cut with its full text on
  hover; on a narrow screen the buttons move below the name.
- **Pages in the Rundown and the History** (`GET /api/jobs?paged=1&limit=&offset=`, which answers with
  the total): 10, 25, 50, 100, 150 or 200 entries per page, remembered in the browser, with the total and
  the place in the list in view. Only the page in view is read every two seconds. Before, both lists
  showed the first 200 entries and nothing said so.
- **Development mode** (`dev_mode`, admins): off by default. While off, the Test bench tab, the Library's
  Import list and "Test selected folders" are hidden.
- **File list behind the Statistics rings** (`vc/files.py`; `GET /api/library/files`,
  `/api/library/choices`, `/api/library/file/{key}`, `POST /api/library/file/{key}/convert` and
  `/check`).
  - The list: file name, directory, status and size, with codec, resolution, dynamic range and audio on a
    wide screen; search in name or directory; filters for library folder, status, reason, codec,
    container, resolution, dynamic range, audio and health check; sortable columns; 100 files per page.
    Filters, sorting, the page and the open file are part of the address, so Back and reload keep them.
  - The panel: where the file stands now and why, what the library scan read from its header, every
    conversion and health check with a link to its full details, and its entries on the Issues page.
    Test bench results are not shown there.
  - **Convert** and **Health check** in the panel (operators and admins). Convert says before it queues
    whether the original will be replaced, where its backup goes, or that the original is deleted.
    Health check queues a quick check without repair.
  - The rings and the list read one shared reading of the library (`catalog.shared`, kept for 60
    seconds), so a slice and its list give the same count. A file is named by a key from that reading;
    no request carries a path.
- **How long the library scan took**: in the log ("Library scan finished in ...") and beside "Last
  library scan" on the Statistics page.

### Changed
- **Source check default**: `source_check` is `quick` (was `off`). See the upgrade notes.
- **Backup and output paths** are built from the file's path below its media folder
  (`folders.below_media`); with several media folders the folder's name comes first.
- **Statistics**: a share that is not the whole reads ">99%" instead of "100%"; the Conversions ring
  says that it counts the record of analyzed files and is not changed by Reset counters; "Space saved by
  folder" takes the full row; the Health checks ring counts each file once, by its latest check.
- The Rundown's numbers count through the whole list, not the page.
- A setting the server refuses goes back to its stored value on the page.

### Fixed
- **Player: quick seeking no longer ends playback.** A request for a stream or a still that was
  overtaken by a newer one took its own cancellation for a failed start, logged a warning and started
  another way, which stopped the newer stream ("The stream stopped. Press Play to go on from here.").
  An overtaken request now ends quietly (409 "overtaken") without a warning.
- Two indexes (`jobs.output_path`, `outcomes.path`) for the file panel's lookups; an existing database
  gets them when it is opened.

### Tests
- New test files, one per subject: `test_name_conflict.py`, `test_backup_and_output_folders.py`,
  `test_scan_leaves_out_app_folders.py`, `test_forget_output_folder_marks.py`,
  `test_created_folder_permissions.py`, `test_folder_picker.py`, `test_replace_without_backup_asks.py`,
  `test_player_quick_seeks.py`, `test_job_list_pages.py`, `test_development_mode.py`, `test_file_list.py`.
- Changed to follow this version, with no expectation loosened: the leftover temporary file's name in
  `test_units.py`; the stand-in job in `test_player_files.py`; `test_import_list.py` (a media folder as
  output folder is refused on save); the backup folder is created first in `test_health.py`; the old
  database in `test_statistics_by_folder.py` drops the new index with its column.
- `test_health.py`: the damaged-source test now runs twice, with the Quick check (the damage is found
  before the search) and with the check off (the decoder finds it during the conversion, as before).
- `test_health.py`: two findings at the same position can come in either order (it failed about one run
  in four); the check now looks for the finding instead of taking the first.

## [0.11.0] - 2026-12-25

### Highlights
- **Statistics page with rings.** The page opens on a wall of rings for the whole library: what has been
  converted, kept, failed or not looked at yet, health checks, codecs, containers, resolutions, dynamic
  range and audio, beside the space saved in total and by folder. Pick one library folder, and count by
  files or by size. The earlier tables are still there, folded away below.
- **Verification of episodes scores fewer frames.** A long file is scored at the widest spacing that
  still scores 5,000 frames (10,000 before), so a file of 21 to 42 minutes at 24 frames per second moves
  from every 3rd frame to every 6th, and one of 42 to 84 minutes from every 6th to every 12th. A close
  result is still scored again at every 3rd frame.
- **A file that cannot save enough stops sooner.** When extra samples show that a setting misses the
  quality target, and the saving predicted at that setting is already below the minimum, the original is
  kept there instead of sampling further settings that are all larger.
- The side-by-side player's **seeker works while the file plays**, and a file standing in line says
  **Waiting** in every list instead of showing the step it finished last.
- The automated checks now run on **the same ffmpeg build the image encodes with**. That showed two
  faults that only exist with that build, both fixed: a re-encoded audio track was measured twice, and
  the repair of a transport stream file (.ts, .m2ts) always failed its packet check.

### Added
- **Statistics: the library as rings.** (`vc/catalog.py`, `GET /api/statistics?folder=`)
  - A bar at the top: the library folder (all folders, or one folder directly below a media folder),
    counting by files or by size, the number and size of video files, when the library was last
    scanned, and **Scan now** (operators and admins).
  - A wall of equal cards: Conversions (not looked at yet, kept as is, converted, waiting, failed),
    Health checks, Space saved (with the counters' reset), Codecs, Containers, Resolutions, Dynamic
    range, Audio, and Space saved by folder. A ring names its four largest parts and sums the rest as
    "Other"; a part keeps its colour whichever folder or count is chosen. A share under 1% reads "<1%".
    Hovering a part gives its files, size and share.
  - Below: space saved per day beside the reasons files were kept or failed, then two folds with the
    tables of earlier versions ("Tables behind the rings") and the encoders used.
  - The rings read the catalog of file headers that the Test bench scan already kept. No video file is
    opened to draw the page.
- **Library scan.** The catalog is filled by a scan of every media folder: once a day, starting five
  minutes after the app has started, and on **Scan now**. It reads the header of new and changed files
  only. A media folder that is missing, or lists no video file while files of it are known (a dataset
  that is not mounted), is left out of that scan so its files are not forgotten; the page and the log
  say so. A converted file's entry is read again when its conversion finishes.
- Finished conversions and health checks are stored with their file's path (`outcomes.path`), so the
  figures can be narrowed to a folder. Results from earlier versions have no path and count under the
  folder they were queued from. An existing database is upgraded when it is opened.
- A job that waits for the encoder again after a quality miss says so: "Waiting to encode again (attempt
  2, after a quality miss)", in the Queue, History and Test bench lists and in the details.
- Arrow keys on the player's seeker move 5 seconds.

### Changed
- **Frames scored on a long file** (`quality.MIN_SCORED` 10,000 to 5,000). Measured on the owner's
  RTX 3050 against every frame, with 5,100 to 6,500 frames scored at every 6th or 12th frame: the 1%
  low read +0.110, +0.054 and -0.076 (three files), inside the 0.2 within which a result is scored
  again at every 3rd frame. In the owner's sample of 24 files on 0.10.0, verification took 272 of 314
  minutes; the calculated effect of this change on that run is 272 to about 164 minutes (an estimate,
  not a measurement). The rule that a result at every 3rd frame is final keeps its own 10,000 frames
  (`quality.FINAL_SCORED`): it was confirmed with 13,000 frames and more.
- **Extra samples end early for a conversion** (`pipeline._extra_samples`). After a round that misses,
  the saving is predicted at the setting that just missed. Every setting that could still pass is
  larger, so when that prediction is already below the minimum saving the file is kept with the reason
  and both figures in its details. A test from the Test bench or an import list goes on as before,
  because it is run to see the result.
- The Statistics page fetches its figures with the chosen folder; `by_folder` in the answer always
  covers every folder.

### Fixed
- **Player: dragging the seeker while playing** jumped back to where it was. The playing picture wrote
  its position into the seeker during the drag. A held seeker now decides the position until it is let
  go, and one stream is started per drag. Seeking while paused already worked.
- **Lists showed a waiting file as "Verify 100%" or "Sample 20%".** The short record used by the Queue,
  History and Test bench lists left out that the file was standing in line (display only; the "In line"
  panel was right). Present since the lines came in 0.7.0.
- **Re-encoded audio was measured twice** (since 0.10.0, only with the ffmpeg build in the image). The
  option that keeps picture times, `-enc_time_base demux`, also reached the audio encoder there. Audio
  packet times were rounded to the millisecond, so the track no longer matched the one measured before
  the encode and was measured again on the output. The result was still checked and still right; the
  time saved by measuring first was lost. The option now names the video stream (`-enc_time_base:v`).
  Audio that is copied, the default, was never affected.
- **Repairing a transport stream file always failed its "Packets" check** (only with the ffmpeg build in
  the image). That ffprobe lists each stream of a file with programs twice, and the count took them for
  four streams against two in the repaired file. The original was kept each time, so no file was
  harmed. A stream is now counted once.

### Checks
- The checks run with the two ffmpeg builds of the image: the Jellyfin build 8.1.3-2 for encoding and
  probing, and a static build for scoring and the audio check. Both are fetched by a fixed address with
  a checksum. The static build is the last build of November 2026, which its publisher keeps (daily
  builds are deleted after about two weeks; 0.9.0 and 0.10.0 were pinned to one that expires in early
  January 2027).
- Three test files were adjusted to hold under both builds, none was weakened: the lossless test tone
  is written at FLAC compression level 0 (the two builds wrote it either side of the 120 kb/s below
  which a track is left alone), and the colour labels of a generated file go in through the encoder's
  own options (given as ffmpeg options on a generated picture, which carries no labels of its own, the
  Jellyfin build does not write primaries and transfer; a conversion of a labelled source keeps its
  labels with both builds, checked by hand).
- New: `tests/test_library_rings.py`, `tests/test_library_scan.py`, `tests/test_statistics_by_folder.py`,
  `tests/test_waiting_status.py`; more cases in `tests/test_margin_and_extra_samples.py`,
  `tests/test_verification_passes.py` and `tests/test_health.py`.

### Known limits
- Not run on the owner's server: the library scan on a real library (how long the first scan takes,
  and the daily scan beside an encode), the new spacing rule on real files, and the early end of extra
  samples on a real file.
- The Statistics page and the seeker were checked in Chromium only, the seeker not on a touch screen.
- Until the first scan has finished, the rings say "Scan the library to fill this". A catalog kept by
  the Test bench from an earlier version shows at once, with "Last library scan: before this update".
- "Not looked at yet" counts files with no entry in the record of analyzed files; a file whose entry
  was cleared counts there again.

## [0.10.0] - 2026-12-25

### Highlights
- **Side-by-side player**: the details of a finished conversion, or of a test that kept its output, have a
  button "View side by side". It plays the original against the optimized file with a divider to drag
  between the two, one seeker for both, and the exact frame of each file at full resolution whenever it
  is paused. The three lowest-scoring moments are marked on the seeker and have a button each.
- **Variable frame rate files keep their picture times.** An encode used to round every picture's time
  to the grid of the labelled frame rate, which moved pictures by up to 21 ms and put some on the same
  time as the one before. Files with a constant frame rate were never affected and come out unchanged.
- Verification has a new check, **frame times**: every picture of the output must lie within 3 ms of
  its time in the source. It would have caught the fault above.
- **Learned from earlier files** moved from Statistics to Settings > System, closed until opened, and
  **Reset learned data** asks twice before it clears.

### Added
- **Side-by-side player** (operators and admins; `#compare/<job>`, opened from the details window).
  - While playing, one stream from the server holds the original in its upper half and the optimized
    file in its lower half, each at most 1920x1080, H.264 at about 20 Mb/s, and the page draws the two
    halves over each other with the divider between. Paused, the page fetches the exact picture of both
    files as PNG at full resolution and marks them "Exact frame" once both have arrived.
  - Controls: Play and Pause, 10 seconds back and forward, one frame back and forward (also `,` and
    `.`), the seeker with the lowest-scoring moments marked 1 to 3, sound from the original or the
    optimized file or off (stereo), Fit or 1:1 (at 1:1 the picture is dragged about), full screen. The
    divider is dragged or moved with the arrow keys. Space plays and pauses.
  - The button is shown where both files still exist and are unchanged: a conversion into the output
    folder, a conversion that replaced the original with a backup folder set, and a full test from an
    import list that kept its output. It is greyed out, with the reason beside it, where the original was
    not kept, a test made no full encode or deleted its output, or a file is gone or changed. Skipped,
    failed and cancelled jobs and health checks have no button. A conversion now records where the
    original went (`detail.original`); a file that was replaced by an earlier version is greyed out.
  - One player at a time for the whole app. Opening it in a second window takes it over, and the first
    window says so and offers to take it back. The server's ffmpeg process ends when the page lets go of
    the stream, after 60 seconds in which the stream is not read, and when the app stops. The player
    works inside the Max CPU usage limit and never takes a job's place in line.
  - Requests name a job and never a path. The two files come from the job's record and are checked on
    every request: inside the library, the output folder or the backup folder, regular files, sizes as
    the job recorded them.
  - With an NVIDIA GPU and GPU decoding on, the stream is decoded, scaled and encoded on the GPU after a
    self-test of that exact command; a file whose stream does not start that way uses the CPU, with the
    reason in the log. Not yet run on a GPU (see Known limits).
  - An output made by an earlier version from a variable frame rate source has rounded picture times.
    The player notices the different spacing and says "Frames may be one apart in this file".
- Verification check **frame times**, from listings every full encode already wrote: the output's
  picture times against the source's, each counted from its file's first picture. Above 3 ms the
  conversion fails and the original is kept. Where the listings cannot be paired (no listing, or a source
  whose packets are not one picture each) the check says "not measured" and does not fail. The figure is
  in the details and the export (`detail.frame_times`).

### Changed
- "Learned from earlier files" is on Settings > System, in a section that is closed until opened, with
  its reset inside. The Statistics page no longer shows it. **Reset learned data** asks twice, in the
  app's own windows: the second says that learning starts from scratch and that it cannot be undone
  from the app. Nothing else changes: counters, the analysis record and converted files are untouched.
- The details window opens at its top (it could open scrolled to its end).

### Fixed
- Full encodes pass `-enc_time_base demux`, so each picture keeps the time it has in the source instead
  of the nearest point on the grid of the labelled frame rate. Measured before the fix on three
  variable frame rate test files: pictures up to 12.6, 17.0 and 21.0 ms from their time, and 77 and 191
  of 720 pictures sharing a time with the one before. After it: at most 0.5 ms, none shared. Constant
  frame rate files give the same packets as before. Quality scores and the settings chosen were never
  affected, because scoring pairs pictures by their order.

### Known limits
- Nothing in this version has run on a GPU. For the frame time fix that means NVENC is expected to
  behave like the CPU encoder (the rounding happened before any encoder) but is not confirmed; convert
  one variable frame rate file and look for a passed "frame times" check.
- The player was run with the CPU path only, on small synthetic files, in Chromium. Not run: the GPU
  path, real 4K files (start time, speed while playing, the time to an exact frame), playing beside
  running jobs, Safari and Firefox, full screen, and playing through a reverse proxy or tunnel.
- Files with a variable frame rate that an earlier version converted keep their rounded picture times
  until they are converted again, and so do kept outputs of an import list run on 0.9.0.
- The frame number the player shows is the time multiplied by the frame rate: exact for a constant
  frame rate, marked "about" for a variable one. A lowest-scoring moment of a variable frame rate file
  is placed by its time, which is approximate there (as in 0.9.0).
- Pictures are drawn with square pixels: an anamorphic file looks narrower or wider than in a player
  that applies its aspect ratio. Both sides are affected the same way.

## [0.9.0] - 2026-12-25

### Highlights
- **Import list** on the Library page: paste a list of files and each one is encoded and verified as a
  full test, with the verified output kept in the output folder under the list's name, for checking by
  hand. Originals, the record of analyzed files and Statistics are not touched.
- Every verified file now lists its **three lowest-scoring moments** with their time in the file, at
  least ten seconds apart: where to look first when an output is checked by eye.
- The verification progress bar and clock **count frames, not time**. A 29.97 fps file no longer shows
  100% for the last sixth of its verification, and a pass at every 12th frame no longer stops near 25%.
- Verification of long files does less repeated work: a second pass follows an every-6th or every-12th
  pass only within 0.2 of a limit (was 0.3), and a result at every 3rd frame that scored 10,000 frames or
  more stands without an every-frame pass. Rests on five whole files scored on every frame with NVENC.
- Quality scoring leaves **4 threads** to the encoder instead of 8 while encodes keep their frames on the
  GPU, and 8 while an encode handles its frames on the CPU. Measured with 4: a 2160p encode at 73 frames
  per second with the encoder 99.9% busy.
- Smaller: Max CPU usage saves once when the value stops changing, and the graph's hover box lists CPU,
  GPU, GPU decoder, GPU encoder.

### Added
- **Import list** (Library page, admins only). The button opens the same dialog as Test bench > Import
  profile; a list is a test profile (docs/test-profiles.md). From the Library the outputs are kept whether
  or not the text says so. In a profile's text the same is asked for with `"keep": true`, which needs
  `"depth": "full"`.
  - A kept output goes to `<output folder>/<list name>/<the file's folders in the library>/<name>.mkv`,
    with one more folder per run label when the list has several runs. The list's name and run labels are
    made safe as folder names, and the place is checked to lie inside the output folder and not on the
    source. An output of the same name from an earlier import of the list is replaced.
  - The preview names the folder, refuses an output folder that does not exist, cannot be written to, or
    is the library or above it, and warns when less space is free than the sources' total size. A kept
    test checks the folder again before it starts work.
  - A kept test is encoded with the real bitrate maximum, as a conversion would encode it, not in the
    Test bench's measuring mode. Its sample trials use the same limit.
  - A test does not stop where a conversion would have left a file alone (saving under the minimum, or
    an output not smaller than the source). Such an output is kept too and marked in the job's result
    ("A conversion would have ...").
  - Only an output that passed verification is kept. A test that fails keeps nothing.
- **Lowest-scoring moments.** After the whole-file quality check the three lowest-scoring frames of the
  pass that decided are recorded: time in the file, frame number and VMAF, each at least ten seconds from
  the others. Shown in the file's details and carried in the Test bench export and the log export
  (`detail.lowest_moments`). After a spaced pass these are the lowest of the frames scored, and the
  details say so. Times are the frame number over the measured frame rate: exact for a constant frame
  rate, approximate for a variable one.
- The Test bench export marks a profile whose outputs were kept (`profiles[].keep`), and the CPU limit in
  the log export states the reserve in force beside a CPU encode (`cpu_limit.reserve_cpu_encode`).

### Changed
- **Second verification pass only within 0.2 of a limit** after a pass at every 6th or 12th frame (was
  0.3). Data: five whole files from the test server scored on every frame (NVENC on an RTX 3050, 1080p
  and 2160p, 39,225 to 179,239 frames). Against every frame the 1% low read within 0.110 at every 6th
  frame and within 0.114 at every 12th, the mean within 0.027, and pass or fail was the same at every
  spacing on all five. Of 40 whole-file results recorded so far, 9 lay within 0.3 of a limit and 4
  within 0.2.
- **No every-frame pass on long files.** When the pass at every 3rd frame scored 10,000 frames or more,
  its result stands. On the same five files every 3rd frame read the 1% low within 0.034 of every frame,
  and within 0.017 on the four files where it scored 20,000 frames or more. On a 124-minute 2160p film
  the every-frame pass took about two hours to move the 1% low from 92.136 to 92.119. A file where every
  3rd frame scores fewer than 10,000 frames (under about 30,000 frames) keeps the every-frame pass
  within 0.2 of a limit. The cost of both changes: a file within about 0.1 of a limit can be judged the
  other way.
- **Scoring reserve 4** (hidden setting `cpu_scoring_reserve`, was 8). Measured on the test server at
  28 of 72 threads with encodes keeping their frames on the GPU: a 2160p encode ran at 73 frames per
  second with the encoder 99.9% busy beside searches; 2160p sample searches finished about 15% sooner
  than with 8, in a comparison that was not a clean one; 1080p showed no difference. Nothing has been
  measured with fewer than 8 for an encode that decodes or converts its frames on the CPU (no NVIDIA
  card, a failed self-test, a file that fell back, a CPU encoder), so scoring that starts while such an
  encode runs keeps 8 free. A scoring process keeps the CPUs it started with.
- The stored value of the reserve is not changed by the upgrade: a server that never set it gets 4,
  one that set it keeps its value.

### Fixed
- **Verification progress.** Scoring gives every frame it writes 40 ms, whatever the file's frame rate,
  and a spaced pass writes only the frames it keeps; the bar read that time against the file's length. A
  29.97 fps file showed 100% from 83% of its frames on, a 59.94 fps file from 42%, a 23.976 fps file
  ended at 96% (all since 0.1), and passes at every 6th and 12th frame ended near 50% and 25% (since
  0.8.0). The bar and the position clock now count the frames written against the number the pass will
  write. Nothing was wrong with the verification itself.
- **Max CPU usage** saved and logged every step of the field's arrows (15 times in 8 seconds on the
  test server). It now saves once, when the value has stood still for a moment.
- The hover box of the Queue page graph lists CPU, GPU, GPU decoder, GPU encoder, the order of the bars
  above it. Colours and line styles are unchanged.

### Checks
- The automated checks use a dated ffmpeg build with a checksum instead of the newest one. The newest
  build of 2026-12-25 carries x265 4.4, which failed one test without any change to the code
  (docs/testing.md). The image is not affected: it encodes with the Jellyfin build.

### Known limits
- Nothing in this version has run on a GPU before release. The kept-output path, the lowest moments and
  the progress fix are tested with CPU encoders and stand-in programs; the reserve of 8 beside a CPU
  encode is a carried-over value, not a measured one.
- The margins rest on five files of one library. A file within about 0.1 of a limit can be judged the
  other way than every frame would judge it.
- The lowest moments of a spaced pass are the lowest of the frames scored; a single bad frame between
  them is not seen. For a variable frame rate the times are approximate.

## [0.8.0] - 2026-12-24

### Highlights
- **Max CPU usage** in Settings: a percentage of the machine's threads that all video work stays within
  (39% of 72 threads shows as "28 of 72 threads"). Work is pinned to whole cores spread over the sockets,
  and quality scoring keeps 8 threads free for the encoder. The web pages are not limited.
- **Pause** on every running file's card, beside Cancel and Details: it freezes that file's work where it
  is, and Resume continues it. "Pause queue" still only stops new files from starting.
- Verification of long files is several times faster: frames are picked on the GPU before they are copied
  to memory, and a long file is scored at every 12th, 6th or 3rd frame, the widest that still scores
  10,000 frames. A close result is scored again more densely. Measured on an RTX 3050 on 40 seconds of a
  4K film: 17.7 s against 60.6 s, with identical scores on the frames both scored.
- Settings has a side menu: a short Common page first, then Quality details, Files and audio, Hardware,
  Users and System, each with its own address and a count of values that differ from the defaults.
- Test bench: **Import profile** takes a pasted test profile (goal, files, settings, several named runs),
  shows what it would do and queues it on confirmation. See docs/test-profiles.md.
- Clean-up: three retired settings, the Test bench comparison option and the unused HDR and Dolby Vision
  conversion code and its three tools are removed. HDR files are still detected and left untouched.

### Added
- **Max CPU usage** (Settings, Common). 100 means no limit, which is the default. The number of threads
  is shown beside the field. Every process started for video work (probe, samples, encode, scoring, audio
  and health checks) is pinned to that many CPUs: whole cores with both of their threads, alternating
  between the sockets. The quality measure is told the same number of threads. Reason for the design:
  on the test server (72 threads) libvmaf started 72 threads under a Docker limit of 28, used the
  container's time quota up and stalled everything in it, the encode included: the same 1080p file
  encoded at 68 frames per second beside a search and at 192 without one.
- **Threads kept free for the encoder.** Scoring and sample trials use the limit minus a reserve (hidden
  setting `cpu_scoring_reserve`, default 8, never more than a third of the limit); when a search and a
  verification score at the same time they share that number. The encode and the audio work may use every
  CPU inside the limit. The 8 is a starting value, not a measured one.
- **A lower container limit is reported.** When the container's own CPU quota (cgroup `cpu.max`) is lower
  than the limit set here, the lower one is used and every settings page says so. Recommended: set the
  limit in Settings and remove the Docker limit or set it no lower.
- **Pause and Resume for one file.** The file's processes are stopped in place (SIGSTOP) and continued
  (SIGCONT); a paused file keeps its place and its GPU memory. The stall guard and the step timeouts do
  not count paused time, the step record carries `paused_seconds`, and speed figures leave the pause out.
  Cancel works on a paused file. The header shows "N encodes, M paused". Operators and admins can pause.
- **Verification by spacing** ("Automatic", the new default of Verification coverage). A file under ten
  minutes is scored on every frame. A longer one is scored at the widest of every 12th, 6th or 3rd frame
  that still scores at least 10,000 frames. A result within 0.3 of a limit is scored again at every 3rd
  frame, and one within 0.2 of a limit at every frame, which decides. At spacing 6 and 12 the app keeps
  groups of three neighbouring frames and scores the middle one, so each scored frame is measured with
  its true neighbours; the scores equal the every-frame scores of the same frames exactly (tested here on
  the CPU). The kept groups shift through the file so no fixed pattern in the source lines up with them.
- **Frames picked on the GPU.** Where the start-up self-test passes, the source and the output are decoded
  on the GPU, the frames to score are picked there and only those are copied to memory. If that command
  fails for a file, the frames are picked after decoding, as before, and the job says why.
- **Encode frames kept on the GPU.** Where a second self-test passes (identical pictures to the present
  path, per source bit depth, and a real encode), decoded frames go to NVENC without a copy through
  memory. A file whose encode fails that way is encoded once more through memory and the job records it
  (`detail.decode.encode_frames`). Sample trials keep the present path.
- **Test profiles** (Test bench, Import profile, admins only). A profile is a JSON text with a name, a
  goal, the depth, settings for its tests, up to 8 named runs of the same files with different settings,
  and media by path, by the number of an earlier test, or by traits. The preview lists the files found,
  what is missing or left out, and the settings that differ from the saved ones; nothing is queued before
  Queue is pressed. A profile cannot change saved settings, can set only an allowed list of settings,
  cannot name files outside the media folders and can lower the CPU limit but not raise it. Name, goal and
  run label are stored with each test and written to the export. Format: docs/test-profiles.md.
- **Skip of unlabelled wide colour.** 10-bit 2160p video labelled BT.2020 whose transfer curve is not
  labelled is left untouched with that reason: it is probably HDR with a label missing. Files without any
  colour label are treated as SDR as before (the owner looked through such files in one library).
- `coverage_check` in a job's details also records what every 6th and every 12th frame would have given
  whenever every frame was scored, besides every 3rd.
- Log export: `system.json` carries the CPU limit, the CPUs in use, the container quota and the result of
  the half-step test. The test export lists the profiles its tests came from.

### Changed
- **Settings page.** A side menu replaces the single long page. Common holds the settings changed most;
  the other pages hold the rest. Each field shows a short description with the full text behind "More".
  Fields that do not apply are hidden (the output folder in replace mode, schedule times while the
  schedule is off). System warnings appear on every settings page. On a narrow screen the menu sits above
  the page.
- **Verification coverage** has two choices: "Automatic: by the file's length" and "Full: every frame".
  "Every 3rd" and "every 5th" are gone; a stored or imported value of either reads as Automatic. In
  Automatic every file of ten minutes or more follows the spacing rule, not only close calls and retries.
- **Extra samples before a long encode** run when the file is 30 minutes or longer and the sample 1% low is
  less than 2.0 above the floor (was 1.0), or the samples missed only the margin. In the 0.7.0 run the
  samples of long files read the 1% low up to 2.12 above the whole file, and four of seven first attempts
  missed the floor.
- **Frame count check.** The output's frame count is held against the frames the encode itself counted,
  so it covers the whole file whatever spacing was scored.
- The image no longer contains `dovi_tool`, `hdr10plus_tool` and MKVToolNix.

### Removed
- Settings `lookahead` (retired in 0.7.0), `sample_method` and `half_steps` (both decided by measurement
  in the 0.6.0 run: one process per trial, half steps wherever the start-up test passes), and the hidden
  settings `hdr_sources` and `dynamic_hdr`. Stored or imported values of them are ignored.
- The Test bench option "compare presets and sample methods". A test profile with several runs replaces it.
- The HDR10, Dolby Vision and HDR10+ conversion code. HDR sources were already skipped; detection and the
  skip stay. If HDR is taken up again it starts from a quality measure that can be trusted for HDR.
- An unused threshold of the animation detector.

### Fixed
- The position clock on a running file's card stayed at 00:00:00 during verification. It now follows
  every step whose progress is a position in the file, and is not shown where it is not.
- Bold text in the changelog on the About page was shown with its asterisks.

### Known limits
- Not run on a GPU before release: frames picked on the GPU with the shifting groups (a simpler form of
  the command was run by hand on an RTX 3050), encode frames kept on the GPU, pausing a GPU encode or
  decode, and H.264 and 10-bit sources on either GPU path. Each GPU path has a self-test and a fallback
  to the method of 0.7.0.
- CPU pinning was tested with stand-in processor layouts. It has not run on a machine with two sockets,
  and the temperature under pinning is not measured.
- The accuracy of spacing 6 and 12 against every frame rests on one public film and on short test clips;
  the margins 0.3 and 0.2 are provisional. Files scored on every frame record all three spacings for that
  comparison.
- A file paused for a long time holds its place in the queue and its temporary files. Do not restart the
  app with files paused: running files start again from analysis after a restart, as before.

## [0.7.0] - 2026-12-23

### Highlights
- The encoder no longer waits for verification. Analysis runs ahead until five files wait to encode, one
  file encodes at a time, up to five finished encodes wait to be verified, and one is verified at a time.
  In the last run on the test server the encoder sat idle for 2.1 of 5.8 hours while files were verified.
- Verification of close calls and retries scores every 3rd frame first and every frame only when that
  result is within 0.2 of a limit. Files under ten minutes and the setting "every frame" are unchanged.
- Re-encoded audio is measured before the video is encoded, so a rejected track no longer costs a finished
  encode its predicted saving, and the full encode is not followed by a second audio pass.
- NVENC preset p5 is the default (measured on an RTX 3050: 1.7 times the encode speed of p7 at about 2%
  more size and the same quality), with p6 and p7 as a choice in Settings.
- Fewer avoidable failures: variable frame rate sources are verified by frame count and duration, samples
  that reach the target but not its margin are encoded and decided on the whole file, long borderline
  files get 25 more samples before the encode, and a track Matroska cannot hold is named, with a setting
  to convert or leave out such tracks.
- Warnings the app has already dealt with stay on the job and off the Issues count; exports now carry the
  processor, the load per step and separate times for audio check and scoring.

### Added
- **Encode and verify queues.** A job passes through analysis and search, the line for the encoder, the
  encode, the line for verification, and verification. Each line holds at most five files and a stage
  pauses while the line after it is full. A file that fails verification goes to the head of the encoder
  line for its retry. The Queue page shows waiting files under "In line" with the reason they wait, and
  each job's details record how long it waited.
- **Pause for space.** Up to seven outputs can exist at once (one encoding, five waiting, one being
  verified). Before an encode starts, the output folder must have room for the predicted size plus 10%
  and 512 MB; otherwise the encode waits while other outputs are still to be verified.
- **Every 3rd frame first.** For a close call (sample 1% low within 1 of the floor), a retry, or samples
  that missed only the margin, on files of ten minutes or more: the whole file is scored on every 3rd
  frame. The result stands when mean and 1% low are both at least 0.2 above their limits, or one is more
  than 0.2 below; otherwise every frame is scored and decides. Whenever every frame is scored, the job
  also records what every 3rd frame would have given (`detail.coverage_check`), to check the 0.2 on real files.
- **Audio check before the encode.** Each track that is to be re-encoded is encoded on its own from the
  source and measured against it before the sample search. A rejected track is set back to "copy" there;
  an accepted track's real size replaces the estimate. The full encode encodes the track again with the
  same settings, both runs list the size and time of every audio packet, and the two lists must be
  identical. If they differ or cannot be read, the track is measured on the output as before.
- **More samples before a long encode.** For files of 30 minutes or more whose samples were a close call
  or missed only the margin, 25 further samples are scored at the chosen level. If they miss, the level is
  lowered by the miss over the file's own slope (up to three rounds) and the saving is predicted again;
  if nothing in reach passes, no long encode is started.
- **Tracks a Matroska file cannot hold.** When the joint copy test fails, each audio, subtitle and
  attachment track is tested alone and the one in the way is named with the reason. Setting "A track MKV
  cannot hold": skip the file (default, as before), convert (an audio track is decoded and packed as
  FLAC, then measured; other kinds cannot be converted), or leave the track out. Nothing is left out or
  converted unless that setting was chosen, and the job says what was done.
- **NVIDIA encoder preset** in Settings: p5 (default), p6, p7. A stored choice is kept on upgrade.
- **Export:** `system.json` in the log export names the processor and its thread count. Each job's
  `detail.timing.steps` lists every step (audio check, search, extra samples, encode, scoring) with start,
  end, seconds and the average CPU, GPU encoder and GPU decoder load while it ran. Each attempt records
  `audio_check_seconds` and `score_seconds` besides `encode_seconds` and `verify_seconds`.
- Every NVIDIA search result records its preset.

### Changed
- **"Jobs at once" is now "Files analyzed at once".** The setting counts files whose settings are being
  searched. One file encodes and one is verified at a time whatever its value. The separate look-ahead
  switch is gone: analysis always runs ahead. Older settings files that contain it still import.
- **Samples that miss only the margin.** When no configuration reaches the target plus the sample margin
  but one reaches the target itself and the 1% floor, the smallest such setting is encoded and the whole
  file decides. Before, the file was given up. The job's details say so.
- **Variable frame rate.** When a source is labelled with one frame rate and averages another, the output
  is held to the decoded frame count and the duration instead of its header rate. Before, such a file
  failed verification although the conversion was correct.
- **Issues list.** A header that disagrees with the decoded video, a corrected bitrate and a stall that
  the second run got past are shown on the job only, as long as the job finishes. They are listed when
  the job fails or is skipped. A bitrate ceiling and a sample-method fallback are listed as before.
- **Header.** The words "On air" are gone; the red dot and the number of encodes stay. Files that only
  wait in a line are not counted as encodes.
- **About page.** The buttons of the Export panel share one column and one size; Refresh and Purge log
  split that width; "Save log limits" sits in the same column, level with the two limit fields.
- **Test bench comparison** compares the selected preset with the other two.
- CI: `actions/setup-python` 7.1.0.

### Fixed
- **A job row could be read half-empty.** The pages, the queue manager and every running job share one
  database connection. A read was finished after the connection's lock had been released, so another
  thread running the same statement at that moment could empty it. The visible effects were a rare
  server error on a page request, or a file that stayed "analyzing" with nothing working on it until the
  next restart. Every read now completes while the lock is held. The fault existed in earlier versions;
  the queues of this version made it more likely, and a test of this release caught it.

### Known limits
- Not run on a GPU before release: the queues under real load, p5 as built-in default, the audio packet
  comparison on real tracks (tested here with Opus and FLAC from synthetic audio), and all of the above
  at 2160p.
- The 0.2 margin of the 3rd-frame-first rule rests on CPU x265 output of public films (1% low within 0.07
  on a whole film, 0.24 at worst on excerpts of three to six minutes). It is not yet measured on NVENC
  output; `detail.coverage_check` collects that from every file scored on every frame.
- Files that wait in a line are started again from analysis if the app restarts. Pause first and let the
  lines empty before an upgrade.
- The two ffmpeg builds in the image follow their publishers' current releases and are not pinned.

## [0.6.0] - 2026-12-22

### Highlights
- The NVENC bitrate ceiling is gone. Every NVENC encode now states an HEVC level and a maximum bitrate,
  because the driver applies a low maximum of its own when none is given (measured on an RTX 3050: about
  20 Mb/s at 2160p whatever the quality level). A ceiling that still appears ends the search at once.
- Quality levels can move in half steps. At start-up the app tests on the real GPU whether half a step
  changes the output and writes the result to the log ("Half steps: possible with ..." or "Half steps:
  NOT possible with ..."); where it does not, whole steps are used.
- New Issues page: files whose result points at something the program should handle better (a bitrate
  ceiling, a header that disagrees with the decoded video, an encoder error, a stalled step). The tab shows
  a red count, entries can be dismissed, and the list exports without file names.
- The search is leaner: each trial is one encode and one scoring run over all samples instead of one of
  each per sample, a step that makes no progress for 10 minutes is stopped and retried once, and progress
  bars follow the real work of each stage.
- Verification compares frame count and frame rate with what the source really decodes to, not with its
  header, and a retry after a near miss is sized to the miss instead of always dropping two steps.
- The first sign-in asks for a user name as well as a password; the name `username` cannot be kept.

### Added
- **Stated maximum bitrate for NVENC** (HEVC and AV1). Pictures up to 1080p: level 4.1, 50 Mb/s. Larger:
  level 5.1, 160 Mb/s; 5.2 (240 Mb/s), 6.1 (480 Mb/s) or 6.2 (800 Mb/s) only when picture size or frame
  rate needs it. High tier, buffer twice the maximum. A frame rate the header overstates (1000 or 60000
  frames per second on some old files) is replaced by a sane one before the level is chosen. Each job's
  details show the level and maximum used. Test bench encodes use 300 Mb/s with an automatic level, so the
  limit cannot shape what is measured there.
- **Half quality steps** for NVENC (HEVC, AV1) and x265. The sample search finds the best whole level as
  before and tries half a step further only when the two trials around it predict a pass. Quick Sync,
  VAAPI and SVT-AV1 take whole levels only. Setting "Half quality steps" (on by default); the test result
  for each encoder is in the log, under Settings > System and in each job's details.
- **Issues page** with the kinds: bitrate ceiling, bitrate mismatch, frame count or rate mismatch, encoder
  error, tool failure, stalled step, sampling method fell back, verification failed, whole-file quality
  miss. One entry per file and kind. An entry leaves when a later run of the file finishes or when an
  Admin or Operator dismisses it; Viewers can read and export. Damaged files and "nothing saved" results
  are not listed.
- **Prominent warnings on a job.** A queue row and the Details dialog show a warning line when the header
  and the decoded video disagree, when the stated bitrate was wrong, or when a step had to be restarted.
- **Stall guard.** An ffmpeg step whose frame count, time and output size do not change for 10 minutes
  (`VC_STALL_SECONDS`) is stopped and run once more; a second stall fails the job with a clear message.
- **Measured bitrates.** A full encode records the output's average and peak video bitrate and counts the
  source's real video bytes. The measured source bitrate is shown beside the stated one, and a difference
  over 10% is reported.
- **Container check at analysis.** Two seconds of the audio, subtitle and attachment tracks are copied
  into a Matroska scratch file first; a track Matroska cannot hold is refused in a second with the tool's
  reason instead of failing after the whole search. A file with no readable picture size is refused too.
- **CPU temperature** on the dashboard, read from the host's sensors when the container can see them.
- **Test bench:** the largest and the highest-bitrate file of each resolution always join the set, and a
  new option "Compare sample methods and presets" searches each file four ways (both sample methods, and
  on NVIDIA the presets p6 and p5 beside p7) and shows size, quality and time side by side.
- **Sign-in:** an optional compose variable `VC_PUBLIC_HOSTS` lists extra host names the app is reached
  under, for reverse proxies that rewrite the Host header.
- **Pinned packages.** `requirements.txt` is generated from `requirements.in` with exact versions and
  checksums, and the image build refuses anything else. Updates arrive as pull requests.

### Changed
- **One encode and one scoring process per trial.** All samples of a trial are decoded, joined with a
  keyframe at each join and encoded by one process, and scored by one process; frame counts on both sides
  must match or the trial is repeated the old way (one process per sample) and the file is listed under
  Issues. Setting "Sample method": Combined (default) or Separate.
- **A bitrate ceiling ends the search** for the file instead of running the remaining configurations.
  The job fails with a message that says a program change is needed, and is listed under Issues.
- **Retry after a quality miss.** If a configuration already measured on the samples covers the miss it
  is used; otherwise the step is the miss divided by the file's own measured slope, rounded up to the
  encoder's step, at most 4. The minimum saving is checked again before the retry is encoded.
- **Encoder errors are reported as errors.** When every configuration fails, the job says the encoder
  failed, keeps the tool's last 15 lines per configuration and the full output, and is listed under
  Issues. It no longer reads as a missed quality target.
- **Frame checks use decoded figures.** Frame count and frame rate are compared with the frames the source
  decoded to during the encode. A header that disagrees is a warning and an Issues entry, not a failure.
- **Bitrate note.** A stated video bitrate is corrected only when it, plus the known audio, exceeds the
  file by more than 1%. Files that really are almost all video no longer get the note.
- **Progress** for sampling, search, encode, verification and health check follows the work done in that
  stage; the search shows which configuration and trial is running and no longer waits at 98%.
- **First sign-in and resets.** The setup step takes a user name and a password. After a reset the
  restored `username` account is temporary: entering the name of an existing account at the setup step
  gives that account the new password and removes the temporary one.
- **Sign-in limits.** Besides the limit per address, an account that fails 10 times in a row from any
  address makes further attempts on it wait (30 seconds doubling to 15 minutes). It is a wait, never a
  lock; signed-in sessions are not affected and the count survives a restart.
- **Cross-site check** compares a request's origin with the address the request was sent to and with
  `VC_PUBLIC_HOSTS`; forwarded-host headers are no longer considered.
- **Page files** are requested with the version in their address and the page itself is always
  rechecked, so an upgrade is never shown with the previous version's script or styles.
- **System panel order:** CPU, memory, CPU temperature, GPU, GPU decoder, GPU encoder, VRAM, GPU
  temperature, then the history graph.
- **Log settings** (size and age limits, current size, purge) moved from Settings to the About page,
  beside the log downloads.
- The custom GPU build of VMAF is no longer pursued: the encoder, not scoring, limits the search.

### Known limits
- Not run on a GPU before release: the level and maximum on NVENC as built here (the values come from
  manual tests on an RTX 3050), half steps, the combined sample method, keyframes at sample joins on
  hardware encoders, AV1 on NVENC, and the CPU temperature on a real host.
- With the combined sample method the 1% low of a sample trial read about 1 point higher than with
  separate processes in a CPU test, because each separate process starts with one weaker frame. The mean
  and the size agreed. The whole-file check is unchanged, so quality is still held; the Test bench
  comparison option measures both methods on real hardware.
- The two ffmpeg builds in the image follow their publishers' current releases and are not pinned.

## [0.5.0] - 2026-12-22

### Highlights
- Sign-in is now required. A new installation has the account `username` with the password `password`
  and asks for a new password at the first sign-in. Three roles: Admin, Operator and Viewer.
- HDR sources (HDR10, HLG, Dolby Vision, HDR10+) are no longer converted, because the quality measure is
  not proven for HDR. They are skipped with that reason and left untouched.
- The quality search is faster: only the asked length of each sample is encoded and scored, each trial
  predicts where the answer lies (about 3 trials per configuration instead of 4 to 5), and the next sample
  is encoded while the previous one is scored.
- The animation detector no longer calls live action animation: thresholds were set from 64 labelled
  files, and above 1080p the picture alone never decides.
- Settings can be imported from an export, with a preview of what would change. The log has size and age
  limits, shows its size, and can be purged.
- The Test bench builds its set from combinations of traits across every file in the chosen folders, and
  a chosen share of the tests runs at full depth.

### Added
- **Sign-in and users.** Passwords are stored as scrypt hashes; a session is a random token of which only
  a hash is stored, in an HttpOnly, SameSite=Strict cookie that lasts 14 days from the last use. Every API
  route needs a session except sign-in and the new `/api/health`. Requests that change something are
  refused when they come from another site. The interactive API documentation pages are no longer served.
- **Roles.** Admin: everything. Operator: add, run, cancel and clear jobs and tests, pause and resume.
  Viewer: read only. Users, settings, watch folders, the analysis record, statistics resets, log purge and
  imports are Admin only. Controls a role cannot use are left out of the page.
- **Users panel** in Settings (Admin): add users, change roles, set a temporary password that must be
  changed at the next sign-in, remove users. The last Admin cannot be removed or demoted. Changing a role
  or password ends that user's sessions.
- **First sign-in.** Until the default password is replaced only the password change works. Passwords
  need at least 8 characters and may not be the default or the user name.
- **Slowed retries.** After 5 failed sign-ins for a name from one address, further attempts wait 30
  seconds, doubling up to 15 minutes; an address is also limited across names.
- **Forgotten password, two ways.** Run `docker exec mediaconverter python -m vc.auth reset-admin`, or add
  `VC_RESET_ADMIN=<any new value, for example today's date>` to the container's environment and restart.
  Either resets the account `username` to the password `password` with a forced change and ends its
  sessions. The environment line acts once per value, so leaving it in place does nothing more.
- **Settings import** on the About page (Admin). The file is checked first and a preview lists each
  setting that would change, watch folders that would be added or updated, and anything left out: values
  this version does not accept, settings it does not have, and folders outside the media folders. Nothing
  changes until it is applied. Users and passwords are never part of an export or an import.
- **Log limits.** New settings: keep at most this many MB (default 100) and this many days (default 30),
  whichever is reached first; 0 turns a limit off. Settings shows the current size, the number of files
  and the oldest entry, with a Purge button that asks before deleting.
- **Test bench.** "Scan folders" reads the header of every video file in the chosen folders and keeps it,
  so a later scan reads only new or changed files. The coverage panel shows what the set would cover
  before anything is queued. A combination is one value each of source codec, resolution, dynamic range,
  bitrate tier, container, origin (original or earlier transcode) and audio kind; every combination gets a
  test before any gets a second. Audio format, channels, bit depth, frame rate, subtitle kind, length and
  a folder name that says animation are balanced inside the set. "Share run at full depth" sends that
  percentage of the set through a whole encode and verification, spread over different combinations.
- **Redacted Test bench export**: file and folder names as codes, no track titles, sizes and durations
  rounded, so results can be kept with the source code.
- **Video bitrate check.** When a file states a video bitrate that its size cannot hold, the bitrate is
  worked out from the file size minus the audio. Job details show both figures.
- **Classifier measurements.** Held-frame share and grain are measured and shown with the flat-area share
  and the rule that decided.
- `AGENTS.md` and `docs/`: requirements, architecture, tuning data, testing and backlog for whoever
  continues development, with anonymized Test bench results.

### Changed
- Samples are still stream-copied from the keyframe before the chosen point, but the frames before that
  point are decoded and dropped (by timestamp, the same way on both sides of the comparison), so the
  pictures compared stay bit-exact. The predicted output size uses the source bytes of the scored span.
- After each trial the search moves to the quality level the scores predict, using 0.31 VMAF and 0.67 of
  the 1% low per step (medians over 429 measured pairs) for the first move and the file's own slope after
  that. The next trial always lies inside the range not yet ruled out, and from the fourth trial on the rest
  is halved, so the result is the same as before. Learned starting points still set the first trial.
- Encoding of sample i+1 overlaps the measurement of sample i. The time split in job details counts each
  side in full, so the two add up to more than the search took.
- Animation is decided at a flat-area share of 0.42 or more for pictures up to 1080p (it was 0.35 at any
  size). Between 0.35 and 0.42 it also needs a quarter of the frames to be held. A folder name that says
  animation lowers the bar; above 1080p it is required.
- The NVENC HEVC configuration "3 B-frames, no temporal AQ" is removed. It won on none of 55 test files.
  Thorough now compares four configurations.
- A picture 3840 wide counts as 2160p whatever its height (3840x1600 was grouped with 1080p). This affects
  Statistics, the learned starting point and Test bench groups.
- Every setting value is checked for type and range before it is saved, from the Settings page and from
  an import alike.
- The log is kept in files of 5 MB, a new one each day, under the size and age limits. It used to be
  capped at 10 MB in total.
- The log export includes at most the newest 25 MB of log and says when older files were left out.
- The container health check uses `/api/health`, which needs no session.
- The Dolby Vision and HDR10+ setting is replaced by a note that HDR sources are skipped.

### Security
Before this release the new sign-in code was reviewed and a local copy was tested: every route without
a session and with each role, session handling, cross-site requests, paths outside the media folders,
hostile file names through conversion, test and health check, the settings import, oversized requests and
password guessing. Changes that came out of it, all in this release:
- Access is decided from the path the router matches.
- A job or test can override only codec, search depth, content type and audio mode, and each value is
  checked like a setting.
- The log export is Admin only.
- Wrong guesses in the password change form are slowed like wrong sign-ins.
- A sign-in name containing a control character matches no account.
- At most four password checks run at once.
- Request bodies over 1 MB, or without a stated length, are refused unread.
- Every response carries a content security policy, `X-Frame-Options: DENY`, `nosniff` and no referrer.
- A link inside the library that points outside the media folders is not listed, queued or converted,
  and a broken link no longer breaks the folder listing.
- A path with a NUL character or an id too large to exist gets a plain refusal instead of a server error.
- Watch folder intervals (1 minute to 30 days) and options are checked like settings.
- A password may not be the words `password` or `username`.

### Removed
- "Show as a table" under the System panel timeline. The Statistics page keeps its tables.
- The Test bench "Files read to choose from" pool: every file in the chosen folders is now considered.

### Fixed
- Cutting samples from MPEG-4 AVI files failed with "Can't write packet with unknown timestamp". Samples
  are now cut with generated timestamps.
- A wrong stated bitrate could predict a 100% saving.

### Not yet tested on real hardware
- The search speed-up on a GPU. On a CPU-only machine the same file's search fell from 208 to 82 seconds
  with the same result; overlapping encode and scoring needs a GPU encoder to show a gain.
- The held-frame and grain measures on real content. Their limits are provisional.

## [0.4.1] - 2026-12-21

### Highlights
- NVENC HEVC output is no longer held to the Main tier bitrate limit, which kept some 2160p files from
  reaching the quality floor at any setting.
- Balanced search depth now compares "3 B-frames" with "no B-frames", the pair that came within 1% of all
  five configurations on a library test set.
- GPU decoding is on by default on NVIDIA.
- Job details show how the quality search time divides between encoding and measurement, and the system
  timeline shows GPU decoder load.
- The changelog on the About page shows the latest version in full and earlier versions as highlights.

### Added
- Quality search time is split into encoding the samples and measuring them, in each job's details (new
  "Time" section) and in the Test bench export (`timing.search_encode_seconds`,
  `timing.search_measure_seconds`, and per configuration). This shows whether the encoder or the
  measurement limits the search.
- GPU decoder load on the system timeline (NVIDIA), as a fourth line beside GPU, GPU encoder and CPU, and
  in the table view. It is dashed so it can be told from the encoder line without relying on colour.
- The search stops for a configuration when the encoder has reached a bitrate ceiling: asking for more
  quality produced an output no larger (within 1%) than an earlier, lower-quality trial. The result says so
  instead of running further trials that cannot change anything.

### Changed
- `hevc_nvenc` encodes with the High tier. With the default Main tier the encoder caps the bitrate at the
  level's limit (25 Mb/s at 2160p24). On a Test bench run, 2160p outputs stopped growing below about q 19
  at 17 to 21 Mb/s whatever the configuration, three files failed the 1% floor and two passed with one
  configuration only. The tier changes the permitted maximum, not the bitrate used: that is still set by
  the quality level. UHD Blu-ray video is High tier, so a player that handles those handles this.
- NVENC HEVC configuration order is now: 3 B-frames, no B-frames, 4 B-frames (each as reference),
  5 B-frames, 3 B-frames without temporal AQ. On 14 library files with all five measured, "no B-frames" was
  the smallest on 7 and the best single choice, and it was last in the old order, so only Thorough tried
  it. The order is the same for animation and live action.
- GPU decoding (NVIDIA) is on by default. It is still used only after its self-test passes. With it the
  damage check during conversion is not available, because a GPU decoder does not report damaged data;
  "Health check before converting" replaces it and stays off by default. An installation where the
  setting was changed by hand keeps its value.
- About page: the latest version's changelog is shown in full. Earlier versions show their highlights and
  expand to the full entry.
- A Test bench job that fails in the search records its search time.

## [0.4.0] - 2026-12-21

Version 0.3.0 was not released on its own. Its changes are part of this release.

### Highlights
- Dolby Vision (profile 8.1) and HDR10+ sources can be converted with the metadata carried across and
  compared with the source. Off by default.
- Source health: damaged sources are detected and left untouched, health checks run from the Library, and
  container faults are repaired by a verified rebuild.
- Statistics page, and a quality search that starts where similar earlier files ended.
- Queue order by expected saving, analysis of the next file during the current encode, GPU decoding.
- System timeline with a scale, time ranges and job stage markers; memory split by this app and ZFS cache.
- About page, settings export and log export with a redacted variant.

### Added
- Source health. Three parts:
  - During every conversion the decoder's messages are collected while the whole source is read. A source
    with damaged picture or sound data is left untouched by default, so the damage is not encoded into a
    new file and the original is not replaced by it (Settings > Quality > Sources with damaged data). The
    job's details list what was found and where in the file.
  - Health checks from the Library: select files or a whole folder and run a quick check (every packet is
    read, about as fast as the disk) or a thorough check (every frame and sample is also decoded on the
    CPU). Each file ends as healthy, repairable, damaged or unreadable, with the faults and their
    positions. Results appear in History and are counted on the Statistics page.
  - Repair, optional with a check. Faults in the container (timestamps, index, structure) are repaired by
    rebuilding the file as MKV without re-encoding. The rebuilt file is accepted only if it has the same
    tracks, the same number of packets in every track and the same duration, and a second check finds
    nothing; otherwise it is discarded and the original stays. Damaged picture or sound data cannot be
    repaired by any tool and is reported as damaged.
  - Optional health check before each conversion (Settings > Hardware and audio, off by default).
- Queue order by expected saving (Settings > Hardware and audio > Queue order, off by default). The queue is
  ranked by each file's size times the share that similar earlier files saved, so the largest savings come
  first. Files the settings would leave untouched go last. Queued files show the expected saving.
- Look-ahead analysis (on by default). The next file's analysis and quality search run while the current
  file encodes and is verified, then it waits its turn for the encoder.
- GPU decoding on NVIDIA (Settings > Hardware and audio, off by default). The GPU decodes the source for
  encodes and for quality measurement. The app first decodes test clips on the CPU and on the GPU with each
  ffmpeg build and uses the GPU only if the pictures are identical bit for bit. A GPU decoder does not
  report damaged data, so the damage check during conversion is not available with it; the check before
  converting covers that.
- System panel timeline: GPU, GPU encoder and CPU load on one chart with a percent scale and a time ruler,
  a choice of the last 2 minutes, 15 minutes, hour or 24 hours, markers where each job stage began, values
  under the pointer, and a table view. History is kept in memory and starts again when the container does.
- Memory bar split into this app, ZFS cache, everything else and free. The "used" figure no longer counts
  the ZFS cache, which the system gives back on demand.
- Dolby Vision and HDR10+ sources can be converted (Settings > Quality > Dolby Vision and HDR10+ sources). Off by
  default and marked experimental. The metadata is read out of the source with `dovi_tool` and
  `hdr10plus_tool`, the picture is encoded as usual, the metadata is put back into the encoded video frame
  for frame, and the file is rebuilt with MKVToolNix using the encoded file's own timestamps. The finished
  file's metadata is then read out again and must match the source exactly (Dolby Vision byte for byte,
  HDR10+ value for value) or the original is kept. Supported: HDR10+, and Dolby Vision profile 8.1, alone
  or together, into HEVC output. Profiles 7 and 5, profile 8.4 and AV1 output are left untouched with the
  reason shown.
- About page: version, license, source repository, included software with the versions detected at run time,
  and this changelog.
- Export settings: every setting and watch folder as one JSON file.
- Export logs: one zip with the application log, the last 500 jobs in full, system details and the settings.
  A redacted variant replaces file and folder names with codes and removes track titles. The same name
  always gets the same code, so a file can still be followed through the log; the codes are keyed per
  installation so they cannot be matched against guessed names.
- Statistics page: files processed, converted, kept and failed, space saved, processing time and average
  quality; space saved per day; breakdowns by source codec, resolution, dynamic range, content type and
  library folder; why files were kept or failed; and the encoders used. "Reset counters" starts the counts
  again from zero. It also restarts the totals on the dashboard. History and the record of analyzed files
  are not affected.
- Learned search start (Settings > Quality, on by default). The app records what each finished file and
  each Test bench file needed, and starts the quality search for a new file at the level similar earlier
  files settled on: same encoder, quality target, source codec, resolution class and dynamic range, and a
  similar bitrate for the picture size. It is used only when at least three earlier files agree. The search
  still measures every file and settles on the same answer as before, so this changes how many trial
  encodes a file takes and not the result. The Statistics page lists what has been learned and has its own
  reset. Nothing leaves the installation.
- Application log: job starts, stages, results and tool error output are written to `logs/mediaconverter.log`
  in the data folder (rotating, five files of 2 MB) and to the container log.

### Changed
- A file being analyzed ahead appears on the Queue page beside the one encoding. Jobs interrupted by a
  container stop return to the queue instead of being marked cancelled.
- Test bench files that the current settings would skip outright (for example Dolby Vision while converting
  it is off) are left out of the set, and the selection message says how many and why.
- The image now includes `dovi_tool`, `hdr10plus_tool` and MKVToolNix.
- The skip message for Dolby Vision and HDR10+ sources names the setting that converts them.
- The `dovi_tool` and `hdr10plus_tool` downloads are checked against pinned SHA-256 sums when the image is built.
- The page header keeps the menu on one line at common window widths.

### Fixed
- Dashboard totals: "converted", "kept" and "failed" were counted from History, so clearing History set
  them to zero while the space recovered stayed. They are now counted from the permanent record, which
  only "Reset counters" on the Statistics page restarts. Earlier results are carried over once at the first
  start of this version.
- Memory use on a ZFS host: the cache was counted as used memory, so the panel showed the machine as
  nearly full.
- An MP4 source whose tracks carry no language failed verification with "audio track differs", because MKV
  records an unset language differently. Both are now read as "no language".
- Test bench selection on a library dominated by one codec picked only that codec: it served the most
  detailed groups holding the most data first, and a mostly-HEVC library has more such groups than a test
  set has places. The set is now balanced on every trait at once, source codec first, then resolution,
  dynamic range, bitrate, earlier transcodes and audio type.
- Work folders and unfinished outputs left by a container restart or crash in the middle of a job are
  removed at the next start. Before, only a job that ended normally cleaned up after itself.

### Removed
- `tools/Scan-MediaLibrary.ps1`, which is no longer needed.

## [0.2.0] - 2026-12-21

### Highlights
- Test bench: measures a varied set of library files without changing anything, with a JSON export.
- System utilization on the dashboard.
- Automatic audio mode with every re-encoded track measured against the source.
- Extended search depth, a choice of verification coverage, a name filter in the Library and an early
  exit for files that cannot save space.

### Added
- Test bench. The app reads a pool of files from the chosen folders, groups them by codec, resolution,
  dynamic range, bitrate tier and original versus earlier transcode, and queues a set that covers every group
  before repeating one. Test jobs run the normal quality search (and, at full depth, the full encode and
  verification) but never replace a source, write to the output folder, or touch the analysis record or the
  savings totals. Results are listed per file and per group, and can be exported as JSON.
- System utilization on the dashboard: CPU and RAM, plus GPU load and VRAM with a two-minute history.
  NVIDIA is read through `nvidia-smi` and also reports encoder load and temperature. AMD is read through sysfs.
  Intel GPU load is not reported.
- Browser tab icon (viewfinder brackets around a record dot).
- Per-job timing: search, encode and verification seconds, and encode speed in frames per second.
- The sample stage now reports progress inside each trial and says whether a sample is being encoded or
  scored. Scoring runs on the CPU, so an idle GPU during this stage is expected and is no longer shown as 0%.
- GPL-3.0 licence.
- Dependabot configuration for GitHub Actions, Python packages and the base image.

- Automatic audio mode. Decided per file: lossless tracks are re-encoded to high-bitrate Opus only when that
  saves at least the audio saving threshold (default 5% of the file); otherwise every track is copied.
  Atmos, DTS:X and already-lossy tracks are always copied. The default mode stays Copy.
- Audio verification. Every re-encoded audio track is measured against the source before the file is kept.
  FLAC must decode to identical samples (MD5 of the decoded PCM). Opus is compared on six 8-second windows,
  channel by channel: a perceptual score from Zimtohrli (approximate MOS, weakest channel must average 4.5
  and no window may fall below 4.0), level within 1 dB, and sync within 2 ms. A track that fails is replaced
  with the original track without re-encoding the video. If the metric is not installed, Opus is not written.
  The thresholds come from measurements on synthetic signals (Opus 160 kb/s stereo scored 4.9, 96 kb/s 4.8,
  48 kb/s 4.3, a channel swap 1.7), not from listening tests.
- Track title and flags (default, forced, commentary and the others a player acts on) are now verified for
  every audio track, and the default flag is written exactly as the source had it.
- Search depth "Extended": 3 configurations on 8 samples. The depth list shows the real number of
  configurations for the encoder in use.
- Library: a filter box narrows the current folder by name as you type.
- Test bench: folders to sample are chosen in Library ("Test selected folders"). Defaults are now 50 files
  from a pool of 1,000.
- Lossless audio tracks whose bitrate the container does not state are measured from three short windows
  before planning, so the audio estimate no longer reads zero for those files.

### Changed
- Settings: "Verify every Nth frame" is now a "Verification coverage" list: Full (every frame),
  Moderate (every 3rd) or Fast (every 5th). The default stays Full.
- Partial verification no longer scores a fixed stride. One frame in every 97 is dropped from both inputs so
  the scored frames move through the encoder's repeating frame pattern instead of landing on the same frame
  types. On a 5 B-frame test encode a fixed every-3rd stride read 0.9 VMAF high; with the drift it read
  within 0.1 of the every-frame result.
- A file whose sample 1%-low VMAF was within 1.0 of the floor is verified on every frame whatever the
  coverage setting, and so is every retry. The search always picks the smallest passing output, so files
  limited by the floor have no margin; files limited by the mean keep the 0.5 sample margin.
- The quality search stops as soon as a setting is below the quality target and already too large to give
  the minimum saving: every setting with more quality is larger still. Such files are recorded as skipped
  with that reason instead of running the whole search. Test jobs always run the full search.
- "Fall back to the CPU encoder when the GPU cannot reach the target" is now off by default. Installs that
  never changed the setting pick up the new default. The CPU encoder is still used when no GPU encoder works.
- README: added a notice that the project is under active development and should not be installed yet,
  a status table, and removed the registry sign-in step now that the image is public.
- CI: `packages: write` is granted to the image job only, and every action is pinned to a commit.
- Example paths in `tools/Scan-MediaLibrary.ps1` and the time zone in `docker-compose.yml` are now generic.

### Fixed
- When the video bitrate had to be derived from the file size, lossless audio with no stated bitrate was
  counted as video, which made the predicted saving too optimistic.

## [0.1.0] - 2026-12-20

First build.

### Highlights
- Conversion pipeline with a per-file quality search against a VMAF target and verification of every output.
- HEVC and AV1 on NVIDIA, Intel and AMD GPUs, with CPU encoders.
- Web UI with queue, library browser, watch folders, schedule and space-saved tracking.

### Added
- Conversion pipeline: analyze, sample, encode, verify, finalize.
- Per-file quality search. Short samples are encoded at several quality levels and scored with VMAF;
  the smallest setting whose mean and 1st-percentile VMAF meet the target is used.
- Encoder configuration search (B-frame count, B-frame reference mode, lookahead, adaptive quantization),
  with depth selectable as fast, balanced or thorough.
- Encoders: NVIDIA NVENC, Intel Quick Sync, VAAPI (AMD and Intel), and CPU (x265, SVT-AV1) as fallback.
  HEVC is the default codec, AV1 is selectable. Output is always 10-bit.
- Full-file verification before anything is kept: duration, resolution, frame rate, frame count, bit depth,
  every audio and subtitle track, attachments, chapters, HDR signalling, and whole-file VMAF.
- Failed verification retries at higher quality, then falls back to the CPU encoder.
  If the passing output is not smaller than the source, the original is kept.
- Already-compressed files (HEVC, including earlier NVENC transcodes) are analyzed like any other and
  re-encoded only when a verified saving exists. Optional rules can skip earlier transcodes (encoder tag) or
  same-codec sources below a bits-per-pixel floor without analysis.
- Analysis record (ledger): every file is remembered by path, size and modification time once it has been
  converted, kept or failed, so scans and watch folders never analyze or re-encode the same file twice.
  The record survives clearing the history and can be forgotten in whole or for failures only.
- Space-saved tracking: before and after size per file, a running total on the dashboard, and totals by
  library folder and by day. The totals are stored permanently and are not affected by clearing history.
- Files with more than one video stream are skipped so none is dropped.
- Content classification (animation or live action) that adjusts encoder settings.
- Audio: copied by default. Optional bit-exact PCM to FLAC, and optional lossless to Opus.
  Atmos, DTS:X and already-lossy tracks are always copied. Jobs flag when audio re-encoding would save
  a significant share of the file.
- Output to a separate folder (mirrored structure) or in-place replacement with optional backup folder.
- Queue with selectable concurrency, pause, cancel, retry, schedule window, and watch folders.
- Web UI (Control Room layout, Studio Blue colours) with light, dark and system themes.
- Docker image and GitHub Actions workflow publishing to GHCR (`ghcr.io/margucci/mediaconverter`).

### Not yet supported (files are skipped and left untouched)
- Dolby Vision and HDR10+ sources.
- Interlaced sources.
- 12-bit sources.

### Not yet tested on real hardware
- All GPU encode paths. Development and automated tests ran on the CPU encoders only.
