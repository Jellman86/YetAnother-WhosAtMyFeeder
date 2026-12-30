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
5. **Above confidence floor**: the consensus median score is finite and at least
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
7. **One row per detection**: inserting a `video_consensus` row replaces any earlier
   `video_consensus` row for the same `frigate_event`. If a later video run agrees with the initial
   identification, any prior `video_consensus` row for that `frigate_event` is withdrawn.

## 2. Owner Precedence and Automatic Withdrawal

- **Never record against owner decisions**: `apply_video_result` and
  `DetectionRepository.insert_classification_feedback` refuse to insert `video_consensus` feedback
  when the detection has `manual_tagged = 1`, has a row in `detection_species_choices`, or already
  has a `manual_tag` row in `classification_feedback` for that `frigate_event`.
- **Automatic withdrawal on owner edits**: `apply_manual_species_tag`,
  `confirm_manual_species_tag`, and `reject_species` delete any `source = 'video_consensus'` row
  for that `frigate_event` inside the same database transaction.
- **Read-time guard**: `PersonalizationService` ignores any `video_consensus` row whose
  `frigate_event` belongs to a `manual_tagged = 1` detection or also has a `manual_tag` feedback
  row.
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
  (`exp(-ln(2) / half_life_days * age_days)`). Each row contributes `source_weight * decay_weight`.
- **Bounds and video ceiling**: overall shifts stay strictly within `max_relative_shift = 0.35` and
  `max_absolute_shift = 0.20`. For a predicted label with decayed manual weight `m`, the shift cap
  scales smoothly from `VIDEO_CONSENSUS_MAX_SHIFT_SCALE = 0.65` at `m = 0` toward `1.0` as manual
  support grows (`0.65 + 0.35 * (1 - exp(-m / 3.0))`). Pure video feedback therefore stays strictly
  below manual feedback (at most 65% of the cap, e.g. 0.13 absolute), while adding agreeing video
  evidence never reduces an owner-established shift.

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
