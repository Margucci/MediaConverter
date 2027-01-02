# MediaConverter

> [!WARNING]
> **Under active development. Do not install.**
> This is a pre-release (0.x). Most GPU paths have not yet been tested on real hardware, behaviour and
> settings will change without notice, and replace mode modifies or removes source files. Do not point it at a
> library you care about. This notice will be removed when a release is ready for use.

Quality-targeted video transcoding for a NAS library, with a web UI. Each file is analyzed, the encoder
settings are chosen by measurement rather than by preset, and the result is verified against the source
before it is kept.

- Default codec HEVC, AV1 optional. Output is 10-bit MKV.
- GPU encoding on NVIDIA (NVENC), Intel (Quick Sync) and AMD (VAAPI). CPU encoding when no GPU encoder works, and as an optional fallback.
- Audio, subtitles, fonts, chapters and metadata are carried over untouched by default. An optional automatic mode
  re-encodes a file's lossless audio only when the saving passes a threshold, and never touches Atmos, DTS:X or lossy tracks.
  Re-encoded audio is measured against the source before the video is encoded, and the original track is kept if it fails.
- Six tabs: Queue, History, Issues, Statistics, Library, Settings.
- The Queue page keeps its height whatever is in work: Verify, Encode and Analyze each have a place from top to bottom that is always there, beside the System panel; below them one row lists the files waiting to be verified, the files waiting to encode and the five files that finished last, five lines each; then the waiting files in pages.
- Manual queue, watch folders and a schedule window. Analysis runs ahead of the encoder: up to five analyzed files wait to encode, one encodes, up to five wait to be verified, one is verified.
- Every file the app has looked at is remembered ("Files already processed"), so scans never analyze or re-encode the same file twice.
- Storage locations: every folder mounted into the container is a media library (converted, never deleted from) or storage (browsed, downloaded, deleted; never converted). A new one can only be browsed until an Admin chooses. The Library page switches between them at the top left.
- Originals in the backup folder can be downloaded, deleted or put back (Restore original) from a finished conversion's details. Storage is browsed with sizes and totals, and an Admin deletes there after a confirmation.
- Optional, off by default: delete backed-up originals a set number of days after their backup, and hold the queue while free space is below a limit.
- Factory reset under Settings > System: clears what the app has recorded and been told, never a media file, a backup or an output.
- App backup: once a day the app writes one file with everything needed to set it up again (settings, accounts, history, the record of checked files, statistics, learned data, logs), keeps it 14 days, and lists every backup with a download. "Back up now", a backup before every restore and before the first start of a new version, "Export data" with a choice of parts, and a restore of everything or of chosen parts. See [App backup](#app-backup).
- Every History row shows when it finished; a converted file whose original is gone can still be played by itself ("View video").
- Replace mode is guarded: another file's name is never taken (the job fails and the Issues page lists it), the backup folder is checked before every file and an existing backup is never overwritten, and replacing with no backup folder needs a confirmation. A folder picker sets the output and the backup folder.
- History filters by name, by status and by sub-status (one warning or one reason, each with its count), and "Clear these" removes only the entries the filters show.
- The Rundown and the History are shown in pages of 10 to 200 entries. A waiting file can be moved to the top or the bottom of the queue, and started on its own while the queue is paused.
- Update notice for Admins when a newer version is published, with what changed and "Prepare for update": no new file starts, the files in work finish, and the page then says it is safe to update. Nothing is installed automatically. See "Outbound requests" below.
- When the video would get less than 5% smaller and the audio alone saves enough, the video is copied unchanged and only the audio is converted; the copy is proven packet for packet.
- Space saved is tracked per file, per library folder and per day.
- HDR sources (HDR10, HLG, Dolby Vision, HDR10+) are skipped and left untouched: the quality measure is not proven for HDR. 10-bit 4K video labelled BT.2020 without a transfer label is skipped too, as probable HDR with a label missing.
- Max CPU usage: a limit in Settings for all video work, as a percentage with the thread count beside it. Work is pinned to whole cores and scoring leaves threads free for the encoder.
- Pause and Resume on every running file, besides pausing the queue.
- Verification scales with the file's length: every frame under ten minutes, then every 3rd, 6th or 12th frame while at least 5,000 frames are scored, with a second pass at every 3rd frame on a close result. "Every frame" for every file is a setting. Each verified file lists its three lowest-scoring moments with their times.
- Side-by-side player: the original against the optimized file with a divider between them, one seeker, the exact frame of both at full resolution when paused, and buttons to the three lowest-scoring moments. Opened from a finished job's details.
- A video stored on its side or upside down (a phone clip) comes out upright, the way it is shown, and a check holds that. The player has a volume control, and a kept original can be played from its details.
- Good is green, a warning is yellow, an error is red: an original kept for a good reason is shown in green, one kept because of something about the file in yellow.
- Import list on the Library page: a pasted list of files is encoded and verified, and the verified outputs are kept in the output folder under the list's name for checking by hand. Originals are not touched.
- Sign-in with three roles (Admin, Operator, Viewer), your own user name and password chosen at first sign-in, and slowed retries after failed attempts.
- Issues page: files whose result points at something the program should handle better, in two sections, errors (the job failed) and warnings (the job went on and finished), with a count of each on the tab and an export without file names. The job number that the log and the redacted exports use is shown at the top of the file details and as the first column of History and Issues. A one-time section lists files converted by 0.14.0 or older whose first subtitle track may be marked default although the original marked none, and clears the mark in place.
- Track marks (default, forced and the rest) are written as the source has them and checked after every conversion.
- A source that is deleted before or during its turn ends as "Source file no longer exists", not as a failure; a library folder that is missing holds the queue.
- Quality levels in half steps where the encoder acts on them, tested on the GPU at start-up and written to the log.
- Test bench (shown when Development mode is on in Settings > System): scans the chosen folders, builds a test set that covers every combination of source traits, and measures it without changing anything. A pasted [test profile](docs/test-profiles.md) queues a described run: goal, files, settings, several named runs.
- Settings in a side menu: General, Quality and files, Hardware and storage, Users, System and About.
- Live system utilization on the Queue page: CPU, memory (split into this app, ZFS cache and everything else in a box on hover, on keyboard focus or on a tap), CPU and GPU temperature, GPU, decoder, encoder and VRAM, and a timeline over 2 minutes to 1 hour with job stage markers, always shown.
- Source health: every source is read once before it is converted (Quick check, the default), damaged sources are detected during conversion and left untouched; quick and thorough health checks from the Library; container faults repaired by a verified rebuild without re-encoding.
- Each waiting file's possible savings in the Rundown, and an optional queue order that puts the biggest possible savings first.
- A track a Matroska file cannot hold is named; a setting chooses between skipping the file (default), converting an audio track to FLAC, or leaving the track out.
- NVIDIA encoder preset p5 by default, with p7 as a choice.
- GPU decoding on NVIDIA, used only after a self-test shows it matches the CPU decoder bit for bit. Frames for verification are picked on the GPU, and encode frames stay on the GPU, where further self-tests pass.
- Statistics: the whole library as rings (the status of every file: unanalyzed, kept, converted, waiting, failed, damaged or unreadable; codecs, containers, resolutions, dynamic range and audio), for all folders or one, counted by files or by size, with the space saved in total, by watch folder and per day. The library is scanned every hour and on request. A slice, a legend row or a reason opens the list of its files, with search and filters, and a panel with everything the app holds about a file, from which it can be converted or health-checked. The tables by codec, resolution, dynamic range, content and folder are folded away below, with a reset of the counters.
- Learns from finished files: the quality search for a new file starts where similar earlier files ended, which saves trial encodes. The result is still measured per file.
- Settings > About with version, license and changelog. Settings > System with the log export, optionally with file and folder names redacted. The log export holds the whole stored log and every finished file, and comes in parts of about 20 MB when it is large.
- Log size and age limits, with the current size shown and a purge, under Settings > System.
- A converted file gets the date of its original plus one minute, so it keeps its place in a library sorted by date and a media server still sees that it changed.
- The colours of every conversion are measured beside its quality score (VMAF looks at brightness only) and recorded in the details. The figures decide nothing yet.
- Full-range 8-bit video (the "yuvj420p" of phones and cameras) is scored against exactly the pictures the encoder got; files kept for a score that was out by this are queued again once, at the front.
- Monitoring for an outside program, off by default: one key opens two addresses that give the queue's state and the redacted log. Two permissions, each off until an Admin switches it on, let the same key pause the queue and run finished files again by job number; nothing else. The card carries step-by-step directions and a text for an AI agent. See "Read-only monitoring" below.
- The queue pauses itself at a serious error (storage missing or not writable, the graphics card no longer encodes, three files in a row failing for the same reason) and shows the reason; a single failed file never pauses it.
- A clip trimmed by copying is converted without the sound it hides before its beginning, and every conversion is checked for a first picture that comes late.
- The redacted log export replaces account names with "(user)" and visitors' addresses with "(address)", and drops what was typed as the name at a failed sign-in.
- History and Issues fit a half-width window (row buttons side by side), History turns its pages from above the list too, and on a phone History is a list with each file's whole name, result, time and sizes. Remove and both Clear buttons ask first; a converted file has no Retry in History.
- Current version: see `VERSION` and [CHANGELOG.md](CHANGELOG.md).

## Status

| Area | State |
|---|---|
| Full-range 8-bit video scored against what the encoder got, and the one-time requeue of kept full-range files (0.21.0) | The difference was found in the owner's results and reproduced exactly with both ffmpeg builds on a CPU encoder; with the change every path gives identical values. Not yet run with NVENC or with frames decoded on a GPU |
| File dates (0.21.0) | Whole conversions on a CPU encoder in both output modes. The repair of earlier conversions, which 0.21.0 alone held, ran on the owner's ZFS datasets |
| Colour measurement, recorded only (0.21.0) | A right encode and a tinted one told apart on generated clips with a CPU encoder, with unchanged VMAF values. Not yet run beside frame selection on a GPU; no limit is set until real results are in |
| Read-only monitoring (0.21.0) | Automated tests of the key, the two addresses and every text they give out, and an attack run with raw requests against a local copy (wrong and malformed keys, every other route, every method, timing). Not run behind a reverse proxy or a tunnel |
| Queue page with three fixed places and three lists, History on a phone, page buttons above History, the wider day chart, "Go back" (0.21.0) | Automated tests of the page's source and of one function, and browser checks in headless Chromium at 3,040, 1,691 and 390 pixels wide with made-up data. Not seen in Firefox or Safari or on a real phone |
| Statistics figures worked out beside the pages (0.21.0) | Automated tests with made-up libraries, and timed on a made-up library of tens of thousands of files. Not yet timed on a real server |
| Trimmed clips without their hidden sound, and the check "start" (0.22.0) | Whole conversions of a generated trimmed clip on both ffmpeg builds of the image with a CPU encoder; a recording cut between two keyframes and a file with a hidden subtitle by hand. Not run with NVENC or GPU decoding, and not yet on a real phone clip |
| Pause at a serious error (0.22.0) | Automated tests with made-up failures and folders. The retest of a GPU encoder has run against stand-ins only |
| Pause and requeue with the monitoring key (0.22.0) | Automated tests of both addresses: every refusal byte for byte, every other route and method, crafted addresses and bodies, the limits. Not run behind a reverse proxy here |
| Statistics four panels to a row, the Retry mark, the monitoring card's directions (0.22.0) | Headless Chromium with made-up data at about 3,040, 1,691 and 390 pixels wide, dark theme. Not checked in the light theme, Firefox, Safari or on a real phone |
| Weekly check for newer ffmpeg builds (0.21.0) | The choice of releases, the rewritten files and the issue's text are tested on made-up release lists. It has not run on GitHub yet: the first scheduled or manual run shows that |
| Pipeline (analyze, sample, encode, verify, finalize) | Implemented, covered by automated tests on CPU encoders |
| NVIDIA, Intel and AMD GPU encoding | HEVC on NVIDIA (NVENC) verified on real hardware. Intel, AMD and AV1 not yet tested on real hardware |
| NVENC level and maximum bitrate (0.6.0) | Confirmed on an RTX 3050: no bitrate ceiling in 12 searches; measured peaks stay under the limits |
| Half quality steps (0.6.0) | Confirmed on an RTX 3050 (chosen in 21 of 48 configurations). Other GPUs test themselves at start-up and log the result |
| One encode and one scoring run per trial (0.6.0) | Confirmed on an RTX 3050 with HEVC NVENC: same scores, about a third less time per trial. Quick Sync and VAAPI not yet run |
| Encode and verify queues (0.7.0) | Covered by automated tests on CPU encoders. Not yet run on a GPU or under a real library's load |
| Verification by spacing (0.8.0, margins changed in 0.9.0) | Five whole files scored on every frame with NVENC on an RTX 3050: the 1% low at every 3rd, 6th and 12th frame within 0.034, 0.110 and 0.114 of every frame, same pass or fail at every spacing. A 106-minute 2160p film verified at every 12th frame in 21 minutes against 129 at every frame. Five files of one library; the 0.9.0 rule itself has not run on a GPU |
| Frames picked on the GPU, encode frames kept on the GPU (0.8.0) | Run on an RTX 3050: all self-tests passed, no file fell back, 8-bit H.264 and 10-bit HEVC sources included. Other cards test themselves at start-up and fall back to the 0.7.0 method |
| Max CPU usage and pinning (0.8.0), scoring reserve 4 (0.9.0) | Run on a two-socket server at 39% (28 of 72 threads) with no container limit: 1080p encodes at 254 to 256 frames per second and 2160p at 71 to 81 beside scoring. Reserve 4 measured there with frames kept on the GPU; the 8 beside an encode that uses the CPU for frames is not measured |
| Pause of one file (0.8.0) | Tried by hand on an RTX 3050 during an encode and during a verification: both continued and finished correctly, and the paused time was recorded |
| Test profiles (0.8.0) | Two profiles run on a real library (9 files). |
| Side-by-side player, frame times kept for variable frame rate files (0.10.0) | Frame times confirmed with NVENC on an RTX 3050 (24 files); the player seen working there at 1080p on the GPU. Not confirmed: 2160p files, Safari, Firefox, a reverse proxy |
| Statistics rings and library scan, 5,000 scored frames for long files, early end of extra samples (0.11.0) | Covered by automated tests and a browser check with a made-up library. The rings and the first scan were seen on a real library of tens of thousands of files; the 5,000-frame rule and the early end have not yet run on a GPU |
| Replace-mode guards, folder checks and folder picker, file list behind the rings, pages in the lists, Development mode (0.12.0) | Covered by automated tests and browser checks in headless Chromium with a made-up library. The check for storage mounted into the container is tested with stand-ins only: not yet run in a real container, on real datasets or on a GPU |
| Storage locations, delete and download in storage, Restore original, backup clean-up, low space protection, factory reset (0.13.0) | Seen working in a real container on ZFS datasets: the locations listed with the right roles, a delete in storage, a download of an original, and a restore of a 2.4 GB original in 5 seconds with its backup and empty folders removed. Not yet run there: the clean-up by age, the low space hold, the factory reset |
| Audio check by sample count (0.13.0) | One whole conversion on an RTX 3050 of a file with three lossless tracks: all three Opus tracks accepted with 0.00 ms offset and time labels within 2.8 ms, and the file came out 82% smaller against 63% with the lossless tracks kept. One file so far |
| Locked roles explained, settings of the attempt that made the output, dismissable warning, Library redraw (0.13.1) | Covered by automated tests and a browser check in headless Chromium with made-up files; the Library fault was reproduced there on 0.13.0 with a selector that holds the cursor and is gone in 0.13.1. Not yet seen on the owner's server |
| False "Damaged" verdicts and false "frame times" failures corrected, wrongly judged files queued again, Retry in the details window, History filters (0.13.2) | Both faults were found on a real library (22 of 37 checked files kept as damaged, two right encodes failed) and reproduced on made-up files that fail on 0.13.1 and pass on 0.13.2, with CPU encoders. Not yet run on the real files, on a GPU, or on an installation with a real History |
| Check "pictures", TrueHD and subtitle bitrates, video copy, Start and Move, update notice and Prepare for update, six-tab layout (0.14.0) | Covered by automated tests on made-up files and browser checks in headless Chromium, with one real conversion started from the page on a CPU encoder. Not yet run on a GPU, on real files, or against a real published update |
| App backup, Export data, restore by part and at a restart; pictures a file hides itself; settings that save when changed; Statistics by size; History times; "View video" (0.16.0) | Covered by automated tests on made-up data and files (whole conversions with a CPU encoder for the trimmed clip) and browser checks in headless Chromium, including a restore carried out across a restart of the app. Not yet run on a real server: a backup of a real database (its time and size), a backup folder on another dataset, the daily backup over a night, and the trimmed clip that showed the fault |
| Samples moved off a held picture, update notice that waits for the image, system details that do not wait for the GPU checks, image pinned to the checks' ffmpeg builds (0.16.0) | The sample fault was seen on a real server (one file) and reproduced on a made-up file that holds one picture for a minute; covered by automated tests with a CPU encoder and by a browser check. The full encode of such a file, the GPU, the real window between a merge and its image, and the GPU checks' real duration are not tested |
| Retry runs next and clears Issues; odd-sized and wrongly RGB-labelled videos converted; six rounds of further samples; finish hour and the queue's possible savings; redacted exports (0.20.0) | Covered by automated tests on made-up files and data, with whole conversions on a CPU encoder for an odd-sized clip and for a clip whose header calls it RGB (scores, sizes and stored pictures equal those of a copy labelled right), and by browser checks in headless Chromium. Both kinds of file were found in the owner's log. Not yet run on a GPU: such files are decoded on the CPU there, and the NVIDIA encoder has not encoded one |
| Queue finish time by kind, amount of picture and step; possible savings from the nearest earlier files; the repair encode for shared picture times not counted as an attempt; the reason a sample method was given up (0.19.0) | Both estimates: the code was run by the owner's side on exported results of a real library and then, unchanged, on the night after (finish time about a tenth short over that night; possible savings a point closer at the median). Automated tests on made-up rows. The scorer that stops early: reproduced with two pictures of different size and CPU encoders; the cause on the real file (an odd picture size, with a GPU decoder) is not proven. Nothing of this version has run on a GPU |
| The Rundown says when the queue will be done, from the stored facts of each waiting file and the times of finished files of its kind (0.18.1) | Automated tests on made-up rows and a browser check. Held against a real queue afterwards: far too short on small clips, replaced in 0.19.0 |
| A file in which two neighbouring pictures carry one time gets a second encode with the second picture moved by a tick; a bar that says when the app was updated under an open page; History without the place column (0.18.1) | Second encode: found in the owner's log, reproduced and fixed on a generated clip with a CPU encoder and software decoding; the input option has not run with decoding on a GPU, and the owner's file has not been run again. Pages: automated tests and a browser check in headless Chromium with made-up data |
| Possible savings in both queue orders, job numbers on the pages, Issues as errors and warnings; a sample trial that waits when the video memory is full; samples whose excerpt starts above zero (0.18.0) | Pages: automated tests and browser checks in headless Chromium with made-up data, in both themes. Video memory: found in the owner's log; the encoder's error is supplied by the tests, so the wait and the retry have not run on a GPU. Samples: found in the owner's log, reproduced and fixed on a generated 60 fps clip with a CPU encoder; the owner's files have not been run again |
| Portrait videos scored and filed like the landscape video of the same size; a file whose picture times step backwards is kept with the reason (0.17.1) | Both found in the owner's results. Portrait: covered by automated tests of every rule that goes by picture size; no portrait file has been converted on a GPU with this version, and the scores of the two models were not compared here. Picture times: whole conversions of a generated clip with a CPU encoder; the one real file failed on a GPU, and the rule that finds its two places was checked against a listing of that file's packets |
| Turned videos, the check "rotation", colours by outcome, volume control, "View video" for a kept original (0.17.0) | The rotation fault was found on a real server by one file that failed safely. Fixed and tested with generated clips turned 90, 180 and 270 degrees: whole conversions with a CPU encoder, compared picture by picture with the source as a player shows it. The GPU commands are checked as arguments only: no turned file has been converted on a GPU with this version. The colours, the volume slider and the kept original in the player were checked in headless Chromium with made-up data; not on an iPhone or iPad |
| Minimum saving held against the encoded file's real size before verification, real saving shown on the card (0.15.2) | Covered by automated tests: whole conversions with a CPU encoder of generated clips whose output is made larger after the encode. The miss it answers was seen on a real server; the new check has not yet run there or on a GPU |
| Pages that stay responsive while a film is finished, clicks answered at once on a slow line, slow or failed loads that say so, collapsible Queue panels, reasons panel counted from files (0.15.1) | The freeze was found on a real server and reproduced with made-up data: a listing of 200,000 packets and a library of tens of thousands of made-up files. Covered by automated tests and browser checks in headless Chromium with a delay added to every request. Not yet run on a real server, behind a real tunnel or on a real phone |
| Track marks as the source has them, video copy under 5%, samples counted and cut again, source file gone, empty entries in old MPEG-4 files, Queue page and System panel, History sub-status and filtered clear, Status ring and watch-folder ring, log export in parts (0.15.0) | Covered by automated tests on made-up files and browser checks in headless Chromium with made-up data; the export was written for 30,000 made-up finished files and the pages timed with 16,000 waiting. Not yet run on a GPU or a real library: the mark fix and the clearing on real files, a real "packed" DivX file, a real file with a falsely marked keyframe, an export of a real library, Safari, Firefox and a real phone |
| Import list, lowest-scoring moments, progress counted in frames (0.9.0) | Covered by automated tests with CPU encoders and a browser check. Not yet run on a GPU or a real library |
| Audio check before the encode (0.7.0) | Tested with Opus and FLAC from synthetic audio. Not yet run on real tracks |
| NVENC preset p5 as default (0.7.0) | Measured on one 1080p file on an RTX 3050 and on samples of 11 files. 2160p speed and AV1 not measured |
| Tracks Matroska cannot hold (0.7.0) | Tested on a generated FLV file with Nellymoser audio. Not yet run on real files |
| HDR10, HLG, Dolby Vision and HDR10+ sources | Not converted. These files are skipped and left untouched. The conversion code was removed in 0.8.0; detection stays |
| Interlaced and 12-bit sources | Not supported. These files are skipped and left untouched |
| Test bench | Implemented, covered by automated tests on CPU encoders |
| Source health check and repair | Implemented, covered by automated tests on generated faults. Not yet run on real damaged files |
| Possible savings in the Rundown, and the queue order by them | Implemented, covered by automated tests. On a real library the typical miss is about 16 points of a file's size; sources that are HEVC already are set too high |
| GPU decoding (NVIDIA) | On by default. Guarded by a self-test at run time. Not yet tested on real hardware |
| Quality measurement (VMAF) | Runs on the CPU. The bundled ffmpeg builds do not include the CUDA version of VMAF |
| Statistics and learned search start | Implemented, covered by automated tests. The rings and the library scan (0.11.0) and the learned start have not yet run on a real library |
| Audio re-encoding and verification | Implemented and tested on synthetic audio. Thresholds are not yet calibrated on real content |
| System utilization | CPU, RAM and NVIDIA readings tested. The CPU temperature is tested on stand-in sensor files only. The ZFS cache figure and AMD readings are not yet tested on real hardware. Intel GPU load is not reported |
| Sign-in, roles and password reset | Implemented, covered by automated tests and a security review on a local copy. Not hardened for the open internet |
| Animation detector | Thresholds set from 64 labelled files of one library. The held-frame and grain limits are provisional |
| Faster quality search (0.5.0) | Same results in tests. The time saved on a GPU is not yet measured |

## How a file is processed

1. **Analyze.** ffprobe reads the streams. Unsupported sources (HDR of any kind, interlaced, 12-bit) and files
   this app already produced are skipped. Content is classified as animation or live action. Audio that
   is to be re-encoded is encoded on its own and measured here, before any video work.
2. **Sample.** Short excerpts are cut from across the file. Each candidate encoder configuration is run at
   several quality levels and scored with VMAF. The search keeps the smallest setting whose mean VMAF and
   worst-1% VMAF both meet the target, in half steps where the encoder acts on them. If the predicted
   saving is below the threshold, the file is skipped. A file of 30 minutes or more whose sample 1% low
   is less than 2.0 above the floor gets 25 more samples before the encode.
3. **Encode.** The whole file is encoded with the chosen settings. One file encodes at a time; analyzed
   files wait in a line of at most five. The encoded file's size is then held against the minimum
   saving: samples do not predict every file exactly, and a file that really saves less is not verified
   and its original is kept.
4. **Verify.** Structure (duration, resolution, frame rate, frame count, every stored picture, every track, attachments, chapters,
   HDR signalling) and whole-file VMAF are checked. Frame count and rate are held against what the source
   decoded to, not against its header. A file under ten minutes is scored on every frame; a longer
   one at the widest of every 12th, 6th or 3rd frame that still scores 5,000 frames, again at every 3rd
   when the result is within 0.2 of a limit. A result at every 3rd frame is final once it scored 10,000 frames;
   a shorter file within 0.2 of a limit is scored on every frame. The three lowest-scoring moments are recorded. A quality miss triggers a retry sized to
   the miss. One file is verified at a time while the next one encodes.
5. **Finalize.** Only a fully verified, smaller output is moved into place. Otherwise the original is kept
   and the reason is recorded.

A source whose picture or sound data is damaged is left untouched by default, because converting it would
make the damage permanent in the new file. A re-encode does not repair a file: the decoder conceals what it
cannot read and the encoder then encodes the concealment. The health check reports such files so they can be
replaced from another copy. Only faults in the container can be repaired, and that is done without re-encoding.

Default targets: mean VMAF 96, 1st-percentile VMAF 92. Both are settings.

"No loss in quality" cannot be literal for lossy re-encoding. The practical definition used here is
*visually transparent*, measured by VMAF against the source. VMAF was trained on live action and on SDR.
It is less reliable for animation, which is why the worst-1% floor is enforced in addition to the mean, and
it is not proven for HDR, which is why HDR sources are not converted.

## Install on TrueNAS (25.10 or later)

These steps are documented for testing only. See the warning at the top of this page.

1. **NVIDIA only:** Apps > Configuration > Settings > tick **Install NVIDIA Drivers**.
2. Apps > Discover Apps > Custom App > three-dot menu > **Install via YAML**. Name it `mediaconverter`
   and paste [docker-compose.yml](docker-compose.yml) after replacing the three `/mnt/POOL/...` paths
   and setting `TZ` to your time zone.
3. Open `http://<truenas-ip>:7645` and sign in with the user name `username` and the password `password`.
   Your own user name and password are asked for before anything else works; `username` cannot be kept.
4. Settings > System lists every encoder, whether it works on this machine, whether it acts on half
   quality steps, and which GPU self-tests passed. Settings > Users adds more accounts.
5. To limit CPU use, set **Max CPU usage** under Settings > General instead of a CPU limit on the
   container. A container limit (`cpus:` in the compose file, or the CPU field of the app) is a time
   quota: when the quality measure uses it up, every process in the container stalls, the encode
   included. If you keep one, set it no lower than the limit in Settings; the app reports a lower one.

The image is published at `ghcr.io/margucci/mediaconverter` and needs no registry sign-in. While testing,
leave output handling on "Write to output folder" so that source files are never touched.

Before switching to "Replace original", set a **backup folder for originals** (Settings > General, with
Browse): a folder that exists on storage mounted into the container, for example a folder below
`/output`, and not the library itself. Each original is moved there, under its path below the media
folder, once its new file has passed every check. The app refuses a backup folder that is missing, not
writable or on the container's own filesystem, and stops the file with its original in place. With no
backup folder, originals are deleted after verification; the app asks before it saves that.

For an Intel or AMD GPU, remove the `deploy:` block from the compose file and uncomment the `devices:` lines.

### Volumes

| Container path | Purpose |
|---|---|
| `/config` | Database, logs, temporary sample files and, unless another folder is chosen, the app's own backups (`/config/backups`) |
| `/media` | The library. Needs write access for replace mode |
| `/output` | Destination while output handling is "Write to output folder". A folder below it also serves as the backup folder for originals in replace mode. Because it holds one of the two, the app treats this mount as storage: it can be browsed and cleaned up on the Library page |
| any further path | One more line under `volumes:` adds a location. It appears on the Library page and can only be browsed until an Admin chooses its role (media library or storage) |

### App backup

The app's own data (not the media) is backed up to one zip file a day, at 3:00 by default, and kept 14
days. Settings > App backup changes the time, the days and the folder, switches the daily backup off,
makes a backup at once ("Back up now"), and lists every backup with its date, time, kind, size, a
download and a restore. A backup is also made before every restore and at the first start of a new
version, before that version changes anything. All kinds are deleted after the same number of days; the
newest one always stays.

By default backups go to `/config/backups`, on the same disk as the data. That guards against a bad
update, a damaged database or a reset, not against losing the disk. To keep them elsewhere, mount a
folder and choose it on the page:

```yaml
    volumes:
      - /mnt/tank/app-backups:/backups
```

A backup holds the accounts (password hashes) and every file path the app knows, so the files are
readable by their owner only and everything about them is for Admins. To move to a new installation:
start it, sign in, open Settings > App backup, choose "Import data…" (or put the file into the backup
folder and press Restore in the list), choose "Everything" and restart the container. A restore replaces
a part and never merges; the window shows what would be replaced, and the present state is backed up first.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `VC_PORT` | `7645` | Web UI and API port |
| `VC_MEDIA_ROOTS` | `/media` | Colon-separated folders that are media libraries from the start. Further mounts get their role in the app |
| `VC_DATA_DIR` | `/config` | Database location |
| `VC_TEMP_DIR` | `/config/tmp` | Sample and trial encodes |
| `VC_CONTAINER` | `1` in the image | Says that the app runs in a container, so a backup or output folder on the container's own filesystem is refused. Docker and Podman are also recognized without it |
| `TZ` | UTC | Time zone for the schedule window |
| `VC_RESET_ADMIN` | unset | Set to any new value (today's date works) to reset the admin account at the next start. See below |
| `VC_PUBLIC_HOSTS` | unset | Comma-separated extra host names the app is reached under, for a reverse proxy that rewrites the Host header, for example `media.example.net` |
| `VC_STALL_SECONDS` | `600` | How long a step may make no progress before it is stopped and retried once |

## Accounts and security

Every page and API route needs a signed-in session. `/api/health` is the one exception, for container health checks.

| Role | May |
|---|---|
| Admin | Everything, including users, settings, watch folders, imports, log export and log purge, and app backups (list, download, export, restore) |
| Operator | Add, run, cancel and clear jobs and tests; pause and resume; dismiss Issues entries; open the side-by-side player |
| Viewer | Look only |

**Forgotten admin name or password.** Either of these restores the account `username` with the password
`password` as a temporary way in. Other accounts are not touched. Sign in with it and the setup step asks
for a user name and a new password: enter the name of your existing admin account to give that account
the new password (the temporary account is then removed), or a new name to keep it as a new admin.

- Run a command in the container: `docker exec mediaconverter python -m vc.auth reset-admin`
  (on TrueNAS: Apps > the app > Shell, then `python -m vc.auth reset-admin`).
- Or add a line under `environment:` in the compose file and restart the app:
  `VC_RESET_ADMIN: "2026-12-22"`. It acts once for each new value, so it can stay there; change the
  value to reset again.

Passwords are stored as scrypt hashes. After five failed sign-ins further attempts are slowed down, counted per
client address, and an account that fails ten times in a row from any address makes further attempts on it wait
as well. It is a wait, never a lock, and signed-in sessions are not affected. Behind a reverse proxy, set the
environment variable `FORWARDED_ALLOW_IPS` to the proxy's address so that the client address it reports is used,
and list the public host name in `VC_PUBLIC_HOSTS` if the proxy rewrites the Host header. Choose your own
user name and password right after installing.

### Read-only monitoring

Off by default. An Admin can create one key under Settings > Users > "Remote monitoring". The key is shown
once, is stored only as a hash, ends after 90 days, and can be replaced or turned off at any time. An
outside program that sends it in the header `X-Monitor-Key` may read two addresses:

- `GET /api/monitor`: the queue's state in figures (waiting, in work, finished, failed and kept since a
  time, open issues, the system's load, the version), without a file name, a folder, an account or an
  address. At most one answer every five seconds.
- `GET /api/monitor/logs?since=...`: a zip with the log since a time, the settings and the jobs in work
  and waiting, redacted more strictly than the redacted log export: lines that name an account are left
  out, and a line that could still hold a path is withheld and counted. At most one answer a minute.

Two more addresses change one thing each, and each answers only while an Admin has switched its own
permission on, on the same card. Both are off by default and neither needs the other:

- `POST /api/monitor/pause` with `{"reason": "a few words"}`: the queue is paused, as by "Pause queue".
  Files in work go on. The reason is shown on the Queue page and written to the log. It cannot resume
  the queue. At most one request every 30 seconds.
- `POST /api/monitor/requeue` with `{"jobs": [1, 2], "reason": "a few words"}`: each named finished file
  is put back in line exactly as the Retry button does, and is refused what Retry is refused (a finished
  conversion is never run again). The answer lists each number as requeued or refused with a fixed word.
  At most 20 numbers a request, one request every 30 seconds, and 100 files in 24 hours.

The key opens no other route and no other method, it cannot add, cancel or delete a file or change a
setting, and no parameter turns the redaction off. A request without the right key gets the same answer
as any route without a session, so these addresses cannot be told from ones that do not exist. The card
has step-by-step directions (in the app, without a tunnel, with a Cloudflare tunnel, with another reverse
proxy) and a text to hand to an AI agent; the text never holds the key. Send the key only in the header, never in an address: a web
server writes addresses to its own log. A full app backup does not hold the key's record, and after a
restore of the whole database the monitoring is off until a new key is made.

### Outbound requests

The app makes one kind of outbound request: the update check. A few times a day it reads two public
files of this repository, `VERSION` and `CHANGELOG.md`, from raw.githubusercontent.com, and tells Admins
when the version there is newer. A newer version is announced only once its image can be downloaded: for
that the app reads `VERSION` once more, at the tag the release job gives a published version, from the
same address. While a version is merged and not published yet, the check is repeated every ten minutes.
Nothing about your installation is sent: no identifier, no settings, no file names. It installs nothing.
Turn it off under Settings > System with "Tell me when a newer version is available"; the app then makes
no outbound request at all.

The app is meant for a trusted network. Do not expose port 7645 to the internet; use a VPN, or a reverse
proxy that adds HTTPS, if you need to reach it from outside. The API refuses any path outside `VC_MEDIA_ROOTS`.

## Development

```
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
pytest -q                       # needs ffmpeg with libx265 and libvmaf on PATH
VC_DATA_DIR=./data VC_MEDIA_ROOTS=/path/to/videos uvicorn vc.api:app --port 7645
```

Python packages are pinned with checksums: edit `requirements.in` (or `requirements-dev.in`) and regenerate
with `pip-compile --generate-hashes --strip-extras --allow-unsafe` on Python 3.12. Updates are proposed weekly
as pull requests.

The image carries two ffmpeg builds: jellyfin-ffmpeg for encoding (it bundles the GPU driver stacks) and a
static BtbN build for VMAF measurement, because jellyfin-ffmpeg is built without libvmaf. Both are fixed by
version and checksum in the `Dockerfile`, and they are the two builds the checks run on; a test fails when
the `Dockerfile` and the workflow name different ones. To move to newer builds, change both files together.
Once a week a workflow (`.github/workflows/ffmpeg-check.yml`) looks for newer releases of both, runs the
tests and an image build on them in its own copy, and opens an issue with the result and the change as a
diff. It commits and installs nothing.

Notes for whoever continues development, human or AI coding agent, are in [AGENTS.md](AGENTS.md) and [docs/](docs/).

## License

MediaConverter is free software, licensed under the GNU General Public License v3.0 only
(SPDX: `GPL-3.0-only`). See [LICENSE](LICENSE). It comes with no warranty.

The bundled IBM Plex fonts are licensed under the SIL Open Font License 1.1, see
[web/fonts/LICENSE-IBM-Plex.txt](web/fonts/LICENSE-IBM-Plex.txt). The container image also includes
ffmpeg builds (jellyfin-ffmpeg and a BtbN static build) that are distributed under their own GPL licences.
