import { afterEach, expect, it, vi } from 'vitest';

import { createTrailingDebounce, DETECTION_REFRESH_DEBOUNCE_MS } from './trailing-debounce';

afterEach(() => {
    vi.useRealTimers();
});

it('runs once after a burst of review edits goes quiet', () => {
    vi.useFakeTimers();
    const run = vi.fn();
    const refresh = createTrailingDebounce(run, DETECTION_REFRESH_DEBOUNCE_MS);

    refresh.schedule();
    refresh.schedule();
    refresh.schedule();
    vi.advanceTimersByTime(DETECTION_REFRESH_DEBOUNCE_MS - 1);
    expect(run).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(run).toHaveBeenCalledTimes(1);
});

it('does not run after the desk has left', () => {
    vi.useFakeTimers();
    const run = vi.fn();
    const refresh = createTrailingDebounce(run, DETECTION_REFRESH_DEBOUNCE_MS);
    refresh.schedule();
    refresh.cancel();
    vi.advanceTimersByTime(DETECTION_REFRESH_DEBOUNCE_MS);
    expect(run).not.toHaveBeenCalled();
});
