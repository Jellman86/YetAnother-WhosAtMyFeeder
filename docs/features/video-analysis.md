# Deep Video Analysis

**Deep Video Analysis** samples multiple frames from a clip and checks whether their
identifications agree. It can provide clearer evidence when a snapshot is blurred or the bird
is partly hidden. If neither the video nor the snapshot fallback provides sufficient evidence,
YA-WAMF keeps the existing identification.

## Check a photograph and count the birds

Video identification, the displayed photograph and additional birds in a capture are separate
outcomes. A completed species analysis does not prove that a suitable new photograph was found.

- **Best available event snapshots** in **Settings → Storage & upkeep → Snapshot quality** controls automatic
  photo work. Owner-selected photos and explicit species corrections remain protected.
- **Automatically find additional birds** in that section is off by default, including on
  upgrade. Normal identification and target-photo selection still work when it is off.
- **Find more birds** scans one retained whole frame. **Scan again** repeats a scan without changing
  the chosen photo or the capture's primary identification, and keeps corrections and exclusions.
  An empty retry preserves earlier counted-bird records.
  When the record cannot scan a photograph for a reason that holds (no whole frame was kept, no
  crop detector is installed, or another frame of the capture is being scanned or has been
  reviewed), **Find more birds** is listed under **More actions** with that reason instead of
  under the photograph.
- When a large detector box encloses several smaller regions, those regions might
  be separate birds or parts of one bird. The scan reports that it could not
  distinguish them and keeps existing findings. This is not a zero count; try
  another retained whole frame. Species confidence alone cannot resolve the count
  because a crop can include a nearby bird.
- With the RF-DETR Nano bird finder, a scan counts only boxes the finder is confident about.
  Weaker boxes that may be a bird, part of a counted bird or a feeder fixture are not counted.
  The result then reads **At least N birds confirmed**, and **Show the areas that were not
  counted** lists each one with a preview, its box outlined, and the reason. With YOLOX-Tiny, which scores most feeder birds too low for this, the
  scan counts every usable box as before and says **Birds found in this frame**.
- The scan reports queued and running states separately, then **find**, **name**, **count** and
  **save** progress. A waiting scan shows how many scans are ahead; a running button says
  **Scanning…**. A failed scan is distinct from a photo that has never been scanned.
- **Regenerate snapshots and recount birds** rebuilds available photo choices and checks their
  birds again. A failed or empty generation keeps saved choices. **Needs your call** offers the
  species picker and **Skip for now** when a person is needed.

See [Explorer and reviewing visits](explorer.md) for the viewing and correction workflow.

## How it works

YA-WAMF waits briefly for Frigate to finish a new clip. It prefers a usable cached full
clip, then a partial recording, then an event clip, before asking Frigate for media. Missing
video has bounded retries and a snapshot fallback. A shorter, decodable clip remains useful evidence.

The default is **15 frames**, configurable with **Video frames** under **Settings → Identifying
birds → More options → Frigate and video**. Each sampled moment can
provide a full-frame view, a timestamp-aligned Frigate crop and detector crops. Those are alternate
views of one moment, not extra votes. A result needs repeated confident support; reliable tracked
geometry and repeated evidence for the event's bird take priority over another bird in the scene.
Unresolved source disagreement causes abstention.

The first saved classification or an explicit owner species choice can guide target selection,
but cannot force a result without video support. A borrowed Frigate sublabel is not an independent
model prediction. Old visits without preserved initial evidence still use available geometry and
consensus; YA-WAMF does not invent their original classification.

**Score again** requests a model decision. It does not turn the output into a human species choice
or erase the record of one you made. If you had named the bird and the model now names another, the
visit carries the model's name and is no longer **Owner confirmed**; if the model agrees with you,
your confirmation stands. A below-threshold or abstaining run tries the retained snapshot; if
neither route qualifies, it keeps the identification and reports **No confident result**.

When the retained photo is a whole frame from the photo search, an automatic snapshot fallback
reads it only if the visit's bird crops do not contradict it. If the crops name species and none of
them is the whole frame's species, YA-WAMF keeps the existing identification, its score and its
recorded input, and reports **No confident result**. Every crop counts, including crops too faint
to be offered as the photo. The owner diagnostics history (`backend_diagnostics.events` in
`GET /api/diagnostics/bundle`) records it as `snapshot_whole_frame_disputed_by_crops`, with the crop
species. An owner-requested **Score again**
is still applied, and so is the manual species picker.

