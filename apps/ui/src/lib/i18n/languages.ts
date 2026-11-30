/**
 * The one list of the app's languages. The pickers (through `language-choices.ts`), the loader,
 * browser-language detection, the build and the locale tests all read it, so adding a language is an
 * entry here plus its files under `locales/`. docs/development/translating.md walks through it.
 * Plain data, with no build-time values, so that `vite.config.ts` can read it too.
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

// Marked pure so that an ordinary build, which reads no draft, drops the draft list and its name.
export const PUBLISHED_LOCALES: readonly PublishedLocale[] = /* @__PURE__ */ LANGUAGES.map(({ code }) => code);
export const DRAFT_LOCALES: readonly DraftLocale[] = /* @__PURE__ */ DRAFT_LANGUAGES.map(({ code }) => code);

/** The languages a person can choose. A draft is named as one: only its translator sees the word. */
export function languagesOffered(withDrafts: boolean): ReadonlyArray<{ code: SupportedLocale; name: string; latinScript: boolean }> {
    if (!withDrafts) return LANGUAGES;
    return [...LANGUAGES, ...DRAFT_LANGUAGES.map((language) => ({ ...language, name: `${language.name} (draft)` }))];
}
