# Requirements and decisions

What the owner asked for, in the order it was decided. "Decided" means the owner chose it; reasons are
given where one was stated. Change these only with the owner's agreement.

## Purpose

A personal alternative to Tdarr: point it at files or folders, and it works out per file which settings
keep the picture visually indistinguishable from the source, converts, verifies, and only then replaces.

## Platform

- Docker image for TrueNAS Community Edition (25.10 now, 27 later), published on GHCR by GitHub Actions.
- GPU acceleration for NVIDIA, Intel and AMD. The owner's server has an RTX 3050 (HEVC encode, no AV1
  encode), about 500 GB of RAM and ZFS. AV1 encode can be tested on a separate RTX 4080 Super machine.
- One GPU. How many files are analyzed at once is a setting, default 1; one file encodes and one is
  verified at a time (see Queues).
- Standalone Windows and macOS versions are wanted eventually, after the Docker version is complete. Not started.

## Conversion

- Default codec HEVC, AV1 optional. Output container MKV. Original resolution is kept.
- Quality target: visually indistinguishable from the source, measured with VMAF (mean 96, worst 1% at
  least 92; both are settings).
- If the target is missed, other settings are tried. If the passing output is not smaller, the original is kept.
- Output goes to a separate folder while testing; the finished product replaces the original.
- Replace mode must never destroy a file it was not asked to convert. When the output's name belongs to
  another file, the job fails with an error and an entry on the Issues page (the owner's decision:
  "just fail with an error and have it added to the issues tab"). When the backup folder is missing or
  not on mounted storage, the file stops and its original is left alone. An existing backup is never
  overwritten. Replacing with no backup folder asks for confirmation.
- Sources are health-checked before converting by default (Quick): GPU encoding does not report damaged
  video, so without the check a damaged file could be converted and its original replaced.
- Folders the app creates take the permissions and owner of the matching library folder, so other apps
  on the server can read them.
- Audio, subtitles, attachments, chapters and metadata are copied untouched by default.
- Audio may be re-encoded only as an option, only when the estimated saving is significant, with no
  noticeable loss and no loss of features: object audio (Atmos, DTS:X) and already-lossy tracks are always
  copied. Default is copy; "Automatic" is opt-in. Re-encoded audio is verified against the source.
- The library is live action and animation, SDR and HDR. The program classifies content and tests
  encoder configurations (B-frames, reference mode, look-ahead, adaptive quantization) per file.
- **HDR sources are not converted** (decided after the first large Test bench run): the public VMAF models
  are trained on SDR and the predictions for HDR files looked far too optimistic. Every HDR10, HLG,
  Dolby Vision and HDR10+ source is skipped with a reason. The conversion code was removed in 0.8.0 on
  the owner's word: if HDR is taken up again it starts from scratch, with a quality measure that can be
  trusted for HDR. Detection and the skip stay.
- A 10-bit 2160p file labelled BT.2020 without a transfer label is skipped as probable HDR. Files with
  no colour labels at all are SDR: the owner looked through those of their library and said to encode
  them as SDR.
- CPU encoding as a fallback is off by default.
- NVENC preset p5 is the standard (decided from a measurement: 1.7 times the encode speed of p7 for about
  2% more size), with the preset as a choice in Settings.
- A file with a track that an MKV file cannot hold is skipped by default, with the track named. Converting
  or leaving out such a track is offered as a setting. Nothing is dropped without the owner's choice.
- A re-encode is not a repair. Damaged sources are detected and left untouched; container faults can be
  repaired by a verified rebuild without re-encoding.

## Queues

Decided after a run in which the encoder was idle for a third of the time while files were verified.

- The next file is encoded while the previous one is verified. Two verifications do not run at once;
  they queue.
- Five in each queue: up to five analyzed files wait to encode and up to five finished encodes wait to
  be verified. One file encodes and one is verified at a time. A stage pauses when the queue after it
  is full, and encoding pauses when temporary space runs low.
