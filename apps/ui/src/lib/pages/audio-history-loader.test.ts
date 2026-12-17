import { expect, it, vi } from 'vitest';
import { createAudioHistoryLoader } from './audio-history-loader';
import type { AudioActivityHeatmapResponse, AudioHistoryResponse, AudioSummaryResponse } from '../api';

const history = (species: string) => ({ items: [{ species }] } as AudioHistoryResponse);
const summary = (species: string) => ({ top_species: [{ species }] } as AudioSummaryResponse);
const grid = (total: number) => ({ total_count: total, max_cell_count: total, cells: [], window_start: '', window_end: '' } as AudioActivityHeatmapResponse);

it('withdraws invalidated audio rows, summary and selection before fetching, then restores public data', async () => {
    let state = { history: history('Hidden bird') as AudioHistoryResponse | null, summary: summary('Hidden bird') as AudioSummaryResponse | null, selected: 'Hidden bird' as string | null };
    let release: (value: AudioHistoryResponse) => void = () => undefined;
    const loader = createAudioHistoryLoader({ fetchHistory: () => new Promise((resolve) => { release = resolve; }), fetchSummary: async () => summary('Public bird'), fetchHeatmap: async () => grid(1), begin: vi.fn(), apply: (rows, totals) => { state.history = rows; state.summary = totals; }, clear: () => { state = { history: null, summary: null, selected: null }; }, fail: vi.fn(), finish: vi.fn() });
    const request = loader.load(true);
    expect(state).toEqual({ history: null, summary: null, selected: null });
    release(history('Public bird'));
    await request;
    expect(state.history?.items[0].species).toBe('Public bird');
    expect(state.summary?.top_species[0].species).toBe('Public bird');
});

it('cannot restore hidden audio or settle newer loading when an earlier response finishes', async () => {
    let release: (value: AudioHistoryResponse) => void = () => undefined;
    const fetchHistory = vi.fn().mockImplementationOnce(() => new Promise((resolve) => { release = resolve; })).mockRejectedValueOnce(new Error('503'));
    const apply = vi.fn(); const clear = vi.fn(); const fail = vi.fn(); const finish = vi.fn();
    const loader = createAudioHistoryLoader({ fetchHistory, fetchSummary: async () => summary('Public bird'), fetchHeatmap: async () => grid(1), begin: vi.fn(), apply, clear, fail, finish });
    const previous = loader.load();
    await loader.load(true);
    release(history('Hidden bird'));
    await previous;
    expect(apply).not.toHaveBeenCalled();
    expect(clear).toHaveBeenCalledTimes(2);
    expect(fail).toHaveBeenCalledTimes(1);
    expect(finish).toHaveBeenCalledTimes(1);
});

it('ignores a response after the page is disposed', async () => {
    let release: (value: AudioHistoryResponse) => void = () => undefined;
    const apply = vi.fn(); const finish = vi.fn();
    const loader = createAudioHistoryLoader({ fetchHistory: () => new Promise((resolve) => { release = resolve; }), fetchSummary: async () => summary('Old bird'), fetchHeatmap: async () => grid(1), begin: vi.fn(), apply, clear: vi.fn(), fail: vi.fn(), finish });
    const request = loader.load(); loader.dispose(); release(history('Old bird')); await request;
    expect(apply).not.toHaveBeenCalled(); expect(finish).not.toHaveBeenCalled();
});

