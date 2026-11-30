/**
 * The one list of the app's languages. The pickers, the loader, browser-language detection and the
 * locale tests all read it, so adding a language is an entry here plus its files under `locales/`.
 * docs/development/translating.md walks through it.
 */
interface Language {
    /** The two-letter code: the folder under `locales/` and what the server is asked in. */
    code: string;
    /** The language's name in itself, as its speakers look for it in a list. */
    name: string;
    /** Written in Latin letters, which the dyslexia-friendly font can draw. */
    latinScript: boolean;
}

/** Complete translations, in the order the pickers list them. English first: it is the fallback. */
export const LANGUAGES = [
    { code: 'en', name: 'English', latinScript: true },
    { code: 'es', name: 'Español', latinScript: true },
    { code: 'fr', name: 'Français', latinScript: true },
    { code: 'de', name: 'Deutsch', latinScript: true },
    { code: 'ja', name: '日本語', latinScript: false },
    { code: 'zh', name: '中文', latinScript: false },
    { code: 'ru', name: 'Русский', latinScript: false },
    { code: 'pt', name: 'Português', latinScript: true },
    { code: 'it', name: 'Italiano', latinScript: true }
] as const satisfies readonly Language[];

/**
 * Translations still being written. A draft may lack keys, which show in English. It is checked for
 * what it does hold, and is left out of the pickers and of the built app unless drafts are asked for.
 */
export const DRAFT_LANGUAGES = [
    { code: 'pl', name: 'Polski', latinScript: true }
] as const satisfies readonly Language[];

type PublishedLocale = (typeof LANGUAGES)[number]['code'];
type DraftLocale = (typeof DRAFT_LANGUAGES)[number]['code'];
/** Any language the app can show: a published one, or a draft where drafts are offered. */
export type SupportedLocale = PublishedLocale | DraftLocale;

export const PUBLISHED_LOCALES: readonly PublishedLocale[] = LANGUAGES.map(({ code }) => code);
export const DRAFT_LOCALES: readonly DraftLocale[] = DRAFT_LANGUAGES.map(({ code }) => code);

/**
 * Set when the app is started or built with `VITE_DRAFT_LANGUAGES=1`, which is how a translator
 * sees their work. Vite writes the value in at build time, so an ordinary build carries no draft.
 */
const DRAFTS_OFFERED = import.meta.env.VITE_DRAFT_LANGUAGES === '1';

/** The languages a person can choose. A draft is named as one: only its translator sees the word. */
export function languagesOffered(withDrafts: boolean): ReadonlyArray<{ code: SupportedLocale; name: string; latinScript: boolean }> {
    if (!withDrafts) return LANGUAGES;
    return [...LANGUAGES, ...DRAFT_LANGUAGES.map((language) => ({ ...language, name: `${language.name} (draft)` }))];
}

export const LANGUAGE_CHOICES = languagesOffered(DRAFTS_OFFERED);
