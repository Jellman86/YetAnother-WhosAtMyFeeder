import { toLocalYMD } from './date-only';

/** Inclusive calendar days (`YYYY-MM-DD`) chosen for a custom date range. */
export interface CustomDateRange {
    start: string;
    end: string;
}

export type CustomRangeValidation =
    | { status: 'valid'; range: CustomDateRange }
    | { status: 'incomplete' }
    | { status: 'inverted' };

/** True when `value` is a real calendar day formatted `YYYY-MM-DD`, as a date input gives it. */
export function isCalendarDay(value: string | null | undefined): value is string {
    if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const [year, month, day] = value.split('-').map(Number);
    const date = new Date(Date.UTC(year, month - 1, day));
    return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

/** Default custom range: start of the viewer's current month through today. */
export function defaultCustomDateRange(now: Date = new Date()): CustomDateRange {
    const today = toLocalYMD(now);
    const monthStart = new Date(now.getFullYear(), now.getMonth(), 1);
    return { start: toLocalYMD(monthStart), end: today };
}

/** Validate a custom date pair so incomplete or inverted edits never fire broken API requests. */
export function validateCustomDateRange(start: string, end: string): CustomRangeValidation {
    const validStart = isCalendarDay(start) ? start : '';
    const validEnd = isCalendarDay(end) ? end : '';
    if (!validStart || !validEnd) return { status: 'incomplete' };
    if (validStart > validEnd) return { status: 'inverted' };
    return { status: 'valid', range: { start: validStart, end: validEnd } };
}
