import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defaultExplorerQuery, parseExplorerQuery } from './explorer-query';
import { markOwnExplorerAddress, openingExplorerQuery, saveExplorerDates, saveExplorerGrouping } from './explorer-preference';

const OWNER = { owner: true };

function memoryStorage(): Pick<Storage, 'getItem' | 'setItem'> {
    const held = new Map<string, string>();
    return { getItem: (key) => held.get(key) ?? null, setItem: (key, value) => { held.set(key, value); } };
}

const opened = (search = '', state: unknown = null) => openingExplorerQuery(search, state, OWNER);

describe('the view the Explorer opens with', () => {
    beforeEach(() => vi.stubGlobal('localStorage', memoryStorage()));
    afterEach(() => vi.unstubAllGlobals());

    it('is all time and visits on a first visit', () => {
        expect(opened()).toEqual({ query: defaultExplorerQuery(), customDatesRemembered: false });
    });

    it('is the last time range and the last Visits or Captures choice', () => {
        saveExplorerDates('week', '', '');
        saveExplorerGrouping(false);
        expect(opened()).toEqual({ query: { ...defaultExplorerQuery(), datePreset: 'week', groupVisits: false }, customDatesRemembered: false });
    });

    it('returns to visits and all time once those are chosen again', () => {
        saveExplorerDates('week', '', '');
        saveExplorerGrouping(false);
        saveExplorerDates('all', '', '');
        saveExplorerGrouping(true);
        expect(opened().query).toEqual(defaultExplorerQuery());
    });

    it('keeps the exact days of a custom range', () => {
        saveExplorerDates('custom', '2026-10-01', '2026-10-12');
        expect(opened()).toEqual({
            query: { ...defaultExplorerQuery(), datePreset: 'custom', customStartDate: '2026-10-01', customEndDate: '2026-10-12' },
            customDatesRemembered: true
        });
    });

    it.each([['', ''], ['2026-10-01', ''], ['', '2026-10-12'], ['2026-10-12', '2026-10-01'], ['2024-01-01', '2026-01-01']])(
        'keeps the last whole range while a custom one from %j to %j is unfinished or not valid',
        (start, end) => {
            saveExplorerDates('week', '', '');
            saveExplorerDates('custom', start, end);
            expect(opened().query.datePreset).toBe('week');
        }
    );

    it('is today\'s default for a saved view that is out of date', () => {
        localStorage.setItem('yawamf.explorer.date', 'fortnight');
        localStorage.setItem('yawamf.explorer.show', 'everything');
        expect(opened()).toEqual({ query: defaultExplorerQuery(), customDatesRemembered: false });
    });

    it('is the default, without an error, when the browser blocks storage', () => {
        const blocked = (): never => { throw new Error('SecurityError'); };
        vi.stubGlobal('localStorage', { getItem: blocked, setItem: blocked });
        expect(() => saveExplorerDates('week', '', '')).not.toThrow();
        expect(() => saveExplorerGrouping(false)).not.toThrow();
        expect(opened().query).toEqual(defaultExplorerQuery());
    });

    it.each([
        'species=Prunella%20modularis', 'camera=garden', 'date=all', 'date=month', 'show=visits', 'show=captures', 'favorites=1',
        'visitors=garden&review=pending', 'page=2', 'date=fortnight',
        'event=clip-1', 'event=clip-1&video=1&share=token', 'garden_capture=f0000000000000000000000000000000', 'detection=clip-1'
    ])('is the link\'s own, with nothing saved mixed in, for ?%s', (search) => {
        saveExplorerDates('week', '', '');
        saveExplorerGrouping(false);
        expect(opened(`?${search}`)).toEqual({ query: parseExplorerQuery(search, OWNER), customDatesRemembered: false });
        expect(opened().query).toMatchObject({ datePreset: 'week', groupVisits: false });
    });

    it('stays all time and visits for a history entry the Explorer left at its defaults', () => {
        // A linked view cleared back to the defaults has an empty address, as a menu link has.
        const state = markOwnExplorerAddress({ other: 'kept' });
        expect(state).toMatchObject({ other: 'kept' });
        saveExplorerDates('week', '', '');
        expect(opened('', state).query).toEqual(defaultExplorerQuery());
        expect(opened('', { other: 'kept' }).query.datePreset).toBe('week');
    });
});