it('withdraws a narrowed reading without a new request and ignores a response already in flight', async () => {
    let release: (value: AudioHistoryResponse) => void = () => undefined;
    const fetchHistory = vi.fn()
        .mockResolvedValueOnce(history('Now hidden bird'))
        .mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }))
        .mockRejectedValueOnce(new Error('503'));
    const apply = vi.fn();
    const clear = vi.fn();
    const fail = vi.fn();
    const loader = createAudioHistoryLoader({
        fetchHistory, fetchSummary: async () => summary('Public bird'), fetchHeatmap: async () => grid(1),
        begin: vi.fn(), apply, clear, fail, finish: vi.fn()
    });
    await loader.load();
    const previous = loader.load();
    loader.invalidate();
    expect(clear).toHaveBeenCalledOnce();
    expect(fetchHistory).toHaveBeenCalledTimes(2);
    release(history('Now hidden bird'));
    await previous;
    expect(apply).toHaveBeenCalledOnce();
    await loader.load();
    expect(fail).toHaveBeenCalledWith(expect.any(Error), { stale: false });
});

it('keeps the last reading, marked stale, when the same request fails on refresh', async () => {
    let key = 'days=7';
    const fetchHistory = vi.fn().mockResolvedValueOnce(history('Robin')).mockRejectedValueOnce(new Error('500'));
    const apply = vi.fn(); const clear = vi.fn(); const fail = vi.fn();
    const loader = createAudioHistoryLoader({ requestKey: () => key, fetchHistory, fetchSummary: async () => summary('Robin'), fetchHeatmap: async () => grid(1), begin: vi.fn(), apply, clear, fail, finish: vi.fn() });
    await loader.load();
    await loader.load();
    // Nothing that was read is withdrawn; the page says it may be out of date.
    expect(clear).not.toHaveBeenCalled();
    expect(fail).toHaveBeenCalledWith(expect.any(Error), { stale: true });
    void key;
});

it('clears instead of showing another window as current when a different request fails', async () => {
    let key = 'days=7';
    const fetchHistory = vi.fn().mockResolvedValueOnce(history('Robin')).mockRejectedValueOnce(new Error('500'));
    const clear = vi.fn(); const fail = vi.fn();
    const loader = createAudioHistoryLoader({ requestKey: () => key, fetchHistory, fetchSummary: async () => summary('Robin'), fetchHeatmap: async () => grid(1), begin: vi.fn(), apply: vi.fn(), clear, fail, finish: vi.fn() });
    await loader.load();
    key = 'days=30';
    await loader.load();
    expect(clear).toHaveBeenCalledTimes(1);
    expect(fail).toHaveBeenCalledWith(expect.any(Error), { stale: false });
});

it('reads the call grid in the same request as the list and summary', async () => {
    const apply = vi.fn();
    const loader = createAudioHistoryLoader({ fetchHistory: async () => history('Robin'), fetchSummary: async () => summary('Robin'), fetchHeatmap: async () => grid(4), begin: vi.fn(), apply, clear: vi.fn(), fail: vi.fn(), finish: vi.fn() });
    await loader.load();
    expect(apply).toHaveBeenCalledWith(history('Robin'), summary('Robin'), { heatmap: grid(4) }, undefined);
});

it('keeps the list and summary when only the grid cannot be read, and says the grid failed', async () => {
    const failure = new Error('503');
    const apply = vi.fn(); const clear = vi.fn(); const fail = vi.fn();
    const loader = createAudioHistoryLoader({ requestKey: () => 'days=30', fetchHistory: async () => history('Robin'), fetchSummary: async () => summary('Robin'), fetchHeatmap: async () => { throw failure; }, begin: vi.fn(), apply, clear, fail, finish: vi.fn() });
    await loader.load();
    expect(apply).toHaveBeenCalledWith(history('Robin'), summary('Robin'), { error: failure }, undefined);
    expect(clear).not.toHaveBeenCalled();
    expect(fail).not.toHaveBeenCalled();
});

