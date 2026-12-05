import { toLocalYMD } from './date-only';
import type { ExplorerDatePreset } from './explorer-query';

/** How many calendar days each named period holds, today included; All time has no end. */
const PERIOD_DAYS: Readonly<Record<Exclude<ExplorerDatePreset, 'custom'>, number>> = {
    all: Number.POSITIVE_INFINITY,
    '24h': 1,
    today: 1,
    week: 7,
    month: 30
};

/** The calendar days from `start` to today, today included, on the viewer's clock. */
function daysSince(start: string, today: Date): number | null {
    const first = new Date(`${start}T00:00:00`);
    const last = new Date(`${toLocalYMD(today)}T00:00:00`);
    if (Number.isNaN(first.getTime()) || Number.isNaN(last.getTime())) return null;
    // Rounded, so a daylight saving change inside the range never loses or adds a day.
    return Math.round((last.getTime() - first.getTime()) / 86_400_000) + 1;
}

/**
 * Whether a period reaches back past the history the owner keeps (Settings → Storage & upkeep →
 * History duration), so the Explorer's results and counts stop short of where the period starts.
 * A duration of 0 keeps everything; an unknown one says nothing rather than guess (#1133).
 */
export function periodOutlastsHistory(
    preset: ExplorerDatePreset,
    custom: { start: string; end: string },
    historyDays: number | null,
    today: Date
): boolean {
    if (historyDays === null || !Number.isFinite(historyDays) || historyDays <= 0) return false;
    if (preset !== 'custom') return PERIOD_DAYS[preset] > historyDays;
    if (!custom.start) return true;
    const days = daysSince(custom.start, today);
    return days !== null && days > historyDays;
}
