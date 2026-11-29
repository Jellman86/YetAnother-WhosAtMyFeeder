import type { SupportedLocale } from './locale-partition';

/** What changing the language does to the page, step by step. */
export interface LanguageSwitchSteps {
    /** Loads the language's words without showing them. */
    loadWords(language: SupportedLocale): Promise<void>;
    /** Reads go out in the language from now on; their answers wait for `show`. */
    askIn(language: SupportedLocale): void;
    /** Puts the language's words on screen, with the answers that waited for them. */
    show(language: SupportedLocale): void;
    requestActivity(): { onTheirWay: number; started: number };
}

/**
 * The longest a chosen language waits for its names. Past it the words change anyway and the names
 * follow when their reads answer, so a slow or failing server never holds the page in the old one.
 */
const NAMES_WAIT_MS = 2000;

/**
 * How long no request may go out or be on its way before the views count as read. It also gives
 * each view's re-read time to start, since views read again in their own effects.
 */
const QUIET_MS = 100;

/**
 * Changes the language so its words and the server's names in it reach the screen together: the
 * words load first, the views read their names in the new language, and both are shown at once
 * when the reads have answered, or after `boundMs` if they have not. Words that fail to load leave
 * the page as it was and throw.
 */
export async function switchLanguageTogether(
    language: SupportedLocale,
    steps: LanguageSwitchSteps,
    { boundMs = NAMES_WAIT_MS, quietMs = QUIET_MS }: { boundMs?: number; quietMs?: number } = {}
): Promise<void> {
    await steps.loadWords(language);
    steps.askIn(language);

    let waiting = true;
    const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
    const readsAnswered = async (): Promise<void> => {
        let started = steps.requestActivity().started;
        while (waiting) {
            await wait(quietMs);
            const now = steps.requestActivity();
            if (now.onTheirWay === 0 && now.started === started) return;
            started = now.started;
        }
    };
    await Promise.race([readsAnswered(), wait(boundMs)]);
    waiting = false;
    steps.show(language);
}
