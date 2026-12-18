import type { AudioHistoryParams } from '../api';
import { firstOfLastDays } from '../utils/date-only';
import { isCalendarDay, validateCustomDateRange, type CustomDateRange } from '../utils/custom-date-range';
import type { AudioHistoryFilters } from './audio-history-filters';

/** The periods Audio history reads, named as every page names them: Today, the windows that end now, then Custom. */
export const AUDIO_HISTORY_WINDOWS = ['today', '24h', '7d', '30d', '90d', '1y', 'custom'] as const;

export type AudioHistoryWindow = (typeof AUDIO_HISTORY_WINDOWS)[number];

/** How many local calendar days each window of days holds, today included. */
const WINDOW_DAYS: Readonly<Record<Exclude<AudioHistoryWindow, 'today' | '24h' | 'custom'>, number>> = {
    '7d': 7,
    '30d': 30,
    '90d': 90,
    '1y': 365
};

export function isAudioHistoryWindow(value: unknown): value is AudioHistoryWindow {
    return typeof value === 'string' && (AUDIO_HISTORY_WINDOWS as readonly string[]).includes(value);
}

type AudioHistoryAggregateParams = Omit<AudioHistoryParams, 'limit' | 'offset'>;

/** One load's question: the list's page, and the summary's and grids' same window and filters. */
export interface AudioHistoryRequest {
    window: AudioHistoryWindow;
    /** The "now" it was settled at. Another page of the same reading is asked for at this instant too. */
    asOf: Date;
    list: AudioHistoryParams;
    aggregate: AudioHistoryAggregateParams;
    /** Tells two questions apart. An end of "now" moves on every read, so only the start of the window counts. */
    key: string;
}

/**
 * Whether a window opens at the viewer's midnight and ends now: Today, and the days that end with it.
 * At midnight it becomes another window. The last 24 hours opens on an hour, and Custom keeps its dates.
 */
export function movesOnAtMidnight(window: AudioHistoryWindow): boolean {
    return window !== '24h' && window !== 'custom';
}

function windowParams(
    window: AudioHistoryWindow,
    custom: CustomDateRange,
    now: Date
): Pick<AudioHistoryParams, 'days' | 'start_date' | 'end_date'> {
    if (window === 'custom') {
        return {
            start_date: custom.start || undefined,
            end_date: custom.end || undefined
        };
    }
    // The hour the last 24 hours opens on is the server's to find; naming the end keeps it one hour for every read.
    if (window === '24h') return { days: 1, end_date: now.toISOString() };
    if (window !== 'today') return { start_date: firstOfLastDays(WINDOW_DAYS[window], now), end_date: now.toISOString() };
    const localMidnight = new Date(now);
    localMidnight.setHours(0, 0, 0, 0);
    return { start_date: localMidnight.toISOString(), end_date: now.toISOString() };
}

/**
 * Settles what one load of the page asks for. Every window but Custom ends at `now`, resolved here
 * once, so the list, the summary, the grid and a species' grid all count the same calls, even when
 * midnight or the turn of an hour passes while they are read.
 */
export function audioHistoryRequest(
    state: { applied: AudioHistoryFilters; search: string; onlyHidden: boolean; offset: number; pageSize: number },
    now: Date
): AudioHistoryRequest {
    const aggregate: AudioHistoryAggregateParams = {
        ...windowParams(
            state.applied.window,
            { start: state.applied.customStartDate, end: state.applied.customEndDate },
            now
        ),
        species: state.applied.species || undefined,
        source: state.applied.source || undefined,
        search: state.search || undefined,
        only_hidden: state.onlyHidden ? true : undefined,
        min_confidence: state.applied.minConfidence
    };
    const list: AudioHistoryParams = { ...aggregate, limit: state.pageSize, offset: state.offset };
    const keyPayload = state.applied.window === 'custom' ? list : { ...list, end_date: undefined };
    return { window: state.applied.window, asOf: now, list, aggregate, key: JSON.stringify(keyPayload) };
}

/** Parse optional URL parameters (`?window=7d` or `?window=custom&start=YYYY-MM-DD&end=YYYY-MM-DD`). */
export function parseAudioHistoryLink(search: string): { window: AudioHistoryWindow; customRange: CustomDateRange | null } | null {
    const params = new URLSearchParams(search);
    const rawWindow = params.get('window');
    const validated = validateCustomDateRange(params.get('start') ?? '', params.get('end') ?? '');
    if (rawWindow === 'custom') {
        return validated.status === 'valid' ? { window: 'custom', customRange: validated.range } : null;
    }
    if (rawWindow !== null && isAudioHistoryWindow(rawWindow)) {
        return { window: rawWindow, customRange: null };
    }
    if (rawWindow === null && validated.status === 'valid') {
        return { window: 'custom', customRange: validated.range };
    }
    return null;
}

/** How long until the viewer's next local midnight, when Today and the days that end with it move on. */
export function msUntilNextLocalMidnight(now: Date): number {
    const nextMidnight = new Date(now);
    nextMidnight.setHours(24, 0, 0, 0);
    return nextMidnight.getTime() - now.getTime();
}

const LAST_24_HOURS_WHOLE_MS = 23 * 60 * 60 * 1000;

/**
 * The start the server counted from, when it is later than the one asked for: a guest's history
 * starts where the owner's sharing does, which can cut off the start of the viewer's own window.
 * The last 24 hours names no start; whole, it opens on the hour at least 23 hours before its end.
 */
export function narrowedWindowStart(request: Pick<AudioHistoryRequest, 'window' | 'asOf' | 'aggregate'>, counted: string | null | undefined): string | null {
    const requested = request.window === '24h'
        ? new Date(request.asOf.getTime() - LAST_24_HOURS_WHOLE_MS).toISOString()
        : request.aggregate.start_date;
    if (!requested || !counted) return null;
    const requestedMs = isCalendarDay(requested) ? new Date(`${requested}T00:00:00`).getTime() : Date.parse(requested);
    return Date.parse(counted) > requestedMs ? counted : null;
}
