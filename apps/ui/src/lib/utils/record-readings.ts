import type { Detection } from '../api';
import { isOlderVideoReading } from './detection-sync';
import { speciesWasRejected } from './review-queue';

/**
 * An open record's snapshot and video readings (#804) are owner evidence the list reads leave out,
 * so the record reads them for itself. These two helpers decide when that read is due and what of
 * its answer the record takes.
 */

const RUNNING = new Set(['pending', 'processing']);

/**
 * What an owner's detail read of the readings depends on, or null when none is due: a guest is not
 * given the readings. A completion can arrive before the list catches up to the finished run.
 * The key moves when the record changes, its video reading changes, its run settles, or its species
 * is blocked or unblocked (the snapshot reading goes and returns with the name), so an unrelated
 * live edit neither repeats nor cancels the read.
 */
export function readingsReadKey(detection: Detection, settledVersion: number | undefined, isOwner: boolean): string | null {
    if (!isOwner) return null;
    if (settledVersion === undefined && RUNNING.has(String(detection.video_classification_status ?? ''))) return null;
    return JSON.stringify([
        detection.frigate_event,
        detection.video_classification_status ?? null,
        detection.video_classification_timestamp ?? null,
        detection.video_classification_label ?? null,
        detection.video_classification_score ?? null,
        settledVersion ?? null,
        speciesWasRejected(detection)
    ]);
}

/** The video reading's own fields, taken with its comparison so the record shows them together. */
const VIDEO_READING_FIELDS = [
    'video_classification_status',
    'video_classification_label',
    'video_classification_score',
    'video_classification_timestamp',
    'video_classification_error',
    'video_classification_provider',
    'video_classification_backend',
    'video_classification_model_id',
    'video_classification_model_name',
    'video_classification_input_source',
    'video_classification_diagnostics'
] as const satisfies readonly (keyof Detection)[];

const MODEL_PROVENANCE_FIELDS = [
    'model_id',
    'model_name',
    'model_artifact_id',
    'model_output_index'
] as const satisfies readonly (keyof Detection)[];

/**
 * `current` with the video reading, its comparison, and model provenance from the detail read, a
 * missing one cleared, or `current` itself when they are what it already shows, or when the answer
 * describes an older video reading than the record already has. Nothing else is taken, so the read
 * never undoes an owner edit made while it was in flight.
 */
export function withReadings(current: Detection, detail: Detection): Detection {
    if (isOlderVideoReading(current, detail)) return current;
    const preserveOwnerRename = Boolean(current.manual_tagged && !detail.manual_tagged);
    const pick = (source: Detection, includeProvenance: boolean): Partial<Detection> => ({
        ...Object.fromEntries(VIDEO_READING_FIELDS.map((field) => [field, source[field] ?? null])),
        ...(includeProvenance
            ? Object.fromEntries(MODEL_PROVENANCE_FIELDS.map((field) => [field, source[field] ?? null]))
            : {}),
        reading_agreement: source.reading_agreement ?? null,
        snapshot_reading: source.snapshot_reading ?? null,
        video_reading: source.video_reading ?? null
    });
    const includeProvenance = !preserveOwnerRename;
    const taken = pick(detail, includeProvenance);
    return JSON.stringify(taken) === JSON.stringify(pick(current, includeProvenance))
        ? current
        : ({ ...current, ...taken } as Detection);
}
