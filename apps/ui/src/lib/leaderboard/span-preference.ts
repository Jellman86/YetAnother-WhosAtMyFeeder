import type { LeaderboardSpan } from '../api';
import type { CustomDateRange } from '../utils/custom-date-range';
import { createPeriodPreference } from '../utils/period-preference';
import { LEADERBOARD_SPANS } from './period';

const preference = createPeriodPreference<NonNullable<LeaderboardSpan>>({
    periodKey: 'yawamf.leaderboard.span',
    customRangeKey: 'yawamf.leaderboard.custom_range',
    periods: LEADERBOARD_SPANS,
    fallback: 'month'
});

export function readLeaderboardCustomRange(): CustomDateRange | null {
    return preference.read().customRange;
}

export function saveLeaderboardCustomRange(range: CustomDateRange): void {
    preference.saveCustomRange(range);
}

export function readLeaderboardSpan(): NonNullable<LeaderboardSpan> {
    return preference.read().period;
}

export function saveLeaderboardSpan(span: NonNullable<LeaderboardSpan>): void {
    preference.savePeriod(span);
}
