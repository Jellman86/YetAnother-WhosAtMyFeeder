import { describe, expect, it } from 'vitest';
import {
    createCoalescedReader,
    finishedBefore,
    newerReading,
    noLongerWaiting,
    unknownTo,
    waitingBeyond,
    withoutKnownWrites,
    writeSettled,
    writeStarted,
    type QueueReading,
    type LocalWrite
} from './review-reading';

const reading = (ids: string[], startedAt: number, total = ids.length): QueueReading => ({
    eventIds: new Set(ids),
    total,
    complete: total <= ids.length,
    startedAt
});

describe('which reading counts', () => {
    it('keeps the reading that began last, whatever order the answers come back in', () => {
        const older = reading(['alpha', 'bravo'], 2);
        const newer = reading(['bravo'], 5);

        expect(newerReading(older, newer)).toBe(newer);
        expect(newerReading(newer, older)).toBe(newer);
        expect(newerReading(null, older)).toBe(older);
    });
});

describe('local writes against a reading', () => {
    it('treats a capture with a write in flight, or one settled after the reading began, as unknown to it', () => {
        let writes: readonly LocalWrite[] = [];
        writes = writeStarted(writes, 'alpha', 1, 3);
        writes = writeStarted(writes, 'bravo', 2, 4);
        writes = writeSettled(writes, 2, 6);

        expect([...unknownTo(writes, reading(['charlie'], 5))].sort()).toEqual(['alpha', 'bravo']);
        expect([...unknownTo(writes, reading(['charlie'], 7))]).toEqual(['alpha']);
        expect([...unknownTo(writes, null)].sort()).toEqual(['alpha', 'bravo']);
    });

    it('forgets the writes a reading already reflects', () => {
        let writes = writeStarted([], 'alpha', 1, 1);
        writes = writeSettled(writes, 1, 2);

        expect(withoutKnownWrites(writes, reading([], 3))).toEqual([]);
        expect(withoutKnownWrites(writes, reading([], 2))).toBe(writes);
    });
});

describe('noLongerWaiting', () => {
    it('names the captures a complete reading does not list and knows about', () => {
        const writes = writeStarted([], 'bravo', 1, 9);

        expect([...noLongerWaiting(['alpha', 'bravo', 'charlie'], reading(['charlie'], 5), writes)]).toEqual(['alpha']);
    });

    it('claims nothing from a capped reading or without one', () => {
        expect(noLongerWaiting(['alpha'], reading(['bravo'], 5, 600), []).size).toBe(0);
        expect(noLongerWaiting(['alpha'], null, []).size).toBe(0);
    });
});

describe('finishedBefore', () => {
    it('trusts a reading begun after the walkthrough finished with no write unknown to it', () => {
        expect(finishedBefore(reading([], 6), [], 5)).toBe(true);
        expect(finishedBefore(reading([], 4), [], 5)).toBe(false);
        expect(finishedBefore(reading([], 6), writeStarted([], 'alpha', 1, 7), 5)).toBe(false);
        expect(finishedBefore(null, [], 5)).toBe(false);
    });
});

describe('waitingBeyond', () => {
    it('counts every waiting capture except those still left for later in this walkthrough', () => {
        // Alpha was hidden here but shown again elsewhere: it waits, so it counts.
        expect(waitingBeyond(['bravo'], reading(['alpha', 'bravo'], 1))).toBe(1);
        expect(waitingBeyond([], reading([], 1))).toBe(0);
        expect(waitingBeyond(['bravo'], reading(['bravo'], 1, 4))).toBe(3);
    });
});

describe('createCoalescedReader', () => {
    function held() {
        const answers: Array<(value: string) => void> = [];
        const failures: Array<(error: unknown) => void> = [];
        const read = () => new Promise<string>((resolve, reject) => { answers.push(resolve); failures.push(reject); });
        return { answers, failures, read };
    }
    const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

    it('keeps one read in flight and runs one more after it, however often it is asked', async () => {
        const { answers, read } = held();
        const applied: string[] = [];
        const reader = createCoalescedReader(read, (value) => applied.push(value), () => undefined);

        reader.request();
        reader.request();
        reader.request();
        expect(answers).toHaveLength(1);

        answers[0]('first');
        await settle();
        expect(applied).toEqual(['first']);
        expect(answers).toHaveLength(2);
        answers[1]('second');
        await settle();
        expect(applied).toEqual(['first', 'second']);
        expect(answers).toHaveLength(2);
    });

    it('reports a failed read only when no newer read is waiting to run', async () => {
        const { answers, failures, read } = held();
        const failed: unknown[] = [];
        const reader = createCoalescedReader(read, () => undefined, (error) => failed.push(error));

        reader.request();
        reader.request();
        failures[0]('offline');
        await settle();
        expect(failed).toEqual([]);
        failures[1]('still offline');
        await settle();
        expect(failed).toEqual(['still offline']);
        reader.request();
        answers[2]('back');
        await settle();
        expect(answers).toHaveLength(3);
    });
});
