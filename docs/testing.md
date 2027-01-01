# Testing

## Automated tests

```
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
pytest -q
```

Needs an ffmpeg with libx265 and libvmaf first on `PATH` (a current static BtbN GPL build works; the
ffmpeg 6.1 packaged by Debian and Ubuntu gives wrong VMAF results), or the image's layout through
`VC_FFMPEG`, `VC_FFPROBE` and `VC_FFMPEG_VMAF`. The full suite takes about 20 to 30 minutes on a few CPU
cores because it encodes and measures real synthetic video. No GPU is needed. The audio tests also need
ffmpeg's libopus and the `zimtohrli` package from the requirements.

### The ffmpeg builds the checks use

Since 0.11.0 CI runs with the two builds of the image (`.github/workflows/build.yml`), each fetched by
a fixed address and checked against a checksum:

- Encoding and probing (`VC_FFMPEG`, `VC_FFPROBE`): the Jellyfin portable build 8.1.3-2 (x265 4.3), the
  version the image installed when 0.11.0 was built. Its project keeps its releases.
- Scoring and the audio check (`VC_FFMPEG_VMAF`): a static BtbN build with libvmaf, the last build of
  November 2026. That publisher deletes daily builds after about two weeks and keeps the last build of
  each month (seen on 2026-12-25: monthly builds back to September 2025).

Why: until 0.9.0 CI took the newest static build on every run and encoded with it. On 2026-12-25 that
build moved x265 from 4.3 to 4.4 and one test failed although no code had changed
(`tests/test_sample_methods.py`: the two sample methods, which had agreed within 1%, were 6% apart).
0.9.0 and 0.10.0 were pinned to a daily build that expires in early January 2027.

What the move showed, because the suite had never run on the image's own encoder build:

- Two faults that exist only with the Jellyfin build, fixed in 0.11.0 (CHANGELOG): the picture-time
  option also reached the audio encoder, and ffprobe lists the streams of a transport stream twice.
- Three test files needed their generated sources changed to hold under both builds: the FLAC test
  tone (compression level 0, so it is clearly above the 120 kb/s rule of the audio plan under both),
  and colour labels given through the encoder's own options. No expectation was loosened.

Since 0.16.0 the image installs these same two builds: the Dockerfile names the Jellyfin version and the
static build's address, each with a checksum, and `tests/test_image_installs_the_ffmpeg_builds_the_checks_use.py`
fails when the Dockerfile and the workflow differ. The encoder build is the same version in two packagings:
the checks use the portable archive, the image the Debian package (bookworm), because that package brings
the NVIDIA, Intel and AMD driver stacks. Up to 0.15.2 the image took the newest of both on the day it was
built, so it could be ahead of the checks.

To move either build, change address or version and the checksum in the workflow and in the Dockerfile in
one commit and run the whole suite. A pull request builds the image without publishing it (job
`image-builds`), so a wrong address or checksum shows there. Before x265 4.4 reaches the image, the CPU
encoder's sample predictions need a look (the test above).

