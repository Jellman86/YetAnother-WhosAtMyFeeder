import type { ReviewQueueReading } from './review-queue';

/**
 * Skip for now, as it travels to the server (#1183). The walkthrough moves on at once; the skip is
 * saved behind it, one at a time and in the order the owner clicked, so the server's order is the
 * click order however slow one request is. A reading taken before a skip was saved does not know
 * about it yet, so the page applies the skips still on their way to every reading taken before
 * they settled: a reopened walkthrough agrees with the one just closed.
 *
 * Whether a capture still waits is never worked out here. A refused skip only says the server
 * would not defer it at that moment; the page then reads the queue again and acts on that.
 */

/** saved: the server has it. failed: it never arrived. refused: the server would not defer it then. */
export type SkipOutcome = 'saved' | 'failed' | 'refused';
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
                (deferred): SkipOutcome => (deferred ? 'saved' : 'refused'),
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

export function latestSkipStatuses(records: readonly SkipRecord[]): ReadonlyMap<string, SkipStatus> {
    return new Map(records.map((record) => [record.eventId, record.status]));
}

/** Whether a reading begun at `readingCount` was taken before this skip's answer came back. */
function unknownTo(record: SkipRecord, readingCount: number): boolean {
    return record.settledAt === null || record.settledAt >= readingCount;
}

/**
 * The reading in the order the server will list it once the skips it did not know about have
 * arrived: those still saving or saved since go to the back, in click order. A skip that was
 * refused or failed changes nothing.
 */
export function withSkipsApplied(
    reading: ReviewQueueReading,
    records: readonly SkipRecord[],
    readingCount: number
): ReviewQueueReading {
    const toBack = records
        .filter((record) => (record.status === 'saving' || record.status === 'saved') && unknownTo(record, readingCount))
        .map((record) => record.eventId);
    if (toBack.length === 0) return reading;
    const back = new Set(toBack);
    const entries = [
        ...reading.entries.filter((entry) => !back.has(entry.detection.frigate_event)),
        ...toBack.flatMap((eventId) => reading.entries.filter((entry) => entry.detection.frigate_event === eventId))
    ];
    return entries.every((entry, at) => entry === reading.entries[at]) ? reading : { ...reading, entries };
}

/** What the server listed as waiting, read when no decision was on its way. */
export interface WaitingReading {
    readonly eventIds: ReadonlySet<string>;
    readonly total: number;
    /** Whether the list holds everything waiting, so a capture missing from it no longer waits. */
    readonly complete: boolean;
    /** Which read this is; a later one never loses to an earlier one. */
    readonly request: number;
}

export function waitingFrom(reading: ReviewQueueReading, request: number): WaitingReading {
    return {
        eventIds: new Set(reading.entries.map((entry) => entry.detection.frigate_event)),
        total: reading.total,
        complete: reading.total <= reading.entries.length,
        request
    };
}

/** The captures of `eventIds` the server no longer lists, when its list is the whole queue. */
export function noLongerWaiting(eventIds: readonly string[], waiting: WaitingReading | null): ReadonlySet<string> {
    if (!waiting?.complete) return new Set();
    return new Set(eventIds.filter((eventId) => !waiting.eventIds.has(eventId)));
}

/** How many captures the server lists that the walkthrough does not hold. */
export function waitingBeyond(eventIds: readonly string[], waiting: WaitingReading): number {
    return Math.max(waiting.total - eventIds.filter((eventId) => waiting.eventIds.has(eventId)).length, 0);
}
