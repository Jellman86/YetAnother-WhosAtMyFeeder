import { describe, expect, it } from 'vitest';

import { periodOutlastsHistory } from './explorer-history';

// Noon, so no time zone the tests run in moves the calendar day.
const now = new Date(2026, 11, 3, 12, 0, 0);
const none = { start: '', end: '' };

describe('whether a period reaches past the history duration (#1133)', () => {
    it('says nothing when everything is kept or the duration is unknown', () => {
        for (const days of [0, null, -1, Number.NaN]) {
            expect(periodOutlastsHistory('all', none, days, now), String(days)).toBe(false);
        }
    });

    it('All time always reaches past a finite history duration', () => {
        for (const days of [7, 14, 30, 90, 365, 1000]) expect(periodOutlastsHistory('all', none, days, now)).toBe(true);
    });

    it('Last 30 days and Last 7 days reach past it only when they hold more days than it keeps', () => {
        expect(periodOutlastsHistory('month', none, 14, now)).toBe(true);
        expect(periodOutlastsHistory('month', none, 29, now)).toBe(true);
        expect(periodOutlastsHistory('month', none, 30, now)).toBe(false);
        expect(periodOutlastsHistory('week', none, 6, now)).toBe(true);
        expect(periodOutlastsHistory('week', none, 7, now)).toBe(false);
        expect(periodOutlastsHistory('week', none, 30, now)).toBe(false);
    });

    it('Today and the last 24 hours never do', () => {
        expect(periodOutlastsHistory('today', none, 1, now)).toBe(false);
        expect(periodOutlastsHistory('24h', none, 1, now)).toBe(false);
    });

    it('a custom range does when it starts before the days kept, or names no start', () => {
        // With 7 days kept, today and the six days before it are inside.
        expect(periodOutlastsHistory('custom', { start: '2026-11-27', end: '' }, 7, now)).toBe(false);
        expect(periodOutlastsHistory('custom', { start: '2026-11-26', end: '' }, 7, now)).toBe(true);
        expect(periodOutlastsHistory('custom', { start: '2026-09-01', end: '2026-09-30' }, 7, now)).toBe(true);
        expect(periodOutlastsHistory('custom', { start: '', end: '2026-12-01' }, 7, now)).toBe(true);
        expect(periodOutlastsHistory('custom', none, 7, now)).toBe(true);
    });
});