| File | Covers | Time |
|---|---|---|
| `tests/test_units.py` | Search logic, prediction, classifier rules, encoder lists, probe rules, Test bench selection | seconds |
| `tests/test_auth.py` | Sign-in, roles on every route, sessions, throttling, both reset methods | seconds |
| `tests/test_about.py` | About data, exports, redaction, settings import and validation, log limits | seconds |
| `tests/test_testbench.py` | Test bench scan cache, preview, queued set, redacted export | seconds |
| `tests/test_pipeline.py` | Whole conversions and test jobs on CPU encoders with real ffmpeg | minutes |
| `tests/test_health.py` | Damage detection and container repair on generated faults | minutes |
| `tests/test_account_setup.py` | First sign-in: user name and password, the stand-in account, hand-over after a reset, the per-account limit, the origin check, versioned page files | seconds |
| `tests/test_bitrate_limit.py` | NVENC level and maximum bitrate by picture size and frame rate, the measuring mode | seconds |
| `tests/test_half_steps.py` | Half-step self-test and its log lines, half steps in the search, whole numbers for encoders without fractions | seconds |
| `tests/test_stall_guard.py` | A step that stops making progress is stopped, retried once, then failed | seconds |
| `tests/test_retry_sizing.py` | Which setting a retry uses after a quality miss, and the saving recheck | seconds |
| `tests/test_issues.py` | Issues list: count, one entry per file and kind, roles, closing after a rerun, redacted export | seconds |
| `tests/test_cpu_temperature.py` | CPU temperature from stand-in sensor files | seconds |
| `tests/test_testbench_extremes.py` | Largest and highest-bitrate file per resolution in every set | seconds |
| `tests/test_dependencies.py` | Packages pinned to exact versions with checksums | seconds |
| `tests/test_sample_methods.py` | Combined against separate trials on real video: same frames, close sizes and scores, fallback on a mismatch | about a minute |
| `tests/test_search_outcomes.py` | Ceiling, encoder error on every configuration, unwritable tracks, no picture size, stall: how each is reported | about a minute |
| `tests/test_decoded_facts.py` | Wrong header frame count and rate become warnings; measured bitrates; search progress | minutes |
| `tests/test_stage_queues.py` | The lines for the encoder and for verification: five in each, one at a time, order, the space pause, a failed verification first in line, cancelling | seconds |
| `tests/test_verification_passes.py` | Which frames are scored: the spacing by length, the second pass at every 3rd frame and the third at every frame, short files, the setting "every frame", older coverage values, the frame count check, the record of every spacing | seconds |
| `tests/test_audio_precheck.py` | Re-encoded audio measured before the encode, confirmed by its packets after it, rejected before the encode, measured on the output when the packets cannot be compared | minutes |
| `tests/test_blocked_tracks.py` | A track Matroska cannot hold is named; skip, convert to FLAC, leave out; nothing changes without the setting | minutes |
| `tests/test_variable_frame_rate.py` | A source labelled 60 and averaging 48 frames per second converts and is held to frame count and duration | about a minute |
| `tests/test_margin_and_extra_samples.py` | Samples that miss only the margin; 25 more samples before a long encode and what they change; the early end when the predicted saving is already below the minimum, for conversions and not for tests | seconds |
| `tests/test_handled_warnings.py` | Which warnings reach the Issues list and which stay on the job | seconds |
| `tests/test_step_load.py` | Average load per step, the step record, the processor in the export | seconds |
| `tests/test_nvenc_preset.py` | p5 as default, the preset choice, older settings files | seconds |
| `tests/test_grouped_spacing.py` | Spacing 6 and 12 on real video: the scores of the scored frames equal their every-frame scores; the GPU command and its fallback (with the tool call replaced) | about a minute |
| `tests/test_gpu_frames.py` | Encode frames kept on the GPU: the arguments, the self-test with stand-in results, one retry through memory when that encode fails | seconds |
| `tests/test_cpu_limit.py` | Max CPU usage: threads for a percentage, whole cores over two sockets, the scoring reserve, a container quota, pinned child processes and job threads, the settings route | seconds |
| `tests/test_pause.py` | Pause and Resume of one file: its processes stop and continue, paused time is not a stall or a timeout, cancel while paused, the routes and roles | seconds |
| `tests/test_import_list.py` | Import lists: `keep` in the format, the Library route's flag, the preview's folder check, safe folder names, where a kept output lands, outputs a conversion would not have kept, source and ledger untouched, one whole import with the CPU encoder | under a minute |
| `tests/test_lowest_moments.py` | The three lowest-scoring moments: ten seconds apart, the real frame numbers of a spaced pass, what a verification records | seconds |
| `tests/test_verification_progress.py` | Verification progress counted in frames: a 29.97 and a 23.976 fps file with a stand-in program, the frames each spacing writes, one real spaced pass on a 30 fps clip | seconds |
| `tests/test_test_profile.py` | Test profiles: the format, refused keys and values, media by path, test number and traits, files outside the media folders, runs, the CPU limit rule, preview and queue routes, the export | seconds |
| `tests/test_unlabelled_wide_colour.py` | 10-bit 2160p labelled BT.2020 without a transfer label is skipped; unlabelled and labelled files are not; catalog rows of earlier versions are read again | seconds |
| `tests/test_frame_times.py` | A clip whose frame rate changes keeps its picture times through a full encode; the "frame times" check passes on it, fails a rounded output, and says "not measured" where the listings cannot be paired | minutes |
| `tests/test_player_pairing.py` | The player's pairing: files whose pictures carry their frame number, in Matroska, MP4 and transport streams, at 23.976, 59.94 and a changing rate; the stream's two halves and both stills show the same picture at the start, between two pictures and at the end; sound from either side; a rounded output is noticed | minutes |
| `tests/test_player_files.py` | Which jobs can be played and the reason where not: output folder, replaced with and without a backup, tests, changed, missing and outside files, links | seconds |
| `tests/test_player_routes.py` | The player's routes: roles, answers without paths, numbers out of range, the take-over, tool errors without file names in a redacted log; with a real server: the ffmpeg process ends after a disconnect, an unread stream, a second open and at shutdown | about a minute |
| `tests/test_waiting_status.py` | A file standing in line is recorded as waiting and the list views are told: first encode, another attempt after a quality miss, waiting to be verified | seconds |
| `tests/test_library_rings.py` | The rings of the Statistics page: parts add up, a folder and counting by size keep every name in its place, four names and "Other", resolutions in order, unreadable files apart, a file's state from the record and the queue | seconds |
| `tests/test_library_scan.py` | The library scan: every media folder, the scan time after a restart, a missing or empty media folder keeps its files, the regular timing, a converted file read again, operators scan and viewers only read | seconds |
| `tests/test_statistics_by_folder.py` | Statistics narrowed to a library folder, space saved by folder, and the upgrade of a database whose results have no path | seconds |
| `tests/test_database_threads.py` | Rows read and written by several threads through the one connection are always whole; claiming a job while pages read | seconds |
| `tests/test_pictures_missing_from_output.py` | A source whose packets do not all give a picture: the conversion fails on the check "pictures" and the original stays; what is allowed (two pictures, pictures before the first one that can be shown, more than one packet per picture); the setting for damaged sources | minutes |
| `tests/test_samples_short_of_pictures_are_recorded.py` | Samples that give fewer pictures than their packets are recorded one by one with their place in the file | seconds |
| `tests/test_truehd_bitrate_and_timestamps.py` | A TrueHD track's bitrate is measured from packet times; its equal time stamps are no timestamp fault | about a minute |
| `tests/test_subtitle_tracks_not_counted_as_video.py` | Subtitle tracks and audio without a stated size are taken off a video bitrate worked out from the file's size | seconds |
| `tests/test_video_copied_when_only_audio_saves.py` | The video is copied and the audio converted when only the audio saves; the copy is proven packet for packet; a copy that cannot be proven is thrown away and the file encoded | minutes |
| `tests/test_every_module_logs_to_the_app_log.py` | Every module writes through the app's log, so its lines reach the log file and the export | seconds |
| `tests/test_start_one_file_while_paused.py` | Start: the one file a paused queue takes, several started files in turn, the mark cleared on a retry, roles, health checks | seconds |
| `tests/test_move_to_top_or_bottom_of_queue.py` | Move to top or bottom: list and worker read one order, also by possible savings; the latest move wins; first and last of the whole line; roles | seconds |
| `tests/test_update_notice.py` | The update notice: versions compared as numbers, newer changelog entries with their highlights, an unreachable address, the switch, a request that names nothing about the installation. No network | seconds |
| `tests/test_prepare_for_update.py` | Prepare for update: no new file starts, files in work finish, a restart ends it, the queue goes on unless it was paused, Admins only | seconds |
| `tests/test_settings_removed_in_0_14.py` | The five removed settings: saves, imports, stored values, watch folders and test profiles of earlier versions keep working | seconds |
| `tests/test_six_tab_layout.py` | The tab order, where the moved pages went, old addresses, the header, the settings menu | seconds |
| `tests/test_queue_page_compact_cards_and_rundown.py` | The Rundown lists only waiting files and counts them; its columns; when Start and the move buttons are offered; the redraw guard | seconds |
| `tests/test_library_views_and_action_bar.py` | A folder's answer with status, codec, resolution and watch folders; its speed on 28,000 made-up rows; how many files a request left out as processed; the three views and the one bar | seconds |
| `tests/test_details_result_first.py` | A result records its target and floor (one real conversion); a copied video; the reason for a kept or failed file; the folded sections | about a minute |
| `tests/test_classic_layout_is_gone.py` | The second layout and its switch are removed; an old address lands on the page; a remembered choice is dropped | seconds |
| `tests/test_track_marks_stay_as_the_source_has_them.py` | No track is marked default unless the source marked it, in every command that writes a kept file; the subtitle check names what differs | under a minute |
| `tests/test_film_packet_lists_do_not_hold_up_the_pages.py` | A listing of 200,000 packets is read within a time limit, in both readings; what they return; no list is copied per item anywhere in the program; a slow answer is logged once a minute by its route | seconds |
| `tests/test_clicks_answer_at_once_on_a_slow_line.py` | The refresh asks for everything together and runs one at a time; no redraw under a pressed pointer; chart, pause and resume drawn at once; the busy look (page source) | seconds |
| `tests/test_update_notice_waits_for_the_image.py` | A version that is merged and not published is not announced; it is announced once its tag exists; the check repeats every ten minutes meanwhile; the tag's address and what a missing tag or a failure means; the release job's tag step | seconds |
| `tests/test_system_details_do_not_wait_for_the_gpu_checks.py` | The system details answer while the GPU self-tests run, the result follows, one run at a time, a job waits for the run under way; the page's "GPU checks running" (no GPU needed: the test is replaced by one that waits) | seconds |
| `tests/test_a_sample_without_pictures_moves_to_the_nearest_place_that_has_some.py` | A made-up file that holds one picture for a minute: samples in the hold are moved forward or back, clear of each other, or left out; both sample methods; uncounted samples are counted; the search of a whole job and the further samples of a long file | 1 min |
| `tests/test_image_installs_the_ffmpeg_builds_the_checks_use.py` | Dockerfile and workflow name the same two ffmpeg builds with checksums; nothing "latest"; a pull request builds the image without publishing | seconds |
| `tests/test_statistics_by_size.py` | The reasons panel carries sizes that equal the sum of the listed files; by size the rings' brackets, the bars and their order follow the size (route and page source) | seconds |
| `tests/test_app_backup_file_holds_everything.py` | A backup holds every table, the logs and the redaction key, is whole while the database is written to, is readable by its owner only, and every table of the database belongs to one part or is left out on purpose | seconds |
| `tests/test_app_backup_daily_schedule.py` | The daily backup runs at the set time, once a day, makes up for a missed day, waits for the time after it is first seen, and stops when switched off; values that make no sense are refused | seconds |
| `tests/test_app_backups_are_kept_for_the_chosen_days.py` | Backups of every kind are deleted after the chosen days; the newest always stays; files the app did not name are never touched | seconds |
| `tests/test_app_backup_now_list_and_download.py` | "Back up now" while files are in work, one at a time, the list with time, kind and size, the download by name only, a failed backup's reason | seconds |
| `tests/test_app_backup_before_an_update.py` | The first start of another version backs up the data as the old version left it; a failure there does not stop the start; the same version does not back up again | seconds |
| `tests/test_export_data_holds_only_the_chosen_parts.py` | An export holds the tables of the ticked parts and nothing else; all six make a full backup; sessions are never carried | seconds |
| `tests/test_restore_chosen_parts_from_an_app_backup.py` | Each part is replaced and never merged; the present state is backed up first and a restore without that backup is refused; accounts need an Admin in the file; an old settings file still imports | seconds |
| `tests/test_restore_applied_at_the_next_start.py` | History and "everything" wait for the next start, are applied there before anything reads the database, can be cancelled, and a damaged waiting copy leaves the present data in place | seconds |
| `tests/test_what_is_not_an_app_backup_is_refused.py` | A damaged zip, a foreign file, a newer version's backup, a database with a trigger or a view, entries that leave the folder, a wrong checksum and a file over the limit are refused with the reason | seconds |
| `tests/test_app_backup_is_for_admins_only.py` | Every backup route is Admin for every method; Operator and Viewer are refused on each, a browser without a session too | seconds |
| `tests/test_a_redraw_never_wipes_what_is_typed.py` | Every redraw of the page goes through the function that carries typed text; no single setting has a Save button; text inputs have an id (page source) | seconds |
| `tests/test_pictures_a_file_hides_itself_are_not_missing.py` | A clip whose edit list starts after stored pictures converts and names them; a clip that really lost pictures still fails; such a file is not taken by the video copy | whole conversions, minutes |
| `tests/test_history_rows_show_when_they_finished.py` | The list's record carries the finish time; the page has the column and the details' first line; the steps table shows the date across midnight (page source) | seconds |
| `tests/test_view_video_when_the_original_is_gone.py` | A conversion whose original is gone plays alone in the same player; greyed out when the converted file is gone too; roles as before; the button's wording (the pairing itself is held by `tests/test_player_files.py`) | seconds |
| `tests/test_colour_labels_follow_the_pictures.py` | Header and pictures that disagree on matrix or range: the encode keeps the pictures', the output's brightness numbers are the source's within the encoder's loss, and the comparison is shown to notice a conversion; every other file gets the same command; the fallback warning names the reason | whole conversions, minutes |
| `tests/test_portrait_video_counts_as_its_landscape_size.py` | A portrait picture gets the size class, the quality model, the probably-HDR rule, the player's colour rule and the traits of the same picture lying on its side, at every class; every landscape size keeps the class and the model it had; results scored with the other model set no starting point; stored size classes are brought up to date once |
| `tests/test_picture_times_that_step_back_keep_the_original.py` | A generated variable frame rate clip in which a keyframe and the pictures after it are timed before pictures stored ahead of them: the place is found from the packet list, and none in the same clip without it, in a trimmed clip or in streams with open groups of pictures; the whole conversion ends kept with the reason and without an Issues entry; without the join it converts; a frame times failure without such a place still fails |
| `tests/test_a_sample_whose_excerpt_starts_above_zero_keeps_its_first_pictures.py` | A generated 60 fps HEVC clip in MP4 whose groups open with pictures shown before the keyframe: samples asked one to three pictures before a keyframe start above zero; the earlier cut loses those pictures and the cut in use loses none; the one-process trial stays in use and the one-sample trial notes nothing short | about a minute |
| `tests/test_a_trial_that_runs_out_of_video_memory_waits_and_runs_again.py` | The encoder's "out of memory" is told from other errors; a trial waits and runs again, at most three times, and not at all when no other file uses the card; no change of method and no recount for it; the worker's wait ends when another file leaves its step, on Cancel and at the limit; a file with an unmeasured configuration fails as "Out of video memory" instead of being kept for its saving | about a minute |
| `tests/test_the_rundown_shows_possible_savings_in_both_queue_orders.py` | The worker stores each waiting file's figure in the order added; that order never ranks by it; the waiting list carries it; the page, the setting and the README say "possible savings" | seconds |
| `tests/test_the_job_number_is_shown_in_details_history_and_issues.py` | The details open with the job number; History and Issues have it as their first column; it is the number the lists and the redacted export carry | seconds |
| `tests/test_a_video_with_an_odd_picture_size_is_converted_without_its_last_column_or_row.py` | A whole conversion of a 321x181 clip ends at 320x180 with every check passed and no sample method given up, and its pictures are the source's top left part (not moved, not squeezed); both sample methods score clips odd in width, in height and in both; the trim stands first for every encoder and on the reference of every score; no GPU decoding for such a file; an even-sized file gets the arguments it got before | 1.5 min |
| `tests/test_statistics_shows_the_possible_savings_of_the_queue.py` | The queue's possible savings added up: only waiting conversions, unread files counted apart, a likely-untouched file adds nothing, a chosen folder narrows it; the Statistics answer carries it; the page draws the second figure under the total in the text colour and nothing for an empty queue | seconds |
| `tests/test_dismissing_an_issue_leaves_a_newer_one_for_the_same_file.py` | An entry found again after the page was drawn stays listed and the answer counts it; unchanged entries are dismissed as before; "Dismiss all" leaves what arrived later; a request without times works as before; all three buttons of the page name what it showed | seconds |
| `tests/test_a_retry_clears_the_files_issues.py` | Retry takes the file's warnings and errors off the list and the counts at once and leaves other files' entries; a problem that comes back is listed again; a refused Retry clears nothing; the page reads the list anew | seconds |
| `tests/test_the_history_filter_finds_a_job_by_its_number.py` | A job number typed into History's filter box lists that job, with or without "#"; files whose name holds the digits stay listed; the status filter and "Clear these" go by the same rule; what counts as a number | seconds |
| `tests/test_issues_are_listed_as_errors_and_as_warnings.py` | An entry's severity: a warning of a job that finishes, an error of a job that fails, a warning that becomes an error when its job fails later, entries of an earlier version; the two counts in the status; the page's two sections and the tab's two numbers | seconds |
| `tests/test_possible_savings_weigh_nearer_files_more.py` | The possible savings of a waiting file: an earlier file one width away in bits per pixel, picture or frame rate weighs 0.61; one of the same folder thirty times more; other codecs, the other range and results scored with the other model do not count; the kind's mean where nothing is near; the quick weighing against a row by row sum, and its speed on a long queue; results and header facts keep the frame rate, older results get theirs from History once and waiting headers are read again once; the worker asks with the file's folder | seconds |
| `tests/test_two_pictures_that_share_one_time_are_converted_with_the_second_moved.py` | A generated variable frame rate MP4 in which two neighbouring pictures carry one time: the place is found and none in ordinary files; whole conversions with the CPU encoder: the first encode fails "frame times" alone and the second, with the input option, passes; the same clip without the pair and the same pictures in a Matroska file convert in one encode; the repeated encode is not counted as an attempt, so a file with one attempt allowed is converted in two encodes | about 2 min |
| `tests/test_a_scorer_that_stops_early_ends_the_encode_at_once_and_is_named.py` | The encode-into-score pipe: a scorer that ends with an error at once ends the run in seconds, is reported as the scoring's with libvmaf's message and no progress line; a scorer that ends without an error before the encode is done; an encoder that fails by itself; a good run's counts; the note of the fallback names the reason and no sample | seconds |
| `tests/test_an_open_page_says_when_a_newer_version_is_installed.py` | The status states the running version; the page is served with its version in the script's address; the bar is drawn once when the two differ, above every page, and the page loads again only at a click | seconds |
| `tests/test_the_rundown_says_at_what_hour_the_queue_will_be_done.py` | "Done around" with the hour: alone today, "tomorrow at" the day after, the date with the hour from then on; the nearest hour; the day read after the rounding, across midnight, a month's and a year's end and the nights the clocks change; a 24-hour clock; a zone at a half hour. Runs the page's function with Node.js (skipped, with the reason, where it is not installed) | seconds |
| `tests/test_the_rundown_says_when_the_queue_will_be_done.py` | The queue's finish estimate: a file's work from its size and bits per pixel, and its band; mean seconds of each step by kind of file and band from the newest hundred finished files, none from too few; a waiting file counted by its kind and band, by its band, by all files, or with seconds when it would be left alone; the time is the largest of the three sums; a daily schedule; the whole estimate from a real database; the status carries it, also while paused (the page then draws no date); the page draws it behind the count in the normal text colour | seconds |
| `tests/test_rotated_video_is_turned_upright.py` | A clip stored turned 90, 180 or 270 degrees: the turn and the shown size are read; with every GPU path proven such a file gets no frames kept on the GPU in the encode, no GPU selection in a spaced quality pass and the CPU way in the player; whole conversions come out upright with no mark and with the source's pictures as a player shows them (the source as stored is the control); an output that lost its turn fails the spaced pass; the check "rotation" for an encode and for a copy | 3 minutes |
| `tests/test_a_warning_has_one_colour_everywhere.py` | No class of the style sheet is given two colours by two rules; the list's warning line and the details' box are yellow; the import's two deletion lines are red under their own class (page and style sheet as text) | under 1 s |
| `tests/test_kept_for_a_good_reason_is_green.py` | Every kept reason is decided as good or as a warning; jobs, library rows, the file list and the reasons panel carry the mark; the page picks green, yellow or red from it; System notices about a limit are yellow | seconds |
| `tests/test_player_volume_control.py` | The slider sets and stores the volume, a new video starts with it, "Off" stays the one mute, a note replaces the slider where a page cannot set the volume (page as text) | under 1 s |
| `tests/test_view_video_for_a_kept_original.py` | A kept original plays by itself in the same player, whatever the reason; an HDR original says its colours look flat; gone, changed or outside the library: no button; roles as before | seconds |
| `tests/test_verification_coverage_help_states_the_rule_in_force.py` | The help text of "Verification coverage" names the constants' present values and no other figure | under 1 s |
| `tests/test_update_notice_folds_stay_open.py` | The update notice's folds keep their open state across redraws (page source) | seconds |
| `tests/test_queue_page_panels_fold_and_count_in_queue.py` | Recently finished across the page above the Rundown; both fold; the count tag; remembered on a wide screen, closed at every load on a phone (page source) | seconds |
| `tests/test_chart_stage_names_keep_apart.py` | The rule that places the stage names above the chart, worked through for every spacing; the page's copy of the rule | seconds |
| `tests/test_reasons_panel_counts_the_files_its_lists_show.py` | Every bar of "Why files were kept or failed" equals the list it opens: a file that waits again, a deleted file, a second result, an old label, a chosen folder, a reset; slow and failed loads say so (page source) | seconds |
| `tests/test_minimum_saving_is_held_against_the_encoded_file.py` | The encoded file's real size is held against the minimum saving before the verification: whole conversions of generated clips whose encode is made to come out at 93%, 95% and 102% of the source (not verified, original kept, nothing left behind), the limit to the byte, a retry's own prediction, the video copy asked for with the real size, a copy held to the same minimum, a Test bench job that runs to its end |
| `tests/test_pages_show_the_real_saving_after_the_encode.py` | The list record carries `detail.encoded`; the card reads the real saving before the prediction; the details page names the encoded size (page source) |
| `tests/test_subtitle_mark_tool_is_gone.py` | The one-time list of 0.15.0, its routes, its stored list and MKVToolNix are removed | seconds |
| `tests/test_video_copied_when_encoding_saves_under_five_percent.py` | The video is copied when it would get less than 5% smaller and the audio alone saves enough, also after the search finds nothing, after extra samples and before a retry | minutes |
| `tests/test_short_samples_are_counted_and_cut_again.py` | A sample that lost pictures at a falsely marked keyframe is counted, cut again from an earlier keyframe, and left out when it stays empty | under a minute |
| `tests/test_source_file_gone_is_not_an_issue.py` | A source that is gone at the start or when a tool fails ends as "Source file no longer exists"; a missing library folder holds the queue | under a minute |
| `tests/test_audio_check_bar_moves_during_the_comparison.py` | The audio check's comparison reports its progress and the bar moves from 0.6 to 1.0 of a track | seconds |
| `tests/test_empty_entries_in_old_avi_files_are_not_missing_pictures.py` | MPEG-4 entries without a picture are not counted as missing; a lost picture still fails; an unreadable header keeps the old check | under a minute |
| `tests/test_unreadable_line_states_the_reason.py` | An unreadable file's result names the reason without a tool path | seconds |
| `tests/test_files_in_work_are_listed_last_step_first.py` | The order of the cards: last step first, a waiting file below the one at work | seconds |
| `tests/test_history_sub_status_filter_and_filtered_clear.py` | The second filter by warning or reason with counts, one reason for every HDR kind, clearing only the filtered entries, roles | seconds |
| `tests/test_status_ring_counts_equal_its_lists.py` | Each part of the Status ring equals its list, also after a file is deleted; the rule for a file's state; the hourly scan | seconds |
| `tests/test_space_saved_by_watch_folder.py` | One part for each outermost watch folder and "Unwatched" for the rest | seconds |
| `tests/test_log_export_holds_the_whole_library_in_parts.py` | Every finished file and the whole log; parts that stand alone with a manifest; the redacted form; 30,000 made-up finished files within a memory and time budget | about 3 minutes |
| `tests/test_pages_stay_quick_with_thousands_of_waiting_files.py` | The Queue page's requests, Move, Start, adding a folder and a second scan with 16,000 files waiting, each within a budget | seconds |
| `tests/test_check_now_answers_what_the_page_reads.py` | The answer of the real Check now route holds every field the page's message reads | seconds |
| `tests/test_update_notice_on_the_pages.py` | The agreed wording of "Prepare for update", who sees the notice and the state, the install steps, what the README says the check sends | seconds |

