import type { SupportedLocale } from './languages';

export interface LocaleOption {
    code: SupportedLocale;
    name: string;
}

// English names let users search in English (e.g. "german", "japanese", "chinese")
// while keeping each option's visible label in its own endonym.
export const LOCALE_ENGLISH_NAMES: Readonly<Record<SupportedLocale, string>> = {
    en: 'English',
    es: 'Spanish',
    fr: 'French',
    de: 'German',
    ja: 'Japanese',
    zh: 'Chinese',
    ru: 'Russian',
    pt: 'Portuguese',
    it: 'Italian',
    pl: 'Polish'
};

// Strip combining marks and fold characters that NFD does not decompose (đ, ł)
// so queries like "francais", "espanol", "portugues", and "lodz" match cleanly.
export function normalizeLocaleQuery(value: string): string {
    return value
        .trim()
        .normalize('NFD')
        .replace(/\p{M}/gu, '')
        .replace(/[đĐ]/g, 'd')
        .replace(/[łŁ]/g, 'l')
        .toLowerCase();
}

export function filterLocales<T extends LocaleOption>(locales: ReadonlyArray<T>, query: string): T[] {
    const needle = normalizeLocaleQuery(query);
    if (!needle) return [...locales];
    return locales.filter((locale) => {
        const code = normalizeLocaleQuery(locale.code);
        const endonym = normalizeLocaleQuery(locale.name);
        const english = normalizeLocaleQuery(LOCALE_ENGLISH_NAMES[locale.code] ?? '');
        return code.includes(needle) || endonym.includes(needle) || english.includes(needle);
    });
}
