# Changelog

All notable changes to this project will be documented in this file.

The format is based on Keep a Changelog, and this project adheres to Semantic Versioning.

## [Unreleased]

## [2.27.0] - 2026-12-29

- Swiping or pressing Back on phones and in the installed web app now closes open
  modals, dialogs, filter sheets, and the mobile navigation drawer one layer at a time
  instead of leaving the page or exiting the app. Closing an overlay with its close button
  or Escape unwinds the extra history entry cleanly so Back continues to navigate normally.

- About's Database pipeline step now runs a bounded SQLite probe via `/api/debug/system` for owners (showing Connected when readable and Check when failing) and shows Owner only for public guests instead of permanently reading Not checked.

- System health now labels bird crop and garden child workers by role (such as `crop worker`) instead of repeating `python3.13`, and collapses repeated process names in grouped rows with counts (such as `crop worker ×3`).

- System health now refreshes its load history every 5 seconds while the tab is visible to match the backend's 5-second sampling interval, so chart points and current resource figures update one sample at a time instead of jumping once a minute.

- A notification sent after you reclassify a visit now names the bird in your notification language,
  also when you had named it by hand, and translates **Unknown bird**. It used to show the model's
  English label. (#1256)

- Public guests no longer see the owner update banner or sidebar update indicator, and `/api/update-status` now requires owner access.

- Live bird visits can survive a classifier worker restart. If a worker stalls
  or is reloading its model, waiting visits get a limited chance to continue
  when the worker is ready. The inference timeout starts when the worker takes
  the request.

- The Leaderboard remembers the time range you chose in this browser. Links that
  specify a range still open on that range and leave your saved choice intact.

- Unconfirmed new species stay in **Needs your call** as a single item when multiple
  detections arrive in a burst on the same day instead of dropping out after 3 sightings.
  The queue now counts distinct calendar days seen (default 3) and checks durable daily totals
  so already-established feeder regulars stay excluded on short-retention installs.

- Optional camera connection alerts now notify through your enabled notification channels when Frigate stops receiving frames from a monitored camera beyond a configurable grace window, and can send a follow-up alert when the camera comes back online (#1276).

- Checking a quarantined model profile no longer crashes the Models page when YA-WAMF is
  opened over plain HTTP: the attempt id is generated without `crypto.randomUUID`, which a
  browser only exposes in a secure context, so the check can run on a LAN address again.

- Re-checking a quarantined model profile no longer fails with HTTP 413 on installs served
  through the bundled nginx. Uploads that respect the limits the card states now reach the
  backend instead of being refused by nginx's 1 MiB default.

- Re-checking a quarantined model profile now retires the temporary CPU recovery worker
  and clears its degraded status as soon as the profile passes. Health, classifier status,
  and subsequent inference telemetry now return to the revalidated accelerator instead of
  staying stuck on the pre-check CPU recovery snapshot (#1284).

- Hovering a stacked bar on the Leaderboard's "Captures over time" chart now shows the
  total number of visible captures for that time bucket in the tooltip footer alongside
  the per-species breakdown.

- Searching for species in Settings (including the blocked-species picker) and reclassification pickers now matches capital and lowercase Cyrillic, German umlauts and sharp s, and accented Latin names reliably across cached, translated, and recorded detections.

- Model labels with dropped apostrophes (such as "Krupers nuthatch" or "Audouins gull") now resolve to their scientific and localized common names using the bundled model output mappings, clearing stale not-found cache entries, refreshing raw display labels and missing taxon IDs automatically, and localizing repaired detections in non-English views even without a cached iNaturalist translation.

- Keeping the Dashboard open on a large detection history no longer pushes Health to
  degraded by holding a database connection for seconds during **Needs your call**
  refreshes (#1291). New-species discovery now reads only the recent arrival window
  through the time index with indexed prior-history probes instead of scanning the full
  detections table twice, and `/api/events/review-queue` caches recent answers for
  30 seconds with single-flight coalescing and immediate invalidation on detection or
  settings changes.

- Clearing the Notifications history now removes completed and failed background job
  rows alongside saved notifications while leaving running jobs untouched, and Undo
  restores both. The page header now counts notifications and background jobs separately
  instead of labelling finished tasks as notifications.

- Idle systems with media cache size and per-species limits turned off no longer see
  periodic CPU spikes every 5 minutes from walking the entire media cache (#1293). The
  background sweep now skips redundant cache scans while limits are disabled, running
  orphan recovery on startup and hourly thereafter; when limits are enabled, directory
  walks use `os.scandir()`, reuse a single inventory pass per sweep, and log a warning if
  slow storage pushes a sweep past 5 seconds.

- Switching time spans on the Leaderboard now immediately cancels in-flight capture wall and species portrait requests for the previous period, preventing slow responses from overwriting the wall or portraits after you have already moved to another range (#1299).

- The Video analysis card in an open record now shows the species name in your selected language and naming preference (including custom common-name overrides and Unknown bird labels) instead of the raw English model label when the video result agrees with or was not compared against the snapshot (#1302).

- **Custom date range on Leaderboard and Audio history** (#1305): Choose **Custom** in the Leaderboard period bar or Audio history window bar to pick any inclusive **From** and **To** calendar dates (for example, from the start of the month to today), matching Explorer's custom date controls. Switching custom dates immediately cancels older in-flight requests, keeps guest history clamped to the configured public window, and validates missing or inverted ranges cleanly.

- Stopping, restarting, or updating the container no longer puts Intel GPU inference into CPU recovery on the next start. Classifier, crop, and Garden workers now exit cleanly on shutdown signals without running unstable native GPU teardown hooks, and worker supervisors no longer record crash quarantine files for intentional stops or pool restarts (#1306).

- A wrong name can now be blocked from any capture's full record, wherever it opens: choose **More
  actions → Block this species**. The record says what it will do first, then shows **Unknown bird**
  straight away with an **Undo**, as **Needs your call** does. It is for the owner only, and is not
  offered on an Unknown bird, a hidden capture or a name a person chose.

- **Last 7 days now draws 7 bars, and Last 30 days draws 30** (#1312): The Leaderboard's "Captures
  over time" chart had an extra bar on the left for the last few hours of a day that had mostly gone,
  often reading zero and pulling the average down. Each range is now today so far and the 6 or 29
  full days before it, on your own clock, so every earlier bar covers its whole day. **Last 24 hours**
  draws 24 hourly bars instead of 25, in the same way.
- **The whole Leaderboard counts those same days.** The rankings, calls heard, heatmap, photographs,
  comparison lines and weather follow the chart, and **Last 7 days** and **Last 30 days** now match
  Explorer's. Counts for a range can be a little lower than before, because part of an extra day is no
  longer included. Trends compare with a stretch of the same length 7 or 30 days earlier.
- **The weather lines show in India, Nepal and other places whose clocks are not a whole number of
  hours from UTC.** Temperature, wind and rain were missing from the Leaderboard's charts there.

- Explorer and Audio history reopen on the time range you last chose in this browser, and Explorer
  also keeps your **Visits** or **Captures** choice (#1313). Links that carry their own filters, or
  open one record, still open exactly as they say and leave your saved choice as it was. Species,
  camera and other filters are not remembered, so none is left hiding captures.

- While a video is analysed again, the frame counter on the capture card and in the record now counts the
  frames being read ("Frame 2/5"), so it agrees with the percentage and the bars beside it. It used to
  show where the frame sat in the clip ("Frame 59/202"), which looked like a run that was jumping about
  or far from done (#1319).

- The progress line above every page names what it counts in your language. The unit came from the
  server as an English word and stood untranslated in the sentence, so Russian read "2 из 5 frames"
  and every other language mixed in "frames", "items" or "detections" the same way. Each language now
  has a whole sentence for each kind of work, so the word agrees with the number ("2 из 5 кадров",
  "1 из 21 кадра") and the numbers are written as that language writes them. Imports count captures
  checked, a model download says how much of it has arrived ("42% downloaded", not "42 / 100 items"),
  and a kind of work the page has no word for shows the count alone. (#1320)
- The same line, and the Jobs list on Notifications, word the step a job is at in your language.
  Steps such as "preparing", "analyzing" and "archiving" were shown as the server's own words. A step
  the page has no words for reads "Processing work". (#1320)

- The live video analysis now names its birds as the rest of the app does: in your language, with your
  own renames and your choice of common or scientific names. This covers the frame being read, the bars,
  the final result and the browser notification, for video and snapshot runs alike.
  An unnamed bird shows as "Unknown bird" in your language instead of a raw "Unknown" or "Background"
  (#1321).
- A run that ends without a result no longer leaves the last frame's bird on the capture card as if it
  were the answer. The card says the identification is unchanged, or that the run could not finish.
- When a snapshot run skips an "Unknown" first guess and saves the next one, the final result now shows
  the bird that was saved.
- The Video analysis card in the record uses the same common name as the record's heading. The two could
  differ for one species, such as "Common Wood-Pigeon" and "Common Wood Pigeon".

- **Give a bird your own name from wherever you meet it.** Until now the common name could only be
  changed from a bird's record, so a bird you had only heard, or that was only reported nearby, could
  not be renamed at all. Open the species from Notable nearby, the Leaderboard or Audio history and
  select **Change the common name**. The new name shows at once, with no reload, and everywhere that
  bird is named, in every language; **Go back to** its original name undoes it everywhere. Calls in
  the Audio history list now open their species, too. Only the owner can rename a bird. (#1326)
- Your own names for birds are now used for calls heard, eBird's nearby reports, live updates and the
  About page, also when BirdNET-Go or eBird knows the bird by another scientific name. (#1326)

- The banner above every page and Notifications now say the same thing about video analysis. While
  clips were queued, the banner read "1 running · Queue depth not reported" with no bar, or followed
  the frames of a single clip, while Notifications showed "Pending: 23 • Active: 1, 411 / 435". Both
  now read one count, so the banner says "1 running · 23 queued", "411 of 435 captures checked" and
  draws the bar. Work that is only queued is no longer called running, a paused queue says why, and
  "Queue depth not reported" is kept for when the depth really is unknown. (#1328)
- The Batch analysis entry in Notifications no longer disappears for a moment each time a clip
  finishes, a new batch starts its own count instead of adding to the last one, and work still waiting
  in the database is listed instead of being called complete. (#1328)

- Birds that BirdNET-Go or eBird still lists under an older scientific name, such as *Corvus monedula*
  for the jackdaw, are matched to the right species. The bundled catalogue holds some of these names
  twice, and YA-WAMF used to give up on them.

- Clips from Frigate versions that add track numbers to their streaming file names play again. YA-WAMF
  refused those files, so the player showed an error.

- Dashboard's **At the feeder now** weather line now omits the `Visits ranged {low} to {high}` span when all visits in the window share a single displayed temperature (including readings that round to the same formatted value after unit conversion).

- You can choose when the daily **Analyse all unknowns** run starts. Set **Start time** under
  **Run automatically (daily)** in Settings; it uses the server's time zone and is 02:00 until you
  change it. Before, the run began every time YA-WAMF started, so an update could set it off while
  your feeder was busy. A restart no longer starts a run or moves its time.
- **Analyse all unknowns** is on the Dashboard too, beside **Work through the queue**. It is off
  while an analysis is running and shows how many visits are left. The message after pressing it,
  there or in Settings, is now one plain sentence in your language.

- Visitors who aren't signed in no longer see how busy your computer is. The CPU, GPU and Disk
  meters in the sidebar are now yours alone, and the addresses behind them no longer tell a visitor
  anything about load: `/api/system-telemetry` is for the owner only, and `/health` and
  `/api/classifier/status` leave out queues, timings and worker figures unless you are signed in
  (#1371). Container health checks and uptime monitors that read `/health` for its answer or its
  `status` keep working. **If a script reads more than that, such as `db_pool` or
  `event_pipeline`, send the owner's [bearer token](docs/api.md#authentication).** Nothing changes
  when sign-in is off.
- The old API key (`YA_WAMF_API_KEY`) now counts as the owner while public access is on, as it
  already did with public access off. Before, a script using it was answered as a visitor on pages
  visitors can also read.

- Check any capture on demand with a second bird model without keeping two models loaded in memory (#804). Download, select, or remove a second-opinion model under Settings → Identifying birds without changing your active model, choose when it unloads from memory (right after each check, 90 seconds default, 10 minutes, 1 hour, or keep loaded), then press Check on a record or in Needs your call to watch live stage progress, compare both models side by side, and apply a suggestion in one click; nothing is renamed automatically.

- Public links to a YA-WAMF dashboard now include OpenGraph and Twitter Card
  metadata for link previews, and `robots.txt` disallows owner-only pages
  (`/system-health`, `/diagnostics`, `/notifications`, `/jobs`, and
  `/observations/new`). Container images, the Unraid template, and the README
  now carry updated descriptions and search terms covering ONNX, OpenVINO,
  CUDA, BirdNET-Go, Garden wildlife, and Home Assistant.

- **The old diagnostics workspace routes are deprecated.** `GET /api/diagnostics/workspace`,
  `POST /api/diagnostics/clear`, `POST /api/diagnostics/dismissals` and
  `POST /api/diagnostics/dismissals/restore` keep working for now and are marked deprecated in
  [docs/api.md](docs/api.md). Use `/api/diagnostics/errors` and `/health` instead.

- The system status card shows free disk space beside the CPU and accelerator as a used-share
  meter, in the same formatted size System health reads out: amber below 5 GiB free and red
  below 1 GiB, where the figure itself says how much is left rather than leaving the warning
  to the bar colour, and the free and total sizes are read out as well as shown on hover.
  System health shows the same free and total disk reading below the memory reading, even
  when the load history cannot be read.

- **The two-container images end here.** From this release YA-WAMF is published as the single container
  only. If you still run `wamf-backend` and `wamf-frontend`, they stay on v2.26.5 and get no more
  fixes; the [migration guide](docs/setup/migrate-split-to-monolith.md) moves you across with the same
  settings and history.
- The Raspberry Pi image now moves to a new release only once every other image of it has passed its
  checks.

- **Owner-only per-capture diagnostic logs**: Bird and Garden record dialogs now include a quiet log icon button (owner-only, fetched on demand) opening a viewer with two views, **Timeline** and **Formatted JSON**, and icon buttons to copy, download or refresh the log. New captures record bounded, sanitized pipeline steps (with 14-day retention and automatic cleanup on deletion or privacy revocation), while older captures reconstruct their full timeline from saved database evidence.

- Garden captures waiting for your review now appear in the Dashboard's **Needs your call** panel, count towards its **Unresolved** figure, and open into a guided walkthrough modal (**Work through the queue**); pending captures can be confirmed and named in one step via the species picker, and both the walkthrough and Garden capture records support **Ask another model** (SpeciesNet whole-photo/crop models and the configured vision AI model) with one-click species selection.

- **Garden automatic naming holds distant small crops for owner review**: Animals whose tracked crop is smaller than 64 px on its longest edge (scaled to a 1280 px reference frame) now stay in **Needs your call** with a clear explanation (`crop_too_small`) instead of being automatically named from low-detail pixels. Privacy revocations, below-threshold dismissals, and existing confirmed captures keep their behaviour.

- **Health** now lists only what is measured wrong right now, each problem with what to do about
  it, and the sidebar counts the same problems. A problem leaves the list by itself once its check
  passes, so the old **Dismiss**, **Show dismissed**, **Earlier incidents** and **Clear error
  history** controls are gone, along with the warning history this browser used to keep.
- **Recent capture logs** on Health lists the newest bird and Garden captures with **All**,
  **Birds** and **Garden** filters, or birds alone while Garden animals is off. Each row says whether its log was recorded step by step or
  rebuilt from what was saved, and flags a capture where a step failed or was held back; select one
  to open its diagnostic log.
- **System snapshot** replaces **Diagnostics export**: select **Generate fresh snapshot** to have
  the server build one JSON file of every part's state, the connections, the problems measured now,
  the host's load and the newest capture logs, then view, copy or download it. Nothing is read until
  you ask. Diagnostics an earlier version saved in this browser are offered once for download or
  removal. See [Capture current evidence for a report](docs/troubleshooting/diagnostics.md#capture-current-evidence-for-a-report).

- **Owner-only Health and recent capture diagnostic contracts**: Added `GET /api/diagnostics/captures/recent`, `GET /api/diagnostics/health`, and `GET /api/diagnostics/snapshot` (see [docs/api.md](docs/api.md)) so Health can browse recent bird and Garden capture logs, surface live measured problems without historical incident noise, and export sanitized support snapshots without probing Frigate media.

- Added a searchable language picker with crisp inline SVG flags, diacritic- and English-name-aware filtering, IME-safe keyboard navigation, and accessible live-region status updates.

- Fixed the Frigate authentication hint in the setup wizard and visit records to
  name `FRIGATE__FRIGATE_AUTH_TOKEN`, matching the environment variable the
  backend actually reads.
- Improved the guided setup wizard with a dedicated Location and units step
  (persisting manual coordinates with reverse-geocoded region metadata and
  weather units), Home Assistant weather toggle and readiness checks, direct
  "Open in Settings" links from the Review step for credentialed integrations
  and notifications, honest storage cap and bird finder status in the Snapshots
  step, per-camera Feeder/Nest roles, first-run language syncing to backend
  defaults, an optional browser Frigate link field, and health diagnostics opt-in
  in Optional extras.

- The screen a record shows while its bird is being analysed again has been redrawn. The progress circle,
  which was cut off at the edges, is gone. In its place are a larger, sharper picture of the frame being
  read, the bird's name and its match beside it, and one row of bars in the app's own colours with the
  frame count in words underneath.
- When the run ends, the picture is the clearest frame of the bird it settled on rather than the last
  frame read. If the connection dropped and some frames never reached the page, it now says how many
  are shown instead of claiming that all were read.

- **Last 7 days in Audio history is now 7 days**: "Calls heard over time" showed an extra point on
  the left for the last few hours of a day that had mostly gone. **Last 7**, **30**, **90** and
  **365 days** are now today so far and the full days before it, on your own clock, and **Last 24
  hours** is this hour so far and the 23 before it. The list, the figures, the chart and the hour and
  weekday grid all count those same calls, and they match the Leaderboard's **Heard** ranking. Counts
  can be a little lower than before, because part of an extra day is no longer included.
- A page left open on one of these ranges moves on to the new day at midnight, as **Today** does, and
  a guest is told when the shared history starts later than the range they chose.
- **For API clients:** `days` on `GET /api/audio/history`, `/summary` and `/activity-heatmap` now
  counts local calendar days (`days=1` is the last 24 hours, opening on the hour) instead of exact
  multiples of 24 hours. For an exact length of time, send `start_date` and `end_date`. See
  [the API reference](docs/api.md).

- YA-WAMF no longer asks Frigate for the same old Garden recording every ten seconds. A capture saved by an earlier version looked changed because a detail had been added since, so its result was never saved and older captures waited behind it. The same mistake could stop such a capture's crop or species suggestion from being saved or reviewed.

- **Play Garden clips from the Dashboard and from motion captures.** Confirmed Garden captures found
  by the motion scanner now fetch and keep their Frigate recording clip using your Full-visit clip
  padding setting (checked against Frigate person events over that window) for owner-only playback,
  while Frigate-event Garden clips keep following your Public Access settings. Opening a Garden
  capture or expanding its visit from the Dashboard now offers **Play clip**, matching Explorer and
  bird visits.
- **Group Garden visits by when each capture ends.** Repeat Garden captures on the same camera now
  measure the visit gap from the previous capture's end time rather than its start time, matching
  how bird visits fold long events and closely following captures into one visit.

- When a bird's video finished being analysed again while its record or Explorer card was open, the bird's
  name switched to the English one until the page was reloaded. It now stays in the language you read the
  app in, and the spoken "analysis finished" message uses the same name.

- A name you give a visit is no longer replaced by a reclassification you asked for earlier. Queued
  videos can take several minutes, and the late answer used to overwrite the name typed meanwhile.
  Asking again after naming the bird still replaces it.
- An Intel or NVIDIA profile that passed **Check quarantined profile** stays approved after a restart,
  until it crashes again. Before, every restart put identification back on the CPU.
- GPU owners whose card was switched off by an older version's own shutdown get it back on upgrade.
  Those false crash records are moved aside, not deleted, and a card that crashes again is still
  switched off. See [the hardware guide](docs/setup/hardware-acceleration.md#check-a-quarantined-native-profile).
- Marking a capture as a favourite while the nightly cleanup is running now always keeps it.
- Cancelling an eBird export, or closing the page during any other slow request, no longer uses up a
  database connection for good. Five of these could stop the app from answering. The export also no
  longer holds a connection while it looks up names or while a slow download finishes.
- Garden rechecks that cannot run, such as photos whose Frigate event has expired, no longer retry
  every five minutes ahead of new motion scans, and no longer erase the result the photo already had.
- The daily analysis of unknown birds waits and tries again when other maintenance work is running at
  its scheduled time. Before, it skipped that day.

- You can share your settings without sharing your home. **Export without secrets** in **Settings → Storage & upkeep**
  saves preferences only: no passwords or keys, and no addresses, camera names, location, sign-in or notification
  channels. Importing such a file changes preferences and leaves everything about your own install as it was.
- Importing a settings backup checks it first and tells you what it did. A backup that could lock you out is refused. The
  import notes say when it turns sign-in off or shortens how long history is kept, and when a model or graphics device is
  not available on this computer.
- Pre-migration database backups now snapshot `species_catalog.db` alongside `speciesid.db` so custom species names are protected before schema upgrades.

- Saving Settings now sends only what you changed. Before, it sent the whole page, so saving one
  thing in a tab that had been open for a while undid settings saved since on another device.
- Something you change while a save is still on its way stays in the form and waits for the next save.
- **Refresh status** and **Disconnect** for iNaturalist no longer throw away your other unsaved changes.
- Settings that only make sense together, such as a location, a camera's row or a custom alert rule,
  are saved together, so two open tabs can no longer leave half of each.

- Setup and Settings now warn you when a restart will undo what you saved. The supplied Compose file
  sets the Frigate and MQTT addresses, and what it sets wins whenever the container starts, so an
  address corrected in the setup wizard worked until the next update and was then lost without a
  word. Both places now name what to change in your Compose file or `.env` as well.
- The setup summary checks the Frigate address you just entered. For up to a minute after a successful
  test it could still say "Could not reach: Frigate", about the address you had replaced.
- Restoring a full settings backup on another machine no longer loses the notes about what could not be
  carried over, such as a bird model that is not downloaded there. The import signs you out, and the
  notes went with the page. They now wait in Settings, under Storage & upkeep, after you sign in.
- The description of the storage limit in Settings uses the width of its card, instead of a narrow
  column on a laptop-sized window.

- Closing a video while it is still loading no longer replaces the whole page with "This page
  stopped working". A late answer about the clip or a share link can no longer break the page, and
  a closed player no longer tries to play again in the background.
- A clip you started keeps its sound when the player switches to another copy of it, to the full
  clip, or after Retry, and pausing a clip that is still loading keeps it paused. Only a browser
  that refuses to start sound makes the player start muted.

- Checking a model in Settings no longer says it failed after a minute while the check is still
  running, which happened with larger models on slower machines. Long AI analyses and Garden checks
  get more time too. If you use your own reverse proxy, its limit still applies.

- A heard species name is resolved from an index on audio detections instead of reading the whole
  audio history.

- Analysing a visit's video takes less time. The bird finder runs in its own process, and every picture
  sent to it was first turned into text and back, which on an Intel NPU took about half as long as
  looking for the bird. Pictures are now handed over as they are. What the finder sees is unchanged.

- Species names for an installed model are read from the catalogue once, and read again only when
  that catalogue file changes.

- Sending a picture to a classifier worker no longer turns it into a compressed PNG. The picture
  crosses as packed RGB bytes, the same way the bird finder already receives its pictures, and the
  worker sees the same pixels.

- The day's summary is read once and shared for a few seconds, including while several
  copies of the same read arrive together. Naming, hiding or deleting a capture drops that
  saved summary, so the next read counts the change.

- Visit and event lists can be answered from one covering index on detections.

- Event, visit, and review-queue pages now share in-flight Frigate event availability checks across concurrent requests, cap upstream Frigate lookups to 12 at once process-wide, and briefly cache upstream Frigate answers while always merging live local media state and keeping single-event lookups live.

- Repeated visit-list and event-list reads now share an auth-safe, short-lived single-flight cache inside their route handlers (invalidated immediately on capture changes, settings updates, and background broadcasts, and toggleable via `YAWAMF_READ_CACHE=0`), catalogue label caching is bounded, and per-connection SQLite page cache size can be tuned with `DB_CACHE_SIZE_KB`.

- Media cache sweeps skip sidecar files that have not changed since the last sweep, and forget a
  sidecar as soon as it changes or is removed. Idle sweeps are unchanged: with cache limits off,
  the cache is still not walked every five minutes.

- Media orphan recovery now scans cache directories in a single pass and skips statting or reading `.meta.json` sidecars for files whose filename already belongs to a live visit, eliminating multi-second hourly sweep stalls on large caches while preserving sidecar-remapped orphan safety. Cache size walks also use a single `os.scandir()` pass per folder.
- Garden motion collection now applies an adaptive ambient noise floor when a camera has continuous wall-to-wall motion (such as wind, rain, fog, or night IR grain), skipping sub-floor noise segments and advancing the cursor cleanly so peak animal movement is scanned promptly without recurring 10-minute backlog skips.

- Needs your call no longer rechecks the same species name on every recent capture.

- Naming several unknown birds in a row no longer starts a new day's-summary read and a new
  review-queue read for every click while the previous ones are still running. One of each
  finishes at a time, and a read nobody is waiting for is stopped.

- Naming several birds in Needs your call updates the card straight away and reads the day
  again once the clicks pause, instead of starting a fresh summary and queue read after every
  click.

- **Score again** no longer marks a visit **Owner confirmed**. The model chose that name, so the visit
  now counts as the model's work: it can ask for your review again, it follows the normal clean-up
  rules, and it moves to Garden if the model names a bird you keep. If you had already named the bird
  and the model agrees, your confirmation stays. Visits scored again before this update keep the mark
  they have.
- When a new name moves a visit to Garden, open pages now follow at once: the visit leaves bird
  history, and an open record says it moved. Before, it kept offering a **Move to Garden** that
  could only fail.

## [2.26.5] - 2026-12-11

- The Dashboard header now keeps the **Dashboard** title, the period switch,
  the live status indicator, and the owner action controls on one compact row
  instead of leaving an empty top band above the title and pushing the live
  status to the far right edge (#1184, reported by @darkslen1).

- The Explorer footer stays at the foot of the page. With a filter that matches
  few or no visits, the page used to scroll on past the footer into an empty
  screen: the spoken counts in the filter list escaped its scrolling box and
  stretched the page. The filter list now holds them, as does the data table
  under each chart, and a browser test checks that nothing on the main pages
  escapes a scrolling box this way. Separately, all overlays that pin page
  scroll now share one scroll lock, so closing overlapping overlays (such as a
  clip opened from a record) restores the page cleanly (#1228, reported and
  diagnosed by @darkslen1).

- Dismissing or restoring a warning or incident on the **Health** page now
  keeps your scroll position steady instead of jumping the page down to the
  dismissed items toggle (#1229, reported by @darkslen1).

- Manually naming or confirming a bird now shows its common name in your
  chosen language right away on the Dashboard and in Explorer instead of
  showing the English name until you reload the page (#1230, reported by
  @darkslen1).

- Picking a species in **Needs your call** after background analysis already
  identified that visit as the same species now confirms the species cleanly
  instead of returning a conflict and leaving the modal unable to confirm it;
  when background analysis named a different species, the modal refreshes to
  that species with a one-click **Confirm** button (#1232, reported by
  @darkslen1).
- Clicking **Skip for now** in **Needs your call** now moves past each capture
  once while keeping the queue total fixed instead of re-showing skipped
  captures in the same walkthrough and inflating the counter (#1234, reported by
  @darkslen1).

- A Record whose camera photo is in use no longer keeps an identical earlier copy of that photo
  that could not be removed. Remove now works on such a copy, and a photo scan that keeps the
  camera photo no longer marks a copy of it as the photo in use (#1233, reported by @darkslen1).

- Photo options in the record frame strip now explain why a non-active photo
  cannot be removed instead of showing "Choose another photograph before
  removing this one." for every protected option: a protected original frame
  says it stays with the capture, other server-protected options explain why
  they are kept, and non-protected options stay removable right away (#1233,
  reported and traced by @darkslen1).

- Watching a capture's video no longer loses your place. Closing the video
  returns to the record it was played from, and a record opened from "Needs
  your call" returns to the walkthrough at the same capture when you close it,
  with its position and Undo intact, so a species seen in the video can be
  applied straight away (#1241, reported and traced by @darkslen1).

- The CUDA image works on older NVIDIA cards again. A GTX 10-series card (or
  any Maxwell, Pascal or Volta card) quietly identified birds on the CPU,
  because the cuDNN in the image no longer supports it. YA-WAMF now checks the
  card at startup and, on one of these cards only, downloads once the last cuDNN
  that supports it (about 700 MB, checked against a fixed checksum), then
  switches to the GPU without a restart. Settings shows the download's progress
  and, if it fails, why. The CUDA check now runs a real convolution, so a GPU
  that cannot run the model is reported instead of passing (#1242, reported by
  @twig123, who also found the working cuDNN version).

- Automatic video analysis no longer gives up on a visit because it asked Frigate
  too early. It now waits the video analysis delay before looking up the event,
  and when Frigate still has no event it asks again a minute later whether or
  not full clips are enabled. Before, a visit analysed while the bird was still
  at the feeder fell back to its photo with "Frigate had no event or clip", even
  though Frigate wrote the clip moments later (#1243, reported and traced by
  @darkslen1).

- The update check, the install count, telemetry and health reports now go to
  `yawamf-telemetry.pownet.uk` instead of a `workers.dev` address, which some networks block
  by name. That block made the update check fail on every attempt. A saved address on the old
  host moves to the new one when settings load, and the old address keeps working for installs
  that have not updated yet (#1248, reported by @darkslen1).

- About no longer says "Up to date" when the update check could not reach the update service.
  It says "Could not check for updates", with the time of the last check that succeeded, and an
  update that check found is still shown. The log now names the reason, such as `timeout`, when
  the failures start (#1248, reported by @darkslen1).

- YA-WAMF starts even if a saved custom update address is malformed. About shows the failed
  check and the log gives the server and a reason while keeping credentials and raw error text private.

## [2.26.4] - 2026-12-05

- **Explorer says when a period reaches past the history you keep.** With a history duration
  under Settings → Storage & upkeep, clean-up deletes most older captures, so **All time** in
  Explorer counted the same as **Last 7 days** for an owner who keeps one week, with nothing on
  screen to say why. Under **When**, Explorer now says so whenever the chosen period reaches
  further back than you keep: "History duration is 1 week, so older days may be incomplete." The
  Leaderboard's sealed daily totals are unchanged. Guests do not see the line, because what they
  see is bounded by what you share with them. If your settings cannot be read, Explorer now still
  lists your bird visits, without that line, instead of showing only an error; when Garden animals
  is enabled in **Both**, it says Garden captures could not be loaded (with Retry, and a bird-only
  empty state when no bird visits were found) and loads them once settings recover, while a
  Garden-only view still waits for the settings and says why. Thanks to @darkslen1 for the report
  (#1133).

- Species cards opened from Notable nearby now mark which eBird reports eBird flagged as notable, both in the sighting list and in map popups, and include the notable count in the summary line so it matches the Dashboard (#1173, thanks @aav7fl).

- **Unknown bird gets its own neutral colour on the Leaderboard without taking a species slot.**
  With **Include Unknown bird** ticked, Unknown bird used to compete for the seven species colour
  slots, so a busy week of unidentified birds shifted every named species' colour and pushed a
  seventh named species into **Other**. Unknown bird now has its own dedicated neutral colour
  across **Captures over time**, **Species composition** and the capture wall share bar, while
  named species keep the exact same colours whether the box is ticked or not, and **Other** holds
  only named species beyond the seven slots. Thanks to @darkslen1 for spotting this on #1183.
  (#1176)

- **The Dashboard names itself once.** The top of the Dashboard used to print the period twice:
  "Today" as the large heading and again in the **Today | Last 24 hours** switch right beside it,
  while the page's own name sat above them in small print. The heading now reads **Dashboard**, at
  the size every other page's name has, and the switch alone says which period the figures cover.
  Each card still names the period it was counted for. Thanks to @darkslen1 for the report (#1184).

- **A bird too brief for Frigate to keep a clip no longer raises an issue on Health.** When
  automatic video analysis found that Frigate had no event or clip for a visit
  (`event_not_found`, `clip_not_found`, `clip_not_retained` or `clip_unavailable`), Health listed
  it as an issue that needs attention and the sidebar counted it, even though the visit had
  already been named from its snapshot. Now such a miss is listed under **Noted, not an open
  issue**, as **Frigate had no event or clip for a visit's video analysis.**, with how often it
  happened. It becomes an open issue only when misses are common among the last 50 automatic video
  runs: at least 5 misses, a quarter or more of at least 15 runs. That usually means recordings
  are off or kept too briefly. Every automatic run that finishes counts, including one that found
  its clip but could not name the bird, so the issue closes by itself once new runs find their
  clips. A background run that falls back to the snapshot still counts its miss. Video analysis
  you start yourself on one visit is not counted, and with automatic video analysis turned off
  only background runs are judged. A clip that would not decode, a run that took too long and a
  worker fault are still open issues from the first time, listed apart from a miss on the same
  visit. `/health` reports the judgement as
  `video_classifier.media_misses_common`, with `media_miss_count` and `media_attempts` (see
  [Health and diagnostics](docs/troubleshooting/diagnostics.md#frigate-had-no-event-or-clip-for-video-analysis)).
  Thanks to @byrnes-patrick for the report and the diagnostics file. (#1191)
- **A Frigate miss you dismissed while it was rare comes back once it is common.** Dismissing a
  notice about Frigate having no snapshot or no clip used to keep it hidden even after misses
  became common enough to be an open issue. Now it shows again as an open issue while misses stay
  common, and goes back to being dismissed once they are rare again. (#1139)
- **Video analysis you asked for stays yours after a worker restart.** When you asked for video
  analysis of a visit that was already queued and its worker restarted mid-analysis, the retry
  ran as ordinary automatic work: it no longer fell back to the snapshot as your request does.
  Now the retry keeps your request. (#1191)

- **Home Assistant shows today's visits.** The Home Assistant integration has a new
  **Visits Today** sensor that counts visits since midnight in Home Assistant's time zone. Its attributes
  include the day's captures, the number of species, Unknown bird visits and up to 30 of the busiest
  species, each with its visits, captures and when it was last seen. The live species list is capped at
  30 entries (15 KiB) and excluded from Home Assistant's recorder history so it does not bloat the
  database. The sensor uses the integration's credentials, so a dashboard can show the
  day with Public access switched off. The sensor requires YA-WAMF 2.24.0 or later.
  The example dashboard uses it in place of the rolling 24-hour count it used to label "Birds Today",
  and its Today card leaves out totals an older YA-WAMF does not send and says when the list is cut.
  See [the Home Assistant guide](docs/integrations/home-assistant.md#visits-today). Thanks to
  @aav7fl for the suggestion. (#1201)

- **Events say which model named the bird.** Signed-in owners now see the model behind each
  classifier-named bird in `GET /api/events`, visit responses, live updates, and under **Record ID**
  in the record dialog (`model_id`, `model_name`, `model_artifact_id`, and `model_output_index`).
  Older captures that already recorded a species catalogue artifact resolve their model name
  automatically, and new captures also store the model id directly so custom or unregistered models
  stay traceable. Non-model names (manual uploads, Frigate or audio fallbacks, rejected species, and
  captures you rename to another species) leave the model blank, while confirming the model's choice
  keeps it and undoing a rename puts it back. Guests never see these fields. Thanks to @darkslen1
  for the report (#1216).

- **A capture saved while the species lookup is slow or offline no longer gets a made-up scientific
  name.** When the lookup took too long (three seconds by default) or failed, a new capture or a video
  identification stored the model's own name, such as `European Robin` or
  `Lesser Goldfinch (Female/juvenile)`, as its scientific name. That kept it apart from the same
  species' visits and stopped the identity repair from filling the real name in later. Such a
  capture now keeps that name as its label and leaves the scientific name empty until a lookup
  succeeds. A model whose labels are scientific names, such as the iNaturalist-trained EVA-02,
  ConvNeXt, DINOv2, BioCLIP and RoPE ViT models, still saves the scientific name from its own label,
  now also when the lookup finds nothing. Captures saved earlier are not changed. Thank you to
  darkslen1 for reporting it (#1166).

## [2.26.3] - 2026-12-05

### Needs your call

- **Undo the last decision in Needs your call.** A quick click on the wrong species was saved at once, and the only way back was to find the capture again and pick once more. Now, after each decision, the dialog's header says what was saved, such as *Saved as Eurasian Tree Sparrow.*, with an **Undo** button beside it. Undo puts the capture back exactly as it was and takes you back to it in the queue, for a species pick, a confirmation, Unknown bird, **Not a bird, hide it** and **Block this species**. Undoing a block takes the species off the blocked list only if that block put it there and no later block of another capture still relies on it. The line stays until your next decision or until you close the dialog, and it never times out while you read it. If anything changed the capture after your decision, such as another tab or a finished video result, Undo says so and changes nothing. **Delete permanently** still cannot be undone. Thanks to @miroslawkluz for the suggestion. (#1179)
- **Skip for now sends a capture to the back of Needs your call.** Skipping only moved the walkthrough on, so the captures you skipped were first again the next time you opened the queue, ahead of ones nobody had looked at. On a busy feeder that meant the same hard few kept coming back. Now a skipped capture comes round once more at the end of the walkthrough, and a second skip leaves it for next time. The skip is saved, so the next time you open the queue, on any device, the captures nobody has looked at come first and the skipped ones follow in the order you skipped them. Skipped captures stay in the queue and in the count, still leave it when they fall out of the Dashboard window, and lose the skip once you decide, hide or delete them; Undo puts the skip back with the rest of the capture. While you work, the walkthrough checks with YA-WAMF, so a capture decided or hidden in another tab leaves it and is counted as no longer waiting, and it says the queue is clear only once that is true. **Not a bird, hide it** now always hides, so on a capture someone else already hid it no longer shows it again. Thanks to @darkslen1 for the report and the careful trace. (#1183)
- **Needs your call no longer says "Saving the skip." for ever.** When the server refused a skip
  because the capture had just been decided or hidden in another tab, and the capture then came
  back into the queue, the summary kept saying it was saving. It now says the skip was not saved,
  so that capture may come first again next time.
- **Undoing a block lets the capture leave the walkthrough.** After **Block this species** and
  **Undo**, a capture decided or hidden in another tab stayed on screen with its buttons until the
  walkthrough ended. It now leaves as soon as the queue no longer lists it.
- **Needs your call answers faster on a long history.** The queue is read again after every
  decision, and that read now goes straight to the window's captures instead of walking the whole
  history: under 1 ms instead of about 40 ms on 200,000 captures.
- **The species picker opens on your feeder's own species, and nothing else.** In **Needs your call** and in **Pick a different species** on a record, the list under **Seen at this feeder** was topped up to twenty with model labels this feeder had never recorded, with the same one-click **Identify**, so a stray click could name a bird wrongly and the padding pushed real visitors off the list. The list now holds only species recorded on a visible capture here, most recorded first, up to fifty, so a well-watched garden's rare visitors fit too. Unknown bird and blocked species are left out, and so is the species the capture already carries. Typing still searches every species, under **All species**. A feeder with no history yet says so and points at the search, and one whose only species is the capture's own says there are no others yet. The Explorer's bulk species picker and the species for a counted bird open the same way. If the list cannot load, it says so instead of showing model labels. `GET /api/species/search` with an empty `q` now returns only recorded species (see `docs/api.md`). Thanks to @darkslen1 for tracing it. (#1175)
- **The species picker opens faster, and never offers a species you blocked.** "Seen at this
  feeder" is ranked from one index instead of every capture, three to four times faster on a long
  history. A recorded name that the name lookup only now recognises as a blocked species is left
  out, so a click on it can no longer be refused.

### eBird

- **eBird sightings link to their checklists and say how many birds were seen.** Each nearby report now opens its eBird
  checklist, counts read **1 bird**, **5 birds** or **Present** instead of "x1" or a blank, a place with several
  checklists groups them under one row you can expand, and **Show all places** reveals the rest instead of cutting the
  list off. Thanks to @aav7fl for the suggestions. (#1173)
- **A species card opened on a subspecies group lists that bird's recent sightings.** Notable
  nearby lists rare reports as birders entered them, sometimes as a subspecies group such as
  **Fox Sparrow (Red)**. Opening one showed no recent sightings, because the card asked eBird
  for the group, and eBird answers that question only for a whole species. The card now asks for
  the species the group belongs to, so it lists every nearby Fox Sparrow report, the group's
  included, each still marked with what eBird decided about it. A card opened from Notable nearby
  also uses the eBird code the report carried rather than looking its name up again. Thanks to
  @aav7fl for testing the first fix and finding this one. (#1173)
- **A species' recent eBird sightings include the reports eBird has not reviewed yet.** Notable
  nearby already listed unconfirmed rarities, but opening one showed no recent sightings until
  eBird's reviewers had accepted the reports, which can take days. The species card and a record's
  reference now ask eBird for those reports too, and say what eBird decided about each one, the
  same in the list and on its map pin: **Valid observation**, **Unconfirmed, not reviewed yet**,
  **Not confirmed by eBird reviewers**, or **Unconfirmed** when eBird does not say whether anyone
  reviewed it. A report eBird gives no verdict on is shown without a claim either way. When a report
  is still waiting, a line under the list says eBird's reviewers may still reject it. Thanks to
  @aav7fl for the report. (#1173)
- **Visitors' eBird searches stay on your feeder's area.** With public access on, a visitor could
  send their own coordinates to the eBird sightings and notable reads and spend your eBird key on
  any place in the world, with no limit on how often. A visitor's search now always centres on the
  location at the precision you share, and both reads are held to the guest rate limit like the
  other public pages. As the owner you can still search another place, but only at a real
  coordinate (see [the API reference](docs/api.md)).

### Leaderboard and refills

- **Record a refill before the first bird of the day.** On an early **Today** with no visits yet,
  the Leaderboard still says "No visits yet today", and now shows the chart and **Record a refill**
  beneath it. The refill is marked on the empty chart once it is saved. The chart's count axis also
  steps in whole captures, so a quiet or empty day no longer reads "0 0 1 1". Thanks to
  @miroslawkluz for the report (#1174).
- **The refill dialog offers your cameras when every Frigate camera is watched.** With no camera
  chosen under **Cameras to watch**, the dialog offered only **No camera**, and a refill naming a
  camera was refused. It now asks Frigate for its camera list, as Settings does, for the dialog, the
  API and the MQTT refill topic. If Frigate cannot be reached, the dialog says why only **No camera**
  is offered. `GET /api/refills/cameras` returns the list (see [the API reference](docs/api.md#feeder-refills)).
- **Include Unknown bird now changes Captures over time too.** On the Leaderboard, ticking
  **Include Unknown bird** updated the table, the composition and the heatmaps, but Captures over
  time kept Unknown bird inside **Other** until you changed the period. The chart now reads its
  series again as soon as you tick or untick the box: ticked, Unknown bird has its own series and
  **Other** holds only the species without a colour of their own; unticked, it is as before. Only
  the chart is read again, so the rest of the page stays as it is, and an answer for an earlier
  click never replaces a newer one. Thanks to @darkslen1 for tracing it. (#1176)
- **A photograph on the Leaderboard's wall opens the capture it shows.** Clicking or tapping a
  photograph under "Photographs of recent visits to this feeder" used to open the species, whose
  **Recent captures** lists only the five newest, so the visit you picked was often not there, and on
  a phone it could not be reached at all. Each photograph now opens the record of that capture in
  Explorer, on mouse, keyboard and touch, including visits the rankings do not name. The species is
  still one step away: its rankings row, the pinned **Open {species}** and a new **Open {species}**
  button in the photograph's preview beside **Open the record**. Tab reaches the preview's actions.
  Thanks to @darkslen1 for the report and the trace (#1185).
- **A deleted refill stays deleted.** A refill sent over MQTT as a retained message came back after
  the next reconnect or restart, because the broker delivered the message again. YA-WAMF now
  remembers up to 500 event IDs from deleted refills and refuses a message that carries one.
  See [Feeder refills over MQTT](docs/integrations/feeder-refills-mqtt.md#retained-messages).

### Audio history

- **Audio history stays on screen while it refreshes.** Hiding a call, restoring one, hiding several
  at once or pressing **Undo** used to swap the whole call log for loading rows and the figures for
  placeholders until the page had been read again, so the page flashed. Now the call you hid or
  restored leaves the list at once, the rest of the list and the figures stay where they are, and
  the counts change when the new reading arrives. The **Refresh** button shows that the page is
  busy. If that reading fails, the earlier one stays and the page says it may be out of date. A
  language change and an ordinary guest refresh keep the list on screen too. If a call is hidden,
  guest Audio history clears the shared reading until it can refresh. A different window, filter,
  search or page still shows the loading rows. Thanks to @darkslen1 for tracing it. (#1186)
- **Audio history no longer says "No calls match" while it still counts calls.** Hiding the last
  call on a page left an empty list under a non-zero total while the list was read again, and after
  a failed refresh. The page now says no calls are left on this page and that the list is being
  read again, or how to read it again.

### Health, storage and Settings

- **A slow save is no longer cut off at 6 seconds or blamed on your disk space.** When saving a
  capture took more than 6 seconds, YA-WAMF stopped the save and Health said **A visit was named
  but could not be saved**, with advice to check free space, even when the disk had room and the
  database had already kept the capture. Now a save past 6 seconds is not stopped there; it keeps
  the 90 seconds every Frigate message already has, and Health records **Saving a capture took
  longer than usual.** as a notice without changing the Health verdict. A save that stops with an
  error now says **Saving a capture stopped with an error.**, that the capture may be missing,
  and to check first that the data folder is not full or read-only. Thanks to @byrnes-patrick for
  the report and the diagnostics file. (#1191)
- **Space used and Archived favourites no longer say "Measuring…" with no end.** If the storage
  measurement never finished, the server kept calling it running, so the page waited ten minutes
  and Retry went back to the same stuck measurement. Now a measurement that has not finished
  within two minutes is reported as not finished, with **Retry**; one that finishes in time still
  shows its figures. While the earlier measurement is still running, Retry waits on it again
  instead of starting a second one. After a few seconds of measuring, the page says that a large
  media folder on a busy disk can take a few minutes. No figure is shown until one has been
  measured. Thanks again to @byrnes-patrick. (#1191)
- **An open Settings tab no longer undoes a block.** Blocking a species in **Needs your call**, or
  pressing **Undo** on that block, and then saving any setting in a Settings tab opened earlier used
  to write the tab's old blocked list back, so the species came off the list again (or went back on).
  A save now applies only the blocked species and labels you added or removed in that tab, and a
  Settings tab whose blocked list you have not edited follows a change made elsewhere as it happens.
  See `blocked_species_base` in [the API reference](docs/api.md).
- **Old Settings addresses for Health open Health straight away.** `/settings#health` and
  `/settings/#health` took several seconds and could stall, because Settings rewrote the address in
  a loop. With unsaved changes, Settings now asks once before leaving.

### Video analysis, backups and hardware decode

- **Video analysis keeps up with new birds, and stops when you turn it off.** On a busy feeder the
  video queue could fill to its 1,000-job limit and stay there: every restart, and every minute in
  between, refilled it from the oldest waiting captures, so a bird that had just arrived waited behind
  days of older work, and the work carried on after automatic video analysis was turned off. Now each
  waiting job records who started it (automatic analysis, your own request, or **Analyse all
  unknowns**). Your own requests get priority and automatic work runs newest capture first. Waiting
  jobs come back from the database 200 at a time instead of refilling the whole queue. With automatic
  analysis off, automatic jobs are no longer run: they go back to not analysed, so you can still
  analyse any of them by hand, while your own requests and batch runs carry on. Automatic work whose
  capture is more than a day old goes back to not analysed instead of waiting forever, and a waiting
  job on a hidden capture is cleaned up even while the queue is busy. Health and the Jobs lanes now
  report the jobs waiting in the database separately from the memory queue
  ([video analysis](docs/features/video-analysis.md#waiting-work-and-the-backlog)). Thanks to
  @darkslen1 for the detailed report and code trace. (#1213)

  **Before you update**, let any video batch finish or start it again for the remaining captures
  after updating. Waiting jobs from an older version count as automatic. If automatic analysis is
  off or a waiting capture is already more than a day old, its job returns to not analysed.
- **Clearer automatic video analysis status.** The Jobs banner separates captures in the queue from
  captures waiting to enter it and notes when a waiting count is older than two minutes. Health now
  summarises video jobs cleared automatically, the daily analysis setting explains when automatic
  runs pause and how to run analysis yourself, and individual records note when automatic video
  analysis did not run. (#1213)
- **Skip redundant database backups when no schema changes are pending.** Startup now checks whether
  any migrations need to run before taking a pre-migration copy of `speciesid.db`, avoiding repeated
  full-database writes on routine restarts while still creating a verified restore point before any
  real schema upgrade.
- **Prevent Intel GPU motion-decode crashes and core dumps.** Fixed a shutdown race in the Intel
  image's bundled hardware decoder (`yawamf-ffmpeg`) where the VA-API decode context could be freed
  while frame download was still finishing, disabled core dumps on decoder child processes, and
  retried a one-off startup probe signal crash before falling back to CPU decode.

### Names, history and the API

- **A name YA-WAMF cannot look up is no longer saved as a scientific name.** When the species lookup
  found nothing, automatic identifications, the taxonomy repair, manual corrections, uploads and
  BirdNET-Go calls could store a common or made-up name in the scientific-name field. They now
  keep that text as the capture or call's name and leave the scientific name empty. Captures
  saved this way earlier are not changed.
- **A visitor's shared history starts at the same moment on every page.** Some older installs
  stored capture times with a time zone offset, and those were compared as text, so the visit list,
  the capture list, the daily summary's latest capture and a record found by its id could show a
  visitor a capture from just before the shared history began, or leave out one just inside it.
  The visit and capture lists, their counts, the charts, the Leaderboard and the daily summary now
  admit captures to a visitor's window by their real UTC time, as the daily summary's species rows
  already did, and still use the time index.
- **The daily summary says when each species was last seen.** Each species in
  `GET /api/stats/daily-summary` now carries `last_seen`, the time of its newest capture in the
  window: the same capture as its `latest_event`, with hidden captures left out and a guest's
  shared window applied as for the rest of the summary. With `window=today`, a script or a Home
  Assistant sensor that is not signed in can read the whole day's visits, captures, species and
  each species' last sighting in one request, instead of paging through visits 50 at a time. The
  API reference now says that guests get at most 50 results per request from `GET /api/events`
  and `GET /api/visits`, and points to the daily summary for a day's totals (see
  [the API reference](docs/api.md#statistics)). Thanks to @aav7fl for the suggestion. (#1187)

### Development and testing

- **The backend test gate allows fifteen minutes instead of ten for application tests.** Nothing
  changes for someone at their feeder. As the application test lane grew past 7,100 tests, recent
  green runs took 439 to 554 seconds on GitHub-hosted runners and a slower runner timed out at 600
  seconds with 88% finished and nothing hung. Raising the lane deadline to fifteen minutes and the
  backend workflow job limits to twenty-five minutes keeps headroom for slower runners while still
  catching a real teardown hang.

## [2.26.2] - 2026-12-01

### Names and search

- **Audio history search is easier to use.** The search field showed two clear buttons in Chrome and Edge; it now shows only its own. The **Species** filter now finds a call by its scientific name, as the search box already did, so `Coloeus monedula` finds your jackdaw calls in either place. Both also find a call by another name the bundled species list holds for the bird, such as its name in another language or an older name, so "Eurasian Jackdaw" finds calls shown as "Western Jackdaw" and "Dohle" finds them with the page in English. What each call is shown as does not change. Thanks to @darkslen1 for tracing all three. (#1164, #1167, #1162)
- **Blocked species are shown in your language.** Each one in **Settings → Identifying birds → Blocked labels** kept the language it was added in, so a list built up over time mixed Russian, English and Italian names. The list now shows every species in the page's language and changes with it, without a reload, and **Saved before the block** and the notification species filter follow it too. Showing a name never changes what is saved: blocking still matches the saved name, the scientific name and the taxon, so a camera label or a BirdNET-Go call in any language stays blocked. A species you block from now on is saved under one name, whatever language the page is in. Thanks to @darkslen1 for tracing it. (#1165)
- **A name nothing could identify is no longer saved as a scientific name.** When iNaturalist did not know a searched name, the species search offered the searched text as its scientific name, and blocking it saved an entry such as "Tristrams starling (Tristrams starling)" that looked identified but was not. The search now leaves the scientific name empty when no lookup resolved it. Entries already saved that way, with the same text in both names and no taxon, are tidied when the settings are read: the text stays, and the species stays blocked. **Block this species** on a capture named only by such a label saves it the same way. Thanks to @darkslen1 for the report. (#1166)

### Explorer

- **The Explorer says how many visits and captures it found, together.** Before, its count gave only the figure for the view you were in, so seeing both meant switching between **Visits** and **Captures**. Now **Visits** reads, for example, *94 visits, from 107 captures*, and **Captures** reads *107 captures in 94 visits*, for the same filters, period and camera. Both figures of a pair always come from one reading, so they always agree. Visits reads them with its list. Captures shows its list and capture count first and adds the visits when they have been counted, which can take a moment on a long history, so the list never waits for it. With a filter that picks single captures, such as **Favourites**, the two views can differ: a visit with one favourite counts all its captures under Visits, while Captures lists only the favourite. `GET /api/visits` adds `capture_total`, and `GET /api/events/count` adds `visit_count` when asked with `with_visit_count=true` (see `docs/api.md`). Thanks to @miroslawkluz for the suggestion. (#1152)

### Bird finder

- **The bird finder's device check finds the small birds the finder finds.** With **Wide frame (RF-DETR Nano)**, the automatic device check after an update could report that the CPU found no birds in the saved photos, even though the finder had cropped a bird from every one of them. The finder then stayed on the CPU for days and Health read Degraded. The check ignored any bird smaller than 64 pixels across, while the finder keeps birds down to 24 pixels, so a set of photos with only distant magpies looked empty. The check now counts birds by the finder's own rule. A check that still finds no birds tries again after half an hour when newer photos include frames where the finder found a bird, rather than waiting four hours or more. A graphics or NPU device is still used only after it matched the CPU on bird photos.

## [2.26.1] - 2026-11-30

### Language

- Bird names now change language at the same moment as the rest of the page. After #1132 the names followed a new language, but a second or two after the labels, so for a moment the page showed new-language labels beside old-language birds. Choosing a language now reads the names on screen in it first and switches the labels and the names together; the language picker and Settings say "Changing to …" while that happens. If the names are slow or cannot be read, the page still switches within about two seconds and the names follow as soon as they arrive. Heard calls change with them too, including the calls the Explorer shows between visits with Heard calls on, and the species' reference pictures stay on screen through the change instead of blinking to a blank circle.

- Heard calls of a species the camera has never identified now show in your language. Until now Audio history, the **Heard** card and a visit's heard calls kept whatever language BirdNET-Go was set to for those species, so a Russian BirdNET-Go showed "Ворон" for a raven even with the page in English or Chinese. The name now comes from the scientific name BirdNET-Go sends, read from the bundled species list and your eBird names with nothing fetched from the network, and a name you gave the species yourself applies here too. Searching Audio history finds those calls by the name they now show, as well as by BirdNET-Go's own name. See [the BirdNET-Go guide](docs/integrations/birdnet-go.md#species-names-and-birdnet-gos-language). Thanks to @darkslen1 for tracing it. (#1160)

- YA-WAMF can now be translated by anyone, one part at a time. A new [translation guide](docs/development/translating.md) says where the words are, how the glossary, placeholders and plurals work, and how to see a translation in the app. A new language starts as a draft that is checked on every pull request but left out of the language pickers until it is complete, so a half-finished translation never reaches your feeder. Polish is set up as the first draft (#1153). Nothing changes in the nine languages the app already has.

### Needs your call and blocked species

- **Block this species** now clears the suggested name on the capture you are reviewing and keeps it open as **Unknown bird** so you can choose the right species. Blocked species stay out of new-species suggestions. **Unresolved** now shows how many extra new-species suggestions are waiting in **Needs your call**. (#1146)

- **Settings → Identifying birds → Blocked labels** now shows, for each blocked species, how many saved captures still use its name, with a **Review in Explorer** link that opens those captures. A capture named before its species was blocked keeps the name, and until now only a search in Explorer found it. Nothing is renamed for you: other captures of that name may be right. The count comes from the new owner-only `GET /api/settings/blocked-species/leftovers`; see [the API reference](docs/api.md). (#1146)

### Counts that agree

- The Leaderboard's **All time** now counts **visits**, like Today, Last 24 hours, Last 7 days and Last 30 days. It used to switch to captures, so a bird that sat on the feeder for a minute looked far busier in All time than in any other range. The top species, the share bar, the totals and the table all use the same visit rule in every range now, and All time also shows **Confirmed by you** and species that need a check. All time still has no trend, because nothing comes before it. Counting visits over a long history takes longer than counting captures did (about two seconds for 200,000 captures on a small desktop processor), while Last 7 days and Last 30 days load faster than before. `GET /api/leaderboard/species` accepts `span=all`; see [the API reference](docs/api.md). (#1148)

- **Species means the same on the Dashboard and the Leaderboard.** An Unknown bird is not a
  species, so the Dashboard's **Species** no longer counts it, and the Leaderboard leaves it out of
  its **Species** figure and the "N / M species" beside it even with **Include Unknown bird** ticked
  (its row still shows in the table). The two pages used to differ by one whenever the window held
  an Unknown bird (#1146). The count of Unknown birds, and the reason Visits can fall when one is
  named, now sit under **Species** as "plus N Unknown birds"; in v2.25.0 they were under **Visits**.
- **Visits says how many captures it was folded from.** Under **Visits** the Dashboard now shows
  "from N captures", so the raw total sits beside the visits without replacing them (#1152).
  `GET /api/stats/daily-summary` adds `species_count` and `capture_count`, read with `visit_count`;
  `top_species` and `total_count` are unchanged ([API](docs/api.md)).

- **A capture listed under its species in Explorer's Captures is now under the same species in Visits.** A capture saved while iNaturalist could not be reached is named from the bundled reference, which has no taxon id. Captures found it under its species through the taxonomy cache, but Visits looked only for a stored id, so the visit was missing and the species counted 0 there. Visits and its counts now read the cache the same way. (#1155)

## [2.26.0] - 2026-11-29

### Before you update

- **Switch to one container before your next upgrade.** v2.26.0 is the last release of the split `wamf-backend` and `wamf-frontend` images. Follow the [split-to-monolith migration](docs/setup/migrate-split-to-monolith.md) to keep your settings and history. The default UI and API port is still `9852`. Update any clients using the old direct backend port `8946`.

### Feeder refills

- YA-WAMF can now keep a record of when you refill a feeder, so a jump in visits afterwards has an explanation beside it. This release adds the store and an owner-only API: `POST /api/refills` records a refill now or at a time you give, for one camera or none, with an optional note; `GET /api/refills` lists a window of them; `DELETE /api/refills/{id}` removes one for good. The same automation event sent twice, or two refills of one camera within 15 minutes, is recorded once. Refills sit in their own table and never change your detection history; guests cannot see them. Markers on the Leaderboard timeline and a **Record a refill** button follow. See [the API reference](docs/api.md#feeder-refills) (#946).

- The Leaderboard now marks feeder refills on its timeline, so a rush of visits after you fill a feeder has its explanation beside it. Choose **Record a refill** under **Captures over time**: the time starts at now, the camera is chosen for you when you have only one, and a short note is optional. Each refill in the window is a dashed line with a triangle at its top, named in the chart's key; the chart's table lists each refill's exact time, and one line says when you last refilled ("Last refilled 3 days ago (birdcam)…"). A refill can be deleted from **Refills in this window** after a question that says it is permanent, then recorded again; it cannot be edited. Guests see no refills and their page asks for none. See [Feeder refills](docs/features/feeder-refills.md) (#946).

- A Home Assistant button or a sensor on the feeder's lid can now record feeder refills for you over MQTT. It is off until you name a topic in **Settings → Cameras & connection → More options → Feeder refills from an automation**. Each message on that topic is a small JSON object (camera, time, event id and note, all optional) and follows the same rules as a refill recorded by hand: no future times, only cameras YA-WAMF watches, and two refills of one camera within 15 minutes are one. The topic must be outside Frigate's own topic and differ from the BirdNET-Go topic. An event id records once however often it is delivered, a retained message is read only when it carries an id and its own time, and at most 24 refills a day arrive this way, so a stuck sensor cannot fill the history. Anything else on the topic is ignored and logged by its reason, never its contents. See [Feeder refills over MQTT](docs/integrations/feeder-refills-mqtt.md) for the topic rules and Home Assistant examples (#946).

### Snapshot and video readings

- A record now tells you when its snapshot and its video named different birds. When the video reading finishes, YA-WAMF compares it with the snapshot reading by catalogue species, not by label text, and on a disagreement the record shows both readings with their scores under **Snapshot and video**, marked **Readings disagree**, so you can look at the photo and the clip and confirm the name or pick another. While the record still has the snapshot's name, **Score again** is offered beside them; this replaces the old "Video found a match: confirm to apply" notice, which blamed the minimum confidence floor even when the floor was not the reason. Nothing is renamed by the check, and once you name the bird the readings stay as evidence without the warning. A reading below the naming floor, a bird one of the models cannot name, or a name borrowed from Frigate's sub-label is never counted as a disagreement. Visits analysed before this release are not compared. This is the first step towards [comparing two models](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/804); see [Deep Video Analysis](docs/features/video-analysis.md#when-the-snapshot-and-the-video-disagree) and [the API reference](docs/api.md) (#804).

### BirdNET-Go sources

- A camera linked to a BirdNET-Go source now stays linked when you rename the source in BirdNET-Go. **Add detected source…** and the list of detected sources under **Settings → Integrations → BirdNET-Go** save the stream's ID, which BirdNET-Go keeps across a rename, and each linked source shows its current name with the ID beneath it and when it was last heard. A camera still linked by a name its stream no longer uses says so ("ESP32 v3.0 is now called ESP32 v3.0 X.") with **Link by stream ID**, which adds the ID beside the old name and removes nothing; remove the old name yourself once its last-heard date stops moving. Nothing changes until you save. The list shows each stream once, under its newest name, and no longer loses a quiet microphone behind busier ones; two BirdNET-Go installs that send the same ID are listed separately with their install names. Changing a stream's address or password in BirdNET-Go gives it a new ID, so link the camera again then; sources from older BirdNET-Go versions still link by name. The list of sources is now for the owner only. See [the BirdNET-Go guide](docs/integrations/birdnet-go.md#renaming-a-source-in-birdnet-go) and [the API reference](docs/api.md) (#1111).

### Guests, language and the record

- A record you hide or delete now leaves a guest's open Explorer straight away. Until now a guest could keep seeing it for a while: in results that were already loading, in species and camera counts, in a record link still opening, and in a record search, which kept its answer until the guest typed something else. Now the Explorer drops its results, Garden captures and counts the moment the record goes, including when a false positive is hidden automatically, and shows them loading until the next scheduled history refresh. That takes about 8 seconds at the default guest limit of 30 requests a minute, and up to about 4 minutes when idle at 1 request a minute; a refresh already running or a retry can make it longer. A record or Garden link that was still opening is cancelled and does not open. The search box keeps what was typed and its focus, says its results were cleared, and searches again when the guest presses Enter or types, so the guest's request limit is not spent behind their back. A new capture discards nothing when it arrives. The guest live stream signals the removal without any record details; see [the API reference](docs/api.md). Owners see no change, and other guest pages such as the Dashboard still catch up at the scheduled refresh (#1121).

- Bird names now follow a change of language straight away. Choosing another language in the sidebar or in Settings used to translate the page's labels but leave the birds in the old language until a reload; now the Leaderboard, the Dashboard, the Explorer, Audio history and the visit lists you have open read their names again in the new language, once each, keeping your filters, page and period. The server is always asked in the language on screen, even when the browser will not store your choice, and an answer still on its way in the old language can no longer replace the new names. Audio history, the Dashboard's top visitors and the Leaderboard's species to check also stop asking again and again for a reference picture that cannot be found (#1132).

- On the Record, the checkmark now follows the earlier photograph you choose, even when it came from the camera's snapshot. You can remove the camera's snapshot and bring it back with **Undo** while the earlier photograph is in use. Choosing the camera's snapshot again protects it. When an older record leaves the current choice uncertain, YA-WAMF keeps the possible matches. See [the API reference](docs/api.md) (#1131).

### Health

- One Frigate event without a snapshot no longer marks Health **Degraded** until a restart. Birds that fly past briefly often leave no snapshot in Frigate, so an occasional miss is now listed on Health under **Noted, not an open issue**, with how many times it happened, the camera and the time, and the sidebar does not count it as an issue. Once misses are common (at least 5 of 20 or more Frigate events, and at least 15% of them, the same rule as the **Frigate often has no snapshot for an event** advice), Health reads **Degraded** again and shows that advice. A snapshot that timed out, or a visit that could not be saved, still marks Health **Degraded** straight away.

## [2.25.0] - 2026-11-28

### Today and the periods

- **The Dashboard has a Today window.** Beside the heading, choose **Today** to see what has
  visited since your local midnight, or **Last 24 hours** (still the default, so an early morning
  is never empty). Each device remembers its choice. Every figure, the field log, Garden visits,
  the activity chart, the Heard card, the species checks and **Needs your call** count the same
  window, so the waiting captures agree with the **Unresolved** figure. A new species still waits
  for you whenever it was first seen in the last fortnight. The field log's earlier-visits line
  opens the Explorer on the same window, and on Today it reads "earlier visits today". "Open the
  checks on the Leaderboard" opens the Leaderboard's Today too. While the new window is read,
  nothing from the old one is shown under its name. An open Dashboard reads the new day at
  midnight, and a read that crosses midnight is asked again rather than showing one day's figures
  beside the other's visits or calls. An open review walkthrough takes the new day's list. When a
  guest's shared history starts after their midnight, the Dashboard says from what time Today is
  shown.
- **Visits after midnight land in the right hour in every time zone.** In zones a half or three
  quarters of an hour off UTC, such as India or Newfoundland, the day summary's hourly counts filed
  a capture just after midnight under 23:00 the day before. Each capture is now counted in the local
  hour it was made in.
- **The Explorer's periods match the rest of the app.** **Week** and **Month** are now **Last 7
  days** and **Last 30 days**, and they cover exactly 7 and 30 calendar days including today. They
  used to cover 8 and 31. Links that use `date=week` and `date=month` still work.
- **The Dashboard no longer says "nothing" when it could not look.** A refresh that fails after an
  empty reading now says the visits could not be loaded. With Garden visits unreadable, an empty
  log says "No bird visits" and no earlier Garden rows stay on screen, and the Heard card says when
  its calls could not be loaded instead of "No calls heard". Its latest call is always one from the
  window it counted.
- **The day's counts share one window edge.** The day summary and Needs your call now count from
  `window_start` up to, but not including, `window_end`, so a capture made at that instant is
  counted once, by the next read, in every figure, new species included.
- **The Explorer reads Today again on the new day.** Reading the same period again after midnight
  now asks for the new day's dates instead of the day the page was opened on.
- **Audio history has a Today window.** Choose **Today** to see the calls heard since your local
  midnight. The page does not follow new calls as they are heard: when nothing has been heard yet it
  says "No calls heard yet today. Select Refresh to check for new calls." If the page is left open,
  it reads the new day at midnight. The windows now use the same names as the rest of the app: **Last
  24 hours**, **Last 7 days**, **Last 30 days** (still the default), **Last 90 days** and **Last 365
  days**. The list, the figures and the calls grid all count the same instants, and the dates beside
  the window's name only appear once that window has been read. When a guest's shared history starts
  later than their midnight, the page says from what time it is shown.
- **Calls over time are counted on your own calendar.** Audio history's daily chart used to file
  calls by UTC date, so near midnight a call could appear under yesterday or tomorrow. Each call is
  now counted on the date it was heard in your time zone. `GET /api/audio/summary` also reports the
  `window_start` and `window_end` it counted (#1097).
- The Leaderboard has a **Today** period, counted from your local midnight, and its other
  periods now say what they count: Last 24 hours, Last 7 days, Last 30 days and All time (they
  were Day, Week, Month and Total). Seen, Heard, the photo wall, the charts and the heatmaps all
  count the same stretch, and a page loaded across midnight asks again rather than mixing two
  days. Today's trend compares with yesterday up to the same time, and is left out, with the
  reason, when a clock change, the history shared with guests or cleanup would make the
  comparison uneven. Early in the day the board says no visits have arrived yet, and a guest
  whose shared history starts after their midnight sees the time counting starts from. While a
  new period loads, the rows on screen keep the name of the period they were counted over.
  Links with `span=day` still open Last 24 hours; the API takes `span=today`
  ([docs/api.md](docs/api.md)) (part of #1097).
- In time zones whose offset is not a whole hour, such as India and Nepal, the Leaderboard's
  timeline and activity heatmaps now put each visit in its own local hour and day; a visit just
  after midnight no longer lands in the hour before.
- The field log's "earlier visits in the last 24 hours, open in Explorer" line now opens the
  Explorer on those same 24 hours instead of all time (#1098). The Explorer has a new "Last 24
  hours" choice under When, and the link names the visitors the log showed, birds alone or birds
  with Garden, so a device last left on Garden alone still shows the visits the line counted.
  "See full history" in the log's header still opens the whole history.
- `GET /api/events` and `GET /api/events/count` accept exact `start_time` and `end_time`
  instants, as `GET /api/visits` already did. They outrank `start_date` and `end_date`, include
  both bounds, and stay inside a guest's shared window. See [the API reference](docs/api.md).
- Exact `start_time` and `end_time` on the events, count and visit endpoints must now be an ISO
  8601 date and time with an offset (`Z` or `±HH:MM`). A date alone, a time with no offset, a Unix
  timestamp, an out-of-range part such as `+01:60`, or a time with no UTC date is refused with
  `422`; an end before the start, or more than 365 days after it, with `400`.
- The numbers beside the Explorer's filters now count what each choice would show. Under
  **Today** the species list counts today, and switching **Show** between **Visits** and
  **Captures** switches what is counted; the list names the unit beside **All species**, and a
  screen reader hears it with each number. Cameras, **Favourites**, **Audio matches** and
  **Hidden** follow the same period and filters. Each species is counted by the same filter that
  choosing it applies, including older records and Unknown bird, and the counts are read over the
  same moments as the results, so the number beside a species is the number of results it shows. A
  list is never narrowed by its own choice, so every species stays listed while one is chosen,
  with **0** for one not seen in the period. **Hidden** lists the species and cameras only hidden
  records hold. The numbers are read after the results, so the page arrives first. While they are
  read the list says **Counting…**: under new filters, or after **Refresh options**, each number
  waits in a placeholder of the same width, and on another page of the same filters the last
  numbers stay in view until the new ones arrive. An answer for filters you have since changed is
  never shown, and a failed read says so. Counts are read again whenever the results are, from the
  history as it is, so hiding, deleting, naming or favouriting a record, or a new capture arriving,
  is counted with the next results (part of #1097).
- `GET /api/events/filters` accepts the window and filters the visit and event lists take, and a
  `unit` of `visits` or `captures`, so its counts can follow them. Without them it counts captures
  in all visible history, as before ([docs/api.md](docs/api.md)).

### Visits, Unknown birds and the Dashboard counts

- The Dashboard now says how many of its visits are Unknown birds, and why **Visits** can fall when they are named. An Unknown bird is usually its own visit; once it is named, by **Analyse all unknowns** or by you, it can join a visit of the same species on the same camera within the visit gap, so **Visits** can fall while every capture stays. The count sits under **Visits**, and it is the same number **Top visitors** shows for Unknown bird when Unknown bird appears there; hover over it, focus it or tap it for the reason. **Unresolved** counts the captures still waiting for a decision, so it falls when a capture is named at or above the naming threshold or confirmed by you. The two often fall together during a batch, but a batch result below the naming threshold can join a visit while still waiting in **Unresolved**. The daily summary reports the count as `unknown_visit_count`, read together with `visit_count` so it never exceeds it ([API](docs/api.md#statistics)) (#1096).
- **Guests and owners see the same Unresolved count.** The Dashboard's **Unresolved** figure now
  comes from the day summary's `unresolved_count` for everyone, so a guest no longer sees a
  smaller number counted over only the 50 most recent captures (#1086).
- Video analysis no longer deletes a record because of its own failure. With the legacy `MAINTENANCE__AUTO_DELETE_MISSING_CLIPS` setting on, an unexpected worker failure, a downloaded clip YA-WAMF could not read or decode, or a clip load that ended without any answer from Frigate applied the missing-media policy: under **Delete records YA-WAMF has no photo for** it could delete the record and its counted birds, so **Analyse all unknowns** could lower the day's captures. Only Frigate reporting the event as gone or the clip as not retained now applies that policy, and never to a record you added by hand (#1096).
- A visit renamed to a domestic bird you keep moves to Garden only while its name is still unconfirmed. If your confirmation is saved before the move hides the record, the record stays in bird history and nothing is written to Garden (#1096).
- **Analyse all unknowns** now explains that a capture that gets named can join a nearby visit of the same species on the same camera, which lowers the visit count, not the number of captures (#1096).

### The Explorer and the record

- The Explorer has an **Owner confirmed** choice under **Only**, for owners (#1099). It shows the
  visits and captures where an owner named the species: a species pick, a confirmed upload or a
  requested video reclassification. A visit counts when any of its captures was named, which is
  what its Owner confirmed badge already says, so Favourites and Owner confirmed together find a
  visit whose favourite is one capture and whose confirmation is another. Captures tagged Unknown
  Bird confirm nothing. The choice is kept in the address as `confirmed=1` for the owner only;
  visitors never see it and a link that names it shows them the ordinary view. Heard calls and
  Garden captures step aside while it is on, and the page says so. See
  [the API reference](docs/api.md).
- A visit whose photo shows Unknown Bird now wears its Owner confirmed badge when another of its
  captures was confirmed, and the badge's hint says the confirmed capture may not be the one
  shown. With a filter on in Captures, changing a capture (a new species, a favourite) reads the
  list and its count again, so a capture that no longer matches leaves the page.
- An Explorer visit is now always named by its own species. A Blue Tit visit whose busiest capture
  also caught a Wood Pigeon used to be renamed **Multiple species**, while its photo and the record
  it opened showed only the Blue Tit. The card and list row now say **Eurasian Blue Tit**, with a
  note such as **Also in one capture: Common Wood-Pigeon** that opens the capture holding the pigeon.
  The list row no longer stacks that other capture's photo behind the visit's own. Under the
  **Multiple bird species** filter, each visit points at a capture that holds them.
- The record no longer calls one capture's media the whole visit. **Full visit** is now **Full
  clip**, the recording Frigate kept around that capture, and the photo options say "from this
  capture". The full clip's length is the one measured on the clip, never worked out from today's
  settings. A record opened from a longer visit, in the Explorer or the Dashboard field log, adds
  **Part of a visit** with the visit's captures and time span. The setting is renamed **Full
  clips** to match; it works as before.
- **A record offers the same controls wherever you open it:** Opening the latest visit from About
  now shows its play button and full clip, and plays the clip in the same player as the Dashboard
  and the Explorer. Owners can also reclassify from there, and an open record now updates when a
  reclassification or a correction arrives, on every page. What a record offers now depends only on
  who is looking. A guest sees a play button only while **Share video with guests** is on, on
  records, Explorer cards and rows, the Dashboard's field log and Garden captures alike, rather than
  a button whose clip then fails to load. A guest on the Dashboard is now offered the full clip the
  Explorer already offered. A guest's open record on About now closes when you hide that
  visit, as it already did elsewhere.

### Photos

- **Photos you confirmed or chose are kept (#1109):** Captures you confirmed, and captures whose
  photo you chose, now keep their main photograph when the storage limit, the per-species limit or
  age cleanup removes media. Their clips, previews and other photo choices can still go. A photo
  already deleted before this change cannot be recovered once Frigate no longer has it. Settings →
  Storage & upkeep now says that space used stays above the storage limit when favourites and kept
  photographs alone take more, and both per-species limits now say that they count captures, not
  visits. Using a photo that is missing or cannot be read is refused before the current photograph
  is replaced ([`POST /api/frigate/{event_id}/snapshot/apply`](docs/api.md)).
- **Thumbnails follow a photo change at once:** Choosing or regenerating a photograph in a record
  now refreshes its thumbnails in Explorer without reloading the page, even when you open another
  record before it finishes. That other record's photo controls stay usable meanwhile, and no
  longer stay locked when a photo removal finishes after you switch.
- **A photo you choose stays chosen, even if the save is interrupted:** Using a photo now marks it as
  your choice before the photo itself is written, and finishes saving it and the record's selected
  photo even if the connection drops part-way. If the save fails, the old photo and its settings are left as
  they were. Refreshing a visit's timing hints no longer drops the choice when its photo settings
  file cannot be read, a video recovery no longer brings back a choice whose photo had gone, and
  caching one capture's photo no longer deletes another capture's chosen photo when their names
  overlap.
- **Storage cleanup is gentler and stops at the limit:** Removing cached files that no longer belong
  to a capture, and removing media older than the history window, no longer hold the database while
  files are deleted, so other saves do not wait for a slow disk; a file that cannot be deleted is
  finished on the next cleanup. Removing media to meet the storage limit or the per-species limit
  still holds it while each capture's files are deleted. The storage limit now weighs only files
  really on disk and counts Garden media as freed only once it is removed, so a missing Garden photo
  no longer pushes out an older bird photo. When a capture is confirmed while cleanup runs, cleanup
  goes on to the next oldest capture until space used is under the limit. A capture you favourite or
  confirm while old media is being removed keeps its media, and its favourite archive waits for it
  rather than recording it as unavailable. If YA-WAMF stops part-way through, the media it had set
  aside goes back when it starts again, before anything reads the cache. Nothing written under its
  name meanwhile is overwritten. The set-aside copy gives way only to a photo you chose, when its
  saved settings prove that photo is the one at the name; otherwise both are kept, the set-aside one
  as a hidden spare copy that counts towards Space used, shows in Health and goes with the
  capture's other files once you delete it (the storage guide explains how to put one back). Media that cannot be put back yet
  stays set aside, nothing automatic takes its name, and Health shows it until it is back; asking
  for a new photo meanwhile says the photo is being put back and that Health shows when it is. A long cleanup of old media no longer holds up the
  storage limit. Clear cached files pressed while one is running shares that work and still takes
  about as long. Empty-file cleanup no
  longer removes a clip, a recording clip that is still downloading, or a preview while it is being
  written.
- **A photo change that fails after you switch records is reported:** If using, regenerating or
  removing a photo fails after you have opened another record, the error names the species and time
  of the record it was for, instead of disappearing.
- **Regenerating says when it kept the photo:** If regenerating a record's photo keeps the current
  photo, because you chose another photo meanwhile or because the photo's saved settings cannot be
  read, the record now says so and what to do next, instead of reporting a new photo.
- Removing a photo from a record's photo choices now removes it on the first click. A thumbnail can stand for several framings of one frame (the bird detector's crop, the camera's crop and the whole scene); before, only the crop shown was removed, so the strip kept its count and showed the whole frame in its place until you removed it again. **Undo** brings back exactly what that click removed and leaves anything you removed earlier as it was (#1107).
- In a frame with several birds, removing one bird's crop now leaves the other crops and the whole scene as separate choices, and **Undo** stays on screen even when the removal leaves no choices. A whole scene you removed can still be looked at, but no longer offers **Use the whole scene as the photograph** (#1107).
- `PATCH /api/frigate/{event_id}/snapshot/candidates/{candidate_id}` accepts optional `companion_candidate_ids` and `expected_content_identities`, and reports `changed_dismissals`; see [the API reference](docs/api.md) (#1107).
- **As Frigate recorded it can be removed from the photo choices.** When it is not the
  photograph in use, a record's **As Frigate recorded it** choice now offers **Remove photo
  choice** like the others, and **Undo** brings it back. While it is removed, going back to
  Frigate's original photo is refused until you restore it. Pass `as-recorded` as the
  `candidate_id` to `PATCH /api/frigate/{event_id}/snapshot/candidates/{candidate_id}`; the
  candidate list reports `as_recorded_dismissed` ([the API reference](docs/api.md)) (#1093).
- Expanding **Show more visits** on the Leaderboard wall now shows thumbnails and hover posters for visits whose local cached photo was evicted by storage limits (such as per-species or cache size caps) while Frigate still has the photo, as well as manual uploads without a cached override. Fallback photos are fetched read-only and resized in memory without writing evicted files back to disk; see [the API reference](docs/api.md) (#1108).

### Audio history

- Renaming an audio source in BirdNET-Go no longer adds a second entry under **Audio history → Sources**. YA-WAMF now identifies a source by the id BirdNET-Go derives from its stream address or sound card, on the BirdNET-Go install that sent it, so a renamed source stays one entry under its newest name with all of its calls, and the source filter finds its whole history by its old name, its new name or its id. Calls stored before BirdNET-Go sent ids join the source that carried their name, unless two sources have carried it. Changing a stream's address gives it a new id in BirdNET-Go, so it is listed as a new source; two sources that share a name show their ids. Two BirdNET-Go installs that send the same id stay two sources. Camera mappings are unchanged: a camera mapped by a source's old name still needs its mapping updated in Settings after a rename, as before. The upgrade copies each stored call's source id from its saved message; see [the BirdNET-Go guide](docs/integrations/birdnet-go.md#renaming-a-source-in-birdnet-go) and [the API reference](docs/api.md) (#1111).

### Health, notifications and reliability

- **GPUs and NPUs say Not measured until their first reading.** The sidebar load meters and
  Health now list a detected GPU or NPU as `Not measured` before its first reading arrives,
  distinct from `0%`. An Intel, AMD or other supported GPU passed through to the container is
  listed from startup, before any classifier worker has opened it, under the same name it keeps
  once readings start; a host GPU the container cannot reach is not listed. Accelerators stay
  listed across short gaps in their readings within the 30-minute history window, a single
  reading (including `0%`) is drawn on the Health chart, and the Health legend, sample table and
  unreadable-device notes stay visible when CPU counters are unmeasured (#1088).
- Health no longer turns **Degraded** when YA-WAMF pauses a Frigate update retry to avoid repeating
  work. A paused retry, a follow-up to an event Frigate called a false positive, and a nest-mode
  repeat never cost a visit by themselves, so they no longer count as issues in the sidebar. They
  stay visible: the **Pipeline** card lists them under **Skipped on purpose**, and **What happened**
  shows them as **Skipped on purpose** instead of **Fault**. A visit that is still lost after a
  paused retry is recorded as its own fault, as before. See
  [Work skipped on purpose](docs/troubleshooting/diagnostics.md#work-skipped-on-purpose).
- With **Recording frame** chosen as the image to identify from, a visit whose first frame was not
  saved is now retried from Frigate's updates again. The retry waited for its recording frame and
  was then paused by its own 5-second limit, so only the end of the visit was ever retried.
- A Frigate MQTT message can no longer set the time YA-WAMF records for its arrival.
  YA-WAMF always stamps that time itself, so a message on the broker can't make a bird
  event look too old to identify live, or keep one looking fresh past the live deadline.
- **Your custom notification triggers survive a look at the presets.** Under **Settings →
  Notifications**, moving from **custom rules** to another choice and back now brings back the
  triggers you set, instead of the last preset's. The note under **Custom rules** now says the
  switches can be changed only with custom rules, and that the other choices set their own start
  and update triggers and video wait.

### Languages

- **Fixes across all 9 languages.** Messages that were missing their time or fallback value now
  show them, missing frontend messages (a failed diagnostic step, video fallback reasons and
  HTTP status wording) and 3 photo preview errors are translated, destructive confirmations use
  the same default wording everywhere, Russian counts such as 21 take the right plural form, and
  the browser's language preferences are read in order and regardless of case. Frontend and
  backend checks now catch these gaps.

## [2.24.2] - 2026-11-23

- **Needs your call focuses multi-bird reviews on uncertain birds (#1085):** Clicking frames in the
  review strip now previews them cleanly in the main viewer without overwriting the saved
  photograph (photo curation stays on the full record). Wide full-frame captures with one
  uncertain bird auto-focus on that bird with a one-click toggle back to the full photo, confident
  bystander crops and counted birds are tucked behind expandable controls, localized common names
  replace raw scientific labels on frame reads and counted birds (including catalogue synonyms),
  and identifying an untied capture with one unknown bird updates that counted bird automatically.
- **Audio History management controls (#1084):** Replaced the per-row "Hide from YA-WAMF" text
  button with a compact eye-with-slash icon button (and open-eye restore icon when viewing hidden
  calls), added an owner-only **Hidden** view toggle with hidden-call count
  (`GET /api/audio/history/hidden-count`), Explorer-style **Multi-select** bulk hide and restore
  with undo (`PATCH /api/audio/history/visibility`), and a live **Search** input across species
  common name, scientific name, and audio source.
- **Fixed hiding BirdNET-Go audio detections (#1075, #1082):** Clicking the hide action on an
  audio detection now sends `Content-Type: application/json` on `PATCH /api/audio/history/{id}`,
  fixing the validation error (`Input should be a valid dictionary or object to extract fields
  from`). A unit test now guards every `apiFetch` JSON body across the API client against missing
  `Content-Type` headers.
- **Health mobile layout and diagnostic error clarity (#1083):** The System status verdict chip now
  shares a header row with its heading so open incidents span the full card width on phones, each
  open incident shows occurrence count, last timestamp, and camera name, routine Frigate
  missing-media policy updates no longer mark System status as Degraded, and plain-language
  explanations now cover 42 additional backend diagnostic codes across all 9 locales instead of
  falling back to an unrecognised-step message.
- **Dependency and workflow updates (#1076, #1077, #1078, #1079):** Updated backend Python
  dependencies, UI npm packages, telemetry-worker npm packages, and `step-security/harden-runner`.

## [2.24.1] - 2026-11-22

- **Home Assistant HACS / Marketplace updates (#1067):** Added the required root
  `hacs.json` manifest (with `render_readme: true`) so HACS and Home Assistant Marketplace
  can install and update the `yawamf` custom integration from release tags, and added a
  deployment-contract test to keep it present and aligned with
  `custom_components/yawamf/manifest.json`.

- **Add observation has moved from the sidebar to the controls at the top of each page.** It is
  the picture-with-a-plus icon next to Refresh, highlighted while you are on the page. The
  Explorer also has a labelled **Add observation** button on a desktop, because what you add
  appears there. On a phone it stays in the menu, because a fifth icon in the header would break
  long page titles. Only the owner sees it, as before, and links and bookmarks to
  `/observations/new` still work.
- **The header now highlights the page you are on.** The notifications bell on Notifications and
  the Settings gear on Settings get the same highlighted background as Add observation.
- **The menu can no longer go missing at one zoom level.** With the browser zoomed so that the
  window was between 767 and 768 pixels wide, there was no menu button and the sidebar was off
  screen. The narrow layout now switches at exactly the width where the sidebar docks.

- **Audio History's calls grid can show one species.** Above "Calls heard by hour and weekday"
  sits the same row of species chips as the Leaderboard's activity grid: All species, then the
  five species heard most in the window. Choosing one shows when that species calls, under the
  page's window, source and confidence filters. A species not heard in a new window goes back to
  All species, and while the page is filtered to a species the row is not shown, because the grid
  already follows that search.
- `GET /api/audio/activity-heatmap` takes an optional `scientific_name` that limits the grid to
  one species exactly, and each `top_species` row of `GET /api/audio/summary` now carries its
  `scientific_name`. See [the API reference](docs/api.md).

- **Settings has an Integrations section and a Notifications section.** Integrations holds every
  other service in one place: BirdNET-Go, Home Assistant weather, eBird, iNaturalist, BirdWeather
  and the AI provider. Each has its own switch and its own test, and says its state in words under
  its name: off, on but not set up (with what is missing), not tested on this visit, or the result
  of the last test with its time. Notifications replaces Alerts and holds when you are told about a
  visit, every channel, and Garden animal alerts.
- **What was left of Sharing & integrations is now Access & privacy:** sign-in, guest access and
  telemetry, all on its first screen.
- **Your feeder's location is in Cameras & connection,** after the cameras. It is the section
  Settings opens on, and the weather, eBird, iNaturalist and the range filter all read it.
- **Discord, Pushover and Telegram each have a Send the photo switch.** Sending text only used to
  need `NOTIFICATIONS__<CHANNEL>__INCLUDE_SNAPSHOT=false` in the environment. `/api/settings`
  carries `notifications_discord_include_snapshot`, `notifications_pushover_include_snapshot` and
  `notifications_telegram_include_snapshot`.
- **Custom notification rules can be set in Settings.** **Custom rules** is now a choice in the
  Notifications sentence, with three switches under it: alert when a visit starts, alert later if
  none has gone yet, and wait for the video check. Custom rules send at most one alert per visit,
  and the copy says so. On any other choice the switches are shown disabled, because those modes
  set their own triggers. An install whose mode was `custom` could see that but had nowhere to
  change it.
- **An integration's test result stays on its card** when you open another section and come back,
  until you change a value it ran with or reload the page.
- **Old Settings links still work.** `/settings/alerts` opens Notifications, `/settings/sharing`
  opens Access & privacy, and `/settings/sharing#integrations` or `#ai` opens that place in
  Integrations. Search finds every moved setting where it is now.
- **Messages that send you to a setting name its real place.** Sentences that pointed at
  "Sharing & integrations → Location", "Settings › Models › Hardware" or "this tab" now take the
  section's name from the navigation itself, in every language, so they cannot go stale again.
- **The status column and the sidebar say Notifications,** not Alerts, to match the section.

- **The Leaderboard and the species list keep their counts after cleanup.** The ranked day, week
  and month boards and the all-time species list now count a day that cleanup sealed from its
  daily totals, as the charts already did, instead of from the few captures it kept, so a count no
  longer drops when old captures are removed. A day is counted once: its kept favourites are inside
  its total, not added to it. A rolling window that opens part way through a sealed day counts only
  the captures still stored from that day. A species seen only on sealed days keeps its place with
  no confidence or first and last sighting, because a daily total has neither. See
  [Daily totals keep the counts](docs/features/favourites.md#daily-totals-keep-the-counts).
- **Hours and weekdays follow your instance's time zone when a client sends none.** curl, Home
  Assistant and other scripts that send no `X-Timezone` header now get the daily summary's hour
  buckets, the timeline, both activity heatmaps, the species charts, custom backfill dates and the
  local time given to an AI analysis in the container's `TZ`, so they agree with the day they
  already got. Before, those hours were UTC. The web interface is unchanged: it sends the browser's
  zone. See [Calendar days and `today`](docs/api.md#calendar-days-and-today).
- **The history range limit is stated as the code applies it.** The end day may be up to 365 days
  after the start day, so a range holds a whole calendar year, leap years included.
- **The live classifier worker's hard deadline has one default, 35 seconds.** It is what has always
  applied; the settings model no longer declares a different 60 seconds. The unused `LOG_LEVEL`
  setting is gone.
- **Wording.** The Dashboard's checks link says "Open the checks on the Leaderboard", the Garden
  device note points to **Settings › Identifying birds › More options › Hardware**, and English
  spells "Favourite" one way throughout. The Intel GPU and NPU chips' "verified" and "unverified"
  are translated. The Unraid template says the media cache lives in `/config/media_cache`.
- **A settings backup that names no model keeps the bundled one.** A fresh install runs the bundled
  MobileNet V2, and its saved selection is that model's file name. Settings built from an imported
  backup without `classification.model` used to name RoPE ViT-B14 instead, a model the install had
  not downloaded. Both now share one default. The README and the model guides no longer call RoPE
  ViT-B14 the default: it is the wildlife-wide model the Model manager suggests when Small Birds is
  not offered.

- **Unraid Community Applications template validation:** Removed the stray hardcoded
  `apps/ui/public/sitemap.xml` (and its `robots.txt` / nginx references) that caused
  Unraid Community Applications to report `Template could not be read` when scanning the
  repository's `.xml` files, and added a deployment-contract check so only
  `ca_profile.xml` and `unraid/yawamf.xml` exist as tracked `.xml` files.

## [2.24.0] - 2026-11-21

Entries are grouped by area, newest first within each group. Where a later entry revises an
earlier one, the later one describes what ships.

### Visits, history and the API

- **You can choose how far apart captures can be and still count as one visit.** On a busy
  feeder, birds of one species that come back every few seconds were all merged into one long
  visit by the fixed 60-second gap. **Settings → Identifying birds → Counting visits** now sets
  the gap, from 5 to 300 seconds (60 by default), or `VISITS__GAP_SECONDS` in the environment.
  The Dashboard, Explorer, Leaderboard, statistics and Garden animal visits all group with it,
  for guests as well as the owner, from the next page you open, with no restart. A shorter gap
  splits a busy feeder into more, shorter visits, but it cannot count individual birds. Days
  already kept as daily totals keep the visit counts they were saved with. `/api/visits` reports
  the gap it used in `gap_seconds`, and `/api/settings/public` carries `visit_gap_seconds`
  ([docs/api.md](docs/api.md)). Thanks to @darkslen1 for the request.

- **A bird saved under a translated name is recognised everywhere you pick a species.** When a visit
  carries a common name in another language, such as "Большая синица" or "Kohlmeise", every species
  picker (bulk reclassify and the species check included) now knows it is the same bird as "Parus
  major" from the start. It no longer offers both as separate choices, and no longer asks
  iNaturalist each time you open a picker. A name is only trusted when it points at one species:
  first in your own language, then across languages. A name two species share is left alone
  rather than guessed.

- **The species picker lists each bird once.** When a visit was saved under a local name that the
  taxonomy cache could not resolve, such as "Большая синица", and the model's own label named the
  same species ("Parus major"), the picker offered both as separate rows once their scientific
  names were filled in. It now merges them after the names are filled in, keeping the row with the
  fullest taxonomy and any name the other row had already found. Thanks to @darkslen1 for the fix.

- The Leaderboard's chart and each species' weekday and month charts now keep their history after
  cleanup deletes old captures (#949). Before cleanup, scheduled or **Purge Old Records**, removes
  any capture from a day, it writes that day's captures and visits per species and seals the day;
  charts count sealed days from those totals, so seasonal trends reach back past your retention
  period. If the totals cannot be saved, nothing is deleted and Health says "Retention paused". A
  capture deleted because Frigate no longer has it keeps its count, and its day stays live. The
  chart marks the days whose counts come from daily totals, since the photos and clips for
  those days are gone, and the hour-and-weekday grid says older days have no time of day. A
  sealed day keeps its totals even if you later hide or delete one of its few kept captures, and
  **Delete all history** deletes the totals too. Totals start when you upgrade: days that began
  before then are marked as possibly low. Downgrading below this release deletes the daily totals
  for good. See [Daily totals](docs/features/favourites.md#daily-totals-keep-the-counts).

- The API can now return everything from today in one go (#950). `GET /api/events`,
  `GET /api/events/count` and `GET /api/visits` accept `start_date=today` and `end_date=today`,
  and `GET /api/stats/daily-summary?window=today` counts from local midnight instead of the
  last 24 hours (still the default). "Today", and any date you pass, is a calendar day in your
  zone: the browser's, which the web interface sends as `X-Timezone`, or for scripts and Home
  Assistant the container's `TZ` (UTC when it is unset). A bird at 23:30 local time is no longer
  counted on the next day; dates used to be read as UTC days. One `/api/visits` request now
  returns up to 500 visits (was 100) and asks Frigate about each visit's photo only;
  `/api/events` adds an `X-Next-Offset` header while more events remain, and captures saved in
  the same instant keep one order between pages. Guests can never see more than before.
  Timezone data now ships with every image, and a `TZ` that names no real zone is logged once.
  See [Calendar days](docs/api.md#calendar-days-and-today).

- You can now record the measured light level with each detection (#945). Name a lux sensor
  under **Settings → Integrations → Home Assistant weather → Illuminance entity** and each new
  detection keeps its reading, shown in the record's **Conditions** row ("Light 1,240 lx"), in
  the API as `illuminance_lux`, and in the eBird export's species comment. The value is only
  ever a measurement: `unknown`, `unavailable`, a value that is not a number or is outside 0 to
  200,000 lx, and an entity that is not an illuminance sensor all store nothing, and it is
  never estimated from the forecast. Once stored it is not rewritten, so changing the sensor
  later leaves history alone. **Fetch a live reading** now shows the light level on its own
  line, or the reason there is none. See
  [Home Assistant](docs/integrations/home-assistant.md#weather-and-light-from-your-own-sensors).
- With only an illuminance entity named for Home Assistant, and no weather entity or sensor
  override, weather now keeps coming from the forecast provider instead of being left empty.

### Settings

Settings was reworked in stages during this release, and the newest entries come first. They
describe Settings as it ships: six sections (Cameras & connection, Identifying birds, Alerts,
Sharing & integrations, Storage & upkeep and Display) with a search. Older entries name the tabs
those sections replaced, such as Detection, Models, Data and Maintenance.

- **Settings has a search.** A **Find a setting** box leads the Settings navigation on every screen
  size. Type a setting's name, what it does, or a word such as "password", "GPU" or "backup", in the
  language the interface is in; each result says where the setting lives. Choosing one opens its
  section, opens More options and any advanced group around it, and puts the keyboard on its
  control with an outline for a moment. A setting that only shows while a switch is on takes you to
  that switch, with the reason beside it. Press **/** on Settings to reach it. On keyboards that
  type **/** with Shift (German, Spanish, Italian, Portuguese, French), **/** now focuses the search
  on Settings and on the Explorer; it used to open the shortcuts panel, which stays on **?**. See
  [How Settings is laid out](docs/setup/configuration.md#how-settings-is-laid-out).
- **Settings is easier to read.** The section you are in is named above its settings and stays in
  view as you scroll. Each group has a larger heading over a raised card. In every row the
  setting's name is the one bold thing; help text, values and links are regular weight, where
  before headings, values, links and a line of help were all bold and the name was not.

- In Safari, a Settings part that an address landed on no longer slides down when the jobs strip
  appears at the top of the page a moment later. The landing now holds the part itself in place for a
  few seconds, not only the section around it.

- An older Settings address such as `/settings/beta` or `/settings/models` now lands on its part and
  stays there. The page used to scroll to the part while the settings above it were still filling
  in, so the part slid away under you; it now scrolls once the section has its answers and has drawn
  them, even on a slow connection, and follows anything that arrives later. Scrolling, pressing a key
  or going elsewhere first leaves you where you are, and a newer address always wins.
- Keyboard focus moves to the part's heading when a Settings address lands on it, so the next Tab
  starts there and a screen reader says where you are.

- **The documentation's Settings screenshots show Settings as it is now**, organised by task: Cameras
  & connection, Identifying birds, Alerts, Sharing & integrations and Storage & upkeep, with
  BirdNET-Go under Cameras & connection's More options. The capture script opens each section by its
  route, and `--settings-only` retakes just these figures.

- **The range filter's preview counts captures, as it says now.** Its number beside each species is
  every stored photo of that species in the last 90 days, and several photos can be one visit. It
  read "6 visits", which overstated the birds; it now reads "6 captures", in every language.

- **Cameras & connection reads BirdNET-Go's sources only when it shows them.** Opening the section no
  longer asks BirdNET-Go for its sources. They are read the first time its camera mapping is shown
  under More options with audio on, once per visit, and again after a save while it is shown.

- The last Settings words that did not match the rest of the app: the part of Identifying birds
  that was listed as "Detection" is **Naming and filters**, Live announcements "announces each
  new visit to a screen reader", and Spanish, Italian and Portuguese no longer capitalise the
  second word of "Hide detection".

- **The status beside each Settings section explains itself.** Each chip says what the part is for
  and its cause in words, saying only what was measured ("Frigate answers, and no camera is
  reported offline"), instead of a code in a tooltip. A reading that is out of date shows no
  causes.
- **Test results are honest about not being kept.** Frigate, MQTT, BirdNET-Go and Alerts show
  their test's result, with its time, only when it ran during this visit. Otherwise the column
  says "Test results aren't kept. Run the test to check now." and offers the test. A test run with
  values not saved yet says so, and the result goes at the next edit, Discard or Save.

- **Accessibility is chosen per device, with a default for everyone.** Display opens with
  **Accessibility on this device**: high contrast, **Reading font: OpenDyslexic**, reduced motion
  and live announcements change this browser at once, need no saving, and outlast a reload. Each
  switch says whether it follows the default for everyone or was set here, with **Use the default**
  to go back. The saved switches are now **Defaults for everyone**, under More options: guests and
  devices with no choice of their own follow them, and a device with its own choice keeps it.

- Storage & upkeep speaks the same words as the rest of the app. What it counts, keeps and
  deletes are **captures** (German: Aufnahmen), so the delete-everything card is **Every capture
  and its media**, the filler for gaps is **Missed visits**, and a skipped one is "Below naming
  threshold". The crop cache names the **bird finder**, the retention note quotes the button it
  means, and sizes keep their unit on the same line.
- Fixed: when a time zone scan found nothing to repair, every language but English showed the
  English sentence. Each language has its own again.

- **Storage & upkeep** opens with what is kept and for how long (history, photos and video) and
  the configuration backup. What happens when Frigate loses a visit, and the jobs that repair or
  fill in the history, each with its last run, are under **More options**. **Delete data** stays
  last, outside More options, each action with its consequence beside its button. The media
  integrity scan, under More options, can delete under the **Delete local data** policy, and its
  confirmation now says so: it words the saved policy, says no count is known before the scan, and
  under Delete that it cannot be undone. Batch analysis notices open its card there.
- **Display** opens with theme, text size and language, which change at once on this device, and
  the accessibility switches. The choices saved for everyone (date and time format, how birds are
  named, the Explorer layout, fonts and colours, and Units) are under **More options**.
- The status in Identifying birds, Health and the sidebar no longer calls the identification model
  working when the chosen model's files are not on this install, or the bird finder ready when it
  is not downloaded (also when another installed finder stands in for it). Both now read the same
  rule as the Models status line.
  - **A missing identification model** is an error to fix. It marks the install as needing
    attention: Health lists it with what to do, a notification says it in words, and the
    sidebar's count includes it.
  - **A bird finder that is not downloaded** is optional: its chip and the finder panel say so, but
    it does not mark the install as needing attention or raise a notification.

- Under the hood, 209 Settings strings that no screen displays were removed from every language.
  Nothing you see changes.

- Settings speaks of visits, records, calls, guests and the owner instead of "detections",
  "visitors" and "admin": sharing ("Lets guests see your visits without signing in"), the range
  filter ("Check new visits against your region", "6 visits"), integrations, alerts and the camera
  options, in English and German.
- The range filter's link to add a rarity yourself reads "Add observation", as the page it opens
  does, and its other link reads "Open Health".
- Sizes and distances in Settings no longer split from their unit at a line end, in every language.

- Unsaved Settings changes kept by Back are no longer lost to a quick Back and Forward. If Settings
  was left again while it still waited for the saved settings, it kept its empty, unfilled form as
  the draft and replaced the real one, so the edits came back blank. It now keeps a draft only from
  a form it has filled, and the waiting draft stays as it was.

- **Alerts** opens with the delivery sentence and the **Channels** card. The cooldown, the
  notification language, the link and the species filter are under **More options**; the sentence
  states the species filter in words, and its words open More options at the one control that sets
  it.
- **Garden animal alerts** moved from the Garden card to **Alerts → More options**, marked Beta,
  beside the channels they send through. The Garden card links there. Every setting is unchanged.

- **Identifying birds** opens with one **Naming threshold** card: the birds' naming threshold and
  floor, learning from your corrections, and while Garden animals is on, Garden's own automatic
  naming and its threshold in a row marked Beta, so both are set in one place. The models that name
  birds follow. Blocked species, the range filter, video checks, **Hardware** with its runtime report,
  and Beta features are under **More options**. A paused video check is still shown at the top.
- The device check on the model list and the one under Hardware are now one check: whichever
  started it, the other shows it running and cannot start a second.

- **Sharing & integrations** opens with your feeder's location, as a card of its own, then sign-in
  and guest access. eBird, iNaturalist, BirdWeather, Home Assistant weather, where species pages get
  their information, AI descriptions and telemetry are under **More options**. An old link such as
  `/settings/ai` opens More options at AI. Every setting is unchanged.
- **Display units** moved to **Display → Units**, beside how the rest of YA-WAMF reads. The card
  says they apply to everyone who opens this install, not only this device.

- Settings uses the width of your screen. From a tablet in landscape the section list sits beside
  the settings, and on a wide monitor each section's status and parts get a column of their own
  beside the controls. Sentences keep a readable line length at every width, and a phone never
  scrolls sideways.
- Each Settings section opens with a **Status** line from the live system status: a chip for each
  part it depends on, with **Details in Health** for the cause. A part not measured yet says so.
- The unsaved-changes bar is one short strip, even on a phone at 200% text or with a wider font.
  It counts the changes beside **Discard** and **Save**; **Details** opens the changed sections, the
  save rule, conflicts and refused fields above it. Restored drafts, conflict choices and refusals
  work as before.
- **Cameras & connection** shows the Frigate address, the MQTT broker and the cameras to watch
  first, with the rest under **More options**. BirdNET-Go moved there from Integrations, because
  like Frigate it is a source of visits, and the section's status includes audio. Every BirdNET-Go
  setting is unchanged; a refused one opens **More options** for you.

- Settings is now organised by the task you came to do: six sections instead of twelve tabs.
  **Cameras & connection** holds Frigate, MQTT and the cameras to watch. **Identifying birds**
  holds detection, the models and their hardware, and Beta features. **Alerts** holds
  notifications. **Sharing & integrations** holds the other services, AI, sign-in, guest access
  and telemetry. **Storage & upkeep** holds what is kept, the configuration backup, the repair
  jobs and deleting history. **Display** holds appearance and accessibility. Every setting is
  still there, in the same card as before; the [configuration guide](docs/setup/configuration.md#where-did-it-go)
  has a map from each former tab to its section.
- Old Settings links and bookmarks keep working. An address such as `/settings/models` opens the
  section that now holds it, scrolled to that part, at its new address
  (`/settings/identification#models`). Moving from one part to another, with a link, Back or
  Forward, scrolls to that part each time, and a reload keeps it.
- Help text across the app that pointed at a Settings tab, such as "Settings → Models", now names
  the section that holds it, in every language.
- The unsaved-changes bar now names the section for a changed theme font, colour theme or
  Explorer layout. Before, those three changes were counted but no tab was named.

- **Settings › Models now says, in one sentence, what names your birds right now.** For example
  "Naming birds with Birds of your region, quick on Intel GPU.", or "Nothing is naming birds yet:
  … is not on this install." when the chosen model's files are missing. The first-run wizard's
  model step and About show the same sentence, so the three never disagree. The four-column strip
  of runtime facts is gone; a link appears only when the runtime report has something to check.
- **The identification model is chosen around one decision.** Models shows the model in use and,
  while the install still runs the small starter model or nothing, one recommended next model.
  The Hardware device choice is labelled **Identification model runs on**, and the two device
  checks say what they cover (**Check devices for every installed model**, **Check devices for the
  bird finder**). The rest of the catalogue waits behind a single **Choose another model** disclosure (the second
  "Show all models" toggle is gone), and a row opens its details in place. Models are named by
  what they are for ("Birds and wildlife, balanced"), with the code name beside it, and their
  coverage, download size and memory are one line in plain words.
- **No model is called built in unless it really ships with your install.** The "Built-in
  fallback" group is now "Small and quick", and `GET /api/models/installed` marks a model with
  `bundled: true` only when it comes from the image, so a model that still needs downloading is
  never labelled built in.
- **A model that failed to load is never reported as naming birds.** The status sentence says it
  is installed but failed to load, with the cause in plain words and the runtime's own message
  under Technical details (not on About).
- **Maintenance says when each job last ran and what it found**, from a durable record that
  survives a restart (new owner-only `GET /api/maintenance/last-runs`). A timezone scan whose
  Frigate lookups failed says it could not check them and asks for another scan, instead of
  reporting that nothing needs a repair, and a running backfill says when it started. Each job says when to run
  it and what it changes, **Apply timezone repair** says why it is disabled ("Scan first", or
  "Nothing to repair" when the last scan found nothing), Missed detections reads "Skipped" and
  "Failed" in full, and times follow the app's own date and 12/24-hour settings.
- **Settings › Data has one storage budget.** **Limit the space photos and video use** is a
  switch with a size in GB, with one sentence of what the rules add up to; the two per-species
  limits moved under advanced options, each with its own switch, so "0 means off" no longer has
  to be typed. An emptied or out-of-range size is refused with a reason and the saved limit kept,
  never replaced by a small one. The summary names every rule that removes media, the per-species
  cap included. Archived favourites wait for a measurement instead of showing 0.
- **Beta features: the two Garden sliders say what each decides** ("Suggest a motion photo when
  this sure it shows an animal", "Name an animal when this sure which one it is"), and Collection
  status is a few plain sentences that name what is stopping the first check.
- **The unsaved-changes bar is one line and two buttons**, with the save rule behind **How saving
  works**, so it no longer covers most of a phone at 200 % text. When a change was also saved
  elsewhere, the bar shows both values ("Saved elsewhere: … · Yours: …") beside the choice.

- **Pointers to Settings name the tab that holds the setting.** A missing Garden country now sends
  you to Settings → Integrations → Location, the empty Explorer sends a backfill to Settings →
  Maintenance, and nothing mentions a Debug or Health tab any more. This holds in all nine languages,
  and a test checks every "Settings → …" in the copy against the real tab names. The guides follow:
  model, hardware and runtime diagnostics are under Settings → Models, and Health is its own page.
- **System status shows open issues on one line.** "2 issues need attention" is now the link to the
  Health page, instead of sitting above a separate "System health" link. With nothing open the line
  still reads "System health".

- **Settings is calmer and easier to scan.** Every tab is one column of plain sections, each a
  heading over one card of rows: the label and its hint on the left, the control on the right,
  with fields, selects and switches all ending on one edge, and nothing boxed inside a card. Icons
  and coloured bars are gone, each tab says in one line what it holds, buttons that act at once
  are sized to their words, and extra fields wait behind "Show advanced options". Short choices
  sit on a neutral track with the chosen one raised; longer ones are a select (text size, a
  camera's "Watch for" and role) or a radio list. The current section is marked the way the
  sidebar marks a page, every on/off setting is a switch, every threshold is a slider (Garden's
  two included), and a card's own switch sits in its header instead of repeating its title as the
  first row (Integrations, Sign-in, Public access, each notification channel).
- **Focus never hides under the save bar.** While unsaved changes show the bar, the page keeps a
  focused control above it, at every text size.
- **What acts now and what waits is said once, in the unsaved-changes bar**, and Appearance and Accessibility
  say which choices apply at once on this device and which apply to everyone after saving.
- **Leaving with unsaved changes offers Save and leave**, and a tab holding a refused value is
  marked "needs a fix" in the rail and the phone's section list.
- **Plainer words.** "Learn from my corrections", "Device", "Isolation", "Older labels", a
  sentence under each confidence threshold, "Sign-in is off, so anyone who can open this address
  can change every setting", public access explaining why it waits for sign-in, the AI test saying
  it needs a key, a calm AI usage confirmation, British spelling in Settings, and "Unknown Bird"
  translated in every language. Connection's broker address and port line up, its test reads
  "Test Frigate and MQTT" and sits after both, and Sync cameras sits with the cameras.
- **The BirdNET-Go test runs every check** even when the URL check fails, since the MQTT and
  pipeline checks do not depend on it.
- **Model testing says where its photos come from.** Models and Model evaluation now say the
  models are compared on reference photos of known species from iNaturalist and Wikimedia
  Commons, not on photos you confirmed.
- **Settings shows what it will save.** Public access that is on can always be turned off, even
  while sign-in is off. The notification cooldown shows the whole minutes it saves. An AI
  provider set outside Settings shows as itself. Garden's suggestion threshold moves one point
  at a time and keeps a calibrated value exactly until you move it.

- **Every setting has one home, and Settings has a tab per job.** Detection keeps the rules for
  accepting an identification; a new **Models** tab holds the identification model, the bird
  finder, the hardware and the runtime report, with the full model list behind **Choose another
  model**. Data keeps what is kept and for how long, with the configuration backup; a new
  **Maintenance** tab holds the repair and fill-in jobs and, in a closed card at its end, the
  actions that delete history. Telemetry moved to Security, beside who can reach the install. The
  Debug tab is gone: its switch and the Model evaluation link are in Models, and old links to
  `/settings/debug` open Models.
- **Health is a page of its own** under Manage in the sidebar, at `/system-health`. Older links to
  Settings → Health and `/settings/errors` open it. Its verdict and its list of open problems now
  come from the same reading, so it can no longer say "Degraded" beside "0 open"; an open
  incident is listed with the verdict and never shown beside "Healthy", and the panel below holds
  only incidents that have cleared. The process table can be reached and scrolled by keyboard, the
  chart legend names CPU once, and **Clear error history** says what it clears.
- **Settings › Models names the model in use as its card does** and says when its file is not on
  this install, instead of showing a file name with "1 species". The bundled model in use shows
  **In use**, never **Download & set up**. The classifier status reports `effective_model_name`
  and `active_model_installed` ([API](docs/api.md)).
- **Garden alerts are set with the rest of Garden**, in Beta features → Garden animals → Alerts;
  Notifications links there and stays the one place channels are set up. In the notification
  sentence, the species and the channels are links to their one control instead of second
  controls, and audio-only is a switch.
- **Calm, counted confirmations.** Deleting all history asks "Delete all 882 detections, every
  cached photo and clip, and every archived favourite?" instead of "DANGER … ALL". Red is kept for
  actions that delete; repairs, backfills and the integrity scan are ordinary buttons, the scan
  turning red only while its policy deletes local data. The Data tab states its history in one
  sentence instead of four stat tiles.
- **Plainer words in Settings.** The Notifications hint for Frigate links points to Connection,
  where the Frigate public URL is set, with a button that opens the field; "Detections page" is
  now the Explorer; "nowhere yet" is "no channel yet"; the Debug switch reads "Discard results the
  model could not compute".

- Settings reads clearly in the dark theme. Hints, captions, chart axes and status words that
  stayed dark grey on the dark cards now have their own lighter tone, and faint reds, ambers and
  greys in the light theme are darker, so every line of Settings text meets the 4.5:1 contrast floor.
- Screen readers and voice control hear what is on screen. Option tiles such as the bird naming
  style, theme and location mode are named by the words on them, and the notification sentence's
  choices read their value first and then the setting they open. Each set of options is named by
  its label.
- Settings headings now step down one level at a time on every tab, so a heading list reads as an
  outline, and the System health readings are a valid list.
- Jumping to a Settings section no longer glides when your system or the Accessibility tab asks
  for reduced motion.
- Settings switches and focus rings come from the shared kit: an off switch is as easy to see as an
  on one, and keyboard focus draws the same clear ring as everywhere else.
- Settings holds up with your text doubled. On a wide screen it switches to the stacked layout
  instead of squeezing the settings beside the section list. Card buttons, notification channel
  switches, danger actions and the System readings wrap under their titles when there is no room
  beside them, option captions wrap instead of cutting off, and the worker table scrolls within
  its own box.

- Settings starts at the top of the page on a wide screen. The four-column section menu is now a
  compact rail beside the settings, with a **Skip to the settings** link, and a section holding
  unsaved changes is marked "unsaved". On a phone a **Settings section** list names where you are,
  and **Setup wizard** is an ordinary button.
- Every setting has one home. Telemetry moved from Connection to Data, beside the other choices
  about what is kept and sent. The species information sources that had a tab of their own are a
  summary at the end of Integrations, and each one that needs eBird says so with a **Set up eBird**
  button; the old `/settings/enrichment` and `/settings#enrichment` addresses still open it. The Appearance language says it is this screen's
  language, and notifications keep their own.
- Detection leads with what decides an identification (the confidence sliders), then blocked
  labels and the range filter, then the models; Hardware and Frigate options start closed, keep
  their state while you move between tabs, and open themselves when a refused value is inside. Hardware
  and its runtime report open for a runtime problem and stay open after it clears, so a report
  being read never jumps shut; closed on a problem, they stay closed while that same problem
  remains, and open again for a different one. The status line's health link opens both. Model
  cards badge only the active, installed or broken models and state memory in words, without the
  bar that looked like download progress. The minimum confidence floor is no longer amber, and
  every Settings slider shows its value beside its label with the slider close beneath; screen
  readers hear the value once, from the slider itself.
- Settings reads calmly: rows are separated by hairlines instead of boxed inside cards, labels are
  in sentence case rather than spaced capitals, switch hints say what turning them on does instead
  of "Toggle …", off switches and small print meet contrast in both themes, and card titles sit
  directly under the page heading. Section names in the list are sentence case too, and buttons
  such as **Test connection** follow the same rule, as do Health's labels.

- Settings now tells you exactly what is unsaved. The bar at the bottom counts the changes and
  names the tabs that hold them, each a link, and shows only while a saved value would really
  change: Integrations no longer claims unsaved changes the moment it opens, and the bar never
  covers the last setting on a phone or a wide screen. **Discard changes** puts every saved value
  back, stored secrets included, without a request. A stored secret's field shows it is stored
  again if you type in it and clear it, since saving an empty field keeps it. The button is now **Save changes**
  everywhere, and the AI tab's separate **Apply style** is gone: choosing a prompt style fills the
  templates and the one Save keeps them.
- Choosing another page with unsaved Settings changes now asks first, naming what would be lost,
  and reloading or closing the tab asks too. Back and Forward are never held up: your unsaved
  changes wait for you, and coming back to Settings puts them back with "You left with unsaved
  changes. They're still here." Passwords and keys are never kept outside the form, so the line
  names any you need to type again. Save or Discard clears them. Moving between Settings tabs still
  keeps your edits without asking.
- Kept Settings changes never outlive your session: signing out, an expired session or signing in
  again drops them at once, even when you sign out from Settings itself. They are tied to the
  session without copying its sign-in token, so no credential is ever kept with them. Coming back reads the saved values
  afresh, so a setting someone changed elsewhere meanwhile shows its new value. If you had changed
  the same setting, neither value wins silently: the field says the saved value changed elsewhere,
  the bar names it with **Use the saved value** and **Use my change**, and Save waits until you
  choose.
- A refused save now says so where it matters. Nothing is stored, each refused field is marked
  with the reason in plain words (for example "Enter 65535 or less."), the first one is opened and
  focused even on another tab, and the bar lists the fields with a link to each. A server failure says nothing was saved and what to try, instead of
  "Internal Server Error". Each result is reported once, as a notification, rather than twice.
- `POST /api/settings` now reports an instance address without a scheme (previously `400`) and
  turning on sign-in without a password as `422` validation errors that name their field, like
  every other refusal. See [the API reference](docs/api.md).

### The record, Dashboard, Explorer, Leaderboard and Audio history

- **Audio history shows calls heard by weekday and hour.** The "Time of day" bar chart is replaced
  by the Leaderboard's activity grid, counting calls heard rather than captures, in your own time
  zone. It follows the page's window and filters, so its total always matches the "Calls heard"
  figure, and its data is a table under "Show the data as a table". The busiest hour figure now
  comes from the same grid, so it is your local hour; before, it was the hour in UTC.
- **Audio history reads like the Leaderboard.** The window sits at the top as the same segmented
  bar (a select on a phone) and applies as soon as you choose it; species, source and confidence
  still wait for Apply, and Clear leaves the window as it is. The figures strip, the Analytics
  heading with its dates, and the chart order, frames and captions now match the Leaderboard's,
  and every figure says "calls heard". On a phone the figures now come before the call list, as
  the Leaderboard's do. If only the grid cannot be read, it says so with Retry and the list stays.
- **New endpoint:** `GET /api/audio/activity-heatmap` counts calls heard by weekday and hour over
  the same window and filters as `GET /api/audio/summary`, with the same guest rules
  ([API reference](docs/api.md)).

- **The record no longer has half a dialog of empty space on a wide screen.** The identification, the
  score, Confirm and the facts now sit under the photograph, and the family tree, the description
  and nearby sightings are a reading column beside them. Each column scrolls by itself, so neither
  is left blank. A record of an unnamed bird, which has no reference to show, is one narrow column
  instead of a wide, mostly empty box. The name, the score and both buttons stay on the first
  screen, on a laptop too. Nothing the record does, says or fetches has changed.
- **The photograph is framed, not letterboxed.** From 1024px its frame is taller than the old wide
  band and gives up height only to keep the decision in view. A tall crop is shown whole on a soft
  fill of its own colours instead of between black bars, and the frame is the same size before and
  after the picture loads. A visit with no kept frames says so in one compact row.
- **The whole-scene view is tidier.** The "Chosen" tag now hangs outside the crop it names instead
  of covering the bird, in the record and in the review queue. The chosen photo option carries a
  check mark where the word "Chosen" used to break in two. The star, play and "Back to the crop"
  sit together on the photograph, "Use the whole scene as the photograph" is the one button under
  it, and "Find more birds" is a row under the identification's actions, lined up with them.
- **Dialogs have depth.** The record stands on a darker backdrop with a real edge and shadow, and
  its sections are raised panels on a recessed ground, in both themes and in high contrast. The
  depth styles are part of the shared kit (`dialog-scrim`, `dialog-surface`, `dialog-well`,
  `panel-raised`, `media-frame`), ready for the other dialogs.

- **The full-screen video player has an edge.** Its frame used to be the backdrop's colour. The
  header, the picture and the controls are now one framed object on a darker backdrop, in both
  themes.

- **Scientific names in the Classic font are a true italic.** Source Serif 4 was loaded upright
  only, so the browser slanted the upright letters itself for every italic name, such as
  *Prunella modularis* in the Explorer. Its italic is now loaded at the three weights the app
  sets in italic. The browser downloads an italic file only on a page that shows one.

- On the Dashboard field log, a visit that shows two photos now starts its bird's name at the same
  edge as every other visit, instead of further to the right.
- In the Explorer, every card in a row puts its time and score at the same height, whether or not
  it has a captures footer.
- Audio history's filter labels now line up, and the Min confidence slider sits level with the other
  fields.
- The Dashboard no longer jumps while its figures arrive on a phone. The Unresolved figure kept a
  line for its note while it loaded and dropped it when no note came, which moved everything below
  the day bar up.

- The record no longer shows a grey smudge under its Favourite and Play buttons on a laptop or
  desktop screen. A wrapped Conditions line no longer starts with "·", and the species reference
  photo has a ground while it loads instead of an empty ring.
- On the Notifications page, every row's time and progress bar now end at the same edge, including
  rows that do not open anything.

- **The record uses the width of a desktop.** From 1280 px it widens, and the species' lineage,
  reference text, AI analysis and the record's identifiers stand in a column of their own beside
  the identification, which no longer has to scroll past them. Keyboard order reads the
  identification column first, then the side column.
- **On a phone the record's photograph has no black band under it.** The star and play buttons
  sit on the photograph's lower edge, so the identification starts a band higher, and the finder and
  the visit's frames now come after the identification and its actions. A tap beside the buttons
  still reaches the photograph.
- On a wide screen the record's photograph keeps its shape at the top of its column instead of
  sitting in black bands above and below it.
- **Held sideways, the record puts the photograph and the identification side by side** (844 × 390,
  for example), so the identification and its actions are on the first screen. From 1024 px the
  record is side by side at any height.

- **On a tablet or small laptop the Dashboard's rail stands in two columns.** From 768 to 1279 px,
  what is happening and the reference (activity, notable nearby, top visitors) now sit side by side
  under the field log, instead of one card per row at the full width of the page.
- Under the hood, browser tests now hold the Explorer to its widths: the filter rail is docked from
  1024 px and opens as a sheet below that, and the results grid adds columns as the window widens.

- The record, the Dashboard's "Needs your call" card and Explorer speak of visits, captures and
  records instead of "detections", and of the bird finder instead of the "crop model" or "crop
  detector", in English and German. A record's reference number is its "Record ID".
- An Unknown bird waiting for you now gives its reason as "No species reached the naming
  threshold" rather than repeating "Unknown species".
- Failing to delete records, to move a record to Garden, or to get an AI analysis now says what to
  try instead of ending in a raw server message, in every language.
- The checks suggested when video analysis fails are in plain words ("Check how long Frigate keeps
  recordings for this camera").

- **The Leaderboard names one window.** The photo wall's heading said "Last 30 days" beside rankings
  that said "Month" with its dates, for the same span. The wall now names the span and its dates as
  the rankings do, and the species composition, which already sits under the Analytics window,
  states its total rather than the window again.

- **On a phone the Dashboard puts Needs your call above the field log,** so the visits waiting for
  you are the first thing under the day's figures instead of below the whole log. On a desktop the
  card still heads the rail beside the log, and from 1920 px it spans both of the rail's columns.

- The Leaderboard uses the screen better. On a phone the window and source are one compact row,
  with **Include Unknown bird** under **More**, so the leader is on the first screen. From
  1280 px the summary figures stand beside the photo wall, while the rankings table and the
  charts take the full width.
- Every ranking row shows this feeder's own photograph of the species where there is one, then
  the species' reference picture, and otherwise nothing, instead of a placeholder feather.
- The Leaderboard's charts carry one heading each, with the window said once for the section and
  the total in each caption, and every chart, the heatmap included, offers **Show the data as a
  table**. The timeline's table follows the series you show and any weather overlay.
- The photo wall's preview now sits inside the page, so screen readers find it with the rest of
  the Leaderboard.
- Audio history puts the list of calls first on a phone, with its filters in a **Filters** sheet,
  and the confidence slider reads as a percentage to a screen reader. From 1280 px the window's
  figures, the most heard species and the sources stand in a side column, and the charts take the
  full width with their numbers as tables.
- The species details, Garden capture and species check dialogs, and the Explorer's filter sheet,
  now share one header with the same round close button as the detection record. The species
  details dialog shows its charts' numbers as tables and keeps the reference picture smaller,
  below the feeder's own captures, which it now calls **Recent captures**.
- Under the hood, these pages and dialogs draw from the semantic colour tokens in every mode and
  high contrast.
- The Leaderboard, Audio history and species details now use the app's words throughout: calls for
  what BirdNET-Go heard, visits for grouped counts and captures for raw totals of stored
  photographs (the timeline, the heatmap and the all-time view), and **Needs your call** for work
  waiting on you. Their links into Settings go straight to the new section addresses.

- The detection record, its video player and its family tree now share one dialog header: the
  name on the left, the same round close button on the right. The family tree's "Close" text
  button is gone, its Tree, Fan and Outline switch is the same choose-one control used elsewhere,
  and the video player no longer shows a "Playing" chip beside the player's own controls.
- On a phone, a record whose photograph cannot be scanned for more birds (no whole frame kept, no
  crop detector, or another frame already being scanned or reviewed) no longer puts that notice
  between the photograph and the identification. **Find more birds** waits in **More actions**
  with its reason, and the reason is said once after the identification, where a screen reader
  hears it too, so the identification comes straight after the photograph. A frame that changed
  during a scan still says so under the photograph.
- An AI note that failed, or was still being written, no longer stays on a record after you choose
  a different species: the record offers a fresh analysis of the bird it now names.
- Figures keep their units on the same line ("6 km/h", "471 lx"), and the Conditions row on a
  phone reads as a column under its label instead of a ragged right edge.
- The photo strip's count and hint wrap onto a second line at large text sizes instead of being
  cut off, and "Choosing one changes the photograph" only appears when there is a photograph to
  choose.
- The record's lower sections read as plain rows rather than boxes inside the panel: the "how
  this was identified" note, nearby eBird sightings, every call heard around the visit (now
  behind the same disclosure as the rest of the app) and the iNaturalist draft. Small grey words
  on photographs and the video player are a step brighter.
- Under the hood, the record, the player, the photo strip, the counted-bird outlines and the
  scan controls draw from the semantic colour tokens in every mode and high contrast, the record
  dialog is split into focused parts, and the record's score bars are now part of the rendered
  contrast check in every colour theme and high contrast.

- Explorer cards keep the photograph clear: the time, the score, the play button and the marks
  (confirmed, heard, uploaded, missing from Frigate) now sit on a line under the name, and only
  the favourite star stays on the picture. Garden cards do the same.
- Every short "choose one" in the Explorer (Visitors, Show, When, and Cards or List) is one
  control: a track with the chosen option raised and checked, the same control Settings uses.
  Lists such as species and cameras keep their own chosen-row style, so the filter rail has two
  selected styles instead of four. Cameras and Only fold with the app's one disclosure row.
- A field log visit with several captures has one control that opens them, named "Show N
  captures", instead of two (the time and the count) doing the same thing.
- "Needs your call" is a calm panel like the rest of the desk, with amber kept for the flag, the
  count and each reason, and its "Work through the queue" button keeps its own width. "Open audio
  history" is an ordinary button rather than a pill.
- When Notable nearby is switched off, could not load or found nothing, it says so in one quiet
  line with its next step, instead of a second box inside the panel.
- The Dashboard and Explorer now draw from the semantic colour tokens, so dark mode and high
  contrast follow from them; scores use the same amber, brand and green tones in every mode.
- Score bars and level meters have their own track colour, so the filled part always stands out
  from the empty part, in high contrast too, where a 77% score had looked like a full bar.
- While a card is being re-analysed, its time, score and play button are out of reach until the
  analysis ends, so the keyboard no longer stops on controls hidden under the progress overlay.
  Clicking a Garden card's time or score now opens it, as clicking anywhere else on the card does.
- The Leaderboard's "seen" and "heard" bars are solid colours that stand out from their track in
  every theme and in high contrast; they had been faint enough to read as almost empty.
- A card being re-analysed keeps its size, marks included, and so does a card you select, so
  nothing in the grid moves when an analysis ends or a choice is made. A screen reader hears once
  that analysis started and once that it finished, for the whole page: "Analysing 30 visits", then
  "Analysis finished for 30 visits", or the bird's name when there is one, never once per card.
- The Dashboard's visits-per-hour bars and the bird scan's progress in the record are solid
  colours that stand out clearly in every theme and in high contrast.

- **The Explorer no longer jumps as it loads.** The count ("763 visits", plus Garden and
  heard-call figures) arrives after the page is drawn, and on a desktop it shared a row with the
  search and the controls: once it was measured the controls no longer fitted beside the search,
  wrapped beneath it, and pushed the filters and every card down. The count now has a line of
  its own under the search, the loading placeholders are replaced whole rather than pushed, and
  cards take their place without fading in. Measured cumulative layout shift on a 1440 px cold
  load falls from 0.21 to about 0.01, and a browser test holds it under 0.02 at 1440 px and
  390 px.
- **Fewer controls stand between the Explorer's title and the first photo.** **Audio history** is
  now in the sidebar under **Observe** (while BirdNET-Go is connected) instead of being a second
  audio button beside **Heard calls**. On a phone **Cards**/**List** sit beside **Filters**, and
  **Heard calls** and **Multi-select** open with the filters under **View**; the selection bar
  has **Done** to leave selecting. **Days on this page** appears only when a page spans more than
  one day, and each day is its name and a plain count. The count leaves out a figure that would
  be zero, so "0 Garden visits on this page" is gone. The **Visitors** switch is three equal
  segments, one to a line. Cards no longer repeat the weather, which the record states.
- **The phone's Filters panel is a proper sheet.** It opens over the page with keyboard focus
  inside and kept inside, closes with **Close**, Escape or a tap outside, and puts focus back on
  the **Filters** button. Filters still apply as you choose them.
- **Badges are named by the words they show.** A time, a confidence or "matching call" on an
  Explorer card or row, in the field log and in a visit's captures, was announced by its
  explanation instead of its visible text, so speech input could not activate it by what is on
  screen. The words are now the name and the explanation is the description. Card text is at full
  contrast from the moment a card appears, and the background-work banner is a named region.

### Sidebar status and Health

- **Health no longer fails on a busy feeder.** `/health` and the diagnostics workspace
  could answer HTTP 500 with "deque mutated during iteration" while detections were
  arriving, which the Health page, external monitors and the container healthcheck all
  saw as errors. The report had started reading the services' live state from a worker
  thread while the event loop was changing it. That state is now read on the event
  loop, and only the report's file, SQLite and `/proc` reads stay in a worker thread.
  The same applies to the classifier status behind Settings, the setup wizard and the
  live status stream. Two quieter effects of the same race are gone too: a health read
  could drop a running photo worker from tracking, and could leave the worker pools
  out of the classifier status.

- **System status shows a one-line summary where the full card does not fit.** On a laptop with a
  window just over 900 px tall, or a phone menu around 720 to 770 px tall, the card no longer
  disappears and leaves an unexplained gap under the places. One line stands in for it: the open
  issues ("2 issues need attention"), linking to Health, or else the most important measured state
  in words, such as "Frigate events Reconnecting". A guest sees the same words without a link. With
  the sidebar collapsed to icons, the Health icon (with its mark when issues are open) stands alone,
  or a guest's most important status icon. Where even that is too tall, a compact line or icon takes
  its place, so a 390 × 700 phone menu shows the status too. Where nothing else fits and issues
  are open, the Health place in the menu carries the mark and says the open issues to a screen
  reader ("Health: 2 issues need attention"); otherwise the whole card waits just past the foot of
  the sidebar, reached by scrolling.

- **The System status card in the menu is never squashed to an empty bar.** Signed in, on a phone
  or a desktop window between about 670 and 770 px tall, the account band left the card too little
  room, and it drew as a thin rounded bar with no heading, readings or Health link. The card now
  always shows at least its heading, its first reading and the Health link whole, and where the room
  under the places cannot hold that, a one-line summary stands in for it (see below). The room is
  measured, so it no longer depends on the window's height alone.
- **The load meters under System status no longer blink on and off.** At some window heights, for
  example a 390 × 844 phone in the Classic font, the readings ended just above the CPU and NPU
  meters. The meters then counted themselves unseen and emptied, which gave back their room, so the
  readings grew to show an empty row and the meters filled again, on every frame, leaving a blank
  band in the card. The meters now count as seen while the readings that scroll them are on screen.
- **The collapsed sidebar's status icons are never cut off.** With the sidebar collapsed to icons,
  windows between about 680 and 740 px tall cut the status icons at the foot of the sidebar, or
  squashed them. The icons and the Health link now show whole under the places, or as one icon where
  the whole group does not fit (see below).

- **Every line on the Health chart has its own colour.** With the Blue Tit colour theme the CPU and
  the NPU were the same blue, told apart only by the dashes. The CPU and up to three accelerators now
  each keep one fixed colour in every theme, in light, dark and high contrast, and never borrow the
  theme's accent or a status colour. The line, its key, the dot on the inspected sample, the live
  figure and the data table all wear it, and the dashes stay. The tint under the CPU line is gone, so
  it no longer suggests the accelerators are part of the CPU or dims their lines.
- **The sidebar's System status card is calmer and easier to read at a glance.** States that are
  fine are plain text beside a small dot; only a problem is set apart, in amber. The load is a
  labelled meter for the CPU and for the accelerator, in the same colours as the Health chart, in
  place of a line of text and an unlabelled trace. Health is the card's foot, at the start of its row.

- **Scrollbars on a Mac behave like a Mac again.** YA-WAMF used to style its own scrollbars, which made
  Safari and Chrome on macOS show a permanent bar in every scrolling panel, and made the page move
  sideways when a dialog opened and took the bar away. The app now uses the system's scrollbars,
  which hide when idle and follow light and dark mode.
- The sidebar's System status no longer scrolls by a pixel or two at every window size. Its CPU and
  NPU line overhung its own line, so the card always had a little more to scroll to. On a short
  window, where the readings do have to scroll, they now end after the last whole line instead of
  showing the next line cut through its letters; the rest is still there to scroll to.
- A System status state that wraps, such as "Not connected", stays at the right edge with the others.

- **Dismiss a warning on Health.** Each backend warning, earlier incident and open incident that comes
  from a recorded warning now has **Dismiss**. It hides that item for everyone on this install, and
  Health's counts and the sidebar's open-issue number leave it out. **Show N dismissed** lists what
  is hidden, each with **Restore**; nothing is deleted, and a diagnostics bundle still includes
  dismissed items, marked as dismissed.
  - A dismissed item comes back if it happens again: a dismissal covers one backend entry up to the
    number of occurrences you saw, and any occurrence after those shows it again, whatever the
    clock says. If it happened again while the page was open, or had already left the history,
    the page says so instead of claiming it was dismissed.
  - The verdict still comes from the live checks. An incident a live check shows open now, or has
    no reading for yet, cannot be dismissed and says it clears by itself when the check passes.
  - Dismissals are kept in memory with the error history they hide, so a restart resets both.
  - **Clear error history** still removes everything, dismissals included
    ([docs/troubleshooting/diagnostics.md](docs/troubleshooting/diagnostics.md),
    [docs/api.md](docs/api.md)).

- **Health stops listing expected events as problems.** A snapshot Frigate no longer has, because
  it discarded the object after announcing it, is logged once per event at info and counted in
  `event_pipeline.snapshot_not_found_events` instead of three to five warnings. An event every
  fallback fails for is still recorded as lost.
  - One Garden motion recording that falls back to CPU decoding and recovers on the next is
    information. A second fallback in a row is the `hardware_decode_fallback_repeated` warning,
    and 3 fallbacks in the last 10 GPU decodes, even with recoveries between them, is the
    `hardware_decode_fallback_frequent` warning. The third in a row still switches GPU decode off,
    as before.
  - A Frigate restart blip is shown in incident history as resolved once Frigate reports it is
    online again. An outage stays open while Frigate is offline or its availability is unknown.
  - A slow database hold taken through the guest privacy check now names the route that held it,
    rather than the check, so the warning points at the code to fix
    ([docs/troubleshooting/slow-interface.md](docs/troubleshooting/slow-interface.md)).

- **Every place in the sidebar, and the way to Health, stay in view on a wide but short window.**
  At 1920 × 900 or 1440 × 800 About and Health no longer hide behind System status. The brand's name
  sits beside its mark, and System status keeps its heading, its first reading and its "issues need
  attention" link in view while the rest of its readings scroll inside the card. At a much larger text
  size the places and the status scroll together instead.
- The sidebar no longer shows an empty band above the language and theme buttons when sign-in is
  off, and its brand mark is a full 44 px target when the sidebar is collapsed.
- **A very wide screen keeps the page together.** Past a 1920 px desktop the page and its footer
  stop growing and are centred with gutters, instead of stretching every card across a 2560 px
  display.

- **Health uses a wide screen.** From 1280 px what happened takes the main column, and Earlier
  incidents, Backend warnings and errors and the diagnostics export stand in a side column beside
  it. The System card, with its chart and table, keeps the full width.
- The diagnostics export note keeps a reading measure, so it no longer runs to about 87 characters a
  line under the timeline on a laptop.

- Health, Notifications and background jobs now speak of visits, Frigate events, calls and the
  model instead of "detections" and "classifier", in English and German. Health's summary and
  section names are in plainer words ("Naming new visits", "Everything YA-WAMF checks is working").
- An error on Health that YA-WAMF does not recognise now ends in a next step: capture a diagnostics
  bundle and report it. It no longer leaves you with only a technical string.
- The progress of a missed-visits import or a weather fill is written out in your language
  ("10 of 20 checked · 5 visits added · 2 updated · 3 skipped · 0 failed") instead of
  "10/20 • 5 new • 2 upd • 3 skip • 0 err", and a finished job is summed up the same way rather
  than with the server's English sentence.
- A visit that cannot be hidden or deleted now says so and what to try, instead of ending in a raw
  server message.
- The start-up screen now says that start-up carries on without a bird model when none is
  installed, and where to download one.
- Under the hood, 92 strings that nothing displayed were removed from every language.

- Health now gives the right reason when a Frigate event was not recorded. A score under the
  **minimum confidence floor** read "below your naming threshold", and one under the naming
  threshold read "below the species threshold"; each now names the setting that really
  dropped it, in every language. The hint under filtered events now points at the floor,
  the setting that keeps more of them as Unknown bird, instead of the naming threshold.

- The keyboard shortcut list now says "Go to Explorer", the name the page has everywhere else,
  instead of "Go to Events".
- When a camera's latest frame cannot be loaded, the camera viewer now says so in a sentence and
  says what to do next: Retry asks Frigate again, and Health shows whether Frigate is answering.
- The sidebar status, the Dashboard's feed line and the start-up screen speak of visits, calls and
  the bird model instead of "detections" and "classifier", and the start-up steps are in plainer
  words ("Checking which hardware can run the model").

- **Every owner screen now reads one status, pushed as it changes.** The sidebar, the jobs
  banner, Health, the Dashboard and Settings › Models used to ask the server for their own
  readings of the same things (jobs, the analysis queue, the broker and Frigate connections,
  camera health, the model and its provider, host load) on their own timers, so two of them could
  show different counts or verdicts for the same moment. The server now derives one status and
  pushes it over the live stream whenever something changes, with fresh figures every 15
  seconds; every screen shows that one reading. Each part carries a cause in plain words: the
  broker is disconnected, Frigate is not answering, a camera is offline, the bird finder is on
  the CPU, the media folder cannot be written, nothing has been heard yet, or no notification
  channel is on.
- **An open page no longer polls.** With the live stream connected, a page left open makes no
  status requests at all; Health reads its half-hour chart once a minute instead of four times.
  If the stream drops, the status is read once a minute until it is back. The new
  `GET /api/status` returns the same snapshot (owner only); see [the API notes](docs/api.md).
- **A stalled answer no longer leaves a screen waiting.** Health, Settings › Models and the
  sidebar's readings give up on a reply that stops halfway, including a proxy's error page that
  never finishes, and try again on the usual backoff; closing the screen cancels its read. Every
  such read now has a deadline: a bird analysis gives up after three minutes rather than never.

- **The sidebar's System status is a plain list that says each state in words.** Three rows,
  **Frigate events** (Live, Waiting for events, Not connected, Frigate not answering), **Audio**
  (Listening, Not listening, Off) and **Alerts** (On, Off), each with a small dot whose shape as
  well as colour tells working from needs-you from off. Amber appears only when something needs
  you. CPU and accelerator load is one muted line of text instead of a graph behind the card, and
  the collapsed sidebar now shows the same statuses as named icons. Audio reads **Listening** only
  while the MQTT broker session is up, because that is how audio detections arrive.
- **The System health link counts open issues.** It reads **2 issues need attention** only while
  the System health page lists that many open items, and plain **System health** otherwise.
- **A restart no longer fills the log with a warning per event.** While Frigate is still starting
  it answers every request with an error; opening the Explorer in that window logged one
  `Failed to fetch event` warning for each event on the page. YA-WAMF now recognises that Frigate
  as a whole is not answering, stops asking about individual events, checks again with a growing
  delay, and logs one line with the number of reads put off. Queued video analysis waits for
  Frigate instead of failing. A Frigate error about a single event is still a warning. See
  [Troubleshooting](docs/troubleshooting/diagnostics.md#while-frigate-is-starting).
- **Repeated faults are one diagnostics entry.** Backend warnings and errors on the System health page
  shows a fault that keeps happening once, with how many times it was recorded and when it was
  first and last seen. `GET /api/diagnostics/errors`, `/workspace` and `/bundle` events carry
  `count`, `first_seen` and `last_seen`, and the snapshot adds `total_occurrences`
  (see [the API reference](docs/api.md#debug-owner)).

- **Status lights only claim what was measured.** The sidebar's live tile and the Dashboard's
  feed line now show **Live** only while the MQTT broker session is actually up. A broker that
  cannot be reached reads **No events**, a Frigate that does not answer reads **No Frigate**, and a
  visitor (who is never told the broker's state) sees **Connected**, meaning only that the page
  reached YA-WAMF. Changes are pushed to open owner pages as they happen.
- **Settings → Health no longer says "healthy" while the broker or Frigate is down.** The verdict
  names the connection that failed and what to check, the MQTT card leads with the connection
  (address, last attempt and the broker client's own error) instead of queue load, and a new
  Frigate card says whether Frigate answered the latest request. `GET /health` reports `degraded`
  in those cases too, and the new owner endpoint `GET /api/diagnostics/connections` carries the
  measured state (see [the API reference](docs/api.md#debug-owner)). Addresses and broker errors
  are shown, exported and logged without any user:password, token or other secret they contain.
- **The Garden review link opens the captures waiting for review.** Opening
  `/events?visitors=garden&review=pending` (or an old `/garden` link) read bird visits before the
  owner settings had loaded, then labelled them an empty Garden queue ("No Garden captures need
  review" above "Showing 1-24 of 725"). The Explorer now reads nothing until those settings have
  loaded, and if they cannot be loaded it says so and offers **Try again** instead of guessing.
- **The setup review is honest about access and connections.** Running without a password shows
  **No password** instead of a green **Configured**, and saved Frigate and MQTT addresses that
  cannot be reached show **Not reachable** rather than **Configured**.
- **About no longer shows "Running for: unknown" beside an uptime figure.** The start time is read
  even while a startup warning makes the readiness check answer 503, and an availability window
  that was only partly recorded says how many hours the percentage covers.
- **The Frigate and MQTT connection test runs both checks.** A Frigate failure no longer marks the
  independent MQTT check "not run", and the summary names which checks failed instead of repeating
  the first error.

### Garden

- **A chicken that sat still keeps its photo in Garden.** Frigate discards an event whose object
  never moves, snapshot and all, often within minutes. A domestic bird moved from Birds to Garden
  after that used to show "Photo expired", although YA-WAMF still held the frame its bird model
  classified. Garden now keeps YA-WAMF's own copy of that whole frame when Frigate has no snapshot,
  keeps it straight away for a domestic bird routed to Garden as it arrives, and looks once more at
  moved captures already recorded without a photo. The clip stays Frigate's: when Frigate kept
  none, the capture says so. See
  [Kept photographs and clips](docs/features/garden-animals.md#kept-photographs-and-clips).
- **"When Frigate no longer has the event/media" never deletes a record YA-WAMF still has a photo
  for.** The delete choice is now labelled **Delete records YA-WAMF has no photo for**, and the
  **Scan and delete** confirmation says the same: a record whose photo YA-WAMF holds is marked
  missing instead, so the media integrity scan (and the older missing-snapshot purge setting it
  replaced) cannot remove the only photo left. See
  [Frigate "Event Not Found" explained](docs/troubleshooting/frigate-event-not-found.md).

- Garden photos waiting for you are now under "Needs your call", the same name the Dashboard uses
  for visits waiting on you, instead of "Needs review". The filter, the card labels, the toasts
  and the Garden settings all use it, in English and German.
- Add observation, the species dialog and the video player speak of records, captures and the
  model instead of "detections" and "classifier" ("View record", "Capture clip").
- File size limits and other figures on these screens no longer split from their unit at a line
  end, in every language.

### Models, the bird finder and hardware

- **Model evaluation uses a wide screen.** Where the window is about 1440 px or wider, the start card
  stands in two columns: what an evaluation does and its options on the left at a reading measure,
  and **Start evaluation** with its progress beside them, instead of one narrow strip with the rest
  of the card empty. The results and provider check tables keep the full width.
- Model evaluation is drawn from the design tokens, so its status dots, progress bar and problem
  notices follow the light, dark and high-contrast themes.

- A model's state is said in the same words everywhere: **Needs a download**, **Downloading**,
  **Being checked on this hardware**, **Loading**, **Ready**, **Running** or **Could not load**.
  Settings → Models, the setup wizard's review, About and Garden records all take it from one
  rule, so they can no longer contradict each other. A model that is still loading is not called
  running, and when the classifier's report gives no evidence either way the state reads
  **Not reported** rather than a guess.
- While the chosen identification model needs a download or a recovery, that is the only primary
  button on Settings → Models. The recommended model's button is secondary and says what it does
  ("Download and switch to this model").
- A Garden capture that is waiting says why when the automatic check model cannot run ("the
  automatic check model is not downloaded, so nothing can identify this yet") and links straight
  to its setup, instead of "Waiting for automatic identification" with no cause.
- Settings → Models no longer says "In use now" of a model that failed to load or is still
  loading: it says "Chosen" with the model's real state, and gives a failed model one primary way
  back, "Check and load again", including the bundled model.
- A model download or hardware check shows on every page while it runs, and in every browser tab,
  and stops showing when it finishes, wherever you are. It could be remembered as "Downloading"
  after it had ended. A model being checked is no longer described as downloading.
- About's pipeline states the model in the same words as everywhere else, and reports failing
  inferences on their own line instead of replacing the model's state with "Check".
- The setup wizard's review says "Not reported" when the classifier answers without saying
  whether the model is working, instead of "Chosen" or a stale "Running".
- A waiting Garden capture names what is really blocking its automatic check. Missing species data
  or a stopped Garden worker is no longer described as a model that could not load, and no longer
  points at model setup. When the check model is what is missing, the link to set it up is always
  there.
- You are never stuck on a waiting Garden capture. Dismissing it is always possible. Confirming it
  by hand waits only while the check model is downloading or its status is being read; if the
  automatic check cannot run on this install (the model is not here, or you are offline), manual
  override opens with a note that you decide by hand. If the status cannot be read, the dialog says
  so and offers "Try again".
- For integrators: the API reference now documents how the setup state's classifier section maps
  the model's measured readiness to its status and detail code, and the OpenAPI contract declares
  the 409 that "Delete all history" answers when the confirmed count has changed. A new
  `GET /api/models/activity` reports model downloads and hardware checks in progress.

- The bird finder device check now runs on full camera frames. On hosts that keep
  bird crops as their snapshots (for example with the HQ bird crop option on), the
  check used to pick those crops, found no birds in them, and left RF-DETR on the CPU.
  It now skips crops, retained snapshots, thumbnails, event snapshots that HQ
  processing replaced with a bird crop (snapshot sidecars now record the hash of the
  image they describe), and images under 480 px on the short side or that do not
  fully decode. It prefers saved full frames (final-frame captures
  included) and takes at most two per visit. The snapshot folder is read only when a
  check is due, and listed again only after it changes or after 30 minutes. A host
  without three full frames yet waits as "no full frames", says so under Runs on, and
  retries when they appear. Check devices uses the same frames, and a check that
  failed on the old crop panel runs again straight after the update.

- Keep a working CPU fallback eligible when a bird finder accelerator check fails,
  and automatically recheck a saved accelerator after runtime changes even if an
  earlier check erased its eligibility. Checks now use RF-DETR's full frame and
  tiles and match every admitted bird independently of score order. The status API
  retains historical failures with their date and runtime freshness, and finder
  checks log box differences for diagnosis.
- RF-DETR now prefers NPU, then a verified GPU, before CPU. Automatic checks try
  GPU if NPU fails and stop early when NPU passes. Unchosen RF-DETR CPU use on
  hosts offering an Intel accelerator produces a structured warning and an actionable
  Health incident counted in System status. Only disposable provider probes cap CPU
  threads and run at reduced priority. Interrupted or unfinished checks retry with
  capped backoff; inconclusive checks preserve previous passing evidence.
- Finder checks tolerate score-floor jitter and full-frame/tile NMS survivor swaps,
  including chained groups where one device keeps two overlapping boxes and the
  other keeps one. A check with no birds in the CPU baseline reruns on a changed
  photo set at most every four hours. The Settings finder card names the backend's
  planned device for the running finder.
  Settings uses stable failure codes and completed execution evidence, including
  verified GPU recovery when the saved NPU cannot run the model.
- Automatic finder checks no longer spend power proving nothing. An Intel image on
  a host without an NPU or GPU never runs a CPU-only sweep, and a sweep that opened
  no accelerator is final instead of retrying as "could not finish". RF-DETR stops
  after an unusable CPU baseline instead of compiling the NPU and GPU, never probes
  OpenVINO CPU, and an empty baseline backs off from four hours to once a day. An
  owner-run Check devices is recorded so the automatic check does not repeat it.
- Finder checks no longer pass two surviving boxes that only share a suppressed
  neighbour, and report the survivors' own overlap.
- An Intel CPU (OpenVINO) choice no longer raises the CPU Health incident. A check
  that passed after the last frame clears it without waiting for the next bird,
  one ongoing CPU condition is one incident, and a damaged check record says to run
  Check devices instead of promising a retry.

- Collecting motion review photos uses much less CPU, and a restart no longer starts a long
  full-core catch-up. The Intel image now decodes the sampled frames of each motion recording
  on the Intel GPU (VA-API) with a small built-in decoder. On a 2688x1512 camera that cut
  decoding from about 1.4 to 0.5 CPU-seconds per recording, with the same detections on 20
  test recordings. Other images, and Intel hosts without `/dev/dri`, keep decoding on the CPU and
  say so in the log and in `GET /health` under `garden_motion_decode`. The image grows by about
  26 MB. After a restart, footage older than ten minutes (previously thirty) is skipped in one
  step, and one log line says how many windows were skipped. Faster catch-up is limited to 30
  scans in any ten minutes, and the worker runs at a lower scheduling priority than bird
  classification.
- Fixes motion collection retrying the same night-time recording every 30 seconds on a
  high-resolution camera. Infrared footage with keyframe pre-roll exceeded the 16 MiB download
  limit and failed as an error instead of being skipped. The limit is now 48 MiB, and a
  recording that is still too large is skipped and counted under **Collection status** as
  `size_limit`.

- **The bird finder card says where the finder runs, once, and why.** Settings → Models now has one
  "Runs on" row built from the last device check: the device that passed, or "CPU · Intel NPU
  failed the device check on 12 Nov" with the measured cause when the backend reports one. The
  repeated bold device sentence on every finder option is gone, and nothing guesses "not available
  in this image, on this host, or for the active model" any more, for the finder or for the
  identification model.
- **A saved device that has not passed stays saved.** The Device list names it "not passed on this
  host" and keeps it selectable, with one line saying the finder runs on CPU until it passes and
  what to do: check devices, or choose Automatic. Other devices that have not passed are named the
  same way but cannot be chosen until they pass, because the save would be refused.
- **Check devices is one short button with its explanation under it.** Re-download moved behind
  Repair, and the background on the fallback finder and when a change takes effect is under "How
  the finder works".

- **Model evaluation reads in your language and says what each choice does.** The page was English
  only, with options named after files ("Include per-image details (results.jsonl)", "Sweep image
  providers") and "Internal Server Error" as its only error. It is now translated in all nine
  languages and built from the same panels, switches and buttons as Settings. It explains what an
  evaluation does in one sentence, with the detail behind **How this works**, names columns by what
  they measure (**First guess right**, **Slow photos**), shows models by the names Settings uses,
  and writes each provider result and warning in words with the next step. See
  [Model evaluation](docs/features/model-evaluation.md).
- **Checking every model states its download first.** The option downloads every model you have not
  installed; the page now says how many and how large (for example 2 models, about 1.3 GB) and asks
  you to confirm before it starts. A model with no known size is counted apart from the total
  instead of adding nothing to it, and the page says the download may take a while and that the
  models stay on disk until you delete their files in Settings → Models.
- **A stopped evaluation says why, and what to do.** Model evaluation, the setup wizard and the
  provider check in Settings showed whatever the server had raised. A run now records a reason code
  (`error_code`: no installed model, no test photos, a failed request, and so on), each shown as a
  cause and a next step; the exception itself stays in the server log and is no longer written to
  the run's summary or answered by the API. The run and list answers have a declared shape
  (`ModelEvalRunResponse`, `ModelEvalListResponse`), see [the API reference](docs/api.md).
- **A failed read is no longer shown as "No runs yet".** Loading, empty and failed are separate
  states, a problem names its cause and the next step with **Try again**, and the page keeps its
  place while it reads. Only the files an evaluation wrote are offered for download
  (`available_artifacts` on `GET /api/diagnostics/model-eval/runs/{run_id}`), including each
  photo's result when you asked for it.
- **Model evaluation** answers the header's Refresh,
  and no longer re-reads a finished evaluation every two seconds while another one runs.

- Fixes the Intel GPU reading on the xe driver sinking towards zero after a while, even
  when the GPU was busy (#944). xe's busy counter for each client wraps at 2^32 cycles,
  and every client that wrapped had stopped counting. YA-WAMF now follows a busy counter
  through the wrap and counts the work done across it. When that work can't be bounded by
  the clock interval beside it, YA-WAMF leaves that one interval unmeasured instead of
  guessing. Support bundles mark these samples `counter_wrapped`, so they're no longer
  shown as `counter_regressed`.

### Privacy and honest claims

- About no longer promises "Nothing leaves your network except the calls listed below" over a list
  that left out Google Fonts and Wikipedia and marked the OpenStreetMap tiles disabled whenever
  eBird was off. The list is now built from the conditions under which each request is really
  made, and every row says what it sends:
  - three groups: what this server sends, what each viewer's browser sends, and what happens only
    when you connect an account, press a test button or run diagnostics;
  - usage statistics and health reports are separate rows, because health reports send with usage
    statistics off; Garden alerts have their own row, because they can use their own channels with
    every bird channel off;
  - a switch that cannot send is not shown as on: AI needs a saved key, BirdWeather a station
    token, iNaturalist submissions a connected account;
  - coordinates are disclosed wherever they are sent (weather, eBird, BirdWeather, iNaturalist's
    local data), and AI and notification rows list the classes of data they carry;
  - model downloads name Google Storage as well as GitHub, and the startup repair of a model's
    missing configuration file is listed;
  - states read On, Off, Always or When used, and a guest is told a setting is the owner's to see
    rather than that it is off.
  - a notification channel reads On only when it can deliver: switched on and holding its
    credentials (a Telegram token and chat, both Pushover keys, a recipient and a mail server or
    an account that is still connected). Garden's own channels are counted the same way;
  - the test buttons are described as they behave: the email test uses saved settings, needs email
    on and sends no picture; the placeholder picture address belongs to the Discord, Telegram and
    Pushover tests; the AI test runs only while AI is on;
  - a Garden alert's link to the record is disclosed, with what it contains;
  - two requests nobody presses a button for have their own rows: the deletion request sent when
    the last telemetry opt-in is switched off, and the download of Garden's check model by a due
    automatic check.
- Settings → AI no longer shows `$0.00` for a model that has no price. A model without a rate reads
  "Not priced", usage with no prices at all reads "Cost not estimated: add prices", and a total
  states how many requests it covers and which models it leaves out. `/api/stats/ai/usage` reports
  the same coverage ([API](docs/api.md)), and its per-day rows no longer carry a cost that was
  never calculated.

- A species or Garden animal is only ever described by an article about it. A Garden record of an
  Eastern Gray Squirrel showed Wikipedia's summary of a mite, because the mite's article names the
  squirrel as a host and any mention of the scientific name counted as a match. The description
  is now the article that iNaturalist's record of that exact taxon links to, in your language
  where Wikipedia has one, and in English where it does not, with a note saying so ("Description
  from English Wikipedia") and the text marked as English for screen readers. If Wikipedia has since moved the
  linked article, the new one is used only when it is still the same taxon. Only when the record links no article is one looked for by name, and
  it is then shown only if the taxon is the subject of its title or opening sentence: a host, a
  prey species, a member of a genus named in passing, or a subspecies' article offered for its
  parent species is refused, and the record shows no description rather than a wrong one.
  Birds looked up by name are checked the same way whenever the taxonomy knows their scientific
  name. Descriptions cached by an earlier release are looked up once more the first time they
  are read, so a wrong one already stored is replaced rather than served.
- A record and its family tree use one name for the species. A record headed "European Starling"
  no longer ends its family tree, titles the tree dialog, or labels the selected node in the tree
  with the catalogue's "Common Starling"; other ranks and other species keep the catalogue's names.

- **Delete all history** in Settings → Maintenance now counts the detections before it can be
  confirmed. The question said "Delete all 0 detections" on an install holding hundreds, because
  the count was only ever read on the Data tab. It now says it is counting, then states the number
  the reset will really delete, hidden detections included, and if the count cannot be read it
  says "all detections" with no number. The number confirmed is sent with the request, and the
  server compares and deletes under one database write lock: if detections arrived while the
  question was open, nothing is deleted and the question is asked again with the new number. The confirm button reads **Delete all history permanently**.
  **Purge old records** reads its count at the moment of asking too.
- A detection record says "Frigate no longer has this event or media" only when Frigate answered
  that the event is not found, or the media integrity scan recorded it missing. When Frigate was
  unreachable, slow, erroring, refusing YA-WAMF's credentials or simply not asked, the record now
  says which, with what to try, and no longer offers "technical details" when no error was recorded. `/api/events` reports
  what Frigate answered in a new `frigate_event_check` field
  (see [the Frigate event guide](docs/troubleshooting/frigate-event-not-found.md)).
- The first-run wizard's Cameras step no longer shows "Loading your saved settings…" with Continue
  disabled while it is really waiting for Frigate. It says it is asking Frigate for its cameras,
  waits at most 8 seconds, and lets setup continue with the cameras already saved; after that it
  says Frigate did not answer and offers typed names. Back, Skip step and Continue now stay inside
  the wizard's card while the step scrolls above them, instead of being cut off at 1440×900.
- The wizard's review no longer says "Configured" for a model that cannot name a bird. It reads
  the classifier's own runtime report, as the model step does: **Needs a download** when the files
  are missing, **Could not load** when they are there but the model failed to load, **Loading** while it is being
  loaded, **Ready** or **Running** only on positive evidence that it is, and **Chosen** when
  nobody could check. About's pipeline says "Not
  installed" for a missing model instead of "Not loaded yet", and the status sentence names it as
  the chosen model.
- The "not responding" and "could not finish starting" screens no longer say "Your feeder data is
  safe", which nothing had checked while the service was down. About's browser step says
  "Connected" instead of "Live", a word kept for camera events.
- A saved diagnostics bundle on the Health page reads "1 group · 1 event · 1 snapshot" instead of
  "1 groups • 1 events • 1 snapshots", in every language.
- The review queue gives each visit its own reason. A bird the model could not name is no longer
  described as "below the naming threshold"; the dialog says there is no species to confirm, as
  the Dashboard card does for the same visit.
- Species details opened from a Leaderboard row lead with the visits that row showed, in its
  window ("Visits, last 30 days"), followed by the all-time detections.

- **"Frigate could not be reached" messages no longer repeat your Frigate address in full.**
  When a photo, clip, timeline preview or live stream cannot be fetched because Frigate is down,
  visitors now see a plain "Could not reach Frigate. Try again in a moment." with no address at
  all. As the owner you still see which Frigate was tried, shortened to `scheme://host:port`, so a
  username, password, token or private path in a reverse-proxy URL is never shown. The Frigate
  and BirdNET-Go connection tests, the owner connectivity check, the notification test and
  eBird searches follow the same rule.
- **Logs keep integration credentials out of error lines.** Frigate, Home Assistant, BirdNET-Go
  audio and spectrogram, email snapshot, media-probe
  and unexpected-error log lines reduce any address in an HTTP error to `scheme://host:port`
  and hide `token=`-style values, including in the logged traceback. Verbose HTTP client logs do
  the same for every request, and mark a shortened address with `/***REDACTED***`.

### Safari, accessibility and wording

- **A new text size reaches every word in Safari straight away.** With Reduce Motion on (on the
  iPhone or in YA-WAMF's own Accessibility settings), choosing a larger or smaller size under
  **Appearance → Text size** left most of the page at the old size in Safari until it was reloaded:
  the sidebar, the status lines, the footer and the words inside cards and buttons. Reduce Motion now
  turns transitions off rather than making them very short, which is what kept Safari from passing
  the new size on.
- **The record's photograph fills its frame in Safari.** On a wide screen a short record showed its
  photograph narrowed, with a black band beside it, and the label naming a crop at the top of the
  frame sat on the crop's outline instead of under it.
- **Notification rows keep their words inside the row at a large text size.** A long word in a
  message, and a stopped job's "41 / 120" and "stopped" labels, now break or wrap rather than
  running past the row's edge.
- **Leaving YA-WAMF in Safari goes where you asked, on a Mac and on an iPhone.** Going to another
  address while a page was still loading made Safari stop that page's loading code with the same
  message an out-of-date app gives, so YA-WAMF reloaded itself and cancelled the navigation. Before
  reloading for a page that failed to load, YA-WAMF now asks the server which version it runs, and
  reloads only when the server runs a different one. This does not depend on timing or on Safari saying
  the page is being left, which Safari on iPhone does not. On the same version nothing reloads, and the
  page keeps its **Try opening again** button. If the server cannot be reached, YA-WAMF does not reload,
  and no longer claims it was updated: it says the page could not be opened and the server could not
  be reached to check for an update, and asks you to check your connection and refresh. A tab's one automatic reload is used only when a reload
  actually happens. The failed load is still written to the log.

- A notification test no longer says a channel "did not answer" when something else answered in
  its place: a proxy's or a sign-in page's reply now reads "Something answered in place of
  Telegram. Check for a proxy or sign-in page between YA-WAMF and the internet, then test again."
  A channel that is not set up names the fields it is missing, and a test that passes says so in
  your language.
- A test email that YA-WAMF could not build no longer sends you to check the mail settings, and a
  slow Gmail or Outlook no longer mentions an SMTP host.
- Live announcements are described by what they do (each new bird is read out as it arrives), and
  the announcement itself is spoken in your language. "Hide record" uses each language's word for
  a record.

- Fixed: a notification channel's test said "Passed" when nothing was delivered. A Discord webhook
  on an address that does not answer, a refused Pushover key or a Telegram chat that does not
  exist all read "Test notification sent". The test now passes only when the channel accepted the
  message. Otherwise the step fails and says why and what to do next, for example "Discord did
  not answer. Check the webhook address, then test again.", in your language and without ever
  showing the webhook address or a token.
- A test email that the mail server did not accept now says what to check (the SMTP host, port,
  user name and password, or to reconnect Gmail or Outlook) instead of "Failed to send test
  email".

- Fixed: twelve French sentences showed a box, or nothing, where a colon, a semicolon or a
  question mark belonged, for example in the connection test's failures ("Broker MQTT : le nom
  d'hôte…"), the server-failure message and first-run setup. The punctuation is back.

- About's version chip keeps a slot of its own beside the title and cuts a long version short, with
  the whole version in its tooltip, so a long version (a development build named after its branch,
  or the running version replacing the build's) no longer rewraps the title or moves the portrait
  beneath it.

- Model evaluation's explanations now keep a reading measure, so their lines no longer run to
  around 100 characters on a wide screen.
- Under the hood, a browser test now opens every page at 390, 768, 1024, 1440 and 1920 px and
  fails on a sideways scroll, a line of text past about 80 characters, or a content-heavy page that
  uses less than 70% of a 1920 px window.

- The setup wizard is in plainer words. The model step asks you to "check it runs on this machine"
  instead of "validate on my hardware", and lists "devices" rather than "providers available in
  this image". The cameras step no longer quotes Frigate's `min_score / threshold /
  min_initialized` settings: it says that Frigate decides which snapshots it sends. Importing
  history speaks of visits, and sign-in speaks of the owner rather than an admin.
- About says what is kept "in one file in your data folder" rather than "SQLite under /data", calls
  the naming step "Model", and its list of outside services speaks of visits. Durations and sizes
  on About, in the wizard and in Model evaluation no longer split from their unit at a line end,
  in every language.

- **About leads with what is leaving your network now.** "What leaves your network" lists what is
  sending now (On and Always) first. A visitor also sees there, marked Owner only, every request
  that follows a setting only the owner can read, under a heading that says so, because a request
  that may be made is never folded away. What is switched off or made only when someone starts it
  waits behind **Show everything YA-WAMF can contact**, with a count of how many more there are.
- **About uses a wide screen.** From 1280 px what it stores and sends and the credits stand in a
  side column beside the portrait, the pipeline and this instance, at about a line's measure; on
  narrower screens they follow in the same order. The pipeline lays its steps out by the room it is
  given, four a row in the main column and all seven on the widest screens. In This instance the
  bird identification sentence has the whole row, above the running time and the issue report.
- About is drawn from the design tokens, so it follows the light, dark and high-contrast themes
  without colours of its own.

- The first-run setup wizard draws from the app's colour tokens in light, dark and high contrast,
  and its connection check marks a passed or failed test with the same shaped status icons as the
  rest of the app.
- On a phone or small tablet held sideways (any screen up to 640 px tall, such as 844 × 390 or
  1024 × 600) the wizard tightens its header and footer and drops the step's decorative icon, so the
  step itself has more room while Back, Skip and Continue stay in view. The "Skip setup?" prompt
  keeps its two buttons in place and scrolls only its words, so it never pushes the step's actions
  off the card. If skipping fails, the reason shows just above those buttons, where it is seen, and
  the words can be scrolled from the keyboard in every browser.

- The Notifications page is drawn from the design tokens, so its timeline, filters and progress
  bars follow the light, dark and high-contrast themes. Amber still marks only what needs you,
  green what is done, and a job that stopped reporting has a grey bar that no longer moves.
- An empty Notifications page, or a filter that matches nothing, now uses the same empty state as
  the rest of the app.

- Model evaluation now names each model the way Settings › Models does: what it is for ("Birds
  and wildlife, high accuracy") with its technical name beneath ("ConvNeXt Large"), instead of the
  catalogue's own name and its bracketed claim ("Elite Accuracy"). About's pipeline names the
  running model the same way.
- Under the hood, a glossary ([docs/standards/glossary.md](docs/standards/glossary.md)) now fixes
  one word for each thing the app talks about (a visit, a capture, a record, the naming threshold,
  Unknown bird, Health, Explorer and more), one form of address per language and the rules for
  units. A copy lint in the test suite counts every string that breaks it, in all nine languages,
  and that count may only fall. No wording changes yet beyond the model names; the copy pass
  follows namespace by namespace.

- The Health page, the connection and model test dialogs, the jobs banner, the header and the
  sidebar now draw every state the same way: a worded chip with its own icon shape (a tick for
  healthy, a diamond for "needs you", a cross for failed, a disc for running, a ring for off or
  unknown), so a state never rests on its colour. Empty and unreadable sections say what is
  missing and why in one plain sentence, and the Health load chart has its key under it and a
  "Show the data as a table" view listing every sample it drew, at the time it was read. Dark
  mode and high contrast follow from the same colours, so these screens no longer need colours
  of their own for each mode, and status callouts in dark mode are a quiet tint with an amber,
  green or rose edge rather than a heavy fill.
- Times, scores and other figures use lining, evenly spaced digits everywhere, so the display
  typeface no longer sets "08:00" as "o8:oo" or "100%" as "1oo%".
- The language menu marks the chosen language with a check and as the checked choice for screen
  readers, and keeps its highlight in high contrast, where every language used to look the same.
  It now works fully from the keyboard: it opens on the current language, the arrow keys, Home
  and End move through the list, Enter or Space chooses, and Escape closes it and returns to the
  button.
- A test that warned now shows amber in the dialog's progress bar and green for a passed step,
  where a passed step used to be the brand colour.
- Under the hood, colour now comes from semantic tokens (surface, text, muted, status tones and
  so on) resolved once for light, dark and high contrast, with shared `Panel`, `StatusChip`,
  `StateBlock`, `PageHeader`, `Stat` and `ChartFigure` components. A unit test proves every
  token pairing meets WCAG 2.2 AA in every mode and colour theme, and a CI ratchet stops any
  file, stylesheets included, adding raw palette colours, `dark:` overrides or arbitrary values.
  The baseline it counts against can only be lowered, locally and against the target branch; see
  [design tokens](docs/standards/design-tokens.md).
- Heard-call scores under 60%, in the Explorer and the call player, are amber again in the
  classic theme; they had taken the theme's secondary colour, which classic painted green.

- High contrast works over the light theme. Turned on there, headings, labels, section names and
  the unsaved-changes count stayed near-black on the black page. The mode is now one black scheme
  whatever theme you chose: every text colour is repainted (white, yellow for links and choices,
  green, amber and red for states), a primary or chosen control is yellow under black words, a
  switch that is on is yellow and one that is off is grey, and a disabled control keeps readable
  words inside a dashed edge, on black even where it is yellow when usable. Words inside a filled
  badge or button follow its fill, and the record's AI panel follows the mode. It holds combined
  with the reading font, and your own theme returns when the mode goes off.
- The font option is named for what it is: **Reading font: OpenDyslexic**. It no longer promises
  better readability, which is for the reader to judge.
- One bird has one name and one score colour on the Dashboard. The **Needs your call** card and
  the review queue name a visit as the field log does, in your naming style and language, and the
  card and the capture pop-out colour a score by the same bands as every other page (amber under
  60%, the brand colour under 85%, green from 85%).
- A visit without a species reads **Unknown bird** everywhere, translated, and is renamed at once
  when you change language. The score a visit must reach is the **naming threshold** everywhere,
  Settings › Detection included.
- German addresses you one way, with Sie, on every page, and the weather a visit was recorded in
  ("Rain", a wind direction) is translated in all nine languages.
- Hours on charts follow your clock. The Species detail **Time of day** axis read "12 AM" in an
  app set to the 24-hour clock, and its first and last labels were cut off on a phone. Chart and
  day-strip dates, and the "last seen" age of a BirdNET-Go source, follow your date format and
  language too.
- About describes itself: its subtitle says what the page holds, the "Did you know?" card of
  general bird facts is gone, and the latest visit is read out by the words on it.
- The Leaderboard's headings step down one level at a time in **Heard** as in **Seen**.
- Every map credits OpenStreetMap, and the range map's hint names the zoom it has ("Use + and −")
  instead of a scroll zoom it does not.

- **Health is readable in both themes and says what it measured.** Subsystem detail is one ruled
  list in full-contrast ink, with each state in a worded label instead of tinted cards and dimmed
  text. Labels say what they count ("Messages being handled", "Failures in a row") rather than
  "In flight" or "Open until: Closed", and video analysis says whether it is paused and until when.
  A pipeline with the broker down reads as not measured, not healthy. The broker's last failure is
  worded from its cause ("the host name … was not found. Check the address.") with the client's
  own text under **Technical details**, and the commonest backend warnings, such as a detection
  dropped because naming its snapshot took too long, are said in plain words with what to try. Any
  other warning reads "A processing step failed" and never shows the backend's raw error, which can
  hold paths and addresses, outside **Technical details**.
  While the first reading loads the page says so and holds its space; if it cannot be read it
  claims no state; if a refresh fails it keeps the earlier reading and says how old it is, until a
  read (from the page or in the background) succeeds; a slow, older answer never replaces a newer one. On a
  phone each process in **Resource use right now** is a short list, so no column is cut off, and
  **Clear error history** now sits with **Earlier incidents**.
- **One name for Health.** The sidebar, the System status link, the Notifications link and the
  server-error hint all call the page Health. The health notification states its cause ("The MQTT
  broker is not connected, so no new detections can arrive.") instead of "Health status: degraded".
- **The jobs banner counts honestly.** It counts every job once by its real state ("4 jobs: 1
  running, 3 queued", never "5 jobs running" over "1 running"), says what the leading job is doing
  or waiting for ("Video analysis: waiting for Frigate to answer"), drops the "capacity" wording,
  and draws a progress bar only when there is a measured total. `GET /api/jobs` reports the new
  `waiting_for_frigate` phase, and `GET /api/diagnostics/connections` the broker failure's
  `last_error_cause` (see [the API reference](docs/api.md#debug-owner)).
- **Audio history never shows a zero it did not measure.** While it loads the figures and charts
  show placeholders, not "0 heard" and "No activity yet"; if the history cannot be read the page
  says so with what to try (the server's words under Technical details) and shows no figures; a
  failed refresh keeps the earlier reading and says when it was read. Every chart has **Show the
  numbers** with its values as a table (each day as the calendar day counted, in any time zone, and
  all 24 hours), and the species mix key shows each slice's count,
  "Other species" included. The top species' reference photos load only when that list comes
  into view.
- **A favourite's failed copy says why.** Instead of "Archive failed · Try again", the record says
  what was not kept, the cause (Frigate could not be reached, the disk is full, …) with what to
  check, and whether YA-WAMF will try again by itself. Until the copy's status has been read it
  says only that it is checking, and if that check fails it says so and offers **Check again**. A matching call is stated once, in the
  facts with its score.
- **Notices no longer cover a dialog's close button.** While a dialog is open, toasts appear at
  the bottom left.

- The detection record now reads, and is walked by keyboard, in one order: the
  identification, the decisions about it, the facts, a short species summary with a
  link to its source, then the identifiers. Confirm and Pick a different species sit
  directly under the name; Score again, Change the common name, Hide and Delete
  permanently wait in the **More actions** list, and Species details is a link beside
  the name. The archive status of a favourite is a line in the record instead of a
  pill over the photograph, the video analysis card no longer shows the model id or
  device, and a disabled Find more birds says why. The identifiers are a plain panel in the current
  theme instead of an imitation terminal window, and the close button has a strip of
  its own so nothing scrolls underneath it. A dialog whose last control is a
  collapsed section can now be reached by keyboard.
- About no longer shows "Running for Unknown" beside an availability figure. The
  running time is read from the backend and, when it cannot be, the card says it was
  not measured; availability is labelled with its 24-hour window. The card names the
  runtime and its device ("TFLite on CPU"), the page shows one version string, and
  the latest visit falls back to the newest stored photograph when no cropped one is
  in reach. With no picture at all the facts sit under the title instead of beside an
  empty frame. The pipeline cards share one style with the state as a dot and a word,
  and model names no longer break mid-word.
- Species detail labels its count "Detections, all time" (or "shared history" for a
  visitor) and says how that differs from the Leaderboard's visit counts. The Audio
  history species ring adds an "Other species" slice so its total is the page's
  "Heard" figure.
- The footer of every page carries the version, the licence and the links only. The
  bird facts moved to a **Did you know?** card on About, where a fact changes only
  when you ask for another. How the project was built is said once, in About's
  opening paragraph and its thanks.
- A failed MQTT or BirdNET-Go connection test now states the cause (host name not
  found, nothing answering, no answer in time, user name or password refused) and what
  to check, instead of "Check logs" or an exception name, and says it in the page's
  language: the backend answers with a cause code and the host and port only, and the
  page words it. A server failure that gives no reason, such as a bare "Internal Server
  Error", is now explained with what to try and where to look instead of being shown raw. The test dialog has one close
  button, states each stage's outcome in a word, shows a summary only when it adds
  something, and offers **Test again** after a run.
- First-run setup is nine steps instead of ten: the history import and the usage-stats
  question share one **Optional extras** step. A disabled **Continue** says why, the
  model step always opens with a model selected, the connection step offers **Set up
  later** and says exactly what waits on Frigate and the broker, and setup opens on its
  heading rather than on **Skip setup**.
- Notifications say once, above the list, that jobs and system events are shown only to
  you, and draw a progress bar only for work that is unfinished. A row that leads
  somewhere is itself the link, with the time on its title line, so the list is about
  half as tall. A failed connection test now ends each failed row with what to check. The process table on
  Settings → Health can be scrolled by keyboard.

- Colour now means one thing everywhere: amber appears only where something waits on you, green
  where something is confirmed, and the brand blue for everything else. Saved notes, model and
  provider chips, the analysis overlays, the eBird, iNaturalist and video panels in the record, the
  species page's section headings and the notification channel cards lost their amber, cyan,
  indigo and sky tints, and the decorative washes and blurred blobs behind the analysis overlays
  and the start-up screen are gone. Outlines drawn on photographs share one evidence colour. A
  layout test keeps every other colour out unless a component states why it needs one.
- Buttons, headings and labels read in sentence case across the app ("Clear history", "Keyboard
  shortcuts", "Test AI connection") in English and in the translations whose grammar uses it. A
  locale test now fails Title Case labels and em dashes in English fallbacks.
- The detection and Garden records name the subject once, in the rail's heading. The photograph
  no longer repeats it, the common-name card is now a "Change the common name" button, the species
  details button is no longer a second primary action, and the record stops saying that a source
  "was not recorded". The species dialog's sections are headed by words alone, without an icon
  tile beside each heading.
- The review queue offers "Confirm {species}" for every visit the model named, not only for new
  species, so a visit just under the naming threshold is one tap. A decision taken in the queue
  applies only while the visit still reads as it was shown: if another tab or person changed it
  first, nothing is overwritten, the queue says "This visit was changed elsewhere. It now reads
  …" and shows the visit as it is now. The API takes this as `expected_category_name` on
  `PATCH /api/events/{event_id}` and answers `409` when it no longer holds (see `docs/api.md`).
- Every dialog closes with the same round button, the video player is titled by the bird and the
  time instead of the event id, and the keyboard shortcuts panel lists the Explorer's day keys in
  place of the permanent hint on the page. The unexplained "Classification sources" line is gone.
- Clearer words: the error screen says what happened and what to do instead of "Something went
  wrong", empty states say what to do next, Audio history's filters show "Any species" and "Any
  source" instead of sample values, notifications say "Only you see this" in place of a padlock
  and "owner", and a model whose device is not known yet says so in plain words.
- Small labels above headings and groups ("Identified as", the sidebar's "Observe" and "Manage",
  "System status") are no longer spaced-out capitals. They read in sentence case like every other
  label, and the sidebar's group headings now match the Settings rail. A test keeps CSS from forcing
  capitals anywhere.
- A picture that fails to load keeps its place and shows nothing broken: no alt text spilling over
  the controls on it, no broken-image icon. The record's spectrogram keeps its size, says quietly
  that there is no spectrogram for the call, and the call can still be played. On the Leaderboard
  wall a missing picture keeps its cell and names the bird, so nothing on the wall moves.
- The small dots between facts (in the footer, on Explorer cards and elsewhere) now take the colour
  of the text around them, so they meet contrast in both themes, and screen readers no longer read
  them out.

- **The Leaderboard is readable at twice the text size.** The ranking is a table only where its
  columns have room at your text size; with larger text or a narrower window it becomes stacked
  rows, each with its rank, name, evidence, last visit and count shown whole. The summary
  figures, the Seen / Heard / Both switch and the weather line wrap in the same way. Before, the
  columns overlapped and names ran out of their rows.
- **The Leaderboard's share bar has a key.** Every colour is named under the bar with its share
  and count, all the time. Before, a narrow segment had no visible name until you hovered or
  focused it, and a long name was cut with an ellipsis.
- **Small print, secondary text and normal text stay three sizes at every text size.** At the
  Smallest Appearance size they had all become 12px, and at Standard two of them were equal.
  Normal text now stays a step above small print (13px over 12px at Smallest), and secondary text
  sits between them.
- **Sign-in tells you what to fix.** A missing username or password is named under its own field
  in your language, in place of the browser's "fill out this field" bubble. A refused sign-in
  says "That username or password is not right. Check both and try again. Passwords are case
  sensitive." in place of "Invalid credentials", and too many attempts, a server fault and an
  unreachable feeder each say their own cause and next step.
  If you press Enter with the cursor already in the empty field, a screen reader is told what is
  missing; when the cursor moves to the field at fault, its message is read with the field, once.
- **Doubling the browser's text size doubles the text on a large display too.** Above 1280px wide
  the extra size a large display gets was a fixed number of pixels, so text grew by 1.85 to 1.96
  times; it is now a share of your own text size and grows by exactly two.
- **Notifications no longer jumps as it loads.** The history is drawn once the background jobs
  have been read, so job rows arriving a moment later do not push the list and its page controls
  down a phone screen.
- **A screen reader keeps the time and score while you select visits in the Explorer.** The
  labels on a photograph pass clicks to the card during multi-select, as before, but are no
  longer hidden from assistive technology.
- The type scale is now checked in a real browser at every Appearance text size and at twice the
  browser's text size, in place of a test that repeated the stylesheet's own arithmetic.

- **Keyboard focus is easy to see in both themes.** Every shared control now draws one opaque
  focus ring that stands out from whatever is beside it (3:1 or better against the page, a panel
  and a tinted row, in the light and dark modes of both colour themes). The old ring was a
  half-transparent tint that measured 1.6:1 on white. The ring appears for keyboard focus and no
  longer flashes on a mouse click. Controls over a photograph or in the video player use a lighter
  ring that reads on a dark ground.
- **Small print is larger and darker.** No text is set under 12px any more: at the Standard text
  size the smallest labels were 9.6px. The floor follows your browser's text size and your Appearance
  text size, so small print grows with each step and doubles when the browser's size is doubled.
  Page titles are no longer made smaller to fit a narrow screen at a large text size; a long
  title breaks onto another line instead. Helper text, timestamps, captions and coloured small text
  across the Dashboard, Explorer, Leaderboard, Audio history, Notifications, About and the record,
  species and review dialogs now meet 4.5:1 on the ground they actually sit on, tinted rows and
  the page background included.
- **Buttons are a comfortable size by default.** A kit button is at least 44px tall with its own
  padding, so a button can no longer shrink to a sliver.
- **Screen readers hear what the screen shows.**
  - The sidebar status is a real list inside a live region, and its **System health** link is
    named by its own words; the status tiles keep their tooltips.
  - Rows and buttons on the Dashboard, Leaderboard, Audio history, species page and video player
    are named by the words on them instead of a hidden label that left those words out.
  - The record's **Delete** and **Hide** actions are labelled buttons, not two unnamed icons
    told apart by colour.
  - Map pins, the setup and diagnostic progress bars and the video player's share fields have
    names; map pins are 24px targets.
  - The sign-in screen has a main landmark, the skip link always has a target, the phone header
    is a page banner, and About and Audio history use valid definition lists and heading levels.
  - The page declares the language you picked, so a screen reader pronounces it correctly.
- **A check result states each outcome once.** Test dialogs no longer repeat a failed step's
  sentence in the summary box; the summary names which checks did not pass (or that all passed).
- **Nothing moves or changes by itself in the footer.** The bird fact is chosen once per page
  load instead of turning over every eight seconds, and it is no longer amber, which is kept for
  work that needs you.
- **Words over photographs stay legible.** Time, score and camera labels on Explorer cards and
  the Leaderboard wall sit on a darker, unblurred fill; share-bar labels on the Leaderboard pick
  the ink that reaches 4.5:1 on every segment colour.
- **Long labels are shown whole.** Sidebar navigation labels wrap instead of being cut off
  (German "Beobachtung hinzufügen"), and the phone drawer no longer offers the desktop-only
  "collapse sidebar" control.
- **Nothing is cut off at twice the text size.** With the browser's text size doubled, species
  names, captions and row details on the Dashboard, Explorer, Audio history, Notifications, About,
  the record and its delete prompt, the connection test, the video player and the setup wizard now
  wrap onto another line instead of ending in an ellipsis or running under the figure beside them.
  The same names wrap at the normal size when they are too long for their row.
- **Selecting visits in the Explorer always selects.** While choosing several cards, the time and
  score labels on a photograph no longer take the click meant for the card.
- **The "Chosen" mark stays inside its thumbnail** in the photo strip, so it can no longer stretch
  the strip past its last frame.
- The video player's controls use one neutral style in place of three unrelated colours, and its
  playback state chip is no longer amber.
- The shared kit gains `focus-ring-on-dark`, `btn-on-dark`, `input-on-dark`, `photo-chip`,
  `switch-track` and `switch-thumb`; the rules are in
  [the UI standard](docs/standards/ui-ux.md#kit-rules-that-keep-aa-true). The Chromium suite now
  runs axe-core over the main routes with data on them in both themes and fails on any serious or
  critical violation.

### Faster pages

- **Pages open with a handful of files, not dozens.** A cold load used to fetch 45 to 73 separate
  script files; the app's code is now packed into a shell, one shared file and the page itself,
  so a page needs a few. The code loaded before anything is drawn is slightly smaller than before.
  Dialogs and the setup wizard keep their code apart and fetch it only when they open, and the
  charts, video player and maps still load only on the pages that draw them.
- **Pointing at a page in the sidebar starts loading it**, with a mouse or pen, or by reaching it with
  the keyboard, so the click that follows shows the page without a wait. A finger scrolling past a
  link loads nothing, and nothing is loaded ahead when the browser asks to save data.
- **An update that changes one page leaves the rest cached**: the other pages, the shared code and
  the languages keep their file names, so the browser does not fetch them again.

- **Pages read only what they show.** Opening About, Notifications or a Settings tab no longer
  reads the recent detection history; the Dashboard, which shows it, reads it when it opens, and
  stops reading it when you leave.
  Health builds its timeline from its own visit reading and no longer reads the history at all.
  Each Settings tab reads its own helper data when it is first opened: the BirdNET-Go sources on
  Integrations, the recording-clip check on Connection, and the backfill status on Data. Saving
  reads again what the save may have changed, so a new Frigate address is checked at once, and
  leaving a tab cancels a read it no longer needs. A
  backfill that is running is still followed on every tab, so its end is announced wherever you
  are, but the page learns that from the pushed status instead of asking on every tab.
- **A visitor's sidebar CPU line samples once a minute**, down from four times; an owner's line
  already follows the pushed status and makes no requests.

- An open Dashboard now follows the live stream instead of polling while nothing happens. The
  backend announces each newly stored BirdNET-Go call to the owner's open pages
  (`audio_detected` over `GET /api/sse`, with no detection in it; see
  [the API reference](docs/api.md)), so the Heard card, the day's call figures and the species
  checks read when a call is heard, hidden or restored, no more often than they used to poll, and
  the day's summary, visit log, species checks and review queue read when a visit, correction or
  Garden review is announced, with one safety read every five minutes. A read that fails is tried
  again at the old pace rather than trusted, and a stream that comes back after a drop is followed
  by a fresh read at once. A guest, or an owner whose live stream is down, polls as before. An idle
  Dashboard makes 9 requests a minute instead of 20.
- Opening a page asks each status question once. The shell, the page and its cards each read the
  same camera, version, update, classifier, analysis-queue and connection status, so most pages
  sent two or three of the same request on every load; readers asking at the same moment now
  share one answer, and only within one session and language. A failed read is never reused, a
  change the server announces is read fresh, a model change or settings save drops the shared
  reading of what names birds, and a view that has just changed something reads for itself and
  hands that reading on. The Dashboard's first read of the
  day waits for the owner's Garden switch instead of reading the day twice.
- Settings reads Frigate's cameras, the storage figures, the cache measurement and the version
  only on the tabs that show them. Settings › Appearance now makes 18 API requests on opening
  instead of 24.
- The Leaderboard opens on three rows of its photo wall (four on a phone), with every photograph
  sized to its cell and the full wall one press of **Show more visits** away, so the rankings are
  in reach and a cold load asks for 42 photographs instead of 84. The ranking is built once, as
  rows or as a table, whichever fits, instead of both with one hidden; its large readings are no
  longer wrapped in reactive proxies; and dates across the app are formatted with one reused
  formatter per format. On a slow phone the page blocks for half as long while it opens.
- The Health page and Settings › Models no longer jump as they load. Health shows the sections
  beneath its verdict once the first health reading is in, since the verdict's length depends on
  what it finds; Models shows what follows the model list once the list has its first answer, and
  **Refresh** keeps the list in place while it reads again.

- An open page now asks the backend for far less while nothing is happening. A quiet owner page
  used to make 37 to 64 requests a minute (the sidebar's CPU line alone read 24 times a minute);
  it now makes 7 to 13, and the Dashboard 20. Each background reading is taken at the
  rate its source changes: the sidebar CPU line and the Heard card every 15 seconds, camera
  reachability and idle job and analysis status once a minute, backend health every two
  minutes, and the media-folder check every ten. Running work is still followed every five
  seconds, and every reader stops while the tab is hidden and reads once when it is shown again.
- Opening a page reads your settings once instead of two to four times: the shell, the camera
  status control, the Heard card, Audio history and the Settings page share one response.
- The Leaderboard opens with a fraction of the download. Its wall of visits now asks for a
  tile-sized photograph for each small cell
  (`GET /api/about/showcase/{event_id}.jpg?size=tile`, see [the API reference](docs/api.md))
  instead of a card-sized one, a ranking row reads its reference picture when it comes near the
  screen instead of all at once, and the charts below the fold are drawn when you scroll to
  them.
- Settings loads one tab at a time. The Connection, Detection, Notifications, Integrations,
  Security, Data and Beta tabs are now separate files fetched when opened, like Health,
  Enrichment, AI, Appearance and Accessibility already were, so opening Settings no longer
  downloads every tab.
- Pages no longer jump while they load. The footer used to show beneath a page that was still
  reading its data and then leap away; the page area now holds a screen of height. On
  **Settings → Health** the system chart, the status line and the "Updated" reading keep their
  space before they arrive, and the Leaderboard's loading wall is the height of the wall that
  replaces it.
- The Explorer no longer waits on a slow Garden read. A first page with Garden animals on shows
  its visits after at most 0.3 seconds; if the Garden captures are not in by then, one row above
  the visits says they are being read, then offers them with **Show Garden captures**, says there
  are none, or says the read failed with **Retry**. Captures that arrive late are not dropped in
  between visits you are already looking at.
- Settings that cannot be read are no longer shown as a form. If the backend does not answer when
  you open **Settings**, the page says so and offers **Try again** instead of a form of defaults
  or of an older copy that could be applied over the configuration the backend holds.

### Platform and dependencies

- Backend regression checks no longer wait indefinitely when a CPU recovery test's
  request fails before reaching its worker. Checks name each running test, dump
  Python thread stacks after 110 seconds, and stop a stalled test after 120 seconds.

- The dashboard now needs a newer browser: Chrome or Edge 111, Firefox 128, or Safari 16.4
  (iOS and iPadOS 16.4), or later. Nothing changes on screen in a supported browser. An older
  one, such as an iPad that stopped at iPadOS 15, still loads the page but draws colours, borders
  and focus rings wrongly; see [supported browsers](docs/setup/getting-started.md#supported-browsers).
  The cause is the move of the UI's styling to Tailwind CSS 4, which builds through Vite with
  its settings in `apps/ui/src/app.css` instead of `tailwind.config.js` and PostCSS. The stylesheet
  is larger as a result, 238 kB against 186 kB before (34 kB against 29 kB compressed).

- YA-WAMF's images now run on Python 3.13 instead of 3.12. Nothing changes in how it
  identifies birds: on the same photos the 3.12 and 3.13 images gave identical species and
  scores on CPU, an Intel GPU and an Intel NPU, with the same versions of TensorFlow, ONNX
  Runtime and OpenVINO. Python 3.15 was proposed and is not possible yet, because those
  runtimes publish no builds for it; 3.14 would have installed a pre-release TensorFlow. The
  evidence is in
  [the readiness review](docs/reviews/2026-11-13-python-upgrade-readiness.md). The CUDA image
  was built and starts, but could not be tried on an NVIDIA GPU. If you develop YA-WAMF,
  recreate your virtual environment with Python 3.13.

- Updates the backend's patch releases (pydantic 2.14.3, python-multipart 0.0.33, google-auth
  2.62.1), the UI build and test tools (Vite 8.3.6, Vitest 5.1.0, svelte-check, knip), the
  telemetry worker's packages and the pinned GitHub Actions. The development tools coverage and
  pytest-asyncio are updated too. Nothing changes in how YA-WAMF behaves.

## [2.23.2] - 2026-11-09

- The Species page no longer fails to load when two birds share a translated name, such as
  *Sitta europaea* and the family Sittidae, both "Kleiber" in German. Where names collide, charts
  and the activity picker now add the scientific name so you can tell them apart, and each picks
  out the right bird.

- Updates FastAPI to 0.162.0 and raises the minimum Pillow version to 13.0.0. The API contract is
  unchanged.

## [2.23.1] - 2026-11-07

- **Needs your call now counts everything waiting.** It used to work from your newest 50 detections,
  so on a busy day older visits dropped out of the count and the review, and it could say nothing was
  waiting when something was. The count and the list now come from the server, through the new
  [`GET /api/events/review-queue`](docs/api.md), and cover the whole 24 hours plus every new species.
  A failed read now says so instead of quietly leaving out new species.

- **Confirmed species show in the Explorer too.** Cards and rows now carry the **Owner confirmed**
  mark the Dashboard already had, in both views. A grouped visit shows it when any capture was
  confirmed, even if the photo on its card is a different one.

- **Small Birds and Medium Birds activate after a fresh download again.** Since v2.22.0 these models
  read their species names from the catalogue, so a new download has no `labels.txt`, but activation
  still asked for that file and stopped with "model files are missing or incomplete". Activation and
  the installed-model list now check the regional model actually on disk.

- **Needs your call holds up with older records.** It now places every stored time format correctly in
  the 24 hours, judges unknown birds by the same rule that displays them, counts every new species, and
  takes the count and list from one read. Finishing a walkthrough that could not hold everything says
  how many more are waiting, rather than "Queue clear".

- **Validating a model no longer switches to it on a new install.** Until a model had been chosen,
  the previous selection could not be put back after a validation, so the model being checked became
  the live one, stayed live after a restart, and the setup summary kept naming the old one.
  Validating now always returns to what was running, in the setup wizard, Model Manager and
  Model Evaluation.

- **The setup wizard lists your Frigate cameras instead of asking you to type them.** A mistyped name
  was accepted and marked as configured, and detections from every real camera were then ignored.
  You now tick the cameras Frigate reports, a saved name Frigate does not have is flagged, and the
  step says whether every camera or only some are being watched. Typing is only offered when Frigate's
  list cannot be read.

- **Setup picks up where you left it.** Reloading or closing the page part way through used to drop you
  on the Dashboard with no sign setup was unfinished. The wizard now returns to the step you reached,
  after signing in if you set a password, until you finish or skip it.
- **Review goes back to Review.** In the setup wizard, opening a section from the summary now returns
  to the summary instead of walking through every later step.
- **A failed Frigate test explains the token.** The Connection step now says how to set
  `FRIGATE_AUTH_TOKEN` when Frigate cannot be reached, since a Frigate that requires a sign-in fails
  that test.

- **The setup wizard's summary says what is really set up.** BirdNET-Go is on by default, so a new
  install read as "Configured: BirdNET-Go" with nothing configured; it now says it is listening with
  no URL to check it. The summary names the model that is running, not the file name `model.tflite`.
- **The model step reads more plainly.** Small and Medium Birds are labelled Experimental rather than
  Planned, a failed check is no longer also shown as a green completion and says why it failed, and
  the memory note and check progress are translated.

- **The setup wizard asks which region Small and Medium Birds are for.** With no country saved, these
  models silently used the North American species list everywhere, while saying "auto region
  selection". The model step now offers **Bird model region**, says which list will run, and warns
  when Auto has no country to go on.

## [2.23.0] - 2026-11-06

- Classifiers retain model-bound bird, non-bird and unknown group scores for
  counting qualification across ONNX, OpenVINO and TFLite. Added tested
  confirmation and crop-preparation rules. Own-crop confirmation is not yet used in
  capture counting, and the bird-finder default is unchanged.

- Added an offline check for multi-bird counting changes that requires frozen,
  individually labelled test images. Matching totals can no longer conceal a
  missed bird and a false extra in a qualification report. Bird-finder defaults
  and saved counts are unchanged.

- Image builds and checks use the exact Action revisions from verified successful runs, with
  a CI policy that rejects moving references. Dependency automation can still propose updates.
- Local environment files stay out of image build contexts, and the standalone frontend uses
  the committed dependency lockfile for strict installation.

- Updates the backend's Python dependencies to their latest patch and minor releases: pydantic
  2.14.2, pydantic-settings 2.16.2, alembic 1.20.1, and the development tools pytest 9.2.0,
  pytest-asyncio 1.4.1, coverage 7.17.0 and ruff 0.17.3. FastAPI stays at 0.143.2 for now.
- The classifier router's live proxy now forwards attribute deletion to the current classifier,
  as it already did for reads and writes, so a patch undone by deletion no longer outlives it.

- Updates the UI dependencies and moves component prop types to Svelte’s supported type annotations, keeping optional inputs and defaults intact with the updated checker.

- **The backend test gate allows ten minutes instead of eight for application tests.** Nothing
  changes for someone at their feeder. On GitHub-hosted runners the application lane took
  297 to 450 seconds across eleven recent runs, and one slower runner timed out at 480
  seconds with 93% of the tests finished and nothing hung. Ten minutes still stops a real
  teardown hang well inside the CI job's limit, and a test now keeps the deadline there.

- The API can search the species and taxonomic groups seen here by their common or
  scientific names, and find a bird or Garden capture by its exact record ID.
  Taxon filters narrow bird and Garden history while keeping guest sharing limits.
  These API additions prepare Explorer search; its interface is not included yet.

- Explorer has one search box that finds species and groups of species (genus, family or order) by their common names in your language, English or scientific names, plus cameras, days such as "yesterday" and a pasted Frigate event or Garden capture ID. Choosing a result applies the Explorer's existing filters, or opens the record. A group shows as a removable token and is kept in the Explorer's address; switching to visitors the group does not have removes it with a note. Visitors are never offered hidden or unshared records or camera names, and search loads no media. Opening a record from search is cancelled by any later choice, so a slow earlier record cannot open over a newer one or report a failure; the box's focus ring sits inside it so a phone's edge cannot cut it off. See [Search the Explorer](docs/features/explorer.md#search-the-explorer).

- **Settings → Beta features** is now a short introduction followed by one card per beta
  feature. Garden animals has a clear on/off switch, applied with the rest of the page, and a
  status line in words such as "On · 2 cameras · automatic checks on NPU". An amber dot appears
  only when something needs you.
- While Garden animals is on, a **Still to set up** list names anything it still needs (a
  camera, a required model download, a location for your country), each with a button that
  takes you there. Its settings are grouped into sections you can open and close: **Cameras**
  and **Automatic checks and naming** start open; **Models**, **Domestic birds you keep**,
  **Alerts** and **Where captures go** start closed.
- Turning Garden animals off now says exactly what that does: Garden stops collecting new
  captures, is hidden in the Explorer, stops its alerts and records birds you keep as wild
  birds, while existing captures and settings are kept for when you turn it on again.
- Garden's **Collection status** is now a short labelled list in plain words: **Device** (the
  preferred device, or "not used yet" until a check has actually run on it), **Last check**
  (the device that ran and when, or "None yet", and CPU when the preferred device failed),
  **Automatic checks**, **Motion photos** ("Off" or "On for patio") and **Saved crops**.

- Chickens no longer sit in the leaderboard's Needs a check card as "Red Junglefowl". When a
  flagged species is a domestic bird under its wild name, the card says so, and an owner with
  Garden on can choose "I keep Chickens: move to Garden". That declares the bird and moves its
  visible bird records to Garden, each hidden from bird history rather than deleted, and the
  message states how many moved, could not move or are still waiting. The same action is
  available to scripts as `POST /api/garden/domestic-birds/{bird}/keep`.

- **The family tree can now say what your feeder recorded of each species and group.** A new
  facts route gives each taxon its visits, first and last seen, BirdNET calls and your own newest
  photograph, rolled up for genera, families and orders, in one request per open level of the
  tree. Confirmed Garden visits count; unconfirmed captures and hidden records never do. Visitors
  see only the shared window, and photographs and call counts only where you share them.
- **Taxa carry their authority and year when the catalogue records one,** and a new names route
  lists a species' common names in the catalogue's other languages. The shipped catalogue does not
  record authorities yet, so none show until a catalogue release adds them.
- **Species information now includes the IUCN Red List's global category** where iNaturalist has
  one, and can describe a family or order. A group's description comes only from the taxon with
  that exact name and rank, never from a name search that could land on the wrong page.
- **Garden animals count as seen in the family tree** while Garden is on.

- **The family tree is now your feeder's tree.** Each species seen here shows your own newest
  photograph beside its name, its visits, and "heard" when BirdNET recorded it. Its card adds first
  and last seen, its calls, its IUCN Red List category in words, a short description and its names
  in other languages, collapsed until you open them. Genera, families and orders show the species
  seen beneath them, their visits and the most recent one, pictured by your photo of their most-seen
  member, and families and orders add a short description.
- **Garden animals count in their tree.** Confirmed Garden visits show on the animal's species and
  groups, with your saved crop as its photograph.
- **Every fact says when it is loading, missing or failed,** with **Try again** for a failed one,
  and a species never seen says "No visits recorded". The card stays inside the family tree and
  never covers the name it describes, fades at its foot when there is more to scroll, and a pinned
  card can be reached with Tab and closed with Escape.

- The family tree now reads like a field guide's classification. Genus and species names are set
  in italics, while families, orders and common names stay upright, and each rank is labelled in
  words and always reads from the class down, whatever order the catalogue returns them in. The
  small lineage on a bird's record, the Garden record and species details, the full tree and the
  name cards all follow the same rule and your Bird Naming Style.
- The full tree is drawn with tidy right-angled branches, rank headings above each column, and one
  set of markers explained by a legend: a ringed dot for this bird, a plus on a closed group, a green
  dot for groups seen at this feeder. Every group says "N species, M seen here" in the same words in
  the tree, the outline and its card, and a Garden animal makes no claim about bird visits.
- The tree, fan and outline can be walked with the arrow keys, Home and End, and each node is a full
  44 px row to click or tap. The tree shows grouping only: no authors, dates or relationships between individual birds are implied.

- Configuration saves and generated installation secrets use exclusive temporary files and
  owner-only POSIX permissions, preserving the previous file if a save fails.
- Changing owner credentials revokes existing login tokens, media cookies, stream tickets and
  live streams after the change is saved. Normal upgrades keep existing logins, and connected
  OAuth integrations and legacy API keys keep working.
- Integration API failures and SMTP/router logs redact configured credentials and credential
  URLs while preserving useful error reasons and existing HTTP statuses.

- A bird misnamed from one distant whole frame is now corrected by its crops. When the first name
  came from an uncropped whole frame, such as a recording frame used because Frigate kept no
  snapshot, and crops from at least two separate moments of the visit agree confidently on another
  species, the photo search renames the visit. It records the crop source and the number of
  supporting moments. Names from crops, video analysis, Frigate sublabels or your own choice are
  never replaced, and neither is a visit you have hidden. Hiding, tagging or choosing a species
  while the search runs still wins, because the final write checks again. Blocked, out-of-range
  and Unknown species never win, and the rename sends no new alert. See [Deep Video Analysis](docs/features/video-analysis.md#correcting-a-name-read-from-a-whole-frame).
- A renamed visit's photo is chosen for its new species. When every crop disputes a whole-frame
  name that is not corrected, the photo may show what the crops saw while the old name stays, a
  cue to check the visit. This never happens for a blocked, out-of-range, Unknown or non-bird crop
  species, or for a hidden, tagged or owner-chosen visit; their earlier photo choice stays.

- The dashboard no longer says "Nothing waiting on you" while the leaderboard's range check is
  waiting on you. **Needs your call** now also names the species the range check flags in the
  last 24 hours, for example "1 species may be misnamed: Red Junglefowl. Only the camera backs it
  and no birder has reported it within 50 km.", and **Open the checks on the Species page** opens
  the leaderboard's Day window at **Needs a check**. For an owner with Garden on, a flagged
  domestic bird offers the same **I keep Chickens: move to Garden** action as the leaderboard.
  While the check is loading or cannot be read, the panel says so rather than claiming nothing is
  waiting, and the day bar's "nothing to review" follows the same rule. Without eBird or a feeder
  location the check does not run, and the panel says only that every visit has a species. A list
  whose refresh failed stays visible, marked as possibly out of date with **Try again**, and a bird
  just moved to Garden, from the dashboard or the leaderboard, is not offered again while the reload
  is failing.
- `GET /api/leaderboard/species` now reports `nearby_check` (`checked`, `off` or `unavailable`), so
  a client can tell a range check that ran from one that is switched off or failed. When eBird
  cannot be reached after its six-hour cache has expired, the answer is `unavailable` rather than
  the expired report passed off as current.

- The Explorer search now starts the header row on a desktop, before the count and the view
  switch, and stays there when you hide the filters. A phone keeps it above the results beside
  **Filters**. Each result fits on one line (name, other name, rank, count) in a panel as wide as
  the box, and the result **Enter** would choose is tinted and marked with a return arrow.
- Chosen rows in the Explorer's filters, and flagged rows in the Explorer list and the Dashboard's
  field log, drop the thick coloured bar on their left edge. A chosen filter is tinted with a
  check; a row that needs you shows an amber dot beside its reason in words, on a fainter tint.

- Garden no longer retries crops it cannot build every hour. A failed crop is retried after 1, 2,
  4, 8 and 16 hours, then once a day, which cuts the repeated "crop unavailable" log lines for old
  captures whose Frigate snapshots are past retention to one a day each. A crop is never
  abandoned, so one that failed during a Frigate outage is still built later.

- Fog and night infrared on a Garden camera no longer show up as "Possible animal" on the
  Dashboard and timeline for half an hour. A motion candidate now stays out of sight until its
  automatic check decides: named animals go to Confirmed animals, empty scenes to Dismissed, and
  only those the check cannot decide reach Needs review. While candidates wait, Garden says how
  many are waiting. Nothing is held when checks cannot run or have made no progress on that
  camera for 30 minutes, and a failed check releases the capture.
- Automatic checks of candidates already found now take priority over scanning recordings for
  more. Before, a busy motion scan left checks waiting about 30 minutes on a quiet system. A
  camera under pressure no longer holds up checks on other cameras.

- Garden animal thumbnails in the Dashboard field log, the Explorer list and a Garden visit's
  captures now open the same larger preview as bird thumbnails, on hover or keyboard focus, with
  the saved crop (or the snapshot), name, score, state, time and camera. Escape or moving focus
  away closes it. Visitors get the preview only for photos the owner shares.
- A Garden pop-out's saved crop now fills the preview image like a bird's photo, with no bars. The
  open bird and Garden previews are also named for screen readers: the thumbnail is described by
  its preview (name, score, state and camera) for as long as it is open.

- Garden no longer shows animals it cannot name. A photo whose species score is below the naming
  threshold moves to Dismissed again, as Settings says, even when the check is confident an animal
  is there; a name the catalogue cannot bind with a low score is treated the same. Captures the
  previous behaviour left in Needs review are moved once at startup from their saved check; any
  you returned to review stay put. Every dismissed capture keeps its Return to review action.
- A single Garden capture's Dismiss button now says "Dismiss capture" instead of showing only an
  eye icon.
- A disabled Check photo states its real cause, such as the Garden model being busy, instead of
  always asking you to download a model that is already installed.

- A visit's species is no longer re-read from a whole-scene photo when every bird crop from the same
  visit names a different species. Automatic analysis used to reclassify the whole frame that the
  photo search left on display. It could then rename the bird, or re-confirm a wrong name and record
  the whole frame as its evidence, even when every crop disagreed. That analysis now keeps the
  existing identification and reports **No confident result**. It still runs when a crop agrees or
  when no crop exists. An owner-requested **Score again** or species choice is unaffected. See
  [Deep Video Analysis](docs/features/video-analysis.md#how-it-works).

- Custom Discord webhook credentials stay hidden in verbose HTTP logs when the
  URL is normalised or its query changes, including credentials supplied per send.
- Bird email alerts display species names, cameras and weather as text and escape
  HTML link and image attributes. Plain-text emails keep their original content;
  Garden emails retain their existing HTML escaping.

- A species card in the family tree now shows a reference photo for Garden animals such as the
  domestic dog. The card asked for the species by its scientific name without saying so, so the
  lookup tried the bird sources first and found nothing for a mammal.

- A species' card in the family tree no longer stays grey without its reference
  photo. Hovering a name and then clicking or focusing it before the photo
  arrived discarded the lookup, so the card waited for a photo that never came.

- A dawn or dusk burst of false alarms at one bush no longer delays the check of a real animal
  elsewhere on the camera. Candidates at a spot where an automatic check found nothing in the
  last 12 hours are checked after the others, for at most 30 minutes each. They are deferred,
  never skipped, and a spot you reviewed yourself does not count. A candidate still unchecked
  after 30 minutes now appears in Needs review on its own.
- Each automatic-check cycle now reads Frigate's camera stats once and finds due checks for all
  cameras in one query, instead of once per camera.

- Garden checks and motion scans in a burst are now much faster. SpeciesNet and the Cedar motion
  detector can stay loaded between requests instead of starting a new process and loading the model
  each time. On an Intel NPU a check took about 13 seconds, of which inference was 1 to 2. Bird
  inference still comes first: an accelerator model leaves its device, and its process has exited,
  before Garden lets other work start, unless another automatic check is already due and no bird
  work is waiting. A model on CPU is released after 60 seconds without Garden work. Any model is
  released as soon as bird work is waiting, after any failed, interrupted or timed-out request, and
  after 500 requests. A different model or device always starts a fresh process, so the CPU
  comparison never shares a process with the accelerator it is checking.

- BirdNET catalogue identity resolution runs off the event loop before a history
  write starts, keeping other requests responsive while a catalogue is checked or
  reloaded. Unavailable, unknown or ambiguous identities still permit audio ingest.

- **Audio callers now use the audio history repository directly.** Nothing changes for
  someone at their feeder. The audio routes, the audio service, the catalogue identity
  backfill and the public-audio checks on events, the daily summary and species detail
  now read and write BirdNET-Go history through `AudioHistoryRepository`, and the
  detection repository's temporary audio delegates are gone. Each call keeps the same
  connection and commit point it had before.

- **BirdNET-Go history now has its own repository.** Nothing changes for someone at their
  feeder. Audio ingest, hiding, history, context, public sharing and identity backfill
  moved out of the 6,200-line detection repository into `AudioHistoryRepository`. Every
  statement and commit is unchanged, and the detection repository still answers the same
  calls while callers move. The payload parsers that audio ingest and audio history both
  need now live in one pure module, so the repository no longer imports the audio service
  to avoid a cycle. A captured-output test pins every audio method's result over the same
  seeded history, before and after the move.

- Event-stream delivery consistently uses bounded, non-blocking queues. Regression
  coverage now exercises failed delivery and slow subscribers through that boundary.

- **Changelog entries no longer conflict between pull requests.** Each change now adds
  one small file under `changelog.d/` instead of editing the top of **Unreleased** in
  `CHANGELOG.md`, where parallel branches kept colliding. CI checks every fragment is a
  well-formed bullet with no heading, broken link or duplicate.
  `backend/scripts/assemble_changelog.py --release <version>` folds them under the new
  version heading at release, in file-name order, and deletes them; entries already
  under **Unreleased** stay where they are and follow the fragments.

- The TFLite, ONNX Runtime and OpenVINO model adapters, and the image preprocessing
  and output checks they share, now live in their own inference package behind one
  adapter contract. Classification results, native crash handling, label checksums
  and status reporting are unchanged.

- How a video frame's Frigate hints are aligned to the clip, and how results describe
  the image that was actually classified, are now pure input-selection rules with a
  typed provenance. Crops, hints and the reported input source are unchanged.

- Choosing which inference provider runs, and what it falls back to, is now a pure
  policy that returns a fixed plan. Provider choice, fallback order and the reasons
  shown when a requested provider cannot run are unchanged.

- Classifier status has a generated operational contract for runtime source,
  effective model, inference health, worker pools and crop detection. Existing
  response fields and runtime-specific omissions are preserved.

- **The event list and visit captures now share one bird presenter.** Nothing changes for
  someone at their feeder. How a stored detection becomes what the owner or a guest sees
  (names in their language, nearby heard species, approximate locations, hidden cameras,
  and the owner-only diagnostics a guest never receives) moved from the events router
  into `services/detection_presenter.py`. A test compares the event list, visits, visit
  captures, the daily summary and species detail, for the owner and for a guest with
  and without shared audio, in English and German, with responses captured before the
  move.

- **Species detail's recent sightings now come from the shared bird presenter.** Nothing
  changes for someone at their feeder. The species router's copy of the name
  localisation and heard-species block is gone, so the daily summary and species detail
  can no longer drift apart. Responses still match those captured before the presenter
  existed, for the owner and guests, in English and German.

- **The daily summary's latest detection now comes from the shared bird presenter.**
  Nothing changes for someone at their feeder. Its name localisation, unknown-bird
  folding and heard-species naming are now the presenter's single implementation
  instead of a copy in the stats router, checked against the responses captured before
  the presenter existed.

- **Bird and Garden Discord and Pushover alerts now go through shared senders.** They read as
  before. Bird Discord embeds keep their bold detection line, teal colour and snapshot; Garden
  embeds keep their own footer. Both now treat names and cameras as plain text, so an underscore
  or bracket in a camera name can no longer turn into Discord formatting, never ping anyone, and
  wait for Discord to confirm the message. A Pushover alert counts as sent only when Pushover
  accepts it, and Garden alerts now carry the sighting time as the Pushover message time. A
  failure records only its type and status; verbose connection logs now hide a configured
  Discord webhook on any host, not only discord.com.

- **Bird and Garden email alerts now go through one shared email sender.** Emails read as before:
  bird alerts keep their detection template and Garden alerts their own short layout, with the
  photo inline when there is one. The sender chooses the OAuth mailbox or SMTP the same way for
  both, and a failure records only its type, never the SMTP exchange. All four alert channels,
  Discord, Telegram, Pushover and email, now share one sender each between birds and Garden,
  while each keeps its own rules for when to send.

- Frigate's tracked path is now parsed in one place for classifier hints,
  high-quality snapshot frame selection and stored event hints. Malformed path
  entries are still skipped, and the chosen frames and crops are unchanged.

- High-quality snapshot candidates are now saved from a commit plan decided before
  the first write. Owner photo choices, the displayed photo, legacy dismissals and
  the cleanup of unreferenced photo files are unchanged.

- **Translations are now authored one file per area, so features stop colliding in one huge file.**
  Nothing changes on screen. Each language's strings moved from a single file of about 4,200 lines
  into one file per top-level domain under `apps/ui/src/lib/i18n/locales/<language>/`, for example
  `en/settings.json`, `en/events.json` and `en/garden.json`. Every key name and every string is
  unchanged in all nine languages, and each language still loads as one lazily fetched file.
  English is always loaded alongside the chosen language, and a new test proves that a key missing
  from any translation shows the English text rather than the raw key. A new check rejects a domain
  file that repeats a key, which a clean-looking merge could otherwise hide.

- **Backend tests now fail when they leave a connection open or a clock patched.** Nothing
  changes for someone at their feeder. After every test, the suite fails it if it left an
  aiosqlite connection running or a process-wide clock or sleep patched, and names what
  leaked. That found a test whose fake clock outlived it and made unrelated Garden checks
  fail or hang when run after it, and three tests that left a five-connection pool open. All
  are fixed. Seventeen copies of the same pool fixture became one shared `history_pool`
  fixture. See [the testing guide](docs/development/testing.md#normal-gate).

- Camera event pages share overlapping audio-context reads while preserving
  microphone mapping, hidden-audio filtering and nearest-call ordering.

- **Bird and Garden visit captures now page through one shared loader.** Nothing changes on
  screen. Both visit capture lists read 20 captures at a time and discard a page that
  answers after the visit, window, review or owner access changed. They now share one
  engine instead of two copies, and that engine adds owner access to every list's identity
  itself. One set of tests now covers both: first page, a repeated request, paging on,
  reset, failure versus no captures, closing, late answers and the switch from owner to
  visitor. A browser check confirms that favouriting a capture opened from its visit marks
  that capture's row.

- **Pure backend tests now run on their own, without a database or the app.** Nothing
  changes for someone at their feeder. 126 decision-logic test files moved to
  `backend/tests/pure`, which neither migrates the suite database nor imports the FastAPI
  app; its conftest fails a test that opens a database or imports `app.main`. The backend
  gate runs that lane first in its own process, then every other test, and combines their
  coverage. The suite database is now migrated once, after collection, and only when an
  application test is collected, and the suite's temporary directory is removed at exit.
  Schema checks and four integration modules copy that freshly migrated database instead
  of running Alembic again. See [the testing guide](docs/development/testing.md#normal-gate).

- **Explorer reads and Settings addresses are now tested by what they do.** Nothing changes
  on screen. The Explorer's rule that only the newest read may update the page, and the
  Settings rules that turn older addresses such as `/settings#notifications` and
  `/settings/errors` into the tab's own address, moved into small modules with direct
  tests. Browser checks now prove that a slower earlier read cannot replace newer results,
  that a linked capture outside the first page still opens, and that the Settings tab and
  address stay in step through tab choices, Back and old bookmarks. Tests that only
  checked for exact lines of source code were retired once these replaced them.

- **Settings → Accessibility now loads when you first open it.** Its switches still wait for
  **Apply Settings** with the rest of the form, keep their preview while you try them, and
  stay as you left them if you move to another tab first.

- **Settings → AI now loads when you first open it, with its built-in prompt templates.**
  The provider, model, key, pricing and prompt fields still wait for **Apply Settings** with
  the rest of the form and stay as you left them if you move to another tab. Switching
  provider still moves the model to one that provider offers, and a stored key is still never
  shown. A saved pricing list left empty no longer shows **Unsaved Changes** when Settings
  opens. The Settings page script is about 53 kB (13 kB compressed) smaller.

- **Settings → Appearance now loads when you first open it.** Its choices still wait for
  **Apply Settings** with the rest of the form and stay in place if you move to another tab
  first. If the tab's file does not arrive it says so and offers **Try opening again**,
  instead of the whole Settings page failing. The Settings page script is 15 kB smaller.

- **Settings → Enrichment now loads when you first open it.** It still shows which provider
  fills each part of a species page, and every save still sends those choices back unchanged.

- **Settings opens faster, because Health now loads only when you open it.** The diagnostics
  page behind **Settings → Health** was part of every Settings visit; it is now fetched the
  first time you open that tab, with the usual loading line and **Try opening again** if it
  does not arrive. The Settings page script is about 90 kB (24 kB compressed) smaller.

- **A settings save can no longer undo or leak another change made at the same moment.**
  Activating a model, the startup replacement of a retired model, first-run setup and the
  telemetry identity now save through the same ordered, persist-then-publish path as
  **Apply Settings**, so a save already in progress cannot revert them, and a failed save
  leaves the running settings unchanged. Testing a Discord, Pushover or Telegram channel
  with credentials typed but not applied no longer places them on the running settings,
  where a concurrent save could have written them to `config.json`.

- **Bird and Garden Telegram alerts now go through one shared Telegram sender.** Messages read
  exactly as before: bird alerts are the bold detection sentence after a bird, with a View
  detection button or the snapshot link, and Garden alerts are a bold title over the sighting.
  Both now escape, clip captions and attach photos the same way, turn off link previews with
  Telegram's current option, and count an alert as sent only when Telegram answers that it
  accepted it. A failure still records only its type and status, never the bot token. Garden
  alerts also stop borrowing the bird alerts' connection.

- Fetching the clip for video classification is now its own stage with a typed
  result. Clip choice, the snapshot fallback when no clip is available, and temporary
  file cleanup after a failure or cancellation are unchanged.

- **Kept chickens no longer slip back into bird history.** With chickens declared under
  **Domestic birds you keep**, a visit that first arrived under another bird's name (a hen
  small in a whole frame can read as a Magpie) and was renamed to Red Junglefowl a few minutes
  later from photo crops or video stayed a bird detection, because kept birds were only checked
  on arrival. Such a rename now moves the visit to Garden, exactly as **Move to Garden** does:
  the bird record is hidden, not deleted. A name you set yourself is never moved
  automatically. The Garden animals guide now explains why the setting exists (the bird model
  knows only wild species, so it names a hen as Red Junglefowl), when to use it and when not
  to, and the setting's help text says the same.

- **Range-check distances follow your display units (#911).** With **Display Units** set to
  Imperial or British, **Needs your call**, the Species page's **Not reported within** note and
  its review sheets said "within 50 km". They now say "within 31 mi", like the rest of the UI.
  Metric is unchanged. Thanks to @byrnes-patrick for the report.

- The documentation now uses the labels the app shows, for example **Write Labels Back to
  Frigate**, **Location shown to visitors**, **Explorer layout** and **Delete All Favorites**. It
  also says that `frigate.audio_min_confidence` is set in `config.json` or the settings API,
  because there is no Settings control for it yet.

- **Bird counts no longer add feeder parts and half-seen birds (#734).** With the RF-DETR Nano
  bird finder, a whole-frame scan, manual or automatic, now counts only the boxes the finder is
  confident about (0.60 or higher). A weaker box that overlaps a counted bird, could be part of
  another box, or is simply too faint is listed as not counted instead of being added. The scan
  then says **At least 2 birds confirmed in this frame. 2 more possible birds were not counted.**,
  and **Show the areas that were not counted** opens a preview of each one with its reason. The
  frame from #734, which previously counted four birds, now counts its two birds and lists the
  part-box and seed port. Your corrections and exclusions are kept as before, and uncounted areas
  never become counted-bird rows. With YOLOX-Tiny, which scores most feeder birds below that
  floor, scans count every usable box as before. A reversible migration adds the count status and
  uncounted areas to scan records; earlier scans keep their counts and show their original wording.

- Settings saves and backup imports persist a private candidate before changing live
  settings. Concurrent requests are serialised, and failed saves schedule no reloads
  or notifications.

- Rejected settings updates leave all settings unchanged, including public access
  when an invalid notification instance address is submitted in the same request.

- **Domestic birds you keep are Garden animals.** Chickens were thrown away in Garden:
  SpeciesNet counts a chicken as a bird, and Garden handed every bird to bird detection, so a
  greenhouse camera that Frigate watched only for cats and dogs dismissed them all. Under
  **Settings → Beta features → Domestic birds you keep** you can now declare chickens,
  domestic ducks, domestic geese, turkeys, guineafowl, peafowl, domestic pigeons or doves and
  quail. The list is empty by default, because Mallards, Greylag Geese, Wild Turkeys and Rock
  Doves also live wild. Each maps to exact catalogue scientific names and SpeciesNet 4.0.3
  outputs, never a loose name. A declared bird is a Garden animal on every camera:
  - A Frigate bird event the bird model classifies as a declared bird (its top result, before
    any admission filter such as a range filter, or the admitted one) becomes a confirmed
    Garden capture named after that bird, with the model's label and score, instead of a bird
    detection. It never reaches bird counts, notifications, eBird, BirdWeather or iNaturalist.
  - A Garden check that names a declared bird at the naming threshold confirms and names it,
    on any Garden camera. Any other bird is dismissed with its reason: **Bird, handled by bird
    detection on this camera**, or **Wild bird. Turn on birds for this camera to record it.**
    on a Garden-only camera. When SpeciesNet saw an undeclared domestic bird, the record asks
    whether you keep it.
  - A bird record of a declared bird offers **Move to Garden**, which hides (not deletes) the
    bird record. Moving a Garden capture back to birds is not available yet.
  A new migration stores each domestic record's evidence. `GET /api/garden/domestic-birds` and
  `POST /api/events/{event_id}/move-to-garden` are new.
- Garden motion scans no longer report ordinary unreadable recordings as a crashed native
  worker. Frigate starts a clip at the keyframe before the requested start, and a camera with
  a 6-second keyframe interval returned 16 seconds for a 10-second window, past the 5 seconds
  the scanner allowed, so the worker exited with status 1 and the scan logged
  `GardenNativeWorkerFailed`. The scanner now accepts up to one 10-second recording segment
  of pre-roll, samples inside the requested window after it (it previously sampled mostly the
  pre-roll), and times frames from the requested start. A recording that still cannot be read
  is skipped with its reason and counted per camera in **Collection status**. Garden worker
  failures now log the exit code, the signal name and the worker's own exception type, and
  motion failures add the camera and recording window.

- **Range filter** (#696), off by default, in **Settings → Detection**. With a location and an
  eBird API key it checks each new automatic identification against eBird's list of every species
  recorded in your county, state or country:
  - An out-of-range top answer falls back to the model's best in-range answer that still clears the
    confidence threshold and every other rule; the record's technical details say what the model
    said first. With no such answer the detection is not recorded, and is listed under **Recently
    set aside** and in the activity log as *Not recorded, never seen in your eBird region*, so a
    vagrant can be recorded by hand.
  - The region comes from the counties of nearby eBird hotspots, combining neighbouring counties near
    a border; an approximate location uses a state list, a country alone the country list, and an
    under-birded county its state. eBird species codes map to catalogue identities by scientific
    name, never by common name. Species BirdNET-Go has heard here count as present.
  - It fails open: no list, a list over 30 days old or for another place, an unreachable eBird, a
    missing key or a label with no exact identity filters nothing, and the card says which. The
    list is all-season, so a summer visitor counts as present all year.
  - The card states what the filter is doing in words, the source, region, species count and
    freshness, offers **Refresh list**, and previews which recently recorded species and how many
    of the model's species would be set aside before it is switched on.
  - Backfill and **Reclassify** follow the same rule; an out-of-range video or photo refinement
    never replaces an identification. Existing history is not changed.
  - New owner-only endpoints under `/api/range-filter`, and a migration adding the stored list and
    the filter's decisions. eBird requests are time- and size-bounded, the key travels only in its
    header, and eBird receives the location rounded to about 11 km.
- Confirmed Garden animals keep their full photograph and clip, as bird visits do.
  Until now a Garden capture's photo and video lived only in Frigate: on one
  install no Frigate-event photo older than seven days survived, and 220 of 231
  confirmed motion photos had expired three days after their recording, leaving
  only the 73 saved animal crops.
  - When a capture is confirmed (by you, or named automatically), YA-WAMF copies
    its full photograph into the media folder under `garden/`: Frigate's
    uncropped snapshot, or the stored motion photo. The copy records its SHA-256
    and is served only while it still matches. A Frigate snapshot that differs
    from the photo a recorded check or suggestion used is not kept.
  - With **Keep copies of Frigate's event clips** on, a Frigate-event capture's
    clip is kept too. Motion captures keep no clip: only three frames of their
    recording were checked for people and nobody reviewed the footage.
  - `GET /api/garden/{id}/snapshot` and the clip proxy serve the kept copy first,
    so the record's photo and **Play clip** keep working after Frigate's retention.
    Guest rules are unchanged. Capture responses add `photo_kept` and `clip_kept`.
  - Dismissing or returning a capture to review, a person or false-positive
    revocation (including a person event overlapping the kept clip's time) and
    history retention delete the kept files. Media retention and the storage
    limit apply as they do to birds; the per-species maximum counts birds only.
    Pending and dismissed captures are never kept, and an unreviewed Garden clip
    played from Frigate no longer passes through the bird clip cache.
  - A background backfill keeps confirmed captures whose source still exists,
    one every ten seconds, newest first. A source Frigate reports gone is
    recorded and never retried or replaced.
  - **Settings → Data → Photos and video** includes Garden media in **Space
    used** and says how much of it is Garden's. A new migration adds the
    `garden_kept_media` table.

- **Garden animal alerts** now work like bird alerts:
  - They were almost never sent. An alert qualified only if the capture was at
    most 5 minutes old when delivery started, but automatic naming finishes a
    median of 417 seconds after a Frigate event sighting and 631 seconds after a
    motion photo, so about 60% were silently skipped. Freshness now runs from when
    the name was decided (the automatic check's completion, or your acceptance),
    within 5 minutes, and the sighting may be up to 2 hours old. Turning alerts on,
    a restart or a late backlog still never sends old history.
  - They are set up in **Settings → Notifications**, in a **Garden animals**
    section shown while the Garden beta is on. By default they use your bird
    channels (those switched on and configured); **Choose channels** keeps the
    previous explicit choice. Beta features now shows a one-line summary with a
    link there. New settings `garden_notifications_use_bird_channels` and
    `garden_notifications_include_photo` (environment
    `FRIGATE__GARDEN_NOTIFICATIONS_USE_BIRD_CHANNELS` and
    `FRIGATE__GARDEN_NOTIFICATIONS_INCLUDE_PHOTO`). A saved configuration that
    chose channels keeps them; one that chose none, which could never send, now
    follows the bird channels.
  - Alerts attach the saved animal crop, or the capture photo, as Telegram photos,
    Discord and Pushover attachments and inline email images, and fall back to
    text when no photo can be read. **Include the photo** turns this off.
  - The message states the sighting time, and its link opens that capture's record
    in the Explorer (`garden_capture=<id>`), backed by the new
    `GET /api/garden/captures/{capture_id}`. Visitors can open it only while public
    access shares the capture.
  - Bird filters, notification mode and the bird cooldown still do not apply to
    Garden alerts, which keep one attempt per channel per visit and are never
    retried automatically.

- Anonymous telemetry now says whether an install runs the single image or the
  separate backend and frontend images. Both report the same "full" runtime
  flavor, so the layout was previously recorded as unknown for every install.

- **Add observation** keeps when a photo or video was taken, and stops dead ends
  (OBS-01, OBS-02, OBS-03):
  - An upload was stamped with the moment **Save** was pressed. It now reads EXIF
    `DateTimeOriginal` (then `DateTime`, with their offsets) and the MP4/MOV movie
    header's creation time, prefills **Observed at** with a **From the photo** or
    **From the video** chip, and saves that time when the field is left empty. An
    EXIF time with no offset is read in the container's `TZ`. Malformed, pre-1990
    and future values are ignored. Draft responses add `captured_at` and
    `captured_at_source`; a new migration stores them on the draft.
  - Uploading the same file again offers **Open the saved observation** or
    **Continue that review** instead of only an error.
  - The species field searches the catalogue by common or scientific name instead
    of listing up to 10,000 raw model labels, and warns when a typed name is not
    one the model knows. The default camera name is translated, the upload button
    is 44px tall, and the step names stay readable to screen readers on a phone.
- Two intermittently failing tests are deterministic:
  - Confirming the photo a Garden position stack is named after renamed the stack,
    so the Explorer's background refresh could not find it and reduced the open
    record to one photo (or closed it). The record now follows the renamed stack,
    and the 80-photo browser test waits for that refresh instead of racing it.
  - The audio sources test compared against today's date and failed just after
    midnight UTC; it now uses a fixed time.

- A native crash in the CPU classifier, crop detector or Garden worker keeps its
  real cause when cleanup signals the worker in the same moment. On Python 3.12,
  asyncio's own kill and terminate could collect the dead child first, so the
  crash was recorded as exit status 255 instead of SIGSEGV or SIGABRT and
  escaped native-crash quarantine. Cleanup now checks the child without
  collecting it and signals only a worker that is still running, leaving the
  event loop to read the true exit status.
- The Dashboard and About page hold still while they load, and the Dashboard
  fits a 320px phone at the largest text sizes:
  - At 320px with 200% text the Dashboard scrolled 149px sideways, and 32px at
    the largest **Text size**. It now fits. The day bar steps down to fewer
    columns, one at the narrowest, measured against its own width in rem. Field
    log rows move the score and captures onto the name's line and put **Open**
    under the name. The day's heading steps down a size instead of breaking
    inside a word.
  - The day bar holds every figure from the start. BirdNET being on, and new
    captures being counted (the new `bird_counting_enabled` in
    `GET /api/settings/public`), decide which figures exist, and loading fills
    them in. The field log loads as many placeholder rows as it will show, a
    loading page is a screen tall so the footer stays put, and the header
    keeps the refresh button's place until the page can refresh.
  - Measured with the day's readings delayed, the cold-load layout shift fell
    from 0.17 to 0.001 for the owner on a desktop and from 0.18 to 0.009 for a
    guest; on a 390px phone it fell from 0.56 to 0.
  - The About page shows the feeder portrait's shape while it loads, so the text
    beneath it no longer moves when it arrives (it moved 350px on a desktop),
    and says so in one line if it cannot be read. On a phone the version sits
    under the title. Its layout shift fell from 0.19 to 0.02 on a desktop and
    from 0.41 to 0.01 on a phone.
  - The Dashboard names its window "last 24 hours" everywhere. The link under
    the field log reads "9 earlier visits in the last 24 hours, open in
    Explorer" with an arrow that points onward, since it opens the Explorer.
- Copy, plurals and small polish across the UI:
  - Counts choose their word in every language: "1 visit", not "1 visits",
    and Russian uses the right form for 1, 2 to 4 and 5 or more. About 75
    strings moved to ICU plurals in all nine locales, a locale test now fails
    on a new "{count} noun" string, and counts are formatted in the reader's
    locale.
  - Each **Needs your call** row says why it waits: **Unknown species**,
    **Below the naming threshold** or **New species**. On a phone the reason
    replaces the camera name.
  - The **Heard** card says how many species were heard, then **Heard most**
    and the latest call. The call and cross-confirmed totals stay in the day
    bar only.
  - **Clear notifications** offers **Undo** for ten seconds.
  - The sign-in screen uses the standard card, fields and buttons, and reads
    **Sign in** / **Continue without signing in**.
  - The setup wizard announces each step once, lists its steps by name, and
    shows the current step's name beside "Step 2 of 10". The owner account
    fields offer to save a new password; the MQTT fields no longer get the
    owner login filled in. Password rules are translated.
  - The leaderboard spans run **Day**, **Week**, **Month**, **Total**, with
    Month still the default, and they are a named group.
  - Species details no longer draw an empty ruled band when there is no family
    tree, and the header no longer repeats the reference description.
  - The page-size picker is named by its visible label, and its arrow shows in
    dark mode.
  - Tabs, pagination arrows, About links, and the record's **Audio context**
    and **Edit name** buttons are at least 44px tall. The classifier's model
    id on About wraps instead of being cut.

- Explorer filters are kept in the address and the Garden filters say what
  they show:
  - Reloading, **Back** and **Forward**, and a copied link now keep the
    chosen visitors, Garden review state, time window and custom dates,
    species, camera, **Favourites**, **Audio matches**, **Multiple species**,
    **Hidden**, visits or captures, and the page. Previously a reload or a
    shared link lost everything except a few presets. Each change replaces the
    history entry, so **Back** leaves the Explorer instead of stepping through
    every filter tried. Values a link cannot hold are ignored, and a link
    cannot turn on owner-only filters for a visitor.
  - Under **Garden animals**, **Cameras** lists the Garden cameras, including
    one that watches only Garden animals, without bird counts. **Both** lists
    every camera once, without counts. A visitor is offered the cameras of the
    Garden captures shown. Previously the list showed bird cameras with bird
    counts.
  - The custom range has visible **From** and **To** labels, and its filter
    token names the dates ("1 Oct to 28 Oct") instead of "Custom".
  - The Garden subject is called **Garden animals** everywhere, as in
    Settings, and is counted like birds: "2 Garden visits · 2 captures".
  - A Garden record has **Play clip** when its capture has a Frigate clip, as
    its card and row already did.

- Each camera now has one choice of what it watches for. **Settings →
  Connection → Cameras to watch** (formerly **Active Cameras**) shows **Off**,
  **Birds**, **Garden animals** or **Both** on every Frigate camera, with its
  **Feeder** or **Nest** role while it watches for birds and **Collect motion
  review photos** while it watches for Garden animals. With the Garden animals
  beta off, a camera is **Off** or **Birds**, as before. Beta features no
  longer has its own, differently styled camera list; it says which cameras
  watch for Garden animals and links to the list.
  - Existing configurations need no migration. The choices save to the same
    `cameras`, `garden_cameras`, `garden_motion_cameras` and `camera_roles`
    settings.
  - An empty bird list still means every Frigate camera, and the card now says
    so. Turning one camera off while it is empty lists the other cameras
    first, so they keep watching for birds. **Watch every camera for birds**
    returns to the empty list.
  - The last bird camera cannot be turned off for birds, because an empty list
    would quietly mean every camera; the row says why.
  - Leaving Garden also stops a camera's motion photos, and leaving birds drops
    its Nest role. Saving settings now drops any motion camera that is not a
    Garden camera, which never collected anything.
  - A saved camera that Frigate no longer lists stays visible, marked **Not
    found in Frigate**, until you turn it off.
- Beta features follows its own setup steps: cameras and labels, then Garden
  models, automatic naming and notifications. The animal proposal and naming
  thresholds are shown as percentages (50% to 95% and 70% to 99%) and still
  save the same 0 to 1 values. The last setup step now points to the Explorer
  instead of the retired Garden animals page.

- Settings is safer and easier to use with a keyboard or screen reader:
  - Choosing a shorter **History Duration** now says, under the picker, how
    many detections the next cleanup will permanently delete, and **Apply
    Settings** asks first (**Save and delete _N_ detections**). Cancelling saves
    nothing. Previously the change was saved without a warning or a count.
  - The Data stat tiles show the saved policy only. **Pending GC** is now **Due
    for deletion**. The count now includes hidden detections, which the cleanup
    deletes too.
  - `GET /api/maintenance/stats` takes an optional, read-only `retention_days`
    to count what another window would delete, and reports the per-species
    floor and whether automatic cleanup runs.
  - The Active Cameras buttons name their camera ("Watch Front feeder for
    birds", "Preview Front feeder") instead of a bare "Select" or "Preview".
  - Disabled controls say why: **Purge Old Records**, camera **Preview**
    without a Frigate URL, and each notification **Send test** button.
  - The notification test buttons use the standard button, which passes
    contrast, and the option tiles show keyboard focus.
  - **Danger Zone** has one row per action, narrowest first, with each
    consequence beside its own button. The reset warning no longer sits above
    **Delete All Favorites**.
  - The HTTPS warning is translated, works in dark mode and says what to do.
  - **Show camera names** is described the right way round.
  - High contrast now lifts the quiet grey text it was meant to.
  - Test dialogs announce one status line instead of rereading the checklist,
    return focus once, and have 44px footer buttons.
- Audio history filters apply on Enter, and say "Filters changed. Apply to
  update the list." until applied. Paging no longer picks up unapplied edits.
  A spectrogram that fails to load shows the waveform placeholder instead of a
  broken image.

- The app frame is more honest and works better with a keyboard and a screen
  reader:
  - About no longer says the classifier is "not loaded" on an install that is
    classifying. In the default worker mode the classifier step reads
    **loaded** from inference health and the model, **loads on first
    detection** before the first worker starts, **check** when inference is
    degraded, and **unknown** when nothing can be read.
  - The closed phone menu no longer holds about a dozen invisible tab stops
    ahead of the page. While open it keeps focus inside, starts on the page you
    are on, and closes with Escape, returning focus to the menu button, which
    now reports whether it is open.
  - Every page has one main heading, named as its menu item: the Explorer page
    is titled **Explorer** and the species page **Leaderboard**. On the
    Dashboard the day bar is the heading. Public visitors see the page title
    too. The browser tab names the page, for example "Explorer · YA-WAMF".
  - An unknown address shows "This page does not exist" with a button to open
    the Dashboard, instead of an empty page.
  - Public visitors are no longer told notifications are disabled. The Alerts
    tile only appears for the owner, who can see that setting.
  - Error messages stay until you close them, and are announced straight away.
    Other messages pause while you point at or focus them.
  - The notification bell's name includes the unread count, its badge meets
    contrast guidelines, it is marked as the current page on Notifications, and
    unread notifications say "unread" to a screen reader.
  - Sign-in failures are announced and linked to the username and password
    fields, and the cursor returns to the password. The sign-in page has a
    proper main heading, translated text, and a readable footer.

- The Explorer is honest about loading and failure:
  - A failed load no longer says "No events yet" and "0 visits". It says the
    visits could not be loaded and your history is unchanged, with a **Try
    again** button, and the count reads **Count unavailable**. Results already
    on screen stay, dimmed, beneath the message.
  - The first load shows placeholder cards or rows in the shape of the real
    ones, and no count until one is measured. A refresh dims the results it is
    replacing and marks them busy for screen readers, and the count is
    announced when it changes.
  - Changing page returns to the top of the results, with focus on the count.
  - Cards no longer overflow a 320px phone at the largest text size.
  - Multi-select no longer blurs the chosen cards. Each card shows a ring and a
    filled check when chosen and an empty circle when not, and cards and list
    rows tell a screen reader they are pressed, for example "Select Dunnock,
    21:40". The bar reads "No captures selected", "1 capture selected" or "2
    captures selected" in every language.
  - An empty Garden view now points to **Review**, **Dismissed** instead of the
    retired Garden page.
- Public visitors no longer read "Identified by you" or "Species confirmed by
  you" on records they did not confirm. They read **Identified by the owner**
  and **Owner confirmed** on bird records, Garden cards, rows and records.

- Pages load with less data:
  - The Dashboard no longer downloads the classifier's 10,000-name label list
    (about 214 kB) on every refresh. Only the owner's species pickers read it,
    and only when the species search fails.
  - Opening the Dashboard or Explorer reads each summary and visit list once,
    instead of twice. The first history read no longer counts as an edit.
  - The day bar and the Heard card share one audio summary.
  - Record dialogs, the video player, the setup wizard and the AI text renderer
    load the first time they open, so first visits download less script.
    Dashboard script drops from about 200 kB to 47 kB compressed, and Explorer
    script from 212 kB to 74 kB. A dialog that takes a moment says it is
    opening. If its code does not arrive, it says so and offers a retry.
  - API JSON is compressed. Live updates, video and images are not.
  - The sidebar's CPU graph samples every 10 seconds for public visitors at the
    default rate limit, not every 2.5 seconds. It pauses in hidden tabs. When a
    sample fails, it keeps the last reading, labelled as such.

- Colours mean the same thing on every screen and in every colour theme:
  - A score is one colour wherever it appears: amber under 60%, the theme's
    brand colour under 85%, and green from 85%. Cards, the list, the record,
    the field log, Garden entries and Audio history previously disagreed, so a
    55% match could be green in one view and red in another.
  - Anything that needs you (flagged rows, the review queue, warnings) is amber
    in every theme. In the classic theme it was green, the same colour as
    "confirmed".
  - Success and warning notifications are no longer the same colour in the
    Blue tit theme, and their icons are drawn instead of text symbols.
  - The Errors panel shows running work in the brand colour rather than amber,
    healthy states in green, and statuses as translated words in sentence case
    instead of raw backend values in capitals.
  - Chosen options and buttons filled with the brand colour use a darker shade,
    so their white text meets WCAG AA contrast in both themes.
  - Audio history chart labels are darker on a light background.

- The Explorer filter rail is easier to scan:
  - **Visitors** (Birds, Both, Garden) and **Show** (Visits, Captures) are
    compact switches that explain only the chosen option.
  - **When** comes first after them and is always open. **Today** is now
    labelled properly instead of reading "today".
  - The species list shows each common name over its scientific name, starts
    with the eight most recorded species and grows in place with **Show all**.
    The second scrollbar inside the rail is gone.
  - Chosen options carry a bar as well as colour.
  - **Cameras** and **Only** name what is chosen inside them while folded.
  - **Clear all** sits beside the rail's title.
  - The rail is a little wider, so names fit on one line.

- Public visitors now see confirmed Garden animals beside the birds, with the
  same permissions as bird detections. The public history window, photograph,
  video and camera-name switches, and the guest rate limit, apply as they do to
  birds. Visitors open a read-only record. Captures waiting for review,
  dismissed captures, automatic check details and every review control stay
  owner-only.

- The header camera viewer now includes Garden-only cameras when Garden animals
  is on. It previously listed only bird cameras, so a camera watched just for
  Garden animals could not be selected.

- Explorer rows are more consistent between birds and Garden animals. A visit
  with several species shows a stack of its photos instead of a grey frame, and
  names each species in your language (for example Dunnock and Brown Rat)
  instead of its scientific label. Garden rows fill their thumbnail with the
  animal crop, show the scientific name under a settled animal as bird rows do,
  give their capture toggle a time span, and offer the same play control for
  captures that came from a Frigate event.

- Garden records now follow the bird record. The family tree and species summary
  sit above the decisions, which share one row (**Confirm {name}**, **Pick a
  different species**, **Discard identification** and so on). The bird record's
  crossed-out eye now dismisses the whole Garden entry (visit, stack or single
  capture), and one capture is dismissed beside its photo, instead of a stack of
  full-width dismiss buttons with explanations.

- Garden animals now show their family tree. 176 SpeciesNet species that
  the catalogue already held without higher ranks (including the red fox,
  European hedgehog and domestic cat) are linked to their genus, family, order
  and class at startup; existing parents are never changed. SpeciesNet names in
  the tree are cased like other names, and a genus shows its scientific name
  rather than "vulpes species". An animal's tree makes no worldwide or
  seen-at-this-feeder claims, since those counts are birds'.

- Confirmed Garden captures can be renamed with **Pick a different species**, including
  captures whose original photograph has expired. Choose a species from the local
  Garden catalogue; the owner correction is shown without a model confidence and
  visits regroup by its identity. The original prediction, crop and execution
  evidence stay in Details. Corrections survive restarts, can be removed explicitly,
  and do not replay notifications or change bird history.

- Garden capture records now use the bird record's read-only terminal-style
  details panel, with capture identity, source, saved model/device and retained
  evidence. Model and accelerator selectors have been removed from records;
  manual checks follow the Detection device preference. Species summaries are
  converted from provider HTML into readable text, including older cached text.

- Confirmed Garden visits with up to 128 captures can be dismissed together.
  Only the loaded, unchanged reviews are affected; later captures and concurrent
  corrections are kept. Explorer offers **Return captures to review**, which
  restores available photos without automatically confirming their animal or name.

- Garden reference photographs and species summaries now use the animal's
  scientific identity. A Domestic Dog no longer gets the Cessna Bird Dog's
  aircraft photograph and article from a bird-only common-name search. Old
  name-only references are bypassed; unmatched references stay unavailable.

- Garden visits in the field log and Explorer have expandable capture details,
  matching bird visits. Each photo shows its own name, state, score and time to
  the second, loads in bounded pages, and opens the exact selected photo in the
  record. Saved reviews, live updates and changes of owner access invalidate
  cached lists.

- Garden records now read like bird records. A named animal shows a cased name
  in your language, its scientific name, a reference photograph, what the name
  was read from, its family tree and a short species summary. The record states
  its state once, and the model run and manual model choices move behind a closed
  **Details** section. Photos in a visit show their time to the second.

- With Garden on, the Dashboard's field log shows animal visits between bird
  visits, in time order. Each is marked **Garden**, says in words when it needs
  review, and opens its Garden record on the Dashboard. Bird counts on the
  Dashboard are unchanged, and a failed Garden read is stated rather than shown
  as an empty garden.

- A confident identification made from the whole camera view is now accepted
  like any other, instead of always waiting in **Needs your call**. Low-confidence
  whole-view names still wait for review, the record still says the name came
  from the whole view, and the species can be renamed at any time. Whole-view
  names still never train personalization.

- Garden records open the animal crop first and show selectable crop thumbnails
  for grouped captures. The whole photograph remains available on hover, focus
  or selection. Manual SpeciesNet device settings are clearly separated from
  each capture's saved execution evidence.

- The offline Garden recording replay can compare three and nine samples per
  window, with per-policy timings and frame counts. Live collection still samples
  three frames; denser sampling has not been qualified for production. A documented
  public replay recovered a proposal only at a lower diagnostic threshold, so it
  does not justify changing live collection settings.

- Garden collection and automatic checks resume during idle periods after bird
  classification successfully recovers on CPU. The failed accelerator profile
  stays quarantined. Active bird work, recovery, shutdown and unconfirmed native
  cleanup continue to pause Garden work.

- Garden history updates in an open Explorer as soon as a Frigate event or motion
  scan saves a new capture, including while automatic identification is waiting.
  Later Frigate revocations also refresh the view and remove an open revoked
  record. Duplicate deliveries do not trigger repeated refreshes; updates remain
  private and contain no capture details.

- Saved Garden crops load in signed-in browsers using the existing private media
  session cookie. Crop storage statistics and review actions still require API
  authentication; guest sessions cannot view Garden crops.

- Confirmed Garden visitors keep an actual saved animal crop after the temporary
  full photo expires. Crops remain private, follow history retention and a bounded
  preview budget, and are removed on privacy revocation or dismissal. Visits prefer
  a capture with a saved crop; the record clearly distinguishes a saved crop from
  an available full photo. Collection status shows the saved-crop count.

- Bird finders now have a saved device preference independent of species identification.
  Choose a validated NPU even when GPU benchmarks faster; an unavailable saved device
  falls back to CPU. Garden cards and list previews zoom to saved animal boxes while
  the record retains the full photograph and box for inspection.

- OpenVINO crop workers accept output ports without dimensions, allowing Intel
  detector sessions to start instead of failing over to CPU during the metadata
  handshake. Isolated Intel crop workers also decline vendor telemetry inside
  their own process so its forked helper cannot inherit a locked input pipe and
  survive detector shutdown. Host consent and YA-WAMF telemetry settings are preserved.

- Crop detectors load and run in owned child processes, including high-quality
  snapshots and video crop searches. A native detector crash can no longer abort
  the API through native model or exception cleanup. Failed children are reaped
  before isolated CPU fallback; exact crop model/device incidents remain blocked
  across restarts. This contains runtime failures; it does not repair GPU hangs.

- GPU utilisation resumes after a DRM total-cycle clock rolls backwards, instead
  of staying unmeasured until the old timestamp catches up. The discontinuous
  interval stays unknown; cumulative busy counters keep their regression protection.
  Support diagnostics retain the standard Xe engine names.

- Garden can send separate, opt-in text notifications for recent named animals.
  Choose channels independently of bird alerts and inspect saved delivery attempts
  in Beta features. No photographs or media links are sent.

- Garden history pages complete visits and position stacks on the server. Long stays
  no longer split at capture-page boundaries; records load photos in bounded pages
  while preserving each original review. Counts distinguish entries from captures.

- The Explorer updates Garden captures and open records when automatic checks finish,
  including new names, dismissals and person-evidence removal, without a page refresh.

- Garden captures awaiting automatic identification no longer claim that the animal
  is confirmed before an identification or manual review has completed.
- Support bundles include the last two bounded DRM counter diagnostics, distinguishing unreadable counters, missing or frozen cycle totals, and GPU client turnover without exporting raw process files.
- Dashboard visits show a worded checkmark when an owner explicitly confirmed
  the species in a visible capture, even when a different favourite is shown.
  High model confidence and matching calls keep their separate meaning.

- Bird finder settings distinguish the host recommendation from the last completed
  run and its CPU fallback, and keep the scoped device check available to repeat.
  Garden settings and automatic results show completed device/time evidence;
  CPU-only wording now explicitly refers to the motion detector.
- With automatic Garden naming enabled, confident animals are confirmed and named
  at the configured species threshold. Successful low-confidence checks move to
  restorable Dismissed instead of asking for presence verification. Older pending
  automatic results without owner overrides are reconsidered once. Failed checks
  retain their retry delay, and missing country or catalogue identity is explained.


- **Garden review moved into the Explorer; the Garden animals page is retired.** A
  **Visitors** filter at the top of the Explorer's filter rail chooses birds, Garden
  visitors or both, and under Garden visitors a **Review** filter chooses Needs review,
  Confirmed animals or Dismissed. Motion proposals around one position open as a single
  card. Its record steps through the photos one at a time, keeps confirmation per photo,
  and offers **Dismiss remaining … photos** with Undo. **Return to review**, **Check
  photo** and a model and device choice for suggestions are in the Garden record.
  Collection status moved to **Settings → Beta features → Garden models**. Old `/garden`
  links open the Explorer's Garden review, and say so when Garden is switched off. The
  timeline endpoint gains `status`. The Explorer's Cards/List switch now wraps instead
  of running off a 320px screen at the largest text size.
- Garden captures are grouped into visits in the Explorer, as birds are: one camera, one
  animal, captures less than a minute apart. Unconfirmed motion proposals keep their
  position stacks. Garden cards, list rows and the Garden record now follow the bird
  card, row and record layouts, and a row's name lines up with bird names.

- **Garden animals in the Explorer** (beta, owner only). Confirmed animals and captures
  waiting for review now appear between the bird visits they fell between, in cards and
  in the list, each marked **Garden** in words. A capture that needs you is flagged in
  amber with its reason. The **Visitors** filter chooses birds, Garden visitors or both. Opening a
  capture shows a Garden record with its photograph and detector box, the automatic
  check, and the presence and species decisions, with no bird-only actions. Garden
  captures stay stored apart, so no bird total, export or notification counts them. New
  owner-only read endpoint: `GET /api/garden/timeline`.

- The bird finder no longer drops to the CPU for good after a host kernel, driver or
  image update. After startup, YA-WAMF re-checks the chosen finder once on the graphics
  or NPU devices it passed before, using this host's newest saved bird snapshots, and
  workers move back to the fastest matching device on their next crop. A finder that
  never passed an accelerator here is not checked automatically. Each finder card now
  names the devices it could use on this host and the state of that re-check, and the
  chosen finder offers a device check scoped to it, which leaves the identification
  model untouched.

- Automatic Garden checks can use the Detection device preference after a host-bound CPU comparison, with safe CPU fallback and persistent blocking of failed provider profiles.


- Guest-privacy regression fixtures now use UTC calendar dates consistently, with
  checks across host timezones so local midnight cannot invert their test evidence.

- Queued video analysis keeps the capture photograph visible and states that it is
  waiting. Preparing work no longer shows an invented “0 of 15 frames” scan or a
  device inferred from another worker. Live frame progress still appears when received.

- Crop detectors can now be targeted individually through the device compatibility
  API without requiring or selecting an identification model. Loaded crop sessions
  adopt changed host-validated device recommendations on their next use, including
  returning to CPU when evidence is no longer current. A runtime CPU fallback is
  preserved while the recommendation is unchanged, avoiding per-frame accelerator
  retries. RF-DETR remains opt-in and YOLOX-Tiny remains the default.

- **Settings → Beta features → Garden animals** now holds the complete Garden setup.
  A new **Garden models** section shows the status of Garden's three own models (the
  required SpeciesNet 4.0.3a automatic check model, the optional 4.0.3b species
  suggestion model, and the MegaDetector Cedar motion detector, required once a camera
  collects motion photos) with size, **Downloaded**, **Not downloaded**, **Unavailable**
  or **Status unknown**. Each download is an explicit action with its own progress and
  error, uses the existing checksum-verified install endpoints, and saves no settings,
  changes no bird model and starts no checks. The view also lists setup steps, CPU and
  memory limits, the country needed for naming, and where captures go (**Needs review**,
  **Confirmed animals**, **Dismissed**, person removal). While Garden is off it lists what
  Garden needs and offers no downloads. The Garden page keeps daily review and points
  missing models to Settings instead of downloading them itself. No backend, setting or
  default changes.

- **Settings → Detection** is reorganised around the choices it asks for. The status line
  stays on top, followed by **Models**, **Accepting an identification**, **Hardware**,
  **Frigate and video** and **Blocked Labels**. **Models** explains the two models in plain
  words: the **Bird finder** locates birds in the frame, the **Identification model** names
  the species. The bird finder moves out of the **Cropped thumbnails** disclosure; each
  option shows its download size, estimated RAM and the device it runs on, which is a
  graphics or NPU device only after a passing device check on this host, otherwise the CPU.
  Identification model cards also show whether a model covers birds only or wider wildlife.
  The bird finder choice is now saved by **Apply Settings** like the rest of the page,
  instead of instantly on click, and an unrelated save keeps the saved finder. **Execution
  Mode** and **Worker processes** move under a **Memory and isolation** disclosure that opens
  on its own when either is customised. No defaults, saved values or inference behaviour
  change; YOLOX-Tiny stays the default finder and RF-DETR Nano stays optional.

- Health distinguishes unavailable accelerator measurements from measured idle usage,
  and owner diagnostic exports include the bounded CPU/GPU history and worker
  attribution. A missing GPU counter is not treated as proof of CPU fallback (#778).

- Garden animals can now be named automatically, as birds above the naming threshold
  are. When the automatic check finds an animal and SpeciesNet's species score from the
  same detector-crop pass reaches the owner's **Naming threshold** (default 0.80, under
  **Settings → Beta features**), the capture is confirmed and named, marked **Named
  automatically**. Below the threshold it moves to **Dismissed**, and without a
  country it stays pending with the reason shown. Country filtering and person rules match owner suggestions. Discarding the
  name or dismissing the capture is final for that capture. Existing captures are not
  renamed (#641).

- Every Garden animals setting now lives under **Settings → Beta features**, with the
  switch that turns it on: cameras to watch, motion review collection, Frigate animal
  labels and the animal proposal threshold. Connection keeps each camera's bird role
  and points to the new location. The Garden page shows the saved threshold and links
  to it. Saved values are unchanged.

- The Explorer list now shows a running video reclassification in the row itself.
  The frame ribbon is drawn faintly behind the species and score, and the score
  column reads frames done, such as 4/12, until the result lands. The row keeps
  its height and its time column.

- Telegram and notification-job errors retain safe error types/status codes
  without logging raw credential-bearing exceptions. Diagnostic history and
  exports redact configured credentials and credential URLs, bound payloads,
  and keep private copies of retained context (#769).

- Upgrading the species catalogue at startup no longer silences the application's
  existing loggers or replaces its log handlers, so the now-redacted HTTP transport
  logs are no longer switched off (#769).

- Video reclassification now shows its progress as a frame ribbon instead of the
  sliding film strip, which could drift away from the frame being read. Each sampled
  frame keeps its place as a bar whose height is the model's confidence, with a marker
  on the frame being read, the clearest frame so far and a legend. The same ribbon
  appears in Explorer cards, the detection view and the full-screen analysis overlay.

- Map popups now display external place names, dates and species titles as text,
  preventing those values from injecting HTML into the application (#769).

- Precise eBird CSV exports now require owner access. Guest privacy settings can
  no longer be bypassed through an export; owner offline exports still work
  without an eBird API key or enabled integration (#769).

- Native crash quarantine now survives video-frame and auxiliary-weight changes,
  including incidents saved by earlier releases. Owner checks retain exact-profile
  approval and show safe, actionable failure causes without exposing raw errors (#722).

- Garden checks new detector candidates with SpeciesNet automatically, using the
  exact detector crop. Confident bird-only, blank or vehicle results go to
  **Dismissed** with an explanation and **Return to review**; animals, uncertainty
  and unavailable checks stay in **Needs review**. The tracked-crop model downloads
  automatically, checks yield to birds and camera pressure, and owner reviews
  always override automation. Existing captures keep their reviews. Species
  confirmation remains manual; Garden stays an off-by-default beta (#641).

- The optional RF-DETR Nano bird finder now includes CUDA in normal per-host
  compatibility validation. CUDA remains a candidate until it passes that
  installation's CPU comparison; missing, failed or stale evidence keeps the
  CPU route. The default bird finder and counting rules are unchanged (#734).

- Storage-size measurements now use short progress requests while one shared
  background scan runs, so slow folders no longer require a long-lived browser
  connection. Retries reuse the pending scan, and missing results stay unknown
  instead of becoming zero (#755).

- Owners can explicitly check a quarantined native model/provider with three
  representative photos and a short clip on Linux. The bounded disposable-worker
  check preserves crash evidence, yields to live work and grants only exact,
  process-local isolated-worker approval. Cancel waits for child cleanup; restart
  requires another explicit check (#722).

- Leaderboard queries now use the existing taxonomy indexes instead of scanning
  the taxonomy cache for every capture. This reduces database connection holds
  on large histories without changing species identity or visit counts (#762).

- Retrying the storage-size measurement immediately replaces the previous error
  with “Measuring…”. An earlier figure stays visible, failed refreshes offer
  Retry, and overlapping measurements are prevented (#755).

- Automatic accelerator revalidation now checks OpenVINO CPU as well when the
  image packages it and the model permits it. A passing CPU route remains
  selectable and eligible for recovery instead of disappearing after a partial
  startup check, including when the accelerator fails. Every automatic provider
  probe checks its own native crash quarantine; failed or blocked routes stay
  excluded, while current Intel CPU qualification is reused. Existing partial results still
  require an owner-triggered compatibility check; upgrading does not retry them
  or clear native crash quarantine (#712).

- Cancelled image requests now leave the admission queue before they can consume
  a later worker slot. Work already admitted retains its slot until completion
  or the existing lease cleanup, including cancellation during handoff. Queue
  limits, live priority and backfill retry budgets are unchanged.

- Video diagnostics no longer mistake routine photo updates, cached-clip reuse,
  successful CPU recovery or recovered snapshot fallbacks for failed inference.
  Real failures remain discoverable when progress fills recent activity; older
  circuit causes cannot override newer failures, and video CPU-recovery events
  now identify their worker pool so failures and recovery remain visible.
- Linux accelerator qualification now includes the driver bound to the GPU or
  NPU, so switching GPU drivers cannot reuse old Intel GPU evidence when module
  version files are absent. Existing CPU/CUDA provider evidence and older native
  crash blocks are preserved. Automatic startup validation skips quarantined
  profiles before native probing; this does not add a quarantine reset (#722).

- Settings' "Space used" figure no longer reads 0 MB when the measurement
  could not load: the request now allows the time a large library on slow
  storage legitimately takes to measure, and a failed load says so with a
  retry instead of showing zero. Visit films now count toward the figure.

- After an accelerator fault, queued live detections now take the next turn on
  the shared isolated CPU recovery worker ahead of waiting background/video
  work. Active inference is allowed to finish; cancellation, shutdown, existing
  workload deadlines and crash quarantine remain enforced (#712, #490).

- Hardening from review of the changes above: a retiring GPU worker's record
  can no longer be overtaken by the watchdog or release any request into CPU
  recovery before the old worker is reaped (recovery now waits on a shared
  cleanup barrier within its time budget); a later native abort no longer
  overwrites the retired worker's recorded cause, even when incidents are
  recorded concurrently; rolled-back GPU counters keep their high-water mark
  instead of recounting recovered work; a confirmed (not just uncorrected)
  non-bird stays out of the eBird export; and ICO/CUR uploads are refused,
  since that format decodes its embedded image before any size limit could
  apply.

- The eBird export now leaves out historical rows that catalogue evidence
  positively identifies as non-birds (for example squirrels a wildlife-capable
  model recorded before the non-bird admission guard existed). Evidence comes
  from the producing model output and the current identity's scientific name;
  rows with no such evidence export exactly as before, owner corrections are
  judged by the corrected identity rather than the old model output, and no
  history is deleted or relabelled (#728).

- GPU telemetry now reads on hosts using Intel's `xe` driver, whose
  cycle-based counters the collector used to discard, so the sidebar GPU line
  no longer goes missing after switching drivers. Counters are differenced
  per DRM client before aggregation, so a worker starting or stopping no
  longer swings the reported percentage, and the sidebar sample now supplies
  the app's own process pids so app-scoped GPU use can be measured there at
  all. Unknown samples stay unknown rather than reading as 0% or 100% (#724).

- An isolated Intel GPU worker that hits a device-level OpenCL failure
  (`CL_OUT_OF_RESOURCES`, `CL_INVALID_EVENT`, and the other resource codes) now
  reports the original error and retires itself instead of compiling a
  replacement model and tearing the failed one down in the same process,
  which could abort natively and lose the cause. The launch profile is
  quarantined from that retirement record, the old worker is reaped before
  anything replaces it, and the request continues on the validated CPU
  recovery path. Runtime error summaries keep the OpenCL code even when it
  sits deep inside a long nested exception (#721).

- Classifier test uploads are now refused with `413` before any model work when
  the file is over 25 MB or the image is over 80 megapixels, matching the bounds
  manual observations already used. Decoding shared image bytes enforces the
  same pixel bound, so an oversized or decompression-bomb image cannot be
  expanded in memory by the test, classify, probe or wildlife endpoints.

- The owner-only configuration dump (`GET /api/debug/config`) now also hides the
  session signing secret, the password hash, the OAuth token secret and
  long-lived access tokens. Redaction also fails closed for any future setting
  whose name looks secret-bearing, so a newly added secret cannot slip through
  the dump unredacted.

- On a narrow phone with enlarged text, the Settings save bar now puts
  **Apply Settings** on its own full-width row, and notifications put their words
  under the icon and close button, so neither runs off the screen. Advanced
  section titles in Settings wrap too. Checked at 320 and 393 pixels wide with
  text at 200% in Chromium and WebKit (#744).

- Recording-frame identification has a configurable 1 to 120 second initial delay
  (default 12), and uses newer tracked snapshot metadata received while waiting.
  Notification timing follows the delay; saved identifications and owner choices
  are unchanged. This implements the delay alternative requested in #743.

- Garden animals is now a beta feature, off unless the owner turns it on in the new
  **Settings → Beta features** tab (`SYSTEM__BETA_GARDEN_ANIMALS`). While it is off,
  Garden collects nothing new, the motion scanner idles, the sidebar item and camera
  options are hidden, and the Garden API answers that it is switched off. Saved
  captures are kept, and later person events still remove stored photos they cover.

- Garden motion collection no longer stores photos of fixtures that never move. A
  proposal is dropped when its box changes no more than 1.4 times its surroundings
  across the three sampled frames. Replaying the recordings behind owner-reviewed
  photos, this kept all 28 confirmed visitors and rejected 97 of 104 dismissed
  photos of a feeder, a lawn patch and a patio object. An animal that stays still
  for the whole ten-second window can be missed (#641).

- **Models → Cropped thumbnails → Bird finder** offers a second accurate bird detector,
  RF-DETR Nano. It reads the full frame plus four overlapping tiles, so it finds far more
  birds that are small in a wide frame. On two owner-checked sets of feeder frames it found
  42 of 52 and 58 of 64 birds, against 12 of 52 and 16 of 64 for YOLOX-Tiny at its counting
  floor. It is a 103 MB download and costs about five detector passes per frame. YOLOX-Tiny
  stays the default, and a chosen finder that is not downloaded yet falls back to it rather
  than to the fast detector. Validated on CPU and Intel CPU, GPU and NPU; on CUDA it stays on
  the CPU unless it passes that host's device check (#734).

- Crop-detector diagnostics now report individual annotated birds matched or
  missed. Extra detections and exact scene localization are scored only against
  explicitly exhaustive annotations; partial or unknown annotations cannot count
  as verified empty scenes (#738).

- Bird scans keep existing findings and explain when overlapping detector regions
  cannot distinguish separate birds from parts of one bird, rather than publishing
  a guessed count. Clear detections in another analyzed frame remain usable (#736).

- Saved species choices stay cleared from the dashboard when an older history
  request finishes late or the visit leaves the recent page. A later reanalysis
  can still reopen the visit for review (#732).

- Saved species choices also clear historical new-species entries from the
  dashboard queue when the visit falls outside its 24-hour window. Unreviewed
  historical newcomers remain available for review (#732).

- Garden photo checks no longer fail on valid catalogue entries without an
  English common name.

- Garden's **Check photo** can offer a cautious bird or mammal suggestion for
  the displayed pending motion crop. It uses the installed crop model, keeps
  uncertainty visible and leaves every confirmation or dismissal to you (#726).

- Known non-bird outputs from wildlife models no longer enter automatic feeder
  bird history, including backfill and later photo/video reanalysis. This guard
  works with Garden animals disabled, preserves existing history and owner
  choices, and avoids substituting a lower-ranked bird result (#727).

- Garden developer comparisons now assess paired detector evidence against the
  actual saved box, preserving whole-window person vetoes and distinguishing
  unknown or ambiguous annotations from measured errors. The offline diagnostic
  does not change the running detector or review history.

- Useful bird portraits no longer fall back to a whole scene when a second crop
  is available. A qualified portrait of the exact displayed scene can also
  improve an automatic photo's framing; owner choices and uncertain crops stay protected.

- Crop benchmarking now checks that reviewed boxes belong to the exact image
  bytes before running inference. The legacy eight-image diagnostic boxes are
  corrected; freshly generated field panels still require visual review.

- Isolated recovery after an accelerator crash now prefers Intel CPU when this
  host has validated that exact ONNX model. Other installations retain standard
  CPU recovery. Crash quarantine, artifact checks and workload deadlines remain
  enforced (#712). Thanks to @aav7fl for the diagnostic bundles.

- Garden stacks now show a direct **Dismiss remaining … photos** button. Scan with
  Next and confirm individual animal photos, then dismiss the remaining stack in
  one action. Confirmation advances to the next photo, saved feedback stays
  visible, and Undo preserves confirmations and newly arriving captures.

- Saved species choices now clear whole-frame guesses from the dashboard review
  queue immediately. An older new-species response cannot reoffer the same
  already-reviewed detection while the page stays open.

- Garden confirms saved photo reviews visibly and explains why similar photos
  remain in a position group after confirming or dismissing the displayed photo.

- Garden review keeps repeated proposals together when the detector varies a
  box's width or height around the same position. The page footer now distinguishes
  original photos from review cards, with individual photo decisions preserved.

- Developer replay can now exercise the current Cedar motion worker across a
  complete bounded recording, verifying original pixels and timing before
  comparing thresholds. It writes private diagnostics without changing history;
  live sampling remains three frames per window.

- Repeated Garden motion proposals around the same position share a review card,
  with every original photo available and an explicit group dismissal with limited
  Undo. Confirmation stays per photo; concurrent confirmed reviews stay protected.
  The separate animal proposal threshold is now adjustable without changing bird
  detection or person privacy checks. Fine-tuned values such as 0.63 remain valid in
  the threshold control, with increment arrows that preserve their precision. Existing
  photo limits and history are preserved.

- Garden review skips Frigate events without an advertised snapshot and hides known
  unavailable photos from Needs review without deleting review metadata. Confirmed
  history remains visible; stale confirmation and Restore requests require a photo (#698).
  Thanks to @byrnes-patrick for the report and screenshots.

- Garden motion collection drains bounded recording windows in order, resumes long
  recordings and restarts from its saved cursor. While completed footage remains queued,
  scan starts can be five seconds apart to catch up, returning to ten seconds when
  caught up or paused. Both intervals include processing time.
  Long scans retain a short rest, failures back off for thirty seconds and work stays
  bounded to the last thirty minutes. Bird priority, camera-pressure guards, privacy
  checks and photo limits remain in place. The panel shows the latest camera queue check
  and retains the selected interval while housekeeping and scanning are in progress.

- **Fixed:** Mobile and page headers reflow at narrow widths with enlarged text, keeping menu, theme and page actions reachable (#703).

- Garden motion photos show MegaDetector Cedar's saved candidate box before
  animal presence is confirmed. The outline follows the displayed photo, including
  letterboxing, and remains separate from species identification and owner review.

- New garden motion candidates can reclaim the oldest dismissed photos when the
  128-photo budget is full. Pending and confirmed photos stay protected. Dismissed
  captures remain restorable while their photo is stored; reclaimed photos show
  why Restore is unavailable. Failed or duplicate saves keep existing photos.

- Garden motion scans accept bounded Frigate keyframe padding without sampling
  beyond the requested duration. Person checks cover that padding, and source
  metadata distinguishes requested recording windows from decoded frame offsets.

- Unrelated Frigate false-positive events cannot erase independent garden motion
  reviews. Person updates still revoke overlapping motion evidence; false-positive
  cleanup remains scoped to its own Frigate event capture.

- Garden cameras can opt in to bounded CPU scans of retained motion recordings using
  the separate Cedar detector. Private proposals retain exact frame and model evidence,
  need owner review, yield to bird work and camera pressure, and never change bird
  history or the active bird model. Motion photos have a 64 MiB budget and expire after
  three days; unconfirmed motion captures are then removed. Recognised people reject
  the recording and late Frigate person updates revoke overlapping evidence.

- Garden species suggestions now send the JSON request expected by the backend, fixing
  a validation error when selecting Suggest species. Camera settings describe the available
  manual suggestions.

- Unavailable garden species data no longer prevents bird startup from becoming ready.
  Garden suggestions stay unavailable until their catalogue is restored. Container smoke checks
  explicitly verify the garden catalogue under both normal and non-root users.

- The image build's startup check keeps the species catalogue in its temporary data directory,
  so garden initialization is checked without requiring a writable host `/data` directory.

- Garden animals adds independent camera opt-in and a private review history for completed
  Frigate animal events. Confirm animal presence, dismiss false detections and restore reviews
  without affecting bird history or exports. Confirmed captures can request a SpeciesNet suggestion
  using country-filtered species data from the catalogue, with explicit identification review and
  disposable inference that yields to bird work. Event photographs follow Frigate retention;
  optional motion review photos have separate bounded retention.

- An isolated Garden animals developer replay evaluates retained footage with SpeciesNet and a
  separate detector. It produces private review candidates, excludes birds and recognized people,
  and never writes to bird history or enables automatic garden ingest.

- Owner detection details and review queues show which image or crop supplied an identification.
  Original input evidence survives later corrections; whole-view results stay in review and do not
  train personalization, and counted birds use a uniquely matched input frame and crop. Older
  records remain explicitly unknown.

- The isolated hardware gate prepares its own checksum-verified species catalogue, so catalogue-only
  models such as DINOv2 can be tested without labels.txt or access to the running application’s database.

## [2.22.0] - 2026-10-11

- Documentation is shorter and aligned with the current setup, model, Explorer, retention and
  support workflows. Updated screenshots use reproducible, sanitised fixtures. Release preparation
  now includes acknowledgements for issue reporters and follow-up testers, with contributor credits
  recorded alongside the draft notes.
- The setup wizard offers feeder coordinates for location-aware classifiers, saves them before
  hardware validation, and handles missing coordinates and valid zero coordinates explicitly.
  Incomplete installs, invalid coordinate pairs and running checks cannot be continued with.
  The provider shown is the one saved on Continue; a passing manual choice is kept and a failed
  choice is replaced with an explanation. Results show the measured best provider and median,
  without claiming accuracy. Leaving a check stops page polling without cancelling the job or
  letting late replies alter another step. **Skip step** and **Skip setup** now name their
  different effects. First-run, re-run, optional history import, retry and credential-preservation
  paths have browser regression coverage. Confirmed wizard saves also update untouched fields
  in an open Settings form, preserving other unsaved edits and preventing a later save from
  undoing setup.
- Model Evaluation no longer shows 0% accuracy for a compatibility check, which never measures
  accuracy. Such runs are labelled **Compatibility check only** and show each model's best
  validated provider, its median inference time and the providers that passed, instead of
  accuracy, mean and p95 columns. Only the files the run wrote (`summary.json`,
  `device_matrix.json`) are offered for download. A genuinely measured 0% is still shown, and
  picking a run while another is loading no longer shows the earlier run.
- After a compatibility check, **Settings → Detection** reads the live classifier status again,
  so it shows the provider the workers actually moved to (for example Intel NPU) instead of the
  CPU it showed before the check. Unsaved edits on the page are kept. The Models card now shows
  the same status, model activation and saving settings refresh it too, and a provider that no
  worker has loaded yet is shown as planned rather than active.
  The visible Detection tab also refreshes status periodically and on returning to the browser,
  so a check finishing elsewhere or a delayed worker start cannot leave the old provider shown.
  The **Inference Provider** field also follows the provider saved on the server, such as the
  one model activation picks, unless you have already chosen a different provider on the page.
  Before, it kept showing the old choice (for example CPU), and saving an unrelated edit such as
  a threshold wrote that old provider back over the new one.

- Model Manager adds eight experimental classifiers: location-aware DINOv2, RoPE Wildlife
  336, RoPE EU 336, Arabian Peninsula RoPE DeiT3, NaFlex EU and Israel Birds, Parallel ViT EU,
  and BioCLIP 2.5 with a fixed 9,025-species head. Defaults are preserved; accelerators remain
  subject to the exact installation's CPU comparison. NaFlex preserves native aspect ratio;
  DINOv2 receives configured location at runtime and workers reload when location changes.
- All registered classifier outputs are held in the species catalogue. Complete published
  mappings remove the runtime label-file requirement, while custom/legacy file fallback stays
  available. New artifacts install without `labels.txt`; checksum and output-width mismatches
  fail closed. BioCLIP's split external weights are verified per part and after assembly.
- FlexiViT's description correctly identifies its Israel-checklist coverage rather than claiming
  a global species list. Its existing weights and predictions are unchanged.
- Catalogue-backed classifiers report their label count correctly from subprocess workers and
  no longer receive a false missing-label-file warning in model evaluation.
- Location-aware models explain their saved-location input in Model Manager and link to Location
  settings without discarding unsaved settings edits. Install repair guidance also covers species
  names held in the catalogue.
- The October validation report records the published Intel image's DINOv2 provider, upload,
  concurrency and history-preservation checks. Model diagnostic guidance explains temporary
  selection changes and distinguishes saved-location runs from missing-location benchmarks.

- Classifier centre-crop metadata can request torchvision-style truncation for models that
  require it. Existing model defaults, resize policies and crop detector behaviour are preserved.

- **Settings → Appearance → Text size** makes every page smaller or larger, in seven steps from
  Smallest (75%) to Largest (150%). **Standard**, the default, is 87.5% of the browser's size, a
  step smaller than before; Large gives the old size back. The choice is kept on each device on its
  own, so a wall display can read larger than a phone, and it multiplies the automatic growth on
  large displays rather than replacing it. Touch targets stay at least 44px at every size.
- The Needs a check sheet failed to rename, confirm or hide a visit with more than one capture
  ("Input should be less than or equal to 50"). It now reads a visit's captures page by page.
- **Needs a check** on the leaderboard opens a check sheet instead of the species page. Each
  flagged species shows its visits as the crops the camera actually took, all selected, with the
  likeliest answer first: a bird this feeder already knows that the same crops were also read as,
  or the feeder's most common bird. One tap renames every capture of the selected visits; any other
  species, picked from the feeder's regulars or a search, takes a second tap. A species the
  catalogue places outside the birds, such as a squirrel, is offered as "It really is…" when the
  camera is sure and "Not a bird" (hides the visits) when it is not. Answers go species after
  species and end on a summary. A rename also teaches personalised identification, so the sheet
  offers no undo.

- **Find more birds** and **Scan again** now show progress. A waiting scan says how many scans are
  ahead of it; a running scan shows its four real steps (find, name, count, save), names the step
  in words ("Naming each bird found: 2 of 5") and counts the seconds. The button reads
  **Scanning…** while it works.
- A heard call opens in a proper player: its spectrogram across the full width with a playhead,
  click or arrow keys to move through the call, one play button and the call's details beside it,
  instead of the browser's own audio control.
- The **Family tree** on a detection is a stepped ladder: each rank sits one step in from the rank
  above, so the path from class to species reads at a glance.

- Text is easier to read. The smallest print is now 11px instead of 10px, and text and spacing
  grow on larger screens: from a 1280px window the whole app scales up smoothly to a quarter larger
  by 2304px. Your browser's own text size still applies. The Explorer list now fills a large display like every other page.

- The **Explorer** can show what was heard as well as seen. Turn on **Heard calls** above the list
  (off until you do; each device remembers its choice) and BirdNET-Go calls appear between the
  visits: one band per gap with its span, a spectrogram, a chip per species with its count, and
  **Show calls** for each species' strongest call with its clip. Calls that confirm a visit are
  counted on that visit instead, and the **Audio History** link steps aside while calls are shown
  in the list. A capture with several species now reads **Multiple species**
  with a chip per species. The filter rail has its own panel, one heading style and **Cameras**
  as its section title.
- **Settings, Cameras** no longer scrolls its camera list inside the card, which hid the first
  camera under the card header and cut off the nest window below the list.
- Missing snapshots no longer open the video inference circuit and pause the rest of a
  maintenance queue. Unavailable-media jobs still fail visibly; worker failures retain circuit
  protection (#481).

- Opening Settings no longer repeats old detection and weather backfill completion or failure
  messages. New completions still announce once; saved results remain available.

- Notifications links owners to Health and diagnostics export. Support bundles now capture fresh
  server evidence even without local errors, and delayed video retries remain visible while waiting (#481).

- Video jobs waiting for a recording clip keep their bounded retry count. Periodic recovery
  could reclaim the same waiting visit repeatedly, leaving a persistent backlog even at a quiet
  feeder. Retries now use the normal queue and its concurrency limits (#481).

- The **Health** settings page is tidier. The system graph fills the width of its card instead of
  sitting small in the middle, its scale sits beside the plot rather than over the newest samples,
  and the overall verdict (**System Status**) now opens the **System** card with the subsystem
  detail at its foot. **What happened** is its own card, and **Current Issues** and **Recent
  Backend Diagnostics** use the same headings as every other panel.
- Model evaluation files download with the signed-in owner session. The download links previously
  opened without that session and incorrectly reported that owner access was required (#660).
- A calmer, more modern look across the whole app. Panels are flat with a fine rule instead of
  shadows, glass blur and colour washes, headings and figures use the display face, buttons speak
  in sentence case, and a selected page or tab is shown by a tinted key and a lit icon. The
  dashboard opens with the last 24 hours as its heading and every figure for that window in one
  band; each figure says its scope (for example **nothing to review**). From 1920px wide the
  dashboard uses three columns: the field log, what needs you and what is happening now, then the
  activity, notable sightings and top visitors. Amber now only ever means something needs you: the
  eBird search radius, notification choices and the **Advanced** sections no longer use it.
- The dashboard shows full species names in narrow desktop columns. Names wrap, and the camera
  sits beneath them instead of taking a column that squeezed or cut off the name (#666).
- Text follows your display scaling and your browser's text size everywhere. Small print was set
  in fixed pixels in many places, so a larger text size left it unchanged.
- Charts keep sensible proportions at any size. The weekday-by-hour heatmap keeps square cells
  that fill their column instead of stretching each hour into a bar, the trend and audio charts
  grow a little with the window instead of flattening into a strip, their bars widen to fit, and
  the species donuts scale with them. Audio charts follow the colour theme instead of always being
  teal.
- Settings and About use the full width like every other page; they kept the old narrow centred
  column. About still holds its paragraphs to a comfortable line length. The unsaved-changes bar in
  Settings starts beside the sidebar instead of running under it.
- Healthy states are green in every colour theme: **All good**, **Verified**, an available
  accelerator and an active provider showed in the blue tit theme's amber, which means something
  needs you.
- The sidebar runs to the bottom of the page in every case, and its CPU and accelerator readout no
  longer crowds the **System status** label.
- The app uses the whole width of a wide screen instead of a narrow centred column. On a very wide
  screen the dashboard puts the field log beside the rest of the desk, and the footer is one slim
  band: name and version, a bird fact, then the links.
- The Leaderboard's **Detections over time** chart keeps its set height. Its box grew with the chart,
  so the chart stretched to half the page width in height: about 600 pixels on a 2560 screen
  instead of 380.
- An uploaded video now gets the same photo choices, **Birds found in this capture** and **Score
  again** as any visit (#481). The server could already read the uploaded video for them, but the
  record hid all three for every upload. A frame you choose becomes the upload's photo, and going
  back to the original restores its species photo instead of failing on a Frigate snapshot it never
  had. An uploaded photo has no frames, so it still has none of these.
- An uploaded bird keeps its common name. When the name lookup returned none, the upload was saved
  without it; the list filled it in, but the next live update brought back the stored name, so the
  record dropped to the scientific name a while after saving. The common name now comes from the
  taxon, as the list's does, and the shown name follows the common-name setting like any visit's.
- **Find more birds** sits in one quiet row under the photograph, saying what is known about the
  frame before offering the action, with a viewfinder icon in place of a glyph that read as a
  chain link on a phone. The field log's capture count on a phone is a quiet chip with its arrow
  after the count, rather than a bordered button louder than the bird's name.
- CPU, CUDA and TFLite classifiers now use complete catalogue labels for the actual
  model weights, including runtime fallbacks. A missing or altered label file no
  longer overrides those labels; unknown or incompletely mapped models retain
  the existing file fallback.

- Video analysis keeps a visit tied to the bird in Frigate's photograph (#481). At a busy
  feeder Frigate's track can move to a neighbouring bird after the photographed one leaves;
  crops after that jump no longer count as the visit's bird, and the visit's area no longer
  stretches to cover it. When the tracked bird's own crops cannot agree on a species, a
  different bird that is easier to see elsewhere in the frame is no longer named instead:
  the visit keeps its existing identification.
- A favourite capture now leads its visit (#481). With captures grouped into visits, a favourite
  could sit unseen inside a stack whose card showed another capture, even under the Favorites
  filter. The visit card now shows the favourite (the best-scoring one when there are several),
  and the capture lists in the Explorer and the field log mark each favourite as **Favorited**.
- **Model evaluation** compares models fairly. A prediction is scored by species, so a European
  model's "Common starling" now counts as the European Starling it is. Accuracy is shown on the test
  birds each model can name, with how many that is under **Can name**: a European model is no
  longer marked down for American birds it has no output for, and no longer warned about as a
  likely broken install. Rescoring an earlier run this way moved the European FocalNet model from
  52.8% to about 83%, level with EVA-02 Large on the European birds it was built for. Providers are now validated before accuracy is measured, so a
  model is scored on the accelerator it will use rather than on its CPU fallback. Full-size test
  photos are stored at 1024 px, so latency measures the model instead of a 3840 px upload, and
  each model's health comes from its own runtime instead of always reading "unknown".
- Health diagnostics now show video queue counts and waiting ages by source, active phases,
  and scheduler-observed pressure and progress counters. These help distinguish live-work
  priority, worker capacity and circuit waits without changing scheduling or worker counts.

- Audio History uses less memory while summarising large BirdNET histories and gives other
  requests time to run between batches. Filtering captures with multiple species also avoids
  repeatedly rebuilding the same unknown-bird label rules; changing those rules still takes
  effect immediately.
- Video analysis on native Windows can finish and update the photograph when the platform
  cannot safely open the optional scene cache files. It decodes the selected frame again,
  preserving the same checks on the photograph and avoiding unsafe file access.
- Additional-bird scanning is now optional and **off by default**, including on upgrade.
  Normal identification and target-photo selection continue. Enable **Automatically find
  additional birds** in **Settings → Data → Snapshot quality** to scan retained scenes
  automatically, or use **Find more birds** on one photo. Manual scans keep the chosen photo
  and primary identification, preserve bird corrections and exclusions, and report queued,
  running, failed and completed results separately from photos that have never been scanned.
  A retained whole frame is required; an empty retry keeps earlier counted-bird records.

- In the default **Subprocess (Isolated)** mode, detections are tied to the model that produced
  them again. The main process never loads the model, and it only recorded the model's checksum
  when it did, so no detection got its model and output recorded and the species catalogue's
  check that the model and the label agree on a bird never ran. The test install had none of its
  663 detections tied to a model. Each result now carries the checksum of the model that produced
  it, so a model switch while an event is being saved cannot credit one model's answer to another,
  and the main process also records the workers' model at start-up and on every switch.
- Video jobs count time already spent in the queue toward Frigate's clip-finalization wait.
  A busy queue no longer adds a fresh 30-second pause to each old visit. Fresh clips still get
  their waiting period, and unavailable clips keep the existing retries and snapshot fallback.
- Opening a visit's captures avoids repeating the history-grouping query. Visit lists count
  birds only in the matching captures, reducing work on installations with large histories.
- Bursts of detections share current weather readings for up to 30 seconds. Home Assistant
  weather sensors are read together, keeping slow sensors from adding their timeouts one after
  another. Missing fields remain unknown; entirely unavailable readings are retried after five seconds.
- Asking AI Naturalist about an event clip no longer blocks live updates while its frames are decoded.
- In **Subprocess (Isolated)** mode, identifying a bird no longer freezes the rest of the app for
  a moment. Each picture is packed losslessly for the classifier worker, and for a full camera
  frame (identifying from the recording frame, and every backfilled event) that took 0.3 to
  1.4 seconds on the test install, during which live updates, MQTT and the web pages waited. It
  now happens beside them.
- Intel GPU (iGPU) acceleration works with every model again. The image's Intel GPU driver, from
  Intel's Ubuntu LTS channel, crashed intermittently when compiling a model for the iGPU on the
  image's Debian base, so most models could not be verified on Intel GPU and stayed on the CPU or
  NPU. The image now installs Intel's compute runtime 26.35 with graphics compiler 2.41.5, pinned
  and checksummed; on a Core Ultra 200 every model compiled and gave the CPU's answers.
- The bundled **MobileNet V2 Birds** model sees the photo again. Its pixels were converted twice,
  which turned every image almost white, so it named nearly everything American White Pelican and
  scored 0.3% in a model evaluation. On twenty feeder photos of species it knows it now gets 9
  right, from none before.
- A large model on an Intel NPU no longer fails every identification after it is first chosen.
  Compiling ConvNeXt Large for the NPU takes about 16 seconds the first time, longer than the
  request that started the classifier worker was allowed to wait. When that request gave up, the
  half-loaded worker was stopped with it, so the compile was never cached and every later request
  started it again and gave up too: a model evaluation scored ConvNeXt 0% because all 299 images
  timed out. The worker now finishes loading on its own and serves the next request; after that
  the cached compile takes under a second.
- **Birds found in this capture** points out the bird a visit's name is about. When several birds
  are counted, the one Frigate tracked is labelled **Being named** on the scene and in the list,
  even when the name is too uncertain to lend it. If no single bird matches, it says the name cannot
  be tied to one of them. This mostly helps in **Needs your call**, where every name is uncertain
  (#481).
- New photo options and **Score again** work for old favourites and uploaded videos. The player
  plays a favourite's archived clip and an uploaded video after Frigate and the media cache have let
  them go, but generating photos and video analysis only looked in Frigate and the cache, so for
  those visits they silently did nothing (#481). Both now use the same kept video, and an upload no
  longer waits on Frigate, which never had it.
- The model picker lists RoPE ViT-B14 at 87%+ on iNat21, the published figure for the 224 px
  version YA-WAMF ships, instead of 89%+.
- The setup wizard's hint after the hardware check now says the Debug tab it points to only appears
  when the debug UI is enabled (`SYSTEM__DEBUG_UI_ENABLED=true`).
- The first-run setup wizard, the Frigate, MQTT, BirdNET-Go, BirdWeather and notification test
  dialogs, and the hardware compatibility check are now translated. 120 of their strings were
  never in any language file, so every language showed them in English; a test now fails if the
  app uses a text that has no English entry. The hint after the hardware check now names where the
  details are, **Settings → Debug → Model evaluation harness**. German now addresses you with
  "Sie" throughout, Portuguese uses Brazilian forms throughout, and no language uses em dashes.
- The strings new in this release read better in every language. Each term is now said one way
  in each language: a "capture" no longer switches between two words on one page in French,
  Japanese, Chinese and Russian, nor a "visit" in Chinese. Russian counts use their proper forms
  ("2 визита", "21 визит"). Japanese and Chinese now say the photo and video limit applies per
  species. French and Portuguese point to the Settings page by its real name. Italian, French and
  Portuguese call the family tree by its usual name, and new Portuguese strings follow the
  Brazilian Portuguese of the rest of the app.
- With **Identify new detections from: Recording frame**, a detection whose recording frame could
  not be used was identified from the whole camera view instead of the bird. Frigate's crop was
  dropped whenever the recording was past retention, still being written, or slow to arrive, so
  small birds scored a few percent and were discarded: a backfill of older events kept almost
  none of them, and busy live moments lost birds too. The detection snapshot keeps its crop
  whenever it is the same full frame Frigate saved; one Frigate cropped itself still gets none.
- BirdWeather no longer receives the same sighting twice. **Missed Detections** uploaded every
  sighting it fetched from Frigate's history, so a reset followed by a backfill sent the whole
  history again, and a visit that later got a better-scoring frame was uploaded a second time.
  Each visit is now uploaded once, the first time it is saved with a species, and a backfill
  uploads nothing.
- The Explorer's **Visits / Captures** switch moves from the toolbar into the filter rail as
  **Show**, with plain names and a line under each: **Visits of one species** ("one bird's stay: its
  captures less than a minute apart") and **Individual captures**. **Clear all** leaves the choice
  as it is, and while selecting it stays on individual captures and says why.
- An opened visit in the Explorer list and the dashboard's field log reads as one visit. A real
  button beside **Open** shows and hides its captures (on a phone, the "N captures" pill does), in
  place of the small arrow under the time. The visit's score is labelled **best capture**. The
  captures sit in an inset list on the day's same thread, each with the same ring; the visit photo
  is said in words on its row. Hovering a node names it, such as "Capture at 08:23:28, part of
  this visit". Every capture keeps its own name, score and notes, set quieter than the visit.
- A tall bird photo, such as a woodpecker on a pole, is shown whole on its card and in the record
  instead of being cut to a band through the middle. Past a quarter of the photo lost, it sits
  over a soft blurred copy of itself; scenes and near-square photos still fill the card. Nothing
  stored changes, so existing photos benefit at once (#481).
- The limits under **Settings → Data → Photos and video** say what they do. "Keep the newest per
  species" read as if it turned clips off; it is now **Keep photos of the newest visits per
  species** and says video is not kept longer. The cap and the budget are now **Most visits per
  species with photos and video** and **Storage limit**, and the size shows as **Space used**.
- The link to the BirdNET-Go listening history moves from the leaderboard to the Explorer, beside
  its other views of past detections. The leaderboard keeps its Seen, Heard and Both rankings.
- **Identify new detections from: Recording frame** now works for live detections. Frigate can
  serve a recording frame only once that part of the recording is written, 11 to 13 seconds after
  the moment on a live install, and YA-WAMF asked about a second after a bird arrived, so every
  live detection quietly fell back to the lower-quality detection snapshot. A live detection now
  waits until its recording frame exists, retrying until 30 seconds after the snapshot before
  falling back, and its updates and end are held and handled once it is identified. New detections
  and their notifications arrive about 12 seconds later with this setting. A recording frame the
  same size as an upscaled detect frame is now used, a camera without recordings stops waiting for
  ten minutes after a miss, and each fallback is logged with its reason.
  A recording read that runs past its five-second bound, as when several birds arrive together, is
  retried within the same 30 seconds instead of falling back at once.
- Photos and visit video are always kept now, and the **Media Cache** and **Snapshots** switches
  are gone (#622). With either off, YA-WAMF kept no photo of its own: a visit went blank once Frigate
  dropped its event, a better photo after a reclassify had nowhere to go, and nothing said why.
  **Settings → Data → Photos and video** now holds only limits: how long history and media are
  kept, a size budget, and the newest or most visits per species. The one remaining choice is
  whether to keep copies of Frigate's own event clips, which Frigate already holds.
  - **If you had either switch off**, the upgrade turns off best-available snapshots once, and with
    the cache off also full-visit clips. They were doing nothing for you before, and left on they
    would start storing several MB (frames) to about 25 MB (clips) a visit. Turn them back on in
    Settings if you want them. Basic photos cost about 0.3 MB a visit.
    Restoring a configuration backup taken before the upgrade gets the same one-time change.
  - `MEDIA_CACHE__ENABLED` and `MEDIA_CACHE__CACHE_SNAPSHOTS` are read only for that one-time
    change. A startup warning says where a retired switch is still set and how to clear it:
    saving settings once removes it from `config.json`, and an environment variable needs
    deleting from the compose file.
  - Best-available snapshots now default to JPEG quality 90 instead of 95: these are full-resolution
    frames, and 95 roughly doubled their size for little visible difference. An existing setting
    is kept.
  - A media folder that cannot be written is now reported in system checks, on the card and in
    `/health`, rather than looking like a choice. Full-visit clips stream without being stored in
    that case instead of failing, and automatic cleanup and the size budget always run.
- The family tree reads properly on a phone. The detection card shows the classification as a
  ladder, one rank per row, so a long family name such as "Chats, Old World Flycatchers" no longer
  breaks the line into ragged rows. The full view opens as the outline on a narrow screen until
  another layout is chosen.
- The species details now show the family tree too. Every name in it, in the ladder and in the full
  tree, opens a card on hover, keyboard focus or tap. A species card shows a reference photograph
  to compare a capture against and how often it was captured here; a group's card shows how many
  species it holds worldwide and how many were seen here.
- A detection now shows where its bird sits in the classification: a line from class to species
  beneath the identification, with how many species its family holds worldwide and how many have
  been seen at this feeder. "Open the family tree" shows the whole tree centred on the bird, with
  its path open, the groups seen here marked, and the rest summed until asked for. The same tree
  can be read as a fan or as an outline list. Branches load as they open. The taxonomy routes now
  report what was seen beneath each taxon, and `GET /api/taxonomy/lineage?scientific_name=` finds a
  species' lineage by name.
- The species catalogue now holds each bird's place in the classification: its genus, family and
  order from the pinned IOC World Bird List 14.2 (44 orders, 254 families with their English names,
  2,392 genera), and the ranks from Animalia down to Aves from Catalogue of Life. Each taxon points
  at its parent, and new `GET /api/taxonomy/{taxon_id}/lineage` and `/children` routes read it.
  Existing installs receive it through the shipped catalogue release; every species keeps its
  identity, and a genus or family name does not resolve detection history.
- Large image buffers are returned to the system when freed instead of fragmenting the allocator,
  so the service no longer creeps upward during photo work. Repeated high-quality scans of a 4K
  clip settled at about 1.55 GB instead of rising from 1.9 to 2.2 GB.
- The media cache size in system checks now includes the `.meta.json` sidecar beside every
  photograph and clip, so the reported size matches the disk. File counts are unchanged.
- A visit's photograph is replaced only when a candidate is clearly better: the classifier's
  confidence, the picture's sharpness, exposure and size, and how sure the detector is of the bird
  are weighed together, so a marginally higher score or a tiny weak crop no longer swaps a clear
  photo. A photo also needs a firmer bird detection than counting does, and the video's winning
  photograph is in place before the high-quality scan compares against it. Photos the owner chose
  or removed are never defended or restored.
- Explain capture badges on hover, keyboard focus and touch, including the orange
  warning that Frigate no longer has an event or its media. Explanations remain
  readable above cards and capture panels, and close when their badge leaves view.
- The leaderboard opens on a contact sheet of this feeder's own visits instead of a drifting reel
  of one photograph per species. The share by species bar now sits on top of it as its navigation:
  hovering a segment opens it out and lights that species' visits, a click pins the highlight, and
  hovering a visit opens a pop-out with the larger photograph, names, confidence, time, camera and
  frame count. The wall matches captures to species whatever the naming mode, and the arrow keys
  move between visits.
- Reuse the exact winning video scene for the visit photograph and matching
  high-quality photo frames. Retain at most two scenes with a 64 MiB pixel-storage
  budget, validate clip/frame provenance, and decode normally when reuse is unavailable.
  Request-owned lossless artifacts are removed on completion or cancellation.
  Video result descriptions now refer to supporting observations across the video;
  jobs show **Updating photograph** until the photo work finishes.
- Cancelling an isolated CPU recovery request reaps its worker without disabling
  later requests for that workload. Genuine inference failures and uncontended
  workload deadlines retain their existing retry protections.

- Manual reclassification repairs an automatically chosen photograph even when video
  and snapshot classification cannot establish a new species. Keep the accepted species
  and an explicitly selected owner photograph unchanged.
- Keep Explorer's species search and list first, with date, other filters and cameras
  collapsed initially. Selecting filters no longer squeezes the species list out of
  a short desktop window; expanded sections remain scrollable.

- Expanded visit captures refresh after a recount or owner edit, even when visit membership
  stays the same.
- Camera filters keep visit identities and expanded capture totals consistent when legacy
  taxonomy records are ambiguous.
- Recovered birds get one bounded contextual classification attempt when the original crop is
  uncertain. Preserve the exact scored crop separately from photo choices and keep counts on
  timeout or disagreement.

- Group repeat captures into expandable visits before pagination in Explorer, Dashboard and Health.
  Retain valid event ends from live ingest and backfill, including imports arriving out of order.
  Visits use a shared canonical species and camera identity, verified event ends where available,
  and a 60-second inactivity gap. Statistics use the same rule. Every original capture remains
  available; visit counts do not claim individual bird identity or sum birds across frames.
- Remove unwanted photo choices with Undo while retaining source images and counting evidence.
  Choose a replacement before removing the current photograph. Removed unchanged images remain
  excluded when snapshots are regenerated.
- Filter Explorer for captures containing at least two identified bird species. Recent sightings
  in species details now link to their exact detection, including captures without video.
- Expanded captures show their own species, scientific name and confidence beside the
  thumbnail and time. Explorer card capture lists float above the grid, so opening a visit
  keeps the following row in place. Close the panel with its Close control, Escape, or a
  click outside it; keyboard and touch use the same capture control.
- Open a visit's captures from its time in the field log. The captures join the log's thread in the
  same columns as the visit: each capture's time to the second, its thumbnail, score, clip and bird
  count, on hollow nodes along a tinted stretch of the line, with the visit's photo filled and
  marked. The row says how many captures it holds beside the name, apart from the busiest capture's
  bird count, so a visit of many captures no longer takes an extra line. A single-capture visit
  keeps its plain row and Open action. The camera is named on rows only when more than one camera
  appears in the log. Health rows and Explorer cards and rows open their captures from a compact
  control of their own. Reopening a visit reuses the captures already read, the list says how many
  of the total are shown, and an empty or failed read is stated in words. Opening one card no longer
  stretches its neighbours. Each Explorer card and its capture footer share one rounded frame,
  with separate record and capture actions and visible keyboard focus. The multiple-species filter
  now matches the filters beneath it, and the
  photo Undo control matches Remove.
- The dashboard no longer claims anything before it has read the day. While loading, the field log
  shows placeholder rows shaped like its real rows, the day bar shows placeholders instead of zeros,
  and the review queue and camera list no longer say nothing is waiting or no camera is reporting.
  Configured cameras keep unknown visit totals until the summary loads, including after a failed
  first read. A failed first read says so and offers to try again. Placeholders stand still under
  reduced motion.

- Recover weakly detected birds with up to four small regional checks per snapshot scan, guided
  by confidently identified birds in nearby frames. Each recovered bird still needs detector
  evidence in the counted frame and keeps its own species score. Combine guided and whole-frame
  detections without letting a box around several birds hide their separate detections.
  **Regenerate snapshots and recount birds** now names both effects and reports the current count.

- Move the photo reel from the About page to the top of the leaderboard, with films, in place of the
  photo spotlight. Each leading species has a card of this feeder's own photograph, in rank order,
  opening the species. The leaders' cards play four silent seconds of the visit, cut from Frigate's
  recording and framed on the bird, so they are sharp where a stored crop is small. Films are made
  in the background one at a time the first time they are asked for, follow the clip sharing rules
  for guests, load only when a card is on screen, and never play under reduced motion or a
  data-saver connection. Frigate keeps recordings for days, so older visits keep their photographs.
  The share bar and Needs a check stay beneath the reel; the large touring photograph and its second
  ranked list are gone, since the reel and the rankings table cover them.
  Motion and data-saver preferences take effect while the page is open. Film work and failure
  records are bounded, and a recording that is still being written can be tried again later.
  Films use the recording moment and crop bound to the saved photograph and are invalidated when
  it changes. New final-snapshot crops retain this evidence; older or unaligned photos stay still.

- Open the About page on a portrait of the feeder: when it started, its visits and species to date,
  its busiest day and its newest arrival, beside its latest visit, which plays its film once one is
  made. A species seen once is never announced as the newest arrival, and guests are told the facts
  cover only the shared window. A change to the shared history clears and refreshes a guest's
  portrait so withdrawn visits do not keep playing.

- Name a counted bird from its accepted visit identification when Frigate's retained tracked box
  uniquely matches it and its own species guess agrees. Keep the original crop score and owner
  corrections, and use the same resolved identity in the capture summary. Search counted birds by
  common or scientific name in both review dialogs; saving requires a complete known species.

- Run the Chromium browser regression suite on pull requests, retaining failed interaction
  screenshots and traces for diagnosis.

- Wrap long identification buttons at enlarged text sizes, including wider fallback fonts,
  so capture details remain within a narrow phone screen.

- Keep slow video progress updates from blocking a recovered CPU worker's completed result
  or the next live classification. Bound outstanding progress work and reap stalled or crashed
  inference workers without consuming the rest of a backfill.

- Reconcile the photograph when video analysis finds no confident species. Reuse a verified
  matching choice, or an uncropped scene with a localized bird when a matching crop is unavailable.
  Keep the accepted identification and owner choices, report the photo outcome, and preserve the
  original snapshot input if classification falls back to it.

- Show the sidebar's system status as three icon tiles, Live, Audio and Alerts, instead of three lines of
  text. A tile that is off has a slash through its icon as well as a muted colour, and each keeps its full
  sentence as a tooltip and for screen readers.

- Let the owner set a profile picture in Settings → Authentication; it replaces the initial in the
  sidebar's account card. The upload is turned upright, cropped to a small square and re-encoded, so no
  metadata from the original file (location included) is kept. New owner-only `GET`, `PUT` and
  `DELETE /api/auth/avatar`; auth status reports `avatar_version` to the owner.

- Tidy the dashboard's right column and make it count visits. The day bar said "Today" over a rolling
  24 hours and counted frames as visits; it now says Last 24 hours and counts visits, from new
  `visit_count`, `hourly_visits`, `camera_visits` and per-species `visit_count` fields on the day
  summary (the leaderboard's 10-minute rule). The column runs from what is happening to what is merely
  interesting: At the feeder now (each camera's last visit and the window's visits, which no longer
  undercount on a busy day, with the weather beneath), Heard (calls, species, cross-confirmed, the
  species heard most and the latest call, with the camera-mismatch note as plain context rather than a
  warning), Activity Pulse (visits per hour, ending at the current hour, with the busiest hour in words)
  and Top Visitors as a compact list. Every section uses one heading style.

- Replace the leaderboard's photo showcase with a share bar: each species' share of the window in
  its chart colour. Species that are probably misidentifications are kept out of its named segments
  and listed beneath it under Needs a check. Pointing at or tabbing to a part of the bar names it:
  the common and scientific name over the species' stock photograph, with its count and share.

- Crop a retried event's snapshot around the bird in that snapshot. When the first classification
  failed and YA-WAMF retried from Frigate's later event update, it cut the saved best frame using
  the bird's latest position, which can be somewhere else once the bird has moved or flown off.
  It now uses the box Frigate recorded for that frame, and the latest position only when Frigate
  sent none.

- Let video analysis correct a species borrowed from Frigate (#481). When YA-WAMF's own score stayed
  below the threshold and it used Frigate's sub-label instead, a confident video result had to beat that
  sub-label's score plus an extra margin, so a short visit by a different bird could never correct it.
  Such a label is now recorded as borrowed, is not used to steer which bird video analysis follows, and
  gives way to a video result that clears the normal threshold. It also no longer carries the
  classifier's output index for a different species. Older visits keep the earlier rule.

- Raise the inference runtime floors to ONNX Runtime 1.30 (CPU, Intel and the ARM64 side of the full
  image) and OpenVINO 2026.4 (Intel and full images). Both resolve on Linux for every image
  flavour; the CUDA images keep ONNX Runtime GPU below 1.27 and stay on CUDA 12.

- Give an uploaded video's photo the bird you confirm, not whatever its first frame shows (#481). Analysis keeps each suggested species' best frame and bird box, the review shows that frame beside every suggestion with a **Bird** and **Whole frame** view, and saving uses the chosen species' frame. Picking a different species on a saved upload moves its photo to that species' frame, or back to the first frame when none localised it. The review no longer calls the uploaded photo "the exact input the classifier scored", **Start over** asks before deleting an upload, an empty **Observed at** says it means the save time, and a failed analysis gives the classifier's reason separately from the plain explanation.

- Regenerate a visit's photo from YA-WAMF's cached clip when Frigate has already expired the event. The clip still played, but **Generate** polled Frigate for about half a minute and then reported the clip missing. **Generate** now uses the cached clip straight away; the automatic photo pass still asks Frigate first, because a clip played during a visit can be cached cut short, and falls back to the cached clip.

- Choose automatic video and HQ photographs only when an object detector localizes a bird inside that photo. Keep exploratory weak crops for classification, retain real detector boxes and confidence separately from species scores, and reuse checked HQ photos without decoding the video again. Apply the same accepted-species confidence gate to HQ and baseline photos to prevent repeated weak-photo replacements. If localization is unavailable, keep the current photo and report why. Distinguish disabled caching, unavailable storage and missing localization, keep the chosen photo selected when a scan abstains, and avoid repeatedly scanning unchanged media for the same presence miss. Temporary detector/classifier failures and pressure-deferred work keep bounded retries; this does not guarantee every small or partly hidden bird is detected.

- Preserve the first classification separately from later automatic results. Video retries use this original evidence or a manual correction as a soft prior, so an automatic overturn cannot become its own starting evidence. Historical visits without original provenance remain unknown, so reanalysis of an older multi-species visit may choose a different supported bird. Explicit species choices remain separate from requested model runs, and multi-crop search also works without a species prior.

- Bound automatically retained earlier photo choices to eight, while keeping the earliest available photo, manual choices and counted scenes. Store content hashes for duplicate checks, keep regenerated candidate files immutable, and prune old files only after a successful save.

- Allow a reported CPU fallback during model startup while still rejecting an unexpected CUDA-to-CPU session change during inference. Attribute CPU-session execution errors to the active CPU provider.

- Keep packaged cuDNN dependencies discoverable during native Windows CUDA inference. Prevent silent whole-session CPU retries from being reported as successful GPU work; recovery remains controlled by the application.

- Keep tracked-region crops and earlier-photo choices attached to their visit during cache recovery and storage eviction, including older sidecars containing the photo key.

- Avoid decoding a video again when the saved photo already positively matches the accepted species. Check owner choices and retained bytes first, and recheck every staged replacement before saving.

- Hold the background page still while **Needs your call** is open, restore its position on close, and keep the full-screen dialog within the viewport. Wrap its title and species names at enlarged text sizes.

- Refresh open detection and review photographs, frame choices, card thumbnails and previews after analysis finishes, including an unchanged species. Retry images that failed before the new photograph was saved without refreshing on every progress update.

- Reach every photo choice with strip edge controls, touch scrolling or Left/Right/Home/End keys. Keep the chosen photo visible and close comparisons before the record, with reliable focus and mobile backdrops.

- Give **Needs your call** the same dialog styling as the record, a calmer species list and review reason, and mobile decision controls that stay within reach.

- Preserve genuine small bird photographs and existing photos when HQ scanning is turned off. Keep legacy photos when Frigate refresh fails, and record unverified Frigate snapshot framing conservatively for later classification.

- Keep primary video evidence within the tracked bird's region and observed path, so an old wrong label cannot select a distant bird. Use exact path timing in video and HQ scans only when the clip's first-frame timestamp is known.

- Retain the previous photograph as a choice before video or HQ replacement, including expired Frigate events, and record the photo-update outcome in diagnostics and completion events.

- Find species by common or scientific name in **Needs your call**, using the same taxonomy search as the full record. Keep search results tied to the current query and visit, and distinguish loading or failed searches from an empty result.

- Send delayed video notifications using the visit's accepted species and current audio confirmation, after the photo work finishes. Rejected video guesses, deleted or hidden visits, and blocked or unknown species cannot bypass the saved result.

- Synchronize the saved photo with the exact positively identified video moment and crop, even when optional high-quality scanning is disabled. Preserve manual choices and storage eviction, keep existing frame choices, and prevent late Frigate snapshots from overwriting refined photos.

- Keep the bird that triggered a Frigate event ahead of another species elsewhere in the video. Prioritize reliable tracked crops and repeated, confident evidence for the existing species; inspect up to three native detector crops when the target has no valid hint, without tiled video scans or detector retries. Weak, single-frame guesses still cannot lock an identification in.

- Keep a guest leaderboard's scroll position steady while live updates clear and recheck shared records. Reserve the existing page height during the read, with an accessible loading state that respects reduced motion.

- Keep review and detection photographs visible when a whole-scene or candidate image is missing. Reserve photo, frame-strip and counted-frame space during loading and failure, retain the chosen moment when its candidate files have expired, and place outlines on the exact unscaled frame within letterboxing.
- Simplify review choices into consistent rows, keep progress visible on phones, and make the skip shortcut work from button focus without intercepting typing or modified keys.

- Bound Wikimedia species reference photos to supported thumbnails, including older cached metadata, so tiny leaderboard portraits do not download and decode full-resolution originals. Keep smaller provider renditions and species details intact without refreshing the catalogue.

- Keep final Frigate still candidates attached to their saved capture during cache cleanup, including older metadata, so live crop and counted-frame images are not mistaken for deleted visits.
- Advertise candidate image and thumbnail URLs only when their files are retained, and keep unchanged file URLs stable across reads. Missing media preserves candidate choices and counted bird corrections.

- Preserve an explicitly selected Intel NPU when saving unrelated settings, so a settings reload does not silently switch it to automatic device selection.

- Offer a higher-resolution recording frame for initial bird identification and backfill, using the best snapshot timestamp and scaled matching coordinates. A clean detection copy establishes native coordinates even when a saved event image is cropped or resized. Missing, slow or mismatched recordings fall back to the detection snapshot; retained photos keep their own crop alignment for reclassification. The faster snapshot source remains the default.

- Keep guest audio evidence lookups within each capture’s time window using the timestamp index, avoiding repeated scans of shared audio history while preserving microphone mapping and visibility rules.

- Read live device telemetry off the API event loop, so a busy device or concurrent sampling cannot stall other page requests.

- Keep repeated filtering and fault attempts visible on Health without duplicate row IDs crashing the page.

- Complete Unraid app metadata with setup, licence and screenshot links. Keep Frigate and MQTT settings editable in the app, and correct template import, bridge-network and existing-install guidance.

- Flush completed SQLite restore points through a writable handle before atomic publication, so native Windows backups retain committed WAL data and preserve previous restore points on failure.
- Package IANA timezone data for Windows development installs and make worker lifecycle regression clocks independent of host timer resolution.
- Handle Windows native worker fault statuses with persistent launch-profile quarantine and readable fault names. Normal termination and out-of-memory statuses do not claim a native compiler or memory fault.
- Read Windows worker input through a bounded binary reader, and launch workers, runtime probes and validation/test children directly while preserving virtual environment dependencies, so requests, timeouts and shutdown own the native process. Cancelled crop validation reaps its child before returning.
- Refresh native-worker model fingerprints after rapid same-size writes and atomic replacements on filesystems with coarse timestamps, while retaining cached hashes for settled unchanged weights.
- Allow native Windows startup and diagnostics when POSIX process counters and user/group IDs are unavailable. Missing measurements remain unavailable rather than guessed.
- Load bundled CUDA libraries before crop-detector sessions, so a fresh GPU validation process can use the NVIDIA provider without relying on the species classifier to load it first.

- Keep capture details readable on narrow phones with enlarged text. The photo stays within the sheet, long names and camera labels wrap, and footer actions and technical details reflow while retaining their touch targets.

- Rework how several birds in one capture are shown. The record lists every counted bird, with an explicit Show all for large sets, and repeated species are told apart by position. Each bird's thumbnail is cut from the frame it was counted on; hovering, focusing or choosing it highlights that bird on the frame. Outlines are drawn only on that exact full-resolution frame, which may differ from the photograph, and are withheld with a stated reason when the frame is missing, resized or ambiguous. Unknown birds keep their low-confidence guess as a guess. The Dashboard field log says when a visit had several birds in one capture, or that every bird was excluded, using a new owner-only `bird_summary` on event rows; a capture without counted birds says nothing rather than zero. Counts follow the server's configured unknown-label policy, refresh during the existing owner checks, and cannot be replaced by an unrelated parent update or a superseded capture read.

- Use UTC calendar days consistently for public history and media windows. Guests no longer lose current visits around local midnight on non-UTC servers; About photographs and leaderboard portraits use the same midnight media boundary. Each response keeps admission, counts and audio evidence on one UTC day when midnight passes during a query. Local capture-time display and owner date filters are unchanged.
- Protect cached files whose generated variant names also belong to another saved visit. Cache limits recheck every possible parent and favourite before deletion and protect active alias writers; ordinary eviction resumes when the conflicting parent is removed.

- Finish an admitted cache-budget deletion and its durable recovery markers before shutdown cancellation returns. Favourite protection is rechecked before files are removed.

- Retry leftover media cleanup every five minutes after a visit is deleted, even with cache budgets or caching disabled. Active owner/background writers and ambiguous legacy filenames are protected; cancellation waits for local file work before releasing cleanup coordination.

- Remember automatic full-visit clip eviction alongside photo eviction. Late fetch outcomes and restarts cannot refill deliberately evicted media; admitted background jobs are protected while they run.

- Match all regenerated bird boxes together before transferring IDs, corrections or exclusions. Reranking overlapping crops no longer moves an owner’s decision to another bird; ambiguous reviewed matches preserve the existing frame.

- Reject late analysis and chat replies when the capture’s species, time or weather changes during generation. The prompt and revision are read together; unrelated favourite changes still allow completion.

- Keep guest audio confirmations and counts tied to the camera’s mapped microphones, batch evidence reads across each page, and exclude tomorrow’s audio from today-only views. Guest leaderboard portraits are checked against current visibility before ranking; saved observation pins follow the selected location precision.

- Apply public-history limits and current visibility to cached AI conversations, species statistics, charts, all audio views and media. Guests cannot retrieve hidden, older or unknown BirdNET media by its upstream ID; failed visibility checks return a retryable error. Live public messages carry only refresh signals, with bounded follow-up fetches through the public API and a refresh when sharing settings change. Hidden audio cannot remain in public visual labels or confirmation counts. Failed public refreshes clear stale rows and retry, and signing out discards owner detail caches. Owner live updates retain their detailed payloads.
- Keep provider response bodies and exception messages out of AI connection-test logs and results. Rejected keys, retry delays and image-support failures still have useful guidance.

- Increase bird-correction, mobile header, sidebar account/theme controls and language-picker hit regions to at least 44 px. Existing icons, labels and colours are retained, with keyboard and narrow-phone checks for non-overlapping controls.

- Start keyboard reading of the activity heatmap at its busiest slot when the grid receives focus. Refresh browser coverage for the current grid, weather panels, precipitation shading, keyboard navigation and mobile touch interactions.

- Keep the saved analysis and chat when regeneration fails. Successful regeneration replaces both together; stale concurrent analysis and chat replies return a translated refresh message rather than overwriting newer owner input.

- Apply notification cooldown before concurrent deliveries start. Failed or wholly cancelled deliveries remain retryable; a completed channel delivery still starts the cooldown if another channel is cancelled.

- Report failed, empty or malformed provider responses as errors across analysis, charts and chat. Failed replies are never saved as answers; rate-limit and temporary-unavailability responses retain retry information. Provider logs omit response bodies and credentials.

- Show manual-upload draft photos and video to signed-in owners through the existing HttpOnly media cookie. Only exact draft preview/media GET and HEAD routes accept it; writes and guests remain protected. Original draft media is private and is not cached by shared proxies.

- Return keyboard focus to the opener when detection details or other shared dialogs close. Nested dialogs keep their own focus, removed openers fall back to the page content, and closing cancels pending initial focus.

- Allow owner-started Gmail, Outlook and iNaturalist connections to finish on private instances without a Bearer header on the provider redirect. Only exact callback routes bypass normal request authentication; each consumes an expiring, single-use, provider-bound owner state. Failed token storage is reported as a failed connection.

- Preserve browser-language date settings and independent clock choices when opening or saving Settings. Appearance now offers the saved browser-language date option.

- Let older uncached full-visit clips progress past cached or failing newer visits. Reconciliation
  remembers completed work and bounded retry delays in the existing durable job table, including
  across restarts.

- Recover missed or failed initial detections from normal Frigate updates, with bounded retries
  and one final recovery attempt after an update retry. Existing visits avoid repeated inference;
  out-of-order updates cannot replace a pending completed event or undo a false-positive withdrawal.

- Keep cached photographs and owner photo choices when Frigate withdraws a false-positive
  event. Automatic withdrawal hides untagged visits without destroying their recovery media;
  owner-tagged visits remain visible.

- Preserve per-bird corrections and exclusions during background regeneration. Matching
  observations keep their IDs, and regeneration reserves its short database write before
  reading owner decisions.

- Preserve favourites accepted during automatic missing-media deletion. The final database
  decision checks favourites atomically before cached photos are removed; a simultaneous
  favourite request for an already deleted visit returns not found cleanly.

- Keep BirdWeather station credentials out of failed-report and verbose HTTP request logs,
  while retaining the error type and HTTP status for diagnosis.

- Refuse guest media access when detection visibility cannot be checked, with a retryable
  response instead of falling back to an upstream snapshot or clip.

- Preserve detection history and its saved media state when a Frigate event check fails.
  Scheduled and manual media scans distinguish confirmed absence from timeouts, server errors
  and unusable responses, and report failed checks separately from missing media.

- Prefer a reliable crop of the visit's species over a near-equivalent whole scene, and allow
  positive identity evidence to replace an older crop showing another bird. Owner photo choices
  are protected from later automatic and live snapshot updates.
- Play archived favourite clips and full visits even after Frigate removes the original event,
  including availability checks, range requests, downloads, and the player's MP4 fallback.
  Card photos use a full snapshot or archived photo even when snapshot disk caching is off.
- Save photo-processing requests before queue admission, recover overflow and retries after a
  restart, and retain backfill counters with an explicit interrupted state. Recover historical
  missing photo output in bounded pages; age cleanup and cache limits do not trigger endless regeneration.
- Add Standard and Intensive bird scanning effort, an optional maximum of cached visits per
  species, and a media cache budget. Favourites and archived media remain protected, and media
  eviction retains detection history. Candidate photos, thumbnails and metadata follow their
  parent visit through cleanup. Prune orphaned derived database references and prevent late
  background work from recreating them after a visit is deleted.

- Scan large high-resolution scenes in overlapping tiles as well as the full frame when finding
  bird crop choices and counting birds. This keeps small, distant birds visible to the detector;
  the count reuses the crop scan instead of repeating the tiled inference. Only a spatially close
  crop can supply a counted bird's suggested species.

- Keep up to eight spatially distinct detector crops from each sampled high-quality snapshot frame
  and the completed Frigate still, so another bird can be scored without creating another visit.
  Show each distinct bird as its own photo choice in the detection and review views, retain all
  scored crops from the completed still, keep the full frame paired with the chosen crop, and
  outline distinct retained crop regions from that frame when peeking at the whole scene. Label
  the chosen crop and require matching species evidence
  before an already-cropped Frigate fallback can replace the photograph.
  Count all distinct detector boxes independently of the eight photo-choice crops, from the frame
  with the most birds, and record individual birds under one capture. Show every counted box on the
  full frame, and let owners correct or exclude birds individually.
  The dashboard shows birds found in analyzed captures separately from visits; this estimate can
  miss birds or include false positives, and repeat captures can count a bird again.

## [2.21.1] - 2026-09-27

- **Backfill counts match saved history.** New means a detection was inserted; Updated means an
  existing detection's automatic classification improved. Settings, job progress and the API show
  the two counts separately. This changes reporting only and does not rewrite detection history.

## [2.21.0] - 2026-09-27

- Make the leaderboard's weekday heatmap readable. Pointing at a slot now shows its day, hour and
  count straight away (the old native tooltip took a second and never appeared on a phone); a tap
  does the same on touch screens, and the arrow keys read it from the keyboard. Bars along the top
  and a total per day show the busiest hour and day at a glance. The grid can show one species'
  week, using a new optional `species` filter on the activity heatmap route, and it now takes the
  wider share of its row beside the composition chart. A duplicated subtitle under the timeline is
  gone.

- Draw leaderboard weather as small charts under the detections timeline, aligned bucket for
  bucket, instead of as extra y-axes on the same chart where two scales invited reading a
  coincidence of heights as a cause. The weather toggles report their state to screen readers and
  no longer use amber, which the interface keeps for work that needs a person.

- Rank the leaderboard by visits rather than frames. The day, week and month views count the
  frames of one species on one camera within ten minutes of each other as one visit, the rule the
  dashboard already uses, so a bird that lingers no longer outranks birds that come and go. Totals,
  trends, the composition chart and the photographs follow; the all-time view, which has no visit
  counts, keeps detections and says so. Photograph tiles of species nobody reported nearby now
  carry a "Check" badge.

- Flag leaderboard species that are probably misidentifications. With eBird set up, a species that
  only the camera backs and that no birder has reported within 50 km in the last 30 days is marked
  "Not reported within 50 km", and a note above the rankings counts them. The check uses the
  approximate location, is cached for six hours, and is absent rather than guessed when eBird is off
  or slow. Heard trends now follow BirdNET-Go's own history, so an install whose microphone has run
  longer than its camera shows them, and one whose microphone is newer does not invent them.

- Make the leaderboard say how sure it is. Each species now states what stands behind it besides
  the classifier: confirmed by you, also heard by BirdNET-Go, heard only, or camera only, and a new
  band counts how many species were heard or confirmed. Trends and "Rising" appear only when the
  history covers the whole previous window; a new install says when records start instead of
  showing every species as a riser. The leaderboard route reports confirmed and call-matched
  detections per species, the history start, and whether the previous window was fully recorded,
  and the Unknown Bird row now counts its previous window.
- Stop the weekday heatmap scrolling sideways on laptop screens: it fits its column at every
  width, brightens with activity in dark mode, outlines the busiest hour, and gives screen readers
  a table instead of 168 inert buttons. The detections timeline gains a legend with species names,
  a species keeps one colour across both charts in a palette checked for colour blindness, counts
  are labelled as detections rather than visits, and "last seen" reads as a relative time.

- Clarify Health Data event totals when older clients send lifetime issue counters. The severity
  explanation now states that only groups and report batches belong to the selected window;
  affected issue rows label their counts as lifetime values.

- Replace the three Audio History ApexCharts with MIT-licensed Chart.js charts, preserving
  daily and hourly tooltips, adding keyboard-operable species filters and share labels, and
  keeping dark mode, reduced motion, and phone layouts.
- Replace the Species trend and breakdown charts with Chart.js and its activity heatmap with a
  keyboard-accessible grid. Keep species comparisons, weather overlays, AI chart capture, and
  responsive layouts. Share labels and keyboard-operable filters make the species breakdown easier
  to read. Drop the ApexCharts dependency and load only the required chart types on demand.

- Move manual-tag provider lookups outside database connection holds and share one lookup across
  a bulk correction. Taxonomy and audio correlation reuse resolved names and the caller's
  connection, avoiding nested pool acquisitions during manual and video updates.

- Defer scheduled unknown-detection analysis while Frigate is unavailable, retry readiness up to
  five times at two-minute intervals, and stop event prechecks after a batch-wide outage rather
  than queueing transient failures for classification.

- Show only completed UTC days in telemetry trends so today's partial heartbeat count cannot look
  like a user-base collapse. Label the rolling reporting window and 90-day retained-install count
  explicitly, and keep privacy-suppressed daily values out of the plotted line.

- Keep classifier recovery status consistent across health and settings, show the running execution
  mode, and retain restart advice after recovery. Model reloads preserve quarantined native models.
- Route wildlife reclassification through isolated workers in subprocess mode, including after
  native inference stalls. Queued fallback requests cannot load another native model after quarantine.
- Preserve video timeout and worker-failure circuit accounting when the fallback snapshot is filtered.
- Apply classifier admission and deadlines to uploaded test images in both execution modes.
- Reload the active classifier through the supported service API after downloading the default model.

### Changed

- **Every species picker opens on this feeder's own species (#503).** "Pick a different
  species" on a visit's record, bulk reclassify in Events and the "Needs your call" queue now
  offer the same list: the species seen here, most visits first, before the model's other
  labels. The queue previously offered only today's sightings, so a first-time oddity rarely
  showed its likely answer. Hidden visits and unknown labels are left out, the queue leaves
  out the species already on the record, and typing still searches everything.

### Fixed

- **Destructive buttons ask in the app, and work in every browser.** "Reset Database & Cache",
  "Clear Personalization Data", deleting favourites, visits, models and evaluation runs, and
  importing a configuration backup used the browser's own confirm popup. Embedded browsers and
  webviews suppress it and answer "no" silently, so the reset button appeared to do nothing.
  They now use one in-app confirmation dialog that names the effect, focuses Cancel first and
  closes on Escape without closing the window behind it.
- **"Clear cached files" and "Purge Old Records" ask first.** Both deleted data on one click;
  clearing the cache once removed 59 GB without a word. The purge confirmation states how many
  detections it will remove.
- **"Purge Old Records" now removes old BirdNET-Go audio too,** matching the scheduled cleanup
  it is documented to run. Old audio used to survive until the next automatic run.
- **Importing a configuration backup no longer signs you out or strands OAuth tokens.** The
  import took the backup's session secret and OAuth key, which could reinstate a secret rotated
  after a leak and left stored Gmail, Outlook and iNaturalist tokens undecryptable. This
  installation now keeps its own. An import also reloads the classifier when it changes the
  model, provider or execution mode, and forgets the telemetry installation when it turns
  telemetry off, as a settings save does.
- **Taxonomy Repair no longer blocks live detections.** It held a database write transaction
  across up to 200 iNaturalist lookups, and a live save gives up after 30 seconds with
  "database is locked". It now commits each detection as it goes.
- **Settings stops polling taxonomy status every 3 seconds** while the Data tab is open. It reads
  the status once, and polls only while a repair runs.
- **The Configuration Backup card and its messages are translated.** Its keys were missing from
  every locale, so it showed English in all nine languages.
- **Failed hides and deletes say so.** They reported "Failed to reclassify", or in Explorer
  nothing at all.

- **A request that queued behind other work no longer disables CPU recovery for its workload.**
  After a native crash, live, background and video work share one CPU recovery worker. A live
  snapshot that waited behind a backfill or video job and then ran out of time marked all live
  recovery failed until restart and killed the warm worker. Queue timeouts now leave the workload
  available, and a request that can no longer fit is refused without touching the worker.
- **Busy background capacity no longer stops a healthy backfill.** Overload results neither count
  towards nor reset the three-failure stop; ten in a row still stop the job.
- Update UI rendering and build dependencies, including bounded smart-quote
  processing for long analysis text. Preserve escaped HTML, safe links and code
  formatting with focused markdown regression coverage.
- Recover confirmed accelerator-worker crashes using the same model in an isolated
  CPU worker. Verify actual weight/label identity and provider before and after
  inference, enforce workload deadlines, and keep health degraded while the
  original profile remains quarantined. Slow or failed recovery does not loop or
  fall back into the web process. Native crash/recovery summaries use the existing
  bounded, deduplicated opt-in health reports, without additional report frequency.
- Retain confirmed native worker crash evidence across restarts and block the same
  model/provider launch configuration in all worker pools. Quarantined work cannot
  silently fall back into the web process. Normal shutdown and deadline kills are
  not labelled native crashes. Add a local-only OpenVINO cold/warm-cache reproducer
  with bounded child processes and durable per-run outcomes.
- Preserve downloaded accuracy-fixture attribution and checksums across reruns;
  enforce the photo's own CC0/CC-BY licence, respect exclusions, and retain previous
  manifests when a refresh is incomplete. Refreshes no longer overwrite old images.
- Make diagnostics regressions independent of a reachable Frigate, prove taxonomy
  provider waits do not own database connections without timing-sensitive assertions,
  and distinguish source-control asset checks from runtime asset validation.
- Add a local, isolated model/provider gate that records native crashes and fails
  incomplete or numerically invalid runs. Regional artifacts and crop detectors use
  their own production contracts. Accuracy sessions load lazily, old diagnostics
  are explicitly opt-in, and NumPy-compatible range checks replace removed APIs.
- **Classifier worker replacement waits for the old process to exit.** Closed pipes no
  longer masquerade as a reaped worker. Shutdown escalates ignored termination to a
  bounded kill, startup cancellation cleans up its child, and failed cleanup blocks
  a replacement from loading another native model alongside the old one.
- **Pre-migration restore points include committed SQLite WAL data.** Backups now use
  SQLite's consistent snapshot API, check integrity and publish atomically; failed or
  locked copies do not prune existing restore points.
- Collect 110 previously orphaned backend regressions. PRs and image builds now share
  a 70% branch-aware coverage gate and fail on test-process hangs. Telemetry integration
  tests run before merge. Add joined detection-to-notification tests and a local-only
  Chromium/WebKit desktop/mobile Health interaction suite without new hosted jobs.
- **Backfill results now match the saved history when snapshot caching fails.** Optional cache
  failures remain visible as warnings without misreporting an already-committed detection as lost.
- Reject classifier probabilities outside 0–1 before filtering or saving. Failed job scheduling
  no longer leaves a phantom running backfill, and a cancelled weather write is not counted as
  processed. Regression coverage now includes migrated-database replays and real worker-process
  failure/recovery, with a disposable real-model replay harness for hardware checks.
- **A stalled native classifier can no longer consume an entire backfill.** After an in-process
  lease expires, new image work is quarantined onto supervised workers and health remains in
  recovery until a worker completes a real inference. Historical backfills stop after three
  consecutive classifier-unavailable results, preserving accurate partial counts so the range can
  be safely rerun after recovery.
- **Low-confidence video outcomes no longer open the infrastructure circuit breaker.** Policy
  filters remain visible as filtered activity while genuine worker, timeout and runtime failures
  continue to trip the breaker.

## [2.20.3] - 2026-09-18

### Fixed

- Show the species name below the photograph in **Work through the queue**, using the same common/scientific-name preferences as the full event view on desktop and phones (#481).

- Preserve clean shutdown when an isolated accelerator probe exits during cancellation.
- Undoing a local audio removal immediately restores recent calls to live correlation without waiting for an MQTT replay.

- Keep fallback bird crops and frame previews tied to the recorded species. Regenerate frame choices for existing HQ photos without losing saved choices when media is unavailable.
- Move detection titles, playback controls, and frame choices below the photograph so they no longer obscure birds.

- Owners can hide incorrect BirdNET detections locally and undo the action. Hidden entries no longer appear in audio history, summaries or future matches, and MQTT redelivery cannot restore them.

- **Accelerator validation survives unrelated runtime updates.** Eligibility is recorded per
  provider, and a previously validated active accelerator gets one automatic check when its
  runtime changes. The Dashboard makes CPU fallback and a running recovery check visible (#479).

- **Rejected-frame previews on Settings → Health now escape the activity card.** The preview is
  portalled into the page overlay layer, kept inside the viewport and repositioned as the page
  scrolls, instead of being clipped by the timeline's rounded frame. Activity rows also state
  each outcome once, removing repeated status labels while retaining the reason and confidence.

## [2.20.2] - 2026-09-17

### Changed

- **Settings → Health now names each classifier pool's accelerator runtime.** The process table
  adds an Accelerator column sourced from the runtime the worker actually reported, so a CPU
  fallback is never presented as NPU/GPU work. NPU utilisation remains labelled as a whole-device
  figure because the kernel does not expose a truthful per-process split.

### Fixed

- **Settings → Health now gives a truthful, working account of detection activity.** Its “What
  happened” timeline is visually and semantically separate from the Dashboard field log, states
  whether each event was recorded, filtered by policy, or lost to a pipeline fault, and opens a
  recorded visit through the app's real route instead of a dead hash URL. Grouped visit frames no
  longer inflate the hidden-event count, and rejected-frame previews now open on touch as well as
  hover and keyboard focus.
- **A late snapshot refresh can no longer replace a useful bird crop with a full feeder frame.**
  Event-time Frigate boxes and final retention flags are retained beside the cached photograph, so
  clip analysis can still make an accurate crop after an ephemeral Frigate event disappears. If
  no trustworthy replacement crop exists, YA-WAMF keeps the existing crop and reports that result
  explicitly; Frigate events that declare no retained clip or snapshot are recorded separately
  from ordinary missing media.
- **Frigate's live-event boxes now produce tight bird crops instead of oversized feeder scenes.**
  MQTT reports pixel corner coordinates while the REST API reports normalized width and height;
  both representations are now restored through one tested conversion path. If every classified
  crop contradicts the visit's identity, the full scene is retained instead of promoting a
  misleading crop.
- **Legacy clients no longer disappear from fleet-health breakdowns.** Severity, component and
  recurring-issue aggregates combine retained v1 issue detail with replay-safe v3 window events
  before applying the three-install privacy floor. Cumulative legacy occurrence counters are
  included once per retained issue and labelled explicitly, rather than being summed again for
  every accepted snapshot or presented as fresh events.
- **A slow Frigate or media follow-up can no longer erase a completed detection or its
  notification.** The six-second ingest deadline now covers only the durable save path.
  Notification work enters its bounded queue immediately afterwards, before Frigate sublabel
  updates, snapshot caching and video scheduling run as isolated post-commit work. Those optional
  integrations can still report their own failures, but they no longer turn a saved detection into
  `save_and_notify_failed`.
- **Completed-event notifications are delivered again.** In the `final` notification mode, an
  existing detection's Frigate `end` event returned after final-media work without ever running
  notification policy. Terminal events now enter the same bounded notification queue as initial
  detections, and snapshot attachments prefer the cached image when Frigate has already expired
  the event.
- **Frigate videos now seek and play reliably across Safari, iOS, Chrome and Firefox (#459).**
  Playback uses Frigate's HLS playlists and fragmented MP4 segments when available, with native
  HLS on Apple browsers and `hls.js` elsewhere. The existing MP4 route remains the download,
  cached-media and older-Frigate fallback, and no longer claims byte-range support unless Frigate
  actually supplied it. Thanks to @kevingrubbs for reporting the failure and tracing it to the
  progressive Frigate stream.
- **Large photographs, label lists and audio clips no longer spill through nginx temporary
  files.** These read-only responses now use bounded in-memory proxy buffers and stream any
  remainder to the browser, avoiding unnecessary container-overlay writes during busy page loads.

## [2.20.1] - 2026-09-13

### Added

- **Settings → Health opens on what the host is doing.** The last thirty minutes of CPU and
  accelerator load, sampled every five seconds and kept by the server, with the live figures
  beside it and who is using the CPU: this app's own processes by name (the app, each classifier
  worker, any ffmpeg it spawned) with CPU share and memory, and everything else on the host as one
  remainder that is never named. The sidebar's System status card opens it for the owner.
  `GET /api/system-telemetry/history` (owner).
- **Settings → Health draws every accelerator it can read, not just one.** A host with both an
  Intel GPU and an NPU now gets a line each, told apart by dash pattern as well as colour, and a
  live figure each. GPU load is read from the DRM client counters in `/proc/<pid>/fdinfo`, which
  a container can read for its own processes, so that line is what this app sent to the GPU and
  says so; the NPU busy counter covers the whole device and says that. Every `accel*` node is
  scanned rather than only `accel0`. An NVIDIA card is named and reported as unreadable, because
  its driver publishes no counter a container can reach, instead of leaving a silent gap that
  looks like a fault. `GET /api/system-telemetry/history` gains `accelerators`.

### Changed

- **The inspected sample on the health chart is marked on the lines it belongs to.** Moving the
  crosshair now puts a dot on each series at that sample, and the keyboard scrubber, which used to
  sit under the graph as a handle with nothing visibly attached to it, stays out of sight until it
  is focused. Focused, it shows its track, its thumb and a focus ring, and a screen reader hears
  the sample's time and every series' value rather than a sample number.

### Fixed

- **The sidebar's live graph no longer eats the health history's measurements.** Both read counter
  deltas since their own previous read, and both went through one shared sampler on different
  intervals, so each was measuring the gap left by the other. The history now keeps its own.

- **Video analysis no longer burns CPU around NPU inference.** Sampled frames are decoded in one
  forward pass instead of repeatedly seeking through inter-frame video, each frame gets at most one
  accurate crop-detector pass, and OpenVINO input preprocessing is performed once. Successful and
  abstained runs now retain per-stage timings plus their classifier and crop-detector providers.
- **Signed-in video playback no longer trips the public rate limit (#451).** Media requests use
  the scoped session cookie, and the rate limiter now recognises that same cookie as the owner only
  on the read-only media routes where it is allowed. Clip probes and browser range requests
  therefore receive the owner budget without widening the cookie's authority elsewhere. Thanks to
  @aav7fl for reporting the regression and documenting how it failed in the browser.
- **A visit confirmed by a matching call says so in the field log.** The day bar counted
  cross-confirmed visits but the rows gave no sign of which ones; a confirmed visit now carries
  "matching call" beneath its name, the words the record uses, on wide screens and on a phone.

## [2.20.0] - 2026-09-12

### Added

- **The leaderboard opens on a showcase of its species.** The leader stands expanded with its
  count, trend, confidence and last visit; the next eight species are tiles beside it, and
  clicking one brings it forward while the leader folds back into the grid. Every tile is this
  feeder's own newest crop of that species; where there is none, the species' reference image
  stands in and is labelled as such. The sliced collage banner is retired.
- **A favourite is durable (#178).** Pressing the star now archives the visit's photograph and
  clip into `/config/archive`, where no cache cleanup, cache clear or Frigate rotation reaches, and
  the record says what the archive holds: archiving, archived with its size, photo only when
  Frigate had no clip, nothing left to archive, or failed with a retry. Archives are written
  atomically, finished after a restart, and removed only by unfavouriting (the confirmation names
  the size), deleting the visit, Remove all favourites, or a database reset, all of which now say
  so. Favourites made before this release are archived by the first reconcile pass.
- **Keep the newest per species.** A per-species floor under Settings → Data keeps the newest N
  visits of each species, and their cached photographs, through age cleanup. Off by default,
  counted per canonical species, clips not held. `MEDIA_CACHE__PER_SPECIES_MINIMUM`.
- Settings → Data shows archived favourites apart from the cache, with how many failed.

- **The About page opens on this feeder's own photographs.** Two rows of recent captures, one
  crop per species, drift across the top of the page and pause under the pointer; each card
  opens the visit's record. Whole-scene photographs are left out, since at card size they are
  pictures of a feeder. Under reduced motion the rows stand still and scroll by hand. Beside
  the stats, how many installs reported to the telemetry service this week, read once an hour
  from its public summary and listed under "What leaves your network"; it follows the
  update-check opt-out and is absent rather than zero when unknown.
### Fixed

- **A tap on a frame thumbnail opens the sheet on a phone.** It used to flicker and vanish: the
  browser replays a tap as a hover first, the hover opened the sheet with its backdrop under the
  finger, and the tap's click then landed on that backdrop and closed it. Hover now opens the
  pop-out for a mouse alone and focus for the keyboard alone; a tap opens it by its click, and the
  sheet closes by its backdrop, its Close, or Escape, not by the pointer drifting away.

### Changed

- **The review queue shows every frame kept from a visit.** Its record showed only the crop and
  its whole scene, so a visit with many frames read as two. The same strip as the detection
  record now sits beneath the photograph; choosing a frame changes the photograph and nothing
  else, and regeneration stays on the full record.
- **One place to choose the frame and settle the species (#256).** The detection record's
  photograph now has one strip of the visit's moments beneath it, in time order, one thumbnail
  per moment. The "Frigate preview" and "footage extraction" split is gone, and so are the
  framing variants of one moment sitting side by side; where a frame came from stays behind
  Details. Hovering or focusing a thumbnail opens a pop-out with the frame at decision size,
  what the model read in it (labelled as a read, not as the identification), and one action,
  "Use this frame", which changes the photograph and never the identification. There is no
  preview-then-save step any more.
- **The Best crop / Full frame switch is gone.** It was a second route to a picture the strip
  already offered. The photograph is always the crop; hovering or focusing it peeks at the whole
  scene with the crop outlined, a click pins the peek, and only then is "Use the whole scene as
  the photograph" offered, for the case where the crop cut the bird. Escape returns to the crop
  before it closes the record.
- **The identification's actions read Confirm, Pick a different species, Score again**, in that
  order and in the shared button kit. "Reclassify" is now "Score again" here; the bulk action
  keeps its name.
- **The review queue peeks at the whole scene the same way.** Its own Best crop / Full frame
  switch is gone, along with the crop strategy name (`sliced_2x2`) that leaked beside it. On a
  phone the picture block keeps its own height, so the date line no longer draws over the
  "What is it?" heading.
- **The record works on a phone.** The frame comparison opens as a sheet at the foot of the
  screen with a backdrop and its own Close, since there is no hover to lose; the identification's
  actions and the whole-scene actions stack full width; and the hero title, which repeated the
  rail's "Identified as" while covering the bird, is left to the rail on small screens.
## [2.19.7] - 2026-09-12


### Fixed

- **A visit is not failed because its classifier worker was restarted.** When the video worker
  was replaced mid-analysis, the visit in hand was marked failed and so was the next one waiting,
  which the supervisor handed to the dead worker before its replacement had loaded; that second
  failure also spawned a duplicate worker and counted twice against the restart breaker. A slot
  under replacement is now invisible to queued work and to the watchdog until its new worker is
  ready, so queued work waits for it; a visit whose worker was lost goes back on the queue after
  a short pause, twice at most, with its durable status returned to pending so a restart in the
  gap recovers it too. The video pool is judged on its own heartbeat budget
  (`CLASSIFICATION__VIDEO_WORKER_HEARTBEAT_TIMEOUT_SECONDS`, thirty seconds) instead of the five
  seconds meant for image workers, and every worker kill is logged with the numbers it rested on.

## [2.19.6] - 2026-09-10

### Fixed

- **A release image is labelled as a release.** A push to `main`, its release tag, and the
  `dev` fast-forward all build the same commit within minutes of each other, and each pushed
  its monolith canary to the same `<sha>` tag. The tag run then promoted whichever build had
  landed last: `latest*` for 2.19.4 carried the `dev` label and 2.19.5 the `main` label, never
  the `stable` one the release job sets. Canary tags now carry the ref as well as the sha, so
  each run promotes only the image it built.
- **The footer's version link opens the changelog for the build you are running.** It pointed
  every install, releases included, at the `dev` changelog, which read as "this image is the
  dev branch" (#437). It now uses the same rule as the About page: a release links to `main`,
  a working channel to its own branch, and a `stable`-labelled build no longer links to a
  branch that does not exist.

## [2.19.5] - 2026-09-10

### Fixed

- **A backfill is one job, not two.** The browser keys a backfill it watches over the stream as
  `backfill:weather:<id>` with the job kinds the rest of the interface knows, while the server
  snapshot reported the same job under its bare id and its internal kind (`weather`,
  `detections`). While it ran the top bar counted it twice; afterwards the history kept a row
  titled just "Weather" whose message was the word "completed". The snapshot now uses the
  browser's name and kind, its finished line is what the job did ("Updated 94 detection(s)"),
  and the active merge folds a same-id pair into one row.
- **The top bar no longer calls a job that stopped reporting "running".** Its headline counts
  only jobs still reporting, and says "{count} not responding" when that is all there is. Its
  button read "Open Jobs" though the Jobs page went in 2.19.3 and it opens Notifications; it now
  says "See all work".

- **A background job that stops reporting now says so, and leaves.** After forty-five minutes of
  silence a job's notification was rewritten into a read "update" with "• stale" appended, keeping
  its live-looking progress bar and Open button, filed under Updates rather than Jobs, and kept
  for as long as the browser kept history; the reference feeder's phone still showed a Reclassify
  from five days earlier at 37%. A quiet job is now written off as **stopped**: it stays a job,
  sits in the timeline at the moment it went quiet rather than jumping to "now", says how far it
  got and when ("Stopped at 11 of 30. No progress since 5 September 11:18. Nothing is still
  running."), draws a grey static bar, counts under Jobs, has its own Dismiss, and leaves the
  history a day after it stopped. Entries written off by earlier builds are read back the same
  way, so they expire too. The top progress bar drops a stale job after the same window instead
  of counting it for the rest of the session, and its "{count} stale" reads "{count} not
  responding" in every language.
- **Work in flight is drawn in the brand colour, not amber.** The top progress bar still ran the
  amber-to-brand gradient the history rows gave up, with an amber spinner and amber lane labels.
  The layout standard reserves amber for what needs a person, so the bar, spinner and running
  labels now use the brand colour; a blocked lane keeps its amber note.

- **Stable installs no longer see "YA-WAMF was updated while this tab was open" on every load**
  ([#432](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/432)). The bundle and the
  backend disagreed about what a stable build is called: the backend dropped the channel label for
  `main`, `stable` and `unknown`, while the bundle dropped it only for `main` and `unknown`, so
  every stable image shipped a bundle stamped `2.19.4-stable+hash` against a backend reporting
  `2.19.4+hash`. The deploy-recovery check read that as two deployments, reloaded each tab once and
  warned on every load after that, hard refresh included. Dev builds carry `-dev` on both sides,
  which is why the reference install never showed it. One rule now lives in `app-version.ts` and
  `backend/app/version.py`, a contract test keeps the two channel lists identical, and the
  recovery check ignores a release-like label so bundles already installed stop warning as soon as
  they load this backend. In passing, the backend's tag-name check was matching a literal
  backslash and could never recognise `v2.19.4`; it does now.

## [2.19.4] - 2026-09-09

### Added

- **Notifications link back to the detection.** A new **Instance address** under Settings →
  Notifications is the address you use to open YA-WAMF. With it set, the Discord embed title, a
  Pushover **View detection** button, a Telegram button under the message, and the email **View in
  Dashboard** button all open that detection on the Detections page. Leave it blank and
  notifications carry no link, exactly as before. The email-only **Dashboard URL** field has become
  this shared setting; an address already saved there keeps working on every channel. A second
  choice, **Notification link opens**, points the link at Frigate instead: the same tracked object
  in Frigate's Explore page, through the public URL already saved under Integrations (Frigate 0.15
  or newer). A preview line shows the exact address the next notification will carry, and choosing
  Frigate without a public URL says plainly that no link is sent until there is one. An address
  without `http://` or `https://` is refused when saved, since Discord and Telegram would reject
  the link and drop the whole notification with it. (#414)

### Changed

- **Dead files fail CI.** A router nobody mounted, three components nothing rendered, and two
  packages nothing imported had all outlived their replacements while still compiling. They are
  gone, and two gates now catch the class: a backend module reachable from nothing that runs
  fails the test suite, and `knip` fails the frontend build on unused files or packages.
- **Unused exports fail CI as well.** Forty-seven exported values and sixty-one exported types had
  no importer anywhere, and behind them sat API helpers, store getters, and utilities nothing
  called. They are gone, `npm run lint:dead` now includes exports and types, and the frontend
  gate runs it. `tests/e2e` lost forty-two files nothing ran: page dumps and screenshots from
  January to April, and a Playwright suite written for a `playwright-service` container and an
  "Explorer" page that no longer exist. The shell smoke scripts the image workflow runs stay.
- **Every published image names its commit.** Each image now carries the OCI
  `org.opencontainers.image.revision`, `version`, and `source` labels, so `docker inspect` and
  Dockhand can tie a running container to the exact build without opening the app. The update
  prompt is unaffected: it still compares the commit baked in at build time with the one
  published for your channel, and never reads image labels.
- **The ONNX Runtime floor is 1.29 on every CPU-capable image.** The `cpu`, `intel`, and ARM64 `full`
  requirement files asked for `onnxruntime>=1.28.0`, so pip has been resolving 1.29.0 for weeks anyway;
  the reference install has run it since it was published. Stating the floor the images actually
  get lets the dependency-pin test and Dependabot agree with reality. The CUDA build keeps its own
  `onnxruntime-gpu` window below 1.27 on purpose: 1.27 and later ship CUDA 13 userspace, which
  needs the NVIDIA 580 driver series on the host, so lifting it is a 3.0 change (`ROADMAP.md`,
  1.7) and Dependabot is now told not to propose it.

### Fixed

- **The retention card no longer promises a 3 AM cleanup.** Settings → Data said "Automatic
  cleanup runs daily at 3 AM". The scheduler runs cleanup once when the container starts and then
  every 24 hours from that moment, so the time of day follows the last restart and was never
  three in the morning. The note now says what happens, in every language the app ships.
- **Inference health is keyed on the runtime that did the work.** The entry the Detection tab reads
  was named "tflite/tflite/<model>" on an install classifying through OpenVINO on the NPU, because
  the admission context that stamps each sample copied the API process's idle defaults rather than
  what the worker loaded. It now uses the same identity the status band uses.

- **The startup identity backfill no longer holds a database connection while it consults the
  catalogue.** On every container start it took one of the five pooled connections and kept it for
  the whole pass, resolving each distinct scientific name through the species catalogue, which is a
  different database, before writing anything. On the reference install that was a 1.2 second hold
  and a "Slow DB connection hold" warning on every boot; on an older install with hundreds of names
  it would have sat in front of the dashboard's first load after each restart. The pass now reads
  the names, gives the connection back, resolves them all, and takes a connection again only to
  write. An unavailable catalogue now writes nothing rather than half a pass.

- **Before the first visit of the day, the Detection tab names the runtime that will load.** Worker
  pools start on the first classification, so between a restart and the first bird nothing has
  loaded anywhere and the band fell back to the API process's idle default, "tflite, not yet
  verified here". The status now resolves the provider the way a worker will, from the active model,
  the host capabilities and the provider preference, reports it with a source of `planned`, and the
  band says "loads on first detection" in place of a verified mark it cannot yet earn. Once a worker
  loads, its own report takes over; if this process has loaded a fallback model, that wins, because
  it is the one classifying.

- **A model that takes longer than twenty seconds to load can now start in subprocess mode.** A
  worker says it is ready only after it has loaded and compiled its model, and the supervisor gave
  that handshake twenty seconds. The three-minute first-load window added for
  [#300](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/300) only covered heartbeats
  after the handshake, so a large model compiling for the NPU was killed at the twenty-second mark,
  respawned, killed again, and the pool never started; the reference install dropped detections as
  "worker unavailable" with no worker process left in the container. The handshake now gets the same
  first-load window.
- **Detections are classified in-process when the workers cannot start, not only when they keep
  dying.** The in-process fallback engaged when the worker circuit opened, but a pool that never
  became ready, or one with no worker left, dropped the detection instead. Both now fall back the
  same way and the Detection tab says why. A worker dying mid-request while others remain still does
  not fall back, because the supervisor is already replacing it.
- **The Detection tab names the runtime the workers actually loaded.** In subprocess mode the API
  process never loads a model, so its provider and backend stayed at the literal default "tflite",
  the band printed that as the runtime, marked it "not yet verified here" because no host check can
  verify a runtime that does not exist, and inference health was keyed on it too. A worker now
  reports what it loaded in its ready message, the supervisor records it per pool, and status and
  health use it. A report for a model that is no longer active is ignored, so the band does not name
  the previous model's runtime after a switch.

- **The Home Assistant sidebar survives a settings change.** Every change to the integration's
  options reloads it, and the reload left the sidebar pointing at the old YA-WAMF address with the
  old credentials: the panel could not be removed because the removal was awaited when Home
  Assistant expects a plain call, the proxy view could not be replaced because views cannot be
  unregistered, and the stale proxy kept using a login token that nothing was refreshing any more,
  so the sidebar worked for a while and then answered with sign-in errors until Home Assistant was
  restarted. The view is now registered once per run and reads the live connection on every
  request, the panel is replaced rather than re-added, the proxy refreshes its login before
  forwarding, and the seven unauthenticated root paths the integration used to claim on the Home
  Assistant origin are gone. In the same pass: a rejected credential now opens Home Assistant's
  reconfigure prompt instead of failing silently every poll; the Last Bird sensor goes unavailable
  when YA-WAMF cannot be reached instead of holding its last value; the snapshot camera keeps one
  frame per detection instead of downloading and scaling the same image on every dashboard refresh;
  every request the integration makes carries a timeout; and the manifest declares the frontend and
  http dependencies it always relied on. The integration version is 1.1.0.

- **Counting the media cache no longer stalls every other request
  ([#300](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/300)).** The cache
  statistics behind Settings, and behind the owner system checks that run once a minute on every
  owner page, were gathered by reading the size and date of every cached file on the same thread
  that answers requests. On a local disk that is milliseconds. On a slow or network-backed
  filesystem with tens of thousands of cached files it is seconds to tens of seconds, once a minute,
  during which the API answered nothing at all: not the dashboard, not Settings, not even the fixed
  version string. It also explains why clearing the cache made the interface fast again and why it
  slowed down as the cache refilled. The walk now runs on a worker thread, every request that
  arrives while one is in progress shares it rather than starting another against the same disk,
  and a walk that takes more than a second is logged with its duration, file count, and location so
  the next diagnostics bundle carries the evidence.

### Security

- **Media URLs no longer carry the owner's session token.** `<img>` and `<video>` cannot send
  headers, so every snapshot, thumbnail and clip an owner viewed put the seven-day session in its
  URL, and any proxy in front of YA-WAMF that logs request lines kept a copy; the reference
  install's Nginx Proxy Manager log held 482 of them. The browser now holds the session as an
  `HttpOnly`, `SameSite=Lax` cookie scoped to `/api`, and only read-only media routes and the live
  stream accept it — settings, deletes and every other write still need the Bearer header, so the
  cookie adds no cross-site surface. Login and first-run setup set it, logout clears it, and a
  browser that signed in before the upgrade attaches it once on load through
  `POST /api/auth/session-cookie`, so nothing needs a fresh login. Clip-thumbnail VTT cues no
  longer embed the token either. Plain-HTTP installs on a home network still get the cookie; it
  is marked `Secure` only when the request came over HTTPS.
- **The live stream no longer puts the owner's session token in a URL.** `EventSource` cannot
  send headers, so the stream authenticated with `?token=<session>`, and nginx writes the full
  request line to its error log whenever the upstream refuses a connection, which it does for a
  few seconds on every container start while uvicorn boots. Each restart of the reference install
  logged three lines carrying a week-long owner token. The browser now exchanges its session for a
  single-use ticket (`POST /api/auth/stream-ticket`) that opens the stream once and expires after
  60 seconds, and `/api/sse` refuses the session token in its query string outright. A ticket that
  reaches a log is worthless by the time anyone reads it. Bearer headers, guest access, and the
  deprecated API key behave as before; the unmounted duplicate stream router is removed.

## [2.19.3] - 2026-09-04

### Added

- **One public projection of the settings a viewer needs.** `/api/settings` is owner-only, so the
  interface had no way to read a display preference as a guest, and every setting that shapes what
  a visitor sees had been copied onto the auth status payload one field at a time as somebody
  noticed it was missing. That pattern only ever finds a defect after a visitor has already been
  given the wrong interface. `GET /api/settings/public` now serves those preferences identically to
  a guest and an owner, as a named allowlist rather than a filtered copy, so a new preference is
  public or owner-only by decision.

- **Delete a detection while working the "needs your call" queue**
  ([#375](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/375)). The queue offered a
  species, a block, or hiding, and hiding is right for a real bird the classifier scored badly. It
  is not right for a rock. Deleting one meant leaving the queue for Explorer and losing your place.
  There is now a Delete permanently action beside the others, confirmed with the same wording used
  everywhere else: it says the record and its media leave the history for good, and that hiding
  keeps the record instead.

### Changed

- **Notable nearby shows each species once.** eBird returns one report per checklist, so a rarity
  seen by four people at the same reserve arrived as four identical cards. One card now carries the
  species, the most recent report, how many reports there were, and how many places it was seen at.

- **The shipped model mappings are rebuilt with this release's matching rules.** The four naming
  fixes below each said the registry's compiled mappings would gain them when the catalogue was next
  rebuilt. It has been: every registered classifier's label file was fetched and checksum-verified
  against the registry, and the mappings recompiled against the shipped catalogue. 189 more outputs
  resolve, taking unresolved from 1,548 to 1,359, and not one output that already resolved changed
  identity. The North American models go from 62 unresolved labels each to 4: `Northwestern Crow`,
  `Hoary Redpoll`, `Cordilleran Flycatcher` and `Western Scrub-Jay`, which are IOC lumps a rule
  cannot decide and a person must. The two all-of-nature models keep their 663 gaps each, which are
  beetles, lichens and an orchid, not birds.
- **Model Evaluation looks like the rest of the app.** It was the only page on a different grey,
  used a blue the app does not use anywhere else, styled its buttons as one-off utility classes
  instead of the shared kit, and had no control large enough to hit comfortably on a phone. Same
  palette, same controls, same touch-target floor as every other page now.

- **Background work is now shown once, on the Notifications page.** The separate jobs view listed
  the same work three times over: four counters at the top, a "Work Lanes" list, and an "Active
  Work" list below it, with two lanes both titled "Analyze Unknowns" and rows named after raw
  Frigate event ids like `1788274081.133679-ycxd6p`. Nothing there was missing from the
  notifications timeline, which already carried every job with its live progress, so the second
  view existed mainly to disagree with the first. The jobs view is gone and its one irreplaceable
  control, resuming a queue the circuit breaker has paused, now sits at the top of Notifications
  where work that needs a person belongs. Old jobs links still work and land on the timeline.

### Fixed

- **Opening a page no longer fires a request per row all at once.** The dashboard probed every
  visit on screen for a clip in the same second, and species pages asked for every row's photo and
  summary at once: on a live install one dashboard open was twenty-nine clip probes in one second,
  then twenty species lookups the next, against a server pool of five database connections, and
  every one of those became a 300 to 650 ms queue. Both kinds of request are now bounded to three in
  flight at the API client, so the rest wait their turn and every page that asks, now or later,
  gets the same restraint.
- **Naming a species no longer opens a second database connection beside the one a page already
  holds.** Keeping name lookups off the network inside a hold also stopped the audio helpers lending
  the caller's connection to the cache read, so a cache-only lookup took a second pooled connection
  for the duration. With five connections and a dashboard open fanning out a dozen requests at once,
  each such request took two. The caller's connection is lent again for the cache read; the lookup
  still refuses to go to the network while it is held.
- **A species with no Wikipedia article is no longer searched for again on nearly every visit.**
  A lookup that ran every search strategy and found nothing was remembered for one minute, the same
  as a lookup that had failed, so the species page for such a bird re-ran the whole serial search
  on the next visit and took up to twelve seconds on a live install, with the same birds recurring
  in the log. A definitive miss is now remembered for a day; a request that timed out or errored is
  still retried after a minute, because that can change.
- **No page waits on iNaturalist while holding a database connection
  ([#392](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/392)).** Eleven places
  named a species for a non-English reader by checking the cache and then asking iNaturalist over
  the network, with a ten second timeout, while holding one of the five pooled connections. One
  uncached species could stall everything else needing the database. Rather than rewrite every
  caller, the lookup itself now knows whether the calling task holds a connection: if it does, it
  answers with what is cached and fetches the name off the request, so the next render has it. A
  first render of a brand-new species in a non-English language may show the stored name for a
  moment; nothing waits on the network any more. The six audio routes that could simply be moved
  out of their holds were, and a test walks every affected route with a slow provider and proves no
  connection was held across it.
- **The leaderboard no longer holds a database connection while it names each species
  ([#300](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/300)).** For a reader whose
  language is not English, naming a species checks a cache and then asks iNaturalist over the
  network, with a ten second timeout, and the leaderboard did that for every species while holding
  one of the five pooled connections. One uncached species could stall everything else needing the
  database for ten seconds; an owner's diagnostics showed the route holding a connection for five.
  The rows are read first and the connection given back before any name is looked up, and the same
  test that guards the events list now guards the leaderboard.
- **The leaderboard no longer lists one species twice while its older detections wait for an
  identity ([#386](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/386)).** A
  detection carrying a catalogue identity grouped as one line and a detection still waiting for the
  startup backfill grouped as another, so the moment new detections began resolving on an install
  whose history had not yet caught up, every species split in two and the split grew with each
  detection. The dashboard's count list was folded for exactly this in 2.19.1; the leaderboard
  never was. Both now fold rows that share a taxon, or a name when no taxon is known, summing the
  counts, taking the earliest first-seen and latest last-seen, weighting confidence by count, and
  keeping the larger camera count rather than a sum that could claim more than was measured.
- **A species corrected by hand no longer appears twice on the leaderboard
  ([#386](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/386)).** Before
  corrections carried catalogue identity, retagging a detection wrote the new name but kept the old
  bird's `species_id`, so a Tree Sparrow you corrected to a Dunnock counted as a Dunnock with a Tree
  Sparrow's identity and the leaderboard listed Dunnock twice, in every window and both feeds. The
  code has written the right identity since 2.19.2, but rows corrected before then still carried the
  wrong one. The startup identity backfill now repairs any row whose identity names a different bird
  than the row's own scientific name, under the same rule it already trusts: the name must resolve to
  exactly one catalogue identity, or the row is left alone. Runs once on the upgrade, is idempotent
  after, and touches only `species_id`.

- **A guest sees the interface the owner configured, not the built-in defaults.** Three settings
  never reached a visitor. Detections needing a person were never flagged, because the review check
  answers "no" when it has no threshold and a guest had none, while the layout standard names that
  flag as one of the three signals a visit carries: the guest view was making a claim it could not
  support. Nearby sightings always read "last 14 days" whatever the owner set, beside a radius that
  did travel publicly. And clip playback was withheld whatever the owner configured, independently
  of the setting that is supposed to decide it.

- **A species IOC has moved to another genus now resolves.** `Anas strepera (Gadwall)` failed on
  its scientific name because IOC calls the bird `Mareca strepera`, while the common name the same
  label carries is current. Taking that common name on its own would trust an English name two
  birds can share, so the specific epithet has to survive the move as well: `strepera` stays
  `strepera`. Both halves of the label then agree and nothing is authored by hand. 9 outputs gain
  an identity. `Caracara cheriway` is deliberately not one of them, because IOC's bird is
  `Caracara plancus` and a changed epithet is a lump, not a move; it stays unresolved for a person.
- **An action that fails now says so.** Tagging a species, hiding a detection, running an AI
  analysis, and deleting a visit all logged their failure to the browser console and told the
  person nothing. The worst of those was the delete: the confirmation says the record and its media
  leave the history permanently, so when the request failed there was no way to tell that apart
  from it having worked, and the obvious next move was to try again. Six owner actions across the
  dashboard and the explorer now report the failure, and a test fails if a new one is added that
  does not.
- **The notifications empty state says what the page actually holds.** It described only bird
  visits, on the surface that is now the only place background work appears.

- **A subspecies now resolves to the species IOC actually recognises.** A trinomial like
  `Anas crecca carolinensis` is not automatically its first two words: IOC treats it as the
  separate species `Anas carolinensis`, so dropping the third epithet would have filed an American
  Green-winged Teal as a Eurasian Teal. The build now tries the elevated species first and accepts
  it only when the catalogue's own name for it backs up the name the label carries, falls back to
  the parent species where that is the honest answer (a Domestic Duck is an `Anas platyrhynchos`,
  a Feral Pigeon is a Rock Dove), and leaves the label unresolved rather than guessing when a
  distinct species exists under the subspecies name but nothing corroborates it. 42 outputs gain an
  identity, including six that a simpler rule would have attributed to the wrong bird.

- **A common name IOC has renamed or split now resolves through a model that already named it.**
  One model writes `Tyto alba (Barn Owl)` and resolves through the scientific name. Another writes
  only `Barn Owl`, which IOC no longer uses, having split it into Western, American and Eastern
  Barn Owl, so it resolved to nothing and the detection kept its label text instead of a catalogue
  identity. The first model had already said which bird that name means, and the catalogue had
  already accepted it. The mapping build now makes that second pass. Measured against the shipped
  mappings: 127 outputs recover, taking unresolved from 1,548 to 1,421. Nothing is guessed. A
  common name that two paired labels disagree about is refused rather than resolved to the first,
  and a name no paired label claims stays unresolved.

- **A hyphen or an American spelling no longer hides a bird from the species catalogue.** Measured
  against the shipped mappings: of the 180 model output labels the bird models could not match to a
  catalogue identity, 38 were ordinary species the catalogue already holds, written with a
  different hyphen or the British spelling. `Western Screech-Owl` is IOC's `Western Screech Owl`,
  and `Gray Catbird` is its `Grey Catbird`; neither is a different bird. Name matching now treats a
  hyphen as a space and folds the American spelling of a colour to the British one, as whole words
  only, so `Grayling` stays a fish. Checked against all 11,276 English names in the catalogue: the
  change merges no two species together. Accents fold the same way, so a label file written in
  plain ASCII still finds `Krüper's Nuthatch` and `Rüppell's Vulture`. Owner-supplied models gain
  this as soon as they upgrade; the shipped registry mappings gain it when the catalogue is next
  rebuilt.

- **Background work is named by what it is, not by an event id.** Jobs were titled with the Frigate
  event they belonged to, which told an owner nothing about whether the row mattered to them. They
  now read as "Automatic video analysis", "Full visit clips", and so on, with the event kept
  alongside the phase underneath so two clips analysed at once are still told apart.
- **The `g j` shortcut says where it goes.** The keyboard help listed it as "Go to Jobs tab", which
  no longer exists; it goes to Notifications and now says so.
- **Batch analysis no longer appears as a second "Analyze Unknowns".** Both reclassify job kinds
  share queue telemetry, and the shared name made one piece of work look like two unrelated jobs.


## [2.19.2] - 2026-09-01

### Fixed

- **A slow first boot is no longer mistaken for a broken container.** The image declared itself
  unhealthy about seventy five seconds after starting, and a first boot on a Raspberry Pi, or on an
  emulated arm64 build, spends longer than that running migrations and seeding the species
  catalogue before it can answer at all. The container was called unhealthy while it was starting
  normally, which failed a release build and, on a real Pi, invites whatever is supervising the
  container to kill it. The health check now allows a first boot the time it actually needs, and
  the steady-state check that follows is unchanged.

### Fixed

- **Asking Frigate about a page of visits no longer blocks everything else
  ([#300](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/300)).** Loading the events
  list asks Frigate about every event on the page, one network round trip each, and it did that
  while holding one of the five pooled database connections. On a real install that hold reached 27
  seconds, and every other request needing the database queued behind it, which is what an owner
  experienced as the whole interface being slow. Resetting the database appeared to fix it only
  because a smaller history asks about fewer events. The rows are read first and the connection
  given back before Frigate is asked, and a test now fails if a connection is ever held across that
  wait.


- **The frame picker names pictures instead of subsystems
  ([#256](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/256)).** Choosing the
  photograph for a visit offered "Frigate hint crop", "Model crop" and "Full snapshot" - which part
  of the app produced a frame, which the person choosing it has no reason to care about. Frames are
  now described the way someone picking one would: the whole frame, close on the bird, or as
  Frigate recorded it, with the species a frame was read as still shown where one exists.

- **A species filter's list and its count agree, and a correction records the right identity.**
  Two refinements found by reviewing the fixes above before they reached anyone. The seek that
  reaches cache-identified rows was broader than the query it stands in for, so a page could show
  a row the count never counted; it now mirrors that query exactly, matching a row on its own
  scientific name and falling back to the display name only where the row has none. And a manual
  correction now records the corrected species' catalogue identity rather than only dropping the
  previous one, so the row is right immediately instead of waiting for the next startup.

- **A species filter finds every visit again
  ([#365](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/365)).** 2.19.0 made a bare
  species filter answer by index seek, and that seek checked only the taxon id stored on the
  detection itself. Where those ids are patchy the filter reported "no visits match these filters"
  for a species with plenty of visits - and adding a date range appeared to fix it, because a date
  range routes back to the older query, which resolves the taxon through the taxonomy cache. The
  seek now reaches those rows too, on the same terms the older query used: a cached name identifies
  a row only where the row carries no taxon of its own. The filter is still scan-free.

- **A bird's identity is no longer lost or left stale by a later write
  ([#360](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/360)).** Catalogue identity
  decides whether two detections are the same bird, and two writes were careless with it. A
  higher-scoring result for the same species replaced the identity unconditionally, so one that
  carried none erased what the startup backfill had already resolved - which is how a single
  Dunnock came to be grouped as two. And a manual correction rewrote every name but left the old
  identity in place, filing the corrected bird under the species it used to be. An identity is now
  kept when the species is unchanged and the new result has none, and dropped when the species
  actually changes, so a row is either right or honestly unidentified.

## [2.19.1] - 2026-08-31

### Fixed

- **The review queue shows the right time
  ([#363](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/363)).** The new-species
  entries carried a timestamp without a timezone, which a browser reads as local time - so anyone
  outside UTC saw a sighting's clock shifted by their offset. Those times are now explicit UTC,
  like every other timestamp the API returns.

- **Home Assistant weather settings survive a restart.** The settings loader builds each section
  explicitly, and the Home Assistant section was never passed to it - so the block saved in
  `config.json` was read and thrown away on every start. The configuration appeared to save, then
  came back blank after the next restart, and the following save wrote the defaults over it for
  good. The section is now loaded like every other one, with environment variables still winning
  over the file.

## [2.19.0] - 2026-08-31

### Added

- **The Frigate labels YA-WAMF acts on are configurable
  ([#252](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/252)).** Hard-coding
  `bird` had no reason behind it: a custom Frigate model that emits `duck` or `goose` as its own
  class saw those events silently dropped. Settings → Connection now takes a comma-separated
  label list (default `bird`, matching case-insensitively), and the setting says plainly that
  everything listed flows through the bird identification pipeline - so it is for the labels your
  model uses for birds, not for turning the app into a general animal tracker.

- **What a visitor sees is now the owner's call, per medium
  ([#291](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/291)).** Audio was the one
  medium with no control at all: BirdNET detections and spectrograms were visible to any visitor
  with no way to turn them off. Settings → Security now offers three switches - share audio,
  share photographs, share video - each enforced at the API, with the visitor-facing surfaces
  saying plainly that a medium is not shared rather than erroring. And the location visitors' 
  features search from is now **approximate by default**: rounded to about 10 km before any
  guest-facing eBird search uses it, so sharing a feeder does not publish an address. An owner who
  wants the exact position public can still say so; nobody publishes their address by not reading
  a settings page.

- **A new species asks for one confirmation
  ([#310](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/310)).** A first-ever
  sighting — a 34% Hadeda Ibis far from its range — used to sit in the Explorer waiting to be
  stumbled over. The dashboard's "Needs your call" queue now also carries each recently arrived
  species with no confirmed history, worded as what it is ("New species · 1 sighting"), and the
  review dialog offers the three answers a first record deserves: confirm it as real, correct it
  to what it actually was, or block the species outright.

- **The weather can come from your own Home Assistant sensors
  ([#277](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/277)).** A sensor a few
  metres from the feeder is better evidence than a regional forecast for what a bird was actually
  flying in. Settings → Integrations gains a Home Assistant card: the URL this server can reach, a
  long-lived access token stored as a secret, a weather entity as the general source, and one
  optional sensor override per reading for anyone with a better probe for temperature, wind,
  cloud, or rain. Readings convert from whatever units Home Assistant reports into the stored
  metric ones, a test button fetches a live reading through the shared diagnostic dialog, and the
  degradation is honest: a sensor that cannot answer records unknown - it is never backfilled
  from a forecast and presented as measured. Detections keep the weather they were recorded with.

- **A notable sighting nearby opens its species card.** The dashboard's notable-nearby rows were
  read-only; each sighting is now a button that opens the same species card used everywhere else,
  so an unusual bird reported in your area is one click from its description, taxonomy, and your
  own history with it — including when that history is empty.

- **First-run setup can be skipped.** The wizard's header now offers *Skip setup* wherever the
  rerun mode shows its close button. Skipping asks first and is honest about its one consequence:
  leaving before the account step means the app runs without a password until one is set under
  Settings → Security. It completes initial setup through the same path the account step uses
  (auth disabled), so the gate state stays consistent, and the wizard remains re-runnable from
  Settings at any time. Escape-to-close stays rerun-only.

### Fixed

- **The Home Assistant weather test names an empty configuration.** A saved URL and token with no
  weather entity and no overrides answered with a generic fetch failure; it now says plainly that
  there is nothing to read yet and what to set.

- **A duplicated species can no longer take down the lower dashboard.** When catalogue identity
  is patchy across a species' rows - written between ingest and the next identity backfill - the
  canonical grouping split one Dunnock into two summary rows, and the top-visitors list crashed
  on the duplicate key, killing everything rendered after it. The daily summary now folds rows
  that share a taxon (or a name when the taxon is missing) back into one bird, and the list
  dedupes defensively besides, so a bad payload degrades to a merged row instead of a dead page.

- **The delete control names its own effect
  ([#256](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/256)).** It said "Delete
  Detection" and asked "Delete this Robin detection?" - never saying whether that removed the
  identification or the whole visit, that the media goes with it, that it is permanent, or that
  hiding exists for the reversible case. It now says all four, in every locale.

- **Filtering by a rare species no longer reads the whole history
  ([#258](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/258)).** The reporter
  measured the shape exactly: common species filtered instantly, species with under a hundred
  detections hung, and adding a date range fixed it - the time-ordered page walk reads more of the
  table the rarer the species is. A bare species filter now takes one newest-first index seek per
  species term instead, served by new composite (name, time) indexes plus the (taxa_id, time)
  index that was missing entirely, so both extremes answer in under a millisecond on a 100,000-row
  test table. The alias resolution that scanned the detections table on every filtered request is
  cached briefly as well.

- **The weather is stated once in the event view
  ([#268](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/268)).** Condition and
  temperature appeared in the facts list, again in a weather section header, and a third time
  inside a disclosure hiding four more numbers - a click to reveal a single line. One condensed
  facts row now carries every measured value (condition, temperature, wind, cloud, rain and snow),
  omits what was not measured instead of printing dashes, and the section and its disclosure are
  gone.

- **Deleting a model also clears the compile cache.** The OpenVINO kernel cache now lives on the
  persistent volume, and its blobs are keyed by opaque model hashes — so a deleted model's
  compiled kernels (hundreds of megabytes for a large model) would otherwise sit there forever
  with no way to map them back. Deleting a model empties the cache; the surviving models pay one
  recompile, which the warm-up window covers, and cache themselves fresh. Model changes were
  never at risk: the hash keying means a blob can only ever be reused by the exact model that
  produced it.

- **A worker loading a large model is no longer mistaken for a dead one.** Observed in the field:
  the supervisor killed a worker with "heartbeat timeout" while its stderr was mid-way through
  TensorFlow's import chatter — heavy imports and cold GPU model compiles hold the GIL long enough
  to starve the heartbeat, and on slow hardware the kill/reload loop meant subprocess mode never
  classified anything. Three defences now: stderr output counts as proof of life; the first load
  is judged against a warm-up deadline (3 minutes by default) instead of the 5-second steady-state
  window; and if the worker circuit still trips, classification falls back to the main process and
  the Detection status band says so in amber instead of silently dropping every visit. The
  OpenVINO kernel cache also moved to the persistent models volume, so a slow first compile is
  paid once, not on every container start.

- **The species card now opens for a bird the feeder has never seen.** Opening a notable nearby
  sighting answered "Detection not found", because the stats request 404s for a species with no
  local visits and the card treated that as a failure. An empty record is the normal case for a
  rare bird reported in the area: the card now says plainly that the feeder has no visits yet and
  still shows the naming, description, reference image, and range from public sources.

- **The Hidden facet now shows the hidden visits
  ([#347](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/347)).** The toggle sits
  under "Only", beside facets that filter the list down, but it was wired to *include* hidden rows
  in the full list - with one hidden visit among a thousand, selecting it visibly did nothing.
  Selecting Hidden now shows exactly the hidden visits, and unhiding one removes it from that view.

- **The RAM prediction now counts the video worker, and the video pool follows the one knob.**
  Video analysis runs on its own worker pool, so with video enabled those model copies are real
  memory — observed live as a video-0 worker holding a copy no prediction accounted for. The
  predicted-RAM formula and the status band's workers cell now include the video workers, and the
  pool itself is sized from the background worker count instead of the retired Video Concurrency
  setting, which it was the last consumer of.

- **The API process no longer retains gigabytes of freed memory.** With ~70 threads, unbounded
  glibc malloc arenas kept the high-water mark of large transient buffers (whole video clips pass
  through memory on their way to the worker) — observed live as ~3.2 GB resident against an
  expected ~1 GB. `MALLOC_ARENA_MAX=2` bounds that retention for every process in the image.

- **Video clips no longer pass through the API process's memory
  ([#341](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/341)).** Every video job
  used to load the whole clip into the main process — Frigate fetches as one byte string, cached
  clips via read-into-memory — then write it to a temp file the worker reads anyway, and hand the
  bytes to the snapshot upgrader, which wrote its own temp copy. Freed after each job, those
  transits were what glibc's arenas retained at high-water. Frigate downloads now stream straight
  to the job's temp file, cached clips are copied disk-to-disk, validation runs against the file,
  and the high-quality snapshot path takes the file path. The whole-clip byte string is gone from
  the auto-video pipeline, and a source-level test keeps it gone. The high-quality snapshot
  service's own queued fetch path (off by default) still buffers clips and keeps its bytes
  entrypoints for that reason.

- **A single large image can no longer kill a classifier worker.** The worker pipe carries
  newline-framed JSON, and its two ends disagreed about how large a line may be: the worker read
  requests with a 4 MB limit — which a high-quality snapshot exceeds as base64 — and the
  supervisor read responses with only 512 KB. One oversized frame raised LimitOverrunError and
  took the worker down instead of failing one request (observed live). The limit is now a single
  32 MB property of the protocol shared by both ends, and an encode that would exceed it is
  refused before it is written, so the framing can never be poisoned mid-line.

- **The log speaks at the right volume.** Three realignments so an error in the log means an
  actual error: a worker's relayed crash traceback is now a warning instead of an info line (and
  runtime start-up banners drop to debug); a clip Frigate simply never stored logs at info,
  because the absence is an expected state the UI already reports honestly; and the nested
  DB-acquire detector now names the connection's holder as well as the nested caller, and says
  each unique pair once per process instead of on every request.

- **A species the filter panel offers can no longer come back as an empty page
  ([#301](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/301)).** The filter list
  keyed some options on a taxon id that lived only in the taxonomy cache, and the cache is
  rewritten whenever a lookup corrects an id — so "Eurasian Blue Tit · 2" could return "0 visits"
  moments later without any detection changing. An option now carries a taxon id only when some
  detection row actually stores it; cache-linked groups filter by name, which reaches the rows
  through their own columns and survives cache drift. Alongside it, a failed taxonomy lookup can
  no longer take an identity away: the cache upsert keeps an existing taxon id and name when the
  incoming write has none. A new invariant suite drives adversarial label shapes through the real
  API and asserts an offered option is never an empty answer.

- **An empty Explorer page under active filters now says so.** It used to show "No events yet —
  Backfill or wait for new detections", telling an owner their history was gone when a filter
  simply matched nothing. With filters active it now says no visits match, that the history is
  still there, and offers one button that clears every filter.

### Security

- **The 49 CodeQL alerts are triaged: fixed, or dismissed with a written reason
  ([#305](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/305)).** The 34
  path-injection alerts covered code that was already safe — every cache path flows through a
  character allow-list — but the containment proof used filesystem calls static analysis cannot
  credit. Each cache path is now proven contained with pure string operations before anything
  touches the filesystem, and a regression test drives hostile identifiers at every path helper.
  Two classifier diagnostics endpoints no longer return Python tracebacks in the response body
  (the message stays; the trace moved to the server log), the unauthenticated OAuth callback
  pages and the Home Assistant ingress proxy now return generic failure text instead of raw
  exception strings, and the label-collapse regex lost the ambiguity that made matching
  polynomial on crafted labels. The eight deliberate keeps — owner-facing diagnostic messages,
  the informational /health payload, and the Fernet key derived from a generated high-entropy
  secret — are dismissed on GitHub with the reasoning recorded on each alert.

## [2.18.1] - 2026-08-29

### Changed

- **One concurrency knob, not two.** Video Concurrency is gone as a separate setting: video jobs
  classify through the background worker pool at one image per worker, so a job limit above the
  worker count could only queue and one below it could only starve workers you paid memory for.
  Video-job concurrency now simply follows the background worker count, the auto-video tuning
  panel says so in words, and the retired API field is ignored rather than rejected so older
  clients keep working.

- **The model dossier sits flat in the Models card.** The picker, dossier, actions, and
  disclosures lived inside a nested sub-card with a gradient header band and a tinted footer;
  they are now plain sections separated by rules, with the "Show all models" fold as one quiet
  dashed row under the cards.

- **Worker concurrency is now a setting you can actually set.** The live and background worker
  counts existed only as environment variables and absorbed config keys — the Detection tab had
  no control for them, which made "I set it in the UI" silently untrue. The Runtime column now
  has a Worker processes row (visible in isolated-worker mode): two small inputs, empty meaning
  the default of one, each labelled with the honest cost that every worker holds its own model
  copy, applied the next time the workers restart. Null round-trips through the settings API as
  "return to default", an omitted field leaves the stored value untouched, and out-of-range
  counts are rejected rather than silently clamped.

- **The Detection tab leads with its status, and models are chosen from cards.** The state you
  previously dug three disclosures for — active model, runtime provider, worker plan, health —
  now sits in a permanent four-fact band at the top: healthy is four calm facts, and only trouble
  grows words (the health cell counts real problems and the runtime report opens itself when any
  exist). Below the band, Tuning and Runtime sit side by side with nothing load-bearing behind a
  disclosure: both confidence sliders, the provider, execution mode, region, and the
  compatibility check are all on the surface. Models moved out of an "Advanced" fold into their
  own card, and the model picker is no longer a select: each model is a card with one honest
  state chip (Active, Installed, Repair needed, Available) and its real costs — download size and
  RAM per worker copy — with the full dossier and guided install below. The dev server now also
  proxies `/health`, so the model library loads in local development.

- **Model cards got quieter, and memory became a picture.** Each model card now carries only its
  name, one state chip, and its costs — download size plus a RAM meter drawn against the heaviest
  model in the lineup, so the bars compare models to each other. The selected card carries a soft
  animated aurora (GPU-composited, stilled under reduced motion). The dossier below slimmed to a
  description, a predicted-RAM meter, and the threshold hint; recommended-for, best-fit, and
  notes moved into Technical details. The prediction is honest arithmetic — model RAM × process
  mode × worker concurrency: isolated workers multiply by the resolved live + background counts,
  in-process is one shared copy, and the caption states the formula. The aurora is a shared kit
  effect and also plays behind the status band, redrawn as an animated mesh in the manner of
  Apple's Sports app — soft blobs of brand color drifting on two independent periods, so the
  motion never lines up into a pattern; the Models header lost its duplicate subtitle,
  the GPU guide shrank to one link line, and the execution-mode explainer was cut to two
  sentences.

- **The notification policy reads as one sentence, and every word of it is the control.** The
  Notifications tab opened on a preset grid, a confidence slider, an advanced disclosure hiding
  three trigger toggles, and a separate audio-only panel — five surfaces all describing one
  decision. They are now a single line: *Tell me about [new visits] that are at least [70% sure]
  of [any species] on [Discord and Email]* — each slot opens a small editor in place. The
  destinations slot names the enabled channels and lets several be picked at once, with an honest
  "needs setup" beside any channel that is switched on but not yet configured. The audio-confirmed
  filter lives inside the confidence slot and shows in the chip as "sure and heard"; the video
  fallback timeout appears only under the one preset that uses it; the advanced trigger toggles are
  gone because the presets are exactly those three switches. Silent mode is its own honest
  sentence: *Stay silent and keep recording detections.*

### Added

- **A browser-facing Frigate URL, so the "open in Frigate" link actually opens.** The detection's
  Frigate link is built from the configured server URL, which on most Docker installs is a
  container address like `http://frigate:5000` that a browser cannot reach. Connection settings
  now take an optional public Frigate URL (also `FRIGATE__FRIGATE_EXTERNAL_URL`), and the link
  prefers it, falling back to the server URL when it is not set — the same split BirdNET-Go
  already has.

- **An owner can open a detection's originating Frigate event.** A detection came from a Frigate
  event, and there was no way to get from one to the other: finding the clip or timeline meant
  searching Frigate by camera and time
  ([#309](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/309)). The link lives with
  the technical identifiers behind the detection-ID disclosure, not as an action on the photograph.
  It is built from the owner-only settings payload, so a guest never sees the Frigate address, and
  a detection whose event Frigate no longer holds says so in words instead of offering a link that
  lands on an error. One honest caveat: the link uses the configured Frigate URL, which on some
  installs is a container address the browser cannot reach — reachable-from-the-browser
  configurations work today, and a separate browser-facing URL setting can follow if needed.

- **The Explorer's filter rail can be folded away.** It holds 14rem of screen permanently, and once
  a filter is set the chips above the results already say what is applied, so the rail is mostly
  restating itself. Hiding it gives that width back to the detections. The control is on the filter
  bar, desktop only, because a phone already collapses the filters behind a Filters button, and a
  collapsed desktop simply uses that same button. The choice sticks to the device that made it, and
  a viewer without owner access can use it too, since it changes nothing on the server. The
  control sits beside the visit count rather than after the view toggle, which is pushed to the
  right edge: in the rail that edge is 14rem away and collapsed it is the far side of the window, so
  a control placed there travelled the width of the screen as you used it.

- **A list row now previews its snapshot on hover, like the dashboard's field log.** The pop-out is
  attached to the page rather than to the row, because the Explorer's list rounds its corners by
  hiding its overflow, which cut the panel off at the frame, and a later row's controls could paint
  over what was left. It is placed against the thumbnail in viewport coordinates, flips above when a
  row sits near the bottom of the window, and closes on scroll rather than pointing at the wrong row.
  The row showed
  a 44px thumbnail too small to recognise a bird in, and opening the detection was the only way to
  see more. It now uses the same pop-out the field log uses, which means it opens on keyboard focus
  as well as hover, stays open while the pointer travels into it, closes on Escape, and costs no
  second request. It also no longer loads its own copy of the image.

### Removed

- **Zen mode is gone from Settings > Accessibility.** The toggle saved, reported success, and
  changed nothing: it added a `zen-mode` class to the document root and no stylesheet in the app has
  ever carried a rule for that class, so the interface was identical either way. The effect that
  added the class also lived on the Settings page, so even the class was dropped again on navigating
  away. A control that claims an effect it does not have is worse than no control, and worst of all
  in the accessibility section, where someone may be relying on it. An existing `config.json` that
  still names `zen_mode` keeps loading, and the key is dropped the next time settings are saved;
  `ACCESSIBILITY__ZEN_MODE` no longer does anything and can be removed from a compose file.

### Changed

- **A fresh install now runs inference out of the web service's process.** With the old
  `in_process` default, a busy feeder took the interface away from itself: identification ran on
  threads inside the process serving every page, and the setting that fixes it lives on the
  Settings page being starved ([#312](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/312),
  found through [#300](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/300)). New
  installs default to `subprocess`: supervised worker processes the app can kill and restart when
  they stall, spawned only when work actually arrives — and one worker of each kind, never more,
  unless the owner asks. Each worker holds its own copy of the model, so the worker count is the
  memory price, and scaling upward is a deliberate act rather than a default. Admission capacity
  always equals the worker count, so every admitted job has a process to run in. An explicitly set
  mode or worker count is kept exactly as written, and every existing install keeps the mode saved
  in its `config.json`. The honest trade: the default still costs more memory than one shared
  in-process copy — it buys an interface that stays responsive under load and inference that can
  be restarted rather than waited out.

- **The Explorer's view controls live on one row, in one style.** Hide filters, the Cards/List
  switch, and Multi-select acted on the same list from two places in two styles: Multi-select sat
  in the page header while the other two lived inside the filter rail, where the 14rem column
  wrapped them into a vertical stack. All three now sit together in the header toolbar wearing the
  shared control style, and the rail keeps just the visit count above its facets. The rail toggle
  also now names the rail as the region it controls, and the Filters button names the facets panel
  it opens, so the two no longer publish contradictory expanded states to a screen reader when the
  rail is collapsed and the panel is open.

### Fixed

- **A species can always be added to the block list, even when search cannot name it.** The
  structured picker only offered what the species search could resolve to a canonical identity,
  and some model labels carry no name it can find — the large iNat21 models label 10,000 species
  by scientific name alone, so typing the common name shown on the detection card found nothing,
  and clicking a result without resolved taxonomy silently did nothing at all
  ([#311](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/311)). The picker now
  always offers the typed text as a raw label, exactly as written — matching has always been
  label-first, so a name copied off a detection card blocks — and an unresolvable result falls
  back to a raw label instead of no-oping. The search itself also stops starving stored species:
  classifier-label matches and detection-derived matches each keep their own budget, where before
  fifty label variants could push every stored species out of the response.

- **Reduce Motion now actually reduces motion.** The setting applied a `reduced-motion` class that
  no stylesheet carried a rule for, so a control described as disabling animations changed exactly
  one sparkline — the same defect the zen mode toggle was removed for. The class now applies the
  same suppression as the `prefers-reduced-motion` media rules, because the in-app setting must
  work for a reader whose operating-system preference it cannot see, and the scripts that gate
  their own motion (the footer, the species collage) honour the class as well as the media query.

- **An abandoned accessibility preview no longer sticks to the whole app.** Flipping High Contrast,
  the dyslexia font, or Reduce Motion in Settings previewed live by toggling classes on the
  document root with nothing to undo it: leave the page without saving and the preview stayed, on
  every page, until a reload. The editor now publishes its unsaved state and clears it on the way
  out, and the app root — the one owner of those classes — applies the preview while it exists and
  the saved value the moment it does not. Opening the tab also no longer strips a saved-on setting
  while the settings are still loading.

- **The list row's hover preview now survives the scroll that opens it.** Focusing a thumbnail
  below the fold scrolls it into view, and the preview closed itself on that very scroll — the
  keyboard path silently did nothing for exactly the rows that needed scrolling. The panel now
  follows its row as the page moves and closes only when the row actually leaves the screen. In
  bulk-select mode the preview steps aside entirely: activating a control announced as "Preview"
  was toggling the row's selection, so there the thumbnail is decoration and the row's own
  labelled control owns every activation. The trigger also no longer claims an expanded state
  for a panel it has no accessible link to, and a very narrow viewport clips the panel's margin
  rather than its content.

- **Classifier status reports the active model's label count without a resident model.** With
  inference out of the API process by default, the process answering status holds no model, and the
  label count silently read as zero on every default install. The count is a fact about the
  install, not about which process holds the weights: it now comes from the active model's label
  file, cached by modification time, and a resident model's own count still wins when one exists.

- **A card is now actually always wide enough for its bottom row.** The last release stopped the
  time-and-score row wrapping up over the bird and promised a card wide enough for one line, but
  fixed column counts could not keep that promise: with the sidebar and the filter rail open, the
  three-column range at 768-1279px measured cards of 141-227px against a row that needs about
  219px in 12-hour locales, and the card's own overflow clipping cut the play button off entirely
  on an ordinary laptop. The grid now lays out as many columns as fit a minimum card width of
  16rem, so the guarantee is structural rather than a hope per breakpoint - at some widths that
  means fewer, larger cards.

- **Classification work that outlives its lease is now cancelled, not abandoned to run on.** When a
  classification took longer than its lease the coordinator freed the capacity slot and admitted a
  replacement, but the overrunning work itself was left awaiting its result, holding its inputs —
  for image work, a full-resolution frame queued for the executor. On a box that is already behind,
  every abandonment pinned another frame, so falling behind made the process grow exactly when it
  could least afford to ([#314](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/314)).
  A reclaimed lease now cancels the runner; work that completes in the same instant its
  cancellation is delivered is still ignored as a late completion, exactly as before.

- **The audio correlation buffer is now bounded and cheap to maintain.** The buffer keeps up to a
  day of raw BirdNET payloads for audio and visual correlation, and it rebuilt the entire deque on
  every append and lookup, plus rescanned every entry — rebuilding each one's identity string — to
  refuse a broker redelivery. At a day of ordinary audio traffic that was billions of throwaway
  allocations, feeding the steady memory growth in
  [#314](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/314). Entries are stamped at
  ingest so the buffer is ordered: expiry now pops from the head, redeliveries are refused by a
  mirrored identity set in constant time, and a hard backstop caps the buffer during a payload
  storm. One deliberate trade: after a backwards clock step, an expired entry behind a fresher one
  is retained until the entries ahead of it expire — bounded by the window — where before it was
  removed immediately.

- **One OpenVINO inference request now serves every classification.** Each classification and each
  detector pass created a fresh inference request, and with it fresh runtime buffers — allocations
  the runtime and allocator do not hand back, so busy hours turned into resident memory that never
  returned ([#314](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/314)). The request
  is now created once per compiled model and reused, and because a reused request rewrites its
  output buffer on the next inference, results are copied to the caller instead of aliasing the
  buffer — which also removes a path where a held result could be silently overwritten.

- **Saving settings that change the inference provider no longer stalls the backend either.**
  Taking hardware detection off the status path left one road back onto the event loop: a settings
  save that changes the provider or execution mode reloads the classifier as a background task, and
  that task rebuilt the service and loaded the model inline — the same subprocess probes, the same
  stalled requests, just triggered by a write instead of a read. Clearing classification feedback
  reloaded the model the same way. Both reloads now build the classifier and load the model in a
  worker thread, so a settings save costs the saver a moment and everyone else nothing
  ([#313](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/313)).

- **A status request no longer stops the backend answering anything else.** Asking for classifier
  status re-detected the machine's hardware capabilities, and detection starts up to three
  short-lived child processes that each import an inference runtime, with a five second timeout
  apiece. That ran on the thread serving every request, so while it worked, nothing else was
  answered. A reporter's capture showed `/api/version`, which returns a fixed string and touches no
  database, disk or network, waiting 22.5 seconds for its first byte, alongside four other requests
  that all finished at the same moment. Detection now runs on a schedule away from any request, a
  status read returns the last known answer, and the reply says how old that answer is rather than
  implying it is current. The schedule re-detects every fifteen minutes rather than every minute —
  the capabilities cannot change without a container restart, and `CLASSIFIER_ACCEL_PROBE_TTL_SECONDS`
  tunes it — and a reading the scheduler will refresh at its next wake is reported on schedule, not
  stale ([#313](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/313)).

- **Health now says where the process's memory sits.** Resident memory was reported growing from
  633MiB to 4.8GiB over about a day with no change of model, and nothing in the process could say
  what held it ([#314](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/314)). Health
  and the diagnostics bundle now report the process's resident memory split by kind — anonymous
  heap, file-backed, and shared — alongside the Python allocator's live block count and the size of
  the audio correlation buffer, so a sampled growth curve can be attributed to a holder instead of
  guessed at. Anything unreadable is reported as unknown.

- **Diagnostics now say what machine they came from.** A bundle recorded the app version and the
  configuration but neither the processor count nor the memory, so a report of slowness could not be
  sized: two bundles and a browser capture were exchanged on
  [#300](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/300) before anyone could say
  whether the host was a small box or a large one. Health and the bundle now carry the usable
  processor count, total memory, and any container CPU or memory limit, which is the number that
  actually governs contention. The limits are read from cgroup v2 or, on hosts that still mount
  cgroup v1 such as Unraid and older Docker, from the v1 files — a `--cpus=2` container on a
  sixteen core v1 host reports two effective cores, not sixteen. Anything unreadable is reported
  as unknown rather than guessed, including the effective core count when no cgroup can be read
  at all.

- **A broken test database now says what broke it.** When the test suite could not build its schema,
  the setup printed the failure and carried on with a flag saying the database was ready. Every test
  then ran against an empty database and reported `no such table`, so one cause surfaced as hundreds
  of unrelated errors. Setup now stops with the Alembic output and names the usual culprit: a
  file-sync duplicate such as `<revision> 2.py` in `migrations/versions`, which Git ignores but
  Alembic still reads off disk.

- **A public visitor no longer triggers a refused request on every Explorer load.** The Explorer
  asked for the hidden-detection count without checking for owner access first. The count is only
  ever shown to an owner and the endpoint refuses everyone else, so a guest got a 403 in the browser
  console each time the page loaded. The request now waits for owner access, like the settings
  refresh and the camera status readers already do
  ([#302](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/302)).

- **The Explorer's day chips now say which one is selected to a screen reader.** The selected chip
  was drawn with a different background and border and nothing else, so a screen reader gave no way
  to tell which day was active. Each chip now carries `aria-pressed`, and the chip row is a group
  named by the scope label above it, so the scope reaches a screen reader as well as the eye.

- **The time and score no longer float in the middle of the photograph.** They sit in a row
  anchored to the bottom of the snapshot, and that row was allowed to wrap so it would not run off
  the edge of a narrow card. The narrowest card is not a phone, where a card is full width, but the
  densest desktop grid: measured in the real layout, four columns beside the filter rail gave a
  168px card at 1024px and a 232px card at 1280px. So the row wrapped on an ordinary laptop, and
  because it is anchored to the bottom, each extra line pushed the readings up over the bird. At
  1024px it covered 76% of the picture. The row no longer wraps, the fourth column now waits for a
  wider screen so a card is always wide enough for one line, and the "full visit ready" marker moved
  onto the play button instead of sitting beside it as a 20px circle next to a 44px one, which read
  as a second, broken control.

- **Reduce motion now works anywhere but the Settings page.** The setting adds a `reduced-motion`
  class that the audio history reads before it animates, but only the Settings page ever added that
  class. So it held while you were looking at the setting, held as you navigated away within the
  same session, and was gone after a reload: a reader who opened the audio history directly got the
  animation regardless of what they had chosen, and a public visitor could never get it at all. It
  is now applied at the app root, from the same public payload as the other two, and the Settings
  page no longer keeps its own duplicate copies of all three.

- **A public visitor now gets the high contrast and dyslexia-font settings the owner chose.** Both
  were applied from `/api/settings`, which refuses anyone without owner access, so on an install with
  authentication on and public access enabled a visitor could never receive either one, and the
  owner had no way to give it to them. The visitor most likely to need high contrast was the one
  visitor who could not have it. Both now travel on the public status payload, where
  `accessibility_live_announcements` already sat: that block was split, one field public and two
  not, which is what made this easy to miss.

- **A public visitor now gets the Explorer layout the owner chose.** Settings > Appearance calls the
  control "the layout new devices start with", and a visitor's device is the newest device there is,
  but the layout travelled only on `/api/settings`, which refuses everyone without owner access. So
  the store had nothing to read, fell back to cards, and the setting was silently inert on exactly
  the installs that have visitors. It now travels on the public status payload, the same route the
  date and time formats already take. A visitor can still switch layout for their own device, and
  that choice still goes no further than their browser.

- **The Explorer's day chips say which detections they are counting.** The chips read
  `All 24 / Aug 27 16 / Aug 26 8` beside a heading that read `810 visits`, so two numbers measuring
  different things sat on the same row and the pair read as a fault. The chips group the page that
  has loaded, and clicking one narrows to that day within that page, which is what the counts have
  always described. The row now says so
  ([#303](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/303)).

## [2.18.0] - 2026-08-27

### Added

- **The Explorer can show detections as a list instead of cards.** Requested because the cards are
  large and the page fills up fast, with a specific reason: "what I am interested in is comparing the
  visiting times, so I can scroll the list fast to get to the time I want" (#270). So the row leads
  with the time, at a fixed width, and that is the only column whose digits are meant to line up down
  the page — that alignment is what makes scanning for a time work. Then a small snapshot, the
  species, and the confidence. It reads in the same order as the dashboard's field log rather than
  inventing a second list shape for the same data.

  A detection that needs a person still says so with all three signals: an amber wash, a rule down
  the edge, and the reason in words. What counts as needing one is the classification threshold the
  owner already set, the same rule the review queue and the field log apply, so the list flags
  exactly the rows the rest of the interface does.

  Off by default, and switchable from two places. Settings → Appearance sets what a new device
  starts with, beside the date and time formats. The Explorer itself carries a Cards/List toggle
  next to the visit count, and that choice sticks to the device that made it — which is the point,
  because the list exists so a phone can be scanned by time while a desktop has the width for
  cards, and one shared answer would be wrong on whichever device lost. A viewer without owner
  access can use the toggle too, since it changes nothing on the server.


- **Diagnostics now name the sources the species catalogue is built from, and their licences.** The
  catalogue redistributes work from the IOC World Bird List under CC BY 3.0 and the Catalogue of
  Life under CC BY 4.0, both of which require attribution, and nothing in the running application
  showed it: the Naming Sources card reported how many species the catalogue held but not where any
  of them came from. It now lists each pinned source in the active release with its version,
  licence, and citation as the source gave it, so the attribution belongs to the release actually
  running rather than to whatever the documentation last said. Alongside it, in plain words: the
  catalogue is a separate file from your detection history, rolling one back changes names and
  never your recorded sightings, and a backup of the data directory covers both. Documented in full
  under Taxonomy & Naming.

- **A catalogue release may now name an output the catalogue could not name before.** Until now a
  release carrying any different mapping for an already-registered model failed the whole import
  closed, which is right for a mapping that rewrites what an output is, but also blocked one that
  merely fills a gap. An output held as `unknown` with no species carries no claim: it records the
  model's label and says nothing about what it is, so a release that can name it is adding
  knowledge rather than correcting a claim. That one difference is now applied. Every other
  difference still fails the release closed: an identity being replaced or withdrawn, a label being
  rewritten, or a class kind moving anywhere else.

- **A model you installed yourself can now be identified by the species catalogue.** Every model in
  the registry ships a reviewed output mapping, so the catalogue can say what each of its classes
  is; a model an owner supplied had none, so its detections never gained a canonical identity and
  its `labels.txt` stayed the only thing that knew what its classes were. Such a model now gets a
  mapping derived from its own labels, resolved against the live catalogue. It refuses to guess: a
  label reaches an identity only through an exact catalogue match, and only when every way of
  reading that label agrees, so a name two species share and a name that is one species' English
  name and another's scientific name both resolve to nothing rather than to the wrong bird. Every
  output it cannot name is still recorded, carrying the model's verbatim label, and reported in
  owner diagnostics under `species_catalog.local_mapping`. A registry model is skipped outright so
  a mapping derived from a file on disk can never stand in for a reviewed one, an artifact the
  catalogue already holds is never overwritten, and these labels are never served back as
  catalogue-verified — they came from the label file this work exists to stop trusting. If that
  model is later published, the reviewed mapping replaces the derived one: a mapping compiled from
  a file on disk was never authoritative, and refusing the release because it disagreed with one
  would block every future catalogue update for that owner.

- **Audio detections carry catalogue identity.** Audio correlation was the last read path keyed on
  name text, so a bird heard and a bird seen were joined by a string. BirdNET-Go reports a
  scientific name and a scientific name moves. Audio detections now record a `species_id` at
  ingest, resolved by the same conservative rule the detection backfill follows: a name the
  catalogue holds for exactly one species gains that identity, anything ambiguous or unknown gains
  nothing and behaves exactly as before. Existing rows are filled in by a background backfill,
  which is required rather than optional: grouping by identity while older rows had none would
  split a species at the upgrade boundary. On a live install this identified 55,998 of 56,026
  audio detections across 84 species, and the counts are unchanged today.

- **Installed models can be deleted from Settings > Detection.** Models are the largest thing
  YA-WAMF writes to `/data`, and there was no way to remove one: the only route was emptying the
  directory and downloading again whatever was still wanted. On one reference deployment that left
  3.8 GB of models, including a single 1.2 GB model that was not in use. Each installed model now
  offers **Delete files**, which reports how much space it reclaimed. The active model cannot be
  deleted, nor can one that is mid-download, and the confirmation names the model and says it can
  be downloaded again. Region variants such as `medium_birds/eu` are addressed individually, and an
  emptied family directory is tidied up behind them.

- **The clock format is now yours to choose.** Settings > Appearance gains a time format control
  alongside the existing date format: follow the browser, 12 hour, or 24 hour. Pinning the date
  format previously left the clock to the browser's locale, so choosing `DD/MM/YYYY` on a US
  locale produced `22/08/2026 1:45:00 PM`, a European date beside an American clock in the same
  string. The date format description no longer claims to cover times, because it never did.
  Also available as `DISPLAY__TIME_FORMAT`. Requested in #247.

- **Every identity-writing pipeline now speaks the same canonical language.** Video refinements
  shadow-resolve their winning output through the catalogue before replacing a primary
  identification, with a guard so a queued result applied after a model switch is never
  attributed to the wrong artifact. Manual observations attach canonical identity only when the
  chosen name resolves to exactly one catalogue species, and carry no artifact provenance because
  a manual identity is human-asserted. Historical backfill imports already resolve through the
  shared save path.

- **Existing detection history gains canonical identity where it is certain.** A conservative
  backfill runs detached at startup: a row whose recorded scientific name resolves to exactly one
  catalogue identity (a concept or a recorded synonym) gains a `species_id`; an ambiguous name, a
  name no held source carries, or a row without a scientific name stays exactly as it is and is
  counted. Nothing else is written — name snapshots, artifact provenance, and already-assigned
  identities are never touched, re-running is a no-op, and the outcome is reported in the Health
  payload beside the shadow statistics.

- **New detections now carry canonical catalogue identity, shadow-verified.** Phase 3 of the
  versioned species catalogue begins: every live classification records which model artifact
  (by checksum) and output index produced it, and gains an opaque `species_id` only when the
  catalogue and the existing label path agree on the identity — a recorded synonym counts as the
  same bird. Disagreements are counted and surfaced in the Health payload's shadow statistics
  and withheld from history rather than persisted; a missing catalogue or unregistered model
  degrades to exactly the pre-catalogue behaviour. The three new detection columns arrive by a
  reversible migration and the historical name snapshots are untouched.

- **Settings > Health now reports the species catalogue honestly, in every language.** The Naming
  Sources card shows whether a catalogue is present, how many species it holds, and states in
  plain words how many model output classes still have no catalogue identity and keep their
  original label text, so a number is never left to explain itself. Behind it, a new status
  service reports the active catalogue release, per-artifact mapping coverage, and an activation
  check that resolves a model checksum directly against the catalogue and verifies the output
  tensor width, with `unregistered`, `incomplete_mapping`, and `width_mismatch` verdicts. The
  check is advisory until label-file authority is retired before 3.0, because several supported
  models still carry honestly-unresolved classes.

- **Every supported classifier's outputs are now mapped in the catalogue by model checksum.** A
  deterministic compiler resolves each output index of every registry artifact through the seed
  catalogue by its declared label grammar: 21,650 of 23,332 indices resolve to canonical species
  identities (an apostrophe-insensitive match recovered most of the measured European shortfall,
  and taxonomy synonyms like iNat21's *Bufotes balearicus* land on their accepted identity),
  `background` and `Unknown` are declared class kinds, and 1,679 unresolved indices remain visible
  gaps rather than guesses ([coverage report](docs/reviews/2026-08-20-model-output-mapping-coverage.md)).
  The committed mapping record ties to the registry by regression test, the seed build folds it
  into `model_artifacts` and `model_output_taxa`, and release imports carry mappings with the
  artifact checksum owning its mapping set.

- **The species catalogue now knows the 8,514 non-bird classes the wildlife models can emit.**
  Their scientific names are resolved against the pinned Catalogue of Life COL26.7 release
  (admitted through the provenance gate, with the export digest now recorded in the source
  manifest): 7,536 exact accepted matches, 342 resolved through unambiguous synonyms with the
  label text kept as an alias, 12 taxonomy lumps sharing one identity, and 636 unresolved classes
  recorded explicitly rather than guessed
  ([report](docs/reviews/2026-08-20-col-nonbird-mapping-report.md)). The committed identity
  artifact folds into the seed build, so a fresh installation's catalogue covers birds and
  non-birds alike, and release imports carry aliases with the same never-guess semantics.

- **Catalogue releases can now be imported transactionally, and rolled back.** A built release
  bundle is validated (schema revision, exactly one release row, recorded content digest recomputed
  in canonical order, foreign-key integrity) and then staged and activated inside a single
  transaction against the live catalogue; interruption at any point leaves the previous release
  active with no partial rows. Species identity is stable across releases — a taxon already known
  through a provider concept keeps its `species_id`, identities are never deleted, and names from
  every release coexist with their provenance — so rolling back to a retired release is one
  reversible state change. Owner overrides are never touched, and re-importing the same bundle is
  a no-op.

- **A fresh installation now starts with a complete species catalogue.** The image builds a
  deterministic seed release of `/data/species_catalog.db` from the committed IOC reference
  (11,276 species with their translated names, admitted through the source provenance gate), and
  first start copies it into `/data` atomically. An initialisation marker distinguishes a genuinely
  fresh install from a catalogue that has gone missing: a lost catalogue may have held owner
  enrichments, so it is reported and left for the owner instead of being silently replaced by the
  seed. A seed that fails its recorded digest is refused, and none of this can block startup.

- **The species catalogue database now has its own versioned schema.** Phase 1 groundwork for the
  versioned species catalogue: a dedicated, single-head Alembic stream
  (`backend/alembic_catalog.ini`, `backend/migrations_catalog/`) creates `/data/species_catalog.db`
  with the full designed schema — opaque species identity with synonym links, provider taxon
  concepts, RFC 5646 translated names, fail-closed aliases, checksum-keyed model artifacts, the
  output-index mapping with declared class kinds, transactional release records (at most one
  active), and owner name overrides that survive refreshes. Constraints live in the schema, the
  stream is reversible and idempotent, and CI now smokes it and enforces one head per stream
  alongside the detections database.

- **The species catalogue's sources are now a frozen, machine-checked contract.** Phase 0 of the
  versioned species catalogue: `backend/app/assets/species_sources.json` pins every source species
  data may come from — the IOC World Bird List 14.2 already bundled, Catalogue of Life COL26.7
  (DOI 10.48580/dgyhw) for canonical taxonomy, the eBird 2025 taxonomy as the runtime crosswalk,
  and an explicit refusal to redistribute iNaturalist data — each with its licence, citation, and
  redistribution decision. The reference builder now refuses a source outside that manifest or an
  input file that is not the pinned release. A generated inventory
  (`docs/reviews/2026-08-19-species-catalogue-phase0-inventory.md`) covers 100% of supported model
  artifact checksums with their label grammar and measured name resolution, and a regression test
  keeps it current with the registry.

- **Legacy Intel GPU compute support for Gen8, Gen9, and Gen11 hardware.** The `full` and `intel`
  images now include Intel's pinned `legacy1` OpenCL and Level Zero packages alongside the modern
  driver stack, restoring OpenVINO discovery on hardware such as Coffee Lake. Every downloaded
  package is checksum-verified, and the install retains the current `libigdgmm12` instead of
  downgrading a shared modern-driver dependency
  ([#177](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/pull/177)).

- **Bird names can now be in your language without the internet too.** The bundled reference ships
  English, so a locale you have already pulled from eBird is kept beside the database and used when
  nothing is reachable. It is fetched in one request per language rather than one per species, and a
  name eBird returns unchanged from English is not recorded as a translation.

- **Bird names now work offline, in your language, with no account.** The bundled species reference
  is now the IOC World Bird List: 11,276 species with names in all eight non-English languages the
  app presents, redistributed under CC BY 3.0. Italian goes from almost nothing to 90% and Chinese
  to complete, the European models resolve about 90% of their species locally instead of a third,
  and an eBird key is no longer needed for any of it. eBird remains as an enhancement for species
  the list does not carry.

- **A newly installed model can name birds offline straight away.** The naming maps were built once
  at start, so on a fresh install, where nothing is downloaded yet, a model chosen in the setup
  wizard had no local names until the next restart. Installing a model now rebuilds them, and
  changing your eBird key or language now refetches the local names for it.

- **The European bird models can now name most of what they detect offline.** Their labels are
  common names, so nothing could be derived from the file itself and they resolved barely a third of
  their species locally. Each label is now matched to a scientific name once, against the bundled
  reference and then eBird, taking `flexivit_il_all` and `eu_medium_focalnet_b` to about 79%.

- **Settings > Health now says where bird names come from.** A new Naming Sources card reports how
  many species can be named without the network, which languages are held locally, and whether any
  model's label file has stopped matching the checksum it was published with. A changed label file
  names every detection from it wrongly, and that was previously visible only in a log line.

- **Model label files are now checked against the checksum they were published with.** They were
  verified once at download and never again, so a label file altered afterwards was read as
  authoritative and every detection classified against it was recorded under the wrong species. The
  verdict appears in classifier status, and a file that no longer matches is not used to build the
  species mapping.

- **The bundled species reference is checked before it is trusted.** It ships with a recorded
  checksum and is refused if it does not match, because a reference altered on disk would write
  wrong species names into your history. Regenerating it produces a byte-identical file, so the
  checksum can be verified rather than taken on faith.

- **Bird names now resolve without the internet where we can ship them.** A bundled species
  reference covering 964 species answers when iNaturalist cannot, so an offline install, or one
  riding out a provider outage, still names the bird instead of showing a bare label. iNaturalist
  still answers first when it is reachable, so nothing loses the taxon identity enrichment depends
  on.

- **Diagnostics bundles now say how your clips are packaged.** Safari refuses HEVC tagged `hev1` in
  a video element while QuickTime plays it happily, so "the download opens fine" never settled
  whether the packaging was the problem. A bundle now reports the sample format of a recent clip and
  whether Safari will accept it, read straight from the container without needing ffmpeg in the
  image. There is a new troubleshooting page covering the fix and the two things about it that are
  easy to miss ([#167](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/167)).

- **The Health page now says how the feeder is doing in colour, not just in a badge.** The status
  card takes the verdict itself: green when everything is healthy, amber when something is waiting on
  you, red on a failure, and slate for a state that has not been measured. Counts that described the
  diagnostics export rather than the feeder have moved out of the reading, and the export itself is a
  compact panel behind a disclosure instead of a two-column library.

- **The Health page opens with what your feeder actually did.** Visits it recorded and frames it
  filtered out now share one thread, in the order they happened, rendered by the same `FieldLog`
  timeline the dashboard uses rather than a second idiom. Every figure on the page describes one
  window, measured from when the instance started, and each filtered frame carries its picture on
  hover or keyboard focus, degrading to a placeholder once Frigate has rotated it away. Subsystem
  cards keep all of their detail behind a disclosure below.

### Changed

- **The media integrity scan is named for what it does.** Its settings were `auto_purge_missing_clips`
  and `auto_purge_missing_snapshots`, but with the default `mark_missing` behaviour they purge
  nothing, they mark. An owner who wants their history marked was unlikely to tick a box labelled
  purge, so the setting that would have kept `frigate_status` honest was the one they were correctly
  avoiding. They are now `media_integrity_scan_enabled` and `media_integrity_scan_media`, with
  `media_integrity_scan_interval_hours` and `media_integrity_scan_batch_size` alongside. The old keys
  keep working and are still reported, and an install that enabled only the clip scan keeps getting
  only the clip scan: collapsing both flags into one switch would quietly widen what counts as
  missing, and on `delete` that widens what gets removed.


- **A species you have renamed is now recorded in the species catalogue, against the species rather
  than against a spelling of its name.** A rename is the one piece of naming an owner authored, and
  it lived in `taxonomy_cache` beside columns that are a cache of provider answers and can be
  refetched at will. It was keyed on a scientific name, so a taxon renamed upstream lost the name
  its owner had given it. The catalogue has held an override table since its first migration, and
  the shared naming rule already prefers it over every other source, but nothing ever wrote to it,
  which is why that precedence had to be written out again wherever a name was chosen. Renames now
  go to the catalogue, keyed on the species, and existing ones are carried over on startup. The
  copy in the detection database is still written and still read, because the pre-3.0 name-recovery
  paths consult it; the catalogue is the store of record. The migration only fills gaps, so a name
  you have since changed or cleared is never resurrected by a later startup, and a rename whose
  name resolves to no single catalogue species is counted and left where it is rather than attached
  to a guess. Owner diagnostics report how many renames the catalogue holds.

- **Removed a second, name-keyed way of reading the daily rollup that nothing used.** Species
  aggregation moved to the catalogue's stable identity, and the leaderboard and its trends now
  group on one shared key. The rollup reader that predated it stayed behind: 128 lines that grouped
  by display name, kept compiling, and kept a branch for a schema no migrated database has. Nothing
  in the application called it; it survived only because three tests used it to check that rollups
  had been written. Those tests now read the rollup table directly, which is what they were
  actually asking, so the behaviour stays covered and the duplicate reader goes.

- **A model's labels are read from the catalogue rather than its label file.** `labels.txt` is
  verified when a model is downloaded and never again, so every inference since has trusted
  whatever is on disk. The catalogue holds a row per output index carrying the same label,
  compiled from a file that was proven at install time, so that is where the labels now come from.
  It is used only when the catalogue holds a complete, contiguous set matching the model's declared
  output width: a short mapping would truncate a model's classes and a gap would shift every label
  after it onto the wrong class, so both are refused and the file is read instead. A model the
  catalogue does not know, or a catalogue that is absent or unreadable, behaves exactly as before.
  Verified against a live install: the catalogue reproduces all ten installed label files byte for
  byte, 34,746 labels in total.

- **Every model output is now recorded, including the ones nothing could identify.** An output whose
  species could not be resolved was skipped entirely, so for 707 of a 10,000-class model's outputs
  the catalogue held nothing at all, not even the label the model uses. That is what kept
  `labels.txt` load-bearing at runtime. Those rows now exist, carrying the label and an explicit
  `unknown` class. Coverage counts identified outputs rather than rows, so a model is not called
  complete merely because every index has a row: the reported figures are unchanged, except that
  two models drop by one apiece where an output explicitly declared `unknown` had been counted as
  mapped. An unknown output also reads as an unresolved gap rather than a non-species class, since
  "we cannot identify this" and "this is not a species" are different claims.

- **The daily rollup is keyed on catalogue identity like everything else.** It was the one place
  the grouping key is stored rather than recomputed, and it forms half the primary key, so it had
  been pinned to the old format to avoid a table holding two formats either side of an upgrade.
  Rebuilding it was never an option: on a real install 29 rollup rows covering 97 detections
  predate the oldest surviving detection, so the rollup is the only record of them. The keys are
  now rewritten in place, with identity resolved from detection history rather than the catalogue
  so the migration stays inside one database, and only where history is unanimous: a row matching
  more than one identity keeps a text key rather than being assigned a guess. Verified against
  that install, 193 rows and 843 detections before and after, 150 rows gaining an identity, and
  the 29 irreplaceable rows untouched.

- **Species are named from the catalogue rather than from whichever detection sorted last.**
  Grouping already keyed on catalogue identity, but the name shown for a group was still taken
  from one of its rows, so a taxon recorded under two names was counted once and then labelled
  arbitrarily. One precedence rule now decides, at read time and in one place: an owner's own
  rename first, then the catalogue's curated name for the reader's language, then English, then
  the scientific name, and only then whatever the detection already carried. Nothing is written
  back into a detection's identity, because a name in a language is a rendering and not a fact
  about the bird. On a real install this changed 3 of 42 species, each toward the IOC spelling:
  "Eurasian Blackbird" to "Common Blackbird", "Common Wood-Pigeon" to "Common Wood Pigeon", and
  "Gray-headed" to "Grey-headed". It also brings the Italian and Chinese names that the previous
  sources largely did not carry.

- **Species are counted by catalogue identity rather than by name text.** Phase 4 of the versioned
  species catalogue begins. A scientific name is not stable: when a taxon is split, lumped or
  synonymised, `Parus caeruleus` and `Cyanistes caeruleus` become two different birds to anything
  keying on the text, so a leaderboard divides and a species page shows half its sightings with
  nothing to warn anyone. Grouping now prefers the catalogue's opaque `species_id`, which does not
  move when a name does, and keeps the existing taxon and name keys underneath so a detection the
  catalogue cannot identify groups exactly as it did before. Each source is namespaced, because
  `species_id` and `taxa_id` are integers from different databases with overlapping ranges and
  would otherwise merge unrelated species. Verified against a year of real detections: the same 42
  groups before and after, with no group split and none merged. The daily rollup keeps writing
  the key format already on disk, because it persists that key and the table holds aggregate
  history whose detections no longer exist; migrating it is a separate step.

- **NumPy 2 is now supported, and the numeric contract behind it is tested.** The dependency cap
  moved from `numpy<2.0.0` to `numpy<3.0.0`, which takes the container from NumPy 1.26 to 2.x. A
  major NumPy bump can break two things quietly: the binary interface every compiled extension
  links against, and NEP 50 value-based casting, which decides whether `float32` arithmetic stays
  `float32`. Neither was covered, because the test suite mocks every inference runtime. Both are
  now covered by a contract test that runs the classifier's real probability normalisation,
  softmax, preprocessing branches and quantisation path, and exercises OpenCV across the array
  boundary. Verified byte-identical between 1.26.4 and 2.5.2 before the cap was raised.

- **eBird distances now follow your chosen unit system.** The notable-nearby scope, the species and
  detection sighting panels, and the eBird radius field render kilometres for Metric and miles for
  Imperial and British, instead of always printing km. The radius is still stored and sent to eBird
  in kilometres because that is what its API accepts, so switching units never rewrites a saved
  search radius. The unit preference is now labelled **Display Units** rather than Weather Units,
  since it no longer covers weather alone, and a public dashboard reports the radius the owner
  actually configured instead of assuming 25 km
  ([#207](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/207)).

- **Alternative frame previews now use their retained full-resolution images.** The compact 240px
  JPEGs remain limited to the filmstrip, while selecting a frame or comparing its full-frame peer
  loads the authenticated full-size candidate instead of stretching a thumbnail across the modal.

- **Finished jobs now remain newest-first before and after a browser refresh.** Active work keeps
  its queue-admission position while progress arrives, but a completion or failure is placed once
  at its terminal time instead of temporarily inheriting the older job-start time.

- **The Explorer species facet now includes every recorded species.** The desktop list uses the
  remaining viewport height and scrolls only when the complete set is taller than that space;
  smaller filter panels stay bounded and searchable ([#197](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/197)).

- **Manual identifications no longer show stale automatic-analysis warnings.** The earlier video
  evidence remains stored for diagnostics, but once an owner identifies the species the detection
  view stops presenting an inconclusive model run as if it still describes the current result.

- **Live work now stays put while it progresses.** Full-visit and best-frame jobs retain one
  timestamp from queue admission through execution, queued video work keeps that timestamp when a
  worker starts, and the browser reconciles polling with fresher live progress without moving a row
  or running a bar backwards. Work lanes, including taxonomy enrichment, use a fixed operational
  order; the job manager, combined notification timeline and global progress bar use short,
  reduced-motion-safe transform animations instead of long layout-driven width transitions.

- **Desktop snapshot choices remain selectable at the edge of the filmstrip.** The overflow fade
  is now a separate pointer-transparent layer instead of a mask on the interactive scroller. The
  selected frame uses a subtle lift, scale and shadow rather than a persistent blue outline.

- **Detection media controls no longer cover the bird name or snapshot choices on phones.** The
  title, favourite, playback and full-visit actions, and snapshot rail now form one ordered footer
  that wraps upward as a unit. Full-visit readiness is part of the play action instead of looking
  like a second play button, while the crop/full-frame comparison remains isolated at the top.

- **Detection frame choice now happens in the photograph itself.** The old full-screen crop/frame
  picker is gone. Owners can preview only genuinely retained Frigate frames from the filmstrip,
  compare them against the saved crop or full frame, then explicitly save or cancel. The strip keeps
  its edge fade, 44px controls and unsaved-state label on phones, while media actions share one
  predictable lane instead of overlapping the close control or one another.

- **Notifications and finished-job history no longer grow into an endless page.** Both views show
  20 rows at a time with 10, 20 and 50-row choices, bounded previous/next navigation on phones and
  full page controls on wider screens. Active work remains unpaginated, filters return to page one,
  and a page is clamped automatically when live history shrinks. The Job manager route now opens the
  manager rather than silently rendering the notification timeline again.

- **The detection view says what it identified above the name, not above the photograph.** The
  label sat over a row that opens with a circular reference photo, so it read as a caption for the
  picture rather than for the record. The person glyph beside it is gone: it only restated the words.

- **The crop and full-frame switch no longer collides with the favourite action on phones.** The
  view switch keeps its recovery path for tightly cropped detections, while a dedicated action lane
  gives both controls full-size touch targets without overlap.

- **The options strip no longer shows a native scrollbar** across the image gradient. The bar is
  hidden and a generous trailing-edge fade makes additional frames clear, but only while the strip
  actually overflows, so a strip that fits is not clipped for decoration.

- **The video notice stops nesting a card inside a card.** The notice is already tinted and
  bordered; its technical details added another border and background inside that, and the evidence
  list drew its own rules inside that again. One hairline separates them now.

- **The species reference and nearby sightings are part of the record**, not folded behind a
  disclosure that had to be opened every time.

- **The detection id opens as a little terminal.** The disclosure you click is the window chrome
  itself, and the id is printed as command output with a blinking caret. The window furniture
  follows the viewer's own platform, inside and out: traffic lights over a dark shell on macOS, a
  bevelled Windows 95 title bar over a black DOS box on Windows, and a GNOME close button over
  Ubuntu's aubergine with its green bash prompt on Linux. The caret stops under
  `prefers-reduced-motion`.

- **The species info button has padding.** It carried no padding class at all, so for a guest, whose
  sibling actions are hidden, it collapsed to the height of its own text.

- **The Explorer loses two sets of horizontal rules.** The timeline was wrapped in a line above and
  below, putting one directly above the first row of detections, and the pagination was wrapped the
  same way. Against a grid of cards that already carry strong edges, those read as lines drawn across
  the page rather than as structure. Both are separated by space now.

- **Mobile species tagging and notifications no longer hide controls.** The species picker follows
  the browser's visible viewport when an on-screen keyboard opens, keeps its results scrollable in
  short and landscape layouts, and exposes proper dialog and field semantics. Phone notifications
  now use a safe-area-aware lane beneath the detection close control, which remains anchored while
  detection content scrolls or the device rotates. Desktop notification placement stays unchanged.

- **The notification view is owner only.** Every job, error and process event was already hidden
  from guests, so a guest was left with a page that could never hold anything.

- **Pages no longer sit narrower than the header above them.** The page header renders only for
  signed-in owners, at the shell width, while About and the notification view constrained themselves
  to a narrower column. For an owner that read as a broken second header with mismatched edges. Both
  now take the shell width, and About drops the eyebrow that repeated the header's own title.

- **Notifications lead with the capture, like the field log.** A detection whose event is known
  shows its photograph rather than an abstract badge, in a fixed box with a placeholder underneath so
  a missing image cannot shift the row. Every other kind gets an icon for what it is: a warning for a
  failure, a clock for a job in flight, a tick for one that finished, a download for an update, a
  bird for a detection with no capture, a bell for anything else.

- **The timeline rail is drawn correctly.** Its marker was offset against the list border by hand,
  which left the dot 1.5px off the line and hanging outside the box; and because the rail column was
  a grid item, its box stopped at the row padding and the line broke between every entry. Rail and
  marker now share one centred column, the line runs unbroken, and it starts and stops at the outer
  dots instead of dangling past them.

- **The page is the width of a reading surface**, matching About, rather than stretching short rows
  across the full shell.

- **The notification view is one timeline instead of two tabs.** A job that failed is the most
  urgent thing this app can say, and it was filed under a different tab from notifications, one click
  from the place people look. Jobs, errors, birds and updates now share a single chronological river
  grouped into Now, Earlier today, Yesterday and Older, filtered by chips that state their size
  before they are applied. The job manager stays reachable for the controls a timeline cannot carry.

- **The timeline reads real job status.** Active and recent jobs from both local progress and the
  authoritative server snapshot are merged with matching notifications, so failed jobs actually
  appear under Errors without duplicate progress rows. Calendar grouping also follows local-day
  boundaries across daylight-saving changes.

- **Amber went back to meaning one thing.** Progress bars ran a gradient from the attention colour
  through brand into sky, spending the one colour reserved for "this needs a person" on the thing you
  can safely ignore. A job in flight is brand blue; only a failure is amber.

- **Opening a notification is a real control.** It was a paragraph styled to look like an action,
  which could not be focused or clicked.

- **Owner-only filters are hidden rather than shown returning zero**, and a filter left selected as
  access changes falls back instead of stranding a guest on an empty list.

- **The empty page says what will fill it** and offers the field log, rather than reporting that it
  holds nothing across an otherwise blank screen.

- **Update notifications now converge within minutes instead of potentially remaining stale for
  half a day.** The telemetry version endpoint reads CI's promoted D1 row without an isolate-local
  stale copy, the backend uses a bounded fifteen-minute success cache with a five-minute failure retry,
  and browser/proxy caching is disabled for the instance status response. The shared UI store now
  retries failed checks and refreshes while visible, on navigation, and after returning to the tab;
  version-keyed dismissals remain honoured.

- **Anonymous telemetry now has an explicit Free-tier and privacy boundary.** D1 schema updates use
  ordered, non-destructive migrations; new heartbeats retain only a hashed installation identity;
  exact health replays no longer spend the daily write budget; scheduled bounded retention removes
  stale history and legacy raw identifiers; and disabling both telemetry options requests deletion
  before rotating the local identity. Public telemetry hides cohorts below three installations and
  computes selected-window health signals from accepted batches rather than lifetime counters.
  Workers Logs are sampled at 10%, tracing remains off, and the 40,000-unit application write cap
  preserves headroom beneath Cloudflare's Free-plan D1 limits.

- **Detection details and dashboard:** On phones, the favourite action no longer covers the Best crop /
  Full frame switch. Location-level eBird notable reports now live beneath the dashboard Field log
  instead of appearing on every detection, with honest disabled, loading, empty, error, and scoped
  result states.

- **About:** The owner instance card now stays within the phone viewport when the issue-report
  fingerprint contains a long model identifier. The availability strip shrinks with its card,
  while the fingerprint wraps above a full-width Copy action on narrow screens.

- **Dependencies:** Reviewed and consolidated the outstanding runtime, UI, telemetry Worker, and
  workflow dependency updates against current `dev`. The OpenVINO floor is consistent across both
  Intel-capable image flavours, CPU ONNX Runtime 1.28 is covered across CPU/Intel/ARM64 paths while
  the CUDA compatibility ceiling remains unchanged, and the markdown-it 15 migration preserves
  existing bare-domain links while using its bundled TypeScript declarations. The telemetry test
  toolchain also overrides its vulnerable transitive Undici range to the patched 7.29 release.

- **Ten more bird facts in the footer ticker**, weighted towards birds that turn up at feeders.
  Broad claims were narrowed to the species, measurement or observation the research supports,
  including chickadee cache recovery after 28 days and the British record of 61 wrens roosting
  together.

- **Corrected several bird myths and overstatements.** Woodpecker skulls work as stiff hammers, not
  shock absorbers; geese have serrated bills rather than teeth; penguins use pebbles as nest
  material rather than marriage proposals; and flocking starlings respond to around seven nearby
  neighbours rather than tracking exactly seven birds.

- **The footer signature drops the sentiment.** "Built with AI assistance for the love of bird
  watching" becomes "Built with AI assistance, and a lot of trial and error", and the string moves
  from `about.built_with_ai` to `footer.built_with_ai`, which is where it is actually used.

- **The footer ticker is stable and safe on narrow screens.** Its mobile layout reserves enough
  room for the bundled translations, skips missing or single-item fact lists safely, clears both
  timers on teardown, and changes facts without fading when reduced motion is requested.

- **The About page speaks in the first person again.** The project description had been written
  as third-party marketing copy about the author ("YA-WAMF is a personal project started to
  experiment with AI-assisted coding"), which is the README's own sentence with the "I" removed,
  and it read like a brochure. It now matches the README's voice. "How It Works" loses its title
  case, the credits line about AI assistants matches the grammar of the lines around it, and the
  Flaticon credit is no longer punctuated with a stray hyphen.

- **The pipeline shows which way the data moves.** A soft pulse sweeps each step in turn, in the
  order a detection actually travels, with the border blooming as it passes. One sweep per nine
  seconds and then a rest, so the page is still while you read it. Off entirely under
  `prefers-reduced-motion`.

- **Steps that were never probed say so.** MQTT and the database had no status chip at all while
  every neighbour had one, which left the row looking ragged and the gap looking like a fault.
  Both now read "not checked", which is the honest label for a step with no health endpoint.

- **The availability strip now explains its state.** It keeps a stable footprint while its request
  loads or cannot be read, and distinguishes those states from a successful window with no measured
  history. It also labels which end is now and shows the availability percentage returned by the API.

- **A step that cannot be read no longer says "unknown" twice**, once in the chip and again in the
  detail line directly beneath it. The detail line now says there is no reading from here.

- **The external link arrows in Reference and thanks** were a bare "↗" character sized by the
  display font, which rendered them far larger than their labels. They are a properly sized icon now.

- **The leaderboard opens with the bird, not a repeat of the table.** The most detected species of
  the selected period is shown through representative visits from your feeder, captioned "Most
  detected this month" and following the Day, Week, Month and Total control. Simultaneous visits on
  different cameras stay distinct, while consecutive frames from one visit contribute only their
  clearest photograph. Where more photographs exist than tiles, they cycle slowly; a single
  photograph is shown as one frame rather than a grid with gaps. Broken snapshots disappear without
  leaving a blank tile, and every transition stops for anyone who prefers reduced motion. Heard-only
  leaders use the ranking instead because an audio detection cannot provide a feeder photograph.

- **The rebuilt UI now carries its evidence and privacy boundaries end to end.** Explorer facet
  counts use the same history window as the guest event list, clicking a frame in a visit opens
  that frame, and the review queue only offers a crop/full-frame comparison when both images come
  from the same clip moment. BirdNET failures are shown as unavailable rather than zero activity,
  audio-only periods remain visible, thumbnail controls meet the touch-target standard, and custom
  date inputs have distinct accessible names.

- **The classifier's status notice stops competing with the identification.** "Identification
  unchanged" and its error details were the second thing read on the panel, above the facts. The
  notice is now a quieter note below them, where an explanation belongs, and the caption over the
  photograph gained a deeper scrim so it stays legible now the image fills its panel.

- **The detection actions say what they do.** "Manual Tag" is now "Pick a different species", and a
  detection the model named can be accepted outright with "Confirm Coal Tit", which marks it as
  human-verified in one press instead of reopening a species picker to choose the name it already
  has. Confirmation applies the server's canonical names, preserves an existing behaviour analysis
  when the identification did not change, and reports confirmation rather than reclassification.
  The action is not offered for detections already confirmed, or for ones with no species to confirm.

- **The detection view shows the evidence this install actually has.** Ranked snapshot options run
  along the bottom of the photograph for owners and open with the chosen option selected. They are
  labelled as snapshot options rather than as the frames that produced the identification. Each fact
  row carries an icon, and the identification header states whether the name came from the model or
  from you. BirdNET reports a late match, loading, unavailable and measured no-match states honestly;
  a disabled integration has no row. Frigate's percentage is labelled as a bird-detection score, not
  species agreement.

- **Detection details leads with the detection.** The species text, the eBird map and the notable
  nearby list, which together were the largest thing on the panel and were about other people's
  sightings, now sit behind one disclosure. The media panel fills its column when the same moment has
  a full-frame counterpart; otherwise it preserves the complete stored image rather than cropping it
  without an escape hatch. Reference photographs retain their footprint when the provider image fails.

- **Explorer replaces five rows of controls with a filter bar and counted facets.** Three stacked
  selects, three buttons, a page-size picker and a pagination row above the grid are now a single
  line stating the result count, with applied filters shown as removable tokens and the rest behind
  a Filters button that opens only when wanted. On a phone this removed roughly 1,290 pixels of
  chrome that sat between opening the page and seeing the first photograph.

- **Every Explorer filter states how many results it would return.** `GET /api/events/filters` now
  reports a detection count per species, per camera, and for favourites, audio matches and video
  analysed, so an option that would return nothing says so before it is chosen. Species counts are
  taken over the same canonical grouping the options are built from, so name variants of one species
  count once.

- **The dashboard is now a field desk: one chronological log of the day with the outstanding work
  docked beside it.** Repeat frames of the same bird on the same camera within ten minutes fold
  into a single visit row showing the clearest frame and the best score, so one blackbird landing
  once no longer prints four cards. The full-height latest-detection hero and the four-metric
  overview ribbon are replaced by a compact day bar (visits, species, unresolved, calls heard,
  cross-confirmed) and a **Needs your call** queue listing detections that fell below the naming
  threshold, oldest first, with Identify available inline on the row. New context cards cover
  per-camera visit counts with online status, an audio-versus-camera reconciliation that is honest
  when the two sensors never corroborate each other, and the temperature range visits happened in.
  The day bar, log, queue and cards all describe the same 24-hour window, so the numbers cannot
  contradict one another.

- **Small captures now open on hover and on keyboard focus.** Any thumbnail in the log expands to
  a preview panel with the full frame, score, camera, time and conditions, modelled on the existing
  header camera popover: it stays open while the pointer travels into it, dismisses with Escape,
  reuses the thumbnail already fetched rather than a second request, and honours reduced-motion.

- **Adding an observation now shows the evidence at the size you need to judge it.** The review
  step is media-led: the frame takes the larger half of the screen, and when the classifier scored
  a crop you can switch between that exact input and your original upload to tell a bad crop from
  a bad classification. The model, provider, scored input and original filename are listed as
  evidence rather than left implied by a single badge, and the confirm button names the species
  it is about to add instead of saying "Add observation".

- **The About page now shows what this instance is actually doing.** The eight-step description
  of the pipeline is replaced by the same seven steps annotated with live state: cameras online,
  which classifier is loaded and on which provider, whether BirdNET-Go correlation and
  notifications are configured, and whether the browser is receiving live updates. A step whose
  status cannot be read says "unknown" rather than claiming to be healthy, and steps with no
  status source (the broker, the database) say "not checked". Two new columns state what is
  stored in each table and which outbound calls are enabled, so the privacy answer lives on the
  page rather than across three documents.

- **The About page is now the page, not a brochure.** The eighteen-item feature grid, the
  technology-stack card, the jump-to nav and the separate resources card are gone. What remains is
  what the page is for: what this is, how it works with live state on every step, what it stores
  and sends, the build detail to quote in an issue report, and the credits. The feature list stays
  documented in the readme and docs.

- **Adding an observation gives the evidence the room.** The gradient intro banner and the 16rem
  step rail are replaced by a slim bar carrying the filename, the flow status and Start over, so
  the frame and the candidate list get the width instead of the chrome.

- **"Work through the queue" now opens a walk-through instead of sending you to Explorer.** A
  distinct full-screen flow takes the unresolved detections one at a time: the frame at full size
  with its time, camera, score and conditions, and a decision rail offering the species this feeder
  actually sees, most frequent first, rather than the alphabetical head of an eleven thousand label
  list. Each item can be identified, hidden as not a bird, skipped for later, or opened in full. It
  states position and what is left throughout, and closes on an honest summary of what was decided
  and what was skipped. Where a snapshot scan has already found the crop the classifier scored,
  the walk-through opens on that crop with a Best crop / Full frame toggle, since a wide feeder
  shot rarely settles what a low-confidence blur is. Detections without a stored crop say so
  instead of pretending the full frame is one.

- **About shows how long this instance has been running.** The readiness probe already records
  when the process started, so "This instance" now states uptime and the time it started, with no
  new endpoint. The colophon is no longer boxed in a card, since it reads as the page opening
  rather than as one panel among several.

- **Uptime is now recorded, so About can show it honestly.** The application writes a heartbeat
  every five minutes to a new `health_samples` table, and `GET /api/stats/uptime` turns those rows
  into an availability window. About draws the last 24 hours as a strip and names the longest gap,
  for example "47 minutes missing at 05:40". A bucket with no heartbeat is reported as down, and a
  bucket from before the first heartbeat ever recorded is reported as unknown rather than as an
  outage, so a fresh install does not claim a day of downtime. Heartbeats are pruned after seven
  days.

- **Dashboard and About polish against the agreed designs.** The field log now draws a spine
  behind the state dots, so the day reads as one thread rather than a stack of unrelated rows, and
  it says how many earlier visits are not shown instead of stopping silently at twelve. Camera rows
  keep the count and its unit together and carry the last visit time, so a quiet camera is visibly
  quiet. About states whether the build is up to date, using the update check that already exists.

### Fixed

- **Database pool diagnostics no longer report an average above their own maximum.** The pool
  reported an average wait and hold measured over the whole life of the process, next to a maximum
  measured over the last five minutes. On any install that had been up for a while, the early slow
  waits stayed in the average long after they had aged out of the maximum, so `/health` and any
  diagnostics bundle showed an average larger than the maximum beside it. Both averages are now
  taken over the same five-minute window as the maximum, so the pair can be read together. The
  all-time high-water marks are unchanged and still reported separately.

- **Times no longer claim a precision the data does not have.** A detection read `07:38` in one
  place and `07:38:00` in another, because the formatter that pairs a date with a time asked for
  neither hour nor minute and took the locale default, which carries seconds. Twenty-four places
  showed a time that way, including the detection panel and the eBird sightings on the dashboard,
  where a second-precise timestamp on somebody else's bird report is precision nobody recorded. All
  of them now read to the minute, like every other time in the interface.

- **A single notable sighting no longer looks like a failed load.** The eBird panel lays its results
  out in two columns, so one sighting sat with half a row empty beside it. One now takes the full
  width; two or more still pair up.


- **The Explorer's list is no longer boxed in at one end and open at the other.** On a phone the
  filter bar drew a hard rule above and below itself while the pagination underneath the list drew
  none, so the same structural job — separating a bar of controls from the detections between them —
  had two different answers, and the top of the page looked fenced off. Both now separate by space.


- **Collapsible sections now tell you whether they are open.** Reported as inconsistent collapse
  behaviour: "it is not clear when it is collapsed and where not, also it is not clear what is in the
  section" (#259). Three of them gave no open or closed signal at all — the subsystem detail and the
  diagnostics export on the Errors page carried a `+` that never became a `-`, and the OpenVINO
  compile error on Detection settings had nothing. Six sat under the touch-target floor and three
  gave a keyboard user no focus indicator, the same gap that #266 turned up elsewhere. All of them
  now carry a chevron that turns when the section opens, clear the touch floor, and show focus. The
  OpenVINO one also stops being the only untranslated label on that page.

  They are deliberately not converged onto one component. A terminal panel and an inline "show
  technical details" link are different things and should look it; what they owe the reader is the
  same three signals, and that is now written down in the layout standard and held by a test over
  every native disclosure in the app.


- **The two percentages on a detection now say what each one measures.** A detection panel shows how
  sure the camera was that it saw a bird at all, and how sure the classifier is about which species.
  They measure different things and will rarely agree, but only one of them was labelled, and it was
  labelled "Frigate bird score" — the name of a product a viewer has no reason to know, where every
  other fact beside it says something plain like "Seen" or "Heard nearby" (#269). It now reads
  "Spotted as a bird", with an explanation on hover of what it is and why it differs from the species
  match. The species score, previously a bare percentage next to the word "confident" with no noun
  saying confident of what, is now named too. Translated into all nine languages, and the retired
  "FRIGATE: n%" string that nothing rendered any more is gone.


- **A detection card now keeps its time and its confidence together.** The score sat alone in the
  opposite corner from the time, one type size larger, so the two facts a card states about a
  sighting were diagonally apart at two different weights and the score read like a control rather
  than a reading (#267). They now sit side by side at the bottom of the image, the same shape and
  the same size, leaving the top corners to the status flags. The time chip also moves off an
  arbitrary `10px` onto the constrained type scale, which is what made the difference so visible.
  The row wraps rather than overflowing when a card is narrow enough to carry a play control too.


- **Two controls now show a keyboard user that they have reached them.** Reported as a live feed
  button that did nothing (#266). It was not a button: it was a status pill, styled enough like one
  to invite a click, and the rebuilt dashboard had already replaced it. What the reporter said next
  was the useful part, that it is not always clear what is clickable and what is not, and auditing
  that against the current interface found the sharper version of the same problem. The date-range
  options in the setup wizard hide their radio for styling and put the appearance on a neighbouring
  element, so the radio's own focus outline was invisible and the styled element never received
  focus to draw one: tabbing onto them showed nothing at all. A source link in the species detail
  panel wore the badge style, which carries no focus treatment, so it fell back to the browser
  default and matched nothing else in the interface. Both now carry the same focus ring as every
  other control, which is the WCAG 2.2 AA floor the interface is held to.


- **A detection Frigate withdraws as a false positive is finally taken out of view.** The handler
  called a repository method that has never existed, so every false positive raised an
  `AttributeError` into its own `except Exception`, was logged as an ordinary cleanup failure, and
  left the detection in place. The line that clears the cached images runs first and always worked,
  so the visible result was a detection that survived with its pictures gone. This has been broken
  since the handler was written in January.

  The detection is now hidden rather than deleted. This fires automatically from an MQTT message
  with nothing in front of it, and Frigate withdrawing its claim is good grounds to stop showing a
  detection and poor grounds to destroy an owner's record of it irreversibly. Hidden detections are
  already excluded from the events list and from the daily rollups, so the result looks the same
  while staying recoverable. A detection the owner tagged themselves is left alone: that tag is
  their own judgement and outranks Frigate's. Repeated messages for one event no longer re-announce
  it, which a plain toggle would have done by putting the detection back on show.

  The whole codebase is now checked for the same class of mistake. Every `repo.<method>()` call is
  resolved against the repository class bound in that function, so a call naming a method that does
  not exist fails the suite instead of waiting to be swallowed at runtime. The audit found this one
  and nothing else.


- **Detections no longer claim Frigate still has an event it retired days ago.** `frigate_status`,
  `frigate_missing_since` and `frigate_last_error` are shown in the interface, and the
  upstream-missing behaviour is a real setting with three options, but almost nothing ever ran it.
  It was reached from the maintenance buttons, from the automatic video classifier, and from a
  scheduled scan that was off by default and, when on, read every row in the table and asked Frigate
  about each one on every cycle. On a year of history against Frigate's few days of retention that
  is tens of thousands of requests per run, nearly all of them about events that were retired months
  ago and will never come back, which is a fair reason to leave it off. So it stayed off, and the
  database drifted: on the reference deployment every one of 799 detections said `present`,
  including 44 whose events Frigate answered 404 for, and 89% had not been checked in over a week.

  The scan is now bounded and knows what it has already asked. It takes the least recently confirmed
  detections first, a thousand per run by default, every six hours; it records a check when Frigate
  confirms one, so a healthy detection stops being asked about; and it never re-asks about a
  detection already known missing, because Frigate does not un-retire an event. A large history
  works through over several runs rather than flooding Frigate in one, and Health reports how many
  are still waiting so the drain is visible.

  It does nothing at all when Frigate is unreachable. "We could not ask" must never be recorded as
  "upstream no longer has it" — on the `delete` behaviour that mistake destroys history during an
  outage the owner is probably already dealing with. A single event that fails to read is left
  alone for the same reason.

  A detection already marked missing is treated as settled: the scheduled scan will not revisit it,
  so one marked in error stays marked, and the manual scan in Settings is the way back. The manual
  scan and the scheduled one now share a maintenance slot, because they walk the same detections and
  ask the same Frigate — running both at once would double the request rate against it and put two
  writers on one row. Whichever asks second is told a scan is already running.

  The read path still does not do this work. A list endpoint must not mutate history as a side
  effect of rendering a page.


- **The interface no longer slows to a crawl, or stops loading entirely, while the server waits on
  something that is not the database.** The server keeps five database connections and serves every
  request from them. A request handler is meant to hold one only while statements are running, but
  a number of them held one for the whole handler, including the parts that wait on Frigate, on the
  weather archive, on an AI model, or on image classification. A connection carried through an AI
  analysis is a fifth of the server's capacity spent waiting on someone else's network for as long
  as that call takes. Enough of those at once and there is nothing left for anything else: the
  dashboard takes fifteen seconds, Settings takes twenty, the live-updates stream drops, and a page
  that should be instant never arrives. Reported as slow dashboards and events that would not load,
  with diagnostics showing requests queued behind the pool for as long as 17.8 seconds.

  Ten handlers now read what they need, release the connection, do the slow work, and take a
  connection again to write: AI analysis, AI chat, chart analysis, snapshot reclassification,
  wildlife classification, the species filter, the two dashboard timeline endpoints, both weather
  backfills, and the unknown-detection batch scan. Measured against a copy of a real installation,
  with twenty-four concurrent requests against the same five connections, the median request went
  from 2.3 seconds to 0.2, and the longest a request spent waiting for a connection went from 4.7
  seconds to 0.18.

  The species filter is the one most likely to have been noticed. It resolves a name for every
  species it offers, five at a time against five connections, and each species not yet cached costs
  an iNaturalist request with a ten-second timeout, all of it under a connection the handler was
  also holding. Six other read paths still resolve names under a held connection on a cache miss;
  they are listed in `ISSUES.md`, they are bounded to the first sighting of a species in a given
  language, and the pool now names them in the log and in a diagnostics bundle when it happens.

- **Concurrent reclassifications can no longer deadlock the server outright.** Reclassifying a
  detection held a connection and then called the routine that saves the result, which takes a
  second connection of its own. With as many reclassifications running at once as the pool has
  connections, every one of them held one and every one of them was waiting for one that only
  another waiting request could release. Nothing completed, nothing timed out, and the server
  stayed that way until it was restarted. The reclassification path no longer holds a connection
  while it works, so the second one is always free to take.

- **A saturated connection pool now says so, instead of hanging.** Waiting for a connection had no
  upper bound, so a request could sit behind a stalled pool indefinitely while the browser gave up
  and the log recorded nothing. Requests now wait up to twice the SQLite busy timeout — sixty
  seconds by default, comfortably longer than any legitimate wait, including a write blocked on the
  database lock — and are then refused with a plain 503 and a `Retry-After`, which is honest about
  it being a busy moment rather than a fault. The log records which code was holding a connection
  longest at that point. Set `DB_POOL_ACQUIRE_TIMEOUT_SECONDS=0` to wait indefinitely instead.

  Ingesting a detection is exempt from that deadline and always waits. Frigate and BirdNET-Go each
  deliver an event once, and both handlers turn any error into a logged drop, so refusing one of
  them a connection would lose a sighting rather than delay it. The exemption travels with the task
  rather than being passed down through the event processor, the detection service and the
  repositories by hand, so no layer can forget to carry it.

- **The pool now recognises the shape that caused the deadlock, before it bites again.** A task that
  holds a connection and asks for a second is what made concurrent reclassification stop dead. That
  is now counted and logged with the name of the code doing it, and reported as `nested_acquires`
  in health and in a diagnostics bundle. It also bounds the ingest exemption above: a durable task
  that already holds a connection still takes the deadline, because hanging there would stop ingest
  permanently and lose every later detection, where failing one acquire risks at most the event in
  hand.

- **Shutting down while a request was in flight could leave a connection open forever.** Closing
  the pool closes checked-out connections too, so a request finishing afterwards handed back one
  that was already closed. Rolling it back then failed, which is the path that treats a connection
  as corrupt and opens a replacement — putting a live connection into a pool that had just been
  closed, on every shutdown that raced a request. A closed pool now discards what it is handed.


- **Model outputs naming a superseded genus had no catalogue identity, because the mappings were
  compiled against a seed with no synonyms in it.** The seed builder takes the Catalogue of Life
  bird synonyms, and the runtime catalogue has carried them since they were added, but the script
  that compiles the model output mappings never passed them. So `Accipiter gentilis` resolved
  perfectly well at runtime and was recorded as an unmapped output of a model that names it on the
  tin. Compiling with the synonyms gives 131 label-file outputs the identity they always had, 175
  once the models sharing a label file are counted separately: `Accipiter gentilis` to
  `Astur gentilis`, `Haliaeetus leucogaster` to `Icthyophaga leucogaster`, `Amazilia beryllina` to
  `Saucerottia beryllina`. Mapped coverage goes from 21,650 to 21,781 of 23,332 outputs. Verified
  against the committed mappings and against a copy of a live catalogue: no output changed from one
  species to another, none lost an identity, and no label text changed.

- **A bird could be recorded as the wrong species because the taxonomy lookup took whatever ranked
  first.** iNaturalist's `/v1/taxa?q=` is a search, not a lookup: it ranks by relevance and matches
  synonyms, so the species asked about is not reliably the first result. The lookup asked for a
  single result and took it without checking it was the name it had asked for. Measured against the
  live API with 45 real labels from the flagship model, 3 were wrong: `Buteo buteo` resolved to the
  subfamily `Buteoninae`, `Clanga clanga` to the genus `Clanga`, and `Circus cyaneus` (Hen Harrier)
  to `Circus hudsonius`, the Northern Harrier of North America, because the two were split and the
  older name still matches. A live install had recorded a Goldcrest as a Ruby-crowned Kinglet for
  the same reason. The lookup now asks for a page of candidates and takes only one whose matched
  term, scientific name, or English common name is exactly what was asked for; a genuine rename
  still resolves, because a model trained on `Regulus calendula` asks for that name and the taxon
  now called `Corthylio calendula` reports matching on precisely it. When nothing on the page is
  the name asked for, the bundled reference answers and the model's own label stands, rather than a
  different species being written into history.

- **Filtering the events list by species is no longer dominated by a taxonomy join.** A user
  reported the species filter being noticeably slower than the date and camera filters. The join
  onto `taxonomy_cache` was the cause: its conditions are ORs across different columns wrapped in
  `LOWER(...)`, a shape no index can serve, so the whole cache was scanned once per detection row
  and the join forced a `DISTINCT` over every selected column on top. The join only ever resolved a
  detection whose own scientific name is absent, through its display name, and the alias resolver
  already produces those names. Measured on a 96,118 row database across five species, total time
  falls from 541ms to 310ms and the worst case from 247ms to 63ms; two already-fast lookups get
  slower by roughly 15ms, because resolving the identity up front costs more than the join saved
  where the join was cheap. The join is kept for a `taxa_id` filter, which still reads the cached
  taxon id for a detection that has none of its own. Result sets are unchanged, checked across all
  85 names the data holds.

- **An existing install now gets the model output rows it was missing.** An artifact's mapping
  digest is computed over the whole source mapping, including outputs nothing could resolve, while
  the rows actually stored were a filtered subset of it. A live catalogue could therefore hold
  9,293 rows for a 10,000-output model under a digest asserting the mapping was complete, and the
  importer skipped the artifact because the digests matched. Recording every output reached fresh
  installs only. A matching digest means the source mapping is identical, so a row the catalogue
  lacks is absent rather than different: those rows are now added, including when the release
  itself is already held, because completing a mapping is a repair rather than an import. A row
  that would *change* is still refused, since that is a correction and needs its own supersession
  policy. On a live catalogue this added 2,434 rows across ten artifacts, left every existing row
  untouched, and left coverage reporting unchanged.

- **A bird that has been renamed no longer counts twice.** The catalogue takes bird names from the
  IOC World Bird List, whose multilingual export carries one curated name per species per language
  and no taxonomic history, so nothing recorded that a species had been called something else. On a
  live install that showed as the Eurasian Jackdaw appearing twice in the audio list: BirdNET-Go
  reports `Corvus monedula`, IOC 14.2 calls that bird `Coloeus monedula` after the jackdaw genus
  split, and with no synonym recorded they were two birds. The catalogue now carries 7,256 bird
  synonyms taken from the same pinned Catalogue of Life release that already supplies non-bird
  taxonomy, verified against its recorded checksum. IOC keeps ownership of names; Catalogue of Life
  supplies only the crosswalk. No API key and no network at runtime.

- **A newer shipped catalogue now reaches an install that already has one.** The catalogue is only
  copied from the shipped seed on a genuinely fresh install, because a live one may hold owner
  renames and imported releases. That meant a newer catalogue never arrived anywhere else, and the
  release importer built for exactly that was never called. The shipped seed is now offered as a
  release at startup: idempotent, transactional, verified against its own digest and foreign keys,
  never fatal, and reported. Measured against a copy of a live catalogue, it matched all 19,141
  existing species without adding one, and left owner overrides untouched.

- **Deep Video Analysis names the model again.** The card that reports a video classification
  sometimes showed no model at all, which reads as though none was involved. Two causes, both real.
  A snapshot fallback ranked its results through a helper that carries no provenance, so no model
  was ever recorded: on a live install 11 completed classifications had none, every one from a
  snapshot source. Separately, a regional model is addressed as `parent/region` and region variants
  are nested under a parent that owns the id, so an exact lookup found nothing and anyone running a
  regional model saw no name. Regional models now read as "Small Birds (EU)", and a model the
  registry no longer publishes reports its id rather than disappearing. Reported in #257.

- **Filtering the events list by a species is faster.** A user reported that the species filter was
  noticeably slower than the date and camera filters, which are effectively instant. Measured on a
  96,108 row copy of a real database it took 26ms, and the plan showed the taxonomy join scanning
  once per detection row because a predicate wrapped in `LOWER()` cannot use an ordinary index.
  Indexes matching those expressions are now in place. The catalogue identity introduced with
  species grouping is also resolved to concrete ids before the query is built rather than left as a
  subquery over the whole table, which had taken the same filter to 41ms; it is now 29ms end to
  end. The remaining cost is the taxonomy join itself and is not addressed here.

- **An expired Frigate event is no longer reported as a warning on every page load.** Frigate
  retires events long before YA-WAMF retires detections, so an older detection's upstream event is
  gone for good. The events list checks media availability for every row it renders, and logged a
  warning each time it found one missing: 958 log lines in 22 hours from 29 events on a reference
  deployment, for a condition that is expected, permanent and needs nobody. Real warnings were
  buried underneath. The condition is now stated once per event per window, at info, in words that
  say what it means for the detection. Frigate is still asked every time, so a restored event or a
  transient failure during a Frigate restart is never answered from stale memory.

- **Success and "needs your attention" are no longer the same colour.** The shipped Blue Tit theme
  paints the secondary accent amber, and success states were built on that accent, so a passed
  check and a warning rendered identically. In the shared diagnostic dialog the two sat in the
  same expression: a `passed` step and a `warning` step both came out amber, which removed the
  distinction the dialog exists to draw. Confirmed, passed, healthy, connected and verified states
  now use a dedicated semantic green that no theme can repaint, while amber goes back to meaning
  only "this needs a person". Affects the Frigate, MQTT, notification and model test flows, the
  first-run wizard, integration status, and success badges throughout. Reported in #243.

- **A plumage label can no longer be recorded as a scientific name.** The label grammar is now
  declared per model artifact in the registry instead of inferred from each line's shape. The
  NABirds label files carry entries like `Lesser Goldfinch (Female/juvenile)`, which wear the same
  `Scientific (Common)` shape as the Coral labels, so the automatic taxon map recorded common names
  as scientific names for the North American regional models. Those labels now resolve through the
  bundled reference instead, and crop-detector class lists (where COCO's `kite` could have met the
  same fate) are excluded from species mapping and name enrichment entirely.

- **Portuguese installations were getting English bird names from eBird.** eBird publishes its
  locale codes with underscores and has no plain `pt`, so the regional fallback could never match
  and every Portuguese lookup quietly resolved to English. Chinese resolved to a variant carrying a
  quarter of the translated names of the one it should have used. Both now resolve correctly, and
  an explicit regional choice such as `zh_HK` is still honoured.

- **Guest sessions no longer poll owner-only endpoints into a wall of 403s.** A public visit
  repeated requests for `/api/settings` and camera status that the backend always refuses, filling
  the browser console and the server log with expected failures. Settings refresh and both camera
  status readers now wait for owner access, and the About pipeline tells guests a reading is
  `owner only` instead of showing an `unknown` that reads as a fault in a healthy install. The
  notifications step gets the same honesty: a guest sees `owner only` rather than a guessed `off`.

- **Leaderboard trends no longer shout percentages against a baseline of one.** A species moving
  from 1 visit to 93 rendered `+92 (9200.0%)`. The percentage now only appears when the previous
  window is big enough to compare against and the ratio stays in a readable range; the count
  keeps carrying the trend on its own everywhere else. Average confidence in the rankings joins
  every other confidence in the app as a percentage, and the sunrise and sunset windows next to
  the weather overlays now say which is which.

- **Field log rows keep the species name whole at desktop widths.** A visit with several frames
  was truncating names as short as "House Sparrow" while free space sat elsewhere in the row. The
  thumbnail stack now shows two frames and counts the rest; the name is the primary reading of
  the row. On the leaderboard hero, the kicker line carries its own scrim so it stays legible
  when a bright collage slice sits behind it on short mobile cards.

- **The About page now lists every browser-side call the sighting map makes.** The eBird map
  fetches OpenStreetMap tiles from each viewer's browser, which belongs in the "What leaves your
  network" panel next to the eBird lookup itself; both rows appear when eBird sightings are
  enabled, and the panel keeps its promise that nothing unlisted leaves the network.

- **The Health page no longer calls normal filtering a degraded pipeline.** Any dropped event at
  all, including a detection correctly rejected by the confidence threshold or a blocklist, flipped
  the Event Pipeline card to `DEGRADED` while the backend reported the pipeline healthy on the same
  screen. Drops are now classified where they are recorded: expected, configuration-driven filtering
  stays out of the health verdict, and only a drop caused by a fault degrades the card. Filtering
  gets its own **Filtered Detections** card showing how much each rule rejected and the species and
  confidence of the most recent ones, so the number stays visible without being dressed up as a
  failure.

- **Recent Backend Diagnostics now shows what it says it shows.** The list is headed "warnings and
  errors" but was also carrying every expected filter drop at `info` severity, so eight low-confidence
  rejections could push a real failure out of view.

- **The responsive Events species filter now honours the configured naming preference**
  ([#180](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/180)). Filter values remain
  canonical, while their visible labels use the same common/scientific-name pairing as detection
  cards instead of exposing only the model's scientific label.

- **The leaderboard stops printing a percentage it cannot stand behind.** Every camera trend read
  "+76 (0.0%)" because the previous window holds no camera data to compare against, so the figure was
  the same on every row and meant nothing. A trend now shows its percentage only when there is a
  previous window to measure against, and each mode is asked about its own history. Heard counts keep
  their real percentages, combined trends use the combined previous count, and camera counts show the
  change alone when that is the only supported comparison. Rising and Most recent remain when they
  describe a different species from the leader, and use the selected Seen, Heard, or Both evidence.

- **Review confirmations now persist and leave the queue immediately.** Choosing the species a
  detection already shows, including a translated alias of the same taxon, records the human
  confirmation without rewriting its canonical taxonomy or adding false correction feedback. The
  API and dashboard synchronise `manual_tagged` immediately instead of depending on a later live
  update.

- **Dashboard review and camera state now follows saved settings.** The review queue uses the
  configured classification threshold instead of a fixed 60% floor. The camera section shows only
  selected cameras when a selection exists, keeps configured cameras with unavailable health as
  unknown, and counts grouped visits rather than raw Frigate frames.

- **Active video workers no longer time out while reporting progress.** Every valid worker protocol
  event now refreshes liveness, so a long frame-analysis run is not killed merely because a heartbeat
  and a progress event crossed. Manual and maintenance jobs recover from a genuine worker failure by
  using the existing snapshot fallback and retain a diagnostic record of the recovery.

- **Every frame in a visit previews itself.** Hovering any thumbnail in a folded group showed the
  same clearest frame. Each thumbnail is now its own trigger with its own preview, stating which
  frame it is, and clicking one opens that frame rather than the visit's best.

- **Explorer puts the facets beside the results.** They were hidden behind a Filters button and
  opened full width above the grid, which is not the layout that was chosen: the facet rail is now
  persistent alongside the photographs on desktop, and collapses behind the button only where there
  is no room for it.

- **The field log fits a phone.** Rows were around 225 pixels tall because the action button sat on
  its own line with nothing beside it, so four visits filled a screen. The action now shares the row,
  the score and camera appear under the species name instead of being hidden, and the thumbnail
  stack shows one frame rather than three, which stops long species names truncating. Eight visits
  now fit where four did. The day bar keeps its live indicator inline, and "See full history" stays
  on the heading row.

- **The review queue is owner only.** "Needs your call", its walk-through, and the Identify action
  on a flagged row were visible on an unauthenticated dashboard, where the identify and hide calls
  they offer are refused. They are now gated on owner access, so a guest sees the day without being
  offered work it cannot do.

- **Top Visitors is readable on the dashboard again.** It lays out horizontally and was being
  compressed into the context rail on desktop. It now sits full width below the desk, where it
  was before, with a layout test to keep it there.

- **Leaderboard rows now recover common names already present in the taxonomy cache.** Historic
  detections that predated successful taxonomy enrichment no longer remain scientific-name-only in
  the rolling or all-time rankings. Cached taxonomy identifiers, provider names, and durable manual
  overrides are applied locally without adding external requests to the leaderboard path.

- **Manual observation uploads now pass through the bundled Nginx proxies at their documented
  limits.** The exact upload route accepts a bounded 256 MiB multipart request and streams it to
  the backend, which continues to enforce the 25 MiB image and 250 MiB video file limits. The
  browser rejects oversized files before upload, and container smoke tests cover requests larger
  than Nginx's former 1 MiB default.

- **Public readiness checks now report backend readiness instead of returning the web app.** Both
  monolithic and split frontend proxies route the exact `/ready` path to the backend without
  caching it. Container health and image smoke tests now exercise that public route, so a future
  proxy regression cannot be hidden by checking the backend port directly.

- **Full-visit clips no longer become permanently short when Frigate is still finalizing a recording.**
  Automatic generation waits for the requested window to settle, measures the downloaded duration,
  and makes bounded attempts to upgrade a partial result. Recording files are staged and replaced
  atomically only when the candidate is longer, while the player labels a retained usable fallback
  as a **Partial visit** instead of presenting it as complete.

- **The Events page no longer lets taxonomy aliases or slow Frigate media checks hold up a page.**
  Unfiltered reads avoid the taxonomy join, filtered reads deduplicate detections that have more
  than one cached alias, and clip availability checks use a bounded two-second request window with
  controlled concurrency instead of allowing one page to wait on repeated long timeouts.

- **Owners can set a durable common name without losing the provider's taxonomy value.** Detection
  details now offer an owner-only common-name editor and reset action. The override applies to
  existing sightings immediately, remains authoritative across taxonomy refreshes and localized
  lookups, and can be cleared to restore the latest provider name.

- **BirdNET enablement, source mapping, and species confirmation now use strict runtime semantics.**
  Disabling BirdNET removes its MQTT subscription and a live toggle reconnects before another audio
  message is ingested. A named camera with no source mapping matches nothing; only an explicit `*`
  is a wildcard. Initial correlation searches for the visually classified species before retaining
  a higher-confidence different call as context, and same-species audio that arrives later is
  presented as confirmed in detection details with its score, spectrogram, and clip.

- **Authentication tokens no longer appear in monolithic container access logs.** Nginx now logs
  the request path without its query string, the duplicate Uvicorn access log is disabled, and the
  recommended Compose deployment rotates JSON logs at 10 MB while retaining three files.

- **Automatic database migration backups no longer grow without a limit.** YA-WAMF keeps the 10
  newest timestamped restore points by default and removes older automatic backups only after a
  new backup succeeds. `DB_PRE_MIGRATION_BACKUP_RETENTION` can raise that limit, at least one
  restore point is always kept, and manual backups are unaffected.

- **A detection no longer claims nothing was heard when audio was heard on an unmapped
  microphone.** The audio panel distinguishes a silent window from audio excluded by the
  camera-to-audio-source mapping. The established array response remains compatible with existing
  API clients, while a response header carries the suppressed count for newer clients.

- **Taxonomy retries now replace stale negative aliases cleanly.** When a previously unresolved
  common name later resolves to a different canonical scientific name, the obsolete negative row
  is removed so it cannot shadow the successful result or trigger an iNaturalist request every
  time. Malformed successful responses are treated as provider failures rather than escaping into
  request and ingest paths as unexpected exceptions.

- **A species recorded as unknown to iNaturalist is checked again instead of staying unknown
  forever.** A single lookup that found nothing was trusted permanently, so a species that was
  temporarily unresolvable never regained its common name. Those entries are now re-tested after a
  week (`TAXONOMY_NOT_FOUND_RETRY_SECONDS`), which also repairs installations already carrying one.
  Species that resolved successfully are unaffected, however old the entry.

- **A species no longer loses its common name because a taxonomy lookup failed once.** A timeout,
  rate limit, or other failure reaching iNaturalist was recorded as "no such species" and cached,
  so the species kept showing its scientific name alone. Only an answer from iNaturalist that
  genuinely holds no match is cached now; a failed request is left for the next attempt.

- **The species picker no longer lists the same species twice.** Blocking a species could show two
  identical rows, both marked as already added, when a taxonomy id resolved for the classifier
  label but not the stored detection label. Matching species are now merged on their scientific
  name, keeping whichever record carries the richer taxonomy.

- **Species in the Events filter no longer show "No events yet".** When a detection stored a
  scientific name but no taxonomy id, the filter list resolved an id live and offered it as the
  filter value. No stored row carried that id, so selecting the species matched nothing and the
  page reported zero events for a species that plainly had some. The filter now offers a value the
  events query can actually match.

- **Diagnostics no longer report a crop-detector fallback that did not happen.** Choosing the
  accurate detector tier falls back to the fast detector, but the reported reason stayed
  `fallback_fast` even when that fallback was itself missing, contradicting the `installed`,
  `healthy`, and `enabled_for_runtime` fields reported beside it. The reason now reports
  `not_installed` or `config_missing` whenever the resolved detector cannot run. Per-model crop
  policy is unchanged.

- **Short visits no longer produce a second, futile classification attempt when the event ends.**
  An event whose classification ran and was deliberately rejected by the confidence or label filter
  is now remembered as decided, so the terminal `end` recovery no longer mistakes "no detection was
  saved" for "the initial ingest failed". Previously such events were reclassified against a
  snapshot Frigate had already discarded, which always failed and logged a misleading
  "snapshot unavailable after retry" drop. Recovery of genuinely un-ingested events is unchanged.

## [2.17.0] - 2026-08-01

### Added

- **Owners can add a verified observation from an uploaded photo or video.** The new full-page
  **Observe → Add observation** flow securely persists the original media, runs the production
  full-frame/crop or temporal-consensus classifier path, shows alternatives and model/provider/input
  provenance, and creates a detection only after species confirmation. Durable progress survives
  browser reloads, failures retry without re-uploading, duplicate content is rejected, and locally
  stored media remains available to the normal snapshot and clip views independently of Frigate retention.

- **Pull requests and roadmap work now have an explicit delivery contract.**
  Everyday changes use short-lived branches and reviewed pull requests into
  `dev`, while release pull requests alone target `main`. The roadmap records
  prioritised outcomes and evidence gates; issues retain actionable discussion,
  and pull requests retain the verified delivery slice.
- **CI now scans the repository's full history for committed secrets.** Gitleaks
  runs on pull requests, pushes to `dev` and `main`, a weekly schedule, and
  manual dispatch with read-only repository permissions.
- **Provider support now has a global candidate contract and an installation proof.** Registry and
  release-sidecar generator metadata distinguish providers that are safe everywhere from reviewed
  candidates that are worth probing. Compatibility evidence schema 4 binds each passing provider
  to the image flavour, inference package versions, kernel/visible accelerator identity, and model
  artifact checksum, so a runtime upgrade, host move, image switch, or replaced artifact cannot
  inherit an unrelated GPU/NPU pass.

### Changed

- **Video consensus now pools sparse, independent moments.** A fleeting bird no longer needs to
  occupy a fixed fraction of an entire retained visit. Observations less than 250 ms apart collapse
  into one moment; each source needs three independent evaluations, at least two confident votes,
  and a 60% winner among those votes. Accepted confidence is the median of at most the five
  strongest supporting moments, while cross-source disagreement still causes an abstention.
- **Accelerator selection is now ordered per model and installation.** A compatibility sweep keeps
  per-provider latency and numerical-agreement evidence; `Auto`, Settings, Model Manager, and the
  setup wizard use that measured order. The UI exposes only the image-packaged, host-visible,
  model-approved intersection, while raw settings and model-activation APIs enforce the same gate.
  Activating another model resets an explicit provider from the previous model unless the new
  model has current evidence.
- **ConvNeXt Large treats Intel GPU as host-gated rather than globally broken or globally safe.**
  The reviewed global registry allows an isolated Intel GPU probe while retaining CPU, CUDA,
  OpenVINO CPU, and Intel NPU as the safe baseline. Quark's current OpenVINO stack matched CPU
  top-1 on 24/24 real images with 4.96/5 mean top-5 overlap; older OpenVINO 2025.4.1 evidence remains
  documented as incompatible and cannot authorize a current install.
- **The global candidate registry now reflects the complete current Intel hardware audit.**
  Quark's 28 July schema-4 sweep tested the then-current 12 classifiers and both crop detectors
  over 24 real images plus detector hard negatives. Explicit regional reruns corrected the family
  attribution: Small Birds EU and Medium Birds NA expose Intel NPU as host-gated candidates, while
  Medium Birds EU failed CPU-equivalence and Small Birds NA remains excluded after inconsistent
  NPU results. The audit also adds a host-gated Intel GPU candidate for EVA-02 Large and records
  the final compatibility evidence for the subsequently retired comparison models.
  It also moves Intel GPU routes with conflicting historical results—Small Birds EU/NA, Medium
  Birds NA, FlexiViT, and RoPE—from globally safe to host-gated. Medium Birds EU and FocalNet-B
  remain globally GPU-supported because both older and current reference runtimes agree.
- **A retired saved classifier now moves to a supported model before background work starts.**
  YA-WAMF prefers an already installed ConvNeXt Large and otherwise uses the bundled MobileNet
  fallback, resets provider selection only when the active model changes, and leaves every retired
  model file untouched for rollback.

### Removed

- **Four redundant comparison classifiers no longer appear or run in current YA-WAMF releases.**
  MogaNet-S EU, ConvNeXt-V1 Tiny EU, RegNet-Y-8G EU, and UniFormer-S EU have been removed from the
  current registry, Model Manager, setup wizard, validation sweep, download path, and activation
  path. Their existing GitHub release assets remain available to pre-3.0 applications until the
  planned 3.0 asset retirement.

### Fixed

- **The weekly secret scan now acknowledges six reviewed historical findings.** Five exact
  fingerprints belong to documentation-only authorization examples, while the sixth belongs to
  an MQTT credential removed in February 2026 and subsequently rotated. New or changed findings
  continue to fail Gitleaks.
- **Manual reclassification no longer rejects good fleeting sightings or applies unsafe weak
  replacements.** Retained recordings use Frigate boxes only at timestamps backed by `path_data`,
  so one stale box cannot repeatedly classify background after the bird has moved. A video
  abstention or below-threshold candidate falls back to the best retained snapshot, while an
  explicit click no longer bypasses the configured threshold or downgrades an existing identity.
- **Reclassification evidence now describes the actual vote.** Version 3 diagnostics separate
  decoded frames, independent moments, confident candidates, and all-score observations; the UI
  reports leading-species support and the actual matching requirement in all nine language
  catalogs. Historical version 1 and 2 summaries remain readable.
- **Deep video analysis now uses sparse crops and tracked motion honestly.** Dynamic crop consensus
  counts only moments where the detector produced a usable crop and can win from three separated
  moments without requiring the bird to fill a percentage of a long visit. Frigate path coordinates
  are aligned to cached recording and event-clip timestamps so the guided crop follows the bird
  instead of reusing one final box. The centre-weighted sampler no longer fills overlapping targets
  with adjacent opening frames, and conservative cross-source agreement still rejects confidently
  wrong outliers.
- **A video abstention now explains the evidence it rejected.** YA-WAMF stores a bounded per-source
  summary with decoded, confident, required, and recurring-candidate frame counts. Detection details
  presents that evidence after reload or restart instead of reducing every safe abstention to the
  generic `video_no_results` message; all nine language catalogs include the new surface.
- **Manual reclassification now ends with an explicit outcome.** When no species clears the
  confidence and agreement rules, the progress overlay says that the identification was unchanged,
  explains why, and shows the strongest frame evidence instead of ending ambiguously at 100% with
  an empty result. Queued video and snapshot-fallback completions now carry a structured success,
  no-result, or failure outcome so Jobs, notifications, detection details, and the overlay agree.

- **Uploaded observations now retain complete, relevant evidence.** Image results show common and
  scientific names plus the active model, provider, backend, and input source; history thumbnails
  are served from the retained local preview instead of being requested from Frigate. Upload badges
  are icon-only, and manual detections no longer fetch or display unrelated BirdNET-Go context.
- **Photo locations can be recovered and corrected before saving.** Valid EXIF GPS coordinates are
  extracted defensively, shown on an editable map, and retained with the observation. When an image
  has no coordinates, the owner can place a pin or enter latitude and longitude; location remains
  optional and can be cleared.
- **Automatic bird-model regions now understand the country values the setup UI actually stores.**
  ISO-2, ISO-3, and supported human-readable names such as `United Kingdom` and `United States`
  resolve consistently. UK installations no longer silently fall back to North American
  Small/Medium artifacts, and hardware evidence remains bound to the regional artifact it tested.
- **Manual video reclassification is queue-owned, bounded, and cancellable.** The request now
  returns immediately, deduplicates against live/maintenance work, reports real Jobs progress, and
  always runs video inference in a killable subprocess so a timeout or disconnected client cannot
  leave native inference consuming the accelerator.
- **Playable cached media is no longer discarded because Frigate forgot the event.** Manual
  analysis prefers complete or partial cached recordings and cached event clips before a Frigate
  fetch. If event lookup, retention, fetch, validation, decoding, or video inference cannot provide
  usable video, the same job visibly downgrades to the best available snapshot instead of failing
  without attempting the remaining evidence.

## [2.16.0] - 2026-07-25

### Added

- **System status now carries a subtle live host-activity trace.** A lightweight one-minute SVG
  history shows real CPU load and, when the host exposes a supported counter, active accelerator
  utilization. Unsupported or unavailable accelerator data is omitted rather than estimated.
- **Anonymous fleet telemetry now has bounded daily rollups.** Opted-in installations contribute
  one privacy-preserving daily heartbeat snapshot, while accepted health reports retain opaque
  event identities so retries and restart-overlap cannot silently double-count the same evidence.

### Changed

- **The desktop sidebar now matches the rest of the application more closely.** The large centred
  bird mark remains, while navigation is grouped into observation and management areas, the active
  route has a clearer Blue Tit treatment, live system state is shown as compact honest rows, and
  authenticated or public access is presented in a quieter account card.
- **The aggregate telemetry dashboard now separates user metrics from health data.** Each mode has
  its own task-focused hierarchy, 7/30/90-day accessible trend views, bounded runtime categories,
  responsive layouts, and honest empty states instead of presenting both datasets through one
  generic dashboard composition.

### Fixed

- **Sidebar utilities remain reachable on short desktop viewports.** Navigation scrolls within its
  own region while account, theme, language, notification, and collapse controls stay available.
- **Telemetry ingestion is safer under retries, malformed traffic, and free-tier limits.** Request
  sizes and runtime categories are bounded, missing rate-limit bindings fail closed, an atomic
  daily write budget protects both ingestion routes, and 400-day retention cleanup is incremental
  rather than an unbounded maintenance operation.
- **Monolith UI builds no longer trust a partial optional-dependency install.** The image build uses
  the committed lockfile, explicitly includes native build dependencies, verifies Lightning CSS
  before compiling the UI, and retries the clean install once if npm silently skips its platform
  binary.

## [2.15.0] - 2026-07-23

### Added
- **Background work now has one owner-facing status contract.** `GET /api/jobs` reports queued and
  running video analysis, best-quality snapshot, full-visit clip, and backfill work as distinct
  lanes with truthful queue depth, worker concurrency, phase, blocker, and event routes. The Jobs
  workspace and global progress bar consume that server state, keep queued work separate from
  running work, use accessible progress semantics, and retain local live updates only as a
  fail-soft supplement.
- **Crop quality now has a direct Frigate challenger benchmark.** Private field manifests preserve
  same-frame Frigate coordinates, structured classifier baselines, and owner-label provenance. A
  new end-to-end harness classifies the unchanged full frame, Frigate crop, and optimized model
  crop through the active model, reports owner-labelled win/tie/loss outcomes separately from
  automatic context, records crop strategy and latency, and counts hard-negative model crops. It
  also mirrors the production same-identity/two-point guard so raw detector regressions cannot be
  confused with the image the application would actually select. Quark's 30-positive/10-negative
  run found 7 guarded model promotions and 23 Frigate retentions. Its three owner-labelled cases
  produced one improvement, two safe ties, and no guarded loss, while no hard-negative crop reached
  the active `0.40` classifier floor. The harness now applies the same extra context as the HQ path,
  and its direct entry point resolves the backend package in production images.
- **External crop candidates now have a strict, non-promoting benchmark path.** The maintainer probe
  reproduces the official D-FINE/DEIMv2 batch-one ONNX contract, validates shapes and finite output,
  separates positive localisation recall from negative-scene false positives, records compile and
  median/p95 inference cost, and isolates CPU, Intel CPU/GPU/NPU, and CUDA provider trials. Candidate
  artifacts and private camera panels remain outside the runtime registry and release assets.
- **Hardware validation now exercises crop detectors as first-class inference models.** Full sweeps
  download both crop tiers, run each exact artifact in an isolated CPU/CUDA/OpenVINO process, and
  compare finite output plus detection presence, box geometry, and confidence against CPU across a
  round-robin 24-image species panel and three deterministic hard negatives. Diagnostics keeps
  detector rows separate from classifier scoring while showing both in the compatibility UI.
- **Validated crop detectors can use the fastest proven provider.** Crop sessions now support CUDA
  and OpenVINO CPU/GPU/NPU, activate only from current image-specific validation evidence, use
  static accelerator batches and Intel GPU f32 precision where required, and demote to CPU after
  either compile-time or inference-time failure without losing the original-image fallback.
- **Crop validation now uses both broad and field-specific image variety.** Provider sweeps select
  up to 24 taxonomy-verified species round-robin, add deterministic hard negatives, and can be
  complemented by a private same-frame panel builder. The Quark field pass covered 30 independent
  events across seven recorded labels plus 10 real feeder/foliage negatives rather than relying on
  the Sparrowhawk regression alone.
  Quark's corrected run matched the accurate YOLOX detector on all 27 clean/synthetic cases and all
  43 private field/synthetic cases across Intel CPU, GPU, and NPU. The safe field policy admitted
  6/30 distant/mid-distance event crops and 0/13 negatives, leaving replacement-model recall as
  explicit roadmap work rather than overstating hardware equivalence as detector quality.
- **The first two external crop candidates were screened on varied images and Quark hardware.**
  Pinned official D-FINE-N and DEIMv2-N exports were evaluated on eight labelled clean/feeder
  reference images plus 30 independent field events across seven recorded labels and 10 real
  feeder/foliage negatives. At each candidate's most permissive tested zero-false-positive field
  threshold, D-FINE-N produced one IoU≥0.3 crop and DEIMv2-N produced two, versus four from the
  current YOLOX evidence path. Both matched CPU policy presence across all 40 cases on Intel CPU and
  GPU, but the Intel NPU compiler process exited for both static batch-one graphs. Neither candidate
  is promoted; RTMDet-Tiny, PP-YOLOE+ S, manual owner labelling, and downstream classifier comparison
  remain open.

### Fixed
- **A normal deep-video abstention no longer disables later video analysis.** A valid clip with
  weak, ambiguous, hidden, or representation-conflicting frame evidence remains visible as
  `video_no_results`, but is recorded as an informational abstention rather than an inference
  warning and cannot increment either the live or maintenance circuit breaker. Typed
  worker failures, exceptions, and timeouts still count and retain the existing cooldown.
- **Detection intake and background work now degrade safely under bursts and restarts.** BirdNET-Go
  messages use a source-scoped stable detection identity when one is published, making broker
  redelivery idempotent in both persisted history and the live correlation buffer; distinct audio
  observations are processed in order instead of being coalesced away. Frigate false-positive
  tombstones cannot be overwritten by a later pending update, a final event can recover a missed
  initial detection, and post-commit media, notification, or sublabel failures can no longer make a
  saved detection look lost. Automatic video jobs persist `pending` before entering memory and are
  reclaimed after restart. Full-visit generation now uses two bounded workers, HQ overflow is
  capped at 32 pending plus 128 deferred items, classifier progress retains exact frame offsets
  across subprocesses, and shutdown drains MQTT intake before stopping downstream workers.
- **First-run setup now remains secure, truthful, and recoverable across every step.** Enabling
  authentication returns the initial owner token atomically so setup can continue through the
  newly protected API, while serialized first-run claims and rollback on save failure close the
  auth-disabled takeover and partial-write paths. Crop detectors can no longer appear or activate
  as classifiers. Section readiness now checks the credentials required by enabled integrations
  without claiming live health; re-run sections return to their review map; failed refreshes keep
  the last trustworthy summary; save failures are visible; focus is trapped/restored with scoped
  Escape; and model validation has a bounded 30-minute UI deadline. Frigate, MQTT, BirdNET-Go, and
  BirdWeather diagnostics test current or saved-secret-preserving values without mutating config,
  and BirdNET's final stage waits for a real database insert/delete before turning green, then
  removes its synthetic evidence so it cannot affect history or audio confirmation. New setup and
  recovery copy is present in all nine active locale catalogs.
- **First-run configuration can no longer overwrite saved settings after a failed read.** Every
  settings-backed step now has explicit loading, retry, and ready states and keeps Continue disabled
  until the current configuration is known. The connection step supports authenticated MQTT
  brokers without exposing a saved password, the camera step no longer presents the raw classifier
  confidence threshold as a routine choice, and setup offers an opt-in retained-Frigate history
  import that continues as a visible background job. The review summary uses localized structured
  readiness details instead of displaying backend English prose.
- **Historical backfill is now fail-closed and preserves enriched history.** Frigate HTTP, timeout,
  invalid-payload, stalled-pagination, and page-budget failures can no longer look like a successful
  empty import. A higher image-classification score preserves existing BirdNET audio, weather,
  same-species taxonomy, the strongest Frigate score, and sublabel evidence; stale taxonomy is
  cleared when the stronger result changes species. Completed snapshots are now fetched explicitly as
  full frames and, when aligned Frigate box/region metadata exists, reconstruct Frigate's tracked-object
  crop before classification—even when the selected model's own detector-crop policy is disabled.
  Live and backfilled results use the same confidence, blocked-species, abstention, and Frigate-sublabel
  gates; below-floor history remains skipped rather than gaining a backfill-only exception. Already-
  cropped or temporally unaligned cached images are never cropped with stale final-event coordinates.
  An existing row can still repair a missing cached snapshot and enter the HQ replacement path.
  Custom ranges follow the browser timezone with an inclusive final calendar day, automatic weather
  follow-up waits for the maintenance lane instead
  of being dropped, reset cancels and awaits active work before deleting data, and the watchdog
  reports idle jobs rather than penalizing a long job that is still progressing. The Settings result
  surface now exposes reason counts—including an explicit below-confidence count—while vanished
  backend jobs are marked stale rather than falsely completed.
- **The Model Manager now reports the provider that is actually running.** Hardware-neutral
  model recommendations no longer label high-accuracy models as CPU-only, and the active model
  shows its live provider plus the backend's real automatic fallback order. Intel NPU is included,
  unavailable providers stay hidden, and stale installed metadata cannot conceal the active path.
- **HQ snapshots now improve on Frigate instead of accidentally replacing its best work.** Frigate's
  completed-track clean best frame and its snapshot-specific tracked-box crop are scored as protected baselines; a
  recording-derived frame can replace them only with a compatible species result and at least a
  two-point classifier gain. The `end` event upgrades or requeues an in-flight live pass, clean-copy
  failure falls back without cropping a possibly pre-cropped regular snapshot, and both Frigate
  baselines remain available in snapshot repair. The final still is also usable when both the event
  clip and cached recording clip are absent. Time-aligned crops now interpret Frigate
  `path_data` as box bottom-centres rather than centres, removing a half-box vertical offset, while
  final stills cannot double-count as independent video evidence.
- **Monolithic builds no longer depend on a mutable release sidecar.** The bundled fallback
  classifier's `model_config.json` is now checked in and contract-tested against the canonical
  registry, while the pinned Coral model and labels remain checksum-verified. Regenerating the
  public model sidecars can therefore no longer break an unrelated image build with a stale
  Dockerfile checksum.
- **AI crops can no longer win merely because the detector was confident.** HQ ranking no longer
  adds model-source bonuses or detector confidence to species evidence. When a valid Frigate crop
  exists, a model crop must predict the same species and improve the active classifier score by at
  least two percentage points; otherwise the best Frigate/full-frame baseline remains selected.
  The exact model strategy is retained with saved candidates for diagnosis.
- **Reused download filenames no longer corrupt crop-provider comparisons.** Each validation image
  now has a stable unique identity; missing, unexpected, or duplicate rows fail closed. The gate
  compares detections admitted by the most permissive production policy instead of arbitrary
  sub-threshold YOLO noise, removing both false accelerator disagreements and false hard-negative
  detections. The accurate YOLOX-Tiny contract now includes Intel NPU after CPU-equivalent Quark
  validation; the quantized fast SSD remains CPU-only because its OpenVINO graph does not compile.
- **Small distant birds are no longer discarded solely by the normal crop-replacement floor.** The
  accurate detector may admit a box down to `0.02` only in video/HQ multi-representation evidence
  paths, where the full frame remains available and identity, image-quality, temporal-independence,
  and ambiguity gates still decide the result. Thumbnail and direct single-image replacement keep
  the normal `0.05` floor. A manually identified distant Sparrowhawk replay recovered two correct
  crops, including one that outscored Frigate's saved crop; sliced inference and YOLOX-S remain
  benchmark candidates because neither improved downstream classification in that replay.
- **Installed model sidecars can no longer hide a provider validated by the current application.**
  Provider compatibility is now reconciled to the current registry in both directions: obsolete
  sidecar providers are removed and newly supported providers remain available for the hardware
  sweep. The warning identifies both differences without repeating on every status poll. Every
  GitHub-hosted model, label, and external-weight asset is now checksum-pinned in the registry.
- **Raspberry Pi release smoke tests now run the ARM64 image on GitHub's x86 runner.** The smoke
  harness accepts an explicit image platform and the Raspberry Pi job selects `linux/arm64`, allowing
  the configured QEMU emulator to start the ARM-only canary instead of Docker rejecting it as an
  unavailable `linux/amd64` manifest. Mutable Raspberry Pi tags remain blocked until real inference
  passes inside that canary.

### Changed
- **The Jobs workspace is calmer and more operationally honest.** Repeated cards were replaced by
  one divided activity surface, routine automatic work stays out of the global banner, queued and
  running counts are no longer conflated, unavailable server status retries automatically, and
  circuit-breaker recovery uses plain-language actions and translated feedback across all nine
  locale catalogs.
- **Distant-bird localization now uses Frigate-style focus before bounded slicing.** Multi-image HQ
  and deep-video evidence gives YOLOX a square high-resolution search region around the same-frame
  Frigate track when available. Without a trustworthy hint, native inference runs first and only a
  miss on a sufficiently large frame activates four 20%-overlapping tiles. Tiny boxes retain at
  least 160 source pixels of surrounding context, while the full frame and Frigate crop remain peer
  candidates and the existing identity/temporal gates remain authoritative.
- **Full hardware audits can discover stale provider metadata safely.** An owner-only all-model
  sweep can opt into probing every provider packaged by the running image and exposed by the host,
  even when the registry does not yet claim it. Each attempt remains subprocess-isolated and is
  checked on real bird images for finite output and CPU top-1 agreement. Passing undeclared
  providers are reported separately and cannot become runtime-eligible until the reviewed registry
  is updated. Release sidecars are now generated from that registry, keeping provider,
  preprocessing, checksum, and automatic crop-policy metadata reproducible.
- **Raspberry Pi images now start classification-ready and are release-gated by real ARM inference.**
  Every monolith image includes a revision-pinned, checksum-verified MobileNet V2 model and labels
  as an offline CPU fallback. ARM64 now uses Google's current standalone LiteRT interpreter instead
  of the much larger retired TensorFlow ARM package. The Raspberry Pi CI job publishes only an
  immutable canary first, starts it under QEMU, verifies the classifier and label set, runs an
  uploaded image through inference, and only then promotes `dev`, `main`, version, or `latest` tags.
  Compose now passes the documented classifier concurrency, admission-timeout, and Frigate clip
  controls into the container, including the corrected `CLASSIFIER_IMAGE_MAX_CONCURRENT` spelling.
  Physical Pi thermal, sustained-load, and storage validation remains required before support stops
  being labelled best-effort.
- **First-run model setup can now complete without detouring into Settings.** The wizard selects the
  model the runtime actually loaded (including the bundled MobileNet fallback), downloads a chosen
  model with accessible live progress and bounded error recovery, then exposes hardware validation.
  Startup reports a recoverable `model_unavailable` phase instead of claiming `model_ready` when a
  model load fails, while leaving the backend available so the owner can repair the selection.
- **Container startup now reports real progress instead of looking offline.** The monolithic web
  shell stays available while the backend checks inference hardware, loads and self-tests the
  selected bird model, prepares the database, and starts event/media services. The existing
  service-status screen polls a no-cache, non-sensitive phase file and shows a phase-based progress
  bar; it still presents a distinct actionable error when startup fails or the backend is genuinely
  unavailable. The full hardware-validation sweep remains an explicit operator action, and the
  slower accelerated-versus-CPU startup benchmark remains opt-in.
- **Inference provider choices now reflect the runtime that can actually be used.** Settings and
  first-run setup show only providers included in the running image, detected on the host, and
  supported by the active model, ordered from the active runtime through its real fallback path.
  `Auto` remains the recommended default. A saved provider made unavailable by an image, hardware,
  or model change remains visible as a disabled warning until the owner chooses a valid replacement,
  and irrelevant CUDA or Intel diagnostic pills are hidden in provider-specific images.
- **The guided setup now lives with the settings it changes.** `Setup wizard` opens the existing
  non-destructive section map from the Settings navigation's Operations group instead of occupying
  a primary application-sidebar slot; mobile exposes the same action directly beneath the grouped
  Settings selector. The duplicate card remains removed from Data maintenance. The wizard now
  treats an empty camera list correctly as “watch all cameras,” keeps model setup focused on
  compatible model/provider choices instead of exposing execution-process internals, and stops
  writing the legacy crop toggle now that best-image and crop selection are automatic policies.
- **Hardware validation now understands every runtime image.** The setup wizard, guided model
  install, Detection compatibility check and Model Evaluation diagnostics now share one provider
  sweep: `packaged by image ∩ detected on host ∩ supported by model`. It isolates and tests ONNX
  CPU/CUDA plus OpenVINO CPU/GPU/NPU as applicable, compares up to 24 real bird images against a CPU
  baseline, records median inference latency and the fastest verified provider, applies that
  recommendation only after model activation succeeds, and never lets
  OpenVINO CPU hide CUDA in the full image. The setup wizard validates only its selected model;
  Diagnostics can still opt into downloading and testing all models. Compatibility matrices are
  now downloadable through their API route and compatibility-only summaries are populated, fixing
  empty wizard results and stuck fast-completion/error polling. Each model failure is contained so
  the rest of a sweep completes, subprocess timeouts/crashes produce actionable results, failed
  reruns invalidate stale passes, and validation evidence is scoped to the exact image flavor. The
  wizard defaults to the fastest result and offers only providers that passed for its selected model.

## [2.14.0] - 2026-07-20

### Added
- **BirdNET history now connects matching sound and video evidence.** Completed automatic video
  classifications are matched by scientific name, configured time window, and camera/audio source
  mapping; a compact accessible icon opens the exact visual detection. The leaderboard also links
  directly to the full listening history, and event deep links resolve independently of pagination.
- **Distant birds can now be identified from the best high-quality crop automatically.** YA-WAMF
  classifies Frigate-hint and detector crops from several independent clip frames using the active
  model's declared input contract, then promotes only a clear multi-frame consensus. This can
  upgrade an Unknown Bird or strengthen the same existing species, while manual tags, conflicting
  known identifications, low-confidence crops, single-frame duplicates, and ambiguous competing
  results remain untouched. The supporting evidence remains in the saved snapshot candidates,
  deep-video job state stays independent, and `/health` reports refinement outcomes.
- **HQ snapshot recovery now has persistent bounded retry state.** Missing or unusable upstream
  media backs off for five, fifteen, and forty-five minutes and becomes terminal on the fourth
  failed attempt instead of returning to an endless five-minute loop after every restart. The
  state is separate from classification identity, is deleted with its detection, and is cleared by
  a successful automatic or explicit regeneration.

### Fixed
- **Manual video reclassification now uses the video the owner can already play.** An explicit
  video request no longer stops after a confident snapshot preflight: it prefers the cached
  full-visit recording, accepts a decodable partial recording when the ideal window is shorter
  than requested, then tries the cached event clip before Frigate. A fetched full-visit clip also
  selects video reclassification even when stale event metadata still says `has_clip: false`.
  Snapshot analysis remains the defensive fallback only when every video source is absent or
  unusable; an invalid cached candidate is removed and the next video source is tried first. A
  successful cached-video run also clears stale `event_not_found` status.
- **Manual reclassification now treats model abstention as a safe outcome.** When video analysis and
  its snapshot fallback cannot produce a confident species, the API returns `no_result` without
  changing the existing identification instead of returning HTTP 500. Reclassification now emits
  exactly one terminal live event, reports genuine media/runtime failures separately, and keeps a
  video-to-snapshot fallback active rather than briefly presenting it as a failed job. All owner UI
  surfaces show the translated unchanged-result message.
- **Nearby BirdNET history now survives mixed source timezones.** BirdNET timestamps are normalized
  to UTC before indexed storage and an upgrade migration canonicalizes existing rows, fixing valid
  nearby detections being omitted when visual events used UTC while BirdNET-Go published a local
  offset such as British Summer Time. Detection details continue to query the configured persisted
  history and camera/source mapping rather than relying on the short-lived dashboard buffer.
- **Full-visit availability now means complete continuous coverage.** The Frigate capability check
  no longer mistakes long alert/detection retention for a contiguous recording timeline, requires
  an active camera with a real `record` stream role, and requires every selected camera to qualify.
  Per-camera retention correctly overrides the global value, and the UI reports the guaranteed
  minimum rather than the most optimistic retention. A quiet inline Settings status now names each
  affected camera and explains the exact corrective action, while an already-enabled setting can
  still be switched off safely.
- **Late BirdNET detections now appear in visual detection details.** Opening a detection checks
  persisted audio history with the configured time window and camera/source mapping, even when no
  audio hint was stored during visual ingest. Nearby sounds remain clearly separate from a confirmed
  visual/audio species match, and rapid previous/next navigation cannot show stale audio context.
- **Guest detection details no longer expose an unusable reclassify action.** The low-confidence
  video-result notice now applies the same owner-access guard as every other mutation control.
- **Image classification evidence is now kept in its correct domain.** Manual species corrections
  are protected by the same SQL statement that performs any automatic write; Frigate object score
  is no longer treated as sublabel confidence; local inference runs before a trusted Frigate
  fallback; BirdNET-Go confirmation no longer replaces visual confidence; and MQTT `update` can
  recover a missed `new` event without repeatedly classifying detections that already exist.
- **Deep-video classification now abstains on temporal ambiguity.** At least three frames must be
  evaluated, low-confidence and non-species frames count as abstentions, and a species needs at
  least two supporting frames plus 60% of evaluated frames. Confidence is the supporting-frame
  median, preventing one extreme frame from determining the visit. Full frames, valid Frigate-box
  crops, and detector crops now build independent temporal consensuses rather than becoming extra
  votes; conflicting representations cause an abstention, while agreeing representations select
  the strongest evidence. The exact winning input is persisted and shown in detection details, and
  snapshot fallbacks are labelled as snapshots rather than presented as video evidence. Snapshot
  provenance follows any model-driven crop that actually reached preprocessing, while cache
  metadata continues to describe the retained media; historical backfill no longer assumes an
  ended Frigate event honoured the live-only `crop` query.
- **Best-available snapshot selection now rejects misleading crops without sacrificing the HQ
  frame.** Crops must retain usable detail and agree with the known detection identity (or repeat
  across independent frames before identity exists); sharpness, exposure, resolution, classifier
  evidence, and crop confidence share one ranking. The canonical and best full-frame candidates are
  retained even when the bounded candidate list is crowded.
- **HQ crop consensus now uses genuinely independent moments.** The snapshot worker no longer
  treats `target - 1`, `target`, and `target + 1` as three observations. It keeps a centre/track-
  weighted target, distributes the remaining slots across the tracked interval or central clip
  region, requires at least 250 ms between votes, and uses neighbouring frames only to recover a
  failed decode within the same slot. Frigate hint boxes follow the nearest timestamped path point
  on event clips; unaligned recording timelines fail safely to the model detector or full frame.
- **Inference failures can now activate provider recovery.** ONNX execution/output failures are
  typed instead of collapsing into an empty result, HQ candidate scoring uses supervised background
  admission in both in-process and subprocess modes, and TFLite signed-int8 tensors honour scale
  and zero point rather than being fed float bytes or misread as raw logits.
- **Playable short recordings are no longer deleted and downloaded again forever.** Measurable
  partial clips are retained and reused for HQ/video work, while stubs and unmeasurable corrupt
  media remain ineligible.
- **Deployment refresh recovery now shows a real, localized message instead of
  `error.deploy_refresh_required`.** The browser performs at most one automatic reload for each
  backend build it encounters, reports the frontend/backend identities and recovery action through
  client diagnostics, and emits only one warning for a mismatch that remains unresolved. A later
  deployment can still trigger its own bounded recovery attempt, without trapping a tab in a reload
  loop. This resolves #100 and explains why affected installations had no corresponding backend log.

### Changed
- **The Unraid template now makes the runtime/provider contract explicit.** It keeps the safe full
  image and in-app `Auto` selection as defaults, documents CPU/Intel/CUDA tags and Intel/NVIDIA host
  setup, and warns against environment overrides that would make the provider selector revert after
  restart. Image packaging, hardware exposure, selected provider, and active provider are presented
  as separate states.
- **Inference runtimes are now available as smaller provider-family images without changing the
  compatibility path.** Unsuffixed monolith tags remain the full CPU/CUDA/OpenVINO image, while
  additive `-cpu`, `-intel`, and `-cuda` tags package only the selected runtime family and retain
  CPU fallback. Every image reports its flavor separately from hardware availability, and an
  explicit provider/image mismatch is visible in classifier diagnostics. Runtime images no longer
  retain their build wheelhouse or install pytest, Coverage, and Ruff, reducing distribution size
  without changing `/config`, `/data`, models, migrations, or application behaviour. The dedicated
  Raspberry Pi image now explicitly uses the CPU dependency set and standalone LiteRT interpreter,
  while non-Linux ARM development environments retain their native TensorFlow package. Pinned Intel NPU driver assets
  are checksum-verified and required, preventing a full or Intel image from publishing with a
  silently incomplete runtime. Mutable flavor tags are now promoted only after every immutable
  image starts successfully and a full → CPU → full round trip preserves byte-identical application
  config, model artifact and model sidecar, SQLite integrity, Git identity, and an intentionally
  incompatible provider setting. Setup, troubleshooting, API, model-testing, development, and
  release documentation use the same packaging/availability/active-state vocabulary and preserve
  the established `YAWAMF_MONALITHIC_*` Compose variable spelling.
- **Routine dependency updates now keep runtime compatibility explicit.** Frontend charts use the
  ApexCharts 6 slim core rather than shipping its opt-in authoring feature set, telemetry changes
  are compiled in CI instead of merely installed, and GitHub workflows use setup-node 7. The
  x86-64 ONNX Runtime GPU dependency is capped to the validated CUDA 12 line until CUDA 13 packages
  are available from the normal package index; CI now declares coverage.py directly instead of
  carrying the unused pytest-cov plugin.
- **The full translation editorial sweep is complete across all nine catalogs.** Every locale has
  the same 1,981 leaf keys and matching interpolation tokens. Copied English enrichment guidance,
  accent-stripped settings and video-player strings, Russian open-source terminology, Japanese
  spacing, French punctuation spacing, stray catalog whitespace, and application-wide ellipsis
  typography have been corrected. A new CI gate catches encoding damage, whitespace, ASCII prose
  ellipses, known accent-loss regressions, French double-punctuation spacing, and sentence-length
  Latin-only copy in Japanese, Russian, or Chinese. This is an application/editorial review, not
  independent native-speaker certification; that limitation remains explicit for the 3.0 release.

## [2.13.0] - 2026-07-19

### Fixed
- **Owner diagnostics no longer expose internals or accept unsafe resource targets.** BirdNET-Go
  reachability validates an HTTP(S) base URL, rejects embedded credentials and redirect traversal,
  model-evaluation artifacts resolve only through existing canonical run directories, and classifier
  diagnostics keep exception details in server logs instead of returning tracebacks to the browser.
- **Logged-in sessions no longer grow progressively slower in long-lived tabs.** Authentication
  changes now replace the live Server-Sent Events connection and discard owner-only settings when
  a session becomes a guest session. Analysis queue status has one single-flight, adaptive poller
  instead of competing five-second loops, hidden tabs pause routine network work, and health,
  diagnostics, cache, analysis, and camera-preview requests have bounded timeouts. Camera preview
  images are fetched only while their popover is open rather than continuously in the background.
  Full-visit availability now performs one bounded follow-up check instead of re-probing every
  visible historical event indefinitely, keeps a finite event-state cache, and contains automatic
  fetch failures. Explorer requests cancel superseded pages without letting stale results overwrite
  current filters, shared detection loading is single-flight, and Leaderboard enrichment is
  concurrency-limited with stale loads aborted and its portrait cache bounded. Auth recovery and
  status endpoints now time out defensively; dashboard audio refreshes wait for the previous request,
  stop while hidden, and abort on navigation; slow Settings and model-download status checks cannot
  overlap and accumulate work.
- **Live camera previews remain owner-only when Guest Mode is enabled.** The latest-frame endpoint
  now enforces the same owner dependency as other administrative Frigate routes and returns
  explicit no-store headers, so an unauthenticated visitor cannot retrieve a current camera frame
  merely because read-only public browsing is enabled.
- **Authenticated tabs now converge safely after every dev deployment.** YA-WAMF compares the
  concrete frontend and backend Git identities instead of ignoring build metadata, registers the
  service worker against the exact build with uncached update checks, and rate-limits operational
  polls even if their lifecycle is retriggered. Existing `2.12.0` tabs are forced onto `2.12.1`,
  preventing stale owner sessions from flooding health and diagnostics endpoints and progressively
  slowing the interface.
- **The About page now matches the rest of the refreshed interface.** Its section, feature, step and
  resource icons use the same bordered, tinted chip as the Leaderboard and Species pages instead of
  a flat wash that nearly disappeared against the dark background, and its links and buttons now come
  from the shared button kit rather than hand-rolled styling, so their corner radius, surface and
  hover colour match every other page and follow the active colour theme.

### Added
- **Guided model install with on-hardware validation and device auto-tuning.** Setting up a
  classifier is now one guided wizard: **download** (with live progress in the dialog) → **run on
  your hardware** (pushes frames through the model, confirms valid output, and reports per-frame
  latency) → **find fastest device** (sweeps CPU / Intel GPU / NPU and sets your inference provider
  to the fastest one that passed) → **enable**. A model that has never been validated on this host
  can no longer be made active (the model already running and the bundled default are unaffected),
  so you find out a model does not run on your hardware at install time instead of when the next
  bird shows up. Validation works on every host — CPU-only, NVIDIA CUDA, and Intel/OpenVINO alike.

### Changed
- **Python lint and formatting now cover every tracked Python path, enforced in CI.** `ruff check`
  and `ruff format --check` previously ran only against `backend/` and `custom_components/yawamf/`,
  leaving `scripts/` and `tests/` unchecked; both now run repo-wide from the repository root, so a
  new top-level Python directory is covered automatically rather than silently skipped. The nine
  bare `except:` clauses this exposed in the Playwright end-to-end suite now catch the specific
  Playwright errors they were meant to tolerate, so a real failure surfaces instead of being
  swallowed by a fallback path. Remaining unused imports, empty f-strings, unused locals, a lambda
  assignment, and one-line conditionals in `scripts/` and `tests/` are cleared, and those files are
  formatted to the repo style.
- **A fresh install now opens in dark mode** instead of following the operating system setting, so
  the interface matches the shipped bluetit and classic-typography defaults out of the box. Anyone
  who has already chosen a theme keeps their choice, and Light / Dark / System remain available under
  Settings → Appearance.
- **Live camera status is now honest, lightweight, and useful before the viewer opens.** The header
  polls Frigate's stats feed through a normalized owner-only YA-WAMF endpoint instead of treating
  unfetched preview images as failed cameras: green means every camera is live, amber means a mixed
  result, red means every known camera is offline, and a neutral state covers checking or unavailable
  status. The preview is now one edge-to-edge camera surface with an overlaid name/status pill,
  touch-sized previous/next controls, keyboard navigation, click-outside/Escape dismissal, and
  infinite wrapping. Only the selected camera frame is fetched while the viewer is open, and hidden
  tabs suspend both health and frame work.
- **The Dashboard and About pages read more consistently.** The Dashboard overview no longer
  repeats the page title and subtitle inside its own card — it now leads with a "Last 24 hours"
  section header and a live indicator. The About page adopts the same calm section-header language
  used across the refreshed pages (a tinted accent icon beside each heading), quiets its feature
  badges and jump-links, and lists OpenVINO in the machine-learning stack alongside ONNX Runtime.
- **The interface leans harder on one calm teal identity.** Decorative accent colours that had
  drifted into the leaderboard (a violet, cyan, and sky section flourish) are folded back into the
  teal palette, while colours that actually carry meaning — chart-series keys, the temperature /
  wind / precipitation overlay legend, up/down trend deltas, and status — are kept exactly as they
  were. Section-icon shapes are unified, and a set of unused decorative style utilities (a hover
  card-lift, gradient stat text, an animated header line) is removed so nothing reintroduces the
  louder look.
- **The refreshed surfaces now share one typographic and control language.** Headings and labels
  across the Dashboard, Explorer, Species, BirdNET-Go History, and the detection detail dialog now
  use a single weight the interface font actually ships, so text no longer renders as a synthetic
  heavier weight on some screens than others. Section eyebrow labels are calm sentence case instead
  of loud all-caps, and the Explorer multi-select toolbar uses the shared button kit in the app's
  teal/emerald palette (with the destructive action still clearly styled as destructive) rather than
  one-off indigo and cyan controls.
- **The bcrypt 5 upgrade preserves access for existing installations.** Newly configured owner
  passwords are validated against bcrypt's 72-byte UTF-8 limit before they can be saved, while
  sign-in retains bcrypt 4's legacy truncation behaviour for existing longer passwords. Clear
  first-run and Security guidance prevents an accepted password from failing later at hash time.
- **The interface now arrives quickly instead of loading the whole application up front.** The
  entry bundle is reduced from roughly 2.4 MB to 157 KB by loading operational pages and
  translation catalogs only when they are needed. Fingerprinted assets are compressed and cached
  immutably, while the application document is always revalidated after a deploy. Fast route
  changes no longer flash a wall of skeletons; slower connections get one quiet status line, and a
  failed page or language download can be retried in place with an English startup fallback.
- **Explorer and detection details now put the visit before the interface.** Event filters and the
  timeline use quiet divided toolbars instead of stacked cards, pagination no longer adds another
  floating panel, and detection tiles keep their media-led hierarchy without lift, rotation, or
  pulsing confidence decoration. Detection details preserve the complete snapshot instead of
  cropping it again inside the dialog, collapse the Frigate event ID as technical context, and use
  restrained section dividers for audio, weather, and supporting evidence. The responsive dialog
  now fills small screens safely while retaining every video, HQ snapshot, species, and owner action.
- **The Dashboard is now a calm live observation desk.** A single first-run-inspired overview
  replaces the row of repeated metric cards, the newest camera visitor stays the visual anchor, and
  activity plus BirdNET-Go detections form a compact supporting rail instead of competing panels.
  Top visitors are a ranked, touch-friendly field list with circular species recognition portraits
  and no redundant heading glyph, while the Species metric uses a crisp field-guide feather instead
  of the ambiguous miniature bird mark. The separate discovery cards remain only where each
  detection is genuinely interactive.
  The Leaderboard now uses the same circular portraits in its featured record and both ranking
  layouts, keeping species recognition consistent across the application.
- **The service-unavailable screen now belongs to the current application.** The legacy warning card
  is replaced by the same restrained teal, typography, spacing, and application identity used by
  first-run setup. It explains that feeder data remains safe, checks recovery automatically every
  five seconds, shows progress on manual checks, and gives the operator a useful container-health
  next step. Operational polling now waits for a healthy backend instead of multiplying a startup
  outage into repeated failing requests.
- **High-quality snapshots now mean the best crop the system can produce.** Settings exposes one
  outcome-oriented control instead of separate HQ-frame and crop switches, with a compact detector
  readiness note. For each candidate frame, YA-WAMF evaluates Frigate's tracked-object crop and the
  installed crop detector, ranks every valid crop, and uses the strongest one; the full frame is
  kept only when no reliable crop exists. Legacy crop-source preferences remain API-compatible but
  can no longer silently force a worse image.
- **The Leaderboard now prioritises rankings over decoration.** A calmer field-journal layout
  replaces the repeated featured, highlight, performer, chart, and table cards with one featured
  record, a divided highlights strip, the complete rankings, and secondary analytics. Desktop keeps
  a semantic comparison table while phones get a native vertical ranking list instead of a
  900-pixel horizontal scroller. Numeric rank markers replace emoji medals, labels and controls are
  readable and touch-sized, source switching now genuinely reorders by Seen, Heard, or Both after
  deduplicating merged BirdNET species, and pressed-state / table-heading semantics make those
  controls clearer to assistive technology.
- **BirdNET-Go History now works as a listening log, not a card dashboard.** The summary is one
  quiet divided strip, filters sit directly above the primary detection record, and each page is a
  manageable 25 detections. Desktop keeps a semantic comparison table while the same rows reflow
  into a compact, spectrogram-led phone log without horizontal scrolling. Activity charts, top
  species, and source totals remain available as secondary evidence below the log; top-species rows
  open the same species-detail record as the Leaderboard. Restrained dividers, readable chart
  labels, honest loading/empty/error states, and in-place retry complete the view.
- **Species details now read as a field record, not a card dashboard.** The refreshed full-height
  mobile / wide desktop dialog leads with the feeder's own detection totals and recent sightings,
  then moves into the species photograph, reference material, wild-observation context, activity,
  and camera breakdown. Repeated coloured cards and duplicate headings are replaced by restrained
  dividers and one clear content hierarchy, while video affordances, focus states, reduced motion,
  body-scroll locking, readable labels, and in-place error recovery make the view work better by
  touch, keyboard, and assistive technology.
- **RoPE ViT-B14 can use validated Intel GPUs.** The registry now includes `intel_gpu` after the
  full Quark Arrow Lake-S sweep on OpenVINO 2026.2.1 compiled RoPE on CPU, GPU, and NPU, produced
  finite output on 12 real comparison images per device, and matched CPU top-1 on every GPU/NPU
  image. The older OpenVINO 2025.4 NaN evidence remains documented, so the per-host validation gate
  still decides whether a specific Intel GPU is safe before selection.
- **Host-validated model devices no longer raise contradictory config warnings.** The shared model
  registry remains conservative for hardware that has not been tested, but a provider proven by
  this host's isolated device sweep is now merged before classifier status is assembled. YA-WAMF
  therefore no longer reports an installed-provider warning while successfully running that same
  provider; unrelated model-sidecar warnings remain visible.
- **Validated ONNX models now advertise Intel NPU support.** The same Quark sweep adds `intel_npu`
  to the nine standalone ONNX classifiers that compiled, returned finite output, and matched CPU
  top-1 on all 12 real NPU comparison images. TFLite MobileNet stays CPU-only, and regional
  Small/Medium families remain unflagged until EU and NA artifacts are recorded independently.
- **Classifier cropping and cropped thumbnails are now clearly separate.** Classifier crop-on/off
  policy remains automatic and evidence-based per model. The subtle **Cropped thumbnails**
  disclosure reports the automatic Accurate → Fast fallback and detector readiness instead of
  asking users to choose an implementation tier. The crop-policy harness rejects runs where crop-on
  silently fell back to full frames.
- **Every connection test now looks and behaves the same.** The AI model test, the Frigate & MQTT
  connection test, the BirdNET-Go test, the BirdWeather test, and the Discord / Telegram / Pushover /
  Email notification tests all use one shared guided dialog with a stepped checklist that advances
  as each check passes. Settings → Integrations also gets calmer
  card headers with a subtle icon per service, and the settings navigation drops its blue accent
  stripe for the same teal/emerald used across the rest of settings.
- **Settings panels read more consistently.** Each panel card now leads with a matching icon and,
  where it helps, a one-line summary of what it does. Settings → Detection opens with a short
  description and keeps its confidence slider up front, with model management, fine-tuning, and
  runtime diagnostics tucked into their existing advanced sections.
- **Fewer rarely-touched options up front.** Settings → Connection now tucks the full-visit
  recording-clip feature behind an advanced disclosure (basic "fetch clips" stays visible), matching
  how Authentication already hides session expiry, trusted proxies, guest day-windows, rate limits,
  and the external URL. Anything hidden this way still has an environment-variable override.

- **Telemetry opt-in moved into first-run setup.** The standalone telemetry banner is gone; new
  installs are asked once, as a clear opt-in step in the guided wizard (off by default, no personal
  data). Existing installs enable it any time from Settings.

### Documentation
- **Every environment variable is now documented.** A new
  [Environment variables](docs/setup/environment-variables.md) reference lists every override the
  config loader reads — names, defaults, and the handful of settings that are UI/file-only —
  linked from the configuration guide and docs index.

### Fixed
- **Owner sessions no longer slow down under an active background job.** Operational polling is
  isolated from the reactive job state it updates, preventing a feedback loop that could flood the
  browser and backend with health, cache, analysis, and diagnostics requests. Startup, timer, and
  tab-focus triggers now share each in-flight request instead of starting overlapping work.
- **Optional runtime benchmarking can no longer strand application readiness by default.** The
  synthetic accelerated-versus-CPU comparison is now opt-in through
  `CLASSIFIER_RUNTIME_BENCHMARK_ENABLED`; model activation validation, accelerator self-tests, and
  runtime health fallback remain active. This prevents a slow OpenVINO CPU baseline probe from
  holding Uvicorn before it can serve `/health` or the API.
- **High-quality crop generation recovers from real detector misses and restarts.** The accurate
  detector now retries with the fast tier after no-candidate, low-confidence, too-small, invalid-box,
  or inference-failure outcomes—not only when its model file is unavailable. A bounded background
  reconciliation pass also reschedules recent detections that lost their in-memory HQ job during an
  application restart, while leaving completed and manually reverted candidate sets alone. Health
  diagnostics now report the automatic policy, selected source counts, and recovered-job count.
- **The BirdNET-Go test now actually checks BirdNET-Go.** It previously only published to MQTT and
  injected a mock detection into YA-WAMF's own pipeline — never touching BirdNET-Go. When a
  BirdNET-Go URL is configured, the test now first confirms the BirdNET-Go server answers over HTTP,
  then checks the MQTT broker, then the detection pipeline — three honest, separate steps.
- **The AI model diagnostic now dims the whole screen and steps through its checks.** When you
  tested a model, the frosted backdrop stopped short of the top of the page — the running-jobs banner
  showed straight through it. The dialog is now rendered above all page chrome, so the blur covers
  the entire window like the first-run setup. It reads calmer too: the five checks are one connected
  list that reveals a step at a time as each one resolves (a step only turns green when its check
  actually passed), instead of five separate cards appearing at once.
- **Settings → AI leads with what you came for.** The panel now opens on Model Configuration
  (enable, provider, API key, model, and test) with a matching icon, and the 30-day usage figures
  move to a collapsed section underneath. The "get an API key" provider links only appear until a
  key is saved, so a configured install stays uncluttered.
- **Stable installs now pull the stable image.** The recommended monolithic Compose file and
  `.env.example` now default to `:latest`; following the README or Getting Started guide no longer
  starts the potentially unstable `:dev` channel unless you explicitly select it. The first-run and
  password-reset documentation now also matches the guided setup state machine, including the two
  fields required to reopen setup safely after a lost password.
- **AI provider failures are no longer saved as naturalist notes.** Retryable OpenRouter failures
  now keep their HTTP status and optional `Retry-After` header through the event, leaderboard, and
  conversation routes, while failed event analysis leaves the cached analysis empty. Gemini
  exception messages also redact API keys embedded in request URLs.
- **Bird crops now actually appear as the event image.** The displayed snapshot now evaluates every
  available crop source (Frigate box and detector model), chooses the strongest valid crop, and uses
  the full frame only when no crop could be produced. Previously
  `frigate_hints_first` silently fell straight to the full frame whenever the Frigate event was
  unavailable (common on feeder cams, and with short event retention), so the model crop was
  generated but never shown. Small crops are no longer suppressed in favour of the full frame.

### Added
- **Guided AI model diagnostic:** Settings → AI now opens a wizard-style diagnostic when testing a
  model. It reports configuration, provider availability, vision input, five-frame request
  admission, and response generation as separate stages; preserves retryable 429/503 details and
  `Retry-After` guidance; and sends five representative 1280×720 JPEG frames so the check matches
  the production frame count, dimensions, and approximate payload size.
- **Current LLM model selection:** Settings now offers the current provider families: Gemini 3.1
  (`gemini-3.1-flash-lite` and the Pro preview), OpenAI GPT-5.6 (Sol alias, Terra, and Luna), and
  Claude Opus 4.8 alongside the current Sonnet/Haiku tiers. OpenRouter presets use its verified
  provider-specific slugs. Stored legacy presets migrate to current equivalents, the backend
  default is Gemini 3.1 Flash-Lite, and pricing/help documentation is synchronized.
- **Translation contract gate:** The 3.0 translation review has started with a full structural
  comparison of every locale against `en.json`. The frontend test suite now rejects obsolete
  extra keys and any new missing keys beyond the explicit baseline, preventing translation
  drift from silently growing while the remaining Audio History, update, telemetry, and advisory
  strings are translated in reviewable batches. The first batch adds shared Audio History
  navigation, apply/pagination controls, and Intel NPU/public-dashboard telemetry copy in all eight
  non-English locales. Update messaging, the Frigate media-health advisory, and the Audio History
  subtitle are also translated. Dashboard audio copy, Leaderboard source controls, and the full
  Audio History surface complete the remaining work: all eight non-English locales now exactly
  match `en.json`, with no missing or extra keys. The contract also verifies interpolation
  placeholders across every translated string. The language-quality pass has also localized the
  Gemini, OpenAI, and Claude key-acquisition actions in every locale, plus the Japanese orientation
  labels, with semantic regression coverage for the provider actions. A measured sweep confirmed no
  full English sentences survive untranslated in any locale (the byte-identical strings that remain
  are brand/protocol names, URL/host placeholders, and legitimate cross-language cognates), so the
  residual review is a per-language native editorial polish rather than missing translations. To keep
  it from regressing, a baseline ratchet (`locales.identical-baseline.json` +
  `locales.untranslated-regression.test.ts`) now fails CI if any *new* user-facing string lands
  byte-identical to English, guiding the change to either translate it or record a genuine
  brand/cognate in the baseline.
- **Multi-part first-run setup wizard (re-runnable):** The one-screen first-run prompt is now a guided, multi-step wizard that walks a new install through language, admin account, Frigate & MQTT connection (with a live test), cameras & detection threshold, classifier model with on-hardware validation (detected accelerators + a device-sweep compile/latency check), automatic best-available snapshots, and optional integrations, ending on a review screen. Every step is skippable, shows determinate progress, and validates in place. Crucially it is **re-runnable at any time** from Settings → Data → Setup wizard: it opens on a section map (Ready / Needs attention / Optional, from the new `GET /api/setup/state`) so you can jump straight to one section and reconfigure it — each step writes only its own slice through the secret-preserving settings write, so re-running one section never touches the others. Built to the codified UI/UX standard (Nielsen wizard/onboarding guidance, WCAG 2.2 AA).
- **Researched engineering standards codified:** Two authoritative-sourced standards now govern how the project is built, ahead of the 3.0 code-quality review and UI refresh. [`docs/standards/code-quality.md`](docs/standards/code-quality.md) sets the code-craft bar for the stack (PEP 8/typing + async + layering for Python/FastAPI, strict TypeScript with no `any`, and disciplined Svelte 5 reactivity — `$derived` before `$effect`), and [`docs/standards/ui-ux.md`](docs/standards/ui-ux.md) sets the interface bar (Nielsen's 10 usability heuristics, WCAG 2.2 Level AA accessibility, and Refactoring UI visual craft). The enforceable rules are pulled into `CLAUDE.md` §4 and §5; both standards cite their sources.
- **In-app update prompt:** YA-WAMF now detects when a newer build is available and surfaces it — a calm banner (with a link to the release notes) plus a small icon-only indicator in the sidebar status area (an upgrade icon with a pulsing accent and an on-hover version tooltip) — so installs on old builds know to update. It's a *notification only*: YA-WAMF never updates itself; pulling the new image stays with your container orchestrator. It's **channel-aware** — branch images compare against the matching D1-published branch row (`dev` or `main`), while release images compare against the D1-published `stable` row, so a dev box is never nagged about releases. The telemetry worker's `/version` endpoint reads those CI-published rows from D1 as the source of truth. It's a single anonymous request with no telemetry payload — works even with telemetry disabled — and degrades silently if the check fails. Disable via `SYSTEM__UPDATE_CHECK_ENABLED=false`.
- **Recording-frame classification fallback:** When a detection has no snapshot, thumbnail, or cached image, YA-WAMF now extracts a frame from Frigate's continuous recording at the detection moment and classifies that instead of dropping the detection outright. This targets the fleet's most common real failure (`drop_classify_snapshot_unavailable`, seen on 8 of 13 telemetry installs) — briefly-tracked birds whose event snapshot is never persisted are usually still in the recording. On by default (`frigate.recording_frame_classification_fallback`); requires Frigate recordings, and falls through to the existing drop behaviour when the recording isn't retained. See [the design note](docs/plans/2026-07-10-recording-frame-classification-fallback.md).
- **In-app "Event Not Found" guidance:** The Errors/diagnostics page now shows a calm advisory when a material share of recent detections are being dropped because Frigate had no snapshot/media for them (≥15% over a real sample), explaining the likely cause (briefly-tracked birds that never persist, or short recording retention) and linking to the [Frigate Event-Not-Found guide](docs/troubleshooting/frigate-event-not-found.md). This helps users fix the root cause rather than silently losing history; it stays hidden until the rate is genuinely elevated.
- **Unraid Community Applications repository profile:** Added `ca_profile.xml` at the repository root — the maintainer/overview metadata (non-empty `<Profile>`, icon, project link) that Community Applications requires for a new repository submission. Uses the current `<CommunityApplications>` schema and complements the existing `unraid/yawamf.xml` Docker template.

### Changed
- **Settings navigation now follows the feeder workflow.** The flat eleven-tab strip is grouped into
  Feeder pipeline, Intelligence & sharing, Operations, and Interface sections on desktop, with the
  same structure exposed as native option groups on mobile. Desktop destinations are real links with
  consistent outline icons, 44-pixel targets, visible focus, and a non-colour active cue. The
  Connection camera selector now uses separate native buttons instead of nesting preview and role
  actions inside a simulated button, and preview loading/errors are announced. Detection has been
  reduced from up to five peer-level cards to two: active model, confidence, and species exclusions
  stay visible, while model management, fine tuning/video recovery, and hardware diagnostics sit
  behind focused disclosures. The grouped navigation is now one quiet wizard-style surface instead
  of four competing cards. Model Manager has also been rebuilt around selection, readiness, best fit,
  and one download/activate action, with architecture, providers, runtime health, and automatic image
  preparation in Technical details. Runtime warnings still surface immediately. The same treatment
  now covers every Settings tab: optional AI,
  integration, notification, authentication, and public-access fields render only when enabled;
  telemetry, appearance extras, AI usage, data maintenance, and destructive actions use focused
  disclosures; active maintenance work reopens its controls automatically; and Enrichment status is
  a compact divided list instead of nested cards. Structural card emoji and sub-12-pixel Settings
  text have been removed while preserving the Blue Tit theme and existing configuration contract.
- **Classifier crop policy is now automatic and evidence-based.** Every classifier and EU/NA family
  variant has an explicit policy from a 4,032-classification Quark sweep of the production pipeline.
  Classifier crop mode and crop source are no longer routine Settings controls. Crop-detector tier
  remains a separate cropped-thumbnail quality choice. The app
  registry is authoritative over stale installed sidecars, the upstream release sidecars carry the
  same defaults for new downloads, and legacy override fields remain API-compatible but are ignored
  during normal runtime. The feeder harness can select EU or NA explicitly for repeatable retests.
- **Code-quality review — owner debug API:** Started the roadmap's file-by-file review with the
  contained owner diagnostics surface. Debug endpoints now publish explicit response models,
  database counts live behind a repository instead of router-level SQL, model-directory inspection
  runs outside the async event loop, and configuration redaction is a pure tested transform using
  the standard `***REDACTED***` marker. Owner-only access remains unchanged.
- **Code-quality review — formatting baseline:** Formatted the two remaining backend files that
  fell outside the Ruff baseline, making the repository-wide Python format check clean before the
  deeper service and router review batches.
- **Code-quality review — live updates:** Removed application-level `any` from the root SSE wiring
  and live-update coordinator. Untrusted JSON is now accepted as `unknown`, narrowed into explicit
  event contracts, and normalized before reaching the detection store; health, notification, logger,
  and translation dependencies now carry their real types. Added regression coverage for required
  detection-field normalization.
- **Code-quality review — API and operational stores:** Replaced permissive payload types across
  maintenance/system clients, detection state, health cards, incident reconciliation, diagnostics
  snapshots, and reclassification recovery. External data now enters these modules as `unknown` or
  generated API types and is narrowed through small record helpers before property access.
- **Code-quality review — shared components:** Added explicit contracts for navigation items,
  settings tabs, camera roles, model runtime health, UI events, timers, translation callbacks, and
  notification error payloads. This removes another set of application-level `any` escapes from the
  reusable component layer while preserving existing behavior.
- **Code-quality review — chart and map adapters:** Contained dynamic vendor behavior at the
  ApexCharts and Leaflet adapters with typed constructors, instances, map layers, DOM extensions,
  and guarded option records. Chart and map consumers no longer inherit `any` from those libraries.
- **Code-quality review — Events and Health:** Added explicit date-filter admission, reusable bird
  naming inputs, structured diagnostics-health metrics, and safe unknown-error extraction. The two
  page surfaces no longer rely on `any` for URL state, API failures, or health payload traversal.
- **Code-quality review — Species analytics:** Typed the complete leaderboard chart pipeline,
  including weather lookup keys, comparison series, Apex options/axes/tooltips, stable config
  serialization, chart capture, temperature units, and analysis errors. The page no longer uses
  application-level `any`.
- **Code-quality review — Audio and detail modals:** Typed Audio History chart options and removed
  permissive casts from detection/species enrichment, conversations, iNaturalist actions, manual
  tagging, snapshot repair, and owner actions. Errors are now narrowed consistently from `unknown`.
- **Code-quality review — Settings and frontend type gate:** Replaced Settings casts with explicit
  domain normalizers for themes, inference providers, retention modes, and missing-media policy;
  standardized unknown-error handling and typed shared input attributes. A new source audit test
  rejects explicit `any` anywhere in application TypeScript/Svelte outside generated contracts.
- **Code-quality review — backend endpoint contracts:** Started the backend API pass by giving the
  initial-setup, logout, Settings integration tests, Settings import/update, and video-circuit reset
  actions explicit response contracts and return annotations. Classifier status, upload tests,
  rich classification, runtime probes, and owner diagnostics now publish contracts as well.
  Backfill reset/status, regional model-family resolution, update status, species-cache clearing,
  and AI-usage clearing are also generated into the client contract. The Events list/delete/manual
  tag routes and model-evaluation run actions now complete the pass; the evaluation artifact route
  is explicitly documented as a file response.
- **Code-quality review — persistence boundaries:** Moved cache-cleanup event enumeration and manual
  species corrections behind `DetectionRepository`, and moved logout's OAuth-token purge into a
  dedicated repository so these HTTP routes no longer own SQL statements. The eBird export query
  and date filtering now live in `EbirdRepository` as well. Species taxonomy/cache/search queries
  and the complete video-share lifecycle have also moved into focused repositories, leaving no
  direct database execution in the HTTP router layer.
- **Code-quality review — classifier download I/O:** Moved model-directory operations, archive
  extraction, model/label writes, and synchronous classifier reloads off FastAPI's async event loop.
- **Code-quality review — async blocking I/O:** Offloaded database backup/migrations, image decode
  and synchronous inference entry points, temporary video work, media-cache retention scans,
  model-evaluation artifact/image operations, model discovery/activation, and AI recording reads.
  These paths no longer stall unrelated requests while performing filesystem or CPU-bound work.
- **Code-quality review — backend architecture gates:** Added permanent source audits for endpoint
  response contracts, repository-only database execution, complete repository signatures, async
  blocking I/O, untracked TODO/FIXME notes, and stray `print()` calls. Binary, streaming, redirect,
  and downloadable routes now explicitly declare their response classes.
- **Code-quality review — test isolation:** Kept the video-classification scheduler importable with
  the lightweight classifier doubles used by pressure tests while retaining the production live
  classifier resolver, and regenerated both committed OpenAPI artifacts after response classification.
- **Code-quality roadmap complete:** Finished the file-by-file frontend/backend review and closed
  the roadmap item. Final verification: 1,390 backend tests passed with 79% coverage (65 expected
  platform/model skips), 408 frontend tests passed, Svelte check was clean, the production build
  succeeded, and lint, formatting, migrations, docs, OpenAPI, and generated client checks passed.
- **API contract — typed integration responses:** The email OAuth authorize/disconnect/test and iNaturalist OAuth authorize/disconnect/submit endpoints now declare `response_model`s, so the exported OpenAPI schema carries their real response shapes instead of an untyped body. The SPA's `integrations.ts` now derives its request/response types straight from the generated contract (shared `OAuthAuthorizeResponse`/`MessageResponse` models), removing the last hand-written DTOs in that module. No behaviour change — response bodies are unchanged.
- **API contract — typed species/eBird/seasonality responses:** The species list (`/api/species`), species search (`/api/species/search`), eBird nearby/notable (`/api/ebird/nearby`, `/api/ebird/notable`), and iNaturalist seasonality (`/api/inaturalist/seasonality`) endpoints previously returned untyped `dict`s, so the generated OpenAPI types came out `unknown`. They now declare `response_model`s (`SpeciesCountItem`, `SpeciesSearchResult`, `EbirdObservation`/`EbirdNearbyResponse`/`EbirdNotableResponse`, `SeasonalityResponse`), and the SPA's `species.ts` consumes the generated types for search, eBird, seasonality, and the detections timeline. One small shape normalisation: an eBird observation's `thumbnail_url` is now always present (null when thumbnail enrichment is unavailable) rather than conditionally omitted — the UI already treats null and absent identically.
- **Health telemetry — diagnosable critical failures:** Critical ingest-pipeline stage failures now report the exception type and stage in their anonymised `sample_context` instead of an empty `{}`. The context previously carried only the free-text error message, which the telemetry sanitiser strips (it isn't allow-listed), so fleet health data recorded *that* a stage failed but never *why*. The exception class (`error_type`) and `stage` are already allow-listed and safe, making these failures triageable across installs; the free-text error is still kept locally for the in-app Errors view. (Severity is already calibrated — `filter_*` drops are informational and excluded from health reports.)
- **Frontend toolchain:** Upgraded the UI build/test stack (supersedes the individual Dependabot bumps). Vite 8 uses the Rolldown bundler, so `manualChunks` moves to the function form (keeping `apexcharts` in its own chunk); the Docker frontend build stages move from `node:20` to `node:22` (LTS) to meet the new engine floor. TypeScript is held on the 5.9 line: TypeScript 7's native compiler is not yet supported by `svelte-check`, so that Dependabot bump is deferred. Rollback record (from → to):
  - `vite` ^5.1.4 → ^8.1.4
  - `@sveltejs/vite-plugin-svelte` ^4.0.0 → ^7.2.0
  - `vitest` ^2.1.9 → ^4.1.10
  - `typescript` ^5.4.0 → ^5.9.0 (held on 5.x; TS 7 deferred)
- **CI:** Bumped workflow actions to Node 24-capable versions (`docker/build-push-action` v6→v7, `actions/checkout` v5→v7, `actions/setup-python` v5→v6), clearing the "Node.js 20 is deprecated" runner warning on the image-build jobs.
- **Backend dependencies:** Updated the backend stack (consolidating the Dependabot bumps). The OpenAPI artifacts are regenerated for FastAPI/Pydantic's more compact schema output (no endpoint changes), and the aiosqlite test-teardown daemon-thread shim now handles both the pre- and post-0.20 threading models. Rollback record (from → to):
  - `fastapi` 0.109.2 → 0.139.0 (pulls `starlette` 0.36.3 → 1.3.1)
  - `pydantic` 2.6.1 → 2.13.4; `pydantic-settings` 2.2.1 → 2.14.2
  - `uvicorn[standard]` 0.27.1 → 0.51.0
  - `aiosqlite` 0.19.0 → 0.22.1
  - `aiomqtt` 2.0.1 → 2.5.1 (pulls `paho-mqtt` 1.6.1 → 2.1.0)
  - `alembic` 1.13.1 → 1.18.5
  - `httpx` 0.27.0 → 0.28.1; `python-multipart` 0.0.9 → 0.0.32; `slowapi` 0.1.9 → 0.1.10
  - `cryptography` 45.0.7 → 49.0.0; `aiosmtplib` 3.0.1 → 5.1.2
  - `openvino` `>=2025.4.0,<2026.0` → `>=2026.2.1,<2027.0`
  - `pytest` 8.0.0 → 9.1.1 (companion: `pytest-asyncio` 0.23.5 → 1.4.0, required because pytest 9 dropped `FixtureDef.unittest`)
  - `pyjwt` 2.8.0 → 2.13.0; `google-auth` 2.27.0 → 2.55.2; `google-auth-oauthlib` 1.2.0 → 1.4.0; `jinja2` 3.1.3 → 3.1.6 (security)
- **Telemetry worker dependencies:** Updated the Cloudflare Worker toolchain (validated with `wrangler deploy --dry-run`). Rollback record (from → to):
  - `hono` 3.12.12 → 4.12.29
  - `wrangler` 3.114.16 → 4.110.0
  - `@cloudflare/workers-types` 4.20260103.0 → 5.20260710.1
- **Setup wizard model step:** The model step now lets owners choose the classifier model, inference provider, and image execution mode from the wizard, with inline notes about the model's intended hardware/runtime profile. Hardware validation now leaves an explicit success/partial-success result instead of only showing transient progress.

### Fixed
- **Update prompt channel source-of-truth:** CI now publishes built branch versions (`dev`, `main`) and tagged releases (`stable`) to D1, and the app compares against the D1 row for the installed `APP_BRANCH`. Release-tag images identify as `stable`, so stable installs are not compared against moving branch heads.
- **Setup wizard overlay scroll:** Opening the setup wizard now locks background page scrolling; only the wizard body scrolls.
- **Setup wizard model step consistency:** The classifier-model step now follows the same pattern as the other wizard steps — it gates its content on load (no flash of empty controls), uses the shared `select-base` control styling, and its footer **Continue** commits the model/provider/execution-mode choices before advancing (the redundant in-body "Save model choices" button is gone). It is also skippable, keeps the bundled default when skipped, and disables Continue with a clear note when the chosen model still needs downloading. The on-hardware validation action stays in-step, mirroring the connection step's in-body test.
- **Duplicate update indicator:** The update-available indicator now appears only in the sidebar status cluster; the duplicate copy in the page header has been removed (the dismissible update *banner* in the main column is unchanged).
- **Frontend production logging:** Browser warning/error log contexts now strip `Error.stack` in production builds while preserving error name and message.
- **Camera status hidden on installs with no camera list:** An empty `cameras` list means YA-WAMF monitors *all* cameras, but the header camera-status indicator (and the setup wizard's camera preview) keyed only off the explicit list — so all-cameras installs saw the plain icon with no online/offline dot or count. Both now fall back to the cameras actually producing detections (via `/api/events/filters`) when the list is empty; the wizard also previews those cameras with an "Add these" shortcut to pin them.
- **Blocked species could reappear via video analysis or a slow taxonomy lookup ([#77](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/77)):** Blocking is enforced at ingest and again after taxonomy enrichment, but two paths could let a blocked species through under a *different name variant*. Auto video analysis promoted a detection using the raw video label only — it never resolved taxonomy, so a species blocked by scientific name or `taxa_id` wasn't recognised when the promoted label was a common-name/localised variant. Separately, when the live taxonomy lookup at save time failed or timed out, the re-check collapsed to raw-label matching and missed variants. Both blocked-species checks now bridge identity through the taxonomy cache (a local read that can't hang on the network) before deciding, so a species blocked under any one name/ID is caught across the ingest, save, and video-promotion paths. Abstention/unknown labels are never enriched.
- **CI:** A Cloudflare API/permission failure while publishing the built version to the update endpoint no longer fails the whole image build. The D1 version publish is best-effort for image publishing, but D1 remains the update prompt's source of truth — so the step now emits a warning instead of erroring after the images have already been built and pushed.
- **CI — version publish simplified to token-only auth:** The `publish-version` job no longer passes `CLOUDFLARE_ACCOUNT_ID`; wrangler infers the single account from the API token, removing a fragile secret from the path. Note: publishing also requires the `CLOUDFLARE_API_TOKEN` to have **no Client-IP restriction** — an IP-locked token is rejected from GitHub-hosted runners (`code 9109`, "cannot use the access token from location …"), which silently freezes the update-prompt's D1 source of truth at an old commit and nags up-to-date `dev` installs to "update". Use a token scoped to D1 Edit with IP filtering disabled.
- **CI:** The backend test job no longer hangs after a passing run. aiosqlite connection worker threads left open across pytest-asyncio event loops kept the interpreter alive after the tests finished, so the `timeout` wrapper killed the run (exit 124) despite every test passing. Test setup now marks those worker threads daemon so the process exits promptly once testing completes.
- **Security logging:** The "Authentication enabled over HTTP" warning no longer fires for internal/private clients (loopback or RFC1918/link-local addresses). In the monolithic image the bundled nginx proxies to the backend over loopback, and Docker-network services (e.g. the Home Assistant integration) poll the API over internal HTTP — none of which exposes credentials to an untrusted network. The warning is preserved for genuinely exposed cases: a public client over HTTP, or a trusted reverse proxy reporting that the real client's leg was plaintext.

## [2.12.0] - 2026-07-09

### Added
- **Telemetry:** The opt-in telemetry now reports Intel NPU availability (`intel_npu_available`), and the aggregate dashboard is public, cached, and restyled to match the app (teal brand, Instrument Sans / Bricolage Grotesque). It shows the NPU accelerator alongside GPU/CUDA/OpenVINO. Linked from **Settings → Connections → Telemetry** and [the telemetry docs](docs/features/telemetry.md); only anonymous fleet-wide aggregates are exposed.
- **Unraid (#56):** Added a Community Applications Docker template (`unraid/yawamf.xml`) and an [Unraid setup guide](docs/setup/unraid.md) so Unraid users can install the monolithic image with prefilled ports, `/config` and `/data` paths, and Frigate URL. The container runs as `nobody:users` (`--user 99:100`) to match Unraid's default appdata ownership (the image does not honour `PUID`/`PGID`), and ships no empty `Device` entry (Docker rejects `--device=''`); Intel GPU/NPU acceleration is added by attaching `/dev/dri` or `/dev/accel/accel0` manually. Verified the image starts healthy as uid 99:100.
- **BirdNET (#53):** Added a persist-time confidence floor for BirdNET-Go audio detections (`frigate.audio_min_confidence`, default `0.0`). Detections below the threshold are neither buffered for correlation nor stored, completing the configurable low-confidence filtering from the audio-history request.
- **BirdNET (#53):** Added a persisted Audio History view backed by the existing BirdNET-Go detection table, including filterable history, confidence/source/species filters, top heard species, source rollups, and hourly activity summaries separate from visual feeder detections.
- **BirdNET (#53):** Polished the audio history surfaces. The Species leaderboard now merges BirdNET-Go "heard" counts alongside camera "seen" counts with a Seen/Heard/Both toggle and surfaces audio-only species (new `GET /api/audio/species` endpoint). The Audio History view gains real charts — a daily activity timeline, time-of-day distribution, species mix donut, richer top-species cards, and per-detection spectrogram thumbnails. The dashboard audio widget adds an at-a-glance strip with today's heard count, species count, and an hourly sparkline.
- **BirdNET (#53):** The Audio History "Top heard species" cards now show a species recognition thumbnail, reusing the same lazily-loaded species imagery as the visual leaderboard and degrading silently to a placeholder when enrichment is unavailable.
- **Classifier:** Intel NPU (OpenVINO) inference provider support. The classifier can run the `rope_vit_b14` model on an Intel "AI Boost" NPU (`/dev/accel`); it was validated on Arrow Lake at f16 with top-5 output matching CPU exactly. The NPU is surfaced in classifier status, the runtime hardware probe, and the Settings device picker (shown as verified or unverified per host), and the runtime falls back to OpenVINO CPU when the NPU is requested but unavailable.
- **Home Assistant (#54):** Sidebar panel served through a Home Assistant ingress proxy. The integration registers a "YA-WAMF" sidebar entry that proxies the authenticated dashboard under `/api/yawamf/ingress`, rewrites root-relative asset and API paths, and injects the app base path so the SPA's API calls resolve through the proxy.
- **API:** Build-time OpenAPI artifact (`backend/openapi.json`) exported by `backend/scripts/export_openapi.py`, with a CI drift check so the published API contract stays in sync with the routers under `backend/app/routers`.
- **Docs & governance:** Added a documentation standard (`docs/documentation-standard.md`), a hardware-acceleration setup guide covering the Intel NPU / Intel GPU / CUDA providers, and `AGENTS.md` and `CODE_OF_CONDUCT.md` governance files.
- **CI:** Pull-request CI now runs Ruff linting over backend and Home Assistant integration Python code, and reports backend coverage with the existing floor so regressions are visible before merge.
- **Events API:** Added a documented lightweight `fields=list` event-list shape for clients that only need list-card data, preserving the full event response by default.
- **CI:** Added PR-focused backend/frontend/docs checks, CodeQL scanning for Python and TypeScript, and Dependabot updates for Python, npm, Docker, and GitHub Actions dependencies.

### Changed
- **Diagnostics:** Expected, config-driven event drops (`filter_*` — low confidence, blocked labels/species) are now recorded as informational rather than warnings, so they stay out of the health telemetry and no longer bury genuine failures on the Errors page. Health-issue reporting already excludes `info` severity, so the ~40k occurrences of normal filtering that dominated the fleet health data will drop out. Informed by the [telemetry health review](docs/reviews/2026-07-09-telemetry-health-findings.md).
- **API contract:** Generated a frontend TypeScript contract (`apps/ui/src/lib/api/generated/openapi.ts`) from `backend/openapi.json` and migrated the SPA API clients (auth, stats, events, classifier/model, backfill, settings, maintenance, media-cache, taxonomy, timezone-repair, version, Frigate connection, reverse-geocode, diagnostics, audio, leaderboard, media) to the generated response/request types, with a CI freshness check so backend contract drift reaches the SPA during review.
- **CI:** Applied a Ruff formatting baseline across the backend and Home Assistant integration, added a `ruff format --check` gate, and raised the backend coverage floor from 20% to 60% (measured ~65%) so formatting and coverage regressions fail the build. Formatting-only commits are listed in `.git-blame-ignore-revs`.
- **Classifier worker:** The progress-emit timeout is now injectable (`progress_emit_timeout_seconds`, default unchanged) and the slow-progress test waits on observed state rather than fixed sleeps, fixing a deadlock that hung the test suite when run under `coverage`.
- **Contributing:** Rewrote `CONTRIBUTING.md` to point at the `CLAUDE.md` engineering contract, target everyday work at `dev`, and list the concrete backend, frontend, docs, migration, changelog, and CI expectations for pull requests.

### Fixed
- **Home Assistant:** Video clips now play through the ingress sidebar panel. The proxy stripped `Content-Length` from streamed responses, forcing chunked transfer encoding that broke `<video>` Range/seeking, so clips failed to load and appeared as "cannot be found in Frigate". The proxy now preserves exact byte-length framing for unencoded media/snapshot bodies and treats the browser closing the connection mid-stream (seeking or switching clips) as normal instead of logging a proxy failure.
- **Home Assistant:** Lazily-loaded assets (e.g. the Leaflet map CSS/JS) now load through the ingress sidebar panel. They were requested from the site root (`/assets/…`) instead of the ingress sub-path, causing "Unable to preload CSS" errors. Vite now resolves JS/CSS asset URLs relative to the importing module (`import.meta.url`), so they load correctly under the ingress base and at the site root.
- **Maintenance:** BirdNET-Go audio detections now honour the configured retention window. Scheduled cleanup previously deleted only visual detections, so the `audio_detections` table grew without bound; it now also purges audio rows older than `maintenance.retention_days` (chunked, keyed on the audio `timestamp`) in the same cleanup pass.
- **Security:** Recording-clip HEAD response caching now runs only after feature flags, event-id validation, and event access checks, preventing cached availability from bypassing access rules.
- **Events API:** Filtered event responses now use JSON-mode serialization so timestamp fields keep the explicit UTC `Z` wire format.

## [2.11.0] - 2026-06-22

### Changed
- **Settings:** Each settings tab now has its own route. `/settings/connection`, `/settings/detection`, `/settings/notifications`, and every other tab survive a hard reload, are reachable as deep links, and reflect in the browser back/forward stack. The bare `/settings` URL canonicalises to `/settings/connection` on mount, legacy hash deep links (`/settings#integrations` from older share links and notifications) are promoted to the canonical path form once via `replaceState`, and the existing in-app routing helpers (analysis queue status, live-updates, DetectionModal's eBird configure link) now emit the new path form directly. The active tab is derived from the route prop in `Settings.svelte`, so unvisited tabs still defer their `{#if activeTab === ...}` body and the sticky save bar living in `SettingsPage` keeps unsaved-changes state visible across tab switches.

- **Classification (#33):** Final consolidation pass on the classifier inference-health refactor. `InferenceHealth` now carries the most recent recovery context (failed/recovered backend + provider, reason, diagnostics) per runtime and at the snapshot top level. The classifier-service `_last_runtime_recovery` field, the `WORKER_CIRCUIT_OPEN` / `STALE_WORK_RECLAIM` recovery-reason sentinels, the `recovery_reason` / `gpu_fallback_active` / `gpu_fallback_cooldown_remaining_seconds` fields on `live_image` health, the top-level `live_image_gpu_fallback_active` and `last_runtime_recovery` keys on classifier status, and the `last_runtime_recovery` block on `openvino_runtime` have all been removed. Every site that previously read those fields (`_gpu_restore_eligible`, `_live_gpu_fallback_health_key`, the status builders, auto-video diagnostics context, the anonymous telemetry payload, and the UI job-diagnostics store) now sources the same data from `inference_health.last_recovery` / `most_recent_recovery()`. Worker-process recoveries publish into the main-process `InferenceHealth` from `_latest_worker_runtime_recovery` so subprocess-mode installs surface the same payload. The telemetry-payload builder retains its legacy-key fallback chain so old fixtures continue to ingest.
- **Telemetry:** Anonymous heartbeats now report inference-health distributions and the most-recent recovery context. Six new fields under `payload.runtime` — `inference_health_status` (`ok` / `degraded` / `unhealthy`), `inference_health_unhealthy_runtimes`, `inference_health_degraded_runtimes`, `inference_health_total_runtimes`, sanitized `last_recovery_reason` (alphanumeric+underscore, 64-char cap), and `last_recovery_status` (`recovered` / `failed`) — let the Cloudflare telemetry worker aggregate verdict distribution and recovery-reason frequency across the install fleet. The owner-only `/dashboard` Usage view gains two panels showing per-status install counts plus the top recovery reasons.

- **Snapshots:** High-quality snapshots now prefer the full frame by default, honour the configured crop priority when a crop is appropriate, and avoid selecting tiny crops that reduce usable image quality.
- **Appearance:** New installations default to the Blue Tit colour theme; existing legacy `default` selections migrate automatically.

### Added
- **Settings:** Owners can export their configuration as a backup and import it later through Settings, including first-run-safe configuration handling and validation coverage.
- **Media:** BirdNET-Go spectrograms render in the dashboard and detection views, and matched audio clips can be requested through authenticated proxy URLs when public access is disabled.

### Fixed
- **Authentication:** Owner-equivalent access is retained when authentication is disabled, and telemetry-only settings updates no longer fail validation.
- **Deployment:** Intel GPU package-key retrieval retries and uses the current key URL, improving Docker build reliability.

## [2.10.0] - 2026-05-09

### Added
- **Evaluation:** New owner-only Model Evaluation harness at `/diagnostics/model-eval`. Auto-fetches taxonomy-verified bird images (iNaturalist primary, Wikimedia Commons fallback) for a hand-curated 50-species shared core plus a region-aware extension drawn from iNat species_counts near the configured location. Runs every installed classifier through the live `ClassifierService` pipeline, records top-1/3/5 accuracy, mean / p50 / p95 latency, abstention and high-confidence-unknown rates, shared-core vs regional breakdown, active provider, startup-benchmark drift, and `InferenceHealth` verdict. Persistent run artifacts (`summary.json`, `runtime.json`, optional `results.jsonl`, `confusions.csv`) are written under `/config/yawamf-eval/<run_id>/` so `docker exec` can read them after the UI is closed; the image cache is removed automatically at the end of each run. Sanity-check warnings flag latency drift, high abstention, low shared-core accuracy, provider fallback, incomplete installs, unhealthy `InferenceHealth`, and EU/NA region mismatches with enough numeric context to act on each one. The harness can be cancelled mid-run from the UI or via `POST /api/diagnostics/model-eval/runs/<id>/cancel`.
- **Evaluation diagnostics:** Each per-model `runtime.json` entry now carries a `gpu_diagnostic` block answering "why isn't this model on the GPU?" — registry-declared providers, OpenVINO probe state, per-model compile result + unsupported-op list, CUDA install/probe state, `/dev/dri` presence, plus a full preprocessing snapshot (input_size, color_space, resize_mode, mean/std, interpolation) and the ONNX artifact's producer/version/sha256. Catches color-space and normalization mismatches that otherwise look identical to GPU precision bugs.
- **Models:** Five new bird-only classifiers from the Birder project (eu-common dataset, 707 species), self-converted to ONNX via the procedure documented at `docs/conversions/birder-model-conversion.md` and published to the YA-WAMF models release with SHA256 verification:
  - `moganet_s_eu_common` — **iGPU validated**, 257ms iGPU. Best CPU/GPU agreement of any new candidate (top-5 overlap 5/5).
  - `convnext_v1_tiny_eu_common`, `regnet_y_8g_eu_common`, `uniformer_s_eu_common` — `advanced_only` CPU-only architectural alternatives kept as harness comparators (each fails on Intel iGPU in a distinct way: V1 BatchNorm precision drift, RegNet logit-rank divergence, UniFormer NaN).
  - The ConvNeXt-V2-Tiny eu-common, DaViT-Tiny IL-ALL, and MViT-v2-Tiny IL-ALL candidates were also converted and probed but removed before adoption — each was strictly dominated by an existing registry entry. Conversion procedure and dominance reasoning recorded in `docs/conversions/birder-model-conversion.md` and the GitHub release notes.
- **Models:** The four Birder eu-common ONNX artifacts and a refreshed `eu_medium_focalnet_b` carry SHA256, labels_sha256, and (where applicable) weights_sha256 in the registry, verified on download via the existing `_verify_checksum()` machinery.
- **UI:** Model Manager picker now groups classifiers by recommended-use category — "Fast on Intel GPU", "Balanced (CPU)", "Highest accuracy (CPU)", "Architectural alternatives (CPU)", "Built-in fallback" — using native `<optgroup>` so screen readers and keyboard nav work without extra plumbing. A category hint renders below the picker for the active selection.
- **UI:** BirdNET-Go matched audio is now playable inline in the detection modal. The modal already showed the matched spectrogram; this release adds playback driven by a hidden `<audio>` element, surfaced via a custom overlay: a centered glassmorphic play/pause button, an amber playhead cursor with a trailing gradient, a tabular-numeral time pill, and click-anywhere-on-the-spectrogram-to-seek. Range pass-through in the new `/api/audio/clip/<birdnet_id>` proxy lets the browser scrub natively. Native HTML5 controls intentionally hidden in favour of the custom overlay.
- **Roadmap:** New entries for HAOS add-on (issue #49) and the model evaluation harness completion notes.
- **Roadmap:** Clarified the next implementation target as the feeder-specific model evaluation harness, including the recommended script shape, manifest fields, output files, and test expectations.
- **Evaluation (feeder harness):** Added `backend/scripts/eval_feeder_model_harness.py`, a feeder-specific model evaluation harness that runs labeled real-world feeder images through `ClassifierService`, compares installed model IDs and crop modes, restores active model/crop settings after each run, and writes `summary.json`, `results.csv`, and `failures.csv`. The summary tracks top-1/top-3 accuracy, per-species breakdowns, inference timing, crop diagnostics, and high-confidence `Unknown` top-1 outputs as a distinct failure mode. Auto-bootstraps a manifest from the live SQLite DB + media cache when `--manifest` is omitted; auto-discovers installed classifier models when `--models` is omitted; supports `expected_aliases` / `acceptable_labels` for cross-locale common-name matching; reports top-K abstention counts and labels.
- **Deployment:** The monolithic image now includes `backend/scripts` under `/app/scripts` so evaluation harnesses can be run inside a pulled live container against its installed models, database, and media cache.

### Changed
- **Models:** `convnext_large_inat21` and `rope_vit_b14_inat21` registry entries no longer claim `intel_gpu` support. Live harness retest 2026-05-08 on OpenVINO 2025.4.1 confirmed the historical failure modes are still real on current OpenVINO: ConvNeXt's depthwise-conv precision degradation collapses top-1 accuracy 66.8% → 32.7% on iGPU even though compile succeeds; RoPE-ViT's startup self-test catches NaN logits and falls all the way back to ONNX Runtime CPU. Listing `intel_gpu` was wasting a compile attempt every model load. Both stay CPU-only with current-dated evidence in `tests/test_model_openvino_gpu.py`.
- **Models:** `medium_birds`, `small_birds`, and `bird_crop_detector_accurate_yolox_tiny` registry entries now declare `intel_gpu` support and the variants got accompanying entries in the GPU validation matrix.
- **Models (family activation):** `model_manager.activate_model()` now resolves family models (medium_birds, small_birds) to their installed eu/na variant before validating the install. Previously the validator looked for `model.onnx` at the family parent dir, which never exists, so family models were silently rejected by the eval harness despite working in production via `get_active_model_spec()`. Both code paths now use the same family-aware resolution.
- **Classification (#33):** Live-image GPU fallback status now derives its active/cooldown state from `InferenceHealth` instead of a separate classifier-service monotonic timestamp. Existing `gpu_fallback_active` response fields remain as compatibility aliases, and runtime recovery records now carry the exact failed runtime key that triggered fallback.
- **Classification (#33):** Successful startup runtime benchmarks now seed the matching `InferenceHealth` latency baseline, and latency-based health verdicts only use low-pressure inference samples. Load-affected samples remain visible in telemetry but are excluded from baseline drift decisions so queue pressure does not masquerade as a slow runtime.
- **Telemetry:** Runtime telemetry now reports OpenVINO GPU fallback from the classifier's explicit live-image fallback status instead of treating any runtime recovery as GPU fallback.

### Fixed
- **Evaluation:** Five issues surfaced by the first live model-eval harness run — Wikimedia REST API 403s caused by missing `User-Agent` header (fallback now works, image fetches no longer iNat-only); progress label froze on `activating <model>` for the entire model evaluation phase (now refreshes every 2 s with `<model> N/M images`); family models surfaced silently as missing rather than appearing in `skipped_models[]` with reason; bundled mobilenet incorrectly flagged `incomplete_install` for missing `model_config.json` (which by design ships without one); iNat duplicate-taxa nodes for the same species (e.g. Pica pica resolving to taxa 891696 vs 17550 through different code paths) caused correct predictions to score as wrong — scoring now matches by taxa_id OR case-folded scientific/common name, and panel deduplication is by both taxa_id and scientific_name.
- **Evaluation:** First-run iNaturalist throttling cut the species panel by ~30% on the initial harness run. Panel build now uses the DB-cached `taxonomy_service.get_names()` so subsequent runs skip iNat entirely, and first-run lookups are paced 250 ms apart to stay under the anonymous rate limit. Per-prediction iNat fallback for non-panel labels (the dominant runtime cost in v1) was removed entirely — predictions that don't match panel species keep `taxa_id=None` and don't affect accuracy scoring.
- **Classification:** Video analysis now treats model-emitted abstention labels as non-species evidence rather than species candidates. Per-frame video aggregation skips frames whose top label is `Unknown` / `Unknown Bird` / `No detection` / `No data` / similar exact abstention labels, removes hidden unknown classes from the final top-K list, ignores abstention-labeled analysis frames when selecting stored top frames for HQ snapshot reuse if known-species frames are available, and refuses to promote or publish automatic abstention video results as usable species labels even when confidence is high.
- **Classification:** Live snapshot, historical backfill, manual snapshot reclassification, and snapshot fallback paths now discard model-emitted abstention labels before choosing a species. If `Unknown`, `No detection`, `No data`, or similar labels appear ahead of a concrete species, YA-WAMF now evaluates the lower-ranked concrete candidate instead of saving or promoting the abstention as a useful classification.
- **Models/UI:** Incomplete classifier installs are no longer treated as activatable models. The backend now marks installed models with `ready` / `reason`, rejects activation when the runtime model, labels, or required config sidecar is missing, falls back to the bundled classifier if a stale active model is incomplete, and the Model Manager shows a repair-needed state with a `Repair download` action so users can fix the install from the UI.

## [2.9.15] - 2026-05-05

### Added
- **UI:** Recent Audio dashboard widget now animates list updates instead of swapping in place. Each entry is keyed by `birdnet_id` (with a stable composite fallback) and wrapped in `animate:flip` plus directional `fly` transitions so new BirdNET-Go detections fly in from the top, intermediate items slide via FLIP, and the bottom entry falls off as the rolling window evicts it.
- **UI:** Detection modal now embeds the BirdNET-Go spectrogram for the audio detection matched against the visual one. Audio context is auto-fetched on open whenever the detection has any audio info; the matched audio entry is selected by species match against `audio_species` (when audio_confirmed) and otherwise by smallest absolute time offset. The spectrogram renders as a full-width image inside the audio match card with a caption strip showing species, confidence, and time offset. The existing "Show audio context" expand control still toggles the full per-entry list and shares the auto-loaded data.
- **Settings:** Shared `_primitives/SecretInput` primitive applied to every saved-secret field across the Settings tabs (LLM API key, owner password, MQTT password, iNaturalist client ID/secret, eBird API key, BirdWeather token, Discord webhook, Pushover user/token, Telegram bot token/chat ID, Gmail/Outlook OAuth client secrets, SMTP password). When a secret is saved the input is grayed out, shows the standard 'Saved' tick badge inside the field, and uses the redacted placeholder. The previous mix of free-floating SecretSavedBadge components above SettingsInputs is gone.
- **Backfill:** Async detection backfill now auto-chains a same-period weather backfill on successful completion via a new shared `_start_weather_backfill_async` helper. The chained job uses `only_missing=true` to keep work cheap when weather data is already populated, runs through the standard maintenance lane gate, and skips silently if the lane is busy or another weather job is already running. The detection job's success state is unaffected by the weather job — chain failures are logged.
- **Telemetry:** Anonymous usage telemetry now records the configured/active inference provider, active backend, model runtime, execution mode, crop-detector tier, GPU/runtime capability flags, and deployment image metadata. Settings → Connection → Telemetry now shows the same runtime/device snapshot before it is sent, and the Cloudflare dashboard breaks the new fields down in the Usage view.
- **Telemetry:** The Cloudflare telemetry Worker now serves a Basic-Auth protected `/dashboard` with Usage and Health views backed directly by D1 aggregate queries. It shows install counts, active versions/models, feature adoption, country distribution, health severity/component summaries, and top recurring health issue fingerprints without adding Pages, KV, R2, or any paid service.
- **Telemetry:** Added a separate opt-in Anonymous Health Diagnostics channel backed by its own Cloudflare D1 database. YA-WAMF now groups warning/error/critical backend diagnostics into sanitized issue fingerprints once per day, excluding media, camera names, event IDs, URLs, credentials, raw logs, and detection content. The telemetry worker exposes `/health-issues` for ingestion and `/stats/health-issues` for aggregate debugging summaries.
- **Backend/UI:** New internal `birdnet_url` and browser-facing `birdnet_external_url` settings (Settings → Integrations → BirdNET-Go) plus a backend `GET /api/audio/spectrogram/{birdnet_id}` proxy. The Recent Audio dashboard widget now renders the BirdNET-Go spectrogram PNG (cached 1d server-side, 30d immutable upstream) as a faded background behind each audio card using the backend/internal URL, while user-clickable BirdNET-Go links use the external HTTPS URL when configured. The widget header also gains a small "BirdNET-Go ↗" badge linking to the configured web UI in a new tab. The audio detection schema now exposes `birdnet_id` extracted from the MQTT payload (`detectionId` / `id` / `detection_id`).
- **Backend/UI:** Per-camera **role** setting (`feeder` or `nest`) plus a global `nest_dedupe_minutes` window. When a camera's role is `nest`, the event processor skips the save+notify path for any new detection whose species was already recorded on that camera in the last N minutes (default 30). Stops a continuously-present nesting bird from inflating detection counts, leaderboard rankings, and notifications. Settings → Connection now exposes a feeder/nest segmented picker per selected camera and a dedupe-window input that appears once at least one camera is in nest mode. The page-header `CameraStatus` popover shows a Feeder/Nest tag next to each camera so you can see at a glance how each one is configured.
- **UI/Backend:** Settings → Location now reverse-geocodes the configured latitude/longitude through a new `GET /api/location/reverse-geocode` endpoint (Nominatim, in-memory cache rounded to 2 decimal places). Manual mode no longer asks the user to type state and country — those values are derived from the coordinates and persisted on save, and the resolved place is shown inline beneath the lat/lon fields. The iNaturalist default place guess auto-populates from the same lookup the first time it is empty.

### Changed
- **Settings:** Comprehensive Settings tab cleanup pass.
  - **Connection:** Removed the redundant Test MQTT button (the BirdNET MQTT pipeline test still lives in Integrations). MQTT port moved out of the Tuning advanced overflow and placed inline with the MQTT broker — port is a standard required setting and does not belong behind an Advanced toggle. The connection Tuning advanced section is now hidden entirely when full-visit recording clips are disabled.
  - **Detection:** The bird crop detector tier picker moved out of the DetectionSettings Advanced overflow and into ModelManager itself, rendered as the same prominent dropdown selector used for the main classifier model lineup. Crop detector model selection and main model selection now share one consistent control. Trust Frigate Sublabel and Write Frigate Sublabel toggles, plus the auto-video tuning controls, are now folded into a single 'Advanced fine tuning' overflow on the Fine Tuning card. Execution Mode and Runtime diagnostics are now folded into a single Advanced overflow on the Inference Provider card. Each settings card now has at most one Advanced section.
  - **Notifications:** Global Notification Filters now uses the shared `SettingsCard` primitive instead of the bespoke amber-gradient section, and the inline pill-style 'Advanced ON/OFF' toggle in the delivery-policy block is replaced with the standard `AdvancedSection` primitive.
  - **Data:** Removed the standalone Diagnostics card from the Data tab. The Health tab in the page header already exposes the same diagnostics workspace.
  - **AdvancedSection primitive:** No longer persists open/closed state to localStorage. Every Advanced overflow starts closed on each fresh load of the settings page so primary controls are always the first thing the user sees.
- **UI:** Owner diagnostics now live as a first-class Settings → Health tab. Legacy `/settings/errors` and `/notifications/errors` routes canonicalize to `/settings/health`, and visible copy now presents the surface as health diagnostics rather than an errors page.
- **UI:** Diagnostics were removed from Notifications; the Notifications page only contains Notifications and Jobs.
- **UI:** Recent Audio on the dashboard now requests up to 10 BirdNET-Go detections instead of 5 so the card better uses the available dashboard space.
- **UI:** Page refresh actions now live in the shared page header as an icon button inline with camera status, notifications, and settings. Dashboard, Events, Species, Settings, Jobs, and Errors register their own refresh handlers, and duplicate in-page refresh buttons were removed where the header action now covers the same work.
- **UI:** About restores the application icon below the global page header controls and above the tagline, and the Species page no longer repeats the leaderboard title/count row now covered by the shared page header context.
- **UI:** Auto/manual location toggle replaced with a clearer two-card segmented control ("Auto-detect" / "Manual entry") explaining what each mode does.
- **UI:** Sidebar collapse/expand now lives at a single consistent slot at the very bottom of the sidebar (replacing the absolute-positioned chevron in the brand block and the separate collapsed-only expand row).
- **UI:** Notifications, language, and theme are now a single inline icon row at the bottom of the sidebar (above the collapse toggle) instead of three full-width rows. `LanguageSelector` gained a `compact` prop that renders icon-only with a tooltip carrying the current language name. The expanded sidebar now matches the visual rhythm of the collapsed sidebar instead of being noisier than it.
- **UI:** New page header chrome rendered above every route (Dashboard, Events, Species, Notifications, Settings, About). Left side shows the page title; right side shows a camera-status icon (configured camera count plus an online/mixed/offline status dot, with hover popover listing each camera with a live frame thumbnail from the existing `/api/frigate/camera/{name}/latest.jpg` endpoint), the existing notifications bell, and a settings cog. Modeled on the BirdNET-Go layout. Per-page titles in `SettingsPage`, `About`, `Events`, and `Notifications` were removed so they no longer duplicate the global header.
- **UI:** Sidebar utility row is now language + theme + collapse — the notifications bell has moved to the page header, the collapse toggle has moved into the utility row, and the dedicated bottom collapse slot has been removed.
- **UI:** AI settings tab now uses the full Settings page width again — the usage table has five columns and was being cramped by the new `max-w-3xl` cap applied in 2.9.14.

### Removed
- **Settings:** The AI Diagnostics Clipboard feature has been removed. Both the Debug-tab toggle and the floating copy-bundle button rendered above the detection and species-detail modals are gone, along with the supporting `aiDiagnostics` collection helpers (markdown style sampling, computed-style probes) and the `ai-diagnostics-enabled-changed` localStorage/CustomEvent bridge between the Settings page and open modals.
- **Settings:** The owner-only iNaturalist preview toggle has been removed. The submission panel is again gated only on `inatConnectedUser`. The Debug-tab toggle, its apply-pending status row, the apply button, the inat preview hint, and all `inatPreview` query/localStorage paths in DetectionModal are gone.

## [2.9.14] - 2026-05-03

### Changed
- **UI:** BirdNET source mapping section in Settings → Integrations has been simplified — per-camera input and source-discovery dropdown now align cleanly, the recently-detected BirdNET sources list shows full source names with a compact relative-time label (e.g. `2m ago`), fades older entries, and supports click-to-add directly into the first configured camera mapping. The previous nested cards-within-cards layout is now flat with hairline dividers.
- **UI:** Settings and About pages now use the same `max-w-7xl` page width as Dashboard, Events, Species, and Errors so the page chrome (header, sticky save bar, tabs) is consistent across the app. All Settings tabs use the full page width.
- **UI:** Location card in Settings → Integrations now includes a map preview that pins the currently-configured latitude/longitude (manual or auto-detected). Reuses the existing Leaflet `Map` component already used by Species range maps and the detection modal — no new dependency.
- **UI:** Sidebar brand mark now sits above the title in a vertical stack (matching the HarborWatch pattern) and uses a new `BrandMark` component with a `srcset` of 32/180/192/512 px PNG assets, so the browser picks the sharpest source for the device pixel ratio at both the collapsed (40 px) and expanded (64 px) sidebar widths instead of always scaling the 192 px PWA icon.

### Fixed
- **Maintenance (#33):** Batch analyze-unknowns now uses admission control instead of queueing every eligible historical detection at once. Each run accepts at most 50 maintenance video jobs, defers when maintenance work is already queued or active, and reports the batch limit / remaining candidate count so large backfills drain in visible batches without flooding the video-classifier queue.
- **Maintenance (#33):** Batch analyze-unknowns now scans only the newest 200 unresolved unknown detections per run, ordered by detection time, instead of walking the entire historical unknown backlog. This keeps dirty databases with stale old Frigate events from spending minutes prechecking obsolete rows before reaching the current backfill batch. The issue-33 fixture harness threshold now matches the bounded 50-job maintenance queue cap.
- **UI (#47):** Snapshot fallback reclassification now uses a snapshot-scanning visual instead of the video film-reel animation. When a clip is unavailable and YA-WAMF classifies the saved snapshot, the overlay shows the snapshot being scanned so the in-flight state matches the work actually being performed.

- **Classification (#33):** OpenVINO Intel GPU → CPU fallback now also triggers on repeated maintenance video timeouts and snapshot-fallback `background_image_lease_expired` errors, not just live lease expiries. Previously an unhealthy Intel GPU was only caught by the live-image signal, so during overnight batch-analyze runs (no live Frigate traffic) the batch could spend hours timing out every item at 180 s and failing snapshot fallback with a background-image lease expiry each time, because nothing upgraded the signal into a model hot-swap. Signals from all three sources now feed the same fallback-threshold counter, so the batch self-heals onto CPU after a few bad items instead of stacking orphaned GPU work.

- **Classification (#33):** Live snapshot classification now records provider/model context when live classifier work is abandoned, emits a distinct `classify_snapshot_lease_expired` diagnostic for classifier lease expiry, and temporarily falls back from the in-process OpenVINO Intel GPU path after repeated live lease expiries so healthy Frigate MQTT traffic is less likely to collapse into `classify_snapshot_timeout` / `classify_snapshot_overloaded` drops. The issue-33 soak summary also tracks live-image abandoned work and classify-snapshot timeout/overload deltas directly.
- **Classification (#33):** Fresh live MQTT events now get a larger default live-classifier queue budget before YA-WAMF drops them as `classify_snapshot_overloaded`. The previous 2-second cap was too short for the CPU/OpenVINO live path seen in the April 23 reproducer, so fresh events could be discarded while they still had ample stale-time budget remaining.
- **Classification (#47):** Auto video classification no longer aborts with `event_not_found` when the Frigate event API is transiently unavailable but the clip is already cached locally. The precheck now checks `media_cache` first and proceeds with the cached clip when one is present, so detections that would have stayed `Unknown Bird` can still be promoted by video analysis.
- **Classification (#47):** Manual reclassify (snapshot strategy) now checks the local snapshot cache before fetching from Frigate. Previously, if the Frigate event was not reachable at reclassify time, the endpoint returned 502 "Failed to fetch snapshot from Frigate" even when a cached snapshot was available in YA-WAMF. The fix resolves both the auto-classify and manual-reclassify failure modes reported in the issue.
- **Classification (#47):** Auto video classification and manual video reclassify now also accept a cached *recording/full-visit* clip as sufficient to run video analysis when Frigate's event API returns `event_not_found`. Previously the precheck bypass only checked the Frigate event-clip cache, so detections where YA-WAMF had only the recording clip cached (the clip the user can still play in the UI) would silently degrade to snapshot-only classification with the video-analysis UI still on screen. With a recording clip available, video classification now runs as intended instead of falling back to a less accurate snapshot guess.
- **UI (#47):** When a reclassification job genuinely has no clip available and the backend downgrades from video to snapshot mid-flight, the in-flight overlay no longer keeps its film-reel "video analysis" framing. The backend now emits a `reclassification_strategy_changed` SSE event and the overlay swaps in a clear "Classifying from snapshot" banner with the reason (clip not retained, event not found, etc.). Completed detections that were classified from a snapshot because video analysis failed also get a matching notice in the detection modal, so the lower confidence of the result is self-explanatory.
- **Classification (#47):** Auto video classification now schedules one delayed retry when the precheck aborts with `event_not_found` *and* no clip is cached locally yet, but the user has full-visit recording clips enabled. The recording-clip auto-fetch is asynchronous and often arrives a few seconds after auto-classify first runs; the previous behaviour gave up after ~6 seconds of precheck retries and permanently marked the detection failed. The new path waits 60 seconds and retries the precheck once. The retry is bounded (one attempt only), gated on circuit-open status and service-running state, idempotent per event id, cancelled on `stop()` / `reset_state()`, and skipped when an MQTT-driven attempt is already running for the same event. The interim state keeps DB status as `pending` (no `failed` mark, no `_record_failure`, no `_auto_delete_if_missing`, no `reclassification_completed` broadcast) so the UI overlay does not dismiss prematurely.
- **Classification (#47):** Auto video classification now listens for late-arriving recording clips in the media cache and re-queues stranded detections that previously failed with `clip_not_found`, `clip_not_retained`, `event_not_found`, or `clip_unavailable`. This closes the race where the 60-second precheck retry could still fire before the full-visit recording slice finished caching, leaving the detection permanently failed even though the recording clip arrived a minute or two later.
- **UI (#47):** Detection modal now surfaces the gated-promotion case where video classification ran successfully but auto-promotion was withheld because the score sat below the configured minimum-confidence floor (`apply_video_result` raises the unknown-upgrade floor to `max(0.10, min(min_confidence, threshold))`). Previously the thumbnail kept showing "Unknown Bird" while the modal's Video Analysis card showed the correct species, with no explanation. A new indigo notice now spells out the gating in plain language and offers a single-click Reclassify button that runs the manual path (which legitimately bypasses the auto floor as an explicit owner action). The notice never appears for blocked-species results — those have their own existing label — and never appears in read-only / public-access views where reclassify is unavailable.
- **Translation (#46):** Recent Audio panel was still showing localised BirdNET-Go names for users running the frontend in English when the audio buffer's `scientific_name` lookup did not yield a `taxa_id`. This happened in two cases: (a) BirdNET-Go did not publish `ScientificName` and the iNaturalist lookup at ingest time could not resolve the locale `comName`, so the cache row was saved with `taxa_id = NULL`; (b) `add_detection` stored the non-Latin `comName` itself as `scientific_name` because `get_names()` returns the original query string when iNat fails. The audio localizer now falls back through two additional resolution paths when the scientific-name lookup misses: it tries `taxonomy_cache.common_name` (matches if the canonical English name was already cached during a prior visual classification) and then `taxonomy_translations.common_name` in any locale (matches if the visual path has cached the localised name). No iNaturalist round-trips and no schema changes — both fallbacks read tables that are already populated by the visual flow.

### Added
- **Classification (#33):** Added additive inference-health telemetry for classifier runtimes. `/health` now includes an `inference_health` snapshot keyed by backend/provider/model, with recent outcomes, latency percentiles, verdict, and cooldown state. This is Phase 1 of the classifier health refactor and does not change routing or fallback behavior.
- **Notifications (#48):** Settings now expose a species filter mode with "No species filter", "Block selected species", and "Only selected species" options. The filter uses the taxonomy-aware species picker so users can select birds by common name, scientific name, or taxonomy ID instead of maintaining raw text labels.
- **Notifications:** Notification species filtering now supports structured allow-list and deny-list entries keyed by taxonomy identity (`taxa_id` + scientific/common name) in addition to the legacy string whitelist. A blacklist match always wins over a whitelist match. Taxonomy identity is resolved in the notification orchestrator via `taxonomy_service.get_names` and passed through to `_should_notify`, so species that share a common name across locales (e.g. "Robin") can now be filtered unambiguously. Existing `notifications_filter_species_whitelist` continues to work unchanged.

### Added
- **i18n:** Comprehensive translation pass covering ~300 previously English-only strings across all 8 non-English locales (de, es, fr, it, ja, pt, ru, zh). New keys cover the Errors/diagnostics page (subsystem cards, metric labels, summary prose, bundle management), LLM settings, eBird export labels, location fields, security warnings, and miscellaneous UI strings. All summary functions in `Errors.svelte` (`overallSummary`, `eventPipelineSummary`, `mqttSummary`, `liveClassificationSummary`, `backgroundSummary`, `dispatcherSummary`, `startupSummary`, `refreshedAgoText`) now resolve through the i18n store at runtime. Hardcoded English strings replaced in `Errors.svelte`, `DetectionSettings.svelte`, `ModelManager.svelte`, `About.svelte`, `Footer.svelte`, `DetectionModal.svelte`, `ErrorBoundary.svelte`, and `ReclassificationOverlay.svelte`.

### Changed
- **Deployment:** Added a dedicated `ghcr.io/<owner>/yawamf-monalithic-rpi` ARM64 image line for Raspberry Pi 4/5 monolith installs, plus a new Raspberry Pi setup guide covering image overrides, hardware expectations, and current support limits.
- **AI Models:** Added an experimental `accurate` bird-crop detector tier wired for YOLOX-Tiny alongside the existing default `fast` detector. Settings now expose crop-detector tier selection, the model manager lists both managed crop-detector artifacts, and the backend falls back from `accurate` to `fast` automatically if the accurate detector is unavailable.
- **UI:** Detection details now include an owner-only snapshot repair overlay launched from the existing camera icon on the media panel. YA-WAMF persists a bounded set of HQ snapshot candidates per detection, shows a staged picker for `Full snapshot`, `Frigate hint crop`, `Original Frigate crop`, and a full candidate-frame grid sourced from every generated candidate, and applies the selected candidate only when the user presses `Save snapshot`.

### Changed
- **Deployment:** `docker-compose.monolith.yml` now supports `YAWAMF_MONALITHIC_IMAGE` as an optional full image-name override, making it easier to switch between the standard monolith image and the Raspberry Pi image without editing the compose file.
- **Backend:** ARM64 installs now use CPU `onnxruntime` while x86-64 keeps `onnxruntime-gpu[cuda,cudnn]`. Intel GPU runtime setup in both Dockerfiles is now skipped automatically on non-`amd64` builds.
- **Classification:** Snapshot and high-quality snapshot cropping now share a global `bird_crop_source_priority` setting. The default remains `frigate_hints_first`, but owners can now choose `crop_model_first`, `crop_model_only`, or `frigate_hints_only` while still respecting the configured crop-detector tier whenever the model path is used.
- **Classification:** Automatic video classification now prefers a cached recording/full-visit clip when one is already available, matching the manual reclassify path more closely. If the cached recording clip is invalid, YA-WAMF now falls back to the normal Frigate event clip instead of failing the auto-video run.
- **Classification:** High-quality snapshot generation now scores and persists multiple candidate frames per detection instead of committing only a single derived frame path. Candidate metadata includes source mode, clip variant, classifier score, and crop confidence, and stale candidate cache artifacts are cleaned up when a detection’s candidate set is replaced.
- **Classification:** HQ snapshot generation now reuses the top-ranked frames from a completed video analysis run instead of sampling arbitrary frames. The video classifier now records up to eight top-scoring frames per clip (with their timestamps, scores, and labels) into a new `video_classification_top_frames` table. When generating HQ snapshot candidates, the service loads those stored frames first and passes them as preferred frame indices to the crop model, so the model operates on frames already confirmed to contain a visible bird. If no stored frames exist the previous generic sampling logic is used unchanged.

### Fixed
- **Translation (#46):** Dashboard "Recent audio" and the audio-context endpoint now resolve the displayed species name at response time via `taxonomy_cache` rather than returning the raw BirdNET-Go `comName`. Previously, if BirdNET-Go was configured for a non-English locale (e.g. Russian) the name it published leaked through unchanged into the YA-WAMF UI — so a user running the frontend in English still saw Russian species names in the audio feed. The new transform mirrors the species/leaderboard fix (`77524a9`): for each detection we look up `taxa_id` from the stored `scientific_name`, then use `get_canonical_english_name` (English) or `get_localized_common_name` (non-English) to produce the display name. Falls back to the stored species string when no taxa_id is available. No schema changes.
- **Classification:** Birds-only ONNX export script (`scripts/export_birds_only_model.py`) now translates timm's `pretrained_cfg['crop_mode']` into our `preprocessing.resize_mode` (`squash`→`direct_resize`, `center`/`border`→`center_crop`). Previously `resize_mode` was hardcoded to `center_crop` for every exported model — so models whose upstream training recipe used `squash` (typical for EVA-02 and CLIP-init ConvNeXt variants) would be served at inference with a center-crop pipeline that produces different pixel content than the one they were trained on. New models exported through this script now inherit the correct resize mode; existing per-model `model_config.json` files in the release are unchanged and still win when installed.
- **Classification:** ONNX and OpenVINO classifier `_preprocess` paths now honor `preprocessing.color_space: "BGR"` by reversing the channel axis before normalization. Previously this field was only honored by the crop-detector path — a classifier model trained on BGR tensors would silently receive RGB pixels and produce garbage predictions with no warning. All currently-registered classifiers declare `RGB`, so this is a defensive fix against future BGR-trained models rather than a live regression.
- **Maintenance (#33):** `MaintenanceCoordinator` now tracks capacity per-kind instead of sharing a single global slot. Previously a long-running `video_classification` holder could block `backfill`, `weather_backfill`, `taxonomy_sync`, `timezone_repair`, and `analyze_unknowns` for hours and produced a 962-deep pending queue in v2.9.13-dev diagnostics. Added an optional overall `total_max_concurrent` safety cap (default `3`) so many kinds running at once cannot saturate the DB pool, plus a `per_kind_capacity` override map for per-kind tuning.
- **UI (#33):** Terminal jobs (`completed`/`failed`) can no longer be revived by a late SSE `running` event that arrives after the terminal one — an ordering race was letting historical jobs reappear in the active list. Added a long-running-kind override so backfill, weather-backfill, and reclassify-batch jobs are no longer marked stale after the short default idle window.
- **UI (#33):** Deploy-refresh popup no longer fires on SemVer build-metadata changes (e.g. `2.9.13-dev+a127aa9` → `2.9.13-dev+b58f6f5f`). Per SemVer §10 build metadata is ignored for precedence; the health watcher now strips the `+build` suffix before comparing versions.
- **UI (#33):** Backfill status polling now adapts to activity. When no backfill job is running the store falls back to a 30s idle cadence instead of hammering `/api/backfill` every 2s (~60 GETs/min of noise). Refresh throws are caught so the polling loop recovers on the next tick instead of silently dying.
- **Backend (#33):** `db_pool.acquire_wait_max_ms` is now a windowed maximum over the last N samples instead of an all-time peak, so a single transient spike no longer keeps the health panel red forever.
- **Backend (#33):** `ModelManager` now deduplicates the "unsupported provider" warning per `(model, providers)` tuple so repeated model loads do not flood logs with identical warnings.
- **Classification:** Auto video classification no longer promotes `Unknown Bird` to a species on very weak scores. Unknown-label upgrades now respect the configured classifier floor, so low-confidence video guesses stay `Unknown Bird` instead of auto-overriding to an implausible species.
- **Classification:** Auto video promotion is now less brittle for low-confidence primary detections. When the current primary label never cleared the main threshold, a stronger video result can now replace it without needing to clear the full primary threshold, while the existing Frigate sublabel disagreement guard remains in place.
- **Classification:** HQ snapshot candidate metadata now records the actual clip variant used (`event` vs `recording`) instead of inferring it from global settings, and recording-clip fallback can reuse an already-cached full-visit clip without depending on DB-backed helper state.
- **UI:** Snapshot picker strings are now defined in the locale bundles instead of relying on inline English defaults, and the picker once again exposes `Generate HQ snapshot` with an in-place refresh of the saved candidate list after generation.
- **UI:** Snapshot generation no longer looks like a no-op when a detection produces only full-frame and Frigate-hint candidates. The picker now shows all generated candidate frames and explicitly explains when no model-crop frames were found for that detection.

## [2.9.13] - 2026-04-16

### Fixed
- **UI:** Detection detail modal media panel no longer collapses to a thin strip on mobile. The `aspect-video` panel had no `flex-shrink: 0` constraint, so the flex algorithm compressed it when the detail panel's content was tall. Added `shrink-0` to prevent this; the image/video area now correctly fills its 16:9 height on all mobile viewports.

## [2.9.12] - 2026-04-16

### Fixed
- **UI:** High-confidence audio-confirmed detections on detection cards now correctly show the musical note badge instead of a tick. The tick was shown when `audio_confirmed` was true and score exceeded 0.7; it now uses the same musical note icon as lower-confidence audio matches.

## [2.9.11] - 2026-04-16

### Changed
- **UI:** Audio match badge on detection cards and the audio section icon in detection details now use a musical note icon instead of a microphone.

## [2.9.10] - 2026-04-16

### Changed
- **UI:** Species leaderboard Most Active highlight card now has the same icon-badge treatment as Rising and Most Recent: a bar-chart icon in an emerald-tinted pill replaces the old blurred background image.
- **UI:** Rank medals in both Top Performers cards and the Full Rankings table now use 🥇🥈🥉 emoji instead of custom SVG rosette badges, keeping the two sections visually consistent with each other.
- **Docs:** Comprehensive documentation review — BirdNET-Go GitHub/Docker URLs corrected, legacy split deployment marked with warnings throughout, new MQTT Broker Setup guide, expanded Frigate integration and Deep Video Analysis pages, internal dev plans folder removed.

### Fixed
- **UI:** The Errors tab badge in the notification drawer no longer increments for SSE disconnections that happened while the browser tab was in the background. These events are transient, self-healing, and not user-actionable. All events remain preserved in the full diagnostics export; only the nav-badge count is filtered.
- **UI:** Cloudflare/nginx gateway errors (HTTP 502/503/504) during container startup no longer appear in the Errors diagnostics tab. These are transient infrastructure events that self-heal on the next poll tick. The raw HTML error page body is no longer stored as the error message; the logger still records them for traceability.

## [2.9.9] - 2026-04-16

### Changed
- **UI:** Species leaderboard bar chart (detections over time) no longer shows a legend. The series composition is already visible on hover; the legend was redundant visual noise alongside the chart itself.
- **UI:** Species leaderboard Rising and Most Recent highlight cards are redesigned. The blurred detection-image background is replaced with a clean icon badge (trending-up arrow for Rising, clock for Most Recent) against a tinted card background, improving legibility across all images.
- **UI:** Full Rankings table in the species leaderboard now uses the same rosette SVG badges (gold / silver / bronze) as the Top Performers section. The previous medal emoji approach was visually inconsistent between the two tables.
- **UI:** Video player now uses the browser's native `<video controls>` element directly. Plyr has been removed. All existing UI state — the playing/paused/buffering/ended status pill, the Preparing overlay, share link buttons, download button, and share manager — continues to work via native `HTMLVideoElement` events. Autoplay with muted fallback is handled programmatically; the `autoplay` HTML attribute is not used to avoid browser autoplay-policy races.

### Fixed
- **UI:** Detection modal bottom overlay (species name, sub-name, play button) no longer bleeds over the detail panel on mobile. `overflow-hidden` is applied to the media panel so the `absolute`-positioned overlay is clipped to the video area. Long species names are also truncated to keep the play button on-screen at all times.
- **UI:** Full-visit clip availability now self-corrects shortly after a detection is created. When a probe returns `available=true` but `fetched=false` (the clip exists in Frigate but the local cache has not caught up yet), the store schedules a single re-probe after 8 seconds so the UI reflects auto-caching completing without requiring any user interaction.

## [2.9.8] - 2026-04-15

### Added
- **UI:** Leaderboard species page gains a hero card at the top of the detail panel: shows the most recent detection thumbnail for the selected species, a live pulse indicator when a detection occurred in the last 60 minutes, and a colour-coded confidence badge (green/amber/red by threshold tier).
- **UI:** Species comparison chart is redesigned — the previous line chart is replaced with a donut breakdown (detection share by species) and a stacked bar timeline, giving a clearer at-a-glance picture of species proportions and activity patterns over the selected period.
- **Backend:** Model download integrity verification now reads `sha256`, `labels_sha256`, and `weights_sha256` fields from the downloaded `model_config.json` sidecar, in addition to any values in the Python registry. Config-file values take precedence, so model refreshes on the GitHub Release page are verified without requiring a code deploy. All shipped model config files on the release have been updated with verified checksums sourced from the live production container.

### Changed
- **UI:** Leaderboard weather overlay legend entries (Temperature, Wind Speed) are no longer shown as coloured label boxes — the Y-axis scale alone communicates the range. Both axes remain visible when overlays are active; only the redundant legend items are suppressed.
- **UI:** Sidebar active navigation item now has a 3px left-edge accent bar in the theme's primary colour (teal in default, blue in bluetit) so the current route is immediately legible at a glance instead of relying on the faint background tint alone.
- **UI:** Inactive sidebar navigation text is slightly brighter in dark mode (`slate-300` instead of `slate-400`) for better readability against the near-black background.
- **UI:** Bluetit theme sidebar now has a subtle blue-50 background tint so it feels cohesive with the rest of the blue theme rather than matching plain light mode.
- **UI:** Bluetit light-mode detection cards now have a stronger blue-tinted box-shadow and a more opaque border so cards are clearly distinct from the `#eef3fb` page background.

### Fixed
- **Fixed:** Leaderboard chart no longer compresses the plot area when weather overlays (temperature or wind) are active. The right-side weather axes now use `tickAmount: 4` and a capped label width so they occupy a predictable, compact column regardless of value range.
- **Fixed:** Featured "last N days" stat card on the leaderboard now uses an emerald-tinted background accent instead of a straight top border, which clashed visually with the card's rounded corners.
- **Fixed:** Heading hierarchy on Dashboard and Species pages corrected from h1→h3 jumps to h1→h2, fixing a WCAG sequential-heading-order violation flagged by Lighthouse.
- **Fixed:** Detection card overlay badges (favourite star, verified tick, audio-confirmed mic) now carry `role="img"` so screen readers do not encounter `aria-label` on an element with no accessible role.
- **Fixed:** "Last 3 days" pill text on the Dashboard discovery feed now uses `text-slate-600` instead of `text-slate-500`, bringing the contrast ratio from ~3.4:1 to ~4.7:1 and passing WCAG AA for small text.
- **Fixed:** Detection card image overlay badges now use a slightly more opaque backdrop (`bg-black/60`) so count and status labels remain legible over bright image backgrounds.
- **Fixed:** MQTT event task dictionaries (`_event_task_tails`, `_event_tail_depths`, `_event_pending_tasks`, `_event_pending_payloads`) now have orphaned entries swept out periodically. Followup tasks created inside `_run_pending` did not register done-callbacks, so if a task completed while no new MQTT activity arrived for that event the corresponding tail entries could accumulate indefinitely. The connection watchdog now calls `_sweep_stale_event_task_entries()` on each iteration to remove entries whose tasks are done and have no pending work.
- **Fixed:** SSE stream connections authenticated with a JWT token are now terminated gracefully when the token expires during a long-lived session. The event generator checks token expiry every 60 heartbeats (~20 minutes) and sends a `session_expired` event before closing the stream, instead of the previous behaviour of keeping stale sessions alive indefinitely.
- **Fixed:** Notification and service-test endpoints (`/settings/mqtt/test-publish`, `/settings/notifications/test`, `/settings/birdweather/test`, `/settings/llm/test`) now return proper HTTP status codes for error cases. External service failures (unreachable broker, failed webhook, bad token) return `502`; configuration/validation errors (missing token, disabled service, unknown platform) return `400`. Previously all error paths returned `200` with a `"status": "error"` body, which masked failures from any HTTP-aware caller.

## [2.9.7] - 2026-04-15

### Security
- **Fixed:** Rate-limit IP spoofing via `X-Forwarded-For` — the login brute-force protection now uses `request.client.host` (already normalised by `ProxyHeadersMiddleware`) instead of reading raw proxy headers directly. Previously, any client could set `X-Forwarded-For: 1.2.3.4` and bypass the 5-per-minute login limit entirely.
- **Fixed:** Git hash and branch name are no longer returned in the unauthenticated `/api/version` response, reducing reconnaissance surface. Both fields remain available in the authenticated `/api/health` endpoint.
- **Fixed:** JWT expiry `datetime` is now kept timezone-aware throughout token validation instead of stripping timezone info after decode, preventing potential naive/aware comparison bugs in downstream code.
- **Fixed:** Discord notification errors no longer risk logging the webhook URL — `httpx` exception strings could include the request URL; the error log now records only the exception type and response status.

### Fixed
- **Fixed:** Model downloads now include SHA-256 checksum verification infrastructure. When a `sha256`, `labels_sha256`, or `weights_sha256` field is present in the model registry entry, the downloaded file is verified before activation. Entries without checksums log a warning. This closes the path where a truncated or tampered download could be silently activated as the live ML model.
- **Fixed:** The three per-event lock dictionaries in the Frigate media proxy (`_preview_locks`, `_recording_clip_fetch_locks`, `_snapshot_generation_locks`) are now `WeakValueDictionary` instances. Entries are automatically removed once no coroutine holds a reference, preventing unbounded memory growth over long-running deployments with thousands of unique event IDs.
- **Fixed:** Partial video download temp files are now guaranteed to be cleaned up when an auto-video classification task is cancelled mid-download, preventing leaked `.mp4` files accumulating in the OS temp directory.
- **Fixed:** `location_temperature_unit` is no longer silently dropped when submitted alongside `location_weather_unit_system` in a settings save. Both fields are now applied independently.
- **Fixed:** Duplicate MQTT event inserts (same `frigate_event` ID, possible after service restart) are now treated as idempotent and logged at debug level instead of being recorded as pipeline stage failures.
- **Fixed:** `_table_columns()` in `DetectionRepository` now validates the table name against an explicit whitelist before executing the `PRAGMA table_info()` query. The same pattern is applied to the `GET /api/debug/db/stats` endpoint.
- **Fixed:** The taxonomy repair endpoint no longer uses a redundant `is_running` pre-check before acquiring the maintenance coordinator lock. The coordinator's `try_acquire()` is the authoritative serialiser and the pre-check was a TOCTOU race.
- **Fixed:** Taxonomy repair job progress bar now correctly shows `failed` (red) when the repair errors out. Previously `progress_state === 'failed'` fell through to `closeActiveByPrefix('stale')`, making a failed repair visually indistinguishable from a job that never ran.

## [2.9.6] - 2026-04-15

### Fixed
- **Fixed:** The MQTT stall watchdog no longer fires false-positive reconnects when the feeder is genuinely quiet. YA-WAMF now subscribes to the `frigate/available` retained MQTT topic (published by every Frigate instance since v0.9.0) and uses it as an availability gate: when Frigate explicitly reports `"online"`, all stall-reconnect paths are suppressed regardless of how long `frigate/events` has been silent. When `"offline"` is received, a focused `frigate_went_offline` diagnostic is recorded immediately instead of waiting 30 minutes. When the topic has never been seen, all existing stall-check behaviour is preserved unchanged as a fallback. The `/health` endpoint now exposes a `frigate_availability` dict with `status` and `last_seen_age_seconds`, and the `stall_recovery_warning_active` flag is suppressed while Frigate is confirmed online so the system no longer reports a degraded status during normal feeder quiet periods. (Issue #18 / #33 false-positive follow-up)
- **Fixed:** The taxonomy repair job progress bar now shows as completed instead of stale after the repair finishes. The Settings page was unconditionally calling `closeActiveByPrefix('taxonomy:', 'stale')` whenever `is_running` was false, which marked a just-finished job as stale on every subsequent poll. The handler now checks the backend-provided `progress_state` field and calls `markCompleted` when the job has finished, mirroring the pattern used by the batch analysis handler. (Issue #33)

## [2.9.5] - 2026-04-13

### Fixed
- Detection and events modals now force-probe full-visit clip availability when opened, clearing stale `unavailable` cache from a previous check.
- Detections list, settings, and auth feature flags now refresh automatically after tab regains focus or after SSE reconnects, catching events missed during connection gaps.

## [2.9.4] - 2026-04-13

- **Fixed:** The Errors page pipeline card no longer shows `CRITICAL` status for historical stage failures that have already resolved. The card now reflects `critical_failure_active` (which expires 300 seconds after the last failure) so the status clears automatically once the pipeline recovers, and the summary line distinguishes an active critical failure from a resolved historical one. The incident-synthesis path in the diagnostics store also now guards on the active flag, so a resolved historical failure no longer continues to produce new critical incident records on each health poll. (Issue #18 diagnostics follow-up)
- **Changed:** The MQTT Frigate-topic stall watchdog threshold (`MQTT_FRIGATE_TOPIC_STALE_SECONDS`) now defaults to 1800 seconds instead of 300. The previous 5-minute threshold caused the watchdog to fire continuously between bird visits on low-traffic feeders, producing repeated unnecessary reconnects and a small per-reconnect window where live Frigate events could be missed. The new default matches the real intent of the watchdog — detecting a genuinely stalled MQTT broker — while avoiding false-positive reconnects during normal feeder quiet periods. Note: the BirdNET-assisted stall check threshold (`MQTT_FRIGATE_TOPIC_STALE_SECONDS / 2`) moves to 900 s accordingly; on low-traffic feeders the independent 1800 s watchdog path becomes the primary stall detection path, which is the intended behavior. The env-var override remains available for operators who need a tighter threshold. (Issue #18)

## [2.9.3] - 2026-04-12

- **Fixed:** The owner-only timezone repair workflow now respects the same shared maintenance-work gate as backfill, taxonomy sync, and analyze-unknowns, so it cleanly returns a busy response instead of overlapping other maintenance jobs. The repair scan is also now bounded to legacy detections from the March 31, 2026 UTC timestamp regression window instead of sweeping the full detections table. (Issue #39 follow-up)
- **Changed:** Maintenance workflow concurrency is now controlled independently from video-analysis concurrency. A dedicated `maintenance_max_concurrent` setting defaults to `1`, so backfill, taxonomy repair, timezone repair, analyze-unknowns, and queued maintenance video work remain serialized by default even when owners raise `video_classification_max_concurrent` for clip analysis throughput. The Settings UI now explains that `1` is the recommended maintenance value and clarifies that in-process video analysis is safest at concurrency `1` unless the runtime has been explicitly validated under overlap. (Issue #33 / maintenance hardening)
- **Fixed:** Owner diagnostics bundles and workspace payloads now include taxonomy-repair status and shared maintenance-slot status, so taxonomy failures and maintenance-lane pressure are preserved in support artifacts instead of showing up only as unrelated health noise. (Issue #33 diagnostics follow-up)
- **Fixed:** Live MQTT classification now falls back more defensively when the primary Frigate cropped snapshot is temporarily unavailable. If the cropped snapshot path returns `404` or another fetch failure, YA-WAMF now retries within the normal freshness budget and then falls back through the uncropped Frigate snapshot, Frigate thumbnail, and any cached snapshot before dropping the event as `classify_snapshot_unavailable`. High-quality bird crop replacement now also prefers Frigate `box` / `region` hints before invoking the local crop detector, reducing unnecessary crop-model work when Frigate already provides a usable bird box. (Issue #18 / #33 follow-up)
- **Fixed:** YA-WAMF now includes an owner-only timezone repair workflow for legacy detections affected by the March 31, 2026 UTC timestamp normalization change. The backend can preview and apply safe repairs by validating each stored detection time against the corresponding Frigate event `start_time`, only rewriting rows whose difference is a whole-hour timezone offset. Ambiguous rows and detections whose Frigate events are no longer available are left untouched instead of being guessed. The Settings Data tab now exposes this repair flow with localized UI strings. (Issue #39)
- **Fixed:** CUDA inference capability detection now fails closed when ONNX Runtime advertises `CUDAExecutionProvider` but the provider cannot actually load inside the container. YA-WAMF now runs a safe CUDA provider probe before marking CUDA available, falls back cleanly to CPU when NVIDIA runtime libraries are missing (for example `libcublasLt.so.12`), and surfaces the probe failure in Detection settings instead of repeatedly attempting a broken CUDA path. (Issue #18 follow-up)
- **Fixed:** The official backend and monolithic images now package the CUDA 12 / cuDNN 9 userspace runtime needed by `onnxruntime-gpu`, and YA-WAMF explicitly preloads those packaged libraries before probing or creating CUDA sessions. With a normal NVIDIA container runtime on the host (`gpus: all` / NVIDIA Container Toolkit), CUDA inference should now work as a supported image path instead of depending on ad-hoc host library injection. (Issue #18 follow-up)
- **Fixed:** Live event processing now treats Frigate snapshot unavailability as a bounded recovery condition when MQTT status shows a Frigate stall or stall-recovery reconnect in progress. Instead of dropping immediately after one 2-second retry, the event processor now keeps retrying snapshot fetches for a short, freshness-bounded window so brief Frigate outages or reconnect gaps do not turn into `classify_snapshot_unavailable` drops while BirdNET and MQTT recovery are still healthy. (Issue #33 follow-up)
- **Fixed:** Issue `#33` background maintenance work is no longer allowed to starve indefinitely behind a continuously busy live pipeline. The classifier admission coordinator now grants aged background image work a bounded starvation-relief slot after a short wait, and the maintenance video queue similarly allows one aged maintenance start through under live pressure unless MQTT pressure is already critical. Status payloads now expose when starvation relief is active so diagnostics can distinguish genuine hangs from intentional prioritization. (Issue #33 follow-up)
- **Fixed:** Issue `#33` owner-triggered maintenance now exposes explicit queue-health state and applies safer admission guardrails. Maintenance video status now reports when work is merely queued, deprioritized behind live traffic, stalled under sustained pressure, or recovering from repeated failures. Repeated `Analyze Unknowns` requests now coalesce into the current in-progress batch instead of piling on more maintenance work, while taxonomy repair and historical backfill reject new starts when maintenance is already badly backlogged or a taxonomy run is active. (Issue #33 follow-up)
- **Fixed:** Top-level `/health` status now treats high MQTT handler concurrency as a pressure signal instead of an automatic degradation. YA-WAMF still reports MQTT `pressure_level`, but the service only flips to degraded for MQTT when handler-slot backlog waiting is actively blocking the message loop or a recent slot-wait exhaustion indicates real saturation. This keeps the extreme `issue33-live` hammer profile from looking unhealthy solely because the broker is busy while events are still completing normally. (Issue #33 follow-up)
- **Fixed:** MQTT status now exposes backlog composition so `#33` live-hammer saturation is diagnosable instead of opaque. `/health` now reports per-topic in-flight counts, dispatch totals, Frigate event-tail depth, and whether BirdNET audio work is being coalesced. Under sustained BirdNET bursts, YA-WAMF now keeps only the freshest pending audio payload while one audio task is already active, instead of queuing every intermediate BirdNET MQTT message as separate in-flight work. This preserves recent-audio freshness while reducing low-value MQTT backlog growth under extreme combined load. (Issue #33 follow-up)
- **Fixed:** Issue `#33` Frigate-event backlog is now bounded per event instead of growing an arbitrarily deep same-event tail under extreme load. When newer actionable MQTT payloads arrive for an event that already has active work in flight, YA-WAMF now keeps only the freshest pending Frigate payload for that event, discards superseded intermediate updates, and exposes the superseded count in MQTT health. This preserves latest event state while reducing low-value duplicate work during heavy burst conditions. (Issue #33 follow-up)
- **Fixed:** Leaderboard species rows now use canonical species names for navigation instead of leaking arbitrary variant display labels from individual detections. That means Top Performers / Full Rankings entries such as `House Finch` or `Northern Cardinal` no longer open species modals using variant labels like `House Finch (Female/immature)` that could return `Not Found`. Leaderboard AI chart analysis now also includes weather and sunrise/sunset metadata from the rendered timeline when available, so weather-correlation summaries no longer claim the chart lacks weather data when the underlying leaderboard range already has it. (Issue #40)
- **Fixed:** The frontend no longer misreports backend startup/restart failures as an authentication prompt. When `/api/auth/status` is temporarily unavailable during startup, model reloads, or crash recovery, YA-WAMF now shows a backend-unavailable/retry state instead of collapsing into the login screen. This makes issue `#36` diagnosable as service instability rather than a false auth lockout.
- **Fixed:** Split-backend Docker installs now keep downloaded models on the persistent `/data` volume instead of the container filesystem. The backend image default now points at `/data/models`, and startup will migrate non-conflicting legacy `/app/data/models` entries forward when that older baked-in default is detected, without overwriting anything already present in `/data/models`. This prevents upgrades from continuing to use stale in-container model state that disappears on backend container replacement. (Issue #36 follow-up)
- **Fixed:** The blocked-species picker now searches cached taxonomy and stored detections in addition to the active classifier label list. That means nuisance non-bird taxa such as `Zebra Mussel`, `Bank Vole`, or other previously detected wildlife can be added to the structured blocked list even when the current model no longer exposes them directly. (Issue #37 follow-up)
- **Fixed:** Runtime classifier fallback now fails safely instead of silently installing an unloaded fallback model. When OpenVINO load falls back to ONNX Runtime CPU, or ONNX Runtime falls back to OpenVINO CPU, YA-WAMF now only adopts that fallback if the replacement model actually loads. Otherwise it continues to the final TFLite fallback instead of leaving the classifier in a broken `loaded=false` state that later produced empty historical-classification results. Historical backfill now also reports `background_image_model_unavailable` instead of the misleading generic `classification_failed` when the bird model is unavailable. (Issue #33 follow-up)
- **Fixed:** Model downloads no longer fail with a cross-device rename error (`EXDEV`) when the persistent data volume is mounted on a different filesystem than the container's writable layer. `model_manager` now falls back to a copy-then-delete strategy when `os.rename` raises `EXDEV`, and the `MODELS_DIR` resolution correctly detects a mounted `/data` volume even when the `models/` subdirectory does not yet exist. Bundled model files have been removed from the Docker image entirely — all models are downloaded from GitHub Releases at runtime. (Issue #38)
- **Fixed:** Blocked video classification results are now persisted and surfaced to the user. When a video analysis result matches a blocked species the result is stored in the database (`video_result_blocked` column) but not promoted to the primary detection species. The detection modal shows an amber "Matched a blocked species — not applied" note beneath the video label so owners can see why a video result was suppressed without having to infer it from missing data. (Issue #37 suggestion 1)
- **Fixed:** The video analysis section of the detection modal now displays the resolved common name instead of the raw scientific name when a wildlife-wide model (ConvNeXt, EVA-02) stores a scientific name as the video classification label but the primary detection already has a common name resolved. (Issue #37 suggestion 1)
- **Added:** Events multi-select now includes "Reclassify Selected" and "Delete Selected" actions alongside the existing "Manual Tag Selected" action. Bulk delete calls the new `POST /api/events/bulk/delete` endpoint which removes each detection, broadcasts an SSE `detection_deleted` event per item, and returns a summary with success and failure counts. (Issue #37 suggestion 2)
- **Added:** OpenRouter.ai is now a supported AI provider alongside Gemini, OpenAI, and Claude. Configure it by selecting "openrouter" in AI settings and entering an OpenRouter API key. OpenRouter's OpenAI-compatible API is used for both vision analysis and chat, allowing access to any model available on the OpenRouter platform. (Issue #37 suggestion 3)
- **Fixed:** The Events explorer now refreshes its species and camera filter options immediately after hide/delete mutations, including deletes triggered from the detection modal. Species with no remaining detections no longer linger in the Events species list until a manual refresh or page reload. (Issue #37 follow-up)

- **Changed:** The Jobs page now keeps `Recent` history stable and easier to scan, with newest-finished jobs first and compact job-type icons. The `Active` section now reflects the real backend model instead of inventing fake thread slots: it renders actual running jobs only, keeps their order stable by start time, and treats detection/weather backfills as coordinator jobs that manage classifier worker capacity rather than pretending one backfill job is multiple parallel job cards.
- **Fixed:** Detection AI naturalist results now persist cleanly in the UI after generation. The analysis endpoint returns the saved timestamp, the detection modal writes the fresh `ai_analysis` and `ai_analysis_timestamp` back into the current detection/store state immediately, and selected-detection sync now treats AI fields as first-class state so reopening a detection no longer drops a previously generated analysis. Manual retagging also clears stale AI analysis fields in the UI at the same time it invalidates the old species analysis.
- **Fixed:** Detection AI analysis now follows the same canonical media order as the rest of the app. Owner-triggered analysis now prefers a persisted full-visit recording clip when one exists, otherwise falls back to the Frigate event clip, and finally to a snapshot. Frame sampling stays middle-biased for both clip sources, with a wider central window for full visits so long visits are analyzed more gracefully.
- **Fixed:** The Jobs page now reconciles detection and weather backfill progress independently of the Settings page, so stale synthetic backfill lanes no longer linger in `Notifications & Jobs` after a job finishes or disappears from `/api/backfill/status`. Backfill lane polling also tolerates one failed kind-specific status fetch without freezing the other lane.
- **Fixed:** Low-priority image classification now uses longer admission windows for heavy background callers instead of immediately failing with `background_image_overloaded` after the default `0.5s` queue budget. Historical backfill snapshot classification and maintenance snapshot-fallback classification now pass a larger queue timeout into the background classifier, reducing false terminal capacity errors while leaving live-image responsiveness unchanged.
- **Changed:** The Jobs page now keeps active work in stable visual lane slots instead of reshuffling cards on every poll, and backfill/weather-backfill progress now derives a scoped total from observed progress when the backend reports a running job with `total=0`. The active slots also use clearer icon-led lane and idle states for faster scanning.
- **Fixed:** Detections are no longer reported as “missing in Frigate” when YA-WAMF still has cached media. The Events API now reports cache-backed snapshots and manually fetched full-visit clips honestly even after Frigate event metadata ages out, and the detection modal now uses a softer icon-only Frigate state instead of a hard red badge when media is still recoverable.
- **Fixed:** Maintenance video-classification timeouts for issue `#33` now degrade more safely. When an owner-triggered maintenance job times out and snapshot fallback is allowed, YA-WAMF now records richer timeout diagnostics (source, frame budget, clip probe data, provider/runtime context) and retries that item through snapshot classification instead of immediately treating the timeout as an unrecoverable failure. The video-classifier health payload now also exposes per-source timeout counters plus the latest live and maintenance timeout context.
- **Fixed:** Video-classification jobs are now source-aware for `#33` hardening. Owner-triggered maintenance/bulk analysis uses a separate maintenance breaker, so repeated batch `video_timeout` failures no longer open the live auto-video circuit that guards normal detections. Timeout diagnostics now also record the job source, camera, clip byte size, and runtime/provider context for easier root-cause analysis in exported bundles.
- **Changed:** Desktop navigation is now sidebar-only. The old horizontal desktop nav/layout mode has been removed, legacy stored `layout=horizontal` preferences are migrated back to `vertical`, the appearance layout picker is gone, and the current mobile menu/top-bar behavior stays unchanged.
- **Fixed:** Replacing a cached canonical snapshot now also invalidates the derived card thumbnail, so Events/Explorer cards cannot keep serving a stale pre-HQ image after snapshot regeneration or high-quality replacement.
- **Fixed:** Cleaned dead imports and an unused local from active backend runtime modules so `ruff` output is higher-signal again on the current media/species/auth work.
- **Fixed:** Detection-card thumbnail requests now prefer a derived thumbnail from the canonical cached snapshot when one exists, so Events/Explorer cards visibly benefit from HQ snapshot generation instead of continuing to show Frigate's tiny low-resolution thumbnails.
- **Fixed:** Backfilled detections now participate in the same high-quality snapshot pipeline as live ingest. YA-WAMF caches the backfill snapshot, queues HQ replacement without silently dropping overflow during large backfills, and when the original Frigate event clip is gone it now falls back to the best available full-visit recording clip instead of leaving the raw snapshot in place.
- **Changed:** Completed a broad UI translation pass across all supported locales (`de`, `es`, `fr`, `it`, `ja`, `pt`, `ru`, `zh`) for previously fallback-heavy active strings. Public-view badges, explorer controls, full-visit/video labels, diagnostics copy, leaderboard analytics controls, and new settings/debug/full-visit capability copy now resolve through locale files instead of inline English defaults.
- **Added:** Blue Tit color theme — a selectable accent palette inspired by the app icon that remaps teal/emerald accents to cobalt blue and golden yellow across cards, buttons, gradients, navigation, and focus rings. Selectable in Appearance settings alongside the existing font and layout options, with full i18n support.
- **Changed:** Detection cards redesigned for clarity. Image overlay reduced to confidence badge, time/play controls, and icon-only favorite/verified/audio badges. Audio details, weather breakdown, classification source, and Frigate score moved to the detection modal only. Weather now shown as a compact condition icon with temperature. Camera and date collapsed to a single metadata line.
- **Changed:** Dashboard hero card streamlined to show time, camera, weather condition, and temperature in a single compact row with SVG icons instead of emoji. Detailed weather pills (rain, snow, cloud cover, wind speed) removed from the hero overlay — full weather breakdown remains accessible in the detection modal. Discovery Feed section divider now uses a bottom border, bolder typography, and bordered badge for clearer visual separation from the hero area.
- **Added:** Frigate object-detection score now displayed in the detection modal metadata grid so it remains accessible after removal from the card overlay.
- **Changed:** Leaderboard page redesigned for clarity and visual polish. Removed duplicate hero stat pills, added accent borders and color-coding to summary cards (emerald/amber/sky), consolidated chart controls into a single toolbar row, collapsed weather overlays into an expandable section with active-state toggle styling, replaced chart stat badges with a compact inline summary, redesigned top-3 podium cards with gradient rank badges and proportional detection count bars, upgraded species table with larger rounded thumbnails, inline count bars, striped rows, and color-coded trend values, and added section wayfinding labels.
- **Fixed:** MQTT stall-recovery reconnects are now capped at a configurable maximum (default 5) consecutive no-Frigate reconnects. When the cap is reached, YA-WAMF stops the reconnect loop and records a focused `frigate_recovery_abandoned` diagnostic directing the user to check their Frigate MQTT topic configuration, instead of reconnecting endlessly when Frigate is permanently unreachable or misconfigured (Issue #33 hardening).
- **Fixed:** Video classifier temporary file cleanup now suppresses `OSError` so a secondary cleanup failure cannot mask the actual classification result or error.
- **Fixed:** eBird CSV export now annotates the species comment and submission comment columns with `common name unavailable` when a row falls back to the scientific name because no English common name could be resolved. This makes scientific-name-only rows visually identifiable before eBird import (Issue #23 hardening).
- **Added:** Deploy-recovery now tracks a cumulative recovery-attempt counter in local storage (`getRecoveryCount()`). Diagnostics bundles can inspect this to determine whether a user's tab has been stuck in a repeated reload loop versus a one-time recovery event (Issue #35 hardening).
- **Added:** Regression coverage for circuit-breaker auto-close after cooldown expiry, MQTT stall-recovery reconnect cap and abandoned-diagnostic recording, `MqttError`-path intentional-reconnect flag clearing, and Home Assistant coordinator resilience to malformed `latest_detection` payloads (missing `frigate_event`, non-string `detection_time`, non-integer `total_count`).
- **Fixed:** Automatic video-analysis state now truly takes over detection cards. While a card is being analyzed, the analysis overlay sits above all other card chrome, the timestamp/play/full-visit/action controls are suppressed, and the card border shifts to an analysis accent so hidden controls no longer bleed through above the progress UI.
- **Fixed:** Thumbnail and full snapshot cache behavior are now separated. `thumbnail.jpg` no longer poisons the canonical event snapshot cache, the detection details modal now uses `snapshot.jpg` instead of the low-resolution thumbnail route, and the full snapshot proxy self-heals obviously thumbnail-sized cached "snapshots" by evicting and refetching them.
- **Fixed:** Manual tagging in the Events explorer is now consistently owner-only. The UI no longer exposes multi-select tagging or modal retag/reclassify/delete controls until auth status has loaded successfully and owner access is confirmed, and auth-status load failures now fail closed instead of leaking owner controls.
- **Changed:** The Events explorer multi-select cards now use a full selected-card veil instead of the old in-image `Select` / `Selected` pill or a weak corner selector. Selected cards now get a bolder cyan card border, a frosted cyan-blue overlay above the card content, and a centered checkmark so bulk selection reads clearly from the grid while intentionally masking the underlying card details.
- **Changed:** Full-visit playback now uses a single canonical clip contract in the UI. The player always opens `/api/frigate/{event_id}/clip.mp4`, promoted full visits replace the canonical clip automatically for both authenticated and guest/public viewers, and the old event-vs-full toggle has been removed in favor of a passive full-visit indicator.
- **Fixed:** MQTT stall recovery now stays armed across reconnect boundaries for the `#33` live-ingest failure mode. If a Frigate-topic stall triggers a reconnect and BirdNET remains active in the next MQTT session, YA-WAMF can now detect that Frigate still never resumed and force another recovery reconnect instead of going blind because the new session had zero Frigate messages.
- **Added:** MQTT health now raises a focused stall-recovery warning when Frigate still has not resumed after a prior BirdNET-assisted recovery reconnect. `/health` now exposes the consecutive no-Frigate reconnect count and degrades status while that post-reconnect blind spot is still active, making issue `#33`-style live-ingest regressions visible before users have to infer them from missing detections.
- **Added:** A dedicated `scripts/run_issue33_harness.py` soak harness now exercises the live-ingest and batch-video symptoms seen in issue `#33`. It can stop synthetic Frigate traffic while BirdNET keeps flowing, optionally add unknown-analysis pressure, and fails on missing MQTT recovery reconnects, video-circuit openings, or excessive video-queue backlog.
- **Fixed:** The issue `#33` harness now treats its own induced Frigate stall as test stimulus rather than an automatic failure. A run now passes when BirdNET stays active, the required MQTT liveness reconnect occurs, and the video queue stays healthy, instead of inheriting issue-22 semantics that always fail on the intentionally created stall window.
- **Changed:** The issue `#33` harness can now log in with owner username/password directly instead of requiring a manually copied JWT. Credential-based runs fail with clearer login errors, and the run summary records whether authenticated owner pressure was exercised without writing the password into artifacts.
- **Fixed:** Auto-generated full-visit clips no longer cache prematurely truncated recording windows. YA-WAMF now waits until the requested Frigate recording span should be complete before fetching, validates cached `_recording.mp4` clips against the expected window duration, and evicts stale short recording clips plus their preview assets so later requests can self-heal from Frigate instead of serving a permanently shortened “full visit”.
- **Fixed:** The Home Assistant integration no longer treats `Last Bird Detected` as a plain species-name-only state for repeated detections. The sensor now only emits when a new detection event arrives, so repeat visits from the same species do not get silently swallowed by unchanged coordinator polls.
- **Added:** Home Assistant now exposes `Last Detection Event` and `Last Detection Time` sensors. These provide stable automation triggers for every new detection and a proper timestamp entity instead of relying on raw string attributes.
- **Fixed:** `/api/stats/daily-summary` now computes its 24-hour window using the same naive-UTC basis as persisted detections. This prevents Home Assistant and other clients from lagging behind recent detections when the host local timezone is offset from UTC.
- **Fixed:** Rolling-summary follow-on contracts are now aligned with that UTC window. The Home Assistant count sensor now models the API value as a rolling 24-hour measurement instead of a monotonic "today" total, daily-summary species cards now choose their representative `latest_event` by newest `detection_time` instead of lexicographic event id, and nearby AI/video-share timestamp responses now use the same explicit-UTC serialization contract as the main detection API.
- **Fixed:** The Home Assistant polling coordinator now normalizes malformed `latest_detection`, `top_species`, and `total_count` fields from `/api/stats/daily-summary` instead of leaking invalid payload shapes into sensor state.
- **Added:** Owner diagnostics workspace exports now preserve raw backend diagnostic events and a focused `video_classifier` summary in downloaded issue bundles. Circuit-breaker incidents now carry the latest `video_circuit_opened` context, likely last error, and recent video-classifier events so support bundles retain the root-cause evidence instead of only the grouped health symptom.
- **Changed:** The `Error Bundles` section on the owner `Errors` page now highlights the newest captured bundle in a dedicated availability card and presents saved bundles as clearer cards with a pinned `Newest` state, notes preview, and stronger empty-state copy.

- **Changed:** Browser E2E smoke tests now accept `YAWAMF_BASE_URL` for monolith runs instead of assuming the legacy split-stack `yawamf-frontend` hostname, and the leaderboard inspection smoke test now expects the raw histogram default instead of the old area-chart default.
- **Fixed:** MQTT stall-recovery reconnects no longer get stuck in a clean reconnect loop. When the watchdog intentionally disconnects a stalled MQTT session, the client now clears its pending reconnect flag on the normal post-loop path as well as the `MqttError` path, preventing the monolith from reconnecting endlessly without ever consuming new Frigate or BirdNET messages. This restores recent-audio freshness and normal MQTT topic counters after a stall-recovery event.
- **Changed:** The leaderboard page now opens the `Detections over time` chart in raw histogram mode by default, with smoothing disabled until the user opts in through the existing chart controls.
- **Fixed:** Stale tabs now recover more cleanly after deploys. The app shell classifies chunk-load and dynamic-import failures as likely stale-bundle errors, performs a guarded one-shot reload per frontend build, and falls back to a warning toast instead of looping if the same stale-bundle condition persists after reload.
- **Fixed:** Owner health checks now treat a backend/frontend build mismatch as a deploy-recovery signal instead of only a diagnostics signal. When the backend version moves ahead of the current bundle, the app uses the same guarded reload path to refresh an old tab before its stale UI state drifts further.
- **Added:** Pure deploy-recovery regression coverage now locks in the stale-bundle classifier, one-shot reload guard, warning fallback, and backend/frontend version-drift handling.
- **Fixed:** Batch-analysis progress cards now recover cleanly after a backend redeploy or restart. When owner health checks detect a new backend `startup_instance_id`, the frontend clears only the synthetic `reclassify:progress` batch state and lets the next successful queue-status poll recreate it if work is still running, preventing old tabs from showing a stale `Working...` batch card indefinitely after `/api/maintenance/analysis/status` returned transient `502` errors during a deploy.
- **Fixed:** Owner queue-status polling now explicitly bypasses browser/proxy caches and also self-heals orphaned synthetic `Batch Analysis` jobs. If a tab misses the terminal batch update but later receives a fresh zero-queue `/api/maintenance/analysis/status` response, the stale `reclassify:progress` card is settled automatically instead of lingering at states like `0 / 21 · 1 stale` until a manual refresh.
- **Added:** Live-update regression coverage now asserts that backend instance changes clear orphaned synthetic batch-analysis state without removing per-event reclassify jobs or per-event progress notifications.
- **Fixed:** Detection and stats timestamps now follow an explicit UTC API contract instead of leaking naive server-local datetimes. New detections, notification/update timestamps, SSE payloads, daily summary latest-detection cards, leaderboard species `first_seen` / `last_seen`, species stats, and related nested detection responses now serialize datetimes with an explicit `Z` suffix so browsers render the correct local wall time instead of treating UTC values as already-local timestamps.
- **Added:** Regression coverage now asserts explicit UTC serialization on live detection broadcasts, `/api/events` rows, `/api/stats/daily-summary` latest detections, and species stats `first_seen` / `last_seen` / `recent_sightings` payloads, including legacy naive timestamps already stored in SQLite.
- **Fixed:** The species leaderboard no longer throws `500 Internal Server Error` when `Unknown Bird` rows are present. The canonical unknown-species leaderboard window query now binds the correct rolling-window parameters for the aggregate camera-count and outer `WHERE` clauses, fixing the live SQL binding error on `/api/leaderboard/species`.
- **Fixed:** Timeline compare-series queries on the leaderboard page now include the canonical taxonomy join they rely on when resolving selected species names. This fixes the live `no such column: tc_filter.taxa_id` failure on `/api/stats/detections/timeline` when the page requests compare lines for real species.
- **Added:** Leaderboard regression coverage now exercises both `/api/leaderboard/species` with hidden noncanonical detections and `/api/stats/detections/timeline` with canonical compare-species selections, so the page’s top-species and detections-over-time sections cannot silently regress independently.

- **Changed:** YA-WAMF now documents the coming deployment transition more explicitly. `v2.x` continues to support the legacy split frontend/backend stack, but `v3.0` is now planned around a monolithic single-container deployment with a dedicated split-to-monolith migration path in the docs.
- **Fixed:** Species-name normalization for Issue #26 is now hardened across all major backend surfaces instead of only the Explorer lists. Broad and non-species model labels such as `Life (life)` and `... and allies` are now treated as `Unknown Bird` consistently for live snapshot saves, video reclassification promotion, SSE/live-update payloads, species search/catalogue pages, daily summary cards, timeline compare overlays, and maintenance unknown-detection selection.
- **Added:** A shared canonical-species helper now centralizes hidden-label handling and user-facing masking for `display_name`, `category_name`, and taxonomy fields. This preserves raw classifier labels in storage for diagnostics while ensuring normal UI/API responses only expose canonical species or `Unknown Bird`.
- **Changed:** `Unknown Bird` matching is now repository-backed and canonical. Query/filter paths no longer depend solely on exact configured unknown labels; they also include hidden noncanonical labels across `display_name`, `category_name`, `scientific_name`, and `common_name`, which keeps filtering, stats, and maintenance jobs aligned with the new masking rules.
- **Fixed:** Blocking `Unknown Bird` now also blocks hidden noncanonical model outputs that would be surfaced as `Unknown Bird` to users, preventing a policy gap where broad labels bypassed the owner’s blocklist.
- **Fixed:** Auto/video classification can no longer reintroduce hidden noncanonical labels as the primary stored species. Video results now refuse to downgrade a known species to a broad/noncanonical label and only promote such labels back to `Unknown Bird` when the existing detection is already unknown.
- **Fixed:** Species and stats aggregates for `Unknown Bird` now include historical hidden noncanonical labels, so leaderboard totals, species-detail counts, recent sightings, daily summary latest-detection cards, and timeline compare series all remain internally consistent after the canonical masking change.

- **Added:** Canonical species identity normalization is now completed end to end. YA-WAMF now treats species identity as `taxa_id` first, then `scientific_name`, instead of relying on raw `display_name` equality for key repository filters and historical rollups.
- **Added:** The maintenance taxonomy-repair action now runs an explicit canonical-identity repair flow that backfills missing taxonomy on historical detections and rebuilds species rollups afterward, so repaired rows immediately collapse into the correct canonical species stats.
- **Changed:** `species_daily_rollup` now stores canonical identity fields (`canonical_key`, `scientific_name`, `common_name`, `taxa_id`) and is rebuilt on canonical keys instead of display name alone, which prevents common/scientific alias variants from splitting leaderboard windows and recent metrics.
- **Fixed:** Canonical taxonomy lookups can now resolve localized common names even when no language hint is available, which hardens maintenance repair and other backend-only reconciliation paths against historical localized labels.
- **Fixed:** Canonical identity repair now uses a safer maintenance policy: it backfills missing canonical taxonomy fields and rebuilds canonical rollups without rewriting already-populated localized `common_name` values just because they are non-ASCII.
- **Fixed:** Species-rollup rebuilds now use an atomic staging-table swap instead of deleting the live rollup table first. A failed maintenance repair can no longer leave `species_daily_rollup` empty, and the normal incremental rollup path retains its original idempotent `ON CONFLICT` upsert behavior.
- **Fixed:** Species detail endpoints no longer double-count canonical species aliases after the repository helpers were normalized. Species stats now query canonical species once per request, while the explicit multi-label aggregation path remains reserved for `Unknown Bird` handling.
- **Fixed:** Canonical identity repair no longer treats a localized stored `common_name` as damaged just because it is non-ASCII. Repairs remain additive for `common_name`, which preserves localized rows such as Cyrillic species names while still backfilling missing canonical taxonomy fields and serving localized read paths through `taxonomy_translations`.
- **Changed:** Manual video reclassification now prefers the persisted full-visit recording clip when one is already cached for the same Frigate event, instead of falling back to the shorter event clip or re-downloading unnecessary media.
- **Changed:** Video frame sampling is now clip-aware. Normal Frigate event clips bias their sampled frames toward the center while still covering the edges, and persisted full-visit clips use a broader whole-visit sampling pattern with lighter center emphasis.
- **Fixed:** The video player now treats already-persisted full-visit clips as the canonical `/clip.mp4` path instead of trying to reload them through the separate recording route, which fixes stale short-clip labeling and the stuck `Loading...` state when toggling to `Full visit` for previously fetched events. The mobile video-action row now wraps cleanly instead of overflowing its buttons.
- **Changed:** Delayed notifications now derive their effective video wait from the actual video-classification pipeline timing, including the clip polling backoff budget, so `delay_until_video` cannot silently time out before video analysis has a real chance to complete. The existing notification timeout now acts only as a larger manual override instead of a smaller cutoff.
- **Fixed:** Manual tag updates now preserve full-visit readiness for the same Frigate event. When a persisted full-visit clip already exists, renaming a detection refreshes that event-based clip state instead of re-offering a redundant `Fetch full clip` action.
- **Changed:** HQ Event Snapshots section in Settings > Data has been reworked for clarity. The toggle is now a dedicated card with a persistent amber **Beta** label, a description line always visible, and an animated sub-panel for the bird-crop and JPEG quality options that only appears when HQ snapshots are enabled. The basic snapshot and video clip cache toggles remain as a compact 2-column grid above it.
- **Changed:** Blue Tit is now the default colour theme for new installs. Existing installs keep their stored preference; this only affects first-run or cleared-storage scenarios. The backend `config.json` default has also been updated to match.
- **Fixed:** The default (teal) colour theme swatch in Appearance settings now renders as a solid teal block instead of a gradient. Only the Blue Tit swatch uses a gradient; each theme now has its own correctly styled swatch.
- **Changed:** Documentation updated for monolith-first deployment. All user-facing docs now lead with `yawamf-monalithic` examples, container command references updated from `yawamf-backend` to `yawamf-monalithic`, Swagger/OpenAPI access clarified (not proxied through monolith nginx), `canary` framing removed, and `:dev` tag in stable-use examples replaced with `:latest`.
- **Changed:** Legacy split deployment (`wamf-frontend` + `wamf-backend`) now carries an explicit end-of-updates notice: no bug fixes, new features, or compatibility guarantees will be provided for the split stack starting with v3.0. Documented in README and the split-to-monolith migration guide.

## [2.9.1] - 2026-03-27

- **Added:** When recording clips and the media cache are enabled, YA-WAMF now auto-generates a persisted full-visit clip for eligible completed detections after the Frigate `end` event instead of requiring manual fetch for each event.
- **Added:** A bounded background reconciler now revisits recent detections that are old enough to have a complete full-visit window and backfills any missing persisted full-visit clips when the original MQTT `end` event was missed or recordings were briefly unavailable.
- **Changed:** YA-WAMF's canonical `/api/frigate/{event_id}/clip.mp4` route now prefers the persisted `{event_id}_recording.mp4` full-visit file when one exists, so the longer clip transparently replaces the short Frigate event clip inside YA-WAMF without modifying Frigate itself.
- **Changed:** The full-visit ready indicator now uses a compact icon-only treatment beside the play button with hover text, and the video player collapses the old short-vs-full toggle once the persisted full-visit clip has replaced the canonical event clip.
- **Changed:** Locale coverage has been expanded again across active settings and jobs surfaces, and a new locale audit test now guards against untranslated English carryover in the highest-traffic non-English UI paths.

## [2.9.0] - 2026-03-26

- **Added:** YA-WAMF can now serve a first-class `Full visit` clip variant from Frigate continuous recordings. Owners can enable it in Settings → Connection → Frigate, choose how many seconds before/after the detection to include, and switch between the original event clip and the longer recording window in the VideoPlayer without leaving the modal.
- **Added:** The Frigate settings panel now includes a recording-clip capability check that inspects the saved Frigate config, reports whether continuous recordings appear usable for the selected cameras, and shows the detected retention window before allowing the feature to be turned on.
- **Added:** Full-visit clips now work through the same access paths as normal event clips, including share links and public-access playback, using the new `/api/frigate/{event_id}/recording-clip.mp4` proxy route and a distinct media-cache key of `{event_id}_recording.mp4`.
- **Added:** Detection Settings now uses a species-search picker for blocked species. New selections are stored as structured `blocked_species` entries with taxonomy identifiers, while unresolved legacy `blocked_labels` continue to render as removable `Legacy` chips for backward compatibility.
- **Added:** A small manual-tag search policy helper now centralizes when the picker should request taxonomy hydration for typed queries, making the modal behavior explicit and regression-testable.
- **Fixed:** The blocklist now matches against both legacy raw labels and structured blocked-species entries across live detection filtering, post-taxonomy save paths, auto video classification writes, and manual reclassification. Blocking a species via the picker now reliably catches common-name, scientific-name, and `taxa_id` matches instead of depending on a fragile exact raw-label string.
- **Fixed:** The manual tag / reclassify picker now hydrates missing taxonomy data for meaningful typed searches instead of only during the initial empty-query load. Species that have never previously been detected can now show a clean common-name primary label and scientific-name subtitle while searching.
- **Fixed:** Species search hydration now strips trailing classifier parentheticals before taxonomy lookup, so labels like `"Cassin's Finch (Adult Male)"` resolve through `"Cassin's Finch"` instead of failing iNaturalist/common-name hydration.
- **Fixed:** Full-visit fetching is now available from the detection details modal as well as the event card. When a recording span is available, owners can fetch the full clip directly from the modal, and detections that have already fetched it show a `Full visit` badge in the media header.
- **Fixed:** Fetched full-visit clips now persist correctly across modal reopen and page reload instead of falling back to the short default clip. The recording-clip probe now reports when a cached full visit already exists, the frontend remembers fetched full visits per event, and the `Fetch full clip` action has been moved out of the snapshot center overlay to sit below the detection timestamp.
- **Fixed:** Detection source badges and confidence panels now reflect the current visible classification source instead of blindly mirroring the historical `manual_tagged` feedback flag. Manual tags that were later superseded by a completed video result no longer leave stale `Manual` pills behind on cards, the hero, or the details modal.
- **Fixed:** Full-visit availability probes now handle streamed Frigate `404` responses safely and use the current camera-recording route shape that Frigate actually exposes. This prevents the fetch button from being hidden behind a probe-side `500` and restores full-visit availability detection for live installs using Frigate's `/api/{camera}/start/{start_ts}/end/{end_ts}/clip.mp4` endpoint.
- **Fixed:** Authentication setup and settings now enforce the same password policy client-side as the backend and surface readable validation failures instead of `[object Object]` or a generic `Failed to save settings` banner. FastAPI/Pydantic validation payloads are normalized into user-facing messages, so username/password setup errors now explain the real problem.
- **Changed:** Locale coverage has been expanded again across the highest-traffic owner flows. Full-visit video controls, detection AI conversation copy, Frigate connection state, shared error-boundary text, and the entire `Settings → Data` section now have localized strings in all supported UI languages instead of falling back to English.
- **Changed:** `ROADMAP.md` and `ISSUES.md` were refreshed to match the current GitHub tracker state: issue `#16` and issue `#21` are closed, the issue-first section no longer points at stale open work, and roadmap item 7 is marked complete on `dev`.
- **Changed:** Roadmap item 1, `Blocked Species — Species Picker + Reliable Matching`, is now completed on `dev`.
- **Changed:** Roadmap item 0, `Full-Visit Recording Clip ("Bird Lifecycle View")`, is now completed on `dev`.

## [2.8.7] - 2026-03-26

- **Fixed:** Blocked labels did not suppress detections where the model outputs a parenthetical plumage or age suffix — for example, `medium_birds` produces `"Cassin's Finch (Adult Male)"` and `"Cassin's Finch (Female/immature)"`, neither of which matched a blocklist entry of `"Cassin's Finch"`. The blocked-label check in the real-time detection pipeline, the post-taxonomy enrichment check, and the manual-tag guard now all strip trailing parentheticals before comparing against the blocklist. The auto video classifier path, which previously had no blocked-label check at all, now also applies the same logic — and always writes the video classification result to the database before returning so that the stale-video watchdog cannot cause an infinite re-queue loop for blocked species (Issue #31).
- **Fixed:** Classifier health remained `degraded` after downloading the active model via the Model Manager. Downloading a model never triggered a classifier reload; only clicking Activate did. The model manager now automatically calls `reload_bird_model()` after a successful download if the downloaded model matches the currently active selection, recovering health without any manual action or container restart. Reload failures are caught and logged as warnings so a transient error cannot affect the download status (Issue #30).
- **Fixed:** Bundled TFLite fallback path in `_resolve_active_bird_model_spec` passed the configured model ID (e.g. `"medium_birds"`) to `_get_model_paths` instead of `"model.tflite"`, causing the fallback to look for a directory rather than the bundled model file and fail. The fallback now correctly searches for `model.tflite`.
- **Fixed:** ONNX models expecting `uint8` input (e.g. the bird-crop detector) received `float32` tensors, causing `INVALID_ARGUMENT` errors at inference time. The ONNX classifier now reads the model's declared input dtype from session metadata after load and returns raw `uint8 NHWC` tensors for quantized models, keeping the existing normalized `float32 NCHW` path for all others.
- **Fixed:** `small_birds_eu` (MobileNet V4 Large) is now correctly listed as GPU not supported. The model passes isolated OpenCL probes but consistently corrupts the GPU context with `CL_EXEC_STATUS_ERROR_FOR_EVENTS_IN_WAIT_LIST` when run after other GPU models in the same inference session — matching the same non-deterministic failure seen on `small_birds_na`. Intel GPU is no longer offered as a provider for this variant.

## [2.8.6] - 2026-03-24

- **Added:** Scheduled cleanup actions are now individually configurable. Three new toggles in Settings → Data allow "Remove Detections Without Clips", "Remove Detections Without Snapshots", and "Analyze Unknown Species" to run automatically as part of the existing 24-hour cleanup cycle. All default to off (opt-in). Manual action buttons are unchanged.
- **Added:** Pushover notifications now support device targeting. A new "Device(s)" field in notification settings accepts one or more comma-separated Pushover device names. Leave blank to send to all active devices (existing behaviour).
- **Added:** Notification language is now configurable in Settings → Notifications. A new "Notification Language" dropdown controls the language used for message text sent to Discord, Telegram, Pushover, and Email — independent of the UI language.
- **Added:** Gmail and Outlook OAuth app credentials (Client ID and Client Secret) are now configurable directly in Settings → Notifications → Email. Previously these could only be set via environment variables; they can now be entered and saved through the UI, unblocking the OAuth "Connect Gmail" / "Connect Outlook" flow for users without direct container access.
- **Added:** Reduced Motion and Zen Mode accessibility toggles are now wired in Settings → Accessibility. Both settings persist to the backend config and apply their respective CSS classes (`reduced-motion`, `zen-mode`) on load.
- **Fixed:** eBird CSV export now resolves English common names for species whose taxonomy cache only contains a localised name (e.g. Russian-locale users whose `taxonomy_cache` was populated with non-ASCII common names). A pre-enrichment pass runs before formatting rows: for each distinct scientific name where no English name was found via the existing SQL COALESCE chain, the exporter calls `get_localized_common_name(taxa_id, 'en')` which checks `taxonomy_translations` first (a single SQLite read per species when warm) and falls back to iNaturalist with `locale=en` only for species never previously exported or viewed in English. Concurrent lookups are capped at 5 to avoid thundering the iNat API on a first export.
- **Fixed:** MQTT stall detection now works for all deployments, including those without BirdNET-Go. Previously, the Frigate topic stall check required active BirdNET traffic as a liveness witness, so visual-only users had no self-healing mechanism if Frigate silently stopped publishing events. A new independent time-based watchdog task now runs alongside the MQTT message loop and periodically checks whether the Frigate topic has been silent for longer than `MQTT_FRIGATE_TOPIC_STALE_SECONDS` (default 5 minutes). When a stall is detected the watchdog disconnects the MQTT session immediately without exponential backoff, allowing fast recovery. The BirdNET-assisted check is preserved as a higher-confidence path that still triggers during the message loop for BirdNET users. Additionally, `_wait_for_handler_slot` now enforces a maximum total wait of `MQTT_MAX_HANDLER_WAIT_SECONDS` (default 120 s) so a flood of permanently-hung tasks can no longer block the MQTT message loop indefinitely. Both new limits are configurable via environment variables (Issue #22).
- **Fixed:** Video analysis failures caused by a Frigate timing race condition. When a Frigate `end` MQTT event fires before the event is committed to the Frigate API database, the auto video classifier's precheck (`GET /api/events/{id}`) received a transient 404 and immediately marked the detection as `video_analysis_failed`, counting toward the circuit breaker. After five such failures the circuit breaker opened and blocked all further video analysis. The precheck now retries up to 3 times with 2-second delays when a 404 is returned, resolving without error in the next poll once Frigate commits the event. All other error types (timeouts, 5xx, connection errors) still fail fast. Similarly, the MQTT-path snapshot fetch now retries once after 2 seconds before dropping the event as `classify_snapshot_unavailable`.
- **Fixed:** Safari/WebKit autofill crash on the login form. The `autofillFieldData.autoCompleteType.includes` null-reference error, which blocked login entirely when autofill was active, is resolved by adding explicit `autocomplete="username"` and `autocomplete="current-password"` attributes so WebKit can identify field types without hitting its internal null path.

## [2.8.5] - 2026-03-22

- **Added:** Three new ONNX models exported from the [Birder](https://github.com/birder-project/birder) pretrained model library and published to the GitHub models release, now downloadable and activatable via the Model Manager:
  - **FocalNet-B EU Medium** (`eu_medium_focalnet_b`) — 707 European bird species, 384px input, 338 MB. Strong birds-only accuracy for European feeders.
  - **HieraDeT DINOv2 Small Wildlife** (`hieradet_dino_small_inat21`) — 10,000-species iNat21 wildlife model, 256px, 159 MB. Lighter alternative to RoPE ViT or ConvNeXt for CPU-constrained setups.
  - **FlexiViT Global Birds** (`flexivit_il_all`) — 550 worldwide bird species, 240px, 85 MB. Fast and compact; good for regions without a dedicated regional model.
- **Added:** `scripts/export_and_config_birder_model.py` — utility script to download any Birder pretrained model, extract its preprocessing stats (`rgb_stats`, input resolution) from the checkpoint, export to ONNX, and write a `model_config.json` sidecar alongside `labels.txt`.
- **Added:** `scripts/eval_model_accuracy.py` — accuracy evaluation harness for ONNX bird classifiers. Supports CUB-200-2011 and labelled-directory datasets, threshold sweeping, per-class breakdown, inference timing, and JSON/CSV output.

- **Changed:** Default classification model changed from `MobileNet V2 (Fast)` (2019-era 960-class Google Coral TFLite) to `RoPE ViT-B14` for new installs. Users who have not changed their model setting were silently using a severely underpowered baseline; any install that already has a model selected is unaffected.
- **Fixed:** North America birds-only models (EfficientNet-B0 NA small, Binocular/DINOv2 NA medium) were configured with `direct_resize` preprocessing, which squashes Frigate's landscape-orientation snapshots into a square without cropping, significantly distorting bird shapes. Both are now set to `center_crop` with `crop_pct: 0.875`, matching the standard preprocessing used during training. When the bird-crop detector is active the effect is minimal (crops are already roughly square); on uncropped full-frame inference this is a meaningful accuracy improvement.
- **Fixed:** MobileNet V2 letterbox padding colour changed from grey (128) to black (0) to match the original Google Coral training preprocessing.
- **Added:** Each model in the registry now exposes a `recommended_threshold` field (0.45 for 10,000-class wildlife-wide models, 0.65 for birds-only families, 0.70 for the legacy MobileNet V2). Wildlife-wide models like ConvNeXt Large and EVA-02 naturally produce lower per-class scores due to competing against ~8,500 non-bird classes; the default 0.70 threshold was causing excessive "Unknown Bird" outcomes for these models. The recommended threshold is shown as an inline hint in the Model Manager detail panel so users know when to adjust it.

- **Fixed:** Frigate "clip not retained" stub responses (~78 bytes) are no longer cached as valid clip files. Every media-cache boundary now enforces a `512`-byte minimum (`_MIN_VALID_CLIP_BYTES`); sub-threshold bodies are rejected at write time, and any stub files already on disk are evicted at read time. This eliminates `icvExtractPattern` OpenCV crashes that surfaced as HTTP 500 errors when requesting video thumbnails for expired recordings.
- **Fixed:** The video thumbnail proxy endpoint (`/api/proxy/clip/…/preview`) now returns a clean HTTP 404 when Frigate returns a stub clip body instead of crashing inside the preview generator. The stub check mirrors the media-cache threshold so the two paths stay consistent.
- **Fixed:** Video classification could unconditionally override an "Unknown Bird" detection with any video result regardless of confidence, causing low-signal scores (e.g. 0.05) to replace a pending unknown label. A `_UNKNOWN_UPGRADE_MIN_SCORE = 0.10` floor is now enforced for the unknown-upgrade branch; the video classification columns are still written for UI display, only the primary label promotion requires the minimum score.
- **Fixed:** Image classification admission timeouts logged a `WARNING` for every queued request that timed out during bulk backfill, flooding logs when many workers raced the single background admission slot simultaneously. The first timeout per service instance is still logged at `WARNING`; all subsequent ones are demoted to `DEBUG`.
- **Fixed:** Workers waiting for a clip-not-retained snapshot classification slot could all fire at exactly the same instant during backfill, causing thundering-herd admission pressure. A random jitter (`0–500 ms`) is now inserted before the first snapshot admission attempt to spread the load.
- **Fixed:** Switching from the dev image back to the live image no longer breaks startup when the database contains Alembic revision identifiers unknown to the live migration tree. `init_db` now creates a timestamped pre-migration backup before every migration run, detects the "DB ahead of codebase" case when `alembic upgrade head` fails with an unknown-revision error, logs a clear recovery warning (including the backup path), and allows the backend to start safely. `_verify_schema` applies the same additive-schema tolerance so the ahead-case is handled consistently whether it is detected at migration time or schema-verification time.

- **Fixed:** `_resolve_color_space` in the classifier pipeline had inverted conditional logic that always returned `"RGB"` regardless of the value in the model spec, making it impossible to use any other color space (e.g. `"L"` for grayscale models). The function now correctly returns the spec value when it is a valid PIL classification mode and falls back to `"RGB"` otherwise. All current models use `"RGB"` so there is no runtime behavior change, but future models requesting a different color space will now be handled correctly.
- **Fixed:** TFLite float32 model normalisation was hardcoded to the MobileNet-style `(x - 127.5) / 127.5` formula regardless of the model spec. The classifier now reads `mean` and `std` from the preprocessing block and applies ImageNet-style per-channel normalisation when those values are present, falling back to the corrected MobileNet constant (`127.5 / 127.5`, previously the slightly-off `127.0 / 128.0`) for legacy float32 TFLite models without explicit stats. The only current TFLite model (`mobilenet_v2_birds`) is `uint8`-quantised and is not affected.
- **Fixed:** Taxonomy background sync was unconditionally forwarding `force_refresh=False` to `get_names` even when a forced refresh was not required. `AsyncMock` captured the keyword argument and caused two CI test assertions to fail. The kwarg is now only passed when `must_refresh` is `True`.

- **Added:** Reclassification overlay UI now dynamically displays the active inference provider icon and real-time backend RAM usage.
- **Changed:** Regional birds-only model variants now use generic functional names ("Small Birds", "Medium Birds") instead of strict geographic labels in the model manager.
- **Changed:** Removed the generic "Tiered model lineup" explanatory block from Detection Settings to reclaim vertical space.
- **Fixed:** Removed the absolute close button from the Reclassification overlay to prevent conflict with the primary modal close controls.
- **Fixed:** eBird CSV export date column now uses the eBird-standard `MM/DD/YYYY` format. Common names that were stored as scientific names (e.g. "Parus major" in the Common Name column after a manual tag by scientific name) are now correctly resolved to English common names; the taxonomy cache lookup additionally filters out entries where `common_name` equals `scientific_name` at the database level (Issue #23).
- **Fixed:** Species filters and the manual-tag dropdown in the Explorer no longer show duplicate entries for the same species under different name formats (e.g. "Great tit", "Great tit (Parus major)", "Parus major (Great tit)"). The species query now groups by canonical identity (`taxa_id` → `scientific_name` → display name) using the taxonomy cache to enrich missing IDs, and the Python deduplication layer also falls back through `scientific_name` before using the raw display value (Issue #26).
- **Fixed:** Weather unit system (`metric`, `imperial`, `british`) now applies correctly across all detection cards, the detection modal, the latest-detection hero, and the species chart for all users. Previously, when the owner settings were not yet loaded or the user was a non-owner, `"british"` was silently downgraded to `"metric"` because the legacy temperature-unit fallback maps `british → celsius → metric`; the fix inserts `authStore.locationWeatherUnitSystem` (correctly resolved from `/api/auth/status` for all users) as the primary fallback before the legacy field (Issue #24).

- **Fixed:** Explorer now keeps the desktop `Time`, `Species`, and `Camera` filters in a compact three-column layout instead of stretching each control full width, and the page-level bulk-tagging toggle is labeled `Multi Select` to better communicate its purpose.
- **Fixed:** Clicking the Dashboard navigation item while already on `/` now forces the dashboard view to remount and refresh, preventing stale summary content from lingering across repeated nav clicks.
- **Fixed:** Batch/manual video analysis snapshot fallback now uses the low-priority background image-classification path instead of the generic image path, retries temporary background-capacity pressure, and records overload as `background_image_overloaded` instead of incorrectly collapsing it into `snapshot_no_results`.
- **Fixed:** Snapshot-fallback video analysis now only records success when snapshot classification actually succeeds. Failed snapshot fallback no longer clears the video-classifier failure state by calling the success path unconditionally.
- **Fixed:** The classification admission coordinator now handles queue-timeout races more defensively and cancels rejected queued result futures instead of leaving unconsumed timeout exceptions behind, eliminating the noisy `Future exception was never retrieved` warnings seen during overloaded batch fallback runs.
- **Added:** The roadmap now puts a labeled feeder model evaluation harness at the top of the maintenance queue so crop defaults and model choices can be decided from real ground-truth feeder data instead of plausibility checks.
- **Added:** Detection Settings now lets owners override crop behavior and crop-source preference per model family and per regional variant, with shipped model-config defaults preserved underneath and high-quality snapshot preference available where crop generation is enabled.
- **Added:** YA-WAMF now manages the bird crop detector as a first-class downloadable artifact instead of assuming a manually placed local file. The detector has its own install status in the model manager, reuses the normal global download progress system, and crop controls stay blocked in the UI until the detector is installed.
- **Fixed:** Installed `model_config.json` crop settings now merge with registry defaults instead of replacing them wholesale, so newly added defaults like `source_preference=high_quality` survive older sidecars that only specify `enabled` or input-context fields.
- **Changed:** Downloaded model payloads are being standardized around a per-artifact `model_config.json` sidecar so preprocessing and provider metadata can travel with the installed model instead of relying on partially duplicated registry defaults.
- **Added:** Bird-crop generation is now model-config-driven. Classification entrypoints pass `is_cropped` source context end-to-end, the classifier can run a shared fail-soft crop stage before preprocessing, and the current North America birds-only manifests explicitly opt into that stage while Frigate `crop=True` paths skip double-cropping.
- **Added:** The bird-crop stage now autodiscovers a local ONNX detector from the standard models directory (for example `/data/models/bird_crop/model.onnx`) and still honors `BIRD_CROP_MODEL_PATH` as an override. If the detector is missing, unloadable, or returns unusable detections, classification falls back to the original image without breaking crop-enabled models.
- **Fixed:** Snapshot and video classification entrypoints now preserve `event_id` in classification input context through live MQTT handling, backfill, manual reclassification, and auto video fallback paths, so crop-source resolution can consistently locate higher-quality event snapshots when cropping is enabled on uncropped flows.
- **Fixed:** Video classification now preserves classification input context all the way through direct and subprocess worker paths, so batch analysis no longer drops `event_id` before crop-source resolution and crop-enabled models can actually use high-quality event snapshots during video/frame classification.
- **Fixed:** Event-driven video reclassification now forwards Frigate’s normalized `data.box` and `data.region` into classification input context, allowing crop-enabled models to use the original Frigate detection box as a reliable crop hint before falling back to the local crop detector.
- **Fixed:** `high_quality` crop-source preference now only upgrades the source used for crop generation. If no crop is found, YA-WAMF falls back to the original image/frame instead of silently classifying the full high-quality still image as a replacement input.
- **Changed:** The local bird-crop detector parser is intentionally strict: by default it only accepts simple detection tensors, rejects unsupported multi-class row layouts instead of guessing, and allows `cxcywh` coordinates only when `BIRD_CROP_BOX_FORMAT=cxcywh` is set.
- **Added:** The local bird-crop runtime now understands SSD-style ONNX detector signatures with `NHWC uint8` input and named `detection_boxes` / `detection_classes` / `detection_scores` outputs, which makes ONNX Model Zoo `ssd_mobilenet_v1_12-int8` a viable local crop-detector candidate.
- **Fixed:** Classifier preprocessing is now manifest-driven for ONNX/OpenVINO models, with explicit support for `letterbox`, `center_crop`, and `direct_resize` so models like Birder, timm iNat21, and Binocular no longer all inherit the same generic square-letterbox path.
- **Fixed:** Registry preprocessing metadata has been corrected for the currently known mismatch cases, including ConvNeXt Large iNat21, RoPE-ViT iNat21, Europe small/medium birds models, and EVA-02 Large.
- **Added:** Birds-only ONNX export tooling now writes `model_config.json` next to `model.onnx` and `labels.txt`, capturing source model preprocessing defaults for release-backed artifacts.
- **Changed:** Small and medium ONNX model slots are being reworked toward birds-only replacement artifacts published via GitHub Releases, with validation tracked in [`docs/plans/2026-03-19-birds-only-model-validation-matrix.md`](docs/plans/2026-03-19-birds-only-model-validation-matrix.md).
- **Changed:** The experimental wildlife-wide small and medium ONNX placeholders (`hieradet_small_inat21` and `rope_vit_b14_inat21`) now live in the advanced overflow instead of the default recommended lineup.
- **Added:** Detection Settings now includes a `Bird model region` override (`Auto`, `Europe`, `North America`) wired end-to-end through the UI settings payload so regional birds-only families can be selected manually while location-based auto-selection remains the default.
- **Added:** New backend exporter [`backend/scripts/export_binocular_model.py`](backend/scripts/export_binocular_model.py) supports converting the North America `jiujiuche/binocular` NABirds checkpoint into ONNX plus labels for release-backed artifact testing.
- **Added:** Candidate birds-only release assets have been uploaded for Europe small (`MobileNetV4`), Europe medium (`ConvNeXt V2 Tiny 256px`), North America small (`n2b8/birdwatcher` EfficientNet-B0 NABirds), and North America medium (`Binocular` / `DINOv2 ViT-B/14`) under the `models` release for side-by-side validation before any registry swap.
- **Changed:** The `models` GitHub release notes now document the regional `small_birds` / `medium_birds` candidate assets and their label behavior so release-backed testing matches the current birds-only replacement plan.
- **Added:** Classifier runtimes now support optional grouped-label collapse strategies, allowing NABirds-style North America checkpoints with `555` visual categories to be surfaced as deduplicated species results by collapsing trailing parenthetical variants into `404` species labels.
- **Changed:** Regional birds-only model families are now resolved end-to-end through the model manager. `small_birds` and `medium_birds` can install as multi-variant family directories, expose the correct active regional artifact based on `Auto | Europe | North America`, and pass variant-specific runtime metadata like `input_size`, `weights_url`, and `label_grouping` through to the classifier service.
- **Changed:** Container-backed validation in the running `yawamf-backend` image now confirms the Europe small and medium birds-only candidates produce finite outputs on ONNX Runtime CPU, OpenVINO CPU, and OpenVINO GPU, while the current North America small and medium NABirds candidates still fail the OpenVINO GPU correctness gate by returning non-finite outputs after successful GPU compilation.
- **Fixed:** North America regional birds-only candidates no longer advertise or auto-select `intel_gpu`. The registry now marks those artifacts as `cpu`/`intel_cpu` only, and runtime selection honors that constraint so `auto` stays on OpenVINO CPU instead of loading known-bad GPU paths.
- **Added:** Detection Settings now presents a tiered model lineup with downloadable small, medium, large, and advanced wildlife models, plus guidance that keeps advanced options collapsed by default for most installs.
- **Added:** Model downloads now appear in the global progress system so owners can track long-running ONNX artifact downloads from anywhere in the UI.
- **Changed:** The new model picker, download progress messaging, and adjacent Detection Settings guidance are now localized across all supported UI languages instead of falling back to English outside the default locale.
- **Fixed:** Birder wildlife model labels are now normalized to canonical scientific names instead of leaking raw taxonomy-path strings like `04853_Animalia_...` into detections, video analysis, and release label assets.
- **Fixed:** Taxonomy repair and manual species updates now backfill canonical scientific/common names more robustly by preferring stored taxonomy identifiers and scientific names over localized display labels.

- **Fixed:** Selecting a new classification model (e.g., EVA-02 Large) now immediately restarts the subprocess worker pool. Previously, workers would continue using the old model until they crashed or were manually restarted, causing a mismatch between the UI and actual inference results.
- **Fixed:** Removed legacy "safety" remapping that automatically downgraded EVA-02 Large to ConvNeXt Large when not explicitly flagged. The system now strictly respects the user's active model selection.
- **Fixed:** Improved system stability when using large models (EVA-02) by increasing default classification timeouts to 60s (from 30s) and worker ready timeouts to 60s (from 20s). This prevents "classify_snapshot_timeout" errors during the initial heavy model load phase and reduces unnecessary OOM-related worker restarts.
- **Fixed:** Added a global initialization lock to the classifier supervisor. This ensures that only one worker across all pools (Live, Video, Background) can load its model at a time, eliminating massive RAM and GPU spikes that previously led to system-wide OOM crashes and GPU resource exhaustion errors when starting up with "Elite" models.
- **Fixed:** Prevented API timeouts (504 Gateway Timeout) when switching to heavy models by moving the worker pool restart process into FastAPI background tasks, ensuring the UI remains responsive even if workers take minutes to load the new model into GPU memory.
- **Fixed:** Resolved a race condition where the supervisor watchdog loop could attempt to replace a crashed worker simultaneously with an intentional pool restart, which previously resulted in "zombie" leaked worker processes running in the background.
- **Fixed:** Increased the `asyncio` subprocess stream reader limit to 512KB. This hardens worker communication against oversized stdout protocol messages and large stderr bursts, reducing `LimitOverrunError` risk when workers emit large result payloads or runtime error output.
- **Changed:** The Video Classifier now stops starting new batch analysis jobs whenever live detections are running or queued, while allowing any already-running video analysis to drain normally. This prioritization reduces GPU and RAM contention for immediate detections when using heavy "Elite" models under sustained load.
- **Changed:** `In-Process` is now the default image execution mode for fresh installs and unset configurations. This substantially reduces RAM usage with larger models by sharing model weights in one backend process, while `Subprocess` remains available for users who prefer stronger isolation.
- **Changed:** Optimized memory usage in the main process by preventing it from loading the bird classification model into RAM when configured for `subprocess` execution mode. Model loading is now deferred entirely to the dedicated worker processes.
- **Fixed:** eBird CSV export now robustly falls back to scientific names in the "Common Name" column if no English common name is available in the taxonomy cache. This ensures better compatibility with eBird's strict import validation.
- **Fixed:** Corrected a bug in the taxonomy service where localized species names (e.g., Russian) were incorrectly overwriting canonical English names in the main cache, which previously broke English-only exports like eBird. Localized names are now correctly stored only in the translation table.
- **Added:** New **Execution Mode** toggle in Settings -> Detection. This allows users to switch between `Subprocess` (isolated and stable) and `In-Process` (shared RAM) classification. Switching to In-Process can reduce backend RAM usage by up to 60% (from ~11GB to ~4GB) when using "Elite" accuracy models by sharing a single model instance across all inference tasks.
- **Fixed:** Video classification progress now accurately reaches 100% in the UI overlay even for short videos or when some frames are skipped due to inference errors.
 The frontend now correctly trusts the backend's frame total instead of sticking to the configured maximum, and progress callback signatures were hardened to prevent internal reporting mismatches.
- **Fixed:** Concurrent manual video reclassifications now correctly track their progress independently in the UI. Previously, triggering multiple manual reclassifications simultaneously caused their progress bars to violently overwrite each other in the notification center.
- **Fixed:** The global progress banner during Batch Analysis will no longer jump backward or display misleading totals. The UI previously confused per-worker video frame ticks with overall queue item counts, causing the progress denominator to fluctuate dynamically as workers picked up new events. Batch progress now correctly stabilizes on "Items" using the authoritative backend queue status.
- **Fixed:** Resolved a critical pre-assignment deadlock in the subprocess classifier supervisor that could permanently stall live Frigate MQTT ingestion (Issue #22). If a worker process crashed during startup (e.g. GPU initialization failure) and the pool was previously active, the supervisor would block incoming classification requests indefinitely waiting for an idle worker, preventing the admission coordinator from shedding load and wedging the pipeline at 0% capacity.
- **Fixed:** Subprocess classification requests now actively track unassigned futures and fail immediately if 0 active workers are available after a recovery attempt. This enables rapid failure propagation, correctly triggering the supervisor's circuit breaker and unblocking upstream admission queues to recover live event flow.
- **Changed:** eBird export now follows the reopened issue-23 follow-up contract: protocol is `Stationary`, duration is populated per exported date window, submission comments include available runtime metadata and confidence, export uses explicit location `state` / `country` settings when provided, and the UI now supports inclusive `From` / `To` export dates instead of a single-date picker.
- **Changed:** The eBird export range UI now has an explicit `Export everything` toggle that clears and disables the `From` / `To` pickers when enabled, making full-export state obvious instead of relying on blank date fields.
- **Changed:** The Notifications `Errors` tab now surfaces backend-recorded failures only in its live incident list and grouped diagnostics. Frontend/client polling issues remain available in captured diagnostic bundles, but no longer clutter the live error workspace.
- **Changed:** eBird export is now stricter and importer-safer: `Unknown Bird` rows are always excluded, localized/non-English fallback names are suppressed unless the exporter can resolve an English-safe common name, and the route remains a single 19-column Record Format path.
- **Added:** Location settings now include optional `state` / `country` values so eBird export can fill those columns without guessing from coordinates.
- **Changed:** Notifications jobs surfaces are now much more compact. The global progress banner and Jobs view default to short, direct status text and only show extra detail when a job is blocked, stale, or otherwise needs explanation.
- **Fixed:** `/api/ebird/notable` no longer returns `500 Internal Server Error` when optional taxonomy thumbnail enrichment fails. The route now imports its enrichment dependencies correctly and treats thumbnail lookup as best-effort so notable observations still load.
- **Changed:** Notifications Jobs and the global progress banner now explain what background work is actually doing. Active rows show explicit activity, determinate vs indeterminate progress, freshness, and blocker text instead of unlabeled bars.
- **Added:** Reclassification queue telemetry now surfaces truthful capacity details in the UI, including worker-slot usage, queue-slot availability, and MQTT-pressure throttling context where available.
- **Added:** Deep Video Analysis now persists the model id used for completed video-classification results, exposes a backend-derived friendly model name in event APIs, and shows both provider (`CPU` / `GPU`) and model chips in the Detection Details video-analysis card.
- **Fixed:** Intel iGPU OpenVINO stability now uses `openvino==2024.6.0` as the last verified working runtime line for the live ConvNeXt bird model on this host. Earlier investigation showed `2026.x` broke GPU device discovery and `2025.4.1` still produced non-finite GPU outputs for the live ConvNeXt path despite `f32`, cache, and stream hardening.
- **Changed:** The repo now treats OpenVINO runtime drift as a first-class regression risk. The durable incident backstory, misleading intermediate symptoms, and final runtime findings are documented in [docs/plans/2026-03-13-openvino-gpu-regression-retrospective.md](docs/plans/2026-03-13-openvino-gpu-regression-retrospective.md) so future debugging does not repeat the same archaeology.
- **Fixed:** Backfill/unknown-analysis GPU regressions are now understood: the earlier `already_exists` skip symptom on the restored branch was actually a non-finite-score path hidden by SQLite `INSERT OR IGNORE`; the investigation now documents why that happened and why it was not a true duplicate-event condition.
- **Fixed:** Subprocess-mode live and background bird image classification now runs behind the same `ClassificationAdmissionCoordinator` used by in-process execution. This restores bounded admission, fast overload shedding, and lease-expiry recovery for the default `subprocess` runtime instead of letting requests wait indefinitely behind busy or wedged worker slots.
- **Fixed:** When a coordinated subprocess image-classification lease expires, YA-WAMF now aborts the matching supervised worker assignment using coordinator-owned `work_id` and `lease_token`, forcing prompt worker replacement. This prevents stale subprocess work from holding the only live slot after the coordinator has already recovered logical capacity.
- **Added:** Regression coverage now asserts subprocess-mode fast live overload behavior, truthful live in-flight status reporting, stale-capacity reclaim, and supervisor-side abort semantics for matching vs stale lease tokens.
- **Fixed:** GPU inference stability on Intel hardware is now significantly improved by forcing `f32` (FP32) precision. This prevents OpenVINO from defaulting to FP16, which caused mathematical overflows (`NaN`/`inf` logits) on un-quantized bird models, resulting in "produced no finite probabilities" errors and triggering unnecessary CPU fallbacks.
- **Fixed:** GPU concurrency is now limited to a single stream per worker via `NUM_STREAMS: 1` (corrected from `GPU_THROUGHPUT_STREAMS`). This prevents Intel OpenCL driver race conditions and resource exhaustion during concurrent batch reclassification tasks.
- **Fixed:** Subprocess classifier workers now forward their `stderr` logs to the main backend log. This ensures that GPU initialization errors, driver warnings, and OpenVINO startup failures are now visible in standard `docker logs` for better troubleshooting.
- **Fixed:** OpenVINO GPU shader compilation is now cached in `/tmp/openvino_cache` via the `CACHE_DIR` property. This prevents worker processes from timing out during heavy initial model loads and avoids the `worker startup timed out` errors previously seen during large batch jobs.
- **Fixed:** The Svelte global `ErrorBoundary` now filters out harmless, non-fatal exceptions (including `Cloudflare connection failed`, `Failed to fetch`, and `ResizeObserver loop limit exceeded`), preventing browser extensions or transient network drops from hijacking the UI with full-screen crash cards.
- **Fixed:** The `GlobalProgress` bar and `Jobs` view are now consistent during batch reclassifications. The main "Batch Analysis" job card no longer disappears when individual video classification sub-jobs start, and the global percentage no longer jumps erratically by excluding individual frame progress from the overall event-queue sum.
- **Fixed:** OpenVINO runtime exceptions (like `CL_OUT_OF_RESOURCES`) are now properly raised as `InvalidInferenceOutputError` instead of being silently swallowed as empty results. This allows the supervisor to accurately detect crashed workers and reboot them, preventing permanent hangs in the batch processing queue.
- **Added:** Detection backfill jobs now broadcast their started status to the UI immediately. Users now receive instant feedback (e.g. "Querying Frigate API...") during the expensive initial data-sync phase before the first event is processed.
- **Added:** The Detection Details video-analysis card now displays explicit `GPU` or `CPU` badges. This provides owners with real-time verification of the hardware acceleration path used for each verified detection.
- **Changed:** Historical note: `openvino==2025.4.1` was an intermediate compatibility pin that restored GPU device enumeration versus `2026.x`, but it was later found to remain numerically unstable for the live ConvNeXt Intel iGPU path on this host.

- **Fixed:** Video classification now rejects degenerate near-uniform confidence outputs (for example top score near `1 / class_count`) as `video_no_results` instead of reporting a misleading `completed` result with ~`0%` confidence, and uses deterministic full-clip stratified frame sampling with best-frame aggregation to improve transient-bird recovery.
- **Added:** Detection video results now persist per-event inference runtime evidence (`video_classification_provider`, `video_classification_backend`) through DB/API/UI so GPU vs CPU execution is attributable on each classified event instead of inferred from process-global status.
- **Fixed:** Frontend `svelte-check` now passes for the strict non-finite debug toggle by adding `strict_non_finite_output` to the UI `Settings` API type, aligning typed settings reads/writes with the backend-exposed field.
- **Added:** Experimental strict-non-finite classifier toggle is now configurable end-to-end: backend setting `classification.strict_non_finite_output` (env override `CLASSIFICATION__STRICT_NON_FINITE_OUTPUT`, with legacy `CLASSIFIER_STRICT_NON_FINITE_OUTPUT` fallback) is exposed in `Settings > Debug`, persisted via `/api/settings`, and surfaced in `/api/classifier/status` as `strict_non_finite_output` so active policy is explicit during controlled GPU/CPU behavior tests.
- **Fixed:** Detection Details video-analysis inference markers now use inline SVG GPU/CPU icons instead of font-dependent glyph characters, so provider markers render consistently across browsers/platform fonts.
- **Fixed:** Subprocess classifier supervision now supports a dedicated background worker hard deadline (`classification.background_worker_hard_deadline_seconds`, env `CLASSIFICATION__BACKGROUND_WORKER_HARD_DEADLINE_SECONDS`, default `120s`) instead of forcing background/backfill jobs to share the shorter live deadline; this prevents long-running historical classification work from repeatedly tripping `hard_deadline` restarts and opening the background worker circuit while preserving strict live-request deadlines.
- **Added:** Detection Details video-analysis card now shows a live inference-provider badge (`GPU` / `CPU`) during active analysis by polling classifier status, so owners can immediately see whether current processing is running on accelerated or fallback compute.
- **Added:** Auto video-classifier diagnostics now include classifier runtime context (`inference_backend`, `active_provider`, `selected_provider`, and latest runtime-recovery snapshot when available), so exported incident evidence shows which inference path was active when failures occurred.
- **Changed:** GPU runtime recovery policy is now more robust: on invalid OpenVINO GPU output, YA-WAMF now retries once on a freshly reloaded GPU model before demoting to CPU fallback, and workers that fell back to OpenVINO CPU now auto-attempt GPU restoration after a cooldown (when GPU is configured/available) instead of staying on CPU indefinitely.
- **Added:** Classifier status telemetry now includes GPU recovery counters (`runtime_gpu_retries`, restore attempts/success/fail, and restore cooldown marker) so owner diagnostics can verify whether the system is actually recovering back to GPU over time.
- **Changed:** Backend dependency pinning now treats the OpenVINO version as host-sensitive and regression-prone; the newer investigation found `2024.6.0` to be the last verified working Intel iGPU runtime line for the live ConvNeXt model on this host, replacing the earlier assumption that `2025.4.1` was the stable baseline.
- **Added:** New backend regression test (`backend/tests/test_dependency_pins.py`) asserts the OpenVINO pin remains fixed, preventing accidental drift back to an unbounded OpenVINO version range.
- **Fixed:** Subprocess video-classification progress callbacks now accept both keyword and positional callback signatures (`current_frame`/`total_frames` and legacy positional args), restoring reliable `reclassification_progress` SSE emission for frame-strip UI updates during reclassify/auto-video runs.
- **Added:** Location weather units now support a third `british` mode (`°C`, `mph`, `mm`) across backend settings/auth payloads and frontend weather rendering/helpers, so UK-style mixed units can be selected globally without temperature/speed/precipitation mismatches.
- **Fixed:** OpenVINO GPU runtime failures (for example `CL_OUT_OF_RESOURCES`) are no longer silently treated as empty classifier output. OpenVINO classify/classify_raw paths now surface these as invalid-runtime errors so classifier runtime recovery can immediately fail over to a safer backend/provider (typically Intel CPU) instead of cascading into repeated `video_no_results` failures and circuit-breaker opens.
- **Fixed:** Auto video analysis no longer collapses into `video_no_results` when progress delivery is slow: worker-side progress emission is now best-effort, video classification no longer treats progress callback failures as fatal, and supervisor progress callbacks no longer block worker result consumption behind slow SSE/broadcast handling.
- **Fixed:** Owner incident detail now shows grouped diagnostics for the selected incident even when the evidence exists only in backend diagnostics; backend-only incidents like `video_no_results` no longer render an empty “Grouped Diagnostics” panel just because no matching local frontend group exists.
- **Changed:** GitHub Actions now opts JavaScript actions into Node 24, uses the newer checkout/setup-node actions, gives workflow runs explicit commit-based run names, and always builds/publishes the frontend and backend images together on `dev` so both `:dev` containers share the same git hash for deployment tracking.
- **Added:** Owner Errors workspace now has a real “Clear Live Errors” path: the backend exposes an owner-only diagnostics clear endpoint, the frontend clears persisted local diagnostics and resets correlated incidents, and the page refreshes against empty backend history instead of leaving stale evidence with no way to reset it.
- **Fixed:** Supervised video OpenVINO startup is now less fragile on GPU hosts: worker pools warm sequentially instead of compiling multiple video workers in parallel during cold start, and video workers get a larger ready timeout than live/background workers so heavy OpenVINO initialization does not fail under the short image-worker startup budget.
- **Fixed:** Detection backfill now treats classifier worker transport loss and transient background-worker restarts as bounded retryable failures instead of leaking raw connection-reset errors or immediately losing the event; send-time worker transport failures are normalized into worker-unavailable errors, dead workers are replaced before reuse, and backfill gets a larger per-event budget with one transient retry for background worker timeout/startup/unavailable conditions.
- **Fixed:** Owner incident correlation now resolves stateful health incidents against the latest backend health snapshot instead of leaving them permanently open; cleared video/classifier circuit-breaker incidents move to recent history, and active root-cause incidents like `video_no_results` remain visible in Current Issues after recovery.
- **Added:** Global weather measurement units setting for issue `#24`: `Settings > Integrations > Location` now uses a single `metric`/`imperial` preference, older `location.temperature_unit` configs auto-migrate on load, and auth/settings payloads expose the canonical unit-system field while keeping the legacy temperature alias for compatibility.
- **Changed:** Weather rendering now uses one shared frontend unit helper across detection cards, the latest-detection hero, the detection modal, and species weather charts so temperature, wind, and precipitation stay consistent instead of mixing `°F` with `km/h` or `mm`.
- **Fixed:** Auto video classification now uses a video-specific supervised worker deadline instead of the shorter live-image worker deadline, preserves worker failure reasons (deadline/startup/exit/circuit) instead of flattening them into generic “no results”, and records canonical backend diagnostics for video failures/circuit-open events so the owner Errors workspace can surface them.
- **Added:** Owner incident workspace in Notifications > Errors now correlates backend diagnostics into current/recent incidents, preserves richer evidence in exported bundles, and generates issue-ready report text with optional owner notes for GitHub reporting.
- **Changed:** OpenVINO/GPU bird inference is now fully supervisor-oriented in subprocess mode: the main backend no longer eagerly loads a duplicate bird model, status probes are cached instead of re-running OpenVINO device detection on every refresh, and owner bird test/debug routes use subprocess-safe behavior instead of assuming an in-process bird runtime.
- **Fixed:** Classifier self-healing is more robust under worker replacement failures: failed restarts no longer kill the watchdog loop, unavailable slots are tracked explicitly, restart budgets still trip circuit breakers, and recovery telemetry now includes worker-reported runtime fallback events.
- **Added:** Supervised video bird classification now uses a dedicated worker pool and protocol support for progress events, isolating clip analysis from live/background snapshot workers while preserving progress callbacks and worker-side runtime recovery reporting.
- **Fixed:** Batch reclassification UI now self-heals from the authoritative owner queue status: the app shell polls `/api/maintenance/analysis/status` globally, recreates a synthetic batch job for the global progress bar after refresh/SSE loss, settles stale `Batch Analysis` process notifications when the queue drains, and avoids duplicate batch-vs-event progress counting when per-event reclassification jobs are already active.
- **Changed:** eBird CSV export now targets the strict eBird record-format workflow: it emits headerless 19-column rows, accepts an optional single-day `date` filter, prefers English taxonomy names for species labels, and no longer requires eBird API enablement or credentials just to export local detections.
- **Fixed:** eBird export now validates the `date` query before streaming begins, avoids duplicate rows when taxonomy cache aliases share a `taxa_id`, and treats corrupt score metadata as best-effort provenance so one bad historical row cannot break the full CSV download.
- **Fixed:** Classifier subprocess workers no longer let bootstrap/runtime logs corrupt the stdout protocol stream: normal worker logs are redirected to stderr, the client tolerates stray stdout noise defensively, and live/backfill classification no longer fails startup with misleading `exited before ready` errors when TensorFlow/OpenVINO emits initialization chatter.
- **Fixed:** Background classifier subprocesses now accept large historical snapshot payloads during detection backfill by raising the worker stdin stream limit above the default asyncio line cap, preventing `Separator is not found, and chunk exceed the limit` crashes on base64-encoded Frigate snapshots.
- **Fixed:** Classifier supervisor cold-start no longer drops the first live/backfill requests while OpenVINO workers are still loading: worker pools now start lazily per priority instead of booting every pool on first use, workers in the requested pool start in parallel, startup-ready waits are configurable and mapped to explicit worker-unavailable handling, and backfill error logs now preserve exception type/details instead of empty `TimeoutError` strings.
- **Fixed:** Detection/weather backfill is now more truthful and more complete: historical Frigate event fetches paginate beyond the previous 100-event cap, historical filtering now uses Frigate score parity with live processing, async backfill jobs track structured `error_reasons`, and diagnostics now capture snapshot/classifier/job failure reasons instead of collapsing them into generic backfill errors.
- **Added:** Issue `#22` classifier resilience hardening: a live/background admission coordinator with lease reclaim and stale-completion rejection, recovery-aware ML/event-pipeline health reporting, richer diagnostics export, and truthful paused/throttled backfill progress messaging.
- **Added:** New subprocess classifier-supervisor foundation behind `classification.image_execution_mode`, including worker config/settings, a framed worker protocol, worker-process and worker-client primitives, supervised live/background pools, watchdog-based worker replacement, restart-budget circuit breaking, and initial `ClassifierService` routing hooks for subprocess image execution.
- **Changed:** Subprocess classifier execution can now boot a real worker entrypoint via `python -m app.services.classifier_worker_process`, and supervisor failure modes are translated back into existing live-pipeline semantics so circuit-open conditions surface as explicit overload and worker heartbeat/deadline failures surface as lease expiry instead of leaking raw supervisor exceptions.
- **Changed:** Event processing now coalesces duplicate in-flight live Frigate event IDs and sheds stale live events before snapshot classification, reducing wasted live-classifier capacity during replay storms or delayed MQTT delivery.
- **Fixed:** Live-event shedding now keys off MQTT receipt age rather than raw Frigate event start time, and duplicate-event coalescing is limited to the classification section so reconnect backlogs are not discarded and downstream save/notify stalls do not suppress legitimate retries.
- **Fixed:** Non-finite classifier scores are now sanitized or rejected before thresholding/persistence, preventing OpenVINO `NaN` outputs from being misreported as “already exists” during detection backfill and unblocking downstream weather backfill when historical detections are rebuilt.
- **Fixed:** Classifier runtime recovery now treats non-finite model outputs as backend failure, automatically falling back off broken providers (for example OpenVINO GPU to CPU/ONNX/TFLite), surfacing recovery in health/status telemetry, and using the correct TFLite asset paths if an ONNX/OpenVINO fallback chain reaches TFLite.
- **Changed:** Image classification now defaults to supervised `subprocess` execution instead of in-process threads, so issue `#22` worker replacement/circuit-breaker self-healing is active by default unless a deployment explicitly opts back into `in_process`.
- **Fixed:** Subprocess classifier workers now drain and retain a bounded stderr tail, preventing pipe backpressure from wedging workers and surfacing recent worker stderr in supervisor metrics/startup failures for easier diagnosis.
- **Changed:** Health/backfill/diagnostics now surface subprocess worker-pool recovery state end-to-end: `/health` includes worker-pool circuit data, backfill progress messaging distinguishes worker recovery from ordinary live throttling, and exported diagnostics bundles preserve worker restart/circuit evidence plus ignored late worker results.
- **Changed:** App shell refactor extracted mobile top-bar UI and stale reclassification recovery orchestration into dedicated modules, reducing `App.svelte` to a slimmer route/layout coordinator.
- **Changed:** Legacy API-key fallback auth helpers were consolidated into `app/auth.py`, and router/main imports now use the unified auth module.
- **Removed:** Deprecated `backend/app/auth_legacy.py`; legacy API-key behavior remains supported via `get_auth_context_with_legacy` in `app/auth.py`.
- **Added:** Jobs page now includes a top pipeline flow view (`Queued → Running → Outcomes`) with per-kind stage counts so background work is visible at a glance.
- **Changed:** Jobs pipeline now uses real queue telemetry for auto video reclassification (`pending`/`active`) and explicitly marks queue depth as “not reported” for job kinds that do not expose queue metrics yet.
- **Fixed:** Jobs queue telemetry polling now keeps retrying after transient failures and preserves previously known queue data instead of downgrading to “not reported.”
- **Changed:** Notifications workspace heading now reads “Notifications & Jobs” to better match the combined page purpose.
- **Added:** Notifications workspace now has a dedicated `Errors` tab (alongside Notifications and Jobs) with grouped anti-spam diagnostics, severity tagging, and drill-down metadata for troubleshooting.
- **Added:** Client-side diagnostics bundle capture/archive in the `Errors` tab so multiple support bundles can be stored and downloaded independently as JSON.
- **Added:** Diagnostics export payloads now include app version/branch/hash metadata plus captured health snapshots with event-pipeline latest timeout/failure/drop details.
- **Fixed:** Ongoing process notifications now auto-settle when no active backing job is tracked, preventing Notifications/Jobs drift after reconnects or missed terminal updates.
- **Fixed:** Taxonomy repair now skips `Unknown Bird`/unknown-label detections so unresolved catch-all labels no longer appear as perpetual taxonomy work items on every sync run.
- **Changed:** Completed locale-key coverage pass for the Notifications/Jobs/Errors workspace additions (pipeline labels, Errors tab strings, bundle controls), including updated localized Notifications page headings.
- **Added:** New UI locale regression test (`locales.jobs-errors.test.ts`) to enforce key coverage for Notifications/Jobs/Errors strings across all supported languages.
- **Added:** Settings polling failures for analysis status and backfill status are now captured into the Errors diagnostics store for exportable troubleshooting context.
- **Added:** New owner-only backend diagnostics history endpoint `GET /api/diagnostics/errors` with bounded in-memory retention, plus structured event capture for event-pipeline drops/timeouts/failures and notification-dispatcher queue/job failures.
- **Fixed:** Jobs pipeline no longer shows idle reclassification queue rows after local clear actions when queue depth is `0` and no job activity exists.
- **Fixed:** Reclassification fallback handling now treats `pending` as queued (not active running), preventing phantom extra active reclassify jobs beyond configured concurrency during batch analysis.
- **Fixed:** Jobs/Global Progress active counts now exclude stale reclassification entries, so displayed running concurrency aligns with backend-reported active workers instead of stale UI remnants.
- **Changed:** Auto video `trigger_classification` now uses the same bounded/deduped queue path as batch analysis (instead of direct task spawn), preventing concurrency oversubscription races between trigger and queue workers.
- **Changed:** Video-analysis queue hardening: pending queue is now truly bounded (`asyncio.Queue(maxsize)`), enqueue dedupe is guarded by an async lock for concurrent safety, pending-id lifecycle avoids dequeue/start race windows, and status snapshots prune completed tasks before reporting active counts.
- **Fixed:** Live MQTT snapshot classification now runs on a dedicated live-image executor instead of the shared non-live image pool, preventing user-initiated or batch snapshot work from queueing ahead of real-time Frigate events under load.
- **Changed:** Event-pipeline health status is now recovery-aware: cumulative critical-failure counters remain available for diagnostics and soak analysis, while `/health` can return to `ok` after the configured recovery window if no new critical failures occur.
- **Fixed:** Backend app shutdown now explicitly tears down classifier executors, preventing unmanaged image/video worker threads from lingering across process teardown or test/service reinitialization.
- **Changed:** Event-pipeline recovery now stays `degraded` while unresolved incomplete events remain after a critical failure, avoiding overly optimistic `/health` recovery during partial pipeline drain.
- **Added:** High-quality event snapshots now have a configurable derived JPEG quality setting (default `95`) in Data Settings, so users can trade off snapshot detail against file size without changing image format compatibility.
- **Fixed:** Reclassification recovery now also reconciles older `running` jobs (not just `stale`) against backend classification status, reducing phantom Active entries when SSE terminal events are missed.
- **Added:** Dedicated frontend background-job telemetry store (`jobProgressStore`) with explicit lifecycle states (`running`, `stale`, `completed`, `failed`), rate-per-minute estimation, and ETA tracking.
- **Changed:** Notifications now hosts a unified tabbed workspace for both notification history and jobs (`/notifications` + `/notifications/jobs`), with `/jobs` retained as a legacy canonical redirect to the Jobs tab.
- **Changed:** Global progress UI now reads from dedicated job telemetry (not notification `process` items), supports determinate/indeterminate rendering, exposes stale/update-age indicators, and links directly to the Notifications Jobs tab.
- **Changed:** Backfill and reclassification SSE/polling paths now update both notification history and job telemetry in parallel, improving resilience when terminal SSE events are missed.
- **Fixed:** Backfill progress reconciliation no longer treats `null` status as implicit completion; matching jobs are now marked `stale` defensively to avoid false-finished states during restarts/auth races.
- **Fixed:** Job telemetry updates now preserve prior counters when sparse payloads omit `current`/`total`, enforce monotonic progress, and prevent `N/0` terminal-state regressions.
- **Changed:** Added locale-key coverage for new Jobs/global-progress/navigation/shortcut strings across all supported UI languages.
- **Added:** Frontend unit tests for job telemetry edge cases (sparse payloads, monotonic counters, stale transitions, idempotent prefix-close behavior, terminal counter normalization) via Vitest.
- **Added:** Owner API endpoint `GET /api/events/{event_id}/classification-status` for authoritative per-event video-classification state (`status`, `error`, `timestamp`) during client recovery flows.
- **Fixed:** iOS PWA stale-reclassification drift now self-heals by reconciling stale `reclassify:*` jobs against backend classification status on app resume/reconnect/interval, aligning PWA behavior with Safari fresh-session state.
- **Added:** Frontend + backend regression tests for reclassification fallback terminal transitions and classification-status API behavior.

- **Changed:** Refactored backend configuration internals into segmented modules: `app/config.py` (orchestration), `app/config_models.py` (settings models/defaults), and `app/config_loader.py` (env/file merge logic), reducing `config.py` from 1,032 lines to 95 lines while preserving `from app.config import settings` compatibility.
- **Added:** New backend regression tests for env-to-settings mapping coverage (`backend/tests/test_config_env_mapping.py`).
- **Fixed:** Restored env override support for `CLASSIFICATION__VIDEO_CLASSIFICATION_TIMEOUT_SECONDS`, `CLASSIFICATION__VIDEO_CLASSIFICATION_STALE_MINUTES`, and `NOTIFICATIONS__NOTIFICATION_COOLDOWN_MINUTES`.

- **Added:** New `classification.write_frigate_sublabel` setting (API + config + env: `CLASSIFICATION__WRITE_FRIGATE_SUBLABEL`) to control whether YA-WAMF writes species labels back to Frigate event sublabels.
- **Added:** Detection Settings now includes a visible toggle for `write_frigate_sublabel`, with localization coverage across all supported UI languages.
- **Changed:** Event processing now honors `write_frigate_sublabel`; Frigate write-back is skipped when disabled while local YA-WAMF detections still persist normally.
- **Changed:** Snapshot classification now applies a stricter confidence gate when Frigate sublabel disagrees and Frigate trust is disabled, reducing overconfident cross-species mislabels (for example long-tailed tit drift) by demoting low-confidence disagreements to `Unknown Bird`.
- **Changed:** Legacy `active_model.json` entries that reference `eva02_large_inat21` without explicit user selection now auto-remap to `convnext_large_inat21` on load; explicit EVA selections remain supported.
- **Fixed:** Frontend nginx now serves `/assets/*` with strict file lookup (`404` if missing) instead of SPA fallback to `index.html`, preventing module MIME errors (`text/html` returned for JavaScript chunks) after rolling updates.

- **Fixed:** MQTT ingestion now dispatches Frigate/BirdNET message handling through bounded concurrent workers so long-running event processing no longer blocks topic intake in a single serial loop.
- **Changed:** Real-time Frigate event handling now ignores routine `update`/`end` chatter and processes actionable bird events (`new` and false-positive cleanup), reducing duplicate classification passes per Frigate event ID.
- **Fixed:** MQTT worker handlers now enforce per-message timeouts, preventing stalled Frigate/BirdNET processing tasks from occupying all worker slots indefinitely.
- **Changed:** Frigate MQTT payloads are now pre-filtered before task scheduling, so non-actionable update chatter no longer consumes in-flight queue capacity.
- **Changed:** MQTT queue-pressure diagnostics now emit explicit saturation warnings (in-flight count + wait duration), making ingestion bottlenecks visible in backend logs instead of appearing silent.
- **Fixed:** Detection backfill now wraps per-event processing in a timeout guard, preventing a single slow/hung historical event from stalling the entire async backfill job indefinitely.
- **Fixed:** `ClassifierService` now uses separate thread pools for snapshot (`classify_async`) and video (`classify_video_async`) inference, preventing heavy background video analysis from starving real-time MQTT event classification.
- **Fixed:** Snapshot image inference now uses bounded admission control before executor dispatch; when workers are saturated, requests fail fast instead of piling up behind stuck/slow classifications.
- **Added:** MQTT service now exposes pressure telemetry (`pressure_level`, in-flight utilization, and threshold-based `under_pressure`) for diagnostics and adaptive scheduling.
- **Changed:** Auto video-classification queue now adaptively throttles effective concurrency when MQTT ingest pressure rises, prioritizing live `new/end` event processing during bursts.
- **Changed:** Detection backfill now uses a dedicated low-priority image inference executor so backfill classification no longer competes directly with live MQTT snapshot inference workers.
- **Changed:** `/health` now includes MQTT and video-classifier queue-pressure snapshots and marks health as `degraded` when MQTT pressure is high/critical.
- **Added:** New bounded async notification dispatcher service with configurable worker count, queue size, per-job timeout, and dropped-job accounting (`backend/app/services/notification_dispatcher.py`).
- **Changed:** Event ingestion now queues notification orchestration work instead of awaiting remote notification I/O inline, so notification slowness no longer blocks Frigate/BirdNET event processing.
- **Changed:** Notification queue saturation now fails safe by dropping excess notification jobs (with explicit warning logs and counters) rather than spawning unbounded fallback tasks in the ingest path.
- **Added:** MQTT topic-liveness watchdog for Frigate/BirdNET traffic asymmetry, including automatic MQTT session recycle when Frigate topic activity stalls while BirdNET remains active.
- **Added:** MQTT status telemetry now includes per-topic message counters, message-age metrics, connection uptime, liveness reconnect count, and last reconnect reason.
- **Changed:** `/health` now includes `notification_dispatcher` status and reports `degraded` when notification jobs have been dropped, surfacing notifier backpressure explicitly.
- **Added:** Backend regression tests covering queued notification dispatch, MQTT topic-stall reconnect detection, health degradation on notification drops, and MQTT-pressure throttling behavior for auto video classification.

- **Changed:** Clicking the bell notification icon now navigates directly to the full Notifications page instead of opening a dropdown menu.
- **Added:** A global progress bar now appears at the top of the application when background jobs (like backfills or batch analysis) are running, providing system-wide visibility into ongoing processes.
- **Changed:** Updated the global progress bar styling to match the emerald gradient theme used in the Notifications view.
- **Fixed:** Global progress aggregate calculations now sanitize and clamp malformed progress metadata, preventing invalid percentages or overflowed progress widths.
- **Changed:** Global progress multi-job summary text is now localized across supported UI languages instead of hard-coded English.
- **Fixed:** Global progress expand/collapse control now uses native button semantics with `aria-expanded`/`aria-controls` for better keyboard and screen-reader accessibility.

- **Fixed:** Dashboard Discovery Feed now correctly displays an empty state instead of continuous loading skeletons when there are no recent detections in the past 3 days.

- **Added:** Explorer filter toggle to show only detections with an "Audio Match".
- **Added:** Frigate logo asset for third-party integration representation (via acceptable use policy).
- **Changed:** Leaderboard and analytical statistics now group species queries using resilient canonical identities (`taxa_id` and `scientific_name`), making the UI immune to language switching and speeding up analytical database paths.
- **Added:** Single-image ONNX acceleration provider selector (`auto`, CPU, NVIDIA CUDA, Intel OpenVINO CPU/GPU) with runtime fallback reporting and Intel GPU auto-detection in the Settings UI.
- **Added:** Expanded classifier/OpenVINO diagnostics in Detection Settings and `/api/classifier/status` (OpenVINO version/import path, `/dev/dri` visibility, process UID/GID/groups, device list, and GPU probe errors) to make Intel iGPU setup failures debuggable in-container.
- **Added:** New non-interactive, movement-first video-analysis progress visualization for reclassification overlays (bottom thumbnail strip that advances with real analysis progress and scales to configurable frame counts), with a blurred current-frame/snapshot backdrop for clearer visual context.
- **Added:** `backend/scripts/patch_convnext_openvino_model.py` utility to patch `convnext_large_inat21` ONNX exports that fail OpenVINO compile with unsupported sequence ops (`SequenceEmpty`, `SequenceInsert`, `ConcatFromSequence`), with backup-on-replace behavior for in-place model remediation.
- **Added:** Personalization feedback persistence (`classification_feedback`) and manual-tag feedback capture during species corrections, including camera name, model ID, predicted label, corrected label, and original score.
- **Added:** Optional Personalized Re-ranking setting in Detection Settings, plus per-camera/per-model readiness diagnostics in `/api/classifier/status` and Detection Settings.
- **Changed:** Reclassification overlay progress presentation refined: larger bottom progress strip, centered progress/result stack, and a visible 30-second auto-close countdown after completion.
- **Changed:** Reclassification overlays now surface an `Auto Video` source badge for automatic video reclassification jobs (including the Analyze Unknowns pipeline), making batch/background runs distinguishable from manual reclassify actions.
- **Changed:** Detection Settings now surfaces ONNX inference provider/GPU acceleration controls in a dedicated panel (with an in-UI link to the repo GPU setup/diagnostics guide), and the bird naming style preference has been moved to Appearance Settings.
- **Changed:** Camera-aware inference paths now pass camera context into snapshot/video classification so personalized re-ranking can be applied consistently in live processing and manual/background reclassification flows.
- **Added:** AI Models settings cards now display model runtime and supported inference providers (CPU, NVIDIA CUDA, Intel OpenVINO CPU/GPU) so users can see which installed models can use each acceleration path.
- **Changed:** Active model cards now show only host-verified dynamic acceleration pills (CPU/CUDA/OpenVINO) and no longer duplicate static capability labels.
- **Fixed:** Added missing `ai_pricing_json` field to the backend settings update schema, resolving an issue where custom AI pricing inputs were not saved and reset to `[]`.
- **Fixed:** Corrected the AI Cost Estimation Reference link in the AI Settings UI to properly point to the reference documentation hosted on the project's GitHub repository.
- **Fixed:** CUDA availability detection now requires both the ONNX Runtime CUDA provider and a real NVIDIA CUDA device, preventing false-positive "CUDA available" status on Intel-only hosts.
- **Fixed:** OpenVINO runtime import compatibility now supports both legacy `openvino.runtime.Core` and OpenVINO 2026+ `openvino.Core`.
- **Fixed:** OpenVINO capability probing no longer risks backend startup crashes on unstable GPU plugin/driver combinations; GPU and device probes now run in isolated subprocesses and report diagnostics instead of crashing the API process.
- **Fixed:** Backend image now bundles Intel GPU userspace runtime dependencies (OpenCL + Level Zero via Intel graphics repo) for OpenVINO Intel iGPU support, and sets writable XDG cache/config paths to avoid OpenVINO telemetry/shader-cache warnings under non-root container users.
- **Fixed:** Detection Details now replaces the left media/video slot with the video-analysis progress UI during active analysis (`pending`/`processing`) instead of rendering a duplicate progress banner above the details panel.
- **Fixed:** Detection Details no longer shows the underlying video play button while the reclassification overlay is active.
- **Fixed:** Personalized re-ranking is fail-open with bounded score shifts; if feedback data is unavailable or errors occur, YA-WAMF falls back to base classifier scores.
- **Changed:** Updated the application icon set (including PWA assets, Apple Touch icon, and favicon) across the UI with a newly generated high-quality source image.
- **Fixed:** Explorer event-card weather summaries now use a two-tier layout with wrapping secondary metrics to prevent overflow in precipitation-heavy cases, and no longer duplicate temperature when freezing conditions are shown.
- **Changed:** Explorer event-card weather summaries now visually separate the primary weather summary from secondary weather details with labeled sub-rows for clearer hierarchy.
- **Changed:** Explorer event-card top weather row now shows only a generalized condition + temperature (with precipitation amounts/details kept in the Details row), and inner weather sub-panels use tighter horizontal padding.
- **Changed:** Explorer event-card top weather summary row no longer repeats a "Weather" label/icon header, reducing visual noise while preserving the labeled Details row.
- **Changed:** Explorer event-card weather sub-panels now use identical inner padding so summary/details cards align uniformly.
- **Fixed:** "Process Unknown Birds" now includes detections that are still labeled `Unknown Bird` even if a previous video classification run completed, allowing manual batch retries after model/config changes.
- **Fixed:** Explorer event cards now stay in sync more reliably during batch reclassification bursts; live updates no longer depend solely on the capped recent-detections list, and completed reclassifications trigger a debounced list refresh fallback to prevent stale `Unknown Bird` cards.
- **Changed:** Explorer pagination controls are now available at both the top and bottom of the event list to reduce extra scrolling during page-by-page review.
- **Changed:** Explorer now includes a manual "Refresh options" control for species/camera filters, and the page triggers a debounced metadata refresh after reclassification completions so newly introduced species appear in filter dropdowns without a full page reload.
- **Added:** `/api/events/filters` now supports `force_refresh=true` to bypass the short-lived filter-options cache when clients need immediate freshness.
- **Fixed:** BirdNET camera-audio mapping matching is now more resilient in correlation paths: comparisons are normalized for whitespace/case and accept legacy source IDs from raw payload metadata, reducing false mismatches after `nm` migration or mixed payload formats.
- **Added:** BirdNET camera-audio mappings now support multiple source names per camera (comma-separated), allowing multi-stream camera setups to correlate audio across multiple BirdNET sources.
- **Changed:** Detection cards and detection modal audio badges now show `No Audio Match` when audio does not confirm the visual species, and display nearby heard species instead of the previous generic `Heard` wording.
- **Added:** Events API now includes `audio_context_species` for unmatched-audio detections so cards can surface nearby BirdNET species without per-card fetches.
- **Fixed:** Manual-tag species options now hydrate missing taxonomy metadata on demand, improving common/scientific name coverage in locale-aware species pickers without requiring a full reload.
- **Fixed:** Active model capability pills now wrap cleanly on small/mobile cards to prevent overflow and clipped labels.
- **Fixed:** Dashboard "Recent Visitors" click-through now prefers stable `taxa:<id>` filters and no longer forces `date=today`, avoiding false "No events" results when sightings fall outside the local-day window.
- **Changed:** OpenVINO version pin raised from `>=2025.0.0,<2026.0` to `>=2025.4.0,<2026.0`. The 2025.4 release introduced a confirmed LayerNorm scale/bias reshape fix required for correct ViT-based model inference on Intel iGPU; 2026.0.0 is excluded because EVA-02 triggers a fatal `clWaitForEvents -14` process crash under that runtime, and 2026.0.1 is not available on PyPI.
- **Fixed:** Preprocessing registry metadata corrected for `small_birds` and `medium_birds` North America variants: both use `direct_resize` (not `center_crop`) with bilinear interpolation and no `crop_pct`, matching the actual `model_config.json` shipped with those artifacts. The `small_birds` Europe variant mean/std values have also been corrected to the CAPI/RoPE training statistics `[0.5248, 0.5372, 0.5086]` / `[0.2135, 0.2103, 0.2622]` (all values verified against released model config files).
- **Added:** OpenVINO GPU NaN fix probe test (`test_gpu_nan_fix_probe`) that runs every NaN-failing model through three recovery strategies — `HETERO:GPU,CPU`, SDPA-optimisation disabled, and both combined — and prints a comparison table. Results on this Intel iGPU with 2025.4.1: all three strategies still produce NaN for `rope_vit_b14_inat21` and `flexivit_il_all`; `hieradet_small_inat21` CPU inference is stable in isolation (the probe failure was a GPU-session-pollution artifact). No runtime fix is available for these models on this hardware without ONNX graph surgery.
- **Fixed:** `hieradet_small_inat21` registry `recommended_for` text removed an incorrect "Intel GPU" reference; the model is CPU and Intel CPU (OpenVINO) only.
- **Fixed:** `eva02_large_inat21` registry notes updated to confirm the fatal Intel GPU crash (`CL_OUT_OF_RESOURCES`) persists on OpenVINO 2025.4 — previously the note said "not retested on 2025.4."
- **Changed:** `eu_medium_focalnet_b` promoted to `GPU_VALIDATED` and `intel_gpu` added to its registry `supported_inference_providers`. With OpenVINO 2025.4.1 the model produces correct finite output (range ratio ≈1.0) in an isolated GPU context. Spearman correlation degrades when the GPU has been exercised by prior back-to-back model runs (a test-isolation artifact, not a production issue).
- **Fixed:** `eu_medium_focalnet_b` registry notes updated to reflect confirmed GPU support (was incorrectly marked "Intel GPU not supported"). GPU inference requires static-batch reshape (already applied by both the classifier service and the test harness).
- **Fixed:** `hieradet_dino_small_inat21` GPU_NOT_SUPPORTED failure reason corrected from "Compile error — HieraDeT architecture fails to load" to "NaN output — model compiles on GPU but produces non-finite values." The model uses standard `LayerNormalization` (fused to MVN by OpenVINO), so the NaN originates elsewhere — likely attention-scaling Sqrt ops or RoPE computations — and persists even after static-batch reshape.
- **Fixed:** `hieradet_dino_small_inat21` registry notes updated to match: "Intel GPU fails to compile" replaced with "Intel GPU produces non-finite outputs (NaN), confirmed on OpenVINO 2025.4."
- **Removed:** `hieradet_small_inat21` (ViT Reg4 M16 RMS Avg I-JEPA) and `hieradet_dino_small_inat21` (HieraDeT-D-Small + DINOv2) removed from the registry and GitHub release. Both are wildlife-wide small-tier models with confirmed GPU NaN and no unique niche — the wildlife-wide medium slot is covered by `rope_vit_b14_inat21` and large by `convnext_large_inat21`.
- **Kept:** `flexivit_il_all` (FlexiViT Global Birds) retained — unique global birds-only niche for users outside EU/NA (Asia, South America, Africa) with no dedicated regional model. CPU and Intel CPU validated.
- **Research:** Exhaustive ONNX graph surgery investigation for `hieradet_small_inat21` and `flexivit_il_all` GPU NaN. Root cause confirmed: Birder's custom RMSNorm decomposes to `Pow → ReduceMean(axes-as-tensor-input, opset 20) → Add(eps) → Sqrt → Reciprocal → Mul → Mul(scale)`. OpenVINO's MVN fusion pass pattern-matches only the standard `LayerNormalization` ONNX op; decomposed RMSNorm is not fused and produces NaN on GPU due to floating-point precision loss in the Sqrt chain. Approaches exhausted: (1) HETERO:GPU,CPU — NaN persists; (2) SDPA disabled — NaN persists; (3) ORT `SimplifiedLayerNormalization` fusion — OpenVINO rejects ORT custom ops; (4) Dynamo re-export at opset 20 — still decomposed; (5) Axes-to-attribute ONNX surgery at opset 17 — OpenVINO does not fuse the pattern even with attribute axes; (6) ONNX opset 23 `RMSNormalization` op — ORT 1.24.4 supports it but OpenVINO 2025.4 does not. Intel GPU support for these models requires either a future OpenVINO release that supports ONNX opset 23 `RMSNormalization`, or upstream Birder adoption of standard `LayerNormalization` export.
- **Added:** Comprehensive OpenVINO GPU diagnostic test suite (`backend/tests/test_model_openvino_gpu.py`) covering: ground-truth preprocessing validation against every installed `model_config.json`, NCHW float32 tensor shape/range checks, CPU-vs-GPU logit comparison (Spearman rank correlation ≥0.90, range ratio ≥0.5, top-5 overlap ≥1), a documented GPU support matrix with failure reasons for each known-unsupported model, and an always-passing diagnostic report test that prints a full comparison table across all installed models.

## [2.8.3] - 2026-02-23

- **Added:** New **AI Usage Dashboard** in Settings, providing real-time tracking of token consumption and estimated API costs for Gemini, OpenAI, and Claude.
- **Added:** Dynamic **AI Cost Estimation** with support for manual pricing overrides via a configurable JSON registry in the new AI tab.
- **Added:** **CUDA Acceleration** support for ONNX-based high-accuracy models (ConvNeXt, EVA-02) with a configurable UI toggle and real-time environment detection.
- **Added:** New **"AI" Settings Tab** to centralize LLM provider configuration, usage metrics, and prompt templates.
- **Added:** Configurable **Video Classification Frames** setting, allowing users to control the number of frames sampled for temporal ensemble analysis.
- **Added:** Refreshed **Application Icon Set** generated from a new high-quality source image.
- **Fixed:** Resolved species statistics grouping issues by prioritizing scientific name aggregation, ensuring accurate counts across different localized labels (e.g., Russian vs. English names).
- **Fixed:** Enhanced **Audio Correlation** to match against both scientific and common names, resolving "zero detection" issues when using localized BirdNet-Go instances.
- **Fixed:** Unified manual and background **Reclassification Logic** to ensure consistent display name updates and robust audio re-correlation.
- **Fixed:** Added `scientific_name` column to `audio_detections` table via a robust, idempotent migration following the Excellence Standard.
- **Fixed:** Resolved frontend build errors related to Svelte syntax in settings placeholders and missing interface properties.
- **Fixed:** Corrected backend test environment initialization so that Alembic migrations run automatically on temporary test databases, ensuring all tables are present during CI runs.
- **Changed:** Refactored AI usage logging to run as a non-blocking background task, improving API responsiveness.
- **Changed:** Fully localized all new UI elements and settings across all 9 supported languages.

## [2.8.2] - 2026-02-19

- **Fixed:** Detection-time email notifications now send reliably alongside Discord: corrected invalid Jinja in `bird_detection.html`, fixed snapshot fallback fetch handling, and added channel-level dispatch result logging so email skip/failure reasons are visible in backend logs.
- **Fixed:** Email notifications with "Only send on event end" now trigger on Frigate `end` events even when other channels already notified earlier in `standard`/`realtime`/`custom` modes; `silent` mode still suppresses all notifications.
- **Fixed:** Species enrichment matching is now more robust across languages for non-Wikipedia providers: iNaturalist taxon lookup now uses scored bird-only candidate selection (search + autocomplete + optional scientific-name hints), and eBird taxonomy matching now uses Unicode-safe normalization with locale resolution/fallback to avoid bad matches for localized names.
- **Fixed:** Species Wikipedia link resolution is now more robust across non-English locales (including Russian), using scored multilingual candidate selection plus scientific-name hints to avoid selecting similarly named but incorrect species pages.
- **Fixed:** Leaderboard species-info cache is now locale-aware, preventing stale cross-language external links/thumbnails after UI language switches.
- **Added:** Backend regression tests for multilingual Wikipedia article scoring and short-token boundary matching (`backend/tests/test_species_wikipedia_matching.py`).
- **Fixed:** Request middleware now handles client-disconnect cancellation paths gracefully, preventing noisy `RuntimeError: No response returned.` 500 traces during long-running calls such as event reclassification.
- **Fixed:** Detection modal manual-tag flow now provides explicit success/error toast feedback, sets pending state while saving, and hardens mobile interaction/scroll-lock behavior so species selection completes reliably and the picker closes cleanly after update.
- **Fixed:** Frigate `sub_label` values are now normalized when payloads arrive as arrays/objects, preventing SQLite binding crashes (`type 'list' is not supported`) during detection upserts/backfill/event processing.
- **Fixed:** Reclassification UI progress overlays now recover cleanly after failed requests; the backend emits a completion event on unexpected reclassification failures so clients do not remain stuck in pointer-blocking "in progress" state.
- **Fixed:** Date preset filtering in Events and initial detections loading now uses deterministic local-calendar `YYYY-MM-DD` formatting (via shared `toLocalYMD` utility) instead of UTC `toISOString()` splitting, preventing "today/week/month" drift around UTC day boundaries.

## [2.8.1] - 2026-02-14

- **Added:** Owner-curated favorite detections with idempotent API endpoints (`POST/DELETE /api/events/{event_id}/favorite`) and guest-safe read behavior.
- **Added:** Favorites filtering support on Events APIs (`favorites=true` on `/api/events` and `/api/events/count`) and Explorer UI toggle.
- **Changed:** Detection payloads now include `is_favorite` across list responses and SSE update flows so Dashboard/Explorer/Modal stay in sync.
- **Changed:** Retention cleanup now preserves favorited detections, and scheduled/manual media-cache cleanup now exempts favorite event media (snapshots, clips, previews).
- **Added:** Settings Data tab now includes an owner-only "Delete All Favorites" action with confirmation, API support, and localized UI copy across all supported languages.
- **Changed:** Email test-send flow now emits structured step-level SMTP/OAuth diagnostics (connect, STARTTLS, auth, send, timeout mode) to make delivery failures and timeouts debuggable from container logs.
- **Added:** New `detection_favorites` migration with guarded DDL, FK cascade semantics, and downgrade safety checks.
- **Fixed:** Resolved test-email template rendering error (`unexpected '\\'`) by correcting escaped quotes in the Jinja `font_family` default expression used by `POST /api/email/test`.
- **Changed:** Settings action feedback is now consistent across tabs: test/connect/disconnect/export actions route through unified status handling and toast notifications instead of mixed banner-only, inline-only, and `alert()` paths.
- **Fixed:** Settings dirty-state detection now includes `notifications_email_only_on_end` and `notifications_notification_cooldown_minutes`, so the unsaved-changes bar reliably appears for those edits.
- **Changed:** Secret handling in Settings is now consistent for redacted values (MQTT password, BirdWeather token, eBird key, iNaturalist credentials, LLM API key, and notification secrets) with unified “Saved” indicators and stable dirty-state behavior.
- **Changed:** Clarified Raspberry Pi support messaging in documentation; Pi compatibility is now explicitly described as best-effort ARM64 work in progress until physical-device validation is completed.
- **Added:** Roadmap now includes a detailed Raspberry Pi compatibility plan (multi-arch images, ARM dependency strategy, CI validation path, and real-hardware exit criteria).

## [2.8.0] - 2026-02-13

- **Fixed:** Owner system health notifications no longer reappear on every browser refresh when backend `/health` reports `status: ok`; stale health/cache system notices are now cleared when status is healthy.
- **Fixed:** Video player share-link manager now prevents mobile scroll bleed (background page scrolling behind the modal) and keeps long active-link lists scrollable within the overlay.
- **Changed:** About page was refactored for stronger accessibility and maintainability (semantic sections, in-page jump links, safer link rendering without `{@html}`, and translated About metadata keys across all supported locales).
- **Changed:** Documentation polish pass completed: README redundancy reduced, docs links standardized with icons, and docs index navigation made visually consistent.
- **Changed:** AI diagnostics clipboard controls now default to disabled (`localStorage` opt-in) and are only rendered when backend debug UI mode is enabled.
- **Added:** Public Access settings now include an optional "Share link base URL" used for generated video-share links in reverse-proxy/multi-domain deployments.
- **Changed:** Video share-link creation now uses the configured public share base URL when valid, with safe fallback to request host when unset/invalid.
- **Changed:** Locale key coverage pass completed across `de/es/fr/it/ja/pt/ru/zh` so frontend locale files now match English key coverage.
- **Fixed:** Hardened multiple Alembic migrations for SQLite-safe idempotency and downgrade reliability (guarded index/table drops, resilient recreation of missing indexes, and deterministic rollback of multilingual species cache rows).
- **Changed:** Documentation accuracy pass completed: API reference now reflects current route structure, setup/troubleshooting commands now use canonical compose service names, and Security-tab navigation wording is consistent across README/docs.
- **Added:** Docs CI guardrail (`backend/scripts/docs_consistency_check.py` + `docs-quality` workflow) to validate markdown links, detect stale doc terminology, and catch API endpoint drift in `docs/api.md`.

- **Fixed:** Leaderboard weather/toggle overlay updates now harden Apex options normalization (annotation bucket defaults + resilient y-axis series mapping) to prevent `Cannot read properties of undefined (reading 'push')` runtime crashes.
- **Fixed:** Apex chart update handling now catches both synchronous and async `updateOptions` failures and recreates the chart instance safely to avoid unhandled promise rejections.
- **Changed:** Dashboard/Species/Detections fetch failure logging now classifies transient network/abort errors and records them as warnings instead of noisy hard errors.
- **Fixed:** Mobile header action buttons now provide explicit/fallback accessible names, and key dashboard/list badges were adjusted for stronger light-mode contrast.

- **Added:** Leaderboard now includes two additional analytics panels beneath the main detections chart:
  - Species comparison trend chart for the top species in the selected window.
  - Activity heatmap chart (hour x weekday) for the selected window.
- **Added:** New stats API endpoint `GET /api/stats/detections/activity-heatmap` for 7x24 detection activity aggregation by weekday/hour.
- **Changed:** Leaderboard timeline loading now fetches compare-series data and heatmap data in parallel with graceful partial-failure handling.
- **Changed:** Added i18n keys/translations for new leaderboard analytics cards and weekday labels across supported locales.

- **Changed:** Removed the mobile-only Bottom Navigation bar to avoid duplicate navigation patterns with the existing mobile sidebar/menu.
- **Fixed:** Owner "system status" startup notifications are now emitted once per backend startup instance (using a startup instance marker), instead of being re-created on every page refresh.
- **Changed:** Leaderboard range controls now default to **Month** and are ordered **Month → Week → Day → All Time** for a more useful first view.
- **Changed:** Leaderboard chart header metadata was compacted into icon chips (range/grouping/metric) to reduce visual noise and long range strings.
- **Added:** Leaderboard chart now supports metric modes (`Detections`, `Unique species`, `Avg confidence`) plus trend modes (`Raw`, `Smooth`, `Both`).
- **Added:** Leaderboard chart now supports multi-species compare overlays (up to 3 species) and anomaly spike markers.
- **Added:** Timeline API now returns per-bucket `unique_species`, `avg_confidence`, and optional `compare_series` for selected species.
- **Fixed:** Safari dark-mode overscroll/root paint now consistently matches the active theme (including startup theme bootstrap) instead of flashing/lightening to white.
- **Changed:** Refined Leaderboard visual aesthetic with asymmetrical thumbnail overlaps for a bespoke "field journal" feel.
- **Changed:** Refined global color palette: deeper "Midnight" dark mode and warmer "Parchment" light mode for improved atmosphere and character.
- **Added:** Staggered entrance animations for Dashboard and Explorer cards to improve perceived performance and polish.
- **Fixed:** Standardized badge and chip styles across the UI for better visual consistency.
- **Fixed:** Video modal now includes a subtle zoom-in entrance transition and themed Plyr playback controls.
- **Fixed:** Leaderboard sunrise/sunset ranges now use local timezone data from weather APIs (instead of forced UTC), improving real-world day/week/month display accuracy.
- **Fixed:** Leaderboard sunrise/sunset range formatting now parses and sorts by clock-time values for stable ascending ranges (for example `07:28–08:13`).
- **Changed:** Leaderboard detections chart now defaults to histogram-style bars on Week/Month views while preserving line/area trend rendering for shorter ranges.
- **Changed:** Video modal mobile controls now use stronger contrast, larger touch targets, and explicit labels on preview/download actions for clearer visibility.
- **Changed:** Keyboard shortcuts modal is now grouped into clearer sections with improved key-description hierarchy.
- **Added:** Leaderboard chart-mode toggle (`Auto`, `Line`, `Histogram`) so users can override the default visualization mode per preference.
- **Changed:** Leaderboard chart subtitle/config metadata now include the active chart mode for clearer context and AI analysis consistency.
- **Added:** Backend regression tests for local-time sun fetch and sunrise/sunset range formatting behavior.
- **Fixed:** Detection modal mobile “Play video” interaction now uses a dedicated high-priority touch target and explicit event handling to avoid pointer interception.
- **Fixed:** Events/Dashboard video open flow now uses an explicit `videoEventId` handoff, closing detection details before opening the video modal to prevent modal-stacking race conditions.
- **Fixed:** Video autoplay startup no longer gets interrupted by timeline-preview attachment; preview activation is deferred until player startup settles.
- **Changed:** Timeline preview notifications now suppress transient `checking/deferred` noise and dedupe final state updates to avoid per-open notification spam.
- **Fixed:** Detection repository write-result checks now use per-statement SQLite `changes()` semantics (not cumulative `total_changes`), preventing false positives on pooled DB connections.
- **Fixed:** iNaturalist token deletion now returns accurate success/failure based on the last DELETE statement instead of cumulative connection write history.
- **Changed:** Notification delay-until-video flow now waits on an in-process video-classification completion signal, removing DB polling loops while preserving timeout fallback behavior.
- **Changed:** Video autoplay startup now accepts explicit user play intent and coordinates first playback with player readiness, with safer muted-first fallback for non-user-initiated starts.
- **Fixed:** Video modal playback-status chip no longer sticks on `Paused`; state now tracks the active media element even when player internals swap the underlying `<video>` node.
- **Fixed:** Timeline preview WebVTT cues now emit path-based sprite URLs instead of host-bound absolute URLs, so previews remain functional behind reverse proxies and non-default host headers.
- **Added:** E2E guard in `tests/e2e/test_video_player.py` to fail if playback is active while the status chip still renders the paused style.
- **Added:** Video modal now includes a dedicated share action that uses native share sheets when available and falls back to copying a deep link (`/events?event=<id>&video=1`) to clipboard.
- **Added:** Events page now supports video deep links via `?event=<frigate_event>&video=1`, opening the video modal directly.
- **Fixed:** Deferred timeline-preview activation now updates the active Plyr instance in place instead of recreating the player, preventing interaction-triggered fallback to native controls.
- **Added:** Events page now supports share-token deep links via `?event=<frigate_event>&video=1&share=<token>`, including direct modal open and token-aware playback URLs.
- **Added:** Owner-only expiring video-share API endpoints (`POST /api/video-share`, `GET /api/video-share/{event_id}`) backed by hashed tokens and expiry checks.
- **Added:** Owner share-link management APIs (`GET /api/video-share/{event_id}/links`, `PATCH /api/video-share/{event_id}/links/{link_id}`, `POST /api/video-share/{event_id}/links/{link_id}/revoke`) for active-link lifecycle control.
- **Changed:** Video-share creation now has explicit anti-abuse rate limits (`10/minute;60/hour`) and emits structured share-audit logs for create/update/revoke actions.
- **Changed:** Maintenance cleanup now purges expired/revoked video-share links on the scheduled cleanup cycle.
- **Added:** Video modal now includes an owner share-management panel to create links with TTL/watermark presets, list active links, and revoke/update links in place.
- **Added:** Backend proxy tests now cover share-link create/list/update/revoke endpoint behavior.
- **Added:** Shared video playback now renders a watermark label/expiry context in the modal and disables direct clip downloads for shared-link sessions.
- **Added:** Events now include a grouped day timeline strip with keyboard navigation (`[`, `]`, `0`) for faster time-based browsing.
- **Fixed:** Notification Center no longer emits noisy per-video "Timeline previews enabled" updates when opening clips.
- **Fixed:** Event processor error logging now captures event ID deterministically without `locals()` fallback hacks.
- **Changed:** CSP policy now removes `script-src 'unsafe-inline'` and adds `object-src 'none'`/`base-uri 'self'` hardening.
- **Changed:** Remaining hardcoded UI copy in key components (header/sidebar/video modal/toasts/top visitors/mobile shell) has been routed through i18n keys/defaults.

- **Added:** Video modal clip download action (`download=1`) with backend enforcement that allows owners always and guests only when explicitly enabled.
- **Added:** New public-access setting to control guest clip downloads (UI + API + auth status propagation): `public_access_allow_clip_downloads` / `PUBLIC_ACCESS__ALLOW_CLIP_DOWNLOADS`.
- **Changed:** Public-access settings now include an explicit “Allow clip downloads” toggle for guest users.
- **Changed:** Troubleshooting and setup docs now include step-by-step non-root permission remediation with exact `PUID`/`PGID`, compose snippets, and verification commands.
- **Changed:** Video playback UI migrated to Plyr for a more compact, familiar control surface with robust keyboard support and cleaner modal behavior.
- **Added:** Server-generated timeline preview thumbnails (sprite + WebVTT) via new media proxy endpoints:
  - `GET /api/frigate/{event_id}/clip-thumbnails.vtt`
  - `GET /api/frigate/{event_id}/clip-thumbnails.jpg`
- **Changed:** Timeline preview generation now uses the backend media-cache lifecycle (retention, orphan cleanup, empty-file cleanup, and cache stats integration).
- **Changed:** Timeline previews are now explicitly disabled when media cache is disabled (backend returns `503`; UI shows a clear disabled state).
- **Added:** Video modal now shows an indeterminate progress-bar notification while timeline previews are being checked/generated.
- **Added:** Prometheus metrics for timeline preview request outcomes and generation duration.
- **Changed:** Video player E2E coverage now validates Plyr controls, close button visibility, explicit preview-state messaging, and hover-preview rendering when preview tracks are available.
- **Fixed:** Video modal initialization watchdog no longer uses reactive timer state, preventing Svelte `effect_update_depth_exceeded` loops and full-UI hangs when opening playback.
- **Fixed:** Video player initialization now waits for the bound `<video>` element and uses bounded probe timeouts so modal startup cannot stall indefinitely on media probe requests.
- **Fixed:** Video player now initializes Plyr immediately after clip availability checks and probes preview thumbnails asynchronously, preventing controls from stalling while preview assets are generated.
- **Fixed:** Explorer and Leaderboard now surface backend load failures instead of silently rendering empty views, and leaderboard fetches the table and timeline independently (so one failing request does not blank the whole page).
- **Changed:** Release builds now derive `APP_VERSION` from the git tag and avoid embedding tag names as “branch” identifiers, preventing malformed version strings in telemetry and `/api/version`.
- **Changed:** Backend startup now logs explicit lifecycle phases with timing and marks non-fatal startup failures as `startup_warnings`.
- **Added:** New readiness endpoint `GET /ready` for orchestration health checks; returns `503` with details when startup is not ready.
- **Changed:** Health endpoint `GET /health` now includes `startup_warnings` and reports `degraded` when startup had non-fatal phase failures.
- **Changed:** Classifier/event-processor initialization is now deferred to runtime startup (not module import), improving startup failure attribution and resilience.
- **Fixed:** Leaderboard weather/temperature/wind/precip controls now remain visible even when overlay data is unavailable; controls are disabled with explicit hints (no weather data yet vs range limitation).
- **Added:** Video modal now includes hover timeline previews (sprite + WebVTT) when preview assets are available.
- **Changed:** Video modal now supports compact Plyr controls, keyboard seek/play shortcuts, and clearer preview-state messaging.
- **Changed:** Video modal bottom-bar now uses icon-only controls for preview status and clip download (with accessible labels/tooltips).
- **Fixed:** Video modal now attaches deferred timeline previews when playback pauses/ends instead of leaving preview state deferred indefinitely.
- **Added:** Timeline preview generation/availability now appears in Notification Center as process/update events for owner sessions.
- **Changed:** Video modal shortcut hint now uses compact keyboard/icon chips instead of plain text.
- **Fixed:** Video modal close button no longer overlays playback controls/content on mobile; close action is now in the modal header.
- **Changed:** Video modal bottom-bar chips and action icons now use larger touch targets and improved mobile spacing.
- **Fixed:** Video modal mobile action buttons (preview/download) now remain clearly visible with explicit labels and consistent icon sizing.
- **Changed:** Video modal keyboard shortcut hint now uses simpler text (mobile-friendly) instead of dense icon chips.
- **Changed:** Video modal now shows a touch-device-only timeline preview hint when previews are enabled, clarifying scrub behavior on mobile.
- **Changed:** Notification Center now includes source metadata, supports click-through deep links to relevant pages, and uses stronger dedupe/throttle logic for noisy SSE-driven updates.
- **Added:** Notification lifecycle hardening for owner sessions: stale in-progress items are auto-settled, SSE disconnect warnings are surfaced, and startup health/media-cache checks can raise actionable system notifications.
- **Changed:** Events page now supports `?event=<frigate_event>` deep links, allowing notification click-through to open the matching detection modal when present in the current result set.
- **Added:** Settings updates now broadcast a `settings_updated` SSE event so owner sessions receive real-time notification updates after configuration changes.
- **Changed:** Backend startup/shutdown CI smoke test now verifies `/health` and `/ready` responses under real lifespan startup.
- **Changed:** CI now runs a sampled Alembic upgrade-path matrix (multiple historical revisions → head), with SQLite integrity/FK checks and app-level `init_db()` validation on each path.

## [2.7.9] - 2026-02-08

- **Fixed:** Detection modal “Frame Grid” (reclassification/video analysis overlay) now scrolls so action buttons aren’t cut off on smaller viewports.
- **Fixed:** Settings “Send Test Notification” now calls Telegram and Pushover notification helpers with the correct argument order (prevents Telegram confidence parsing crash).
- **Changed:** Email notifications now use the configured UI font theme for their HTML templates (email clients may fall back to system fonts).
- **Changed:** Overscroll background and PWA/mobile browser chrome (`theme-color`) now track the active theme (light/dark/high-contrast).
- **Fixed:** Settings route now prompts for login and blocks rendering for unauthenticated users when Public Access is enabled (prevents guests directly navigating to `/settings` and generating noisy 403s).
- **Fixed:** Leaderboard ranking now defaults to **Total** (all-time), and “Unknown Bird” can be toggled on/off from the leaderboard table.
- **Fixed:** Leaderboard “Detections over time” chart now reacts to the Day/Week/Month selection (bucketed timeline), and shows an explicit range/grouping label (with optional weather overlays when location data is available).
- **Fixed:** Leaderboard chart weather-unit labels and species summary source attribution labels are now localized.
- **Fixed:** Leaderboard “All Species” summary now shows explicit date ranges for the 7-day and 30-day totals.
- **Fixed:** Traditional SMTP email now uses STARTTLS on port 587 when “TLS/STARTTLS” is enabled (and implicit TLS on 465).
- **Fixed:** Telegram notifications now truncate long bodies to respect Telegram length limits, and disable link previews in the text-only path.
- **Changed:** Email OAuth (Gmail/Outlook) connect/refresh logic hardened for SMTP XOAUTH2 flows (still needs end-to-end testing).
- **Changed:** Renamed the font picker “Default” label to “Modern” (Classic remains the actual default).
- **Changed:** Added `INTEGRATION_TESTING.md` and moved `ISSUES.md` to the repo root to make untested integrations and testing requests easier to find.
- **Fixed:** Home Assistant integration options flow no longer crashes on newer Home Assistant versions (prevents “Config flow could not be loaded: 500”).
- **Security:** Removed hardcoded MQTT credentials from a debugging script.
- **Changed:** Marked Email OAuth (Gmail/Outlook), Telegram Bot API, and iNaturalist submission flows as “needs testing” in `ISSUES.md`.

## [2.7.8] - 2026-02-07

- **Changed:** Default AI analysis and conversation prompt templates now prefer short paragraphs (instead of bullet-only formatting) for a more natural “field note” style.
- **Fixed:** PWA service worker updates now auto-apply; the “Update available” toast no longer appears on every refresh.
- **Fixed:** Backend tests no longer hang in this environment by replacing FastAPI `TestClient` usage with direct ASGI (`httpx.ASGITransport`) clients.
- **Fixed:** Regenerating AI analysis now clears the persisted AI conversation history for that detection (and the UI warns about this behavior).
- **Changed:** Hardened multiple Alembic migrations to be SQLite-safe and idempotent (guarded table/index/column operations and safer downgrades).
- **Changed:** AI surfaces in Detection Details modal refined in dark mode for a less stark, more cohesive look.

## [2.7.7] - 2026-02-07

- **Added:** AI conversation threads per detection with persisted history.
- **Added:** PWA service worker for offline caching and installability.
- **Added:** PWA update notifications and refresh prompt.
- **Added:** LLM connection test endpoint and Settings UI action for validating API keys.
- **Added:** Telemetry transparency details in Settings (installation ID, platform, flags, frequency).
- **Changed:** EventProcessor notification flow decomposed into a dedicated orchestrator.
- **Added:** Composite index on detections (`camera_name`, `detection_time`) for faster queries.
- **Changed:** AI analysis rendering now uses a cleaner markdown layout and improved dark-mode contrast.
- **Changed:** Settings panels now align cards to consistent heights and widths.
- **Changed:** Settings tooltips and aria-labels are fully localized.
- **Changed:** Default font theme is now Classic.
- **Fixed:** AI analysis text now renders brighter in dark mode and avoids over-eager list formatting.
- **Fixed:** Detection modal AI analysis panel now boosts dark-mode contrast for headings, body text, and code blocks.
- **Fixed:** Notification settings cards now size per row instead of matching the tallest card on the page.
- **Fixed:** Integration and authentication settings cards now size per row instead of matching the tallest card on the page.
- **Fixed:** AI analysis markdown now correctly applies dark-mode text colors for injected content.
- **Changed:** AI analysis markdown now promotes uppercase section lines to headings and restores dark-mode input contrast for follow-up questions.
- **Changed:** AI markdown now uses a unified Markdown parser, and prompt templates are configurable from Settings → Debug.
- **Added:** Localized prompt templates with selectable styles and a reset option in Settings → Debug.
- **Fixed:** CI errors by adding markdown-it typings and associating prompt editor labels with inputs.
- **Fixed:** Normalized AI markdown formatting for headings and bullet lists across analysis and conversation views.
- **Changed:** Unified AI analysis and conversation surfaces for consistent typography and contrast in light/dark modes.
- **Fixed:** Detection modal AI text now uses bright dark-mode colors and tighter heading/paragraph spacing.
- **Changed:** Expanded AI markdown styling coverage (lists, quotes, code blocks, tables, links) for light/dark modes.
- **Fixed:** AI conversation markdown now inherits panel colors correctly in dark mode and uses tighter heading/list spacing.
- **Changed:** Security reporting now accepts public GitHub issues for vulnerability reports.
- **Added:** Debug-only AI diagnostics panel in the detection modal for collecting markdown/theme contrast details.
- **Fixed:** AI markdown dark-mode styles now apply even when the modal is outside the global `.dark` tree.
- **Added:** AI diagnostics panel now supports copying raw AI content and prompt templates.
- **Added:** AI diagnostics panel can copy a full diagnostics bundle in one click.
- **Changed:** AI markdown styling now uses a dedicated surface class for stronger specificity in all themes.
- **Added:** Debug setting to toggle the AI diagnostics clipboard button on detection modals.

## [2.7.6] - 2026-02-06

- **Added:** First-run language picker with persisted preference.
- **Changed:** First-run setup, telemetry banner, and eBird sections in detection/species modals now use i18n keys.
- **Changed:** Settings tab labels fully localized (including Enrichment).

## [2.7.5] - 2026-02-04

- **Fixed:** Authenticated media (snapshots/clips/thumbnails) now include query tokens so owner access is honored even when public access limits are enabled.
- **Added:** Public access settings now include a separate media history window (snapshots/clips) from the detections list.
- **Fixed:** eBird nearby sightings now render even when species code resolution fails (warning no longer suppresses results).
- **Added:** Configurable date formats (US/UK/JP-CN) with consistent formatting across the UI.
- **Added:** Detection details now display the detection/event ID.
- **Added:** Range map zoom controls in the species detail view.
- **Changed:** Range map panel grows taller when eBird is disabled.
- **Fixed:** Species cards now respect enrichment summary/seasonality settings and avoid fetching disabled sources.
- **Fixed:** Species card labels and empty summary messaging now use localized translations.
- **Changed:** Enrichment sources are now automatic: eBird API key enables eBird-first enrichment with iNaturalist seasonality fallback; without a key, Wikipedia + iNaturalist are used.
- **Changed:** Enrichment settings UI is now read-only and reflects the effective source selection.
- **Fixed:** Added missing seasonality labels for species detail translations across locales.
- **Added:** Species detail modal now includes a GBIF-based global range map under seasonality.
- **Fixed:** Detection details now distinguish between confirmed audio matches and merely detected audio.
- **Fixed:** Detection cards and hero badge now distinguish audio detected vs confirmed.
- **Changed:** Range map now defaults to a wider zoom and includes interaction hints.
- **Fixed:** eBird usage now respects the integration toggle; disabled eBird no longer drives enrichments.
- **Changed:** Species detail activity charts now match the modal card styling for a more consistent look.
- **Changed:** Refined UI cohesion with unified navigation, button, and form-control styling.
- **Changed:** Refined Species Detail modal styling for consistent cards, headers, and recent sightings layout.
- **Changed:** Events species filter now uses taxonomic normalization and respects naming preferences.
- **Added:** Data settings now include cleanup actions for detections missing clips or snapshots.
- **Added:** Detection cards now show classification source (manual, video, snapshot).
- **Changed:** Media purge endpoints guard against Frigate outages and disabled clips.
- **Added:** Events page now includes a legend for classification source badges.
- **Changed:** eBird integration docs now recommend enabling eBird and clarify enrichment behavior.
- **Added:** Appearance settings now include a font switcher with multiple typography presets.
- **Fixed:** Mobile navigation now always uses the vertical layout for reliable menu access.
- **Changed:** Appearance settings now clarify that font changes apply immediately.
- **Fixed:** Font switcher now consistently applies across the UI.
- **Added:** Appearance settings now show language coverage hints for each font preset.

## [2.7.4] - 2026-02-03

- **Added:** eBird integration as a primary enrichment source for Species Info and Taxonomy (Common Names).
- **Changed:** Taxonomy lookup now respects the configured "Taxonomy Source" in settings. If set to eBird, the system prefers eBird common names (e.g., "Eurasian Blackbird") while still maintaining iNaturalist links for seasonality data.
- **Fixed:** eBird CSV export now fully complies with the "eBird Record Format (Extended)" specification (19 columns), ensuring successful imports without "Unknown species" or "Invalid date" errors.
- **Fixed:** eBird CSV export now uses the database's normalized `common_name`, resolving import mismatches (e.g., matching "Turdus merula" to "Eurasian Blackbird").
- **Changed:** UI Enrichment Settings now include eBird as a valid source for Summary and Taxonomy.
- **Changed:** Source attribution pills in detection details now always reflect the actual source of the displayed information.
- **Fixed:** Added a fallback note in Enrichment Settings to clarify that eBird taxonomy falls back to iNaturalist for missing IDs.

## [2.7.3] - 2026-02-03

- **Fixed:** Restored `taxa_id` lookup flow to ensure seasonality and localized names load when taxonomy cache entries exist or recent detections provide the ID.
- **Fixed:** Filled missing Detection settings translation keys across all supported locales.
- **Fixed:** Localized retention duration labels instead of relying on hardcoded language checks.
- **Fixed:** Added a generic localized fallback for test email failures.
- **Fixed:** Resolved eBird API 400 error caused by invalid `genus` category and added backend error handling for eBird service failures.
- **Fixed:** Expanded Wikipedia bird validation to support higher taxonomic ranks (Family, Genus, Order) and multiple languages (DE, FR, ES, IT, NL, PT, PL, RU).
- **Fixed:** Improved UI error states for eBird sightings in species and detection modals.
- **Fixed:** Aligned eBird CSV export with the standard 16-column Record Format (Extended) and removed the header row to prevent import parsing errors.

## [2.7.2] - 2026-02-03

- **Fixed:** Resolved issue where enrichments (eBird sightings, iNaturalist seasonality) were hidden in guest mode due to missing configuration state and restricted endpoints.
- **Added:** Public configuration state is now synchronized to guests via the auth status endpoint, enabling correct localized naming and feature toggles without requiring owner login.
- **Changed:** eBird taxonomic lookups now include Genus, Spuh, Slash, and ISSF categories, enabling lookups for broader groups like "Siskins and New World Goldfinches" (genus `Spinus`).
- **Changed:** eBird resolution now automatically falls back to scientific names if common name lookups fail.
- **Fixed:** Resolved issue where Seasonality chart would not appear in modals due to missing `taxa_id` in some API responses.
- **Added:** Comprehensive translation sync across all 9 supported languages, ensuring all settings panels (Data, Integrations, Enrichment) are fully localized.
- **Fixed:** Corrected multiple TypeScript and syntax issues in the frontend, resulting in a clean `npm run check`.
- **Fixed:** Accessibility live announcements now respect user settings even in guest mode.
- **Fixed:** Resolved JSON syntax error in German locale file (`de.json`).
- **Fixed:** Added missing `AuthStatusResponse` type handling in frontend API service.

## [2.7.1] - 2026-02-02

- **Added:** New dedicated Enrichment tab in Settings for centralizing all species data source configurations.
- **Added:** Interactive Map visualization for eBird sightings in species and detection modals (user location hidden in guest mode).
- **Changed:** Map visualization in guest mode now centers on a random sighting rather than the geometric center to prevent location inference.
- **Added:** eBird Notable Nearby sightings now include species thumbnails powered by iNaturalist.
- **Added:** Local Seasonality chart in Species Details (replacing Notable Nearby), showing monthly observation frequency from iNaturalist.
- **Changed:** Dashboard "Top Visitor" stat card now has a cleaner layout without the numeric visit count.
- **Fixed:** Resolved issue where Seasonality chart would appear blank due to missing taxonomy ID.
- **Added:** Expanded telemetry collection to include feature usage (notifications, integrations, enrichment settings) for better development insights.
- **Changed:** Refined Species Info, Recent Sightings, and Notable Nearby sections in Detection and Species modals with a new structured "beautiful" card-based layout.
- **Fixed:** Resolved mobile scrollability issue in the Detection Details pane.
- **Fixed:** Critical iNaturalist token expiration bug by implementing automatic refresh logic.
- **Fixed:** Multiple TypeScript and accessibility issues across frontend components, resulting in a clean build check.
- **Added:** Visual headers and icons for all enrichment sources (Wikipedia, eBird, iNaturalist) in modals.
- **Changed:** Centralized enrichment provider selection logic to ensure consistent data presentation across the UI.

## [2.7.0] - 2026-02-01

- **Added:** Notification Center now separates ongoing actions with pinned progress bars for long-running jobs.
- **Added:** Notification Center expand button opens a full notifications page.
- **Added:** Camera selection now includes a snapshot preview in Connection settings (auto-refreshing).
- **Fixed:** iNaturalist settings now correctly mark the Settings page dirty so changes can be saved.
- **Fixed:** Common "Show/Hide" labels now translate correctly in detection detail expanders.
- **Fixed:** Background tasks now log unhandled exceptions instead of failing silently.
- **Added:** Global exception handler now logs unhandled 500s with structured context.
- **Fixed:** Camera preview now uses a backend proxy (avoids CSP/mixed-content issues and supports auth).
- **Changed:** Database reset now pauses ingestion and cancels long-running jobs for a clean slate.
- **Fixed:** Notification Center popout aligns correctly in horizontal navigation and uses stronger shadows.
- **Changed:** Camera preview is now an accordion toggle (mobile-friendly, no popout clipping).
- **Fixed:** Camera preview works with unauthenticated Frigate endpoints and owner-auth mode.
- **Fixed:** Settings updates no longer overwrite unrelated fields on partial updates.
- **Added:** Auto video classification queue now has a safety cap with cleanup to prevent unbounded growth.
- **Changed:** EventProcessor flow refactored for clearer, more robust handling.
- **Added:** Leaderboard chart AI analysis with persisted insights and rerun support.
- **Changed:** AI analysis responses now respect the configured UI language.
- **Changed:** Leaderboard AI analysis always includes all weather overlays for richer insights.
- **Changed:** Leaderboard AI analysis now includes sunrise/sunset ranges in the prompt and chart capture.
- **Fixed:** Leaderboard chart analysis now correctly passes PNG mime types for Claude.
- **Fixed:** ApexCharts subtitle no longer throws errors when analysis banners toggle.
- **Changed:** Added render delays to ensure all chart overlays are captured before AI analysis.
- **Fixed:** Camera list now fills the available height in Connection settings.

## [2.6.8] - 2026-01-31

- **Changed:** Dashboard summary stats now use a rolling last-24-hours window for detections, species, top visitor, and audio confirmations.
- **Added:** Top Visitor stat now uses species thumbnail imagery (iNaturalist/Wikipedia) when available.
- **Changed:** Detection cards now show compact weather icons; audio context and detailed weather expanders now live in the detection details panel.
- **Changed:** Audio badges now only show when audio confirms the visual detection.
- **Added:** Audio detections are now persisted in the database so audio context survives in-memory buffer expiry.
- **Added:** Detection details now include expandable weather summaries (wind, cloud cover, precipitation).
- **Added:** Weather backfill action in Settings → Data to populate missing weather fields for historical detections.
- **Added:** Detections over time chart now shows subtle AM/PM rain/snow bands per day with a small legend, plus a temperature line series.
- **Added:** Detections over time chart now supports toggling weather bands/temperature/wind, shows average wind speed, and displays sunrise/sunset ranges.
- **Added:** Detections over time chart now supports a precipitation toggle with mm values.
- **Changed:** Adjusted precipitation chart styling and removed the native chart legend to use the custom legend.
- **Fixed:** Unknown Bird modal now correctly loads aggregated stats even when the underlying label is background/unknown.
- **Fixed:** Species detail modal close buttons now use explicit click handlers to avoid stuck modals.
- **Added:** Backfill jobs now run in the background with progress tracking so you can navigate away and return safely.
- **Added:** iNaturalist submission panel can be previewed without OAuth by enabling preview mode.
- **Fixed:** Test email failures now surface readable error feedback instead of an unhandled promise rejection.
- **Fixed:** Unknown Bird species modal now shows reclassification actions and a link to review detections in Explorer instead of a blank panel.
- **Changed:** Notifications now require a confirmed snapshot (confidence threshold or audio-confirmed) or confirmed video result before sending.
- **Fixed:** Email notifications now include Date/Message-ID headers and toned-down HTML sizing to reduce spam flags.
- **Added:** iNaturalist submission integration (owner-reviewed), with OAuth settings UI, connection flow, and detection-detail submission panel.
- **Added:** iNaturalist integration documentation and About page feature entry (marked untested pending App Owner credentials).
- **Fixed:** Leaderboard weather overlay removed wind/cloud bands; temperature plotted alongside detections for clarity.
- **Added:** Notification Center bell with persistent detection, reclassification, and backfill status updates.
- **Added:** Backfill async runs now broadcast start/progress/completion events for real-time UI updates.
- **Fixed:** Settings updates no longer overwrite existing secrets when placeholders or empty values are sent.
- **Changed:** Telegram notifications now use HTML escaping to prevent Markdown injection.
- **Changed:** Notification status icon now uses a chat bubble to avoid confusion with the Notification Center bell.
- **Added:** Reclassification progress now updates a pinned notification while batch analysis runs.
- **Changed:** Notifications settings now use a mode selector (Final-only / Standard / Realtime / Silent) with advanced overrides.
- **Added:** Notification mode is now stored in settings and respected by the backend dispatcher.
- **Added:** Optional Debug tab in Settings (gated by config) with iNaturalist preview toggle.

## [2.6.7] - 2026-01-29

- **Fixed:** Refined Audio/Video correlation logic: Audio detections can no longer "upgrade" the species name of a visual detection. Audio is now strictly for verification and metadata ("also heard").
- **Fixed:** High-confidence Video Analysis results now intelligently override the primary species identification and score if they provide a better match than the initial snapshot.
- **Fixed:** Automated re-evaluation of audio confirmation badges when video analysis corrects or updates a species identification.
- **Added:** Application versioning now includes the current git branch name (e.g., `2.6.7-dev+abc1234`) across the UI, Backend, and Telemetry.
- **Added:** Nginx Reverse Proxy guide updated with dynamic DNS resolution (resolver) to prevent "System Offline" (502) errors when container IPs change.
- **Changed:** Removed all references to the defunct generic wildlife classifier from documentation, the About page, and architectural diagrams.
- **Changed:** Standardized project documentation tone to use first-person singular ("I/me/my") throughout all Markdown files.
- **Fixed:** Resolved "System Offline" errors caused by stale DNS cache in Nginx Proxy Manager.
- **Fixed:** Resolved multiple TypeScript and Svelte compilation errors across settings components.
- **Fixed:** Corrected i18n interpolation usage and aria-label type mismatches in UI components.
- **Fixed:** Improved `onMount` async handling in `App.svelte` to prevent type mismatches.
- **Fixed:** Updated `Settings` interface to include missing notification and cooldown properties.
- **Added:** New `Reverse Proxy Configuration Guide` with detailed Cloudflare Tunnel and Nginx Proxy Manager examples.
- **Added:** Standardized trusted proxy configuration to automatically support RFC1918 private subnets (Docker/K8s) by default.
- **Added:** Module declaration for `svelte-apexcharts` to fix missing type definitions.
- **Fixed:** Enforced guest access checks for Frigate media proxies to prevent access to hidden or out-of-range events.
- **Fixed:** Added guest rate limiting to classifier status/label endpoints.
- **Fixed:** Added security headers to frontend Nginx responses.
- **Fixed:** Updated CSP to allow Cloudflare Insights script and beacon endpoints.
- **Fixed:** Allowed external image hosts in frontend CSP to prevent leaderboard thumbnail blocking.
- **Changed:** Disabled frontend production sourcemaps by default.
- **Fixed:** Added FastAPI request args to rate-limited classifier endpoints to satisfy SlowAPI.
- **Fixed:** Allowed media proxy access checks to fall back gracefully when the detections table is unavailable (test DB).
- **Changed:** Updated language utility tests to recognize Portuguese as supported.
- **Added:** Portuguese, Russian, and Italian UI translations.
- **Added:** Playwright-based console capture and Lighthouse runner scripts for external audits.
- **Added:** Leaderboard image inspection script for troubleshooting missing thumbnails.
- **Fixed:** Mark stale video analysis tasks as failed and added a timeout to prevent indefinite "in progress" states.
- **Changed:** Render AI naturalist analysis as paragraphs instead of bullet lists.
- **Fixed:** Persist deep video analysis label/score on manual reclassification so the UI shows the species.
- **Fixed:** Added missing language options to the header language selector.

## [2.6.6] - 2026-01-25

- **Added:** Standardized AI Naturalist responses to structured Markdown headings (`Appearance`, `Behavior`, `Naturalist Note`, `Seasonal Context`).
- **Added:** AI analysis can prefer clip frames (`use_clip`, `frame_count`) and falls back to snapshots.
- **Added:** Leaderboard hero now shows species blurb and “Read more” link (Wikipedia/iNaturalist).
- **Added:** Guest mode documentation in README and docs, plus About page feature entry.
- **Added:** BirdNET status exposed to guests so the Recent Audio panel can show in public view.
- **Changed:** Leaderboard chart now uses fixed dimensions to avoid NaN sizing/overlap issues.
- **Fixed:** `docker-compose.dev.yml` restored and aligned with prod/base configuration.
- **Fixed:** Added missing error boundary translation keys across non-English locales.
- **Fixed:** Removed stray `common.edit` key from Chinese locale.

## [2.6.5] - 2026-01-24

- **Changed:** Version bump to 2.6.5.
# 2.8.5

- Fixed Explorer manual-tag species search so alias-style labels like `Great tit`, `Great tit (Parus major)`, and `Parus major (Great tit)` collapse to a single canonical selectable species entry instead of showing duplicates.
- Added bulk manual tagging in the Explorer with multi-select support and a shared backend bulk-tag endpoint that reuses the existing taxonomy/audio/manual-feedback flow.
