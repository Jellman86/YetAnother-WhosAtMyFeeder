import type { Detection } from '../api';

/**
 * An open record's snapshot and video readings (#804) are owner evidence the list reads leave out,
 * so the record reads them for itself. These two helpers decide when that read is due and what of
 * its answer the record takes.
 */

const RUNNING = new Set(['pending', 'processing']);

/**
 * What an owner's detail read of the readings depends on, or null when none is due: a guest is not
 * given the readings. A completion can arrive before the list catches up to the finished run.
 * The key moves when the record changes, its video reading changes, or its run settles, so an
 * unrelated live edit neither repeats nor cancels the read.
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
        settledVersion ?? null
    ]);
}

/**
 * `current` with the readings the detail read found, a missing one cleared, or `current` itself when
 * they are what it already shows. Only these fields are taken, so the read never undoes an edit the
 * record made while it was in flight.
 */
export function withReadings(current: Detection, detail: Detection): Detection {
    const readings = {
        reading_agreement: detail.reading_agreement ?? null,
        snapshot_reading: detail.snapshot_reading ?? null,
        video_reading: detail.video_reading ?? null
    };
    const shown = {
        reading_agreement: current.reading_agreement ?? null,
        snapshot_reading: current.snapshot_reading ?? null,
        video_reading: current.video_reading ?? null
    };
    return JSON.stringify(readings) === JSON.stringify(shown) ? current : { ...current, ...readings };
}
