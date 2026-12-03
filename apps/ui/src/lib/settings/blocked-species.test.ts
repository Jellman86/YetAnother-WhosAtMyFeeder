import { describe, expect, it, vi } from 'vitest';

import type { SearchResult } from '../api/species';
import {
    buildBlockedSpeciesEntry,
    formatBlockedSpeciesLabel,
    migrateLegacyBlockedLabels
} from './blocked-species';

describe('blocked species helpers', () => {
    it('builds a structured blocked species entry from a search result', () => {
        expect(
            buildBlockedSpeciesEntry({
                id: 'Columba livia',
                display_name: 'Columba livia',
                scientific_name: 'Columba livia',
                common_name: 'Rock Pigeon',
                taxa_id: 3017,
            })
        ).toEqual({
            scientific_name: 'Columba livia',
            common_name: 'Rock Pigeon',
            taxa_id: 3017,
        });
    });

    it('formats taxonomy filter entries with common and scientific names', () => {
        expect(
            formatBlockedSpeciesLabel({
                common_name: 'House Sparrow',
                scientific_name: 'Passer domesticus',
                taxa_id: 123,
            })
        ).toBe('House Sparrow (Passer domesticus)');
    });

    it('saves the name the species is known by in every language, not the one the search showed', () => {
        // Added with the interface in Italian: the search names it in Italian (#1165).
        expect(
            buildBlockedSpeciesEntry({
                id: 'Passer italiae',
                display_name: 'Passer italiae',
                scientific_name: 'Passer italiae',
                common_name: "Passera d'Italia",
                canonical_common_name: 'Italian Sparrow',
                taxa_id: 201233,
            })
        ).toEqual({ scientific_name: 'Passer italiae', common_name: 'Italian Sparrow', taxa_id: 201233 });
    });

    it('shows an entry under the name read for the language on screen, with its scientific name', () => {
        const entry = { common_name: 'Итальянский воробей', scientific_name: 'Passer italiae', taxa_id: 201233 };

        expect(formatBlockedSpeciesLabel(entry, "Passera d'Italia")).toBe("Passera d'Italia (Passer italiae)");
        expect(formatBlockedSpeciesLabel(entry, null)).toBe('Итальянский воробей (Passer italiae)');
    });

    it('shows an entry with no identity under the name it was saved with', () => {
        expect(formatBlockedSpeciesLabel({ common_name: 'Tristrams starling', scientific_name: null, taxa_id: null }, null)).toBe(
            'Tristrams starling'
        );
        expect(formatBlockedSpeciesLabel({ common_name: null, scientific_name: 'Passer italiae', taxa_id: null }, null)).toBe(
            'Passer italiae'
        );
        expect(formatBlockedSpeciesLabel({ common_name: null, scientific_name: null, taxa_id: 804 }, null)).toBe('Taxon 804');
    });

    it('conservatively migrates only unambiguous legacy labels', async () => {
        const searchFn = vi.fn(async (query: string): Promise<SearchResult[]> => {
            if (query === 'Rock Pigeon') {
                return [
                    {
                        id: 'Columba livia',
                        display_name: 'Columba livia',
                        scientific_name: 'Columba livia',
                        common_name: 'Rock Pigeon',
                        taxa_id: 3017,
                    }
                ];
            }
            return [
                {
                    id: 'Unknown alias',
                    display_name: 'Unknown alias',
                    scientific_name: null,
                    common_name: null,
                    taxa_id: null,
                }
            ];
        });

        const migrated = await migrateLegacyBlockedLabels(['Rock Pigeon', 'background'], searchFn);

        expect(migrated.blockedSpecies).toEqual([
            {
                scientific_name: 'Columba livia',
                common_name: 'Rock Pigeon',
                taxa_id: 3017,
            }
        ]);
        expect(migrated.legacyBlockedLabels).toEqual(['background']);
        expect(migrated.shownAs).toEqual([
            { label: 'Rock Pigeon', entry: { scientific_name: 'Columba livia', common_name: 'Rock Pigeon', taxa_id: 3017 } }
        ]);
    });
});
