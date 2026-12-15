import type { LeaderboardSpan } from '../api';
import { LEADERBOARD_SPANS } from './period';

const STORAGE_KEY = 'yawamf.leaderboard.span';

export function readLeaderboardSpan(): NonNullable<LeaderboardSpan> {
    try {
        const saved = localStorage.getItem(STORAGE_KEY);
        return LEADERBOARD_SPANS.find((span) => span === saved) ?? 'month';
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