it('ignores an older grid answer once a newer request has started', async () => {
    let releaseOld: (value: AudioActivityHeatmapResponse) => void = () => undefined;
    const fetchHeatmap = vi.fn()
        .mockImplementationOnce(() => new Promise((resolve) => { releaseOld = resolve; }))
        .mockResolvedValueOnce(grid(9));
    const apply = vi.fn();
    const loader = createAudioHistoryLoader({ fetchHistory: async () => history('Robin'), fetchSummary: async () => summary('Robin'), fetchHeatmap, begin: vi.fn(), apply, clear: vi.fn(), fail: vi.fn(), finish: vi.fn() });
    const older = loader.load();
    await loader.load();
    releaseOld(grid(1));
    await older;
    expect(apply).toHaveBeenCalledTimes(1);
    expect(apply).toHaveBeenCalledWith(history('Robin'), summary('Robin'), { heatmap: grid(9) }, undefined);
});

it('withdraws the grid with the list when the list itself cannot be read for a new request', async () => {
    let key = 'days=7';
    const fetchHistory = vi.fn().mockResolvedValueOnce(history('Robin')).mockRejectedValueOnce(new Error('500'));
    const apply = vi.fn(); const clear = vi.fn(); const fail = vi.fn();
    const loader = createAudioHistoryLoader({ requestKey: () => key, fetchHistory, fetchSummary: async () => summary('Robin'), fetchHeatmap: async () => grid(4), begin: vi.fn(), apply, clear, fail, finish: vi.fn() });
    await loader.load();
    key = 'days=30';
    await loader.load();
    expect(apply).toHaveBeenCalledTimes(1);
    expect(clear).toHaveBeenCalledTimes(1);
    expect(fail).toHaveBeenCalledWith(expect.any(Error), { stale: false });
});

it('says a load is a refresh only when it asks again what the reading on screen answered', async () => {
    let key = 'days=30';
    const begin = vi.fn();
    const fetchHistory = vi.fn().mockResolvedValue(history('Robin'));
    const loader = createAudioHistoryLoader({ requestKey: () => key, fetchHistory, fetchSummary: async () => summary('Robin'), fetchHeatmap: async () => grid(1), begin, apply: vi.fn(), clear: vi.fn(), fail: vi.fn(), finish: vi.fn() });
    // Nothing is on screen yet: a first read.
    await loader.load();
    expect(begin).toHaveBeenLastCalledWith({ refreshing: false });
    // The same window, filters and page again (a hidden call, a language change, Refresh).
    await loader.load();
    expect(begin).toHaveBeenLastCalledWith({ refreshing: true });
    // Another window is a new question; the rows on screen do not answer it.
    key = 'days=7';
    await loader.load();
    expect(begin).toHaveBeenLastCalledWith({ refreshing: false });
    // A withdrawn reading is never refreshed in place.
    await loader.load(true);
    expect(begin).toHaveBeenLastCalledWith({ refreshing: false });
});

it('reads again from scratch after a failed read left nothing of that request on screen', async () => {
    let key = 'days=7';
    const begin = vi.fn();
    const fetchHistory = vi.fn().mockResolvedValueOnce(history('Robin')).mockRejectedValueOnce(new Error('500')).mockResolvedValueOnce(history('Wren'));
    const loader = createAudioHistoryLoader({ requestKey: () => key, fetchHistory, fetchSummary: async () => summary('Robin'), fetchHeatmap: async () => grid(1), begin, apply: vi.fn(), clear: vi.fn(), fail: vi.fn(), finish: vi.fn() });
    await loader.load();
    key = 'days=30';
    await loader.load();
    await loader.load();
    expect(begin).toHaveBeenLastCalledWith({ refreshing: false });
});

it('keeps refreshing the reading on screen when a refresh fails, so a retry is a refresh too', async () => {
    const begin = vi.fn();
    const fetchHistory = vi.fn().mockResolvedValueOnce(history('Robin')).mockRejectedValueOnce(new Error('500')).mockResolvedValueOnce(history('Robin'));
    const loader = createAudioHistoryLoader({ requestKey: () => 'days=7', fetchHistory, fetchSummary: async () => summary('Robin'), fetchHeatmap: async () => grid(1), begin, apply: vi.fn(), clear: vi.fn(), fail: vi.fn(), finish: vi.fn() });
    await loader.load();
    await loader.load();
    await loader.load();
    expect(begin).toHaveBeenLastCalledWith({ refreshing: true });
});

