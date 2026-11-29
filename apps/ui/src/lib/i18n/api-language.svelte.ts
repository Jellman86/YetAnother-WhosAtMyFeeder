import { untrack } from 'svelte';

import type { SupportedLocale } from './locale-partition';

/**
 * The language the server is asked to name birds in: the one whose words are on screen, set the
 * moment a language finishes loading, never one still loading or one that failed to. It lives in
 * memory, so names follow the choice even when the browser will not store it.
 */
let activated = $state<SupportedLocale | null>(null);

export const apiLanguage = {
    get current(): SupportedLocale | null {
        return activated;
    }
};

/**
 * The language for a request going out now. Reading it never ties the caller to the language, so an
 * effect that sends a request is not run again by a change; a view that should re-read says so.
 */
export function requestLanguage(): SupportedLocale | null {
    return untrack(() => activated);
}

export function activateApiLanguage(language: SupportedLocale): void {
    activated = language;
}

/**
 * Reads a view's server answers again when the language on screen changes, once per change. Call
 * it while a component initialises; the first language is the one the view was read in.
 */
export function rereadOnLanguageChange(reread: () => void): void {
    let readIn = untrack(() => activated);
    $effect(() => {
        const language = activated;
        if (language === readIn) return;
        readIn = language;
        untrack(reread);
    });
}
