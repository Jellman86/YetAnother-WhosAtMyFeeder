import type { SearchResult } from '../api/species';
import type { BlockedSpeciesEntry } from '../api/settings';

type SearchFn = (query: string) => Promise<SearchResult[]>;

function normalizeText(value: string | null | undefined): string | null {
    const text = String(value || '').trim();
    return text || null;
}

function normalizeCase(value: string): string {
    return value.toLocaleLowerCase();
}

function collapseTrailingParenthetical(value: string | null | undefined): string | null {
    const text = normalizeText(value);
    if (!text) return null;
    return text.replace(/\s*\([^()]*\)\s*$/, '').trim() || text;
}

/** One key per species: its taxon id, else its scientific name, else its common name. */
export function blockedSpeciesKey(entry: BlockedSpeciesEntry): string {
    if (entry.taxa_id != null) return `taxa:${entry.taxa_id}`;
    if (entry.scientific_name) return `scientific:${normalizeCase(entry.scientific_name)}`;
    if (entry.common_name) return `common:${normalizeCase(entry.common_name)}`;
    return 'empty';
}

function namesLabel(names: (string | null | undefined)[], label: string): boolean {
    const normalizedCandidates = new Set(
        names
            .flatMap((value) => [normalizeText(value), collapseTrailingParenthetical(value)])
            .filter((value): value is string => Boolean(value))
            .map((value) => normalizeCase(value))
    );
    const normalizedLabels = new Set(
        [normalizeText(label), collapseTrailingParenthetical(label)]
            .filter((value): value is string => Boolean(value))
            .map((value) => normalizeCase(value))
    );

    for (const candidate of normalizedCandidates) {
        if (normalizedLabels.has(candidate)) {
            return true;
        }
    }
    return false;
}

function matchesLegacyLabel(result: SearchResult, label: string): boolean {
    return namesLabel([result.id, result.display_name, result.scientific_name, result.common_name], label);
}

/** Whether an older free-text label names this species, as the label migration matches it. */
export function blockedSpeciesEntryNamesLabel(entry: BlockedSpeciesEntry, label: string): boolean {
    return namesLabel([entry.scientific_name, entry.common_name], label);
}

/**
 * The entry a search result saves. It keeps the name the species is known by in every language, not
 * the reader's translation, so a list added to in different languages names each species one way;
 * the page shows each in the language on screen (#1165).
 */
export function buildBlockedSpeciesEntry(result: SearchResult): BlockedSpeciesEntry | null {
    const entry: BlockedSpeciesEntry = {
        scientific_name: normalizeText(result.scientific_name),
        common_name: normalizeText(result.canonical_common_name) ?? normalizeText(result.common_name),
        taxa_id: result.taxa_id ?? null,
    };

    if (entry.taxa_id == null && !entry.scientific_name && !entry.common_name) {
        return null;
    }
    return entry;
}

export function mergeBlockedSpeciesEntries(entries: BlockedSpeciesEntry[]): BlockedSpeciesEntry[] {
    const merged = new Map<string, BlockedSpeciesEntry>();

    for (const rawEntry of entries) {
        const entry = {
            scientific_name: normalizeText(rawEntry.scientific_name),
            common_name: normalizeText(rawEntry.common_name),
            taxa_id: rawEntry.taxa_id ?? null,
        };
        if (entry.taxa_id == null && !entry.scientific_name && !entry.common_name) {
            continue;
        }
        const key = blockedSpeciesKey(entry);
        if (!merged.has(key)) {
            merged.set(key, entry);
        }
    }

    return Array.from(merged.values());
}

/** The entry's chip text: the name for the language on screen when one was read, else the saved one. */
export function formatBlockedSpeciesLabel(entry: BlockedSpeciesEntry, shownName: string | null = null): string {
    const commonName = normalizeText(shownName) ?? normalizeText(entry.common_name);
    const scientificName = normalizeText(entry.scientific_name);
    if (commonName && scientificName && commonName !== scientificName) {
        return `${commonName} (${scientificName})`;
    }
    return commonName || scientificName || `Taxon ${entry.taxa_id}`;
}

export async function migrateLegacyBlockedLabels(
    legacyLabels: string[],
    searchFn: SearchFn
): Promise<{
    blockedSpecies: BlockedSpeciesEntry[];
    legacyBlockedLabels: string[];
    /** Each older label offered as a species, as saved, and the species it is offered as. */
    shownAs: { label: string; entry: BlockedSpeciesEntry }[];
}> {
    const blockedSpecies: BlockedSpeciesEntry[] = [];
    const unresolved: string[] = [];
    const shownAs: { label: string; entry: BlockedSpeciesEntry }[] = [];

    for (const rawLabel of legacyLabels) {
        const label = normalizeText(rawLabel);
        if (!label) {
            continue;
        }

        try {
            const results = await searchFn(label);
            const exactMatches = mergeBlockedSpeciesEntries(
                results
                    .filter((result) => matchesLegacyLabel(result, label))
                    .map((result) => buildBlockedSpeciesEntry(result))
                    .filter((entry): entry is BlockedSpeciesEntry => entry !== null)
            );

            if (exactMatches.length === 1) {
                blockedSpecies.push(exactMatches[0]);
                shownAs.push({ label: rawLabel, entry: exactMatches[0] });
                continue;
            }
        } catch {
            // Keep unresolved legacy labels as-is if migration lookup fails.
        }

        unresolved.push(label);
    }

    return {
        blockedSpecies: mergeBlockedSpeciesEntries(blockedSpecies),
        legacyBlockedLabels: unresolved,
        shownAs,
    };
}