- Verification scales with the file's length (0.8.0, after a 4K 60 frames-per-second film took over
  three hours to score): every frame under ten minutes, otherwise the widest of every 12th, 6th or 3rd
  frame that still scores 5,000 frames (10,000 until 0.11.0), with a denser second pass on a close result. "Every frame" for
  every file stays a choice; "every 3rd" and "every 5th" as fixed choices were removed. Since 0.9.0, on
  the owner's approval of the analysis of five every-frame runs: the second pass follows only within
  0.2 of a limit, and a result at every 3rd frame that scored 10,000 frames or more is final.
- The verification progress bar and clock show the share of the work done, whatever the file's frame
  rate and the spacing (0.9.0; the owner saw a 29.97 fps file stand at 100%).
- Each verified file lists its three lowest-scoring moments with timestamps, at least about ten seconds
  apart, in its details and in the exports (0.9.0, owner's approval of a proposal), so a check by eye
  starts where the output is most likely to look worse.
- Converted audio is checked before the video is encoded.
- Before the encode of a file of 30 minutes or more whose sample 1% low is less than 2.0 above the
  floor, extra samples are checked (only files at risk, not every long file).
- Every picture the source stores must be in the output (0.14.0). A decoder that gives no picture for
  some of a source's packets says nothing, and the count check alone then passes an output without
  them. Such a conversion fails and the original is kept.
- When the video cannot get smaller at the quality target and the audio alone saves enough, the video
  is copied and only the audio converted (0.14.0, after a film whose video came out larger and whose
  whole saving was audio). A copy must be proven to be the source's video, packet for packet.
- Variable frame rate files are verified by frame count and duration, and every picture keeps its time:
  the output's picture times must lie within 3 ms of the source's.
- When samples reach the target of 96 but miss the extra 0.5 margin, the full encode is done and the
  whole-file check decides. Accepted: some such encodes will fail that check.

## Library handling

- Manual queue, watch folders and scheduled scans.
- Existing files are examined to see whether a re-encode would save space at the same quality. Every
  analyzed file is recorded so nothing is analyzed twice (no loops).
- Space saved is tracked. A Statistics page shows totals and breakdowns and has a reset. Since 0.11.0
  it opens on rings for the whole library in the layout the owner picked ("more like tdarr"), for all
  folders or one, by files or by size.
- Clicking a part of a ring, a reason or the count of unreadable files opens a list of those files
  that can be filtered, with name and directory; clicking a file shows everything the program holds
  about it (library scan, conversions, health checks, issues), with buttons to convert and to health
  check it. The owner picked the layout from four: a list with a side panel. Test bench results are
  left out of the panel on purpose.
- The Statistics page says how long the last library scan took.
- The Library browser can filter a folder's entries by name (the current folder only).
- The program learns from its own finished files (where the quality search ended for similar sources)
  and uses that as the starting point for new files. This works inside the program with no outside
  service. The owner's long-term rule: once development ends, all learning must be contained in the app.

## Interface

- Web UI, light and dark mode, following the system by default. The look was chosen by the owner from
  options: a "control room" layout, IBM Plex Sans and IBM Plex Mono, a blue colour scheme. It
  deliberately uses no company branding.
- A dashboard panel shows GPU, encoder, decoder, VRAM, CPU and memory use over time on one timeline,
  with memory split into this app, ZFS cache and everything else.
- Settings > About: version, license, source link and changelog. Settings > System: log export in a
  full and a redacted form (file and folder names replaced by codes). Until 0.14.0 these were one About
  page with its own tab. Since 0.16.0 the settings export and import are "Export data" and "Import data"
  on Settings > App backup.
- The changelog shows the newest version in full and older versions as a few highlights that expand.
- Log size and age are limited by settings (default 100 MB or 30 days), the current size is shown, and
  a purge asks for confirmation. These sit beside the exports (Settings > System); the buttons there
  share one column and one size.
- The header shows a red dot and the number of encodes while something is encoding, without further words.
- Settings has a side menu (the owner's pick from four layouts). Since 0.14.0 its pages are General,
  Quality and files, Hardware and storage, Users, System and About. Each page has its own address, shows
  how many of its values differ from the defaults, and carries the system warnings.
- Each running file's card has Pause, Cancel and Details, in that order. Pause freezes that file's work
  in place and Resume continues it. "Pause queue" stays; there is no "pause all" in the header.
- Max CPU usage is a setting: a percentage with the thread count beside it, for all video work and not
  for the web pages, no limit by default. The reason is heat on a 72-thread server. A temperature
  limit was offered and declined.
- A side-by-side player compares the original with the optimized file (the owner's pick from four
  layouts: one picture with a divider to drag). It opens from a button at the top of the details of a
  History item or a test. Exactness comes first: paused, both sides show the exact frame at full
  resolution. The three lowest-scoring moments are one click away. Where the original no longer exists
  the button is greyed out with the reason.
- The Rundown and the History are shown in pages; the owner chooses 10, 25, 50, 100, 150 or 200 per page.
- The output folder and the backup folder can be chosen in a small folder browser.
- The details window keeps a bar at the top with the file name, View side by side and Close.
- Development mode, at the top of Settings > System and off by default, shows or hides the Test bench
  tab and the Library's Import list. Features of that kind are to be hidden once things are settled.
- "Learned quality settings" (renamed in 0.13.0) is under Settings > System, closed
  until opened. Its reset asks twice and says that learning starts from scratch. The list of files the
  app has looked at is called "Files already processed". The owner had taken the two for one thing, so
  each name carries a line that says what it is.
- Storage locations (0.13.0). The owner wants to switch between host paths at the top left of the
  Library page and to add more. Asked how the app would know a media path from a storage path, the
  decision was: it does not guess. A new location can only be browsed until an Admin chooses "Media
  library" or "Storage"; the media folder and the mount with the output and backup folder are set by
  themselves. This replaced a separate page for originals.
- Deleting (0.13.0) is the owner's request: browse the output and backup storage and delete there, and
  delete or download a conversion's original from its details. It is permanent, asks first with count
  and size, is for Admins, stays inside storage and the backup folder, and never touches the library. In
  output-folder mode the original is the library file, so no delete is offered.
- Restore original (0.13.0) must never leave fewer than one good copy if it breaks off, and the restored
  file must not be converted again by a watch folder.
- The automatic backup clean-up is off by default and may delete only originals the app itself backed
  up. Low space protection pauses new files below a limit the owner sets.
- Factory reset (0.13.0), asked for before going live: never touches media, backups or outputs; keeps
  accounts and learned quality settings unless unticked; a typed confirmation; refused while a file is
  in work.
- The History page has no "Space saved" panel since 0.13.0: the Statistics page shows it.
- A role that cannot be changed must say why on the page (0.13.1, the owner's request after the first
  look at the Locations table), in words that name what locks it and what would unlock it.
- The standing warning that originals are deleted can be acknowledged and dismissed (0.13.1, the owner's
  request). It is dismissed for everyone, by an Admin, and stands again the next time deletion is turned
  on. The confirmation asked when a save turns deletion on stays.
- The details of a file show the settings that made its output (0.13.1): when a later attempt made it,
  that attempt's settings, with the search's first choice named beside them.
- The details window opened from History has a "Retry" button in its fixed header (0.13.2, the owner's
  request; named "Retry" to match the History row). Offered for a file that failed, was kept or was
  cancelled, and for a converted one only when its original was put back.
- History can be filtered by name and by status and sorted by status (0.13.2, the owner's request), over
  the whole list and not only the page shown.
- A file the program judged wrongly must not have to be found again by hand (0.13.2): when a version
  corrects a wrong verdict, the files it hit are queued again by the app at the first start.
- Six tabs (0.14.0, the owner's pick from four layouts of a review of the whole interface): Queue,
  History, Issues, Statistics, Library, Settings, in the order he gave, with the Test bench before
  Settings while Development mode is on. Watch folders is a view of the Library and About a page of
  Settings. The header is one line; a file in work is a compact card; the Library has one bar of
  actions; the details window opens with the result and folds the rest.
- The layout before 0.14.0 stayed in the app as "Classic" for one version and was removed in 0.15.0 on
  the owner's word.
- Queue page (0.15.0, the owner's requests and picks): position and time left as captions under the
  progress bar with the status below (his pick from four drawings); the files in work in reverse order
  of their step, finalize at the top; the five files that finished last; a System panel whose gauges
  share rows (Memory with CPU temp, Decoder with Encoder, VRAM with GPU temp), whose memory lines open
  on a click and show on hover, and whose chart opens and closes on the page itself, not in Settings;
  no 24-hour range; no colour squares beside the gauges.
- History (0.15.0, the owner's requests): a second filter, "Sub-status", for the warning or the reason
  under the main status, and a way to clear only what the filters show. Every kind of HDR source is one
  reason. An export button for History was considered and left out: the log export covers it.
- Statistics (0.15.0, the owner's requests): "Conversions" is "Status" and counts files that are damaged
  or unreadable; the "Health checks" ring is removed; space saved is a ring with one part for each watch
  folder, the outermost one, however many there are, and "Unwatched" for everything else; counts and
  lists must agree; the page is brought up to date every hour; the scan time reads in whole seconds.
- The log export must hold the whole library at once and may be split into parts so that it can be sent
  (0.15.0, the owner's words). Full detail for every finished file stays.
- A source that is gone before its turn says "Source file no longer exists" and stays off the Issues
  page (0.15.0). A missing library folder must not fail files: the queue is held instead.
- No track of an output is marked default unless the source marked it (0.15.0). Files converted before
  are listed once on the Issues page (the owner's pick from four places) and cleared on a click; that
  list is to be removed again when it has done its work.
- Queue page (0.15.1, the owner's requests): "Recently finished" as a panel of the full width above the
  Rundown; both can be closed, remembered per browser; the Rundown's heading shows how many files are
  in the queue, in the style of the header's count of files in work; on a phone both are closed at
  every page load. The Library's view of watch folders is called "Watched folders".
- Statistics (0.15.1): a bar and the list it opens must show the same number, and every bar opens a
  list. A page that cannot load says so.
- The pages must stay usable while files are in work, also through a tunnel (0.15.1): a click shows at
  once.
- The one-time subtitle mark list was removed in 0.15.1, as planned, after the owner had cleared it.
- The minimum saving applies to the file that was really made, not only to the prediction (0.15.2, the
  owner's word after a file predicted well above the minimum replaced its original at less): the
  encoded file's size is checked right after the encode, and the original is kept when it saves less.
  The encode time of such a file is spent; its verification is not. A file in work shows the real
  saving as soon as it is known.
- The app backs up its own data (0.16.0, the owner's wish): one file a day with everything needed to
  set the app up again after a reinstall (settings, accounts, history, what it has learned, statistics,
  the record of checked files, logs), kept 14 days; time, days and folder can be changed and the daily
  backup switched off. The default folder is the app's own; any other mounted folder can be chosen. A
  backup can be made on command, every backup is listed with date and time, its kind and a download, and
  the app also backs up before a restore and at the first start of a new version.
- "Export settings" became "Export data" with a choice of what to include, statistics among it; a
  restore replaces the chosen parts and never merges (0.16.0, the owner's wish and yes).
- A setting saves when it is changed, without a button of its own, and no redraw wipes something typed
  or loses a click; this holds for every page, old and new (0.16.0, the owner's wish after a log limit
  was lost twice).
- With "Size" chosen on Statistics, every panel shows sizes, also in the brackets (0.16.0, the owner's wish).
- History shows the date and time of every entry in the list and in the details (0.16.0, the owner's wish).
- Where the original of a conversion is gone, the converted file can still be played by itself: the
  button reads "View video" (0.16.0, the owner's wish).
- A video stored turned (on its side or upside down, with a mark for the player) is converted to a file
  that is shown the same way, and a check holds that (0.17.0, after one file of the owner's failed on it
  and the fault behind it was found: a turned file could be saved unturned).
- Good is green, a warning is yellow, an error is red, for every status on every page. An original kept
  for a good reason is a green square, never a check mark: the check mark is for conversions that saved
  space. HDR left untouched counts as good. A warning has the same colour in a list and in the details.
  The Statistics rings keep their own colours (0.17.0, the owner's wishes and choice).
- A portrait video is treated as the landscape video of the same size wherever the app decides by
  picture size, at every size and not only at 1080p (0.17.1, the owner's decision after portrait clips
  were found to be scored with the 4K model).
- A file whose own picture times step backwards is kept with the reason and is not listed under Issues;
  the app does not try to repair its times (0.17.1, the owner's choice between keeping, repairing and
  leaving the failure as it was).
- The Rundown shows each waiting file's saving figure in both queue orders, worded "possible savings":
  "expected saving" read as too definite (0.18.0, the owner's wish).
- The possible savings are to be as close to what files really save as the stored results allow
  (0.19.0, the owner's agreement to a method held against his finished files): every earlier file of the
  same source codec and range counts, weighed by how near it is in bits per pixel, picture size and
  frame rate, and thirty times more when it lies in the waiting file's own folder. The figure stays a
  ranking aid and a hint: it decides nothing about a conversion.
- The job number is shown near the top of the file details and as the first column of History and of
  Issues, so that an entry of a redacted export can be named and found by it (0.18.0, the owner's wish).
- The Issues page has two sections, errors and warnings, as History tells the two apart (0.18.0, the
  owner's wish). The developer's reading, open to change: an entry is an error when its job failed and a
  warning when its job went on and finished; the tab shows a red number for errors and a yellow one for
  warnings.
- In History the job number stands in place of the "#" column, the place in the list (0.18.1, the
  owner's wish; 0.18.0 showed both).
- A video whose picture has an odd width or height is converted without its last column or row of
  pixels, only where the size is odd, because the encoders take even sizes only (0.20.0,
  the owner's pick; the other way was to keep every such file as it is). The details say so, the
  quality is scored against the source without that column or row, and the check "resolution" expects
  the even size. A video copy keeps the exact size.
- Statistics shows, right under the space saved total, what the waiting files may still save: a second,
  smaller figure in the text colour, "+ <size> possible savings from N files in the queue" (0.20.0, the owner's wish and his pick of four drawings). It is the sum of the figures the
  Rundown shows file by file; files not read yet are named as such; nothing is shown for an empty queue.
- A video whose header calls its colours RGB while its pictures are stored as ordinary video is converted
  with the standard colour label for its picture size, and no colour value is changed; a video whose
  pictures really are RGB is kept with its reason (0.20.0, approved by the owner after such
  a file failed on the encoder's refusal of the label).
- A file that is retried runs next, whatever the queue order setting is: it stands at the front of the
  line, behind a file that was started and behind files retried before it, and waits there while the
  queue is paused (0.20.0, the owner's wish). A file moved to the top afterwards is ahead of
  it (the developer's reading of "top").
- The further samples before a long encode get up to six rounds instead of three, as long as the
  predicted saving stays above the minimum (0.20.0, approved by the owner after a file
  ran out of rounds a few hundredths under the target with over half of its size still to save).
- A redacted export shows no folder named in Settings: the output folder, the backup folder for
  originals and the app backup folder are coded in the settings file, in log lines and in Issues
  messages, quoted or not, and so is a storage location chosen in the app (0.20.0, approved
  by the owner after a redacted log export showed the app backup folder in plain text).
- Retry takes the file's open entries, warnings and errors, off the Issues list and out of the tab's
  counts at once; if the new run meets the problem again, it is listed anew (0.20.0, the
  owner's wish). The developer's reading: this holds for the Retry buttons (History and the details),
  not for queuing the file again from the Library.
- After a Retry the Issues page shows its list without the file's entries at once, also when Retry was
  pressed in the details window opened from that page (0.21.0, the owner's report:
  the entries stayed listed until the page was opened again).
- Text marked on a page stays marked while the page is drawn again, so that it can be copied; it is
  dropped only where the text under it has changed (0.21.0, the owner's report).
- The install steps have a button behind the image's address that copies it, on the Queue page and in
  Settings; it works on https, on localhost and on a plain address in the home network (0.21.0, the
  owner's wish). A copy button on the two commands was offered and declined.
- The Queue page keeps its height whatever is in work (0.21.0, the owner's pick of four drawn layouts):
  three places that always stand, Verify, Encode and Analyze from top to bottom, and below them one row
  of three lists, the files waiting to be verified, those waiting to encode, and Recently finished. With
  it, by the owner's word: the Memory bar loses its fold-out (the same figures show on hover) and the
  history chart is fixed and cannot be hidden. It must work on both of the owner's screens, a very wide
  one (about 3,040 pixels) and half of a wide one (about 1,690 by 1,240). The developer's additions: a
  tap opens the memory figures on a touch screen, a click on a waiting file opens its details, and below
  a very wide window Recently finished shows the short reason with the whole sentence as tooltip.
- History and Issues (0.21.0, approved by the owner from a list of five): Remove, Clear history and Clear
  waiting ask first; the buttons of a row stand side by side; History has its page buttons above the
  list too; on a phone History is a list with the whole name, the result, the sizes and the time, a tap
  for the details and no Remove (the developer kept the job number in it); the Issues page shows the
  folder under a file's name, not the name twice; the chart of space saved per day fills its panel on
  the very wide screen.
- A converted file has no Retry in History (0.21.0, approved): pressing it cleared the entry's scores
  and the original's date and ended as "already converted". The server refuses it too while the
  converted file stands in the original's place.
- The button that leaves the player says "Go back" wherever the player was opened from (0.21.0, the
  owner's report: it said "Back to History" after the details had been opened on the Queue page).
- A file that was added to the queue as a retry says so on its line (0.22.0, the owner's request). The
  developer's choices, open to change: the tag stands before the file's name, reads "Retry" for a press,
  "App retry" for the app's own requeue and "Agent retry" for the monitoring key's, and is not shown in
  History.
- The app can pause the queue at a serious error (0.22.0, the owner's request; on by default, which was
  proposed to the owner and not objected to). Serious, as proposed to the owner: the graphics card can
  no longer encode, storage is missing or not writable, several files in a row fail for the same
  reason. A single failed file does not pause. The developer's choices, open to change: "several" is
  three; files deleted or changed while they waited and Test bench runs do not count; the count starts
  anew when the queue is resumed; the pause never ends by itself.
- The monitoring agent may pause the queue by its own judgement (0.22.0, the owner's decision): a
  permission of its own, off by default, pause only, never resume, and independent of the app's own
  pause in both directions (the owner's clarification). It sends a short reason, which the Queue page
  and the log show.
- The monitoring agent may queue files again (0.22.0, the owner's request: an option, off by default,
  so that the agent can run files again after an update is installed). Built as a third switch that
  needs neither of the others. The developer's choices, open to change: job numbers only and exactly
  what the Retry button does and refuses, so a finished conversion is never converted again (the owner
  does not want a conversion of a conversion); a reason is required; at most 20 numbers a request and
  100 files in 24 hours.
- The Remote monitoring card carries step-by-step directions for somebody else to set it up (0.22.0,
  the owner's request): with and without a Cloudflare tunnel, and for any AI agent to connect.
- On the Statistics page every entry of a ring panel stands on one line (0.22.0, the owner's report
  that entries split over two lines look untidy, and the owner's pick of four drawn layouts: four wide
  panels to a row on both of the owner's window sizes, sizes rounded, the exact size on hover).
- The panel for the dates of earlier conversions was removed once the owner had run it (0.22.0).
- A conversion must begin where its source does (0.22.0, found on a trimmed clip of the owner's that
  failed for its length, and on a long one that passed): sound hidden before a clip's beginning is not
  copied, and a late first picture fails the verification whatever the file's length.
- In Statistics a file the app has not analyzed is "Unanalyzed", and one it kept is "Kept" (0.21.0,
  the owner's wording).
- The Statistics page must not take seconds to open (0.21.0, approved; the cause was the whole library
  read inside a request once a minute and after every finished file).
- Dismissing an Issues entry removes the entry the page showed and never a newer one that a later run
  wrote in its place; the page says when an entry stayed for that reason (0.20.0, approved
  by the owner after a new warning vanished that way).
- A job number typed into History's filter box lists that job, beside the files whose path holds the
  same digits (0.20.0, the owner's wish; the box matched the path only).
- A page that was open while the app was updated says "Version X is installed" above every page, with a
  Reload button; it does not load again by itself (0.18.1, the owner's choice among four ways).
- The Rundown's heading says when the queue will be done, behind the count: "N in queue · Estimated #D,
  #H, #M remaining · Done around <date>", with only the count coloured (0.18.1, the owner's wish and
  wording). It is to be worked out from the information the app has gathered about each file, not from
  a rate of files per hour (the owner's wish). While the queue is paused the heading shows the time that is
  left and no date (0.19.0, the owner's wish; 0.18.1 showed nothing then). The developer's reading,
  open to change: no figure before five files have been worked on. "Done around" carries the hour, to
  the nearest one: the hour alone when that is today ("8 PM"), "tomorrow at 8 PM" the day after, the
  date with the hour from then on ("Mar 5 at 8 PM"); the day is read after the rounding (0.20.0, the owner's wording; before, a date alone, with a time only when under a day was left).
- A source in which two neighbouring pictures carry one time is converted with the second moved by one
  tick, instead of failing its frame times (0.18.1, approved by the owner). The developer's reading,
  open to change: the option is used only on a second encode, after "frame times" alone has failed and
  the place was found, and only for MP4 and MOV; no other file's encode is changed by it. That encode is
  not one of the "Attempts per file" (0.19.0, the owner's pick): it repeats a setting and is no try
  at the quality target.
- When the one-process sample method is given up for a file, the note says what the scoring reported,
  and the app does not wait before it goes on with the other method (0.19.0, approved by the owner).
- The player has a volume control (0.17.0, the owner's wish).
- A kept original can be played from its details, like a converted file (0.17.0, the owner's wish).
- The warning "Frame count or rate mismatch" is left out where the pictures a file hides itself explain
  the whole difference (0.17.0, the owner's yes).
- Pictures a trimmed clip stores before its cut and hides are not lost pictures; real losses still
  fail (0.16.0, the owner's wish after one file failed there). The sound stored before the cut stays
  in the output for now (the owner's choice); see docs/backlog.md.
- Where a file's header and its pictures disagree on the colour matrix or range, the encode keeps the
  pictures' labels and converts nothing; every other file is encoded exactly as before (0.16.0, the
  owner's yes, on the condition that the change stays that narrow).
- A sample that lands where the source holds one picture is cut at another place, the nearest that has
  pictures, and is left out only when there is none (0.16.0, the owner's wish after one file failed there).
- A newer version is announced only once its image can be downloaded (0.16.0, the owner's yes after a
  check named a version that was still being built).
- Pages answer at once after a start; the GPU self-tests run in the background (0.16.0, the owner's yes).
- The image carries the ffmpeg builds the checks ran on; GPU support for NVIDIA, Intel and AMD stays as
  it was (0.16.0, the owner's yes). Newer builds arrive only with a release that names them.
- Old MPEG-4 files: an entry that holds no picture is not a missing picture (0.15.0, the owner's yes).
- A waiting file can be started on its own while the queue is paused, and moved to the top or the
  bottom of the queue (0.14.0, the owner's requests), for conversions and health checks.
- The app says when a newer version is published and offers "Prepare for update" with an explanation of
  what that means (0.14.0, the owner's request): no new file starts, the files in work finish, then the
  page says it is safe to update. The app never installs anything itself.
- Settings nobody needs are removed rather than kept "in case" (0.14.0: five were removed on the owner's
  word after a review of every setting).
- Exports carry what an analysis of speed needs: processor and thread count, the load per step with its
  start and end, and separate times for the audio check and for scoring.

## File dates and colours

- A converted file gets the date of its original plus one minute (0.21.0). Keeping the original's date
  was proposed; the minute is the owner's idea, so that a media server notices the changed file. Files
  converted earlier could be given that date afterwards in 0.21.0, one file first and the rest after a
  look at it. Once that repair had run, the owner had its panel removed in the next version.
- The colours of a conversion are checked as well as its brightness (0.21.0, approved after the owner
  asked what it adds to the processing time: about 3% of the scoring). For now the result is recorded
  and shown only; a limit, and with it a failed file, comes after real results.
- Full-range 8-bit video is scored against what the encoder got (0.21.0, approved), and the files that
  were kept while the score was out by this are queued again once, first in line, so their results
  arrive soon (the owner's wish). Never a file the app converted: the owner wants no conversion of a
  conversion.

## Access

- Sign-in is required. A new installation has the account `username` / `password` and forces a user
  name and a password of the owner's choosing before anything else works; the name `username` may not stay.
- Three roles: Admin (everything, including users and settings), Operator (queue and run jobs, open
  the side-by-side player; no settings, no users), Viewer (read only).
- A forgotten admin name or password is recovered in either of two ways the owner asked for: a command
  run inside the container (`python -m vc.auth reset-admin`), or a dated line in the compose file
  (`VC_RESET_ADMIN=2026-12-22`) that acts once per value. Both restore a temporary `username` account;
  naming an existing account at its setup step hands that account the new password.
- Repeated failed sign-ins are slowed down.
- Intended for a trusted network. Before any exposure to the internet the owner wants a security test;
  a VPN or reverse proxy was recommended over opening the port.
- Read-only monitoring for an outside program (0.21.0, the owner's approval of a design with these
  conditions): off by default, its own key that can be withdrawn, redacted data only and no file names,
  no way to change, start or delete anything, and tested against attack before it is released. If it
  had not been sound in time, the release was to go out without it.
- The redacted log export names no account and no visitor's address (0.21.0, approved), and drops what
  was typed as the name at a failed sign-in, which can be a password typed into the wrong field.
- Alerts sent by the app were offered and declined.

## Issues page

- A tab that lists files whose result means the program needs changing (bitrate ceiling, bitrate or
  frame mismatch between header and file, encoder errors, stalls). A wholly corrupted file or a "nothing
  saved" result does not qualify.
- The tab shows the count in red (`#ff5a5a` dark, `#d0101c` light, the owner's pick) and nothing at zero.
- An entry clears when a rerun finishes or when an Admin or Operator dismisses it. Viewers read only.
- One button exports the list without file names, to hand to whoever changes the program.
- A ceiling stops the search early with a prominent error that says to take it back to the developer.
- Warnings the app has already handled (a header that disagrees with the file, on a job that then
  finishes) stay on the job only, so the red count means a program change is needed.

## Quality steps

- When a file misses by a little, the next attempt should be sized to the miss, half a step where that
  is enough, in the whole-file retry and in the sample search alike (owner's request).
- Whether half steps are possible on the GPU must be visible in the log.

## Test bench

A development aid, shown only with Development mode on, and kept lean. It stays for good (the owner's
decision of 2027-01-01, which replaces the plan to remove it once tuning is done): the owner has no AMD
or Intel graphics card, and whoever tunes for one later needs it.

- Chooses files from folders the owner picks, runs the analysis without changing anything, and exports
  the results as JSON for tuning.
- The set must be representative: a scan reads every file's header, files are grouped by combination of
  traits, and every combination is tested before any is tested twice. A chosen share of the set runs at
  full depth (whole-file encode and verification).
- Temporary files are deleted after each test.
- The largest file of each resolution is always in the set (and, by the developer's reading, the
  highest-bitrate one), so the bitrate maximum can be set from what the biggest files really need, with a
  buffer on top. Test bench files are not played, so their encodes run with a maximum that cannot interfere.
- A list of files can be imported on the Library page and encoded into the output folder for a manual
  check (0.9.0, owner's request: "encode a representative sample of my media to the output folder and
  then check them manually"). Built as a test profile whose verified outputs are kept (`"keep": true`,
  full depth only), in a folder named after the list with the library's folders below it. The developer's
  choices, open to change: the Library button keeps outputs whatever the text says; kept tests use the
  real bitrate maximum; outputs a conversion would not have kept are kept and marked; a same-named
  output of an earlier import is replaced; the output folder may not be the library or above it.
- A test profile can be imported (0.8.0, owner's request): a text written by whoever analyzes the
  results, pasted into a dialog, that names a goal, files and settings; the app previews it and queues
  the tests on confirmation. Several named runs test the same files under different settings, which
  replaced the earlier comparison option. Format: [test-profiles.md](test-profiles.md). The developer's
  choices, open to change: admins only, app-wide settings are listed to set by hand, a profile may lower
  the CPU limit and never raise it.

## Working agreements

- Nothing is built, pushed to a building branch or merged until the owner says so; requests are queued
  and combined into as few builds as possible.
- Any task over five minutes gets an estimated completion time up front.
- Options for making processing faster are welcome, each with the time saved and the quality cost; none
  is adopted without the owner's approval.
- The version number, changelog and these documents are updated with every release.
