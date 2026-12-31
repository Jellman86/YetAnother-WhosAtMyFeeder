import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createBackgroundRefresh } from './background-refresh';

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

it('gathers a burst into one run', () => {
    const run = vi.fn();
    const refresh = createBackgroundRefresh({ delayMs: 700, busy: () => false, run });
    for (let i = 0; i < 5; i += 1) refresh.schedule();
    vi.advanceTimersByTime(700);
    expect(run).toHaveBeenCalledTimes(1);
    refresh.schedule();
    vi.advanceTimersByTime(700);
    expect(run).toHaveBeenCalledTimes(2);
});

it('waits for the reader’s own read to finish', () => {
    let reading = true;
    const run = vi.fn();
    const refresh = createBackgroundRefresh({ delayMs: 700, busy: () => reading, run });
    refresh.schedule();
    vi.advanceTimersByTime(3_000);
    expect(run).not.toHaveBeenCalled();
    reading = false;
    vi.advanceTimersByTime(700);
    expect(run).toHaveBeenCalledTimes(1);
});

it('runs nothing once cancelled', () => {
    const run = vi.fn();
    const refresh = createBackgroundRefresh({ delayMs: 700, busy: () => false, run });
    refresh.schedule();
    refresh.cancel();
    vi.advanceTimersByTime(3_000);
    expect(run).not.toHaveBeenCalled();
});
