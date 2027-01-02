import { describe, expect, it } from 'vitest';
import type { Taxon } from '../api/taxonomy';
import { buildLineageLadder } from './lineage-model';

const taxon = (
    taxon_id: number,
    rank: string,
    scientific_name: string,
    parent_id: number | null,
    principal = true,
    name: string | null = null
): Taxon => ({
    taxon_id,
    rank,
    scientific_name,
    name,
    source: 'catalogue-of-life',
    principal,
    parent_id,
    species_count: 1,
    seen_species: 0,
    seen_count: 0
});

const birdLineage: Taxon[] = [
    taxon(1, 'kingdom', 'Animalia', null, true, 'Animals'),
    taxon(2, 'phylum', 'Chordata', 1, true, 'Chordates'),
    taxon(3, 'megaclass', 'Tetrapoda', 2, false, 'Tetrapods'),
    taxon(10, 'class', 'Aves', 3, true, 'Birds'),
    taxon(20, 'order', 'Passeriformes', 10, true, 'Perching Birds'),
    taxon(30, 'family', 'Prunellidae', 20, true, 'Accentors'),
    taxon(40, 'genus', 'Prunella', 30, true, null),
    taxon(50, 'species', 'Prunella modularis', 40, true, 'Dunnock')
];

const mammalLineage: Taxon[] = [
    taxon(1, 'kingdom', 'Animalia', null, true, 'Animals'),
    taxon(2, 'phylum', 'Chordata', 1, true, 'Chordates'),
    taxon(3, 'megaclass', 'Tetrapoda', 2, false, 'Tetrapods'),
    taxon(70, 'class', 'Mammalia', 3, true, 'Mammals'),
    taxon(701, 'subclass', 'Theria', 70, false, 'Live-bearing Mammals'),
    taxon(702, 'infraclass', 'Eutheria', 701, false, 'Placental Mammals'),
    taxon(71, 'order', 'Carnivora', 702, true, 'Carnivores'),
    taxon(711, 'suborder', 'Caniformia', 71, false, 'Dog-like Carnivores'),
    taxon(72, 'family', 'Canidae', 711, true, 'Dogs, Foxes, Wolves'),
    taxon(73, 'genus', 'Vulpes', 72, true, null),
    taxon(74, 'species', 'Vulpes vulpes', 73, true, 'Red Fox')
];

describe('buildLineageLadder', () => {
    it('returns principal ranks from class to species for a complete bird lineage', () => {
        const result = buildLineageLadder(birdLineage);
        expect(result.steps.map((s) => (s.kind === 'taxon' ? s.taxon.rank : `missing:${s.rank}`))).toEqual([
            'class',
            'order',
            'family',
            'genus',
            'species'
        ]);
        expect(result.coarserRank).toBeNull();
        expect(result.missingHigherRanks).toBe(false);
    });

    it('keeps a family, genus, class, or kingdom identification at its own rank without fabricating finer ranks', () => {
        const family = buildLineageLadder(birdLineage.slice(0, 6));
        expect(family.steps.map((s) => (s.kind === 'taxon' ? s.taxon.rank : `missing:${s.rank}`))).toEqual([
            'class',
            'order',
            'family'
        ]);
        expect(family.coarserRank).toBe('family');

        const mammalClass = buildLineageLadder(mammalLineage.slice(0, 4));
        expect(mammalClass.steps.map((s) => (s.kind === 'taxon' ? s.taxon.rank : `missing:${s.rank}`))).toEqual(['class']);
        expect(mammalClass.coarserRank).toBe('class');

        const kingdom = buildLineageLadder([birdLineage[0]]);
        expect(kingdom.steps.map((s) => (s.kind === 'taxon' ? s.taxon.rank : `missing:${s.rank}`))).toEqual(['kingdom']);
        expect(kingdom.coarserRank).toBe('kingdom');
    });

    it('emits explicit missing-rank placeholders when a principal rank is absent between recorded ranks', () => {
        // Real COL26.7 structure for Panchlora nivea: Insecta -> Blaberoidea -> Blaberidae -> Panchlora -> species (no order).
        const roach: Taxon[] = [
            taxon(1, 'kingdom', 'Animalia', null, true),
            taxon(2, 'phylum', 'Arthropoda', 1, true),
            taxon(3, 'class', 'Insecta', 2, true),
            taxon(4, 'superfamily', 'Blaberoidea', 3, false),
            taxon(5, 'family', 'Blaberidae', 4, true),
            taxon(6, 'genus', 'Panchlora', 5, true),
            taxon(7, 'species', 'Panchlora nivea', 6, true)
        ];
        const ladder = buildLineageLadder(roach);
        expect(ladder.steps.map((s) => (s.kind === 'taxon' ? s.taxon.rank : `missing:${s.rank}`))).toEqual([
            'class',
            'missing:order',
            'family',
            'genus',
            'species'
        ]);
        expect(ladder.missingHigherRanks).toBe(false);
    });

    it('flags missing higher ranks when the top recorded taxon is below kingdom with no parent', () => {
        const orphan = [taxon(99, 'species', 'Mystery bird', null, true, 'Mystery Bird')];
        const ladder = buildLineageLadder(orphan);
        expect(ladder.steps.map((s) => (s.kind === 'taxon' ? s.taxon.rank : `missing:${s.rank}`))).toEqual(['species']);
        expect(ladder.missingHigherRanks).toBe(true);
    });

    it('reads from the class down whatever order the lineage arrives in', () => {
        const shuffled = [birdLineage[7], birdLineage[2], birdLineage[4], birdLineage[0], birdLineage[6], birdLineage[3], birdLineage[5], birdLineage[1]];
        const names = buildLineageLadder(shuffled).steps.map((step) => (step.kind === 'taxon' ? step.taxon.scientific_name : step.rank));
        expect(names).toEqual(['Aves', 'Passeriformes', 'Prunellidae', 'Prunella', 'Prunella modularis']);
    });
});
