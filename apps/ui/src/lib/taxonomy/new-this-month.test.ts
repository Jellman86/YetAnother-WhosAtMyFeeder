import { describe, expect, it } from 'vitest';
import { liveVisitors } from '../test-support/live-visitors';
import { canTellWhoIsNew, newThisMonth } from './new-this-month';

const NOW = new Date('2027-01-02T12:00:00Z');
const DAY = 86_400_000;
const ago = (days: number, extra = 0) => new Date(NOW.getTime() - days * DAY + extra).toISOString();
const seen = (taxon_id: number, first_seen: string | null, overrides = {}) => ({
    taxon_id,
    rank: 'species',
    visits: first_seen ? 3 : 0,
    first_seen,
    ...overrides
});

describe('whether a first visit is known to be the first', () => {
    it('is when the whole history can be read', () => {
        expect(canTellWhoIsNew({ scope: 'all', kept_days: null })).toBe(true);
    });

    it('is never for a guest, whose window hides whether an animal had been here before', () => {
        expect(canTellWhoIsNew({ scope: 'shared', kept_days: null })).toBe(false);
    });

    it('is not when records are deleted too soon to compare a month with the one before', () => {
        expect(canTellWhoIsNew({ scope: 'all', kept_days: 59 })).toBe(false);
        expect(canTellWhoIsNew({ scope: 'all', kept_days: 60 })).toBe(true);
    });
});

describe('new this month', () => {
    it('marks the animals first seen in the last 30 days', () => {
        const found = newThisMonth([seen(1, ago(90)), seen(2, ago(29)), seen(3, ago(31)), seen(4, ago(0))], NOW);
        expect(found && [...found]).toEqual([2, 4]);
    });

    it('counts a first visit exactly 30 days ago', () => {
        expect(newThisMonth([seen(1, ago(90)), seen(2, ago(30))], NOW)?.has(2)).toBe(true);
        expect(newThisMonth([seen(1, ago(90)), seen(2, ago(30, -1))], NOW)?.has(2)).toBe(false);
    });

    it('is not offered until the history began 30 days before that, or everything would be new', () => {
        expect(newThisMonth([seen(1, ago(59)), seen(2, ago(3))], NOW)).toBeNull();
        expect(newThisMonth([seen(1, ago(60)), seen(2, ago(3))], NOW)).not.toBeNull();
        expect(newThisMonth([seen(1, ago(7)), seen(2, ago(3))], NOW)).toBeNull();
        expect(newThisMonth([], NOW)).toBeNull();
    });

    it('lets any record show how far back the history goes, and calls only species new', () => {
        const order = seen(9, ago(75), { rank: 'order' });
        const found = newThisMonth([order, seen(2, ago(3)), seen(10, ago(4), { rank: 'family' })], NOW);
        expect(found && [...found]).toEqual([2]);
    });

    it('ignores what was only heard, and a date it cannot read', () => {
        const found = newThisMonth([seen(1, ago(90)), seen(2, null), seen(3, 'not a date')], NOW);
        expect(found && [...found]).toEqual([]);
    });

    it('finds the two newcomers of a real feeder', () => {
        expect(newThisMonth(liveVisitors({ now: NOW }).taxa, NOW)?.size).toBe(2);
    });
});
