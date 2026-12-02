import type { ReviewQueueReading } from './review-queue';

/**
 * What Needs your call knows about the queue while the owner works through it (#1183): the
 * server's latest reading, and the decisions this page has written since. Nothing else.
 *
 * One clock orders both. Each reading records when it began; each write when it began and settled.
 * A capture whose write is still on its way, or settled after a reading began, is unknown to that
 * reading: its absence there says nothing. Any other absence from a complete reading means the
 * capture no longer waits. Whichever reading began last counts, whatever order answers arrive in.
 */

export interface QueueReading {
    readonly eventIds: ReadonlySet<string>;
    readonly total: number;
    /** Whether the reading lists everything waiting, so a capture missing from it no longer waits. */
    readonly complete: boolean;
    readonly startedAt: number;
}

export interface LocalWrite {
    readonly eventId: string;
    readonly ticket: number;
    readonly startedAt: number;
    readonly settledAt: number | null;
}

export function readingFrom(reading: ReviewQueueReading, startedAt: number): QueueReading {
    return {
        eventIds: new Set(reading.entries.map((entry) => entry.detection.frigate_event)),
        total: reading.total,
        complete: reading.total <= reading.entries.length,
        startedAt
    };
}

export function newerReading(current: QueueReading | null, next: QueueReading): QueueReading {
    return current !== null && current.startedAt > next.startedAt ? current : next;
}

export function writeStarted(writes: readonly LocalWrite[], eventId: string, ticket: number, at: number): readonly LocalWrite[] {
    return [...writes, { eventId, ticket, startedAt: at, settledAt: null }];
}

export function writeSettled(writes: readonly LocalWrite[], ticket: number, at: number): readonly LocalWrite[] {
    return writes.map((write) => (write.ticket === ticket ? { ...write, settledAt: at } : write));
}

function knownTo(write: LocalWrite, reading: QueueReading | null): boolean {
    return reading !== null && write.settledAt !== null && write.settledAt < reading.startedAt;
}

/** The captures whose latest state this reading cannot know. */
export function unknownTo(writes: readonly LocalWrite[], reading: QueueReading | null): ReadonlySet<string> {
    return new Set(writes.filter((write) => !knownTo(write, reading)).map((write) => write.eventId));
}

/** The writes still worth remembering once a reading reflects the rest. */
export function withoutKnownWrites(writes: readonly LocalWrite[], reading: QueueReading): readonly LocalWrite[] {
    return writes.some((write) => knownTo(write, reading)) ? writes.filter((write) => !knownTo(write, reading)) : writes;
}

/** The captures of `eventIds` that no longer wait, by a complete reading that knows about them. */
export function noLongerWaiting(
    eventIds: readonly string[],
    reading: QueueReading | null,
    writes: readonly LocalWrite[]
): ReadonlySet<string> {
    if (!reading?.complete) return new Set();
    const unknown = unknownTo(writes, reading);
    return new Set(eventIds.filter((eventId) => !reading.eventIds.has(eventId) && !unknown.has(eventId)));
}

/** Whether a reading can say what waits now that the walkthrough finished at `finishedAt`. */
export function finishedBefore(reading: QueueReading | null, writes: readonly LocalWrite[], finishedAt: number): boolean {
    return reading !== null && reading.startedAt > finishedAt && unknownTo(writes, reading).size === 0;
}

/** Everything the reading says waits, except the captures this walkthrough left for later. */
export function waitingBeyond(leftForLater: readonly string[], reading: QueueReading): number {
    return Math.max(reading.total - leftForLater.filter((eventId) => reading.eventIds.has(eventId)).length, 0);
}

export interface CoalescedReader {
    /** Read now, or once the read in flight answers. Never more than one read in flight. */
    request(): void;
}

/** At most one read in flight and one more waiting, so the latest request is always answered. */
export function createCoalescedReader<T>(
    read: () => Promise<T>,
    apply: (value: T) => void,
    fail: (error: unknown) => void
): CoalescedReader {
    let inFlight = false;
    let again = false;
    function start(): void {
        inFlight = true;
        again = false;
        read().then(
            (value) => {
                inFlight = false;
                apply(value);
                if (again) start();
            },
            (error: unknown) => {
                inFlight = false;
                if (again) start();
                else fail(error);
            }
        );
    }
    return {
        request(): void {
            if (inFlight) again = true;
            else start();
        }
    };
}
