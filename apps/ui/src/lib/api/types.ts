import type { components } from './generated/openapi';

export interface Detection {
    classification_input?: components['schemas']['ClassificationEvidence'] | null;
    initial_classification_input?: components['schemas']['ClassificationEvidence'] | null;
    id?: number;
    frigate_event: string;
    observation_source?: 'frigate' | 'manual_upload';
    observation_notes?: string | null;
    observation_latitude?: number | null;
    observation_longitude?: number | null;
    observation_location_source?: 'image_metadata' | 'manual_pin' | null;
    display_name: string;
    score: number;
    detection_time: string;
    camera_name: string;
    detection_index?: number;
    category_name?: string | null;
    has_clip?: boolean;
    has_snapshot?: boolean;
    has_frigate_event?: boolean;
    /** What Frigate answered when asked about the event; only `not_found` means it is gone. */
    frigate_event_check?: 'found' | 'not_found' | 'unreachable' | 'timed_out' | 'unauthorized' | 'failed' | 'not_checked';
    frigate_status?: 'present' | 'missing' | string;
    frigate_missing_since?: string | null;
    frigate_last_checked_at?: string | null;
    frigate_last_error?: string | null;
    is_hidden?: boolean;
    /** Owner-only: named as a species the owner checks first, and outside history until they decide (#1389). */
    held_for_review?: boolean;
    is_favorite?: boolean;
    /** The favourite's archive: pending, durable, unavailable or failed; null when not a favourite (#178). */
    archive_state?: 'pending' | 'durable' | 'unavailable' | 'failed' | null;
    frigate_score?: number;
    sub_label?: string;
    manual_tagged?: boolean;
    audio_confirmed?: boolean;
    audio_species?: string;
    audio_score?: number;
    audio_context_species?: string[] | null;
    temperature?: number;
    weather_condition?: string;
    weather_cloud_cover?: number;
    weather_wind_speed?: number;
    weather_wind_direction?: number;
    weather_precipitation?: number;
    weather_rain?: number;
    weather_snowfall?: number;
    /** Light level in lx measured at the detection; absent when none was measured. */
    illuminance_lux?: number;
    scientific_name?: string | null;
    common_name?: string | null;
    taxa_id?: number | null;
    /** The species catalogue's opaque identity, the one a visit is grouped by. */
    species_id?: number | null;
    /** Owner-only: identifier of the model that produced the current species name (#1216). */
    model_id?: string | null;
    /** Owner-only: human-readable display name of the model that produced the current species name (#1216). */
    model_name?: string | null;
    /** Owner-only: species catalogue artifact row id for the producing model, when known (#1216). */
    model_artifact_id?: number | null;
    /** Owner-only: raw output index on the producing model, when known (#1216). */
    model_output_index?: number | null;
    video_classification_score?: number;
    video_classification_label?: string;
    video_classification_timestamp?: string;
    video_classification_status?: 'pending' | 'processing' | 'completed' | 'failed' | null;
    video_classification_error?: string | null;
    video_classification_provider?: string | null;
    video_classification_backend?: string | null;
    video_classification_model_id?: string | null;
    video_classification_model_name?: string | null;
    video_classification_input_source?: string | null;
    video_classification_diagnostics?: VideoClassificationDiagnostics | null;
    /** Owner-only: whether the snapshot and video readings name the same bird; null when never compared (#804). */
    reading_agreement?: components['schemas']['DetectionResponse']['reading_agreement'];
    /** Owner-only, given when the two readings disagree: each reading, named in the reader's language. */
    snapshot_reading?: components['schemas']['ClassificationReading'] | null;
    video_reading?: components['schemas']['ClassificationReading'] | null;
    video_result_blocked?: boolean;
    ai_analysis?: string | null;
    ai_analysis_timestamp?: string | null;
    /** Owner-only localized birds of this capture; absent or null when none are stored, which is not zero. */
    bird_summary?: components['schemas']['DetectionBirdSummary'] | null;
}

interface VideoClassificationCandidateEvidence {
    label: string;
    supporting_frames: number;
    support_ratio: number;
    median_score: number;
    pooled_frames?: number;
}

export interface VideoClassificationSourceEvidence {
    reason: string;
    evaluated_frames: number;
    independent_frames?: number;
    confident_frames: number;
    required_supporting_frames: number;
    confident_coverage_ratio?: number;
    top_candidates: VideoClassificationCandidateEvidence[];
    top_observations?: VideoClassificationCandidateEvidence[];
}

export interface VideoClassificationDiagnostics {
    version: number;
    outcome: 'accepted' | 'abstained';
    reason: string;
    sampled_frames: number;
    processed_frames: number;
    minimum_frame_score: number;
    aggregation?: string;
    maximum_pooled_frames?: number;
    minimum_frame_separation_seconds?: number;
    sources: Record<string, VideoClassificationSourceEvidence>;
}
