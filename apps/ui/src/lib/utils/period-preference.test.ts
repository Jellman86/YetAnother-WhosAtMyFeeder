import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPeriodPreference } from './period-preference';

const PERIODS = ['today', 'week', 'month', 'custom'] as const;
const KEY = 'test.period';
const RANGE_KEY = 'test.custom_range';

function memoryStorage(): Pick<Storage, 'getItem' | 'setItem'> {
    const held = new Map<string, string>();
    return { getItem: (key) => held.get(key) ?? null, setItem: (key, value) => { held.set(key, value); } };
}

describe('a period remembered in this browser', () => {
    const preference = createPeriodPreference({ periodKey: KEY, customRangeKey: RANGE_KEY, periods: PERIODS, fallback: 'month' });

    beforeEach(() => vi.stubGlobal('localStorage', memoryStorage()));
    afterEach(() => vi.unstubAllGlobals());

    it('is the default until one is chosen', () => {
        expect(preference.read()).toEqual({ period: 'month', customRange: null });
    });

    it('is the last one chosen', () => {
        preference.savePeriod('week');
        preference.savePeriod('today');
        expect(preference.read().period).toBe('today');
    });

    it('keeps the exact days of a custom range', () => {
        preference.saveCustomRange({ start: '2026-10-01', end: '2026-10-12' });
        preference.savePeriod('custom');
        expect(preference.read()).toEqual({ period: 'custom', customRange: { start: '2026-10-01', end: '2026-10-12' } });
    });

    it('keeps the custom days for later when a named period is chosen after them', () => {
        preference.saveCustomRange({ start: '2026-10-01', end: '2026-10-12' });
        preference.savePeriod('week');
        expect(preference.read()).toEqual({ period: 'week', customRange: { start: '2026-10-01', end: '2026-10-12' } });
    });

    it.each(['obsolete', '', 'WEEK', '{"period":"week"}'])('is the default when the saved period is %j', (saved) => {
        localStorage.setItem(KEY, saved);
        expect(preference.read().period).toBe('month');
    });

    it.each([
        ['missing', null],
        ['not JSON', '{'],
        ['null', 'null'],
        ['half a range', '{"start":"2026-10-01"}'],
        ['the wrong types', '{"start":1,"end":2}'],
        ['not calendar days', '{"start":"2026-02-30","end":"2026-03-02"}'],
        ['inverted', '{"start":"2026-10-12","end":"2026-10-01"}'],
        ['longer than the server reads', '{"start":"2024-01-01","end":"2026-01-01"}']
    ])('is the default when the saved custom range is %s', (_why, saved) => {
        localStorage.setItem(KEY, 'custom');
        if (saved !== null) localStorage.setItem(RANGE_KEY, saved);
        expect(preference.read()).toEqual({ period: 'month', customRange: null });
    });

    it('is the default, without an error, when the browser blocks storage', () => {
        const blocked = (): never => { throw new Error('SecurityError'); };
        vi.stubGlobal('localStorage', { getItem: blocked, setItem: blocked });
        expect(() => preference.savePeriod('week')).not.toThrow();
        expect(() => preference.saveCustomRange({ start: '2026-10-01', end: '2026-10-12' })).not.toThrow();
        expect(preference.read()).toEqual({ period: 'month', customRange: null });
    });
});
