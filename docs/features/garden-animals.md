# Review garden animals

**Garden animals** is a beta feature. It collects
completed Frigate animal events separately from bird history. Confident animals are
confirmed and named automatically, as a bird above the naming threshold is; every
automatic name is marked as automatic and can be discarded. Owner-requested SpeciesNet
suggestions remain available for everything else.

New captures are checked automatically with the SpeciesNet tracked-crop model.
Confident results showing a bird you do not keep, a blank scene or a vehicle move to
**Dismissed** with the automatic result shown on the capture. Chickens and other
[domestic birds you keep](#domestic-birds) are Garden animals once you declare them. Open that view and choose **Return to
Needs your call** if the check is wrong. Restoring, confirming or dismissing a capture
overrides automatic checks for that capture, including after restart.
Owner-reviewed, confirmed and dismissed captures keep their reviews. Older pending automatic
results without an owner override are reconsidered once under the updated policy.

The required 224 MB tracked-crop model is the **Automatic check model** under
**Settings → Identifying birds → More options → Garden animals → Models**. Download it there before your first
captures arrive; if you have not, it downloads and verifies automatically when an
enabled Garden camera has a new photo to check. Checks use the device chosen under
**Settings → Identifying birds → More options → Hardware**, one photo at a time, while birds and Frigate cameras are idle. They use the detector's exact box;
missing boxes or unavailable checks stay in **Needs your call** for retry. With automatic naming
enabled, a photo whose species score is below the naming threshold moves to restorable
**Dismissed**, whether or not the check is confident an animal is there.
A candidate from the motion scan stays out of sight until its automatic check decides:
the timeline, Dashboard and **Needs your call** count it as *waiting for the automatic check*
rather than listing it. It appears only if the check names an animal (in **Confirmed
animals**) or cannot decide (in **Needs your call**, with the reason). Candidates are held only
while their camera's checks are making progress, and for at most 30 minutes each: if no
check there has finished for 30 minutes, for example because the camera stays under pressure,
or a candidate is itself more than 30 minutes old and still unchecked, it appears in
**Needs your call** instead. A failed check also releases its capture. Checking candidates
already found takes priority over scanning recordings for more, but a camera that cannot
be checked never holds up checks or scans on the others.
Checks go in order: candidates away from a *known blank spot* first, then never-checked,
then oldest. A known blank spot is a box where an automatic check found nothing in the last
12 hours, on the same camera with the same detector; a spot you reviewed yourself does not
count. Dawn and dusk bursts at one bush or shadow therefore wait behind candidates elsewhere,
so a real animal is not queued behind them. The deferral lasts at most 30 minutes per
candidate; after that it is checked next, even while new candidates keep arriving elsewhere.
They are never skipped or dismissed without their own check.
Model, download or runtime failures also stay there. The first retry comes no sooner than five
minutes later, and each further failure doubles the wait, up to six hours. A capture whose Frigate
event has expired is not tried again until YA-WAMF restarts. A new check that cannot run never
replaces an earlier finished result. **Collection status** under **Settings → Identifying birds → More options → Garden animals → Automatic checks and naming** describes
automatic work; refresh it to read updated results. No **Check photo** click is needed.

The [labelled pipeline comparison](../reviews/2026-10-23-garden-labelled-pipeline-validation.md)
records a small crop-versus-whole-image evaluation, including detector misses,
person false positives and the limits of the naming evidence.

A model result is not proof of absence. Automatic dismissal is reversible while
the photo remains available, under the same retention and photo-reclamation rules
as other dismissed captures. Recognised person evidence removes the capture and
its photo instead of placing it in Dismissed, preserving the privacy rules below.

It is off unless you turn it on with its switch in **Settings → Identifying birds → More options** (or set
`SYSTEM__BETA_GARDEN_ANIMALS=true`). The switch is staged with the rest of the page and takes
effect when you choose **Save changes**. While it is off, Garden collects nothing new, the
motion scanner does not run, Garden animals and camera options are hidden in the Explorer, Garden
alerts stop, birds you keep are recorded as ordinary bird detections, and the Garden API answers
that the feature is switched off. Saved captures and Garden settings are kept and come back when
you turn it on again; history retention still applies to the captures, and a later person event
still removes any stored photo it covers.

**Settings → Identifying birds → More options** shows each beta feature as a card with its switch and a status line
in words, such as "On · 2 cameras · automatic checks on NPU" or "On · no camera chosen · model not
downloaded yet". An amber dot marks a status that needs you, and **Still to set up** lists those
steps with a button for each: choose a camera, download a required model, or set your location so
Garden knows your country. While Garden is on, its settings sit in collapsible sections:
**Cameras** and **Automatic checks and naming** open, and **Models**, **Domestic birds you keep**
and **Where captures go** closed until you open them. Garden's alerts are not on the card: **Open
Garden alerts** takes you to them in **Settings → Notifications**. While it is off, the card says
what off means and what Garden needs, and offers no downloads.

Which cameras watch for Garden animals is chosen once per camera in **Settings → Cameras & connection →
Cameras to watch**, beside the camera's bird role; while Garden is off, each camera there offers
only **Off** or **Birds**. Daily review happens in the **Explorer**. An old link to the former
Garden animals page opens the Explorer's Garden review instead.

1. Turn on **Garden animals** in **Settings → Identifying birds → More options**.
2. In **Settings → Cameras & connection → Cameras to watch** (or **Choose cameras in Connection** on the
   Garden card), choose **Garden animals** for a camera that should watch only for animals,
   or **Both** for one that watches for birds too. Sync the list from Frigate first if it is
   empty. A camera's **Feeder** or **Nest** role appears while it watches for birds;
   **Collect motion review photos** appears while it watches for Garden animals. At least one
   camera always watches for birds; see
   [Cameras to watch](../setup/configuration.md#cameras-to-watch) for how each choice is saved.
3. Back on the **Garden animals** card, under **Cameras**, set **Frigate animal labels** to labels your
   detector actually tracks. The default is `cat, dog`. Adding `squirrel` here cannot make a
   detector learn squirrels; Frigate must already track that label and publish completed events
   over MQTT.
4. Choose **Save changes**. **Models** then shows each Garden model's status.
   Choose **Download** for the **Automatic check model**, and for the **Motion detector**
   if a camera collects motion review photos.
5. Open the **Explorer**, or choose **Review Garden animals** under **Where captures go** on the Garden card. In
   the filter rail choose **Garden animals** under **Visitors**, then **Needs your call**. Open a capture, inspect the
   photograph, and either open **Manual override** and choose **Confirm animal manually**, or
   dismiss it with the crossed-out eye beneath the decisions, as on a bird record.
   Under **Dismissed**, **Return to Needs your call** restores a capture while its photo remains available.

## Garden animals on the Dashboard

With Garden on, the Dashboard's **Field log** shows the last 24 hours of animal visits on the same
thread as bird visits, placed by their most recent capture. It lists the same Garden entries as the
Explorer's **Animals and Needs your call**: confirmed animals and reviewed captures, with dismissed captures left out. Each row says **Garden** in words, and one that needs you is flagged in
amber with its reason and a **Review** button. **Open** or **Review** shows the Garden record on the
Dashboard; a review there updates the log. Expanding a Garden row or opening a capture's row offers
**Play clip** (owner-only for motion captures) when clips are enabled, matching Explorer and bird
visits. The log shows the 12 most recent visits of either kind,
and the count beneath it includes the animal visits it left out. If Garden visits cannot be read,
the log says so under the birds instead of showing an empty garden. The Dashboard's visit, species
and review counts still count birds only. Garden rows are shown only to the owner.

## Garden animals in the Explorer

The open Explorer notices when a Frigate event or motion scan saves a new capture,
even while automatic identification is waiting, and offers it with **Show new
captures** above the list, which stays as it is until you choose that. Captures
already on the page update where they are when an automatic check saves a name,
dismissal or retry result, and leave it when a later Frigate message revokes
them. An open record updates with it; a removed capture closes. Duplicate
event deliveries do not trigger repeated refreshes. Reconnecting the
live stream refreshes the current Garden view after a missed update. This private
update signal carries no capture details and is never delivered to guests.

With Garden on, the **Explorer** shows each opted-in camera's animals beside its birds, placed by
time between the visits they fell between. **Visitors** at the top of the filter rail chooses
**Both** (the default), **Birds** or **Garden animals**, and this device remembers the
choice like **Cards** and **List**. The filter's token uses the same name. Under **Garden animals**,
**Garden status** chooses **Animals and Needs your call**, **Needs your call**, **Confirmed animals** or
**Dismissed**. Both appear as removable filters, and bird-only filters step aside while Garden
animals is chosen. The count reads like the bird one, for example **2 Garden visits · 2 captures**.

**Cameras** follows the chosen visitors. Under **Birds** it lists the bird cameras with their bird
visit counts. Under **Garden animals** it lists the Garden cameras, including one that watches only
Garden animals, without counts, because the counts in the rail describe birds. Under **Both** it
lists every camera once, also without counts. A visitor cannot read your Garden settings, so a
visitor is offered the cameras of the Garden captures already shown, and none while camera names
are not shared. Choosing a camera narrows the Garden captures as well as the birds.

- The Explorer shows confirmed animals and captures that still need your call. Dismissed captures,
  whether you or the automatic check dismissed them, are listed under **Garden status**,
  **Dismissed**, as an empty Garden view says.
- Wording follows who is reading. You read **Identified by you** and **Species confirmed by you**;
  a public visitor confirmed nothing, so reads **Identified by the owner** and **Owner confirmed**.
- Every Garden card and row says **Garden** in words, so an animal is never read as a bird. A
  capture that needs you is flagged in amber with its reason: whether an animal is there, or a
  suggested species that nobody has confirmed. The score is the species model's, and only appears
  once a species is named.
- Garden cards and rows read like bird ones: the animal crop fills the thumbnail, a
  named animal that needs nothing from you shows its scientific name, and the state is
  said in words only while it waits on you or has no name. Both Frigate-event captures and
  motion-scanner captures offer the play control while **Keep copies of Frigate's event clips**
  is enabled, opening the clip in the same player. Its record has **Play clip** beside the
  photograph too; the record closes and the clip plays, as a bird record does. Once a Frigate-event
  capture is confirmed, the clip YA-WAMF kept plays after Frigate has deleted its own (see
  [Kept photographs and clips](#kept-photographs-and-clips)); a visitor sees Frigate-event clips
  only while you share video. Motion-scanner clips are fetched from Frigate's recording window
  (using your **Full clips** padding when enabled, checked against Frigate person events) and are
  **strictly owner-only** (`Cache-Control: private, no-store`): guests never receive motion clip
  links or playback.
- Garden pages count complete entries, with the capture total shown separately.
  Grouping happens on the server before pagination. An animal's stay is one entry, as a bird's visit is: captures on the same camera, of the same
  animal (the same name, or both unnamed in the same review state), separated by no more than the
  bird visit gap (**Settings → Identifying birds → Counting visits**, 60 seconds by default)
  measured from the previous capture's end time, open
  together as **N captures in this visit**. Unconfirmed motion proposals instead stack by position
  and never merge by time, so a real animal is not hidden inside a stack of repeated feeder
  proposals. Every capture is still stored and reviewed on its own; grouping only changes how they
  are shown. There is no capture cooldown, which matches birds.
- Expand **N captures** on a Garden visit in the field log, Explorer card or list
  to inspect its individual photos before opening the record. Cards show the list
  above neighbouring cards; rows expand in place. Each capture shows its own
  name, state, score and time to the second. The visit photo and motion-footage
  captures are marked.
  Twenty captures load at a time; **Load more captures** continues within the same
  camera, time and review filters. Choosing one opens that exact photo in the
  visit, including beyond the record's first page. Failed reads offer **Retry**;
  saved reviews and live updates refresh open lists. These details remain owner-only.
  On a confirmed visit with up to 128 captures, the record's crossed-out eye is
  **Dismiss {count} captures in this visit** once its captures are loaded. This dismisses only those unchanged
  reviews; newer captures and concurrent owner corrections are kept. Larger visits
  can be dismissed one capture at a time. In Explorer, **Return captures to Needs your call**
  restores available photos to pending review without reconfirming the animal or
  species name. Dismissal keeps the history and original model result but removes
  saved crop previews, following the single-capture privacy behavior.
- Opening one shows its record, in the bird record's shape: the saved animal crop,
  or the original framed around trustworthy saved crop geometry, beside the
  identification. A named animal shows its catalogue name in your language, cased
  like a bird name, with its scientific name, a reference photograph, what the name
  was read from, and the species match. Its state is said once, for example
  **Confirmed and named automatically**, and is amber only when it waits on you.
  The facts, the family tree and a short species summary follow, then the decisions in
  one row as on a bird record (for example **Confirm {name}**, **Pick a different species**
  and **Dismiss suggestion**), then the crossed-out eye. As a bird record's hides its whole
  visit, it dismisses the whole entry: **Dismiss capture** for a single capture, **Dismiss
  {count} captures in this visit** for a visit, **Dismiss remaining {count} photos** for a
  stack. When the captures are not all loaded, there are more than 128, or they are in
  different review states, it is disabled and says why. One capture from a visit or stack
  is dismissed with **Dismiss capture** beside its photo position, as a bird's photo is
  removed from its strip. The family tree
  runs from the animal's class to its species using the SpeciesNet taxonomy. It counts your
  confirmed Garden visits: each species with its own saved crop, its visits and when it was first
  and last seen, and each group with the species seen beneath it. Unconfirmed captures never count.
  It does not count species worldwide, because SpeciesNet holds only the model's animals. **Open the
  family tree** shows the animal among [everything recorded here](taxonomy.md#the-family-tree). **Details**, closed by default, holds the model run, the
  automatic check for confirmed animals and retained capture evidence;
  until an animal is confirmed, the automatic check's result stays visible because
  it explains the state. Photos in a visit show their time to the second. Hover or focus on
  the crop to look at the whole photograph with its box; select it to keep that
  view open, then select again or press Escape to return to the crop. A photograph
  without trustworthy geometry stays whole. **Suggest species** runs the installed
  SpeciesNet model using the device selected in **Settings → Identifying birds → More options →
  Hardware**. Model
  installation stays under **Settings → Identifying birds → More options → Garden animals → Models**. The
  record has no model or accelerator selectors. The record header also carries an owner-only
  **Open the diagnostic log** icon button beside the close button; it opens **Capture diagnostic
  log** with **Timeline** and **Formatted JSON** tabs for that capture's SpeciesNet, media, and
  owner-action trace. Bird actions
  such as scoring again, video scans and audio matching do not apply.
  Reference photographs and summaries are looked up by the catalogue's scientific
  identity, not a bird-only search for the common name. Previously cached common-name
  articles are bypassed. If the identity or a matching reference is unavailable,
  the record keeps its identification and capture photo without an unrelated reference.
- On a confirmed capture, **Pick a different species** (or **Pick a species** when it has
  no name) searches common and scientific names
  in the local Garden catalogue. Choose a complete animal species, then **Save species**.
  This changes only the open capture, including when its original photo has expired;
  the other captures in its visit are unaffected. The name says **Identified by you**
  and has no model confidence. Visit grouping and species references use the corrected
  identity. The original model name, score, devices and image evidence remain in
  **Details**, and the saved crop stays unchanged.
- **Remove my species correction** returns to the stored model identification, if
  it has a standing name; it does not run the model again. Corrections and removals
  prevent automatic renaming, survive restarts and refresh other open owner views.
  A changed capture returns a conflict rather than overwriting another decision.
  Dismissing keeps the correction with its history; later person evidence removes it
  with the capture's private evidence. Corrections do not replay notifications, and
  a queued alert for the superseded model name is skipped. No model download or
  accelerator is needed; an unavailable local catalogue prevents a new correction.
  Human, background and higher-taxon entries cannot be chosen as species.
- Garden captures are stored apart from birds. Bird totals, leaderboards, notifications, exports
  and BirdWeather, eBird and iNaturalist reporting never count them.
- Under **Both**, filters that only describe bird visits (a species, **Favourites**, **Hidden**,
  **Multiple species**, **Matching call**, confidence order, individual captures or multi-select)
  hide the Garden captures and the page says why. The date range, days on the page and camera
  filters apply to both. Under **Garden animals**, the bird filters are left out and the page says so.
- In the mixed Explorer, a Garden entry belongs to the page containing its latest
  capture time. Its full membership stays together even if its first capture fell
  in the previous bird page's time span. Up to 200 Garden entries are shown beside
  a bird page; if there are more, the page says so. Choose **Garden animals** to
  page through every entry using the page-size control.
- Records show a selectable strip of crop thumbnails for the visit or position
  stack, with the current photo marked. Each choice opens that capture and its own
  decisions. Records load at most 128 captures at a time; **Previous photos** and
  **More photos** move between these pages without splitting the visit or resetting
  the photo number. Left and right arrow keys also move between photos when no
  text field or device selector is being edited.
  A failed read offers **Retry**. Each opening rechecks the current history filters,
  photo availability and review state; removed or regrouped visits can become unavailable.
  Reviewing a photo changes only that original, and position-stack dismissal remains
  an explicit action on the complete loaded stack.
- With **Public access** on, guests also see confirmed Garden animals beside the birds, under the
  same history window, photograph, video and camera-name switches as bird detections. Guests never
  see captures that need the owner's call, dismissed captures, automatic check details or any review
  control. Frigate can miss a person in an animal photograph, so check a photo before you confirm
  it if you share photographs.

![The Explorer with Garden animals and Needs your call chosen in the filter rail: a card for two motion photos at the same position marked Garden and flagged Waiting for your call](../images/garden-review.png)

![A Garden record showing Red fox, the animal crop, Play clip, two selectable crop thumbnails from its visit and separate species-review and diagnostic log controls](../images/garden-record.png)

These screenshots use plain placeholder photographs.

### Garden models

Garden uses three models of its own. None of them is your bird classifier, and none is
listed as a bird model.

| Model | File | Size | Needed for |
|---|---|---|---|
| **Automatic check model** | SpeciesNet 4.0.3a, tracked crop | 224 MB | Required. Checks every new capture and names confident animals. |
| **Species suggestion model** | SpeciesNet 4.0.3b, whole image | 224 MB | Optional. **Suggest species** on a confirmed animal. |
| **Motion detector** | MegaDetector v1000 Cedar | 101 MB | Required only when a camera collects motion review photos. |

Each row shows **Downloaded**, **Not downloaded**, **Unavailable** (Garden data or the
Garden worker has failed) or **Status unknown** (the status could not be read). A
download is an explicit action with its own progress. It fetches the file, checks its
size and checksum, then replaces it atomically. It does not save other settings
changes, change the bird model or provider, switch the beta on or start any checks.
A failed download leaves nothing changed and offers **Retry download**. Garden runs
one operation at a time, so downloads wait while a check, scan or other download is
running; the view says so. There is no percentage progress: the server reports only
when the download has finished, which can take up to three minutes.

Automatic checks follow **Identification model runs on** in **Settings → Identifying birds → More options → Hardware**. Before an accelerator is used, its isolated result must agree with a CPU reference on this host. In **Auto**, Garden considers the NPU, Intel GPU and CUDA providers packaged by the image; a failed profile is skipped on later captures. An explicit unavailable or failed preference uses CPU. Motion scans still run on CPU. Checks run in a separate
process that can keep its model loaded between checks, so a burst of checks pays for loading it
only once. On an accelerator (NPU, Intel GPU or CUDA), Garden stops that process and waits for it
to exit before it lets other work start, unless another automatic check is already due and no
bird work is waiting. Bird classification does not wait for Garden, so the device is free whenever
Garden is not using it for a run of checks. On CPU the process stays loaded for up to 60 seconds
without a check. Either way it stops as soon as bird work is waiting, when the model or device
changes, and after 500 checks; memory use has not been measured for this beta. Checks you start from a Garden capture in the Explorer use the same device preference and
fail rather than silently switch devices. Automatic naming and species suggestions need a
country in **Settings → Cameras & connection → Your feeder’s location**; the view says when it is missing.

If bird classification recovers successfully on its isolated CPU fallback, Garden
can use idle periods again. The bird pipeline remains visibly degraded and its
failed accelerator profile stays quarantined. Queued or running bird work, active
CPU recovery, shutdown, unfinished native cleanup and camera pressure still pause
Garden. This does not change which devices qualify for Garden's own models.

**Where captures go** in the same view summarises the outcomes:

- **Needs your call**: checks waiting to run or retry, missing country/catalogue identity, and
  owner overrides. Automatic
  work says it is waiting, rather than asking for presence verification.
- **Confirmed animals**: animals you confirm, confident animals named automatically, and
  domestic birds you keep.
- **Dismissed**: photos whose species score is below the naming threshold, captures you dismiss, and
  photos the check is confident show a bird you do not keep, nothing or a vehicle. The record
  says which: **Bird, handled by bird detection on this camera** on a camera that also watches
  for birds, or **Wild bird. Turn on birds for this camera to record it.** on a Garden-only camera.

Recognised person evidence removes a capture and its photo instead.

![Garden animal settings under Beta features: setup steps, a summary of the cameras watching for Garden animals with a link to Connection, Frigate animal labels, the animal proposal threshold as a percentage, Garden models with download buttons and status, domestic birds you keep, and where captures go](../images/settings-garden-cameras.png)



The first confirmation records animal presence. Species identification has a separate review. Repeated MQTT
messages cannot create duplicate visits or undo your decision. Existing Frigate
history is not backfilled into this view.

Garden visits never enter bird totals, personalization, bird notifications,
BirdWeather, eBird or iNaturalist submissions. Bird labels, including custom bird
ingest labels, take precedence, except for [domestic birds you keep](#domestic-birds). People and vehicles cannot be configured as garden
labels. A later person or false-positive update removes its Frigate event capture from all views
and prevents a delayed animal message from restoring it, even after capture is
switched off. This relies on Frigate's labels; a missed person could still be in
an animal photograph, so captures that need your call and dismissed captures, with their
media, are always owner-only. Guests see confirmed animals only.

Frigate animal events without an advertised snapshot are skipped. A
[domestic bird you keep](#domestic-birds) is different: it can keep YA-WAMF's own copy of the frame
its bird model read, as [Kept photographs and clips](#kept-photographs-and-clips) explains. **Needs your call** omits
captures whose photo is known to be unavailable, without deleting or changing
their review metadata. Confirmed history remains visible after photo loss.
Frigate event photographs are requested for automatic checks and when viewed;
they can expire before their metadata. Confirmed captures keep their own copy, as
[Kept photographs and clips](#kept-photographs-and-clips) explains. A failed download disables confirmation but does not discard the
capture: a network error is not proof that the photo is gone. Review metadata follows
**History duration** under **Settings → Storage & upkeep → Retention policy** when automatic cleanup is enabled;
turning off Garden animals stops collection but preserves existing reviews.

## Collect candidates from motion recordings

If Frigate does not track the animals you want, optionally enable **Collect motion review
photos** for that camera under **Settings → Cameras & connection → Cameras to watch** (it appears once the
camera watches for Garden animals), then apply settings and download the **Motion detector**
under **Models** in **Settings → Identifying birds → More options → Garden animals**. This separate
MegaDetector v1000 Cedar model uses the species catalogue for its three outputs;
it needs no labels file.
It does not replace Frigate's bird detector or change bird classification settings.

Collection is off by default. One worker drains up to 24 queued recording windows
per camera, oldest first, taking turns between enabled cameras. Each window covers
up to ten seconds and samples three frames. After a completed window, remaining
queued footage allows scan starts five seconds apart to catch up, for at most 30
scans in any ten minutes. After that budget, and whenever collection is caught up
or paused, scans start ten seconds apart, so a long backlog cannot hold a CPU core.
Both intervals include processing time. Long scans finish and leave at least one second of rest before
another starts; failed scans retry thirty seconds after failure. Queues refill from
Frigate metadata and the saved completion cursor, so restarting does not replay
completed windows. Longer recordings resume from the cursor instead of losing
their remaining footage. Overlapping recording metadata is merged before sampling.
No new database queue or retained clips are needed.

Only completed motion recordings from the last ten minutes are considered.
Frigate must retain that footage. Pressure or repeated failures can let older
windows fall outside this catch-up limit without being scanned. After a restart or a
long pause, footage older than ten minutes is skipped in one step rather than scanned
late, and the backend logs one `garden_motion_backlog_skipped` line with the number of
motion windows skipped (at most one line per camera every ten minutes). This samples
activity; it does not track animals or promise to find every visit. Even within
a scanned window, a brief visit can fall between the three sampled frames.

Frigate starts each returned clip at the keyframe before the requested start, so a clip
can begin up to one 10-second recording segment early (a camera with a 6-second keyframe
interval returned 16 seconds for a 10-second window). Samples skip that pre-roll and stay
inside the requested window, and frame offsets are measured from the requested start;
displayed visit times are approximate. A recording that cannot be read, for example one
over the 48 MiB size limit or the duration limit, or with a frame that will not decode, is
skipped with its reason instead of being retried, keeps no photo, and **Collection status** counts such
recordings per camera for the last hour.
The panel reports waiting, failures, the last attempted scan and the latest checked
camera's remaining queue count and check time. A full queue can have further footage
waiting in Frigate. Refresh the page to read the latest state.

In **Settings → Identifying birds → More options → Garden animals → Cameras**, **Suggest a motion photo when this sure it shows an animal** (a slider) adjusts Cedar's minimum animal
score for new motion photos, shown as a percentage (50% by default, configurable from 50% to
95%; saved as 0.5 to 0.95).
A higher threshold reduces proposals but can miss small, distant or infrared animals;
it cannot eliminate confident errors such as feeders and toys. The setting itself shows the saved value. Changing it does not reclassify existing photos or change bird thresholds or the person privacy veto.
Each new motion photo records the threshold used with its source evidence.

A proposal is dropped without a photo when the pixels inside its box change no more
than 1.4 times the area around it across the three sampled frames. This stops
fixtures such as feeders, ornaments and dark patches on the lawn, which Cedar can
re-propose every few minutes, from filling the review queue; the panel reports that
the detected shape did not move. On owner-reviewed footage this kept all 28 confirmed
visitors and rejected 97 of 104 dismissed fixture photos. An animal that stays
perfectly still for the whole window can be missed the same way.

Cedar runs on CPU with two inference threads. The worker runs at a lower scheduling
priority than bird classification. In the Intel image (`-intel` tags), the sampled frames
decode on the Intel GPU through VA-API when `/dev/dri` is passed through. On a 2688x1512
camera with a five-second keyframe interval this cut decoding from about 1.4 to 0.5
CPU-seconds per recording, with the same detections. Other images, and Intel hosts where a
test decode fails, decode on one CPU thread and log `garden_motion_software_decode` once.
`GET /health` reports the decoder in use under `garden_motion_decode`. It
yields to queued or running bird inference and stops if active Frigate cameras
fall behind. One garden operation runs at a time, with a 45-second motion-worker
deadline. The detector stays loaded between scans and is released after 60 seconds without a
scan, as soon as bird work is waiting, and after any failed or interrupted scan. Busy systems
may collect no photos until pressure clears.

Candidates appear in **Needs your call**, labelled **Candidate from retained motion
footage**. Each motion photo outlines the saved Cedar candidate before presence
confirmation. The box marks the detector's proposal; it is not an animal count or
proof that an animal is present. It stays visible if you dismiss a species suggestion.
Frigate event captures use their separate tracked-event path; a recorded SpeciesNet
crop is outlined after analysis when it matches the displayed photo dimensions.
The generic animal class includes birds, and toys or shadows can trigger
it. Confirm presence only after inspecting the photograph. A detected person in
any sampled frame rejects the recording. Known overlapping Frigate person events
also reject it, and later person updates erase overlapping motion evidence.
Person checks include the bounded padding around the requested recording window.
An unrelated false-positive bird, animal or vehicle event cannot erase an independent
motion review. Missing or overfull person history stops that scan. Recognition can miss
people; unreviewed motion photographs remain owner-only. Once confirmed, a motion photograph is
shared with guests when public access shares photographs.

The Explorer groups motion proposals around the same position on a camera into
one card, within a page of up to 128 captures under **Needs your call**, and within the page's captures elsewhere. The group compares each box with the
first box and requires the same detector. Boxes group when intersection over union
is at least 75%, or when their top-left corners closely align and their extents
vary within bounded limits: at most twice the width or height, corner movement
within 15% of the smaller dimension, and at least 80% overlap along each smaller
dimension. This also groups repeated feeder proposals whose boxes alternate
between wide and tall. Comparisons stay against the first photo, so movement
cannot chain a group across the image. This is a review aid, not animal tracking: different visitors can occupy
the same position. Select a crop thumbnail to open its photo, time and decisions;
the whole-photo peek shows its exact box. Confirmation always applies only to the displayed photo.
**Dismiss capture** also applies only to that photo. A saved-review notification
confirms the action; another similar photo can remain in the same review card.
Frigate events and confirmed/dismissed history remain individual captures. The
Explorer counts original photos, and pagination advances through photos, not groups.

Open the card, select thumbnails to scan a stack and **Confirm animal present** to keep individual
animal photos. Confirmation advances to the next remaining photo. The visible
**Dismiss remaining … photos** button dismisses the stack's remaining photos in
one action, with a notification showing how many were dismissed. Future captures,
other camera regions and already-confirmed captures are unaffected. **Undo group dismissal** restores still-available photos; changed reviews
or unavailable photos are skipped and counted. No photographs are deleted by grouping.
Dismissed motion photos can be reclaimed for new captures, so Undo is not permanent.

At most 128 motion photos of 512 KiB each are stored in the application database,
a 64 MiB photo budget. Clips are temporary and removed after each scan. Photos
expire three days after the recording; unconfirmed and dismissed motion captures
are then permanently removed. A confirmed motion photo is first copied out of this
budget into the media folder (see [Kept photographs and clips](#kept-photographs-and-clips)),
so it outlasts the expiry without holding one of the 128 review slots. Confirmed history,
identification metadata and saved animal crops remain
subject to normal history retention and the crop budget below. A recording cannot create another review or
undo a dismissal when the detector changes. Dismissed photos stay available for
**Return to Needs your call** until expiry or until a new candidate needs their space. At
the photo limit, the oldest dismissed photos are reclaimed first; pending and
confirmed photos are protected. A reclaimed capture stays in **Dismissed** until
expiry, with Restore unavailable and an explanation. If all photo slots belong to
pending or confirmed captures, collection waits for a dismissal or expiry.
Turning collection off does not immediately erase photos.

For a pending motion photo, **Check photo** offers an advisory assessment before
presence review. Download the **Automatic check model** (4.0.3a) under **Models** on the Garden card,
choose the device in **Settings → Identifying birds → More options → Hardware**, then check the
displayed photo. The dialog outlines the exact crop
and may suggest a bird or a non-human mammal, or remain uncertain. It preserves
blank and other probability mass; human evidence withholds the suggestion.
No country is required. The manual result applies only to that photo and clears when
you close it or change photos. The manual check does not confirm, dismiss or save an identity;
you still make the review decision. Bird work retains priority.

To request a species suggestion, open a confirmed animal in the Explorer:

1. Set a recognised country name or ISO code in **Settings → Cameras & connection → Your feeder’s location**. Filtering
   runs locally; coordinates are not sent to the model.
2. Choose a garden model, about **224 MB** per variant, and download it under
   **Settings → Identifying birds → More options → Garden animals → Models** if the capture's record says it is missing. The default
   **4.0.3b** uses the whole photograph with the model’s vertical border trim.
   **4.0.3a** requires Frigate’s tracked snapshot box or the retained motion detector
   box; it never guesses a crop.
3. In **Settings → Identifying birds → More options → Hardware**, choose a device supported by your image and hardware. CPU, Intel CPU/GPU/NPU
   and NVIDIA GPU are supported runtimes; unavailable hardware produces an error
   rather than a CPU fallback.
4. Under **Garden animals**, choose **Confirmed animals**, open a capture and select **Suggest species**.
   Check the proposed identity, score and input context. Choose **Confirm** with the suggested
   name, **Dismiss suggestion**, or leave it unreviewed.

Bird inference has priority. If it is busy or begins while SpeciesNet is running,
the garden request stops and can be retried later. One garden operation runs at a
time, with a two-minute native deadline. On CPU the model stays loaded between requests
for the same model and device, so a request soon after another skips the load; it is released
after 60 seconds without a request. On an accelerator it is released when the request finishes,
unless an automatic check is already due and birds are idle. Either way it is released as soon
as bird work is waiting and after any failed, interrupted or timed-out request.

The catalogue holds both models’ ordered outputs, canonical identities, taxonomy
and country rules; there is no runtime labels file. Country filtering can broaden
the winning species to its family or higher group. It never substitutes a local
runner-up. An animal group is not a species identification; uncertain results stay
unidentified. A model score is not measured accuracy: a Patio toy car produced a
confident cattle prediction during testing. Review every suggestion. Recognised
people erase the capture and any saved suggestion; this cannot guarantee that a
missed person is absent from a photograph.

If garden species data is unavailable, suggestions stay unavailable in this view.
Bird detection can still start and run. Restore the catalogue and restart the
application to restore garden suggestions.

Confirmation checks that Frigate still supplies the exact photo used by the model.
An expired or changed photograph cannot be used to confirm an old suggestion.
**Discard identification** revokes your identification confirmation without changing
animal presence. Dismissing animal presence also revokes its identification confirmation. Garden suggestions never enable bird notifications or bird exports. Separate Garden alerts require an explicit opt-in.

## Automatic naming

**Name animals automatically** in **Settings → Identifying birds** is on by default, with a
**Name an animal when this sure which one it is** of 80% (from 70% to 99%, saved as 0.7 to 0.99). When the automatic check finds an animal,
it reads SpeciesNet's top result from the same detector-crop pass; no second model run is
needed. If that result is a non-bird animal, or a [domestic bird you keep](#domestic-birds),
scoring at or above the threshold, after the
same country filtering and person rules as a suggestion, and the tracked crop shows enough
detail to name reliably (at least 64 pixels on its longest edge at the 1280-pixel reference
frame scale), the capture moves to **Confirmed animals** with the name **Named automatically**.
A result filtered by country is named by its plausible group, for example *cat family*.

When a distant animal reaches the naming threshold in a crop smaller than that detail floor,
Garden records the completed check with reason `crop_too_small` and keeps the capture in
**Needs your call** without saving an automatic name or domestic-bird route. You can inspect
the photo and confirm, rename or dismiss it yourself.

The naming threshold is also the floor for what Garden shows. A photo whose species score
is below it moves to **Dismissed** with its score and the threshold shown, even when the
check is confident an animal is there or the crop is small: a capture nobody can name is noise in Needs your call.
It keeps its photo and its **Return to Needs your call** action, and a capture you return is never
dismissed automatically again. A name the catalogue cannot bind waits in **Needs your call**
only when its score reached the threshold. The configured
species threshold is authoritative;
a separate coarse presence floor does not prevent an otherwise qualifying animal name.
Without a recognised country in **Settings → Cameras & connection → Your feeder’s location**, or a catalogue identity, the
capture stays pending with the missing requirement explained. Failed checks stay pending
and retry after five minutes, then after longer waits; failures are never treated as low confidence. Person evidence anywhere in the top results
removes the capture. Turn automatic naming off to review and name every animal yourself.

An automatic name is not an owner review. **Discard identification** removes the name
and keeps presence; **Dismiss capture** removes both. Either is final for that capture:
automatic checks never run on it again. Changing the threshold does not rename existing
captures. Automatic names never reach bird totals, bird notifications or bird exports.

A model score is not measured accuracy. The first night of automatic checks on one
camera was correct for all eight captures, but recall at night, on other cameras and
for other species is still being measured. The [developer replay](../development/garden-replay.md)
records the model checks and limitations tracked in
[#641](https://github.com/Jellman86/YetAnother-WhosAtMyFeeder/issues/641).


Automatic Garden device checks bind the installed crop weights, taxonomy package, image flavor,
and host/runtime/driver signature. Positive evidence is held only for the running application;
restart requires a fresh CPU comparison. Failed provider profiles are saved under native quarantine
and are not retried after restart or an unrelated taxonomy update. New model weights or runtime
identity permit another check. Never copy validation or quarantine records between hosts.

The first check can load the model twice, once for CPU and once for the candidate device.
Compilation can take longer than inference, and accelerators share memory and capacity with bird
work. Bird or camera activity interrupts and stops the Garden worker before other Garden work starts.
If worker cleanup fails, Garden stops rather than starting a CPU fallback beside it. CPU fallback
preserves the same thresholds, person veto, naming policy and owner-review protections.

The [accelerator validation and hedgehog follow-up](../reviews/2026-10-24-garden-automatic-accelerators.md) records the tested hardware, numerical limits and remaining accuracy gaps.


## Domestic birds

### Why this exists

The bird model is trained on wild birds. It has no class for a chicken, so it names a hen
after her wild ancestor, **Red Junglefowl**. It does the same with a farmyard duck (**Mallard**),
a domestic goose (**Greylag Goose**) or a homing pigeon (**Rock Dove**). These are not
misidentifications that a better model or a higher threshold would fix: the birds really are
those species, and only you know that they live in your garden rather than in the wild.

Left alone, your own birds become wild sightings. They fill bird history and the leaderboard,
the species range check flags them because no birder has reported Red Junglefowl nearby, and
they could be sent to eBird, BirdWeather or iNaturalist as wild records. Declaring a bird you
keep tells YA-WAMF to treat it as a Garden animal, like a dog or a cat, instead.

### When to use it

Use it only if you keep one of the birds listed below where a camera can see them. Most
installs never need it. The list is deliberately short: it covers birds that people commonly
keep and that the bird model can only name as a wild species.

Do not declare a bird you do not keep. A declaration cannot tell your birds from wild ones of
the same species, so declaring domestic ducks also moves every wild Mallard to Garden, on every
camera. The same applies to Rock Doves (including feral pigeons), Greylag Geese and Wild Turkeys.
If wild birds of that species visit as well, declaring it is a trade-off: your birds go to
Garden, but so do the wild visitors. Leaving it undeclared keeps wild records correct, and your
own birds stay in bird history, where you can hide individual records. **Move to Garden** is
only offered for declared birds.

### Turn it on

Declare your birds under **Settings → Identifying birds → More options → Garden animals → Domestic birds you keep**. The list is
empty by default and has no effect while Garden animals is off. Choose from chickens, domestic
ducks, domestic geese, turkeys, guineafowl, peafowl, domestic pigeons or doves and quail. If the
range check has already flagged one of them, **I keep Chickens: move to Garden** (described
below) declares it and moves the existing records in one step.

Declared birds are recorded as Garden animals, are never bird detections and are never sent to
eBird, BirdWeather or iNaturalist.

### What counts as a declared bird

Nothing is treated as domestic until you declare it, because most kept birds share their
identity with a wild bird. Each declared bird stands for exact catalogue identities, never a
loose name match:

| Declared bird | Bird model (catalogue scientific names) | SpeciesNet 4.0.3 outputs |
|---------------|------------------------------------------|---------------------------|
| Chickens | *Gallus gallus domesticus*, *Gallus gallus* (Red Junglefowl) | domestic chicken, red junglefowl, gallus species |
| Domestic ducks | *Anas platyrhynchos* (Mallard), *Cairina moschata* (Muscovy Duck) | mallard, muscovy duck |
| Domestic geese | *Anser anser domesticus*, *Anser anser* (Greylag Goose), *Anser cygnoides* | domestic goose |
| Turkeys | *Meleagris gallopavo* (Wild Turkey) | wild turkey, meleagris species |
| Guineafowl | *Numida meleagris* | helmeted guineafowl |
| Peafowl | *Pavo cristatus* | indian peafowl |
| Domestic pigeons or doves | *Columba livia* (Rock Dove), *Streptopelia roseogrisea* | rock dove |
| Quail | *Coturnix japonica*, *Coturnix coturnix* | quail species (*Coturnix*) |

A record of a declared bird is named by it, for example **Chicken**, with its family tree, and
keeps what the model originally said as evidence.

### When a declared bird reaches Garden

- **Frigate bird events.** On a camera watched for birds, the bird model classifies the event
  as usual. If its top result, or the result admitted after any fallback, is a declared bird at
  the bird naming threshold, no bird detection is created: the event becomes a confirmed Garden
  capture of that bird, with the bird model's label and score. This happens before any
  admission filter, such as a range filter, could reject the result, so a kept chicken the
  bird model calls Red Junglefowl outside its wild range still reaches Garden. Repeated
  messages for the event are idempotent, and a later person or false-positive update removes
  it as for any Garden capture. A Garden-only camera does not classify Frigate bird events; it
  finds kept birds through motion review photos.
- **Visits renamed after they arrive.** The first identification uses one whole frame, where a
  hen can be small and read as something else, for example a **Magpie**. A few minutes later,
  close crops of the photograph or the video may agree on **Red Junglefowl** and rename the
  visit. When that automatic rename lands on a declared bird, the visit moves to Garden exactly
  as **Move to Garden** does: the bird record is hidden, not deleted. The same happens when you
  choose **Score again** and the model names a declared bird. If the record is open at the time,
  it stays open and says it moved; **Unhide** is under **More actions**. A name you chose
  yourself is never moved automatically.
- **Garden checks.** When SpeciesNet names a declared bird at the naming threshold, the
  capture is confirmed and named on any Garden camera, and the bird's wild range does not
  rename it. A bird you have not declared is dismissed with the reason above. If SpeciesNet
  saw a domestic bird you have not declared, the record asks whether you keep it, with a link
  to the setting; **Not now** stops asking on that device.
- **Earlier bird records.** On a bird record of a declared bird, **Move to Garden** records it
  as a Garden capture of that bird and hides the bird record. Nothing is deleted: show the bird
  record again from **Hidden** to restore it, and dismiss the Garden capture. Exports already
  sent for that record are not withdrawn. Records from before you declared the bird are not
  moved automatically, and **Move to birds** for a Garden capture is not available yet.
- **From the species range check.** The bird model names domestic birds by their wild
  relatives, so chickens appear as *Red Junglefowl*, and the leaderboard's **Needs a check**
  card flags them because no birder has reported that species nearby. When a flagged species
  is a domestic bird, the card says so and an owner with Garden on can choose
  **I keep Chickens: move to Garden**. That declares the bird and moves its visible bird
  records to Garden in one step, each one exactly as **Move to Garden** does, up to 500 at a
  time; the message states how many moved, how many could not and how many are still waiting.
  The dashboard's **Needs your call** offers the same action for a species flagged in its last
  24 hours, with the same result message.
- **Notifications.** A declared bird found by a Garden check is announced like any automatically
  named animal. One recorded from a Frigate bird event or moved from bird history sends no
  Garden alert.

## Verify which device ran a model

In **Settings → Identifying birds**, the bird finder card has one **Runs on** row for the chosen
finder. It states the device and the evidence behind it: the device that passed its check,
or CPU together with the reason, such as a device check that failed and its date. When the
finder has completed a run, **Last completed run** follows with the device, time and any CPU
fallback. **Device** can save a different choice independently of identification. A device
without a passing check stays in the list as **not passed on this host**; while it is saved,
the accurate finder runs on CPU. **Check devices** remains available after a successful
check and does not change the identification model.

**Collection status** under **Settings → Identifying birds → More options → Garden animals → Automatic checks and naming** separately shows the automatic check's
device preference and last completed execution. Open a capture to see the device and
time of its own automatic result. These are completed records, not a promise that a
model is currently loaded. A CPU worker stays loaded for up to 60 seconds after a check; an
accelerator worker stays loaded only while further automatic checks are due and birds are idle.
Manual checks also follow the **Identification model runs on** preference. Capture records show
the model, device, source, timestamps and retained checksums in the same read-only
**Details** panel used by bird records, a plain disclosure that is the last thing in the record. Historical CPU results
remain CPU results after a later NPU preference change. **Motion detector only: CPU** refers to Cedar
motion collection, not SpeciesNet animal identification.

When automatic naming is enabled, existing pending automatic checks from the older
policy are reconsidered once while hardware is idle. Confirmed, dismissed, blocked
and owner-overridden captures are excluded. No bird records are renamed. Pending
automatic work says **Waiting for automatic identification** rather than asking a
person to confirm presence. Manual confirmation remains available as an override.


## Send Garden notifications

Garden alerts are off by default and are set in **Settings → Notifications → Garden animal
alerts**, marked Beta, beside the channels themselves. The Garden card links there while the beta
is on.

1. Turn on **Send Garden alerts**.
2. Under **Send Garden alerts to**, keep **Use my bird channels** to send on
   whichever Discord, Telegram, Pushover or Email channel is switched on and
   configured for birds. Or pick **Choose channels** and select channels
   yourself; they use the saved credentials, and their bird switches can stay off.
3. Keep **Include the photo** on to attach the picture, or turn it off for text only.
4. Select **Save changes**. Set **Instance address** under **Settings → Notifications → More options** if
   you want messages to link back to the capture.

An alert is sent when a confirmed animal gets an accepted species name: automatic
naming above your threshold, or you accepting a species suggestion. Confirming
animal presence alone does not send one. Freshness is measured from when the name
was decided, not from the sighting, because automatic naming finishes minutes
after the animal was seen. On one install the median was about 7 minutes for a
Frigate event and about 10.5 minutes for a motion photo. The rules are:

- The name was decided at most five minutes before delivery starts: the automatic
  check's completion time, or the moment you accepted the suggestion.
- The sighting itself is at most two hours old, so turning alerts on, a restart or
  a late backlog never sends old history as a new visit.
- The camera is still a Garden camera, Garden and its alerts are still on, and the
  capture is still confirmed with that name. A correction you make afterwards
  does not send another alert.

Each message gives the animal name, the camera, the sighting time in UTC (which can
be a few minutes before the alert arrives), and whether the name was assigned
automatically or confirmed by you. With **Include the photo** on, it attaches the
saved animal crop, or the capture photo when no crop was saved: a Telegram photo,
a Discord attachment, a Pushover attachment or an inline email image. Only
confirmed captures qualify, so the picture is one you or the automatic check
already accepted. When neither photo can be read, or it is larger than 5 MB, the
alert is sent as text. Animal and camera names are escaped for each service.

Photos go only to the channels you send Garden alerts to, which are your own. No
message contains a snapshot URL, a media proxy address or a session token. With an
instance URL set, the link opens that capture's record in the Explorer
(`/events?visitors=garden&review=confirmed&camera=…&garden_capture=<id>`). The
owner can open it; a visitor can open it only while public access shares
confirmed Garden animals from that date, as for any shared capture.

Garden uses the saved channel credentials but its own rules. Bird species filters,
minimum confidence, audio confirmation, notification mode (including **Silent**),
the bird notification cooldown and Frigate link targets do not apply. The cooldown
is not shared because Garden already sends at most one alert per channel per
visit, and a shared cooldown would let a bird alert silence an animal alert, or
the reverse, without saying so. Pushover uses normal priority.

YA-WAMF saves at most one delivery attempt per channel for each currently grouped
visit. Repeated photos and restarts do not resend it. A later visit can send a new
alert. Failed or interrupted attempts are not retried automatically, because a
provider might have accepted a message before its response was lost.

The saved attempt counts in the Garden animals section distinguish provider
acceptance, failure, unconfirmed attempts and skipped sends. Acceptance means the
channel accepted the message, not that its recipient read it. Refreshing the
delivery status only reads those counts; it sends no message. Turning off alerts
stops later sends, but cannot recall messages already dispatched.

### Settings and older configurations

| Setting | Default | Meaning |
|---|---|---|
| `garden_notifications_enabled` | `false` | Send Garden alerts while the Garden beta is on. |
| `garden_notifications_use_bird_channels` | `true` | Follow the bird channels that are switched on and configured. |
| `garden_notification_channels` | `[]` | Explicit channels, used while `garden_notifications_use_bird_channels` is `false`. |
| `garden_notifications_include_photo` | `true` | Attach the crop or capture photo. |

A configuration saved before `garden_notifications_use_bird_channels` existed keeps
working. If it chose channels, it keeps sending to exactly those. If it chose none,
which could never send anything, it now follows the bird channels. Saving settings
writes the choice explicitly.


### Cropped previews

Explorer cards and list previews centre on the saved animal box with a little
surrounding context. The full photograph and its box remain in the capture record.
A photograph without valid recorded geometry stays full-frame; no animal box is
inferred just for display. Cropping changes the preview, not the saved photo or
species decision. A photograph with no kept copy and no upstream source remains
unavailable.


### Saved animal crops

Confirmed captures now collect a separate animal preview, rather than relying on
an upstream photograph or a temporary motion photo remaining available. Automatic
motion identification saves a valid crop with its name; manual confirmation starts
best-effort collection without delaying the confirmation. Idle collection also
fills missing crops for confirmed captures whose original photos are still available.
Expired source photos are never restored.

Each crop records the exact source checksum, source frame size, box, recording or
aligned snapshot time, and saved-image checksum. Motion crops use the saved detector
box and photo. Frigate crops require its clean best frame and matching snapshot
alignment; a JPEG of unknown crop/resize policy is not treated as a full frame.
Missing or unaligned source evidence leaves the capture confirmed without a crop.
A crop that cannot be built is retried after 1 hour, then 2, 4, 8 and 16 hours, and then
once a day for as long as the capture is kept. It is never abandoned, so a crop that failed
during a Frigate outage is still built once the snapshot is reachable again.

A crop follows its capture: owner-only until confirmed, then shared with guests as the
capture's photograph is. Person/false-positive revocation, dismissal and history
retention remove them. A crop does not make an expired original available for model
checks, identification or restoring a dismissed capture. The record and thumbnail
strip prefer the saved crop. If it is unavailable, they use trustworthy geometry
on the original photo when possible, otherwise the whole original. An expired
original is explained explicitly; it is not replaced as model input by the saved
crop. The whole-photo peek is unavailable after original expiry. No full-frame box
is drawn on an already cropped image. Confirmed visits prefer their newest member with a saved crop, while their
membership, start/end times and per-photo review remain unchanged.

Storage holds at most 2,000 JPEG crops, each no larger than 512 pixels along its
long edge and 128 KiB (a maximum of 250 MiB of crop pixels). A new crop can reclaim
the oldest preview while retaining the visit and identification record. Evicted
previews are not automatically recreated in a loop. **Collection status** under
**Settings → Identifying birds → More options → Garden animals → Automatic checks and naming** shows the saved-crop count and budget.
The three-day full-photo expiry and separate 128-photo motion budget still apply to
the review copy; a confirmed capture's full photograph is kept separately, below.


### Kept photographs and clips

Frigate deletes event snapshots and recordings on its own schedule (for example seven
days for snapshots and three for recordings), and motion photos expire three days
after their recording. Bird visits keep their own copies; confirmed Garden animals do
too.

**What is kept.** When a capture is confirmed, by you or by automatic naming,
YA-WAMF copies:

- its full photograph, the one the record shows: Frigate's uncropped snapshot for a
  Frigate event, or the stored motion photo for a motion capture. A
  [domestic bird you keep](#domestic-birds) may keep YA-WAMF's own copy of the whole frame
  its bird model classified instead (see below);
- for a Frigate event, its clip, while **Settings → Storage & upkeep → Photos and video → Keep
  copies of Frigate's event clips** is on;
- for a motion capture, the Frigate recording segment around the capture (expanding by your
  **Full clips** before/after seconds when **Full clips** is enabled) after checking against
  Frigate person events over that window, while **Keep copies of Frigate's event clips** is on.
  Kept motion clips are **strictly owner-only** (`Cache-Control: private, no-store`) and are never
  shared with guests.

**A domestic bird's photo when Frigate keeps nothing.** Frigate discards an event whose object
never moved, snapshot and all, often within minutes, and a chicken sitting still is exactly that.
YA-WAMF already holds the frame its bird model read, so it does not depend on Frigate:

- A domestic bird routed to Garden as it arrives keeps that frame as its photo straight away, when
  the frame is a whole picture (a recording frame, or Frigate's uncropped snapshot). A crop is not
  kept as the photo; the capture then waits for Frigate's whole snapshot, as any capture does.
- A bird record moved to Garden (by **Move to Garden**, by declaring the bird, or by a later
  rename) keeps Frigate's snapshot while Frigate has one. When Frigate has none, it keeps YA-WAMF's
  copy of the frame the bird record was first classified from, taken from the hidden bird record's
  photos, checked against the checksum it was stored with. A later crop chosen as the record's
  photo is not used, and neither is a photo you chose or hid.
- A moved capture recorded with a missing photo before this existed is looked at once more by the
  background job. Whatever that finds is final.

The clip is only ever Frigate's: when Frigate kept no clip, the capture says so, and the record
does not imply that Frigate still has the event.

**Evidence.** Each copy records its SHA-256 checksum, and a copy is served only while
its bytes still match. A motion photo must match the checksum the motion scanner
recorded. A Frigate snapshot must match the photo the automatic check or a species
suggestion used, when either recorded one; a snapshot that differs is not kept,
because it is not the evidence the decision was made on. Copies are never edited,
re-encoded or cropped.

**Where.** The files live in the media folder under `garden/`, named by the capture's
internal ID, never by a Frigate event ID. `GET /api/garden/{id}/snapshot` and the clip
player read the kept copy first and fall back to Frigate. Guests see them under the same
public history window, media window and photograph and video switches as before.

**When it happens.** Confirmation starts the copy straight away. A background job also
works through confirmed captures that have nothing kept yet, newest first, one every
ten seconds while birds are idle, and only for cameras that still watch for Garden
animals. It copies only what Frigate, the motion store or, for a domestic bird, YA-WAMF's own copy of its
classified frame still has. A source Frigate
reports as gone is recorded as missing and never asked for again; nothing is replaced
or reconstructed. A failed request is retried an hour later. Captures confirmed
before this change keep their photo only if its source still existed when the job
reached them.

**What is never kept.** Captures that need your call and dismissed captures are never
copied. Playing a waiting capture's clip streams it from Frigate without storing it.

**When it is deleted.** The kept photo and clip are deleted when you dismiss the
capture or return it to review, when a person or false-positive update revokes it
(including a person event whose time overlaps the kept clip), and when history
retention removes the capture. They also follow the bird media limits: media
retention (`MEDIA_CACHE__RETENTION_DAYS`; `0`, the default, follows **History duration** under
**Settings → Storage & upkeep**) ages them out by
the capture's time, and the storage limit removes the oldest kept media, bird or
Garden, first. A per-species maximum counts birds only. An aged-out or evicted copy
is not fetched again. **Space used** under **Settings → Storage & upkeep → Photos and video**
includes Garden media and says how much of it is Garden's.

Downgrading past the kept-media migration drops the record of what was kept; the
files stay in `garden/` unread until you delete the folder, and upgrading again
deletes any file without a record.

Downgrading the saved-crop migration removes these derived previews while keeping
capture history, identifications and the separate temporary full photos.


### Owner-correction storage and rollback

Owner corrections are stored separately from model output in the history database.
The migration is idempotent and leaves existing captures, settings and original
predictions intact. Downgrading past the owner-correction migration drops those new
corrections; it retains the original capture and model history. Export a recovery
backup before deliberately downgrading a database that contains owner corrections.
