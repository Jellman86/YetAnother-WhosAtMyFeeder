# Frigate NVR Integration

YA-WAMF is a companion to [Frigate NVR](https://frigate.video/).

## Prerequisites

Before connecting YA-WAMF to Frigate you need:

- A running Frigate instance accessible from the YA-WAMF container
- An MQTT broker (Mosquitto) that both Frigate and YA-WAMF can reach; see the [MQTT Broker Setup](../setup/mqtt-broker.md) guide if you don't have one yet
- Network routes from YA-WAMF to the Frigate HTTP API and MQTT broker. A shared Docker network is needed for Docker service names such as `frigate` and `mosquitto`; reachable LAN addresses can also be used.

## MQTT Configuration

YA-WAMF listens for events published by Frigate on the `frigate/events` topic. Ensure your Frigate `config.yml` has MQTT enabled with `topic_prefix: frigate`:

```yaml
mqtt:
  enabled: true
  host: mosquitto        # service name in your docker-compose
  port: 1883
  topic_prefix: frigate  # YA-WAMF expects frigate/events
  # Only needed if your broker requires authentication:
  user: YOUR_USERNAME
  password: YOUR_PASSWORD
```

> Keep Frigate's `topic_prefix` and YA-WAMF's `frigate.main_topic` aligned. Both default to `frigate`; YA-WAMF subscribes to `{main_topic}/events`.

See the full [Recommended Frigate Config](../setup/frigate-config.md) for optimized snapshot, recording, and detection settings.

## API Connection

In YA-WAMF, set **Settings → Cameras & connection → Frigate NVR → Server URL** to the internal URL of your Frigate instance (e.g., `http://frigate:5000`). The backend uses the Frigate HTTP API to fetch:

- **Snapshots:** Frigate's final clean best frame plus its tracked-object coordinates
- **Video clips:** used for **Auto video analysis** and **Full clips**
- **Config:** to auto-discover your configured camera names

**Test connection** probes the Frigate URL currently visible in the form, before you save it. When
that URL differs from the saved Frigate origin, YA-WAMF deliberately does not forward the stored
Frigate bearer token to the new host. The companion MQTT stage opens a separate, time-bounded
client with the current host, port, username, and entered-or-saved password, so testing cannot
interrupt the live event connection.

For best-available snapshots, Frigate's `end` event is important: YA-WAMF uses it to refresh any
live intermediate result from the completed track. The clean final still is the protected baseline.
Recorded frames can replace it only when the active classifier predicts a compatible identity and
improves confidence by the production margin; a failed clean-copy fetch falls back without applying
normalized box coordinates to a possibly pre-cropped regular snapshot. The completed still remains
a usable HQ source even when neither an event clip nor a cached recording clip is available.

### Initial classification image

In **Settings → Cameras & connection → More options → Identify new visits from**, choose
**Frigate’s snapshot** (the default) or **Recording frame**. The recording option
requests one full-resolution still through Frigate's [recording snapshot API](https://docs.frigate.video/integrations/api/get-snapshot-from-recording-camera-name-recordings-frame-time-snapshot-format-get/),
using the best snapshot's timestamp and its matching tracked-bird box. A full clean snapshot copy
establishes the native detection dimensions: completed event JPEGs can ignore crop and height
queries and may be saved cropped or resized. Frigate's current WebP and older PNG clean-copy
endpoints are supported; enable `snapshots.clean_copy` in Frigate. If no valid clean copy is
available, the original detection snapshot is kept. The lossless PNG recording response
is saved as JPEG at quality 95, avoiding Frigate's default recording JPEG compression. Pixel coordinates from
MQTT are scaled from the full detection frame; historical normalized coordinates scale directly.
The full recording frame is retained, and its crop alignment is saved with that photograph for
later reclassification. Other birds can still be localized by the configured crop model; this
setting does not change the separate high-quality photo or counted-bird pipeline.

The detect and recording streams must show the same view. A different aspect ratio, or a recording
frame smaller than the detection frame, keeps the detection snapshot. A recording frame the same
size is used: a sub stream scaled up to the detect size is a blurrier copy of the same view. This
cannot correct different lenses, digital zoom or PTZ views. Frigate needs retained recordings and
best-snapshot timestamp metadata; older events without that metadata use the snapshot.

Frigate can serve a recording frame only once that stretch of recording is written, 10 to 15
seconds after the moment (11 to 13 seconds measured on a live install). **Initial identification
delay (seconds)** controls the first read: 1 to 120 seconds after the initial snapshot moment,
with a default of 12. Updates received during that wait supply the latest snapshot timestamp
and its matching tracked box; an early end supplies terminal metadata. A later stale update
cannot replace that terminal state. The delay runs without occupying an inference worker.
Missing recording frames are then retried every three seconds for normally up to 18 seconds
before using the detection snapshot. Each read keeps its
five-second bound, and a read that runs past it is retried the same way: several birds arriving
together make Frigate decode several 4K frames at once. Updates for the event wait with it, and an end that arrives meanwhile is
handled once the detection exists. A camera whose recording frames did not arrive by the deadline
is identified at once for the next ten minutes, so a camera without retained recordings is not
delayed for nothing. Every fallback is logged at info with its reason. Backfill and missed past
events read once, since their recordings already exist. Existing end-of-event photo refinement
remains responsible for later photo improvements.

New detections and notifications therefore arrive later with **Recording frame**, according to
the chosen delay and any recording-read retries. This is not a wait for every event to end:
a visit continuing beyond the delay can still acquire a better final photo later. Existing known
species are not automatically replaced by a conflicting final-snapshot guess, and owner corrections
remain protected. Recording stills add decoding work on **Frigate**,
bandwidth and image decoding work on YA-WAMF.
They can reveal more detail but do not guarantee a more accurate model prediction. This choice
applies to new detections and backfill; reclassification prefers retained photos, including owner
selections. Saving the setting does not start a backfill or replace past photographs.
Configuration uses `frigate.classification_image_source` with `frigate_snapshot` or
`recording_snapshot`; environment configuration uses `FRIGATE__CLASSIFICATION_IMAGE_SOURCE`.
The delay uses `frigate.recording_frame_delay_seconds` or
`FRIGATE__RECORDING_FRAME_DELAY_SECONDS`. Changing it affects newly scheduled waits;
already waiting events keep their scheduled delay. It has no effect in **Frigate’s snapshot** mode.

### Import retained event history

During first-run setup, **Import the bird events Frigate still keeps** can start a 24-hour, seven-day, or 30-day
background import. You can run a custom range later under **Settings → Storage & upkeep → More options → Missed visits**.
Custom dates use your browser timezone and include the whole final day.

YA-WAMF imports only bird events Frigate still returns with a snapshot. Reprocessing the same event
does not create a duplicate. A better image classification may update the species result, while
existing audio confirmation, weather, same-species taxonomy, the strongest Frigate score, and
sublabel evidence is preserved. Taxonomy from a replaced species is cleared rather than attached
to the new identity. If Frigate returns an error, invalid response, or incomplete pagination, the job fails visibly
instead of treating partial history as a successful empty result. The import can restore visual
detections and missing cached snapshots, but it cannot recreate BirdNET-Go audio that YA-WAMF never
stored.

## Full clip reconciliation

Automatic full clip reconciliation searches the last 24 hours in bounded batches. Completed
or cached visits are remembered across restarts so they cannot keep older uncached visits off
the next page. Failed visits wait 30 minutes, then one hour, then two hours between retries;
after the final failed attempt automatic retries stop. Cancelling unfinished work leaves it
retryable. Manual uploads are not sent to Frigate for full clip processing.

Cache-budget eviction records a durable decision for both photo and full clip work.
An admitted budget eviction finishes its file deletion and durable database decision before
shutdown cancellation returns. Favourite protection is rechecked before deletion.
If a generated variant filename also matches another saved visit's literal ID, the
whole ambiguous file group is retained under both per-species and size limits.
Every possible parent is rechecked before deletion, and active alias writers are
protected. Eviction can resume after the conflicting parent is removed. These
conservative groups can leave the cache above its configured budget.
Automatic reconciliation cannot refill that media after a restart or overwrite the
decision with a late success or failure. Admitted jobs are protected while their
fetch runs; the admission lock is released during network work. An owner can still
explicitly request the clip through the media proxy. The automatic recovery window
remains the last 24 hours.

## Update recovery

Normal updates can recover a missed start or an initial snapshot/inference failure. Once a visit
is saved, further updates do not classify it again. Missing visits retry at most once every five
seconds through updates, with one final recovery attempt after an update retry. A better later
frame can still pass the configured filters. Standard notifications send once when an update
first saves the visit; Final waits for completion and Silent sends none. Completed events keep
their final enrichment even when an older update arrives late.

## False-positive updates

Frigate false-positive updates hide untagged visits rather than deleting their history. Visits
tagged by the owner remain visible. Cached photos and owner photo choices are retained for
recovery and follow the configured cache retention and budget rules, including favourite
protection.

## Sublabel Proxy

When YA-WAMF identifies a species with high confidence, it pushes the label back to Frigate as a **sublabel**. This lets you see the species name directly in the Frigate UI and use it in Frigate's own notification rules and filters.

A capture of a species you [always hold for review](../features/explorer.md#always-hold-a-species-for-review) gets no sublabel from YA-WAMF while it waits. The name is written when you confirm it or pick another species. If a better frame or the video check gives a capture the name of such a species, the name YA-WAMF wrote earlier is cleared from Frigate.

This can be disabled with **Write labels back to Frigate** in **Settings → Identifying birds → More options → Frigate and video** if you do not want YA-WAMF writing back to Frigate events.

## Camera Selection

After connecting, go to **Settings → Cameras & connection → Cameras to watch** and select which Frigate cameras YA-WAMF should monitor. Only events from selected cameras are processed.

## Live Camera Status

The camera button in each page header shows camera health from Frigate's lightweight `GET /api/stats`
response. Frigate does not provide a separate per-camera REST health route; its documented offline
signal is a camera's `camera_fps` falling to `0`. For the owner, camera health arrives with the
pushed system status, which reads Frigate's stats at most once a minute, so an idle page makes no
camera requests of its own. When that status is not available, and each time you open the viewer,
the button asks the owner-only `GET /api/frigate/cameras/status` route directly. YA-WAMF never uses
preview image loading as a health test.

- **Green:** every selected camera is producing frames.
- **Amber:** some cameras are online and some are offline or unknown.
- **Red:** every selected camera has a known result and is offline.
- **Grey:** the first check is running, status could not be retrieved, or Frigate did not report a
  usable frame rate. This avoids presenting an untested camera as failed.

Opening the viewer fetches only the selected camera's latest frame, and refreshes it every 15 seconds
while the tab is visible. Use the left/right buttons or arrow keys to move through cameras; navigation
wraps from the last camera back to the first. Closing the viewer stops frame requests, and hidden
browser tabs suspend frame refreshes and direct status reads.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|-------------|-----|
| No detections appearing | MQTT not connected | Check `docker compose -f docker-compose.monolith.yml logs yawamf` for `Connected to MQTT` and the subscribed topics. |
| Events received but no clips | Frigate recording or stream role not enabled | Add `record` to the camera's FFmpeg input roles, enable `record`, and set `record.continuous.days: 1` in Frigate config |
| Full clips are unavailable or truncated | Only alert/detection event segments are retained | Set `record.continuous.days` to at least `1` for every YA-WAMF camera; the inline Settings status names any camera without full coverage |
| Detections missing for brief visits | Frigate did not create a bird event, or YA-WAMF filtered it | Check Frigate's object/event history first, then YA-WAMF Health outcomes and selected cameras. Tune Frigate detection settings against actual recordings before increasing frame rate. |
| `404` when fetching clips | The event has no clip, its recording expired, or the URL is incorrect | Check Frigate's `has_clip` and recording configuration. A snapshot-only event can still classify successfully. A disabled `record` role cannot supply video. |