it('reads the page it is moved to, rather than showing a page past the end', async () => {
    let offset = 25;
    const pastEnd = { items: [], total: 25, limit: 25, offset: 25 } as unknown as AudioHistoryResponse;
    const lastPage = { items: [{ species: 'Robin' }], total: 25, limit: 25, offset: 0 } as unknown as AudioHistoryResponse;
    const fetchHistory = vi.fn(async (request: number) => (request === 25 ? pastEnd : lastPage));
    const apply = vi.fn(); const finish = vi.fn(); const begin = vi.fn();
    const loader = createAudioHistoryLoader({
        resolveRequest: () => offset,
        requestKey: (request) => String(request),
        fetchHistory, fetchSummary: async () => summary('Robin'), fetchHeatmap: async () => grid(25),
        begin, apply, clear: vi.fn(), fail: vi.fn(), finish,
        movedPastEnd: (history) => {
            if (history.items.length > 0 || history.total === 0 || offset === 0) return false;
            offset = 0;
            return true;
        }
    });

    await loader.load();
    await vi.waitFor(() => expect(apply).toHaveBeenCalledTimes(1));

    expect(fetchHistory.mock.calls.map(([request]) => request)).toEqual([25, 0]);
    expect(apply).toHaveBeenCalledWith(lastPage, expect.anything(), expect.anything(), 0);
    expect(finish).toHaveBeenCalledTimes(1);
    // The moved request is a new question: its rows replace the empty page's.
    expect(begin).toHaveBeenLastCalledWith({ refreshing: false });
});

it('aborts in-flight requests immediately when a new load starts or the loader is disposed', async () => {
    const signals: AbortSignal[] = [];
    const loader = createAudioHistoryLoader({
        fetchHistory: (_request, signal) => {
            if (signal) signals.push(signal);
            return new Promise(() => undefined);
        },
        fetchSummary: async () => summary('Robin'),
        fetchHeatmap: async () => grid(1),
        begin: vi.fn(),
        apply: vi.fn(),
        clear: vi.fn(),
        fail: vi.fn(),
        finish: vi.fn()
    });

    void loader.load();
    expect(signals).toHaveLength(1);
    expect(signals[0].aborted).toBe(false);

    void loader.load();
    expect(signals).toHaveLength(2);
    expect(signals[0].aborted).toBe(true);
    expect(signals[1].aborted).toBe(false);

    loader.dispose();
    expect(signals[1].aborted).toBe(true);
});

it('cancel() aborts in-flight requests, drops late responses, and calls finish()', async () => {
    let resolveHistory!: (value: AudioHistoryResponse) => void;
    const signals: AbortSignal[] = [];
    const apply = vi.fn();
    const fail = vi.fn();
    const finish = vi.fn();
    const loader = createAudioHistoryLoader({
        fetchHistory: (_request, signal) => {
            if (signal) signals.push(signal);
            return new Promise<AudioHistoryResponse>((resolve) => {
                resolveHistory = resolve;
            });
        },
        fetchSummary: async () => summary('Robin'),
        fetchHeatmap: async () => grid(1),
        begin: vi.fn(),
        apply,
        clear: vi.fn(),
        fail,
        finish
    });

    const pending = loader.load();
    expect(signals).toHaveLength(1);
    expect(signals[0].aborted).toBe(false);

    loader.cancel();
    expect(signals[0].aborted).toBe(true);
    expect(finish).toHaveBeenCalledTimes(1);

    resolveHistory(history('Robin'));
    await pending;
    expect(apply).not.toHaveBeenCalled();
    expect(fail).not.toHaveBeenCalled();
    expect(finish).toHaveBeenCalledTimes(1);
});
