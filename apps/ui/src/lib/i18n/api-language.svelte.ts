import { untrack } from 'svelte';

import type { SupportedLocale } from './locale-partition';

/**
 * The language whose words are on screen, set the moment the locale store changes, never one still
 * loading or one that failed to. It lives in memory, so names follow the choice even when the
 * browser will not store it.
 */
let activated = $state<SupportedLocale | null>(null);

/**
 * A language whose words have loaded but are not on screen yet: the views' names are read in it
 * first, so the words and the names change together.
 */
let asking = $state<SupportedLocale | null>(null);

/**
 * The language the server is asked to name birds in now. Derived, so a view that follows it is not
 * run again when the new words reach the screen and the language asked in stays the same.
 */
const askedIn = $derived(asking ?? activated);

/** The language a person chose, from the choice until it is on screen or could not be loaded. */
let changingTo = $state<SupportedLocale | null>(null);

/** Answers to reads asked in `asking`, waiting for its words to reach the screen. */
let held: { shown: Promise<void>; show: () => void } | null = null;

export const apiLanguage = {
    /** The language the server is asked to name birds in now. */
    get current(): SupportedLocale | null {
        return askedIn;
    },
    /**
     * The language whose words are on screen. During a change it trails `current`: what is shown
     * from a cache keyed by language reads this one, so the page stays whole until its words change.
     */
    get shown(): SupportedLocale | null {
        return activated;
    },
    /** The language being changed to, while its words and names load; null otherwise. */
    get changingTo(): SupportedLocale | null {
        return changingTo;
    }
};

/**
 * The language for a request going out now. Reading it never ties the caller to the language, so an
 * effect that sends a request is not run again by a change; a view that should re-read says so.
 */
export function requestLanguage(): SupportedLocale | null {
    return untrack(() => askedIn);
}

export function activateApiLanguage(language: SupportedLocale): void {
    activated = language;
}

export function announceLanguageChange(language: SupportedLocale | null): void {
    changingTo = language;
}

/**
 * Reads go out in `language` from now on, and their answers wait until `stopHolding`, so a view
 * never shows the new language's names under the old language's words.
 */
export function askInBeforeShowing(language: SupportedLocale): void {
    held?.show();
    let show: () => void = () => {};
    const shown = new Promise<void>((resolve) => { show = resolve; });
    held = { shown, show };
    asking = language;
}

/** The new words are on screen, or the wait is over: held answers land and reads follow the screen. */
export function stopHolding(): void {
    held?.show();
    held = null;
    asking = null;
}

/**
 * What a request going out now waits on before its answer is used: the moment its language reaches
 * the screen, or nothing when it is asked in the language already there.
 */
export function answerWait(): Promise<void> | null {
    return held?.shown ?? null;
}

/**
 * Reads a view's server answers again when the language reads are asked in changes, once per
 * change. Call it while a component initialises; the first language is the one the view was read in.
 */
export function rereadOnLanguageChange(reread: () => void): void {
    let readIn = untrack(() => askedIn);
    $effect(() => {
        const language = askedIn;
        if (language === readIn) return;
        readIn = language;
        untrack(reread);
    });
}
