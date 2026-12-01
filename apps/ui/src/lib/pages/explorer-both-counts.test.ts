import { beforeAll, describe, expect, it } from 'vitest';
import { addMessages, format, init, locale } from 'svelte-i18n';
import { get } from 'svelte/store';

import enVisits from '../i18n/locales/en/visits.json';
import deVisits from '../i18n/locales/de/visits.json';
import { explorerCountMessage, measuredFigure } from '../utils/explorer-results';
import eventsPageSource from './Events.svelte?raw';

/**
 * The Explorer's count states visits and captures together, whichever view is on (#1152). The
 * figure the results are listed in leads, so it is the one the pages and the filter counts follow;
 * the other unit of the same results is read with it and follows.
 */
describe('the Explorer count states visits and captures together', () => {
    beforeAll(async () => {
        addMessages('en', { visits: enVisits });
        addMessages('de', { visits: deVisits });
        await init({ fallbackLocale: 'en', initialLocale: 'en' });
    });

    const say = (unit: 'visits' | 'captures', total: number, other: number | null): string => {
        const message = explorerCountMessage(unit, total, other);
        return get(format)(message.key, { values: message.values, default: message.fallback });
    };

    it('leads with visits in Visits, then the captures they hold', async () => {
        await locale.set('en');
        expect(say('visits', 94, 107)).toBe('94 visits, from 107 captures');
        expect(say('visits', 1, 1)).toBe('1 visit, from 1 capture');
    });

    it('leads with captures in Captures, then the visits they belong to, as the glossary pairs them', async () => {
        await locale.set('en');
        expect(say('captures', 107, 94)).toBe('107 captures in 94 visits');
        expect(say('captures', 1, 1)).toBe('1 capture in 1 visit');
    });

    it('says the two figures in German with the glossary words', async () => {
        await locale.set('de');
        expect(say('visits', 94, 107)).toBe('94 Besuche, aus 107 Aufnahmen');
        expect(say('captures', 107, 94)).toBe('107 Aufnahmen in 94 Besuchen');
        expect(say('captures', 1, 1)).toBe('1 Aufnahme in 1 Besuch');
    });

    it('states the listed figure alone when the other was not read', async () => {
        await locale.set('en');
        expect(say('visits', 94, null)).toBe('94 visits');
        expect(say('captures', 107, null)).toBe('107 captures');
    });

    it('states no second zero when nothing was found', async () => {
        // A figure that would be zero is left out of the count; with no results the other is zero too.
        await locale.set('en');
        expect(say('visits', 0, 0)).toBe('0 visits');
        expect(say('captures', 0, 0)).toBe('0 captures');
    });

    it('takes only a real number from the server as the other figure', () => {
        expect(measuredFigure(107)).toBe(107);
        expect(measuredFigure(0)).toBe(0);
        expect(measuredFigure(null)).toBeNull();
        expect(measuredFigure(undefined)).toBeNull();
        expect(measuredFigure(Number.NaN)).toBeNull();
    });

    it('reads both figures of a pair in one request, and never makes the Captures list wait for its visits', () => {
        // Visits: the captures the visits hold come in the visits read itself.
        expect(eventsPageSource).toContain('nextOther = measuredFigure(result.capture_total);');
        expect(eventsPageSource).toMatch(/totalCount = nextTotal;\s*otherCount = nextOther;/);
        // Captures: the list waits only for the plain count; the pair is its own request, read alongside.
        expect(eventsPageSource).toContain('pairRead = fetchEventsCount({ ...counted, withVisitCount: true, requestKey: EVENTS_PAGE_REQUEST_KEYS.pair })');
        const listRead = eventsPageSource.slice(eventsPageSource.indexOf('const [captures, countRes] = await Promise.all(['));
        expect(listRead.slice(0, listRead.indexOf(']);'))).not.toContain('withVisitCount');
        // The pair replaces the count whole, from its own response, and only for the read that asked for it.
        expect(eventsPageSource).toMatch(/if \(!pair \|\| !load\.isCurrent\(\)\) return;\s*totalCount = pair\.count;\s*otherCount = measuredFigure\(pair\.visit_count\);/);
    });
});
