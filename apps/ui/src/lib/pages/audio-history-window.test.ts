import { afterEach, describe, expect, it, vi } from 'vitest';
import {
    AUDIO_HISTORY_WINDOWS,
    audioHistoryRequest,
    isAudioHistoryWindow,
    movesOnAtMidnight,
    msUntilNextLocalMidnight,
    narrowedWindowStart,
    parseAudioHistoryLink
} from './audio-history-window';
import { DEFAULT_AUDIO_HISTORY_FILTERS, type AudioHistoryFilters } from './audio-history-filters';
import { createAudioHistoryLoader } from './audio-history-loader';
import { audioHeatmapReading, audioSpeciesHeatmapParams } from './audio-heatmap-species';
import type { AudioActivityHeatmapResponse, AudioHistoryResponse, AudioSummaryResponse } from '../api';

afterEach(() => {
    vi.unstubAllEnvs();
});

function request(window: AudioHistoryFilters['window'], now: Date, offset = 0) {
    return audioHistoryRequest(
        { applied: { ...DEFAULT_AUDIO_HISTORY_FILTERS, window }, search: '', onlyHidden: false, offset, pageSize: 25 },
        now
    );
}

describe('audio history windows', () => {
    it('offers Today before the longer windows and Custom last, keeping 30 days as the default', () => {
        expect(AUDIO_HISTORY_WINDOWS).toEqual(['today', '24h', '7d', '30d', '90d', '1y', 'custom']);
        expect(DEFAULT_AUDIO_HISTORY_FILTERS.window).toBe('30d');
    });

    it('accepts only the windows it offers', () => {
        expect(isAudioHistoryWindow('today')).toBe(true);
        expect(isAudioHistoryWindow('7d')).toBe(true);
        expect(isAudioHistoryWindow('1')).toBe(false);
        expect(isAudioHistoryWindow(7)).toBe(false);
    });

    it('asks for a window of days from its first local day, today included, to now', () => {
        vi.stubEnv('TZ', 'America/New_York');
        // 22:30 on 24 November in New York, when UTC is already on the 25th.
        const now = new Date('2026-11-25T03:30:00.250Z');
        const first = (window: AudioHistoryFilters['window']) => request(window, now).list.start_date;
        expect([first('7d'), first('30d'), first('90d'), first('1y')]).toEqual(['2026-11-18', '2026-10-26', '2026-08-27', '2025-11-25']);
        expect(request('7d', now).aggregate).toMatchObject({ end_date: '2026-11-25T03:30:00.250Z' });
        expect(request('7d', now).aggregate.days).toBeUndefined();
    });

    it('leaves the opening hour of the last 24 hours to the server, and names the end every read shares', () => {
        const asked = request('24h', new Date('2026-11-25T10:59:59.900Z'));
        expect(asked.list).toMatchObject({ days: 1, end_date: '2026-11-25T10:59:59.900Z' });
        expect(asked.list.start_date).toBeUndefined();
    });

    it('asks a new question once midnight moves the window on, and the same one until then', () => {
        vi.stubEnv('TZ', 'Europe/London');
        const [morning, evening, tomorrow] = ['2026-11-25T08:00:00Z', '2026-11-25T23:59:59Z', '2026-11-26T00:00:01Z'].map((at) => new Date(at));
        for (const window of AUDIO_HISTORY_WINDOWS.filter(movesOnAtMidnight)) {
            expect(request(window, evening).key, window).toBe(request(window, morning).key);
            expect(request(window, tomorrow).key, window).not.toBe(request(window, morning).key);
            const gridKey = (at: Date) => audioHeatmapReading(request(window, at).aggregate).key;
            expect(gridKey(evening), window).toBe(gridKey(morning));
            expect(gridKey(tomorrow), window).not.toBe(gridKey(morning));
        }
        expect(AUDIO_HISTORY_WINDOWS.filter(movesOnAtMidnight)).toEqual(['today', '7d', '30d', '90d', '1y']);
        expect(request('24h', evening).key).toBe(request('24h', morning).key);
    });

    it('reads Today from the viewer\'s local midnight to now, as UTC instants', () => {
        vi.stubEnv('TZ', 'America/New_York');
        const now = new Date('2026-11-25T15:42:10.250Z');
        const today = request('today', now);
        // 10:42 in New York; its midnight is 05:00 UTC.
        expect(today.list).toMatchObject({ start_date: '2026-11-25T05:00:00.000Z', end_date: '2026-11-25T15:42:10.250Z' });
        expect(today.list.days).toBeUndefined();
    });

    it('starts Today on the local calendar day even when UTC is already on the next one', () => {
        vi.stubEnv('TZ', 'America/Los_Angeles');
        // 20:00 on 24 November in Los Angeles is 04:00 UTC on 25 November.
        const today = request('today', new Date('2026-11-25T04:00:00Z'));
        expect(today.aggregate.start_date).toBe('2026-11-24T08:00:00.000Z');
    });

    it('sends the same window and filters to the list and its summaries, with paging only on the list', () => {
        const today = request('today', new Date('2026-11-25T10:30:00Z'), 50);
        const { limit, offset, ...listWithoutPaging } = today.list;
        expect({ limit, offset }).toEqual({ limit: 25, offset: 50 });
        expect(listWithoutPaging).toEqual(today.aggregate);
    });

    it('names a Today reading by its day, so a refresh later the same day asks the same question', () => {
        vi.stubEnv('TZ', 'Europe/London');
        const morning = request('today', new Date('2026-11-25T08:00:00Z'));
        const evening = request('today', new Date('2026-11-25T20:00:00Z'));
        const tomorrow = request('today', new Date('2026-11-26T00:00:01Z'));
        expect(evening.key).toBe(morning.key);
        expect(tomorrow.key).not.toBe(morning.key);
        expect(request('24h', new Date('2026-11-25T08:00:00Z')).key).not.toBe(morning.key);
        expect(request('today', new Date('2026-11-25T08:00:00Z'), 25).key).not.toBe(morning.key);
    });

    it('counts down to the next local midnight', () => {
        vi.stubEnv('TZ', 'Europe/Berlin');
        // 23:59:30 in Berlin.
        expect(msUntilNextLocalMidnight(new Date('2026-11-25T22:59:30Z'))).toBe(30_000);
    });

    it('reports a counted start later than the one asked for, and nothing otherwise', () => {
        const asked = (start_date: string | undefined) => ({ window: 'custom' as const, asOf: new Date('2026-11-25T10:15:00Z'), aggregate: { start_date } });
        expect(narrowedWindowStart(asked('2026-11-24T14:00:00.000Z'), '2026-11-25T00:00:00Z')).toBe('2026-11-25T00:00:00Z');
        expect(narrowedWindowStart(asked('2026-11-25T05:00:00.000Z'), '2026-11-25T05:00:00Z')).toBeNull();
        expect(narrowedWindowStart(asked('2026-11-01'), '2026-11-18T00:00:00Z')).toBe('2026-11-18T00:00:00Z');
        expect(narrowedWindowStart(asked(undefined), '2026-11-25T00:00:00Z')).toBeNull();
        expect(narrowedWindowStart(asked('2026-11-25T05:00:00.000Z'), undefined)).toBeNull();
    });

    it('reports a last 24 hours cut short by what is shared, and not one that opens on its hour', () => {
        const asked = request('24h', new Date('2026-11-25T10:15:00Z'));
        expect(narrowedWindowStart(asked, '2026-11-25T00:00:00Z')).toBe('2026-11-25T00:00:00Z');
        expect(narrowedWindowStart(asked, '2026-11-24T11:00:00Z')).toBeNull();
        expect(narrowedWindowStart(request('24h', new Date('2026-11-25T11:00:00Z')), '2026-11-24T12:00:00Z')).toBeNull();
    });

    it('opens a window of days on its first day even when that day skipped the time it is now', () => {
        vi.stubEnv('TZ', 'America/Nuuk');
        // 23:01 on 3 April. There was no 23:01 on 28 March: the clocks went forward over it.
        const now = new Date('2026-04-04T00:01:00Z');
        expect(new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Nuuk' }).format(now)).toBe('2026-04-03');
        expect(request('7d', now).list.start_date).toBe('2026-03-28');
    });

    it('sends YYYY-MM-DD bounds for custom windows and keys both start and end dates', () => {
        const now = new Date('2026-11-25T10:30:00Z');
        const first = audioHistoryRequest(
            { applied: { ...DEFAULT_AUDIO_HISTORY_FILTERS, window: 'custom', customStartDate: '2026-11-01', customEndDate: '2026-11-10' }, search: '', onlyHidden: false, offset: 0, pageSize: 25 },
            now
        );
        const wider = audioHistoryRequest(
            { applied: { ...DEFAULT_AUDIO_HISTORY_FILTERS, window: 'custom', customStartDate: '2026-11-01', customEndDate: '2026-11-15' }, search: '', onlyHidden: false, offset: 0, pageSize: 25 },
            now
        );
        expect(first.window).toBe('custom');
        expect(first.aggregate).toMatchObject({ start_date: '2026-11-01', end_date: '2026-11-10' });
        expect(first.aggregate.days).toBeUndefined();
        expect(first.key).not.toBe(wider.key);
        expect(audioHeatmapReading(first.aggregate).key).not.toBe(audioHeatmapReading(wider.aggregate).key);
    });

    it('parses URL links for preset and custom audio windows safely', () => {
        expect(parseAudioHistoryLink('?window=7d')).toEqual({ window: '7d', customRange: null });
        expect(parseAudioHistoryLink('?window=custom&start=2026-11-01&end=2026-11-15')).toEqual({
            window: 'custom',
            customRange: { start: '2026-11-01', end: '2026-11-15' }
        });
        expect(parseAudioHistoryLink('?start=2026-11-01&end=2026-11-15')).toEqual({
            window: 'custom',
            customRange: { start: '2026-11-01', end: '2026-11-15' }
        });
        expect(parseAudioHistoryLink('?window=custom&start=2026-11-15&end=2026-11-01')).toBeNull();
        expect(parseAudioHistoryLink('?window=custom')).toBeNull();
    });
});

describe('one reading of a window that ends now', () => {
    const history = { items: [], total: 0, limit: 25, offset: 0 } as AudioHistoryResponse;
    const summary = { total: 0, top_species: [] } as unknown as AudioSummaryResponse;
    const grid = { total_count: 0, max_cell_count: 0, cells: [], window_start: '', window_end: '' } as AudioActivityHeatmapResponse;

    // The clock passes an hour, and midnight, while the list is read.
    it.each(['today', '24h', '7d', '30d', '90d', '1y'] as const)('settles %s once, and the list, summary, grid and species grid all ask for it', async (window) => {
        vi.stubEnv('TZ', 'UTC');
        const clock = vi.fn(() => new Date('2026-11-25T23:59:59Z'));
        type Bounds = { days?: number; start_date?: string | null; end_date?: string | null };
        const asked: Record<string, Bounds> = {};
        const resolveRequest = vi.fn(() => request(window, clock()));
        const shown: { request?: ReturnType<typeof request> } = {};
        const loader = createAudioHistoryLoader({
            resolveRequest,
            requestKey: (r) => r.key,
            fetchHistory: async (r) => { asked.history = r.list; clock.mockReturnValue(new Date('2026-11-26T00:00:01Z')); return history; },
            fetchSummary: async (r) => { asked.summary = r.aggregate; return summary; },
            fetchHeatmap: async (r) => { asked.heatmap = r.aggregate; return grid; },
            begin: vi.fn(),
            apply: (_h, _s, _g, r) => { shown.request = r; },
            clear: vi.fn(),
            fail: vi.fn(),
            finish: vi.fn()
        });

        await loader.load();

        expect(resolveRequest).toHaveBeenCalledTimes(1);
        const applied = shown.request;
        if (!applied) throw new Error('The reading was not applied');
        const drillDown = audioSpeciesHeatmapParams(audioHeatmapReading(applied.aggregate), 'Erithacus rubecula');
        const bounds = (value: Bounds) => [value.days, value.start_date, value.end_date];
        const expected = bounds(applied.list);
        expect(expected[0] ?? expected[1]).toBeTruthy();
        expect(expected[2]).toBe('2026-11-25T23:59:59.000Z');
        expect(bounds(asked.history)).toEqual(expected);
        expect(bounds(asked.summary)).toEqual(expected);
        expect(bounds(asked.heatmap)).toEqual(expected);
        expect(bounds(drillDown)).toEqual(expected);
    });

    it('never lands over a window chosen after it, however late it answers', async () => {
        let releaseToday: (value: AudioHistoryResponse) => void = () => undefined;
        const windows: AudioHistoryFilters['window'][] = ['today', '7d'];
        const apply = vi.fn();
        const loader = createAudioHistoryLoader({
            resolveRequest: () => request(windows.shift() ?? '7d', new Date('2026-11-25T10:30:00Z')),
            requestKey: (r) => r.key,
            fetchHistory: (r) => (r.window === 'today' ? new Promise((resolve) => { releaseToday = resolve; }) : Promise.resolve(history)),
            fetchSummary: async () => summary,
            fetchHeatmap: async () => grid,
            begin: vi.fn(),
            apply,
            clear: vi.fn(),
            fail: vi.fn(),
            finish: vi.fn()
        });

        const today = loader.load();
        await loader.load();
        releaseToday(history);
        await today;

        expect(apply).toHaveBeenCalledTimes(1);
        expect(apply.mock.calls[0][3].list).toMatchObject({ start_date: '2026-11-19' });
    });
});
