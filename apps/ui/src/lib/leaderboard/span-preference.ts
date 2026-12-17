import type { LeaderboardSpan } from '../api';
import { validateCustomDateRange, type CustomDateRange } from '../utils/custom-date-range';
import { LEADERBOARD_SPANS } from './period';

const STORAGE_KEY = 'yawamf.leaderboard.span';
const CUSTOM_RANGE_STORAGE_KEY = 'yawamf.leaderboard.custom_range';

export function readLeaderboardCustomRange(): CustomDateRange | null {
    try {
        const raw = localStorage.getItem(CUSTOM_RANGE_STORAGE_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw) as { start?: unknown; end?: unknown } | null;
        if (!parsed || typeof parsed.start !== 'string' || typeof parsed.end !== 'string') return null;
        const result = validateCustomDateRange(parsed.start, parsed.end);
        return result.status === 'valid' ? result.range : null;
    } catch {
        return null;
    }
}

export function saveLeaderboardCustomRange(range: CustomDateRange): void {
    try {
        localStorage.setItem(CUSTOM_RANGE_STORAGE_KEY, JSON.stringify(range));
    } catch {
        // The range still works for the open page when storage is unavailable.
    }
}

export function readLeaderboardSpan(): NonNullable<LeaderboardSpan> {
    try {
        const saved = localStorage.getItem(STORAGE_KEY);
        const matched = LEADERBOARD_SPANS.find((span) => span === saved);
        if (!matched) return 'month';
        if (matched === 'custom' && readLeaderboardCustomRange() === null) return 'month';
        return matched;
    } catch {
        return 'month';
    }
}

export function saveLeaderboardSpan(span: NonNullable<LeaderboardSpan>): void {
    try {
        localStorage.setItem(STORAGE_KEY, span);
    } catch {
        // The range still works for the open page when storage is unavailable.
    }
}
