import { get } from 'svelte/store';
import { _, init, locale, register, waitLocale } from 'svelte-i18n';

import { lazyComponent } from '../app/lazy-component';
import { requestActivity } from '../api/core';
import { activateApiLanguage, announceLanguageChange, askInBeforeShowing, stopHolding } from './api-language.svelte';
import { switchLanguageTogether } from './language-switch';
import { LANGUAGE_CHOICES } from './language-choices';
import type { SupportedLocale } from './languages';
import type { LocaleDictionary } from './locale-partition';

type LocaleModule = { default: LocaleDictionary };

const appVersion = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : 'unknown';
void appVersion; // version available in diagnostics reports and window.__APP_VERSION__

function normalizeLocale(value: unknown): SupportedLocale | null {
    if (typeof value !== 'string') return null;
    const base = value.trim().split(/[-_]/)[0]?.toLowerCase();
    if (!base) return null;
    return LANGUAGE_CHOICES.find(({ code }) => code === base)?.code ?? null;
}

function determineLocale(): SupportedLocale {
    let candidate: SupportedLocale | null = null;
    try {
        candidate = normalizeLocale(localStorage.getItem('preferred-language'));
    } catch {
        // Storage can be unavailable in private or embedded browser contexts.
    }

    if (!candidate && typeof navigator !== 'undefined') {
        const browserLanguage = Array.isArray(navigator.languages)
            ? navigator.languages[0]
            : navigator.language;
        candidate = normalizeLocale(browserLanguage);
    }

    return candidate ?? 'en';
}

function registerLocaleWithRetry(
    localeCode: SupportedLocale,
    importLocale: () => Promise<LocaleModule>
): void {
    const loadLocale = lazyComponent(importLocale);
    const registeredLoader = async (): Promise<LocaleModule> => {
        try {
            return await loadLocale();
        } catch (error: unknown) {
            // svelte-i18n consumes a registered loader before awaiting it. Put it
            // back so a transient network failure can recover on the next choice.
            register(localeCode, registeredLoader);
            throw error;
        }
    };
    register(localeCode, registeredLoader);
}

// Each language is one lazily loaded chunk joining its domain files (see locale-partition.ts).
registerLocaleWithRetry('en', () => import('./locales/en'));
registerLocaleWithRetry('es', () => import('./locales/es'));
registerLocaleWithRetry('fr', () => import('./locales/fr'));
registerLocaleWithRetry('de', () => import('./locales/de'));
registerLocaleWithRetry('ja', () => import('./locales/ja'));
registerLocaleWithRetry('zh', () => import('./locales/zh'));
registerLocaleWithRetry('ru', () => import('./locales/ru'));
registerLocaleWithRetry('pt', () => import('./locales/pt'));
registerLocaleWithRetry('it', () => import('./locales/it'));
// A draft is loaded only where drafts are offered (languages.ts). The condition is written out here
// because the bundler drops the block, and the draft's chunk, only when it can see the constant.
if (import.meta.env.VITE_DRAFT_LANGUAGES === '1') {
    registerLocaleWithRetry('pl', () => import('./locales/pl'));
}

const initialLocale = determineLocale();

// The page declares the language that is on screen, so a screen reader pronounces it with the right
// voice and long words hyphenate by the right rules. index.html can only ever say "en".
const DOCUMENT_LANGUAGE: Partial<Record<SupportedLocale, string>> = { zh: 'zh-Hans' };
// The store changes only once a language has loaded, so the server is asked in the language now on
// screen, in the same step as the words change: no read can go out between the two.
locale.subscribe((active) => {
    const language = normalizeLocale(active);
    if (!language) return;
    activateApiLanguage(language);
    if (typeof document !== 'undefined') document.documentElement.lang = DOCUMENT_LANGUAGE[language] ?? language;
});

async function initializeI18n(): Promise<void> {
    try {
        await init({
            fallbackLocale: 'en',
            initialLocale
        });
    } catch (error: unknown) {
        if (initialLocale === 'en') throw error;
        console.warn(`[i18n] Could not load ${initialLocale}; falling back to English.`);
        await locale.set('en');
    }
}

export const i18nReady = initializeI18n();

let changes: Promise<unknown> = Promise.resolve();

/**
 * Changes the language on screen, its words and the server's bird names together (#1132). A second
 * choice made while one is under way waits for it, so the last choice is the one that stays.
 */
export function setAppLocale(value: string): Promise<boolean> {
    const change = changes.then(() => changeLocale(value));
    changes = change.catch(() => undefined);
    return change;
}

async function changeLocale(value: string): Promise<boolean> {
    const nextLocale = normalizeLocale(value);
    if (!nextLocale) return false;

    if (nextLocale !== normalizeLocale(get(locale))) {
        announceLanguageChange(nextLocale);
        try {
            await switchLanguageTogether(nextLocale, {
                loadWords: (language) => waitLocale(language),
                askIn: askInBeforeShowing,
                // Loaded already, so the store changes at once, in the same step as the answers land.
                show: (language) => {
                    void locale.set(language);
                    stopHolding();
                },
                requestActivity
            });
        } catch (error: unknown) {
            console.error(`[i18n] Could not load ${nextLocale}.`, error);
            return false;
        } finally {
            stopHolding();
            announceLanguageChange(null);
        }
    }

    try {
        localStorage.setItem('preferred-language', nextLocale);
    } catch {
        // The active language still works when embedded/private storage is blocked.
    }
    return true;
}

;
