import type { Detection } from './api';

export type DetectionClassificationSource = 'snapshot' | 'manual' | 'video';
export type ClassificationInputKind = 'video_crop' | 'video_full' | 'snapshot_crop' | 'snapshot_full' | 'upstream' | 'unknown';

const VIDEO_CROP_SOURCES = new Set(['frigate_hint_crop', 'frigate_region_crop', 'model_crop', 'provided_crop']);
const VIDEO_FULL_SOURCES = new Set(['full_frame']);
const SNAPSHOT_CROP_SOURCES = new Set([
    'frigate_snapshot_cropped',
    'high_quality_bird_crop',
    'video_evidence_crop',
    'snapshot_frigate_hint_crop',
    'snapshot_model_crop',
    'hq_candidate_frigate_hint_crop',
    'hq_candidate_model_crop'
]);
const SNAPSHOT_FULL_SOURCES = new Set([
    'cached_snapshot_unknown',
    'frigate_snapshot',
    'frigate_snapshot_uncropped',
    'frigate_recording_frame',
    'frigate_thumbnail',
    'high_quality_snapshot',
    'video_evidence_full_frame',
    'hq_candidate_full_frame'
]);
const UPSTREAM_SOURCES = new Set(['frigate_sublabel']);
const SETTLED_AUTO_VIDEO_REASONS = new Set(['auto_video_off', 'auto_video_backlog_expired']);

export function isSettledAutoVideoReason(
    error: string | null | undefined
): error is 'auto_video_off' | 'auto_video_backlog_expired' {
    return typeof error === 'string' && SETTLED_AUTO_VIDEO_REASONS.has(error.trim());
}

export function isVideoAnalysisSettledAuto(detection: Detection): boolean {
    if (getDetectionClassificationSource(detection) === 'manual') return false;
    if ((detection.video_classification_status ?? '').trim() !== '') return false;
    return isSettledAutoVideoReason(detection.video_classification_error);
}

function normalizeSourceLabel(value: unknown): string {
    if (typeof value !== 'string') return '';
    let normalized = value.trim().toLowerCase();
    if (!normalized) return '';

    // Mirror the backend's collapsed-label behavior for variant suffixes.
    let next = normalized.replace(/\s*\([^()]*\)\s*$/u, '').trim();
    while (next && next !== normalized) {
        normalized = next;
        next = normalized.replace(/\s*\([^()]*\)\s*$/u, '').trim();
    }
    return normalized;
}

export function getDetectionClassificationSource(detection: Detection): DetectionClassificationSource {
    const currentCategory = normalizeSourceLabel(detection.category_name);
    const videoLabel = normalizeSourceLabel(detection.video_classification_label);
    const videoCompleted = String(detection.video_classification_status ?? '').trim().toLowerCase() === 'completed';

    const inputKind = getClassificationInputKind(detection.video_classification_input_source);
    const videoEvidence = inputKind === 'video_crop' || inputKind === 'video_full' || inputKind === 'unknown';

    if (videoCompleted && videoEvidence && currentCategory && videoLabel && currentCategory === videoLabel) {
        return 'video';
    }

    if (detection.manual_tagged) {
        return 'manual';
    }

    return 'snapshot';
}

export function shouldShowVideoStatusNotice(
    detection: Detection,
    missingEventNoticeVisible: boolean
): boolean {
    const classificationSource = getDetectionClassificationSource(detection);
    if (classificationSource === 'manual') return false;

    const status = String(detection.video_classification_status ?? '').trim().toLowerCase();
    const error = String(detection.video_classification_error ?? '').trim();
    if (status === 'failed' && error) return true;
    if (isVideoAnalysisSettledAuto(detection)) return true;

    return classificationSource === 'snapshot' && missingEventNoticeVisible;
}

export function getClassificationInputKind(value: unknown): ClassificationInputKind {
    const source = typeof value === 'string' ? value.trim().toLowerCase() : '';
    if (VIDEO_CROP_SOURCES.has(source)) return 'video_crop';
    if (VIDEO_FULL_SOURCES.has(source)) return 'video_full';
    if (SNAPSHOT_CROP_SOURCES.has(source)) return 'snapshot_crop';
    if (SNAPSHOT_FULL_SOURCES.has(source)) return 'snapshot_full';
    if (UPSTREAM_SOURCES.has(source)) return 'upstream';
    return 'unknown';
}
