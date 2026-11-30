import { describe, expect, it } from 'vitest';

import type { SpeciesEvidence } from './evidence';
import { standingSpecies } from './standing';

interface Row {
    species: string;
    evidence: SpeciesEvidence;
}

const evidenceOf = (row: Row): SpeciesEvidence => row.evidence;

/**
 * Species means the named species on every page: an Unknown bird is not one (#1146). With Include
 * Unknown bird ticked its row still shows in the table, but the Species figure and the
 * "N / M species" corroboration beside it count named rows only, as the Dashboard does.
 */
describe('the Leaderboard counts species without the Unknown bird row', () => {
    const named: Row[] = [
        { species: 'Robin', evidence: 'confirmed' },
        { species: 'Dunnock', evidence: 'camera_only' },
        { species: 'Wren', evidence: 'heard_only' }
    ];

    it('counts every named row and the corroborated ones among them', () => {
        expect(standingSpecies(named, evidenceOf)).toEqual({ count: 3, corroborated: 2, evidenceKnown: true });
    });

    it('gives the same figures with the Unknown bird row shown', () => {
        const withUnknown = [...named, { species: 'Unknown Bird', evidence: 'confirmed' as const }];
        expect(standingSpecies(withUnknown, evidenceOf)).toEqual(standingSpecies(named, evidenceOf));
    });

    it('does not let the Unknown bird row make the corroboration unknown', () => {
        const withUnknown = [...named, { species: 'Unknown Bird', evidence: 'unknown' as const }];
        expect(standingSpecies(withUnknown, evidenceOf).evidenceKnown).toBe(true);
    });

    it('counts no species, and claims no evidence, when the Unknown bird row is all there is', () => {
        expect(standingSpecies([{ species: 'Unknown Bird', evidence: 'camera_only' }], evidenceOf)).toEqual({
            count: 0,
            corroborated: 0,
            evidenceKnown: false
        });
    });

    it('says the evidence is unknown when a named row has none', () => {
        const unread = [...named, { species: 'Blackbird', evidence: 'unknown' as const }];
        expect(standingSpecies(unread, evidenceOf)).toEqual({ count: 4, corroborated: 2, evidenceKnown: false });
    });
});
