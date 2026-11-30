import { beforeAll, describe, expect, it } from 'vitest';
import { addMessages, format, init, locale } from 'svelte-i18n';
import { get } from 'svelte/store';

import enDashboard from '../i18n/locales/en/dashboard.json';
import deDashboard from '../i18n/locales/de/dashboard.json';

/**
 * The day bar's notes under Visits and Species. Visits says how many captures its visits were
 * folded from (#1152). Species leaves Unknown birds out, so it says how many there were beside it,
 * and the reason opens on hover, focus or tap: naming one can join it to a visit of its species,
 * so Visits can fall while no capture is lost (#1096, #1146). The browser tests check how it opens.
 */
describe('the day bar says what Visits were folded from and which visits Species leaves out', () => {
    beforeAll(async () => {
        addMessages('en', { dashboard: enDashboard });
        addMessages('de', { dashboard: deDashboard });
        await init({ fallbackLocale: 'en', initialLocale: 'en' });
    });

    it('says how many captures the visits were folded from', async () => {
        await locale.set('en');
        const t = get(format);
        expect(t('dashboard.day_bar.visits_captures', { values: { count: 1 } })).toBe('from 1 capture');
        expect(t('dashboard.day_bar.visits_captures', { values: { count: 161 } })).toBe('from 161 captures');
    });

    it('counts the Unknown birds beside Species in a few words that fit one line', async () => {
        await locale.set('en');
        const t = get(format);
        expect(t('dashboard.day_bar.species_unknown_short', { values: { count: 1 } })).toBe('plus 1 Unknown bird');
        expect(t('dashboard.day_bar.species_unknown_short', { values: { count: 4 } })).toBe('plus 4 Unknown birds');
    });

    it('explains that Species leaves Unknown birds out, that naming one can make Visits fall, and that no capture is removed', async () => {
        await locale.set('en');
        const t = get(format);
        expect(t('dashboard.day_bar.species_unknown', { values: { count: 3 } })).toBe(
            '3 visits are Unknown birds, which Species leaves out. An Unknown bird is usually its own visit. Once it is named, by the model or by hand, ' +
                'it can join a visit of the same species on the same camera within the visit gap, so Visits can fall. No capture is removed.'
        );
        expect(t('dashboard.day_bar.species_unknown', { values: { count: 1 } })).toMatch(/^1 visit is an Unknown bird, which Species leaves out\. /);
    });

    it('says the same in German', async () => {
        await locale.set('de');
        const t = get(format);
        expect(t('dashboard.day_bar.visits_captures', { values: { count: 2 } })).toBe('aus 2 Aufnahmen');
        expect(t('dashboard.day_bar.species_unknown_short', { values: { count: 2 } })).toBe('plus 2 Unbekannte Vögel');
        expect(t('dashboard.day_bar.species_unknown', { values: { count: 2 } })).toMatch(
            /^2 Besuche sind Unbekannte Vögel, die bei den Arten nicht mitgezählt werden\. .*Deshalb können die Besuche sinken\. Keine Aufnahme wird entfernt\.$/
        );
        await locale.set('en');
    });
});
