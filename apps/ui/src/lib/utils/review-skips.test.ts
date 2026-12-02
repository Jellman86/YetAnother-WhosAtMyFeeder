import { describe, expect, it } from 'vitest';
import type { Detection } from '../api';
import type { ReviewQueueReading } from './review-queue';
import {
    latestSkipStatuses,
    retiredSince,
    serializeSkipWrites,
    skipSettled,
    skipStarted,
    skipsSuperseded,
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

    it('reports a capture the server would not defer, because it was already decided, as retired', async () => {
        const write = serializeSkipWrites(async () => false);

        await expect(write('alpha')).resolves.toBe('retired');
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

    it('takes a capture the server said was already decided out of a reading from before, and out of the count', () => {
        const records = skipSettled(skipStarted([], 'alpha', 1), 1, 'retired', 3);

        const stale = withSkipsApplied(reading('alpha', 'bravo'), records, 2);
        expect(order(stale)).toEqual(['bravo']);
        expect(stale.total).toBe(11);
        expect(order(withSkipsApplied(reading('alpha', 'bravo'), records, 4))).toEqual(['alpha', 'bravo']);
    });

    it('returns the reading itself when no skip changes it', () => {
        const value = reading('alpha');
        expect(withSkipsApplied(value, [], 1)).toBe(value);
    });
});

describe('retiredSince', () => {
    it('names the captures retired after a reading began', () => {
        let records = skipStarted(skipStarted([], 'alpha', 1), 'bravo', 2);
        records = skipSettled(records, 1, 'retired', 2);
        records = skipSettled(records, 2, 'retired', 5);

        expect([...retiredSince(records, 3)]).toEqual(['bravo']);
    });
});

describe('skipsSuperseded', () => {
    it('turns a refusal caused by a decision since undone into a skip that was not saved', () => {
        let records = skipStarted(skipStarted([], 'alpha', 1), 'bravo', 2);
        records = skipSettled(records, 1, 'retired', 3);
        records = skipSettled(records, 2, 'retired', 3);

        records = skipsSuperseded(records, 'alpha', 2);

        expect([...latestSkipStatuses(records)]).toEqual([['alpha', 'failed'], ['bravo', 'retired']]);
        expect([...retiredSince(records, 0)]).toEqual(['bravo']);
    });

    it('leaves a newer skip of the same capture alone', () => {
        const records = skipSettled(skipStarted([], 'alpha', 5), 5, 'retired', 3);

        expect(skipsSuperseded(records, 'alpha', 4)).toBe(records);
    });
});
