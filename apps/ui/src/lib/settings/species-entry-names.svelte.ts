import { untrack } from 'svelte';

import { fetchSpeciesEntryNames, type BlockedSpeciesEntry } from '../api/settings';
import { rereadWhenNamesChange } from '../i18n/api-language.svelte';
import { blockedSpeciesKey } from './blocked-species';

type ReadNames = (entries: BlockedSpeciesEntry[]) => Promise<(string | null)[]>;

/**
 * The names saved species entries are shown under, in the language on screen (#1165).
 *
 * An entry keeps the common name it was saved with: blocking matches on it and Settings saves the
 * whole list back, so it is never rewritten. The server names each entry by its taxon id or a
 * scientific name that resolves, and an entry it cannot name has no shown name, so the page shows
 * what was saved. The page reads names again when the language changes; until they answer the
 * previous ones stay, so the list never falls back to the saved names in between.
 */
export class SpeciesEntryNames {
    #names = $state.raw<ReadonlyMap<string, string | null>>(new Map());
    // Keys asked for in the current language, answered or on their way.
    #asked = new Set<string>();
    // Changes with the language, so an answer asked in the previous one is dropped.
    #language = 0;
    readonly #read: ReadNames;

    constructor(read: ReadNames = fetchSpeciesEntryNames) {
        this.#read = read;
    }

    /** The name read for this entry in the language on screen, or null to show what was saved. */
    shownName(entry: BlockedSpeciesEntry): string | null {
        return this.#names.get(blockedSpeciesKey(entry)) ?? null;
    }

    /** Reads the entries not read yet in this language. */
    async readMissing(entries: BlockedSpeciesEntry[]): Promise<void> {
        await this.#readEach(entries.filter((entry) => !this.#asked.has(blockedSpeciesKey(entry))));
    }

    /** The language changed: reads every entry again. */
    async readAgain(entries: BlockedSpeciesEntry[]): Promise<void> {
        this.#language += 1;
        this.#asked = new Set();
        await this.#readEach(entries);
    }

    async #readEach(entries: BlockedSpeciesEntry[]): Promise<void> {
        const byKey = new Map(entries.map((entry) => [blockedSpeciesKey(entry), entry]));
        if (byKey.size === 0) return;
        const keys = [...byKey.keys()];
        const language = this.#language;
        const asked = this.#asked;
        for (const key of keys) asked.add(key);
        let answer: (string | null)[];
        try {
            answer = await this.#read([...byKey.values()]);
        } catch (error) {
            console.warn('Could not read species names in this language; showing the saved names', error);
            for (const key of keys) asked.delete(key);
            // Names kept from the previous language would claim a language the page is no longer in.
            if (language === this.#language && keys.some((key) => this.#names.has(key))) {
                const names = new Map(this.#names);
                for (const key of keys) names.delete(key);
                this.#names = names;
            }
            return;
        }
        if (language !== this.#language) return;
        // The answer comes from the network: a body without its list names nothing.
        const answered: unknown[] = Array.isArray(answer) ? answer : [];
        const names = new Map(this.#names);
        keys.forEach((key, index) => {
            const name = answered[index];
            names.set(key, typeof name === 'string' && name.trim() ? name : null);
        });
        this.#names = names;
    }
}

/**
 * Names the entries in the language on screen, reading the new ones as the list changes and all of
 * them again when the language does or an owner renames a species. Call it while a component initialises.
 */
export function followSpeciesEntryNames(entries: () => BlockedSpeciesEntry[]): SpeciesEntryNames {
    const names = new SpeciesEntryNames();
    // The names live on the server, so a changed list is a read to send, not state to derive.
    $effect(() => {
        const current = [...entries()];
        untrack(() => { void names.readMissing(current); });
    });
    rereadWhenNamesChange(() => { void names.readAgain(entries()); });
    return names;
}
