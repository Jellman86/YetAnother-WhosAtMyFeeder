# Frigate "Event Not Found" Explained

YA-WAMF occasionally records a detection as `event_not_found` — meaning it received a Frigate MQTT event for a bird, but when it then queried Frigate's HTTP API for event metadata or the video clip, Frigate returned a 404.

A 404 does not by itself identify a classifier fault or prove that the bird never existed. Check
the exact event ID, camera and time before changing detection thresholds.

## Check the event and media separately

1. Open the same tracked event in Frigate. An MQTT tracker ID may arrive before metadata or media
   is available, or may no longer exist after retention, a database reset or storage changes.
2. Check the camera's current snapshots and recording configuration. A live stream and a saved
   snapshot do not establish that a recording clip exists. See the
   [recommended Frigate recording setup](../setup/frigate-config.md).
3. Check YA-WAMF's retained media. A cached event clip or full-visit recording can remain usable
   after Frigate removes the event. A file must decode successfully to support inference.
4. Generate a fresh [system snapshot](diagnostics.md#capture-current-evidence-for-a-report) after
   reproducing the problem. Include recent network, camera power or storage changes and distinguish
   a 404 from a connection timeout or service-unavailable response.

YA-WAMF retries transient event/media availability within bounded limits. It cannot create a clip
that Frigate never recorded or recover an expired snapshot that it did not retain. A missing
snapshot can prevent initial classification; a missing video on an existing visit does not erase
that visit's identification. Do not reset the database to repair missing media.

## Tune Frigate only after checking the evidence

Frigate's `min_score` rejects individual weak detections; `threshold` evaluates its score history
to decide whether a tracked object is a true positive. A higher threshold can miss real birds,
and a lower threshold admits more false positives. Neither control guarantees a stored clip.
See [Frigate's object-score filters](https://docs.frigate.video/configuration/object_filters/) and
[MQTT event contract](https://docs.frigate.video/integrations/mqtt/) for your installed version.

YA-WAMF has its own species-confidence and admission rules. They cannot guarantee that every
false positive admitted by a lower Frigate threshold is rejected. Change one setting at a time
and inspect new tracked events, their snapshots and retained clips before changing more.

Frigate may also lose and reacquire the same bird as a new track. In that case YA-WAMF can retain
the original MQTT tracker ID while the Frigate history contains a nearby event with a different ID.
YA-WAMF does not silently substitute the nearby ID: two close tracks can represent different birds,
so timestamp proximity alone is not a safe identity rule.

---

## What YA-WAMF does about it

YA-WAMF retains available media during normal processing, subject to its media settings, writable
storage and upstream availability. It cannot guarantee that every incoming tracker already has a
local snapshot and clip. A new visit is analysed while the bird may still be at the feeder, so
YA-WAMF first waits the configured video analysis delay (30 seconds by default) before asking
Frigate for the event. When the event precheck still returns `event_not_found`, it checks for
retained video before giving up on that source:

- **Cached clip found** → classification proceeds using the local cache. The diagnostic entry will show reason code `precheck_cache_bypass`.
- **No cached clip** → YA-WAMF asks Frigate once more 60 seconds later (reason code
  `precheck_retry_pending_clip`), whether or not full clips are enabled. If Frigate still has no
  event, automatic video work records `event_not_found`; an owner-requested job continues with the
  best snapshot.

Local video takes precedence over a live Frigate fetch in all subsequent operations (manual
reclassify, video analysis retry), so a detection that was cached before Frigate lost the event can
still be classified successfully. Manual video reclassification tries a complete cached full-visit
recording, a decodable partial recording, the cached event clip, and finally Frigate's event clip.
The ideal duration controls full-visit completeness, not whether retained frames are valid
classification evidence. If one cached file is corrupt, YA-WAMF removes that candidate and tries
the next source before considering a snapshot fallback.

For an owner-requested reclassification, failure of the event precheck or any video source is not
terminal by itself. The bounded video job preserves the manual request across the delayed Frigate
race retry, broadcasts a video-to-snapshot strategy change, and classifies the best cached or live
snapshot. Automatic video work still records an unavailable clip without silently changing its
configured strategy unless that caller explicitly enabled snapshot fallback.

The player and classifier therefore share the same retained-media principle even though they have
different validation needs: a file must be decodable for inference, not merely present on disk. A
successful cached-video attempt clears an obsolete `event_not_found` classification error.

The reverse mismatch is also possible: Frigate can contain a persisted event that YA-WAMF did not
ingest, for example while YA-WAMF was stopped or restarting. An owner-triggered detection backfill
can import those persisted Frigate events while their snapshots remain available. Backfill cannot
create an event for a transient MQTT tracker ID that Frigate never persisted.

YA-WAMF can also mark existing detections as **Frigate event missing** during media integrity checks. This means YA-WAMF kept the local detection, but Frigate no longer had the event, clip, or snapshot at the last check. That can happen after normal Frigate retention cleanup, a Frigate database reset, storage repair, or a retention policy that is intentionally shorter than YA-WAMF's local retention.

You can control this with **When Frigate no longer has the event/media** in **Settings → Storage & upkeep → More options → When Frigate loses a visit**:

- **Mark missing and keep local data** keeps the detection and cached media, and shows the compact missing-Frigate note in the detection details.
- **Keep local data unchanged** leaves detections as-is even when Frigate no longer has the event/media.
- **Delete records YA-WAMF has no photo for** removes a local detection when Frigate no longer has
  the event/media and YA-WAMF holds no photo of its own for it. A detection whose photo YA-WAMF
  still holds is marked missing instead, and stays marked, so it never loses its only photo.
  YA-WAMF keeps the photo it classified for every detection, within the media retention setting,
  so in practice this option marks most detections missing.

> ⚠️ **"Delete records YA-WAMF has no photo for" is destructive and irreversible.** It removes a
> detection, and any clip YA-WAMF still holds for it, whenever Frigate is found not to have the
> event and YA-WAMF's own photo is already gone, for example after a cache cleanup or a storage
> limit removed it. Because it keys off Frigate's retention, not yours, it can delete more than you
> expect. Prefer **Mark missing and keep local data** (or **Keep local data unchanged**) unless
> you specifically want YA-WAMF's history tied to Frigate's.

---

## A snapshot Frigate does not have

Frigate publishes `new` over MQTT for objects it may discard a moment later. Asking for their
snapshot then returns 404, which is expected. YA-WAMF retries once, tries the uncropped snapshot,
the thumbnail, its own cache and a frame from the recording, and logs the missing snapshot once
per event at `info` (`Frigate has no snapshot for this event`, `reason=snapshot_not_found`).
`GET /health` counts these events in `event_pipeline.snapshot_not_found_events`, and every
fallback that supplied the image in `event_pipeline.stage_fallbacks.classify_snapshot`. None of
this is a Health warning. Only when every fallback fails is the event lost, and that is still
recorded as `drop_classify_snapshot_unavailable`.

## Related reason codes

`event_not_found` is one of a family of Frigate media/event conditions. In a capture's diagnostic
log on the **Health** page, in the owner diagnostics history (`GET /api/diagnostics/bundle`) and in
health telemetry, you may see any of these:

| Reason code | Component | What it means | Detection kept? |
|---|---|---|---|
| `precheck_cache_bypass` | event processor | The event was gone from Frigate, but YA-WAMF had cached the clip and classified from it. | ✅ kept |
| `event_not_found` | event processor / video | Frigate had no event and no cached copy existed. A notice on Health unless common in video analysis (below). | ⚠️ classify failed |
| `drop_classify_snapshot_unavailable` | event processor | No snapshot could be fetched from Frigate and none was cached in time, so the detection was **dropped** before classification. | ❌ **dropped** |
| `clip_not_found` / `clip_not_retained` / `clip_unavailable` | video analysis | The event clip is not (or no longer) available in Frigate. Manual analysis visibly falls back to the best snapshot; automatic work records the unavailable video according to its fallback policy. A notice on Health unless common (below). | ✅ kept |
| `snapshot_fetch_failed` | video analysis | Neither a retained nor an upstream snapshot could be loaded for fallback classification. The job fails visibly without pausing other jobs through the inference circuit. | ✅ kept |
| `video_precheck_snapshot_fallback` | video analysis | Frigate could not supply the event/video, so an owner-requested job continued from the best snapshot. | ✅ kept |
| `frigate_missing_marked` | frigate-missing policy | A stored detection was flagged because Frigate no longer has its event/media (see When Frigate loses a visit above). | ✅ kept |
| `frigate_missing_deleted` | frigate-missing policy | A stored detection was **deleted** because Frigate no longer has it and the policy is set to delete. | ❌ **deleted** |

The two that lose data — `drop_classify_snapshot_unavailable` (a live detection
dropped) and `frigate_missing_deleted` (a stored detection removed) — are the ones
worth acting on. For snapshot failures, verify camera snapshots and reachability while the event is still
available. For deletion by policy, select **Mark missing and keep local data** or **Keep local
data unchanged** before the next integrity pass. Changing a policy does not restore rows already
permanently deleted.

### When Health calls it an open issue

A missing event or clip during automatic video analysis is shown in that capture's diagnostic log,
and is not an issue on Health while it is rare, because the visit was already named from its
snapshot. It becomes an open issue only when Frigate had no event or clip for at least 5 of the last 15 to 50
automatic video runs, and a quarter or more of them. That usually means recordings are off for
the camera, or Frigate keeps them for less time than the video queue takes to reach a visit:
check `record.enabled` and the camera's recording retention against the [recommended Frigate
recording setup](../setup/frigate-config.md). The issue closes by itself as new runs find their
clips.
Video analysis you start yourself on one visit is not counted, since its clip may simply have
expired. **Analyse all unknowns** runs as background work and is counted. If you turn automatic
video analysis off, only background runs are judged. Whether YA-WAMF keeps the visit's record when
Frigate no longer has its media is set by the missing-media policy (see When Frigate loses a visit
above).

Missing events, clips and snapshots do not count as inference circuit failures. Worker crashes
and inference timeouts still count, including when a snapshot fallback cannot recover the job.

## Checking whether this affected a specific detection

On the YA-WAMF **Health** page, open the capture under **Recent capture logs** (or open the record and select **Open the diagnostic log**) and look for the reason codes above. For example:

- `reason_code: precheck_cache_bypass` — classification succeeded from local cache despite `event_not_found`
- `reason_code: event_not_found` — classification failed because there was no cached copy either

You can also inspect the detection directly via the API:

```bash
curl -fsS http://localhost:9852/api/events/{id}
```

A detection affected by this scenario will have:
- `frigate_event_check: "not_found"` (Frigate answered that it has no such event)
- `has_frigate_event: false`
- `has_clip: true` (if YA-WAMF cached the clip in time)
- `video_classification_status: "failed"` or `"completed"` (depending on whether the cache bypass succeeded)

`has_frigate_event: false` alone does not mean the event is gone: it is also false when Frigate
could not be asked. `frigate_event_check` says which, and the record words each one separately:

| `frigate_event_check` | Meaning | What the record says |
| --- | --- | --- |
| `found` | Frigate returned the event. | Nothing. |
| `not_found` | Frigate answered 404. | "Frigate no longer has this event or media." |
| `unreachable` | A connection to Frigate could not be made. | That it could not reach Frigate; check that Frigate is running. |
| `timed_out` | Frigate did not answer in time. | That Frigate did not answer in time; reopen the record. |
| `unauthorized` | Frigate answered 401 or 403. | That Frigate refused YA-WAMF's credentials; check `FRIGATE__FRIGATE_AUTH_TOKEN`. |
| `failed` | Frigate answered with another error, such as a 5xx. | That Frigate answered with an error; check Frigate's log. |
| `not_checked` | Frigate was not asked for this response. | That Frigate has not been asked yet; reopen the record. |

While Frigate as a whole is not answering, event reads are put off rather than sent one by one.
Those reads report the failure that closed the gate (a timeout, a server error or a failed
connection), not a blanket "unreachable".
