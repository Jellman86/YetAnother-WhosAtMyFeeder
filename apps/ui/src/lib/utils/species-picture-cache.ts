/**
 * Reference pictures cached by language, keyed `language:species`. The picture is the same bird in
 * every language, so the one held in a language just left stands in until the new one arrives.
 */

function languageOf(key: string): string {
    return key.slice(0, key.indexOf(':'));
}

function speciesOf(key: string): string {
    return key.slice(key.indexOf(':') + 1);
}

/**
 * The picture for `species` in the language on screen, else the newest one held in another
 * language: a change of language reads only a few new pictures before its words are shown (#1132).
 */
export function pictureInLanguage<Picture>(
    cache: Readonly<Record<string, Picture>>,
    species: string,
    shown: string
): Picture | null {
    const own = cache[`${shown}:${species}`];
    if (own !== undefined) return own;
    const held = Object.keys(cache).filter((key) => speciesOf(key) === species);
    return held.length ? cache[held[held.length - 1]] : null;
}

/**
 * Trims the cache without dropping a picture the page can still show. Each language in `inUse` (the
 * one on screen and the one being read, which differ only during a change) keeps its newest `limit`
 * pictures. Other languages fill what room is left under `limit`, first with the pictures still
 * standing in for a species the languages in use have none of, newest first. The cache keeps the
 * order the pictures arrived in.
 */
export function prunePictureCache<Picture>(
    cache: Readonly<Record<string, Picture>>,
    inUse: readonly string[],
    limit: number
): Record<string, Picture> {
    const newestFirst = Object.keys(cache).reverse();
    const kept = new Set<string>();
    const keptPerLanguage = new Map<string, number>();
    const coveredSpecies = new Set<string>();
    for (const key of newestFirst) {
        const language = languageOf(key);
        if (!inUse.includes(language)) continue;
        const count = keptPerLanguage.get(language) ?? 0;
        if (count >= limit) continue;
        kept.add(key);
        keptPerLanguage.set(language, count + 1);
        coveredSpecies.add(speciesOf(key));
    }
    const others = newestFirst.filter((key) => !inUse.includes(languageOf(key)));
    const standingIn = others.filter((key) => !coveredSpecies.has(speciesOf(key)));
    const replaced = others.filter((key) => coveredSpecies.has(speciesOf(key)));
    for (const key of [...standingIn, ...replaced]) {
        if (kept.size >= limit) break;
        kept.add(key);
    }
    return Object.fromEntries(Object.entries(cache).filter(([key]) => kept.has(key)));
}
