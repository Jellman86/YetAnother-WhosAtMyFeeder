import type { ReviewQueueReading } from './review-queue';

/**
 * Skip for now, as it travels to the server (#1183). The walkthrough moves on at once; the skip is
 * saved behind it, one at a time and in the order the owner clicked, so the server's order is the
 * click order however slow one request is. A reading taken before a skip was saved does not know
 * about it yet, so the page applies the skips still on their way to every reading taken before
 * they settled: a reopened walkthrough agrees with the one just closed.
 */

/** saved: the server has it. failed: it never arrived. retired: already decided elsewhere, so it no longer waits. */
export type SkipOutcome = 'saved' | 'failed' | 'retired';
export type SkipStatus = 'saving' | SkipOutcome;

export interface SkipRecord {
    readonly eventId: string;
    /** Which click this is, so an older skip's answer never settles a newer skip of the same capture. */
    readonly ticket: number;
    readonly status: SkipStatus;
    /** The reading count when the answer came back; a reading begun after it already reflects it. */
    readonly settledAt: number | null;
}

/** Each write starts once the one before it has finished, whether it was saved or not. */
export function serializeSkipWrites(write: (eventId: string) => Promise<boolean>): (eventId: string) => Promise<SkipOutcome> {
    let last: Promise<unknown> = Promise.resolve();
    return (eventId) => {
        const outcome = last.then(
            () => write(eventId).then(
                (deferred): SkipOutcome => (deferred ? 'saved' : 'retired'),
                (): SkipOutcome => 'failed'
            )
        );
        last = outcome;
        return outcome;
    };
}

/** A new skip of a capture replaces its older record and goes to the end, where the click put it. */
export function skipStarted(records: readonly SkipRecord[], eventId: string, ticket: number): readonly SkipRecord[] {
    return [...records.filter((record) => record.eventId !== eventId), { eventId, ticket, status: 'saving', settledAt: null }];
}

export function skipSettled(
    records: readonly SkipRecord[],
    ticket: number,
    outcome: SkipOutcome,
    readingCount: number
): readonly SkipRecord[] {
    if (!records.some((record) => record.ticket === ticket)) return records;
    return records.map((record) => (record.ticket === ticket ? { ...record, status: outcome, settledAt: readingCount } : record));
}

/**
 * After a decision is undone, a refusal of an earlier skip of that capture no longer stands: the
 * decision that caused it is gone and the capture waits again. Its skip was not saved, so it is
 * recorded as one that never arrived. Skips after `upToTicket` are left alone.
 */
export function skipsSuperseded(records: readonly SkipRecord[], eventId: string, upToTicket: number): readonly SkipRecord[] {
    const superseded = (record: SkipRecord): boolean =>
        record.eventId === eventId && record.ticket <= upToTicket && record.status === 'retired';
    if (!records.some(superseded)) return records;
    return records.map((record) => (superseded(record) ? { ...record, status: 'failed' } : record));
}

export function latestSkipStatuses(records: readonly SkipRecord[]): ReadonlyMap<string, SkipStatus> {
    return new Map(records.map((record) => [record.eventId, record.status]));
}

/** Whether a reading begun at `readingCount` was taken before this skip's answer came back. */
function unknownTo(record: SkipRecord, readingCount: number): boolean {
    return record.settledAt === null || record.settledAt >= readingCount;
}

/** Captures the server said were already decided, after the reading begun at `readingCount`. */
export function retiredSince(records: readonly SkipRecord[], readingCount: number): ReadonlySet<string> {
    return new Set(
        records
            .filter((record) => record.status === 'retired' && record.settledAt !== null && record.settledAt >= readingCount)
            .map((record) => record.eventId)
    );
}

/**
 * The reading as the server will list it once the skips it did not know about have arrived:
 * those still saving or saved since go to the back in click order, and a capture already decided
 * elsewhere leaves, and leaves the count. A failed skip changes nothing.
 */
export function withSkipsApplied(
    reading: ReviewQueueReading,
    records: readonly SkipRecord[],
    readingCount: number
): ReviewQueueReading {
    const unknown = records.filter((record) => record.status !== 'failed' && unknownTo(record, readingCount));
    if (unknown.length === 0) return reading;
    const retired = new Set(unknown.filter((record) => record.status === 'retired').map((record) => record.eventId));
    const toBack = unknown.filter((record) => record.status !== 'retired').map((record) => record.eventId);
    const kept = reading.entries.filter((entry) => !retired.has(entry.detection.frigate_event));
    const back = new Set(toBack);
    const entries = [
        ...kept.filter((entry) => !back.has(entry.detection.frigate_event)),
        ...toBack.flatMap((eventId) => kept.filter((entry) => entry.detection.frigate_event === eventId))
    ];
    const removed = reading.entries.length - kept.length;
    if (removed === 0) {
        return entries.every((entry, at) => entry === reading.entries[at]) ? reading : { ...reading, entries };
    }
    // As when a decision is taken here: the split counts are the server's to give again.
    return { entries, total: Math.max(reading.total - removed, 0) };
}
