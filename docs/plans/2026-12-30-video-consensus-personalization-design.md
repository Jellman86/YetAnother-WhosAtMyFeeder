# Design Note: Video Consensus Personalization Feedback (#481)

Date: 2026-12-30
Status: Implemented on branch `feat/481-video-consensus-personalization`

## Goal

Let confident deep video analysis corrections teach personalized reranking for future initial
identifications, while keeping owner corrections authoritative, capping video influence inside
existing personalization bounds, and letting owners inspect and clear each source independently.

## 1. Clear Consensus Gate

Video analysis records a `classification_feedback` row with `source = 'video_consensus'` only when
all of the following hold after a video result promotes a new primary identification:

1. **Genuine temporal video analysis**: `persist_video_result=True` and `compare_snapshot=True`,
   excluding snapshot fallbacks, standalone snapshot reclassifications, and HQ crop refinements.
2. **Accepted consensus, never abstention**: if video diagnostics are present, `outcome == 'accepted'`.
   If personalized reranking changed the video top-1 winner away from the raw temporal consensus
   winner, no `video_consensus` row is recorded.
3. **Multiple independent supporting frames**: at least `VIDEO_FEEDBACK_MIN_SUPPORTING_FRAMES = 3`
   independent frames (separated by at least `250 ms` in `assess_temporal_consensus`).
4. **Clear agreement ratio (no weak majority)**: at least `VIDEO_FEEDBACK_MIN_SUPPORT_RATIO = 0.75`
   of confident independent frames agree on the winning species (for example 3/3, 3/4, or 4/5;
   rejects 3/5 = 60% and 2/3 = 66.7%).
5. **Above confidence floor (raw consensus median)**: the raw temporal consensus median score
   (before any manual personalized reranking) is finite and at least
   `max(VIDEO_FEEDBACK_MIN_CONFIDENCE, settings.classification.threshold, settings.classification.min_confidence)`
   where `VIDEO_FEEDBACK_MIN_CONFIDENCE = 0.70`.
6. **Distinct, eligible initial identification**:
   - The initial classification is known and was not borrowed from a Frigate sublabel
     (`label_source != 'frigate_sublabel'`).
   - Neither the initial classification nor the detection is whole-view (`is_whole_view` is false).
   - Both initial predicted label and video corrected label are concrete species names (not
     `Unknown Bird` or hidden labels) and refer to distinct canonical species
     (`reading_agreement != 'agree'`, case-folded labels differ, and `not is_same_bird(...)`).
   - When both initial and video model IDs are recorded, they refer to the same model so one
     model's mistake is not attributed to another.
7. **One row per detection and automatic stale withdrawal**: inserting a `video_consensus` row
   runs inside an atomic write transaction (`BEGIN IMMEDIATE`) using a conditional
   `INSERT ... SELECT` verifying the detection still exists, is visible (`is_hidden = 0`), is not
   `manual_tagged`, has no `detection_species_choices` or `manual_tag` feedback row, and still
   carries the corrected label. Any primary species change in `update_primary_classification`, any
   species-changing `upsert_if_higher_score` (including backfill), any persisted video
   reclassification, or any agreeing video reading (`reading_agreement == 'agree'` or matching
   initial species, even if too low to promote) withdraws prior `video_consensus` rows for that
   event.

## 2. Owner Precedence, Automatic Withdrawal, and Undo Safety

- **Never record against owner decisions**: `apply_video_result` and
  `DetectionRepository.insert_classification_feedback` refuse to insert `video_consensus` feedback
  when the detection has `manual_tagged = 1`, is hidden, has a row in `detection_species_choices`,
  or already has a `manual_tag` row in `classification_feedback` for that `frigate_event`.
- **Automatic withdrawal on owner edits, hides, and deletes**: `apply_manual_species_tag`,
  `confirm_manual_species_tag`, `reject_species`, `toggle_hidden` (when hiding),
  `delete_by_frigate_event`, and `delete_all_if_count_is` (full history reset) delete affected
  `source = 'video_consensus'` rows inside the same database transaction.
