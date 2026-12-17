import { describe, expect, it } from 'vitest';
import { defaultCustomDateRange, isCalendarDay, validateCustomDateRange } from './custom-date-range';

describe('custom date range helpers', () => {
    it('accepts only real YYYY-MM-DD calendar days', () => {
        expect(isCalendarDay('2026-10-01')).toBe(true);
        expect(isCalendarDay('2024-02-29')).toBe(true);
        expect(isCalendarDay('2026-02-29')).toBe(false);
        expect(isCalendarDay('2026-13-01')).toBe(false);
        expect(isCalendarDay('2026-10-1')).toBe(false);
        expect(isCalendarDay('')).toBe(false);
        expect(isCalendarDay(null)).toBe(false);
    });

    it('defaults to the start of the current month through today', () => {
        expect(defaultCustomDateRange(new Date(2026, 9, 15, 14, 30))).toEqual({
            start: '2026-10-01',
            end: '2026-10-15'
        });
        expect(defaultCustomDateRange(new Date(2026, 9, 1, 8, 0))).toEqual({
            start: '2026-10-01',
            end: '2026-10-01'
        });
    });

    it('validates complete, single-day, incomplete, inverted, and over-limit ranges', () => {
        expect(validateCustomDateRange('2026-10-01', '2026-10-15')).toEqual({
            status: 'valid',
            range: { start: '2026-10-01', end: '2026-10-15' }
        });
        expect(validateCustomDateRange('2026-10-15', '2026-10-15')).toEqual({
            status: 'valid',
            range: { start: '2026-10-15', end: '2026-10-15' }
        });
        expect(validateCustomDateRange('2025-01-01', '2026-01-01')).toEqual({
            status: 'valid',
            range: { start: '2025-01-01', end: '2026-01-01' }
        });
        expect(validateCustomDateRange('2025-01-01', '2026-01-02')).toEqual({
            status: 'too_long',
            maxDays: 365
        });
        expect(validateCustomDateRange('2026-10-01', '')).toEqual({ status: 'incomplete' });
        expect(validateCustomDateRange('', '2026-10-15')).toEqual({ status: 'incomplete' });
        expect(validateCustomDateRange('2026-10-15', '2026-10-01')).toEqual({ status: 'inverted' });
    });
});