### Correcting a name read from a whole frame

The photo search classifies crops of the bird from several moments of the visit. Crops that agree
on one species can improve the score of the current name, or name a bird recorded as Unknown. They
can replace a different known name in one case only: the name was read from a single uncropped
whole frame, such as a recording frame used when Frigate kept no snapshot. On a distant camera the
bird fills little of that frame, which is the misreading the crops correct. A replacement needs
all of the following:

- at least two crop moments at least 250 ms apart naming the species, with a median and best score
  at or above the model's recommended threshold (never below 0.60), and no close second species;
- the visit is not hidden, has no manual tag and has no species chosen by you;
- a species that is not Unknown, blocked or outside the range list, and a score at or above the
  current one.

A name from a crop, from video analysis, from a Frigate sublabel or from you is never replaced this
way. The new name records the crop source and how many moments support it, and the first
classification stays on record. The change reaches open pages like any automatic reclassification.
It sends no new alert, and BirdWeather is not sent a second sighting. Counts and eBird exports
follow the new name.

If you hide the visit, tag it or choose its species while the photo search is running, or a newer
identification arrives, the correction is not saved. The final write checks again rather than
relying on what was read at the start.

The photo is chosen after the name is settled, so a renamed visit's photo is chosen for the new
species. If no crop of that species qualifies as a photo, the earlier photo stays.

When every crop disputes a whole-frame name but the name is not corrected, for example because the
crops come from a single moment or agree too weakly, that name does not decide the photo. The photo
is chosen as it would be for an unnamed visit, so it may show what the crops saw while the old name
stays. That disagreement is a cue to check the visit and choose its species. It does not happen
when the crops' species is one YA-WAMF would never assign: blocked, outside the range list, Unknown
or not a bird. Then the earlier photo choice stays. It also does not happen for a hidden, tagged
or owner-chosen visit.

### Photograph progress

Photo work can reuse the winning decoded frame to avoid decoding it again. Invalid or unavailable
reusable data falls back to decoding. The job says **Updating photograph** while that work finishes,
and completion waits for its outcome. Owner photo choices, corrections, hidden/blocked visits and
storage eviction are checked before a replacement is saved.

## Running an Analysis

Open a detection, choose **More actions**, then **Score again**. The record also carries **Confirm
<species>** and **Pick a different species** for correcting an identification by hand, **Change
the common name** under **More actions** for the name shown, and **Ask the AI naturalist** for the
behavioural note. When an event clip or fetched full
clip is available, YA-WAMF performs temporal video analysis; it does not replace that explicit video run
with a faster snapshot-only result. If the video is unavailable, cannot form a safe consensus, or
only produces a below-threshold candidate, it explains the downgrade and uses the best cached or
Frigate snapshot as a fallback.

The action is admitted to the same bounded queue as live and maintenance video work, returns
immediately, and deduplicates by event. **Notifications → Jobs** is authoritative for queued/running progress.
Temporal inference always runs in a supervised subprocess; cancellation or a hard timeout
terminates that worker, so native OpenVINO/ONNX work cannot continue invisibly after the request
ends.