While changing code, run the fast files and the tests that failed; run everything before a release.

Each test's name or docstring says what it tests. Never skip, disable or loosen a test to get a pass.

## Looking at the UI

Start the server with a scratch data folder and a folder of generated clips, then open the pages (by hand
or with a headless browser):

```
VC_DATA_DIR=/tmp/vc/config VC_MEDIA_ROOTS=/tmp/vc/media VC_TEMP_DIR=/tmp/vc/config/tmp uvicorn vc.api:app --port 7645
ffmpeg -f lavfi -i testsrc2=s=1920x1080:r=24 -f lavfi -i sine -t 30 -c:v libx264 -c:a aac /tmp/vc/media/clip.mkv
```

GPU readings can be faked for the dashboard by replacing `hardware.gpu_stats` before starting uvicorn.

## What CI cannot test

These have only been exercised on the owner's server or not at all. State them in each release.

| Area | State |
|---|---|
| HEVC NVENC encode | Verified on an RTX 3050: whole conversions and Test bench runs |
| NVENC level and maximum bitrate (0.6.0) | Confirmed on the RTX 3050 in the 0.6.0 run: levels 4.1 / 50 Mb/s and 5.1 / 160 Mb/s accepted, no ceiling in 12 searches. Levels above 5.1 and AV1 NVENC with a maximum have not run |
| Half quality steps (0.6.0) | Confirmed on the RTX 3050: the start-up test passes and half steps were chosen in 21 of 48 configurations. Other GPUs untested |
| One process per trial (0.6.0) | Confirmed with HEVC NVENC on the RTX 3050: same scores as separate processes, about a third less time per trial. Quick Sync, VAAPI and AV1 untested |
| Sized retry (0.6.0) | Seen working once on the RTX 3050: a 2160p film that missed the floor by 0.90 passed on the next attempt |
| Encode and verify queues (0.7.0) | CPU encoders and simulated stages only. Never run on a GPU, with large files, or with temporary storage near full |
| Verification by spacing (0.8.0; margins 0.9.0) | The rule is tested with fixed scores, and the scores at spacing 6 and 12 with real video on the CPU. On the RTX 3050 (0.8.0): five whole files on every frame gave the figures in docs/tuning.md, and real passes at every 6th and 12th frame ran without a fallback. The 0.9.0 rule (0.2 after a wide pass, every 3rd final from 10,000 frames) has not run on a GPU; it changes which pass follows, not how a pass is scored |
| Frames picked on the GPU (0.8.0) | Run on the RTX 3050 in 0.8.0: self-test passed, 8-bit H.264 (398 frames per second at 1080p alone) and 10-bit HEVC sources, no fallbacks. Other cards untested; each tests itself at start-up |
| Encode frames kept on the GPU (0.8.0) | Run on the RTX 3050 in 0.8.0: self-test passed for 8-bit and 10-bit, every encode of two runs kept its frames on the GPU, none fell back. The retry through memory has only run with stand-in results |
| Max CPU usage (0.8.0), scoring reserve (0.9.0) | Run on a two-socket server at 39% (28 of 72 threads, no container limit): encodes beside scoring at 254 to 256 frames per second (1080p) and 71 to 81 (2160p). Temperature under pinning not measured. The reserve of 4 was measured there through a test profile; that scoring started beside a CPU-frame encode takes the smaller set is tested on a 4-thread machine only, and the 8 for that case is not measured. The container quota is read from stand-in cgroup files |
| Pause of one file (0.8.0) | Tried by hand on the RTX 3050: one pause during an encode and one during a verification, both resumed and finished with the right frame count, paused time recorded (13.6 and 10.7 s). Long stops untested |
| Test profiles (0.8.0) | Two profiles run on a real library (9 files) |
| Import list (0.9.0) | Automated tests with the CPU encoder on generated clips and a browser check. Not run on a GPU or a real library: the move into a real output folder (another filesystem than the temp folder is not involved: the output is written beside its destination), ownership of the kept file, and space on a real pool are unverified |
| Lowest-scoring moments (0.9.0) | Fixed scores and one CPU run. Whether the moments are the ones that look worst on real content is for the owner's check by eye |
| Verification progress in frames (0.9.0) | Stand-in program and one real spaced pass on a 30 fps clip on the CPU. Not seen on the GPU path (frames picked on the GPU report the same `frame=` counter) |
| Audio check before the encode (0.7.0) | Opus and FLAC from synthetic audio on the CPU. Whether the packet listings agree on real multichannel tracks, and with GPU decoding of the video in the same command, is untested; a mismatch falls back to measuring the output |
| NVENC preset p5 as default (0.7.0) | Measured on one whole 1080p file and on samples of 11 files (preset set by an imported settings file). 2160p speed and AV1 untested |
| More samples before a long encode (0.7.0), early end (0.11.0) | The step ran on real long files in the 0.7.0 and 0.10.0 runs. The early end of 0.11.0 is tested with fixed scores only |
| Frame times kept (0.10.0) | Confirmed with NVENC on the RTX 3050 (0.10.0, 24 files): every file passed, largest difference 0.5 ms, and 0.04 ms on an MP4 that averages 24.951 frames per second. A source without a packet listing (an AVI) says "not measured". Quick Sync and VAAPI not run. A file whose frame rate changes strongly has not been run on the GPU. The 0.11.0 form of the option (`:v`) is tested on the CPU |
| Side-by-side player (0.10.0) | Automated tests with small generated files on the CPU path, and browser checks in headless Chromium. On the owner's server (0.10.0): it starts and plays 1080p files, and the log shows its streams on the GPU. Not confirmed: 2160p files (start time, speed, the time to an exact frame), playing beside running jobs, Safari, Firefox, touch screens, a reverse proxy. The seeker fix of 0.11.0 was checked in Chromium and confirmed by the owner on their server (dragging while a file plays). The quick-seek fix of 0.12.0: stand-in processes in the tests and five quick clicks on the seeker in headless Chromium, not on 2160p files, where a stream takes seconds to start |
| Statistics rings and the library scan (0.11.0) | Automated tests with stand-in headers and a browser check with a made-up library of 2,400 files (dark, light, phone width). On the owner's server (0.11.0): the first scan found 28,016 files and the rings were drawn; how long it took is unknown, since the scan logged no duration before 0.12.0. Not seen: the daily scan beside an encode, a media folder on a dataset that is not mounted |
| Replace mode (first real run, 0.11.0) | On the owner's server: six one-minute 1080p MKV files from a watch folder were verified, replaced and backed up correctly. Not seen there: a source in another container (MP4 to MKV), a name conflict, a backup folder that is missing |
| Name conflicts, folder checks, backups never overwritten (0.12.0) | Automated tests with CPU encoders on generated clips. The check "on storage mounted into the container" compares device numbers and is tested with a stand-in: not run in a real container or on real datasets. Not detectable by the app: a dataset destroyed under a running container while the container still sees the old mount, and a mount point that Docker created as an empty folder on the parent dataset when the configured folder is the mount point itself |
| Created folders take the library folder's mode and owner (0.12.0) | The mode is tested, and that a refused change is not an error. Copying the owner is not tested (the tests run as one user). Not run on a dataset with access lists |
| Folder picker (0.12.0) | Automated tests and a browser check outside a container. The list of mounted storage read from `/proc/self/mountinfo` is tested with a stand-in listing, not in the real container |
| File list behind the rings, pages in the Rundown and History (0.12.0) | Automated tests and browser checks in headless Chromium with a made-up library (2,400 files, 640 queued): dark, light, phone width, keyboard only, viewer role. Not run on a real library of 28,000 files, nor in Safari or Firefox |
| Storage locations and roles (0.13.0) | Automated tests with a stand-in for the list of mounts, and a browser check outside a container. Not run in the real container: that `/proc/self/mountinfo` there lists the owner's datasets as expected is unconfirmed, as is a nested dataset |
| Delete and download in storage, Delete original (0.13.0) | Automated tests on small files, also run as an unprivileged user, including links that lead out, the library, the app's data and a running job's temp file. A download with Range is tested through the test client, not through a reverse proxy or with a file of real size |
| Restore original (0.13.0) | Automated tests on small files with a break forced at each step. The copy between two filesystems and the time it takes for a large file are not measured; the progress note in the details window was not seen on a copy that lasts |
| Backup clean-up, low space protection (0.13.0) | Automated tests with made-up ages and free space. The hourly run was called by hand, not waited for. Free space as ZFS reports it for datasets with quotas is not tested |
| Factory reset (0.13.0) | Automated tests and a look at the dialog in a browser. Not run on an installation with a real history |
| Audio check by sample count (0.13.0) | Automated tests on generated audio: packed frames, a late start, wandering labels, a real 5 ms shift, drift. The method was run by hand on one real file with three FLAC tracks (0 samples off in every window). No whole conversion with Automatic audio has run on the new check on real hardware |
| Encode progress in frames, Queue warnings, Library select-all and refresh, ring counts (0.13.0) | Automated tests where there is a server side, browser checks in headless Chromium otherwise. Not seen on a real encode with a quiet subtitle track |
| Library list after a location change (0.13.1) | The fault needs a selector that holds the cursor, which only a browser gives. Before the release it was reproduced in headless Chromium on 0.13.0 (keyboard on the focused selector, and mouse then Enter) and seen gone on 0.13.1. The automated test reads the page's file: it holds that opening a folder draws the Library itself. Repeat the browser check when the Library's drawing or `render()` changes. The History filters (0.13.2) draw their list in place for the same reason |
| Locked roles explained, dismissable warning, settings of the attempt that made the output (0.13.1) | Automated tests for the server side (reasons, the acknowledgement and when it ends, the recorded setting) and a browser check with made-up records. A whole job that needs a second attempt has not run on this version |
| Source check: a notice that is no damage, made-up decode times (0.13.2) | Automated tests on two generated files: one with picture subtitle tracks that start 10 s in (the test first proves ffmpeg still prints the two-line notice for it), one that opens with a keyframe stored ahead of two earlier pictures (the test first proves a plain copy still complains). Both are judged healthy. The real files that showed the fault were not available: the messages match theirs word for word, the files themselves were never read here |
| "Frame times" on a file that opens with pictures stored after their keyframe (0.13.2) | A whole conversion of the generated file with the CPU encoder: verified with 0 ms, and the two files' picture times read by ffprobe agree; with the old listing the same conversion fails with 41 ms (the real files: 40 ms). Not run with NVENC or with frames kept on the GPU, and not on the two real files |
| Wrongly judged files queued again, Retry in the details window (0.13.2) | Automated tests with made-up History entries (no ffmpeg), the retry route with three roles, and a browser check of the button in headless Chromium. The pass at start-up has not run on an installation with a real History |
| History filters and order (0.13.2) | Automated tests of the route with forty made-up entries over several pages, and a browser check in headless Chromium with 57: typing in the name box with the cursor kept, the status chosen with the arrow keys, the order kept on the next page, an empty result, phone width, viewer role. Letters outside ASCII match only in the case typed (SQLite). Not run on a History of thousands of entries |
| Check "pictures" (0.14.0) | A whole conversion with the CPU encoder of a generated file in which some video packets were relabelled so that no decoder gives a picture for them: "Verified" on 0.13.2, failed on this version. Not run with a GPU decoder, which is where a real source would lose pictures silently, and not on a real file |
| TrueHD and subtitle bitrates, equal TrueHD time stamps (0.14.0) | Generated Matroska files with a TrueHD track and with picture subtitle tracks. Not run on a real film |
| Video copied when only the audio saves (0.14.0) | Whole runs on a generated file with noise for video and a lossless track, with CPU encoders, including the case where the copy cannot be proven. Not run on a real film or with NVENC samples |
| Start, Move to top and bottom, Prepare for update (0.14.0) | Automated tests of the queue and the routes without an encoder, and a browser check in headless Chromium in which a file was moved to the top and started from the page while the queue stayed paused (a real conversion with a CPU encoder). Not run beside a GPU encode or on a queue of hundreds of files |
| Update notice (0.14.0) | Automated tests with the published files supplied by the test, and a browser check with a made-up newer version. A real check against the repository from the owner's network has not run |
| Six-tab layout (0.14.0; the Classic switch was removed in 0.15.0) | Automated tests that read the page files, and browser checks in headless Chromium with made-up data at 1440 and 1280 wide and at phone width, dark and one light page, as Admin and Viewer. Not checked in Safari or Firefox, on a real phone, or with a real library; Classic was checked page by page only briefly |
| Track marks as the source has them (0.15.0) | Whole conversions with CPU encoders of generated files with two audio and two subtitle tracks. The two real files that failed on it have not been run again |
| Pages while a film is finished (0.15.1) | The freeze was found on a real server. Reproduced here with made-up data: while a listing of a film's packets was read the old way, the Statistics request over a library of tens of thousands of made-up files took as long as the reading (about a minute) instead of a quarter of a second, and a single setting asked a second later waited behind it. With the readings corrected: a fifth of a second for 200,000 packets. Not run on a real server; the log line for slow answers is there to show whether anything else holds up the pages |
| Click response, folds, Queue panels, chart names, reasons lists, slow and failed loads (0.15.1) | Browser checks in headless Chromium with made-up data, with 150 and 400 ms added to every request: showing the chart took 6 to 16 ms (before: about half a second and more), 90 of 90 presses held for 110 ms arrived (before: 81), a page was filled after one round trip. Folds stayed open over three refreshes. The Queue panels were checked at 1600 wide and as an emulated phone: order, widths, the stored choice, closed at every load on the phone, no sideways scrolling. Every bar's number equalled its list. Not checked: Safari, Firefox, a real phone, a real tunnel |
| App backup (0.16.0) | Automated tests with made-up data: what a backup holds, the daily time and a missed day, clean-up by age, the list and the download, the backup before an update and before a restore, exports by part, restore of each part and of everything across a restart of the app, refused files (damaged, foreign, newer, with a trigger, with paths that leave the folder), Admin only. Browser checks in headless Chromium at 1440 wide and at phone width, with a restore carried out across a restart. Never run: a real database of tens of megabytes (time and size), a backup folder on another dataset, the daily backup over a real night, a restore across a container restart on a NAS |
| Pictures a file hides itself (0.16.0) | Whole conversions with a CPU encoder of a generated clip whose edit list starts after 24 stored pictures: verified, the row names them, frame times measured; a clip that really lost pictures still fails. The fault was seen on one real file, which has not been run again. Not solved and not tested on real files: the sound stored before the cut, and a cut that falls between two pictures (see docs/backlog.md) |
| Colour labels that follow the pictures (0.16.0) | Generated clips whose header and pictures disagree on the matrix or on the range, whole conversions with a CPU encoder: the output carries the pictures' labels and its brightness numbers are the source's within the encoder's own loss (about 9 of 1,023 on average, against 30 to 67 when the header's label is asked for); clips whose labels agree or that state them on one side only get the same command as before. Never run on a GPU: that this removes the fallback from frames kept on the GPU is inferred from the filter ffmpeg has to insert, not seen. Not tested: labels that change inside a file, primaries or transfer that differ |
| Settings that save when changed, redraws that keep typed text (0.16.0) | A test that reads the page for the rule, and browser checks in headless Chromium: a number typed during redraws stayed with its cursor, saved on leaving the field, a refused value came back as stored, a click under a redraw was not lost. Not checked in Safari or Firefox |
| Statistics by size, History times, "View video" (0.16.0) | Automated tests and browser checks with made-up data; the single player played a real 12-second clip in headless Chromium. The reasons panel by size was not seen with data in a browser. "View video" was not tried at 2160p or through a tunnel |
| Samples moved off a held picture (0.16.0) | A generated MP4 that shows one picture for 62 seconds, with the CPU encoder: the cut, both sample methods, the search of a whole job and the 25 further samples. The fault was seen on one real file; that file has not been run again. The full encode of such a file is not covered: with the CPU encoder of the checks the output states a wrong length and the duration check refuses it (docs/backlog.md). Whether NVENC does the same is not known |
| Update notice that waits for the image (0.16.0) | Automated tests with the answers supplied by the test; the tag's address was tried by hand against the public host (an existing tag answers, a missing one says "not found"). The real window between a merge and its image shows only at the next release, and only for an installation that already runs 0.16.0 |
| System details without waiting (0.16.0) | Automated tests in which the GPU test is replaced by one that waits, and a browser check. The real self-tests need a GPU: their duration and the page during them are not tested |
| Image pinned to the checks' ffmpeg builds (0.16.0) | The pull request built the image from the new Dockerfile. The image was not started on a GPU: that the pinned Debian package drives NVIDIA, Intel and AMD as the repository's package did rests on it being the same package of the same project |
| A sample trial that finds the video memory full (0.18.0) | Found in the owner's log (an encoder's "out of memory" in sample trials while a search, an encode and a verification shared the card). Automated tests in which the error is supplied by the test: nothing here ran on a GPU. Not tested: the real error text of each encoder family other than the one in that log, whether the memory is free again once another file's step has ended, and the wait on a real queue |
| Samples whose excerpt starts above zero (0.18.0) | Found in the owner's log on 60 fps HEVC files and reproduced on a generated clip with a CPU encoder and software decoding, where the earlier cut loses one to three pictures and the cut in use none. The owner's files have not been run again; a sample decoded on a GPU in the one-sample method was not run |
| Possible savings in both orders, job numbers, Issues as errors and warnings (0.18.0) | Automated tests and browser checks in headless Chromium with made-up data, in both themes and at phone width. Not seen: the header read of a queue of thousands of files in the order added on real storage |
| Two neighbouring pictures with one time (0.18.1) | Found in the owner's log (one MP4, variable frame rate, frame times failed over the whole file) and traced by a packet listing of that file. Reproduced and fixed on a generated clip with a CPU encoder and software decoding: the first encode fails "frame times", the second passes. Not tested: the input option together with decoding on a GPU and frames kept on the GPU, the owner's file itself, three such pictures in a row, equal times that are not neighbours in the file |
| Bar "Version X is installed" and History without the place column (0.18.1) | Automated tests and a browser check in headless Chromium with made-up data, in both themes and at phone width; the newer version was supplied to the page by the check. Not seen: a real update under an open tab, Safari, Firefox, a phone |
| Queue finish estimate (0.18.1) | Automated tests on made-up rows and a browser check in headless Chromium in which the check supplied the figure (days, hours, minutes, both themes, phone width). Not tested: the figure against a real queue. It has not been held against the owner's history, so how close it comes is unknown until the hourly log line can be compared with what happened |
| Queue finish estimate and possible savings (0.19.0) | Both methods came from a comparison on exported results of the owner's library. The app's own two modules were then run on those results (they gave the comparison's figures back) and, unchanged, on the results of the following night, which neither had seen: finish time 0.89 of real over the night (0.79 to 1.04 by stretch), possible savings 16.0 points of typical miss against 16.8 before. Automated tests on made-up rows, also of the speed on a long queue. Not tested: the first start after the update on a real database (the frame rates filled from History, the headers read again), a queue with more than one file analyzed at a time, and a file not yet looked at |
| The repair encode not counted, the scorer that stops early (0.19.0) | Repair encode: whole conversions of a generated clip with a CPU encoder and one attempt allowed. The shared picture times fix itself ran on the owner's GPU with 0.18.1 (one file, converted on its third attempt). Scorer: reproduced with a reference of another size, CPU encoders and software decoding; on the owner's file the scorer's own message was lost, so the cause there (likely an odd picture size together with GPU decoding of the piped stream) is a guess until a log of this version shows the message |
| Portrait videos (0.17.1) | Unit tests: the size class of portrait and landscape pictures of every class, every landscape size held against the earlier formula, the model option for both, the player's colour rule, the probably-HDR rule, the learned starting point with rows as earlier versions left them, the one-time pass over stored size classes. No whole conversion of a portrait clip was run for it, and nothing ran on a GPU: that a portrait 1080p file now reaches the target at a lower quality level than before rests on the model the command names |
| A file whose picture times step backwards (0.17.1) | Whole conversions with a CPU encoder of a generated clip. The real file failed with frames kept on the GPU; that the same decoder rule moves its pictures was read from a frame listing of that file made with the image's ffprobe, not from a run here. Not tested: a file whose times step back at a place that is no keyframe (it would fail as before) |
| Turned videos (0.17.0) | Generated clips with a display matrix of 90, 180 and 270 degrees: whole conversions with a CPU encoder, the output compared with the source as a player shows it (mean change of the brightness numbers within the encoder's own loss; far above it against the source as stored). An output made the way the fault made it (stored unturned, no mark) fails the pass at every 12th frame. The fault itself was seen on a real server with an NVIDIA GPU as one file that failed safely. Never run on a GPU with this version: that a turned file takes the memory path there is checked as arguments, and that ffmpeg turns frames decoded on the GPU and handed back in memory is taken from that real file's failure, which showed the source turned. Not tested: a flip, an angle that is no quarter turn, a turn that changes inside a file, Intel and AMD |
| Colours by outcome, volume control, "View video" for a kept original (0.17.0) | Automated tests and browser checks in headless Chromium with made-up data, in both themes: a kept original in green and in yellow in History and in the details, the warning line in yellow, the slider moving the volume and kept over a reload, the kept original playing. Not checked: an iPhone or iPad (the note in place of the slider is tested as page text only), Safari, Firefox, a real HDR original in the player |
| Minimum saving held against the encoded file (0.15.2) | Whole conversions with a CPU encoder of generated clips. A file whose samples are easier than the rest cannot be generated reliably, so the encode's output is made larger after the real encode. The miss was seen on one real file on the owner's server; no real run of the new check yet. The card's "real saving" was checked in a browser with made-up data |
| Video copy under 5% (0.15.0) | Generated files with CPU encoders. The 5% rests on two real files; no real run yet |
| Samples counted and cut again (0.15.0) | A generated x265 file with keyframe marks set on ordinary pictures and its seek index hidden. That a real file's short sample has this cause is inferred, not read from the file |
| Source file gone, missing library folder (0.15.0) | Files deleted and folders renamed during made-up runs with CPU encoders. A dataset that goes away under a running container has not been tried |
| Empty entries in old MPEG-4 files (0.15.0) | A generated AVI whose entries were emptied or made undecodable by hand. A real "packed" DivX file has not been run: ffmpeg cannot write one |
| Log export in parts (0.15.0) | 30,000 made-up finished files with records as large as real ones: two parts, written in seconds; the redacted form on 10,000 in the suite and 30,000 by hand. An export of a real library has not been made |
| Queue page with thousands waiting (0.15.0) | 16,000 made-up waiting files: every request of the page in tens of milliseconds on the test machine. Not seen in a browser at that size |
| Queue page, System panel, History, Statistics, Issues list, export (0.15.0) | Browser checks in headless Chromium with made-up data at 1440 wide and at phone width. Not checked in Safari, Firefox or on a real phone |
| Source check Quick by default (0.12.0) | The check itself is covered by earlier tests on generated faults. The time it adds per file on real 2160p files is not measured |
| 5,000 scored frames for the spacing (0.11.0) | The rule is tested with fixed scores. The figures behind it are from three of the owner's files on 0.10.0 (docs/tuning.md); no real run with the new rule yet |
| Variable frame rate (0.7.0) | A generated file with every fifth frame missing, CPU decode. The real case (a 59.94 file averaging 55.47) has not been rerun |
| Tracks Matroska cannot hold (0.7.0) | A generated FLV file with Nellymoser audio. The real AAC case (faulty extradata) has not been rerun; whether decoding such a track succeeds is unknown |
| Load per step in the export (0.7.0) | CPU figures only here; GPU encoder and decoder figures come from the same readings as the dashboard and are untested in this record |
| Packet figures during a full encode (0.6.0) | CPU decode only. With GPU decoding the command is untested; a failure before the first picture falls back to the plain command |
| CPU temperature (0.6.0) | Stand-in sensor files only; whether the container sees the host's sensors is unknown |
| Stall guard (0.6.0) | Simulated stalls only |
| GPU decode (NVIDIA) | Self-test passed on the RTX 3050; it did not shorten the search |
| Encode and score overlap (0.5.0) | No gain on CPU-only test machines; needs a GPU to show |
| AV1 on any GPU, Intel Quick Sync, AMD VAAPI | Never run on hardware |
| ZFS cache reading | Seen working on the owner's host |
| AMD and Intel GPU readings | Untested; Intel GPU load is not reported |
| Health check on real damaged files | Generated faults only |
| Animation detector thresholds | Set from 64 labelled files of one library; held-frame and grain limits are provisional |
| Audio thresholds | Synthetic audio only |

## Security testing

Version 0.5.0 added sign-in. Before that release the code was reviewed and a local copy was tested.
`tests/test_auth.py` keeps every rule that came out of it checked, and `tests/test_account_setup.py`
those of the 0.6.0 sign-in changes, which were reviewed and tried the same way. Areas covered:

| Area | Tried |
|---|---|
| No session | Every route with every method, odd Host headers and paths, static files, malformed cookies and sign-in bodies |
| Sessions | Token storage, cookie flags, reuse after sign-out, role change, password reset and deletion |
| Roles | Every route as Viewer, as Operator and as a user who must still change the password |
| Cross-site | Requests carrying a valid session and a foreign Origin |
| Paths | Browse, queue, analyze, check, watch and scan with paths outside the media folders, links, odd characters |
| File names | Names with shell syntax, option-like names, quotes, newlines and markup through conversion, test and health check |
| Pages | Markup in file names, user names and imported files |
| Settings import | Wrong types, out-of-range values, folders outside the media folders, very large and deeply nested files |
| Size | Large request bodies and bodies without a length |
| Guessing | Repeated wrong passwords at sign-in and in the password change form |

Repeat this after any change to `vc/auth.py`, the gate in `vc/api.py`, or how paths and job options are
taken from requests. Findings that are not yet fixed are reported to the owner directly and are not
written into this repository, because it is public. Tests against a live installation need the owner's
written authorization.
