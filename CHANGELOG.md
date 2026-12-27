# Changelog

Newest first. Versions are calver Major.YY.DDDHHMM (UTC).

## 1.26.3611651 (2026-12-27)

### Fixed

- **The plugin now works when Dispatcharr runs its web and Celery parts in separate containers.** The two containers took the schedule from each other and ran the same check several times at once, so streams were checked more than once and the provider got extra connections. Scheduled checks now run only in the Celery container. After an update or a restart, the web container leaves a running check alone. Installs that run everything in one container behave as before.
- **"Permission denied" errors for files such as `pending_resume.json` are gone on those installs (#21).** The Celery container runs as root there, and the web container could not read the files it wrote. Each file now belongs to the user that owns the plugin's data folder. Files left behind by earlier versions are corrected when the plugin loads in the Celery container.
- **A saved schedule is no longer lost when the plugin cannot read its settings from the database.** After Save Schedule, the scheduler reads the settings once. If that read failed, the new schedule was dropped and the schedule from when Dispatcharr started came back. The current schedule now stays in place, and the plugin tries again every 30 seconds until the read works.
- **A scheduled check no longer runs on old settings when that read fails at its start.** It used the settings from when Dispatcharr started. If none were saved then, the check covered every channel group and had no time window. It now uses the last settings the plugin read successfully.

## 1.26.3581125 (2026-12-24)

### Removed

- **The plugin no longer sends usage counts.** Earlier versions sent the number of streams checked and a random install id to a server run by the author, and the setting was on by default. The code that sent them and its setting are gone, and the plugin sends no telemetry. The server stopped accepting reports on 2026-12-23, and everything it had stored was deleted. This answers the Plugin Hub audit (Dispatcharr/Plugins#722).

### Fixed

- **A schedule saved after Dispatcharr has started now runs without a restart.** If no schedule was saved when Dispatcharr started, the plugin did not start its timer. Save Schedule answered "Enabled", but in most cases the check did not run until the next restart. The timer now always runs and picks up a new schedule within about 30 seconds. A saved schedule that the plugin could not read had the same effect, and correcting it now works too.
- **Refreshing the Plugins page during a scheduled check no longer starts the same check a second time.** A refresh loads a new copy of the plugin. When the check used a time window, the new copy could resume the check that was still running, so every stream was checked twice at the same time. A new copy now sees that the check is still running and does not resume it.
- **Later scheduled checks run again after the plugin is reloaded during a check.** A copy of the plugin loaded while a check was running could keep treating that check as running after it had finished. It then queued every later scheduled check and never ran one. It now reads the saved progress again.
- **Two copies of the plugin loading at the same moment no longer compete to run the scheduler.** The copy that lost could log "gave up after 8 attempts" and remove a record that the other copy still needed. One copy per process now takes part, and the other leaves the records alone.

## 1.26.3521301 (2026-12-18)

### Fixed

- **A scheduled check that needs more than one time window now ends with the results of every window.** When the channel list did not fit in one window, the next window checked the streams that were left and saved only those. The report, the CSV export, Restore Recovered Channels, the rename, move and delete actions and the Stream-Mapparr trigger of the window that finished the list then saw only that part of the list. A channel whose streams were checked in different windows was judged on some of its streams, so a backup stream that played in the first window was not counted. The results of the earlier windows are now kept in `results_window.json` beside `results.json` and added to the results of the window that continues the list. If Dispatcharr restarts during a window, the streams already checked in that window are kept too. Earlier results of channels deleted since are dropped; if Dispatcharr cannot say which channels still exist, all the earlier results are kept, a warning is written to the log, and the window runs as usual.

## 1.26.3480123 (2026-12-14)

### Fixed

- **A stream check started with the button is no longer stopped by Dispatcharr's memory limit.** On Dispatcharr 0.34 the check ran inside a background worker process that Dispatcharr could replace after it used too much memory. The check then ended with no results and no error. The check now runs as a Dispatcharr task until it ends, and Dispatcharr does not replace a worker process in the middle of a task.
- **An interrupted check keeps the streams it finished.** Results were saved only at the end of a check. Each finished stream is now saved as it completes. If the check is cancelled, or Dispatcharr restarts, View Status says how many streams were checked and Export CSV exports them, labelled as partial.
- **View Status no longer shows a stopped check as running.** It detects that the process running the check has ended.
- **Cancel Stream Check works whichever Dispatcharr process receives it.** Before, it could report a check as cancelled while the check continued. A cancelled scheduled check still exports its CSV and changes no channels.

### Changed

- **A cancelled check no longer replaces the last finished results.** Rename, move and delete read those results, and a channel whose backup stream had not been checked yet could look dead. They now use the last check that finished. A scheduled check that stops because its time window closed still saves its results as before.
- **Dispatcharr asks you to allow "Run background tasks" when you update.** The button check needs it. The check uses one of Dispatcharr's background worker processes until it ends, and a second check cannot start while one is running. Cancel a running check before you reload the plugin.

## 1.26.3401200 (2026-12-06)

### Fixed

- **Scheduled checks no longer stop after a container restart when a process dies during startup.** The scheduler picks one Dispatcharr process to run it, using a short-lived guard file while that process takes over. If a process died while holding the guard, every other process gave up and no scheduled check ran until the next restart or plugin reload. A guard is now cleared when the process that wrote it is no longer running, or when it is older than 60 seconds.
- **A process that cannot take over the scheduler now logs a warning** saying it will not run scheduled checks until the plugin is reloaded. Before, this failure left nothing in the log.

## 1.26.3391240 (2026-12-05)

### Fixed

- **IPTV Checker finds ffprobe and ffmpeg on installs that are not the Docker image** (#33). When the FFprobe Path or FFmpeg Path setting is left at the Docker default and that file does not exist, the copy found on the system PATH is used instead, for example `/usr/bin/ffprobe`. A path typed into the setting is still used as typed.
- **A missing ffprobe no longer marks every stream Dead.** Each stream is now Skipped with the error type `FFprobe Not Found` and a message naming the path that was tried, so rename, move and delete actions leave the channels alone. The check is not retried, because retrying cannot find the file.
- **Validate Settings reports a missing or broken ffprobe.** It runs `ffprobe -version` on this machine and names the path when ffprobe cannot be found or does not run. It checks ffmpeg the same way when a blank-screen, frozen-video, silent-audio or closed-caption check is on.

### Added

- **The results CSV records how much of each stream the content check received (report only).** The decode used by the blank-screen, frozen-video, silent-audio and closed-caption checks now records the seconds that actually arrived, in the new columns `ffprobe_content_seconds_received` and `ffprobe_stalled`. A stream that stops sending part way through the sample reads `Yes` in `ffprobe_stalled` and stays Alive. To catch a stream that stops after several seconds, raise Blank-Screen Sample (seconds) past that point and raise Blank-Screen ffmpeg Timeout (seconds) to leave room for it, for example 15 and 30.

## 1.26.3302104 (2026-11-26)

### Fixed

- **The private state files are readable by their owner only.** Each save of the results, progress and resume files writes a fresh temporary file with owner-only permissions, and leftover temporary files from an interrupted save are removed at startup. This answers the Plugin Hub storage audit (Dispatcharr/Plugins#620).
- **The Streams Checked tally catches up after a failed first copy.** Legacy tally lines are counted once after a failed first copy, and the catch-up happens in the same process instead of waiting for a restart. Tally writes no longer interleave.
- **A failed storage check no longer touches the progress record.** A check that cannot read the storage folders logs one warning per process and leaves a running check's progress alone.

## 1.26.3301646 (2026-11-26)

### Changed

- **The plugin declares the `proxy_internals` capability.** IPTV Checker saves each checked stream's stats, such as resolution and bitrate, through a Dispatcharr method that is not part of the plugin API, and the Plugin Hub asks plugins to declare that. Nothing else changes.

## 1.26.3301619 (2026-11-26)

### Fixed

- **The settings page opens again when a channel group name starts or ends with a space** (#32). Such a name, next to the same name without the space, made Dispatcharr show "Something went wrong" ("Duplicate options are not supported") instead of the settings. The Channel Groups pick list now offers each name once, without the spaces, and choosing it selects the group either way.

### Changed

- **IPTV Checker keeps its private files in Dispatcharr's per-plugin data folder,** `/data/plugins/_data/iptv_checker/` (`iptv-checker/` after a Plugin Hub install). The last results, the loaded channel list, the windowed resume state, the original groups kept for Restore, the Streams Checked tally and the usage reporter's install id move there. The progress file and the scheduler's coordination files sit beside that folder in `/data/plugins/_data/`. The README section "Where IPTV Checker keeps its files" lists every file.
- On the first start after the upgrade the plugin copies the old files into the new folder. It never deletes or edits an old file, and a file already in the new folder is kept. The copy is recorded in `migrated.json` in the new folder.
- While a worker still runs the previous version, the scheduler takes the old and new coordination files, so a scheduled check does not start twice. The progress file is also written to the old `/data/iptv_checker_progress.json`, which earlier Stream-Mapparr versions read.
- The emailed report's fallback folder moves to `/data/plugins/_shared/newsflasharr/iptv-checker/`. `/config/iptv_checker`, the CSV exports in `/data/exports` and the settings file stay where they are.

## 1.26.3262133 (2026-11-22)

### Changed

- **One View Status button replaces View Check Progress and View Last Results.** It shows the running check's progress, or the last results when no check is running. A check whose progress file has not changed for 15 minutes also shows the last results.
- **Times you read use Dispatcharr's time zone.** The date in View Status, the CSV file name, and the CSV "Generated", start and end lines no longer show the container's UTC clock.

## 1.26.3251946 (2026-11-21)

### Changed

- **Requires Dispatcharr 0.34.0 or newer.** The plugin now uses the 0.34
  plugin manifest, so Dispatcharr 0.33 and earlier cannot install this
  release. Stay on 1.26.3121307 there. Your settings carry over.
- **Settings in collapsible sections.** The settings page is grouped into
  sections. Group selection, check behaviour, scheduling and the scheduled
  actions start open; the detectors, the actions and the advanced options
  start closed. Long help texts are split into short titled paragraphs.
- **Channel Groups is a pick list.** Choose group names instead of typing
  them. The list also offers one prefix entry per name prefix, such as
  `US:*` for every group starting with `US:`, and every pattern you saved
  earlier, including the old Group(s) to Check and Group(s) to EXCLUDE
  values. Matching is still case-sensitive. A new free-form pattern cannot
  be typed into the list. After adding or renaming a group, press the
  refresh control on the Plugins page to see it in the list.
- **Video Format Suffixes is a pick list** of UHD, FHD, HD, SD and Unknown.

### Fixed

- **A plugin reload now stops the previous scheduler loop.** Each scheduler
  loop can be told to stop on its own, so the loop started after a reload
  asks the old one to exit. The old loop finishes a check that is already
  running first.
- **Clear CSV Exports reports a partial delete as partial**, with a warning
  sign, instead of as a success.

## 1.26.3121307 (2026-11-08)

### Added

- **Optional closed-caption reporting.** A new setting, Report Closed Captions,
  records in the results CSV whether each stream carries closed captions or a
  subtitle track. It is off by default. The new `ffprobe_has_captions` column
  shows Yes, No, or a blank cell when the check could not decide. It uses the
  same ffmpeg decode pass as blank-screen, frozen-video and silent-audio
  detection, and it never marks a stream Dead. Yes means caption data is present
  in the stream the provider sends, not that the data contains text. An output
  profile that passes only video and audio removes a separate subtitle track.

## 1.26.3052213 (2026-11-01)

### Fixed

- **A dead stream no longer keeps the video details of an earlier check.**
  When a stream failed to connect (a timeout, 403 Forbidden or a refused
  connection), the check set its resolution to 0x0 but left the codec, frame
  rate and bitrate saved by an earlier check that played. Dispatcharr then
  showed old video details on a stream that does not play. A stream found dead
  for any reason now has its saved stream details cleared. Streams that are
  still dead are cleared on the next check; nothing needs to be done by hand.
  Stream-Mapparr reads a cleared stream as dead, as it did before.

## 1.26.2901902 (2026-10-17)

### Fixed

- **The report is written even when /config cannot be written.** Email Report
  and the scheduled report wrote the HTML report and its CSV only to
  `/config/iptv_checker`, which a stock Dispatcharr image does not let plugins
  write, so no report was produced there. They now use `/config/iptv_checker`
  when it can be written and `/data/iptv_checker/reports` otherwise, never
  `/data/logos`. Installations where `/config` already worked are unchanged.

### Changed

- The release archive now carries signed build provenance. Check a downloaded
  copy with `gh attestation verify iptv_checker-v1.26.2901902.zip -R
  PiratesIRC/Dispatcharr-IPTV-Checker-Plugin --signer-workflow
  PiratesIRC/Dispatcharr-IPTV-Checker-Plugin/.github/workflows/ci.yml`.

## 1.26.2831712 (2026-10-10)

One change to the 1.26.2831654 claim folder fix. The Plugin Hub refused
1.26.2831654 because that fix made the folder writable by every user, so this
version replaces it; everything else in 1.26.2831654 is included unchanged.

### Changed

- **A claim folder created by root is handed to the plugin's owner (#29).**
  Instead of making `/data/iptv_checker_fire_claims` writable by every user, a
  process running as root now gives the folder to the user that owns the
  plugin's own folder, which is the user the Dispatcharr workers run as. This
  also repairs a folder that root created earlier, the next time a root
  process writes a claim. Nothing changes when the plugin's own folder is
  owned by root, and the folder is never changed through a symbolic link.
  When the workers still cannot write a claim, the log prints an error with
  the `chown` command that repairs it, to run once as root.

## 1.26.2831654 (2026-10-10)

Three fixes and one addition.

### Fixed

- **Trigger Stream-Mapparr After Scheduled Check now finds a Plugin Hub
  install (#29).** The Hub installs Stream-Mapparr as `stream_mapparr`, while
  a copied folder is named `stream-mapparr`, and the step looked only for the
  second name, so on a Hub install it logged that the plugin was not
  installed and did nothing. It now looks for both, Hub name first.
- **The scheduler claim folder no longer blocks other users (#29).** Each
  scheduled run writes a claim file in `/data/iptv_checker_fire_claims` so a
  second scheduler loop does not run the same check. When a process running
  as root created that folder first, the Dispatcharr workers could not write
  claims, the check ran anyway, and duplicate scans followed. The folder is
  now made writable by every user (mode 1777) whenever a claim is written. A
  folder that root already created cannot be changed by the workers, so the
  log now prints an error with the one command that repairs it, to run once
  as root: `chmod 1777 /data/iptv_checker_fire_claims`.
- **A Skipped stream no longer has its stats set to 0x0 (#30).** Streams the
  check could not judge (rate limited, audio only, or a Streamlink-only
  address) were saved with a 0x0 resolution, which Stream-Mapparr reads as a
  dead stream. They now keep whatever stats they had. A stream already saved
  as 0x0 keeps it until a later check finds it alive or dead. Black screens
  are reported to Stream-Mapparr by clearing the stats, which Stream-Mapparr
  1.26.2821334 and later treats as dead.

### Added

- **Anonymous usage counts.** A new setting, Share anonymous usage counts,
  last in the settings and on by default, sends this plugin's Streams Checked
  total and a random id to the plugin author's counter so the README badges
  count every install. It sends at most once an hour, or ten minutes after the
  last report when a check has just recorded new work. No names, channels,
  streams, providers or settings are sent. Untick it to stop sending; this
  install's figures are deleted from the server the next time the plugin
  runs. Details are in the user
  guide under Anonymous usage counts.

## 1.26.2561754 (2026-09-13)

One addition.

### A finished scheduled check can hand off to Stream-Mapparr

A new setting, **Trigger Stream-Mapparr After Scheduled Check**, in the Auto-run
After Scheduled Checks section, off by default. When it is on, a scheduled check
that reached the end of its channel list calls the Stream-Mapparr plugin as its
last step, after every rename, move and delete, and Stream-Mapparr then runs
its own scheduled steps against the fresh results. A window that closed part
way through the list, or a session stopped from outside, does not call it.

Stream-Mapparr must be installed and enabled with its own Run After IPTV
Checker Scan setting on. When it is not installed the step logs one line and
does nothing; when it is disabled, or the call fails for any reason, the
failure is logged and the check still reports completion, because the scan and
its post-actions were already done.

Dispatcharr's event system could not carry this, since it drops any event name
outside its fixed list, so the hand-off is an in-process call through the
plugin manager, the same call Dispatcharr makes for its own M3U refresh event.

## 1.26.2481600 (2026-09-05)

Five changes. Two of them stop the plugin acting on stale or incomplete
evidence, one makes a whole class of unusable schedule impossible to save, one
is housekeeping for exported files, and one is a pass over the interface that
removed four statements that were not true.

Read the behaviour changes at the end before upgrading. One setting has been
removed, and several buttons have changed colour.

### A scan that was cut short no longer applies its verdicts

The scan runs in its own thread; the scheduled check only waits for it. That
wait ended either when the scan finished or when the scheduler was told to stop,
and the two were treated identically. Stopping or restarting the scheduler
therefore let the plugin carry on as though the scan had completed.

It did not act on partial data, which would have been the obvious guess. The
results file is written once, at the end of a scan, so while a scan is in flight
that file still holds the previous run's complete results. The plugin was
therefore re-applying an earlier run's verdicts at an arbitrary later time,
which can delete a channel that has since recovered.

A session that did not write new results now writes its CSV, which is the record
of what was probed, and stops there. No report is emailed, and no rename, move,
restore or delete runs.

**This happens more often than it sounds.** Opening the Dispatcharr Plugins page
causes a plugin discovery pass, which unloads every plugin, which stops the
scheduler. On the day this was released the guard fired for real twenty minutes
after deployment, on a scan 275 streams into 5,275.

### Schedules that can never run are refused, and described when they can

The schedule field checked only that an expression had five fields. It did not
look at what was in them. These were all accepted, reported as saved, and then
never ran:

| What you type | What used to happen |
|---|---|
| `0 25 * * *` | Saved. Hour 25 matches no hour, so it never ran. |
| `"0 22 * * 0,2,4"` | Saved with the quotation marks as part of the fields. Never ran. |
| `0 22 * * SUN,TUE,THU` | Saved. This plugin matches numbers, not day names. Never ran. |
| `0 22 * * 0,2,4,` | Saved. The trailing comma leaves an empty value. Never ran. |
| `0 22 * * 0, 2, 4` | Saved, and ran **on Sundays only**. The spaces split it and the rest was dropped silently. |

Each is now refused when you save it, with a message naming what is wrong.

Saving a schedule also shows what it means:

```
Cron Schedules: 0 22 * * 0,2,4 (Sun, Tue and Thu at 10:00 PM)
```

Anything the plugin cannot describe with certainty is shown as written rather
than guessed at.

**Day of week 7 now means Sunday**, as in standard cron. It previously matched
nothing, so a schedule written that way never fired.

### Old CSV exports can be deleted automatically

A new setting, **Delete CSV Exports Older Than (Days)**, removes this plugin's
own exports from `/data/exports/` once they pass that age. It runs straight
after each export rather than on a schedule, because files only accumulate when
one is written.

It defaults to **0, meaning keep everything**, so nothing is deleted unless you
ask for it.

Four rules apply, and each has a test:

- Only files named `iptv_checker_results_*.csv` are ever removed. That directory
  is shared with other plugins, and their files are not touched.
- The file just written is never deleted.
- At least one file always survives, so a small number cannot empty the
  directory.
- A failure to tidy up never turns a successful export into a reported error.

### The settings form, the buttons and the CSV record

An interface pass found four statements that were not true and corrected them.

**A setting that did nothing has been removed.** `scheduler_export_csv` had a
label, help text and a default of off, and no code read it. The scheduled CSV
export is unconditional by design, because that file is the record of what was
probed when a destructive action follows. The control promised the opposite of
the behaviour in both directions.

**The Scheduling heading advertised webhook actions.** The webhook feature was
removed from this plugin a month earlier and no code mentions it.

**The group selection panel described the danger backwards.** It said a typo
narrows a run. In exclude mode a pattern that matches nothing excludes nothing,
so the run covers every group, and all of them become eligible for the
scheduled rename, move and delete. The panel now says so.

**Seven confirmation dialogs claimed their action was irreversible.** Renaming
and moving are undone by Restore Recovered Channels. Those dialogs now say how
to undo the action instead, with one exception stated plainly: Restore does not
strip the video format suffix, because it acts on channels that failed rather
than on channels that play.

The form is now grouped under 17 headings rather than 15. The block of twelve
automatic actions split into three: what a run leaves behind, the channel
changes that can be undone, and deletion, which cannot.

The CSV preamble now says what the file is and that the hash lines are a
preamble a spreadsheet should skip, states what the run did before how it was
configured, renders settings as Yes and No rather than as Python values, and
**records which detectors ran and which automatic changes were armed**. All four
detectors are optional, so a report listing no blank screens previously meant
either that none were found or that nobody looked, and the file did not say
which. It also no longer fails when the results list is empty.

### A setting that is off is now read as off

Every boolean setting was read with plain truthiness. A value stored as the
string `false` is a non-empty string, so it was read as on. Nine of the
thirty affected reads gate a scheduled rename, move or delete.

All of them now use one parser, and the CSV record renders through that same
parser, so the file and the behaviour cannot disagree about what a setting says.

On the installation where this was found, Dispatcharr stores these as real
booleans, so the fault was not occurring there. It is a correctness fix for
anyone whose values are stored differently.

### Behaviour changes

> **A setting has been removed.** `scheduler_export_csv` is gone from the form.
> It never did anything: the scheduled CSV export always ran and still does.
> Your stored value remains in the database, unread.

> **Button colours have changed.** Red now marks only Delete Dead Channels, the
> one action that removes channels. The rename and move actions are orange,
> because Restore Recovered Channels undoes them. Clear CSV Exports is orange
> rather than red, because it deletes this plugin's own export files and no
> channel data.

> **A schedule that cannot run is now refused at save time.** If you have one
> saved, it is still loaded, because refusing it outright would leave an
> installation running nothing at all. You will see the error the next time you
> press Save Schedule, which is the point at which you can fix it.

> **A schedule written with day of week 7 now fires on Sundays.** It previously
> fired on nothing.

> **A boolean setting stored as the string `false` is now read as off.** If any
> of your settings were stored that way, an action you had switched off may have
> been running, and will now stop.

> **A scan stopped part way no longer emails a report or applies channel
> changes.** A window that closes normally still does both.

### Upgrading

Delete the old plugin on the Plugins page, restart the container, then import
the new zip. Your settings are preserved.

Nothing in this release requires a configuration change. The new export
retention setting defaults to keeping every file.

## 1.26.2402308 (2026-08-28)

- See the GitHub release for v1.26.2402308.

## 1.26.2201040 (2026-08-08)

- See the GitHub release for v1.26.2201040.

## 1.26.2191412 (2026-08-07)

- See the GitHub release for v1.26.2191412.

## 1.26.2191411 (2026-08-07)

- See the GitHub release for v1.26.2191411.

## 1.26.2191335 (2026-08-07)

- See the GitHub release for v1.26.2191335.

## 1.26.2191151 (2026-08-07)

- See the GitHub release for v1.26.2191151.

## 1.26.2181303 (2026-08-06)

- See the GitHub release for v1.26.2181303.

## 1.26.2171636 (2026-08-05)

- See the GitHub release for v1.26.2171636.

## 1.26.1851155 (2026-07-04)

- See the GitHub release for v1.26.1851155.

## 1.26.1841039 (2026-07-04)

- See the GitHub release for v1.26.1841039.

## 1.26.1741204 (2026-06-23)

Five fixes surfaced by reviewing the nightly CSV audit export. Two are
user-visible behavior changes (radio handling, low-framerate threshold); the
rest are correctness/audit fixes.

### Audio-only / radio streams are now Skipped, not Dead

Streams that ffprobe validates but that carry **no video track** - e.g. radio
stations like BBC Radio 1 - were being classified **Dead** (`No Video Stream`),
which meant the dead-channel rename/move/delete actions would tag, relocate, or
remove perfectly working audio streams. They are now classified **Skipped**, so
destructive actions leave them alone.

`Skipped` now has **three** triggers: Streamlink-only hosts, HTTP 429
rate-limiting, and audio-only streams.

> **Behavior change:** if you previously *wanted* audio-only channels removed,
> they will now persist as Skipped. Exclude those groups from the scan if you
> don't want them checked at all.

### PAL-safe low-framerate threshold (30 -> 24 fps)

The low-framerate flag previously triggered below **30 fps**, which mis-tagged
every 25 fps PAL/European broadcast (ITV, BBC, S4C, ...) and 24 fps film-rate feed
as `[Slow]`. The threshold is now **24 fps** (`PluginConfig.LOW_FRAMERATE_THRESHOLD`),
so only genuinely choppy streams qualify. NTSC 23.976 is safe too - `framerate_num`
is stored rounded to 1 decimal, so 23.976 -> 24.0.

> **Behavior change:** ~10% of alive streams in a typical run (the 24/25 fps
> population) are no longer eligible for the `[Slow]` rename / Slow group.

### CSV export fixes

- The export header no longer duplicates the `ffprobe_monitoring_seconds`
  column. It was hardcoded in the base columns **and** re-collected by the
  `ffprobe_`-prefix auto-collector, so it appeared twice (identical values, so
  no data loss, but it broke `DictReader`-based consumers).
- The audit preamble's `FFprobe Flags:` line now reports the flags actually
  used - both the probe and the preamble share `PluginConfig.DEFAULT_FFPROBE_FLAGS`
  instead of disagreeing fallbacks.

### "View Last Results" shows the check date

The summary now includes a `Checked: <date>` line (the check's completion
time, falling back to the results-file timestamp).

### Tests

- New `tests/test_csv_and_status_fixes.py` (no-dup header, PAL-safe low-fps,
  ffprobe-flags default, View-Last-Results date).
- `test_bitrate_calc.py::test_no_video_stream_is_dead` -> `..._is_skipped`.
- Full suite: **146 passing**, ruff clean. QA'd by a code-reviewer subagent.

### Upgrade notes

No migration, no saved-setting changes. Deploy both `plugin.py` and `plugin.json`
from `iptv_checker/` and restart the container. Verified live on real streams
(BBC Radio 1/1Xtra -> Skipped; ITV/WDIV -> Alive).

## 1.26.1721834 (2026-06-21)

Cosmetic / UX release: clearer terminology and a reorganized settings screen. No
functional behavior changes.

### "Black Screen" -> "Blank Screen" in the UI

Every user-facing reference to "Black Screen" / "Black-Screen" in the settings and
actions now reads **"Blank Screen" / "Blank-Screen"** (the detection toggle, the
sample/required/timeout fields, the handling section, the rename/move actions and
their buttons, and the scheduler toggles).

**Kept stable on purpose** (so nothing breaks): the internal setting/action IDs, the
detection logic, the `[Blank]` rename tag, and the destination group default
**"Black Screens"**. The classification value is still `error_type = 'Black Screen'`
in code - so the **results table and CSV still show "Black Screen"** (it's the stored
error code). That divergence is intentional, not a missed rename.

### Settings screen reorganized

The settings tab was getting unwieldy. Fields are now grouped by lifecycle:

```
Group Selection -> Check Behavior -> Blank-Screen Detection
-> Post-Check Actions  (Dead, Blank, Low-Framerate, Format, Restore - all together)
-> Webhook -> Scheduling & Automation  (+ an "Auto-run after scheduled checks" sub-section)
-> Advanced  (ffprobe flags / analysis duration / streamlink hosts moved here)
```

The two scattered black-screen sections are now distinct and sensibly placed (detection up in
the scan area, handling in Post-Check Actions); the previously-orphaned Restore
section sits at the end of the Post-Check block; and the ~11 scheduler toggles are
grouped under their own sub-header. Reordering is purely cosmetic - Dispatcharr keys
settings by id, so saved values are unaffected.

Also fixed a stale help-text reference ("Scheduler Timezone above" -> "Dispatcharr's
timezone"; that field was removed in v1.26.1721651).

### Tests

- New `tests/test_settings_schema.py`: freezes the field/action id set (a reorder can
  never silently drop/rename an id) and asserts no "Black Screen"/"Black-Screen"
  vocabulary leaks back into a user-facing label/description/button. Full suite:
  **141 passing**, ruff clean.

### Upgrade notes

No migration, no saved-setting changes. Deploy both `plugin.py` and `plugin.json`
from `iptv_checker/` and restart the container.

## 1.26.1582047 (2026-06-07)

- See the GitHub release for v1.26.1582047.

## 1.26.1421301 (2026-05-22)

- See the GitHub release for v1.26.1421301.

## 1.26.1362003 (2026-05-16)

- See the GitHub release for v1.26.1362003.

## 1.26.1221101 (2026-05-02)

- See the GitHub release for v1.26.1221101.

## 1.26.1161403 (2026-04-26)

- See the GitHub release for 1.26.1161403.

## 1.26.1081815 (2026-04-18)

- See the GitHub release for 1.26.1081815.

## 0.8.0 (2026-04-04)

- See the GitHub release for 0.8.0.

## 0.7.0 (2026-03-29)

- See the GitHub release for 0.7.0.

## 0.6.0c (2026-03-13)

- See the GitHub release for 0.6.0c.

## 0.6.0b (2026-03-13)

- See the GitHub release for 0.6.0b.

## 0.6.0a (2026-03-09)

- See the GitHub release for 0.6.0a.

## 0.5.1 (2025-12-21)

- See the GitHub release for 0.5.1.

## 0.5.0 (2025-12-17)

- See the GitHub release for 0.5.0.

## 0.4.0 (2025-12-08)

- See the GitHub release for 0.4.0.

## 0.3.1 (2025-11-11)

- See the GitHub release for 0.3.1.

## 0.3.0 (2025-11-10)

- See the GitHub release for 0.3.0.

## 0.2.1 (2025-09-25)

- See the GitHub release for 0.2.1.

### 0.2 (2025-09-24)

- See the GitHub release for 0.2.

### 0.1 (2025-09-19)

- See the GitHub release for v0.1.
