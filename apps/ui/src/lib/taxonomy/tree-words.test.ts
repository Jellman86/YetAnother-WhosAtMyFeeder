import { describe, expect, it } from 'vitest';
import type { DrawnTaxon } from './visitor-tree';
import { liveVisitors } from '../test-support/live-visitors';
import { nodeWords } from './tree-words';

const taxa = liveVisitors().taxa;
const t = (key: string, { values }: { values?: Record<string, string | number> }): string => [key.split('.').pop(), ...Object.values(values ?? {})].join(' ');
function words(scientificName: string, item: Partial<DrawnTaxon>, fresh = false): string[] {
    const taxon = taxa.find((entry) => entry.scientific_name === scientificName);
    if (!taxon) throw new Error(scientificName);
    return nodeWords({ kind: 'taxon', taxon, animal: false, stopped: false, record: 'seen', species: 0, folded: [], ...item }, fresh, t);
}

describe('the words beside a node', () => {
    it('counts the visits of an animal, and marks one that is new first', () => {
        expect(words('Pica pica', { animal: true })).toEqual(['visits_count 212']);
        expect(words('Ardea cinerea', { animal: true }, true)).toEqual(['new', 'visits_count 1']);
    });

    it('counts the species drawn beneath a group, seen or only heard', () => {
        expect(words('Columbidae', { species: 2 })).toEqual(['species_count 2']);
        expect(words('Anatidae', { species: 3, record: 'heard' })).toEqual(['species_count 3']);
    });

    it('says what was only heard, what was never recorded, and where an identification stopped', () => {
        expect(words('Apus apus', { animal: true, record: 'heard' })).toEqual(['heard_only']);
        expect(words('Corvidae', { record: 'none' })).toEqual(['not_recorded']);
        expect(words('Cervidae', { animal: true, stopped: true })).toEqual(['visits_count 5', 'species_unknown']);
    });
});
