import { describe, expect, it } from 'vitest';
import { DRAFT_LANGUAGES, LANGUAGES } from './languages';
import { filterLocales, LOCALE_ENGLISH_NAMES, normalizeLocaleQuery } from './locale-search';

const ALL_LOCALES = [...LANGUAGES, ...DRAFT_LANGUAGES];

describe('locale search', () => {
    it('provides an English name for every published and draft locale', () => {
        for (const locale of ALL_LOCALES) {
            expect(LOCALE_ENGLISH_NAMES[locale.code]?.length, locale.code).toBeGreaterThan(0);
        }
    });

    it('folds diacritics as well as Vietnamese đ and Polish ł', () => {
        expect(normalizeLocaleQuery('  Français  ')).toBe('francais');
        expect(normalizeLocaleQuery('Español')).toBe('espanol');
        expect(normalizeLocaleQuery('Português')).toBe('portugues');
        expect(normalizeLocaleQuery('Đức')).toBe('duc');
        expect(normalizeLocaleQuery('Łódź')).toBe('lodz');
    });

    it('returns all locales for empty or whitespace-only queries', () => {
        expect(filterLocales(ALL_LOCALES, '')).toHaveLength(ALL_LOCALES.length);
        expect(filterLocales(ALL_LOCALES, '   ')).toHaveLength(ALL_LOCALES.length);
    });

    it('matches endonyms, English names, diacritic-free queries, and locale codes', () => {
        expect(filterLocales(ALL_LOCALES, 'francais').map((l) => l.code)).toEqual(['fr']);
        expect(filterLocales(ALL_LOCALES, 'german').map((l) => l.code)).toEqual(['de']);
        expect(filterLocales(ALL_LOCALES, '日本語').map((l) => l.code)).toEqual(['ja']);
        expect(filterLocales(ALL_LOCALES, 'japanese').map((l) => l.code)).toEqual(['ja']);
        expect(filterLocales(ALL_LOCALES, 'russian').map((l) => l.code)).toEqual(['ru']);
        expect(filterLocales(ALL_LOCALES, 'chinese').map((l) => l.code)).toEqual(['zh']);
        expect(filterLocales(ALL_LOCALES, 'portugues').map((l) => l.code)).toEqual(['pt']);
        expect(filterLocales(ALL_LOCALES, 'español').map((l) => l.code)).toEqual(['es']);
        expect(filterLocales(ALL_LOCALES, 'espanol').map((l) => l.code)).toEqual(['es']);
        expect(filterLocales(ALL_LOCALES, 'italian').map((l) => l.code)).toEqual(['it']);
        expect(filterLocales(ALL_LOCALES, 'polish').map((l) => l.code)).toEqual(['pl']);
        expect(filterLocales(ALL_LOCALES, 'pl').map((l) => l.code)).toEqual(['pl']);
    });

    it('returns an empty array when nothing matches', () => {
        expect(filterLocales(ALL_LOCALES, 'klingon')).toEqual([]);
    });
});