A replaced worker returns unfinished work to the queue for at most two retries. Queued work waits
for the replacement; exhausted retries fail visibly. Check **Notifications → Jobs** and a fresh
[system snapshot](../troubleshooting/diagnostics.md#capture-current-evidence-for-a-report) when a
worker repeatedly restarts.

This source selection is independent of stale Frigate metadata. If the detection says its event
clip is gone but YA-WAMF can still play a cached full clip, the **Score again** action uses
that recording. Completing a cached-video run also replaces any obsolete `event_not_found` status
with the result of the new attempt.

## Visual Feedback

A queued capture keeps its photograph and says **Video analysis queued**. When a worker has
started but frame progress has not arrived, the record says **Preparing video analysis**.
Neither state reports an estimated frame count or an execution device.

Once live frame progress arrives, a real-time **progress overlay** appears. It shows:

- How many frames have been processed so far
- The current leading species based on frames analyzed so far
- A progress bar counting toward the total frame count

Once complete, the detection card updates only when a result clears both temporal and promotion
rules. An unchanged outcome reports how many independent moments could vote, how many supported the
leading species, and how many matches were required. A snapshot downgrade remains visible;
exhaustion of both media routes is an unchanged result, while an unrecovered media/runtime fault is
an explicit failure.

### When the snapshot and the video disagree

When a video reading finishes, YA-WAMF compares it with the snapshot reading the capture was first
named from. The two are compared by catalogue species, so one bird spelled two ways by two models
still agrees. When they name different birds, the record shows both readings with their scores under
**Snapshot and video**, and says **Readings disagree**: look at the photo and the clip, then confirm
the name or pick a different species. While the record still carries the snapshot's name,
**Score again** requests another analysis. Once you have named the bird yourself, both readings
stay on the record as evidence and nothing asks for a look.

The name still follows the usual promotion rules above.
The app leaves the disagreement flag off when either reading has no catalogued bird, when a
different video name falls below the naming floor, when one model cannot name the other's species,
or when the first name was borrowed from Frigate's sub-label. The check runs when a clip produces a
result. Captures analysed before this check existed gain a comparison if a later clip run completes.

### Teaching initial identifications from clear video consensus

Deep video analysis records clear video consensus overturns in the feedback log automatically, and
applies them to future initial identifications for that camera and model when **Learn from my
corrections** is turned on under **Settings → Identifying birds**:

- **Clear consensus only**: at least three independent frames (250 ms or more apart), at least 75%
  of confident frames agreeing on the winning species, and a raw consensus median score at or above
  both 0.70 and your naming threshold. Abstentions, weak majorities, snapshot fallbacks, borrowed
  Frigate sub-labels, whole-view reads, and Unknown bird upgrades are never recorded.
- **Owner decisions always win**: video consensus is never recorded against a capture you already
  tagged or confirmed. If you later rename, confirm, reject, hide, or delete a capture (or a later
  reclassification changes or contradicts the result), its video-taught feedback entry is withdrawn
  automatically. Undoing a review decision restores the capture's prior feedback state cleanly.
- **Lower weight inside existing caps**: video-taught entries carry weight 0.35 compared with 1.0
  for your own corrections, share the same 30-day half-life and weighted 20-tag activation
  threshold, never oppose or outvote an owner correction for the same species, stay strictly below
  the existing score shift caps, and never feed back into video reranking itself.
- **Separate status and independent reset**: **Settings → Identifying birds** and **Runtime
  diagnostics** report your corrections and video consensus separately, and **Settings → Storage &
  upkeep → Delete data** lets you delete video learning, your corrections, or both on their own.

**Notifications → Jobs** includes automatic and maintenance video work, delayed media retries and
worker recovery. **Queued** means no worker has started yet. Use its **Open Health** link, then
**System snapshot**, to
[generate a fresh system snapshot](../troubleshooting/diagnostics.md#capture-current-evidence-for-a-report).
Missing recordings and temporary Frigate outages have bounded retries; they do not start endless
recovery loops.

### Waiting work and the backlog

The Jobs banner and the **Batch analysis** entry in Notifications show the same count of clips running
and queued, and the same progress. Progress counts from when your browser first saw the batch.
Work waiting to enter the queue is a separate count, and no progress bar is drawn while there is any,
because the total is not known yet.
The waiting count updates about once a minute. Under **Settings → Storage & upkeep → More
options**, the daily analysis pauses while **Auto video analysis** is off. You can still start
**Analyse all unknowns** yourself.

Waiting video jobs are saved with the capture and record who started them: automatic analysis,
your own **Score again** request, or **Analyse all unknowns**. On the first start after updating,
waiting jobs created by an older version are treated as automatic. If you have a batch in
progress, let it finish before updating or start it again for the remaining captures afterward.

- **New captures go ahead of older automatic work.** Your individual requests get priority, and
  automatic work runs newest capture first. The scheduler also gives long-waiting batch work a
  turn. When memory is full, an older automatic job or a batch job can move back to the database.
  If a notification was waiting on that job, it can use the photograph right away.
- **The backlog comes back a page at a time.** At startup and about once a minute, YA-WAMF tops
  up the memory queue to 200 from the database. Individual requests and batch jobs are restored
  first, then automatic work newest first. When the queue is already at or above 200, a waiting
  batch can take the place of one automatic job if no batch job is already scheduled.
- **Turning automatic analysis off stops automatic starts.** Work already running can finish.
  Waiting automatic jobs return to not analysed and can be started by hand or with
  **Analyse all unknowns**. Individual requests and batches you started on this version still run.
  Scheduled **Analyse all unknowns** runs require automatic video analysis to be on. They begin at
  the **Start time** in **Settings → Storage & upkeep → More options**, never because YA-WAMF restarted.
- **Automatic work expires after 24 hours.** A waiting automatic job whose capture is more than
  a day old goes back to not analysed. Older captures already waiting at upgrade follow the same
  rule. You can still start analysis by hand while Frigate has the clip.
- **Orphaned work is cleaned up while the queue is busy.** A waiting job on a hidden capture, or on
  one with no camera, is marked failed (`stale_timeout`) once it has not changed for the stale
  limit (15 minutes by default). Nothing a worker, the memory queue or a retry holds is touched.

A capture settled this way keeps the reason in its video error field: `auto_video_off` or
`auto_video_backlog_expired`. The owner diagnostics history (`GET /api/diagnostics/bundle`) records
each cleanup pass as `video_backlog_settled`, with the count for each reason.

## Settings

| Setting | Location | Description |
|---------|----------|-------------|
| **Video frames** | Settings → Identifying birds → More options → Frigate and video | Number of frames sampled per clip (default: 15). Higher values sample more of the clip but take longer and do not guarantee a better identification. |

Video-job concurrency follows `CLASSIFICATION__BACKGROUND_WORKER_COUNT` (one worker when
unset), with one clip per worker. The legacy `video_classification_max_concurrent` setting is
ignored. See [Jobs at once](../setup/configuration.md#jobs-at-once).

Live snapshot work takes priority over new video starts. The **Health** page reports queue
counts, waiting ages and active phases. `pending` counts the memory queue; `durable_backlog` counts
the jobs waiting in the database behind it. Queue relief and pressure counters describe scheduler
observations, not accelerator utilization or proof that a job succeeded; check its stored result.

## Requirements

A missing clip is a media-availability problem; it does not establish an inference failure. Check
the recording configuration on the specific camera, including after changing its power or network
connection. A working live stream or snapshots do not prove that Frigate recorded a clip.

- Enable recording and an FFmpeg `record` role on every analyzed camera. Event clips need retained event footage. **Full clips** also require positive `record.continuous.days` (at least `1` in the example configuration); alert/detection retention alone cannot guarantee that longer window.
- The active model must be downloaded. Deep Video Analysis uses the same model as real-time detection.

See the [Recommended Frigate Config](../setup/frigate-config.md) for the exact recording settings needed.

## Keeping the photo aligned

A replacement needs both localized bird presence and species evidence for the accepted identity.
A species score alone cannot prove a bird is visible, so successful classification does not
guarantee a new photo. A matching, checked HQ photo stays selected; otherwise the selected video
moment can supply a suitable crop even when optional HQ scanning is off.

An abstaining run may repair a misleading automatic crop without changing the species. A whole-scene
fallback shows context without claiming the accepted species was found there. Owner-selected photos,
manual identifications, hidden/blocked visits and storage eviction remain protected. Failed extraction
keeps the current photo and does not discard a successful classification.

`bird_presence_unconfirmed` means no suitable localized photograph was found. A completed miss does
not rescan the same media on a timer; an explicit scan or final-event refresh can try again.
`media_cache_unavailable` means the media directory could not be written. Temporary inference
failures, deferred work and missing clips have distinct bounded retry paths.

### Earlier photograph choices

A new scan keeps its generated choices plus up to eight earlier choices. The
earliest recorded photograph, the previously displayed photo, the owner's
selected photograph and scenes used by
persisted bird observations are protected. A kept crop retains its matching
whole frame for comparison. These protections can take the total above eight;
the limit does not reduce the birds counted in a capture or the current scan.

Earlier choices are trimmed when a new set is saved, not at startup. Media already removed by
storage eviction cannot be restored by this photo-history protection; see
[retention boundaries](favourites.md#retention-boundaries).
