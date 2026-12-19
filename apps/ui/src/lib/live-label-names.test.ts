import { addMessages, init, locale } from 'svelte-i18n';
import { get } from 'svelte/store';
import { beforeAll, beforeEach, describe, expect, it } from 'vitest';
import { finalResult, liveLabelNames, parseLiveLabelNames } from './live-label-names';

const GREAT_TIT = parseLiveLabelNames({
    label: 'Great tit',
    scientific_name: 'Parus major',
    common_names: { en: 'Great Tit', ru: 'Большая синица' }
});

beforeAll(async () => {
    addMessages('en', { common: { unknown_bird: 'Unknown bird' } });
    addMessages('ru', { common: { unknown_bird: 'Неизвестная птица' } });
    await init({ fallbackLocale: 'en', initialLocale: 'en' });
});

beforeEach(async () => { await locale.set('en'); });

describe('liveLabelNames', () => {
    it('names a frame in the language on screen and follows a change of language during the run', async () => {
        const seen: string[] = [];
        const stop = liveLabelNames.subscribe((name) => seen.push(name('Great tit', GREAT_TIT, true, false)));
        expect(seen.at(-1)).toBe('Great Tit');
        await locale.set('ru');
        expect(seen.at(-1)).toBe('Большая синица');
        stop();
    });

    it('respects the naming preference, as every record does', async () => {
        await locale.set('ru');
        const name = get(liveLabelNames);
        expect(name('Great tit', GREAT_TIT, true, true)).toBe('Parus major');
        expect(name('Great tit', GREAT_TIT, false, false)).toBe('Parus major');
    });

    it('reads English for a language the server does not name birds in', async () => {
        addMessages('pl', { common: { unknown_bird: 'Nieznany ptak' } });
        await locale.set('pl');
        expect(get(liveLabelNames)('Great tit', GREAT_TIT, true, false)).toBe('Great Tit');
    });

    it('says unknown bird for every placeholder, whether the server or an older payload sent it', async () => {
        await locale.set('ru');
        const name = get(liveLabelNames);
        const placeholder = parseLiveLabelNames({ label: 'Unknown Bird', scientific_name: null, common_names: {} });
        expect(name('my own unknown label', placeholder, true, false)).toBe('Неизвестная птица');
        for (const raw of ['Unknown', 'Unknown Bird', 'Background', ' background ']) {
            expect(name(raw, null, true, false)).toBe('Неизвестная птица');
        }
    });

    it('keeps the raw label when the payload has no names, and says nothing for an empty one', () => {
        const name = get(liveLabelNames);
        expect(name('Great tit', undefined, true, false)).toBe('Great tit');
        expect(name('', null, true, false)).toBe('');
        expect(name(null, null, true, false)).toBe('');
    });

    it('matches locales regardless of casing or region separator', async () => {
        for (const tag of ['RU', 'ru_RU', 'ru-RU']) {
            await locale.set(tag);
            expect(get(liveLabelNames)('Great tit', GREAT_TIT, true, false), tag).toBe('Большая синица');
        }
    });
});

describe('parseLiveLabelNames', () => {
    it('refuses anything that is not a set of names', () => {
        for (const value of [null, undefined, 'Great tit', 4, [], {}, { label: 4 }, { label: '' }, { label: '   ' }]) {
            expect(parseLiveLabelNames(value)).toBeNull();
        }
        expect(parseLiveLabelNames({
            label: 'Great tit',
            scientific_name: '   ',
            common_names: { en: 'Great Tit', ru: '   ', de: null }
        })).toEqual({
            label: 'Great tit', scientificName: null, commonNames: { en: 'Great Tit' }
        });
        expect(parseLiveLabelNames({ label: 'Great tit', scientific_name: 4, common_names: 'Parus major' })).toEqual({
            label: 'Great tit', scientificName: null, commonNames: {}
        });
        expect(parseLiveLabelNames({ label: 'Great tit', scientific_name: 'Parus major', common_names: ['Great Tit'] })).toEqual({
            label: 'Great tit', scientificName: 'Parus major', commonNames: {}
        });
    });
});

describe('finalResult', () => {
    it('reads the first result with its names, and older results without them', () => {
        expect(finalResult([{ label: 'Great tit', score: 0.91, label_names: { label: 'Great tit', scientific_name: 'Parus major', common_names: {} } }])).toEqual({
            label: 'Great tit', score: 0.91, names: { label: 'Great tit', scientificName: 'Parus major', commonNames: {} }
        });
        expect(finalResult([{ label: 'Great tit' }])).toEqual({ label: 'Great tit', score: null, names: null });
        expect(finalResult([{ label: 'Great tit', score: Number.NaN }])).toEqual({ label: 'Great tit', score: null, names: null });
        expect(finalResult([{ label: 'Great tit', score: Number.POSITIVE_INFINITY }])).toEqual({ label: 'Great tit', score: null, names: null });
    });

    it('is nothing when the run ended without a result', () => {
        for (const value of [[], null, undefined, 'x', [null], [{ label: '' }], [{ label: '   ' }], [{ score: 0.4 }]]) expect(finalResult(value)).toBeNull();
    });
});
