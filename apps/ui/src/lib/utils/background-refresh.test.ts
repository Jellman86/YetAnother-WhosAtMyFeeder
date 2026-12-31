import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createBackgroundRefresh, createReadsUnderWay } from './background-refresh';

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

/** Runs that last until the test ends them, each with the signal it was given. */
function slowRuns() {
    const runs: { signal: AbortSignal; end: () => void }[] = [];
    const run = (signal: AbortSignal) => new Promise<void>((resolve) => { runs.push({ signal, end: resolve }); });
    return { runs, run };
}

describe('work a page does for itself', () => {
    it('gathers a burst into one run', async () => {
        const run = vi.fn();
        const refresh = createBackgroundRefresh({ delayMs: 700, busy: () => false, run });
        for (let i = 0; i < 5; i += 1) refresh.schedule();
        await vi.advanceTimersByTimeAsync(700);
        expect(run).toHaveBeenCalledTimes(1);
        refresh.schedule();
        await vi.advanceTimersByTimeAsync(700);
        expect(run).toHaveBeenCalledTimes(2);
    });

    it('waits for the reader’s own read to finish', async () => {
        let reading = true;
        const run = vi.fn();
        const refresh = createBackgroundRefresh({ delayMs: 700, busy: () => reading, run });
        refresh.schedule();
        await vi.advanceTimersByTimeAsync(3_000);
        expect(run).not.toHaveBeenCalled();
        reading = false;
        await vi.advanceTimersByTimeAsync(700);
        expect(run).toHaveBeenCalledTimes(1);
    });

    it('runs nothing once cancelled', async () => {
        const run = vi.fn();
        const refresh = createBackgroundRefresh({ delayMs: 700, busy: () => false, run });
        refresh.schedule();
        refresh.cancel();
        await vi.advanceTimersByTimeAsync(3_000);
        expect(run).not.toHaveBeenCalled();
    });

    it('finishes a run slower than the burst, then runs once more for all that was asked meanwhile', async () => {
        const { runs, run } = slowRuns();
        const refresh = createBackgroundRefresh({ delayMs: 350, busy: () => false, run });
        refresh.schedule();
        await vi.advanceTimersByTimeAsync(350);
        // Four seconds of read against a refresh every 2.4 s, as measured on a busy feeder.
        for (let i = 0; i < 8; i += 1) {
            refresh.schedule();
            await vi.advanceTimersByTimeAsync(2_400);
        }
        expect([runs.length, runs[0].signal.aborted, refresh.running]).toEqual([1, false, true]);
        runs[0].end();
        await vi.advanceTimersByTimeAsync(350);
        expect(runs).toHaveLength(2);
        runs[1].end();
        await vi.advanceTimersByTimeAsync(5_000);
        expect([runs.length, refresh.running]).toEqual([2, false]);
    });

    it('stops at once for its reader, and asks for nothing more when cancelled', async () => {
        const { runs, run } = slowRuns();
        const refresh = createBackgroundRefresh({ delayMs: 350, busy: () => false, run });
        refresh.schedule();
        await vi.advanceTimersByTimeAsync(350);
        refresh.schedule();
        refresh.cancel();
        expect([runs[0].signal.aborted, refresh.running]).toEqual([true, false]);
        runs[0].end();
        await vi.advanceTimersByTimeAsync(5_000);
        expect(runs).toHaveLength(1);
    });

    it('gives way to its reader and runs again after them, but not when nothing was due', async () => {
        const { runs, run } = slowRuns();
        let reading = false;
        const refresh = createBackgroundRefresh({ delayMs: 350, busy: () => reading, run });
        refresh.giveWay();
        await vi.advanceTimersByTimeAsync(5_000);
        expect(runs).toHaveLength(0);
        refresh.schedule();
        await vi.advanceTimersByTimeAsync(350);
        reading = true;
        refresh.giveWay();
        expect(runs[0].signal.aborted).toBe(true);
        // The run that was stopped ends late: it neither clears nor doubles the one that is due.
        runs[0].end();
        await vi.advanceTimersByTimeAsync(5_000);
        expect(runs).toHaveLength(1);
        reading = false;
        await vi.advanceTimersByTimeAsync(350);
        expect([runs.length, runs[1].signal.aborted]).toEqual([2, false]);
    });
});

describe('reads that outlast the call that began them', () => {
    it('are under way until the last has settled, whether it answered or failed', async () => {
        const reads = createReadsUnderWay();
        let answer = (_value: number): void => undefined;
        let fail = (_reason: Error): void => undefined;
        const first = reads.track(new Promise<number>((resolve) => { answer = resolve; }));
        const second = reads.track(new Promise<number>((_resolve, reject) => { fail = reject; }));
        expect(reads.any).toBe(true);
        answer(7);
        expect(await first).toBe(7);
        expect(reads.any).toBe(true);
        fail(new Error('offline'));
        await expect(second).rejects.toThrow('offline');
        expect(reads.any).toBe(false);
    });
});
