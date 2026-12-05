import { describe, expect, it } from 'vitest';
import { ebirdReportTaxonName, shouldShowEbirdReportTaxa } from './ebird-sighting-taxon';

// When a subspecies group card (e.g. Fox Sparrow (Red), foxsp1) searches its parent species
// (foxspa), eBird returns species-level and other group reports alongside the group's own (#1173).
// Showing each report's taxon only when reports can differ from the card keeps plain species rows
// quiet while preventing a species-level report from posing as the subspecies group.
describe('shouldShowEbirdReportTaxa', () => {
    const redFoxSparrow = {
        species_code: 'foxsp1',
        common_name: 'Fox Sparrow (Red)',
        scientific_name: 'Passerella iliaca iliaca/zaboria'
    };
    const plainFoxSparrow = {
        species_code: 'foxspa',
        common_name: 'Fox Sparrow',
        scientific_name: 'Passerella iliaca'
    };
    const blueTit = {
        species_code: 'blutit',
        common_name: 'Eurasian Blue Tit',
        scientific_name: 'Cyanistes caeruleus'
    };

    it('returns true when a subspecies group card includes a species-level report', () => {
        expect(
            shouldShowEbirdReportTaxa([redFoxSparrow, plainFoxSparrow], {
                requestedCode: 'foxsp1',
                searchedCode: 'foxspa',
                cardScientificName: 'Passerella iliaca iliaca/zaboria'
            })
        ).toBe(true);
    });

    it('returns true when a subspecies group card receives only a species-level report', () => {
        expect(
            shouldShowEbirdReportTaxa([plainFoxSparrow], {
                requestedCode: 'foxsp1',
                searchedCode: 'foxspa',
                cardScientificName: 'Passerella iliaca iliaca/zaboria'
            })
        ).toBe(true);
    });

    it('returns true even without a requested code when results span multiple eBird taxa', () => {
        expect(
            shouldShowEbirdReportTaxa([redFoxSparrow, plainFoxSparrow], {
                requestedCode: null,
                searchedCode: 'foxspa',
                cardScientificName: 'Passerella iliaca'
            })
        ).toBe(true);
    });

    it('returns true without a requested code when the returned scientific name differs from the card', () => {
        expect(
            shouldShowEbirdReportTaxa([plainFoxSparrow], {
                requestedCode: null,
                searchedCode: 'foxspa',
                cardScientificName: 'Passerella iliaca iliaca/zaboria'
            })
        ).toBe(true);
    });

    it('returns true when the backend fell back to general nearby sightings', () => {
        expect(
            shouldShowEbirdReportTaxa([blueTit], {
                requestedCode: null,
                searchedCode: null,
                cardScientificName: 'Passerella iliaca',
                generalFallback: true
            })
        ).toBe(true);
    });

    it('returns true when a broadened search returns a named report without a species code', () => {
        expect(
            shouldShowEbirdReportTaxa([{ common_name: 'Fox Sparrow' }], {
                requestedCode: 'foxsp1',
                searchedCode: 'foxspa',
                cardScientificName: null
            })
        ).toBe(true);
    });

    it('returns false when every report matches the requested subspecies group code', () => {
        expect(
            shouldShowEbirdReportTaxa([redFoxSparrow], {
                requestedCode: 'foxsp1',
                searchedCode: 'foxspa',
                cardScientificName: 'Passerella iliaca iliaca/zaboria'
            })
        ).toBe(false);
    });

    it('returns false for a normal species card, even when eBird names arrive in another language', () => {
        expect(
            shouldShowEbirdReportTaxa([blueTit], {
                requestedCode: 'blutit',
                searchedCode: 'blutit',
                cardScientificName: 'Cyanistes caeruleus'
            })
        ).toBe(false);
        expect(
            shouldShowEbirdReportTaxa([blueTit], {
                requestedCode: null,
                searchedCode: 'blutit',
                cardScientificName: 'Cyanistes caeruleus'
            })
        ).toBe(false);
    });

    it('returns false when results are empty or carry no taxon fields', () => {
        expect(shouldShowEbirdReportTaxa([], { requestedCode: 'foxsp1', searchedCode: 'foxspa' })).toBe(false);
        expect(shouldShowEbirdReportTaxa([{}], { requestedCode: 'foxsp1', searchedCode: 'foxspa' })).toBe(false);
    });
});

describe('ebirdReportTaxonName', () => {
    const observation = {
        common_name: 'Fox Sparrow (Red)',
        scientific_name: 'Passerella iliaca iliaca/zaboria'
    };

    it('uses the common name by default and falls back to the scientific name', () => {
        expect(ebirdReportTaxonName(observation, true, false)).toBe('Fox Sparrow (Red)');
        expect(ebirdReportTaxonName({ scientific_name: 'Passerella iliaca' }, true, false)).toBe('Passerella iliaca');
    });

    it('uses the scientific name when common names are hidden or scientific names come first', () => {
        expect(ebirdReportTaxonName(observation, false, false)).toBe('Passerella iliaca iliaca/zaboria');
        expect(ebirdReportTaxonName(observation, true, true)).toBe('Passerella iliaca iliaca/zaboria');
        expect(ebirdReportTaxonName({ common_name: 'Fox Sparrow' }, true, true)).toBe('Fox Sparrow');
    });

    it('returns null when neither name is present', () => {
        expect(ebirdReportTaxonName({}, true, false)).toBeNull();
        expect(ebirdReportTaxonName({ common_name: '   ', scientific_name: '' }, true, false)).toBeNull();
    });
});