- **Undo snapshot restoration**: `DecisionState` snapshots the full `classification_feedback` rows
  for the capture before and after a decision, and `restore_decision_state` restores them
  atomically inside `BEGIN IMMEDIATE` (handling SQLite rowid reuse safely). Undoing a rename,
  confirmation, rejection, or hide removes any mistaken `manual_tag` row and restores the prior
  `video_consensus` row.
- **Read-time guard & independent per-source fetch limit**: `PersonalizationService` ignores any
  `video_consensus` row whose `frigate_event` belongs to a `manual_tagged = 1` or `is_hidden = 1`
  detection or also has a `manual_tag` feedback row, and loads each source with its own
  `max_feedback_rows` budget so high `video_consensus` volume can never evict older owner
  `manual_tag` rows.
- **No self-reinforcing video loop**: `classify_video_async` passes
  `allowed_sources=('manual_tag',)` to `personalization_service.rerank`, so video consensus teaches
  initial image classifications and never bootstraps its own video reranking.

## 3. Weighting, Decay, Minimum Feedback, and Score Caps

- **Source weights**:
  - `manual_tag`: `1.0`
  - `video_consensus`: `0.35` (`VIDEO_CONSENSUS_FEEDBACK_WEIGHT`)
  - Unknown sources: `0.0`
- **Minimum feedback rule**: activation requires effective weighted feedback of at least
  `min_feedback_tags` (default `20.0`), computed as `manual_count * 1.0 + video_count * 0.35`.
  Twenty manual tags activate immediately; video consensus alone requires 58 rows (or a weighted
  combination with owner tags).
- **Half-life decay**: both sources share the same 30-day exponential decay
  (`exp(-ln(2) / half_life_days * age_days)`).
- **Two-phase cap enforcement (owner precedence)**:
  - Phase 1 applies `manual_tag` feedback first at the full existing caps
    (`max_relative_shift = 0.35`, `max_absolute_shift = 0.20`), keeping manual-only reranking
    byte-for-byte identical to the baseline and guaranteeing video rows never oppose or outvote
    even a single owner correction for the same predicted species.
  - Phase 2 applies `video_consensus` feedback only for predicted labels that have no owner
    corrections, capped strictly at `VIDEO_CONSENSUS_MAX_SHIFT_SCALE = 0.65` of the existing caps
    (at most `0.13` absolute and `22.75%` relative).

## 4. Schema Migration

`classification_feedback` already stores nullable `frigate_event` and non-null `source`. A single
reversible, idempotent Alembic migration adds two indexes:

- `idx_classification_feedback_event_source` on `(frigate_event, source)` for per-event withdrawal
  and deduplication.
- `idx_classification_feedback_source` on `(source, camera_name, model_id)` for per-source counts,
  weighted active camera/model aggregation, and scoped resets.

## 5. Status and Independent Reset API

- **`GET /api/classifier/status`** (owner-only personalization fields):
  - Existing fields retained: `personalized_rerank_enabled`, `personalization_min_feedback_tags`,
    `personalization_feedback_rows`, `personalization_active_camera_models` (now using weighted
    activation).
  - New fields: `personalization_manual_feedback_rows`, `personalization_video_feedback_rows`,
    `personalization_video_feedback_weight`.
- **`DELETE /api/maintenance/feedback/clear`** (owner-only):
  - Optional query parameter `source: "all" | "manual_tag" | "video_consensus"` (defaults to `"all"`).
  - Deletes only the requested source and returns `{status, message, deleted_count, source}`.
- **Settings UI**:
  - Reports owner-taught (`Your corrections`) and video-taught (`Video consensus`) counts separately
    under Naming threshold and Runtime diagnostics.
  - Offers independent destructive reset buttons under **Settings -> Storage & upkeep -> Delete data**
    to clear video-taught corrections alone, owner corrections alone, or both together, each behind
    an explicit confirmation dialog stating its exact scope.
