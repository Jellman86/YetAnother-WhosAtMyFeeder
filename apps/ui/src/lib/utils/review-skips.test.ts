import { describe, expect, it } from 'vitest';
import type { Detection } from '../api';
import type { ReviewQueueReading } from './review-queue';
import {
    latestSkipStatuses,
    noLongerWaiting,
    serializeSkipWrites,
    skipSettled,
    skipStarted,
    waitingBeyond,
    waitingFrom,
    withSkipsApplied,
    type SkipRecord
} from './review-skips';

function reading(...ids: string[]): ReviewQueueReading {
    return {
        entries: ids.map((id) => ({ detection: { frigate_event: id } as Detection, reason: 'unknown_species', sightings: null })),
        total: ids.length + 10
    };
}

const order = (value: ReviewQueueReading): string[] => value.entries.map((entry) => entry.detection.frigate_event);

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void; reject: (error: unknown) => void } {
    let resolve: (value: T) => void = () => undefined;
    let reject: (error: unknown) => void = () => undefined;
    const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
    return { promise, resolve, reject };
}

describe('serializeSkipWrites (#1183)', () => {
    it('sends each skip only after the one before it has finished, so the server keeps click order', async () => {
        const started: string[] = [];
        const held = new Map<string, ReturnType<typeof deferred<boolean>>>();
        const write = serializeSkipWrites((id) => {
            started.push(id);
            const gate = deferred<boolean>();
            held.set(id, gate);
            return gate.promise;
        });

        const alpha = write('alpha');
        const bravo = write('bravo');
        await Promise.resolve();
        await Promise.resolve();
        expect(started).toEqual(['alpha']);

        held.get('alpha')?.resolve(true);
        await expect(alpha).resolves.toBe('saved');
        await Promise.resolve();
        expect(started).toEqual(['alpha', 'bravo']);
        held.get('bravo')?.resolve(true);
        await expect(bravo).resolves.toBe('saved');
    });

    it('does not let a failed skip hold up the ones after it', async () => {
        const write = serializeSkipWrites(async (id) => {
            if (id === 'alpha') throw new Error('offline');
            return true;
        });

        const outcomes = await Promise.all([write('alpha'), write('bravo')]);

        expect(outcomes).toEqual(['failed', 'saved']);
    });

    it('reports a skip the server would not defer as refused, leaving whether it waits to a fresh read', async () => {
        const write = serializeSkipWrites(async () => false);

        await expect(write('alpha')).resolves.toBe('refused');
    });
});

describe('skip records', () => {
    it('keeps one record per capture, for its latest skip, in click order', () => {
        let records: readonly SkipRecord[] = [];
        records = skipStarted(records, 'alpha', 1);
        records = skipStarted(records, 'bravo', 2);
        records = skipStarted(records, 'alpha', 3);

        expect(records.map((record) => [record.eventId, record.ticket, record.status])).toEqual([
            ['bravo', 2, 'saving'],
            ['alpha', 3, 'saving']
        ]);
    });

    it('settles only the skip it belongs to, not a newer one of the same capture', () => {
        let records = skipStarted(skipStarted([], 'alpha', 1), 'alpha', 2);
        records = skipSettled(records, 1, 'failed', 5);

        expect(records).toEqual([{ eventId: 'alpha', ticket: 2, status: 'saving', settledAt: null }]);
        records = skipSettled(records, 2, 'saved', 6);
        expect(records).toEqual([{ eventId: 'alpha', ticket: 2, status: 'saved', settledAt: 6 }]);
    });

    it('reads the latest status of each capture', () => {
        let records = skipStarted(skipStarted([], 'alpha', 1), 'bravo', 2);
        records = skipSettled(records, 2, 'failed', 3);

        expect([...latestSkipStatuses(records)]).toEqual([['alpha', 'saving'], ['bravo', 'failed']]);
    });
});

describe('withSkipsApplied', () => {
    it('sends a skip still being saved to the back of a reading taken before the server had it', () => {
        const records = skipStarted([], 'alpha', 1);

        expect(order(withSkipsApplied(reading('alpha', 'bravo', 'charlie'), records, 4))).toEqual(['bravo', 'charlie', 'alpha']);
    });

    it('keeps the click order of several skips still on their way', () => {
        const records = skipStarted(skipStarted([], 'bravo', 1), 'alpha', 2);

        expect(order(withSkipsApplied(reading('alpha', 'bravo', 'charlie'), records, 4))).toEqual(['charlie', 'bravo', 'alpha']);
    });

    it('trusts a reading taken after a skip was saved', () => {
        const records = skipSettled(skipStarted([], 'alpha', 1), 1, 'saved', 3);

        // Read 3 began before the skip was saved; read 4 after it.
        expect(order(withSkipsApplied(reading('alpha', 'bravo'), records, 3))).toEqual(['bravo', 'alpha']);
        expect(order(withSkipsApplied(reading('alpha', 'bravo'), records, 4))).toEqual(['alpha', 'bravo']);
    });

    it('leaves a capture whose skip was not saved where the server put it', () => {
        const records = skipSettled(skipStarted([], 'alpha', 1), 1, 'failed', 3);

        expect(order(withSkipsApplied(reading('alpha', 'bravo'), records, 2))).toEqual(['alpha', 'bravo']);
    });

    it('leaves a refused skip where the server put it: only a fresh read says whether it still waits', () => {
        const records = skipSettled(skipStarted([], 'alpha', 1), 1, 'refused', 3);

        expect(order(withSkipsApplied(reading('alpha', 'bravo'), records, 2))).toEqual(['alpha', 'bravo']);
    });

    it('returns the reading itself when no skip changes it', () => {
        const value = reading('alpha');
        expect(withSkipsApplied(value, [], 1)).toBe(value);
    });
});

describe('what the server says waits', () => {
    it('names the captures a complete list no longer holds', () => {
        const waiting = waitingFrom({ ...reading('bravo'), total: 1 }, 1);

        expect([...noLongerWaiting(['alpha', 'bravo'], waiting)]).toEqual(['alpha']);
    });

    it('claims nothing from a list that could not hold everything waiting', () => {
        const waiting = waitingFrom(reading('bravo'), 1);

        expect(waiting.complete).toBe(false);
        expect(noLongerWaiting(['alpha', 'bravo'], waiting).size).toBe(0);
        expect(noLongerWaiting(['alpha'], null).size).toBe(0);
    });

    it('counts what waits beyond the walkthrough', () => {
        const waiting = waitingFrom({ ...reading('alpha', 'charlie'), total: 5 }, 1);

        expect(waitingBeyond(['alpha', 'bravo'], waiting)).toBe(4);
        expect(waitingBeyond(['alpha', 'charlie'], waitingFrom({ ...reading('alpha', 'charlie'), total: 2 }, 2))).toBe(0);
    });
});
