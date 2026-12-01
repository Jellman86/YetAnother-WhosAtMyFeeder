import { describe, expect, it } from 'vitest';
import type { SearchResult } from '../api';
import { feederSpeciesEmptyNote, speciesPickerHeading, speciesPickerNames, withoutCurrentSpecies } from './species-picker';

const result = (overrides: Partial<SearchResult>): SearchResult => ({
    id: 'Prunella modularis',
    display_name: 'Prunella modularis',
    scientific_name: 'Prunella modularis',
    common_name: 'Dunnock',
    ...overrides
});

describe('species picker rows', () => {
    it('leads with the common name and keeps the scientific name beneath', () => {
        expect(speciesPickerNames(result({}))).toEqual({ primary: 'Dunnock', secondary: 'Prunella modularis' });
    });

    it('falls back to the label when taxonomy has not resolved', () => {
        expect(
            speciesPickerNames(result({ common_name: null, scientific_name: null, display_name: 'Odd label' }))
        ).toEqual({ primary: 'Odd label', secondary: null });
    });
});

describe('choosing a different species', () => {
    const dunnock = result({});
    const goldcrest = result({
        id: 'Regulus regulus',
        display_name: 'Regulus regulus',
        scientific_name: 'Regulus regulus',
        common_name: 'Goldcrest'
    });

    it('drops the species the record already carries, whichever name it is stored under', () => {
        expect(withoutCurrentSpecies([dunnock, goldcrest], { display_name: 'Dunnock' })).toEqual([goldcrest]);
        expect(withoutCurrentSpecies([dunnock, goldcrest], { scientific_name: 'regulus regulus' })).toEqual([dunnock]);
    });

    it('keeps every row when the record has no name to compare', () => {
        expect(withoutCurrentSpecies([dunnock, goldcrest], null)).toEqual([dunnock, goldcrest]);
    });
});

describe('the opening list of a species picker (#1175)', () => {
    const translate = (key: string, options: { default: string }): string => `${key}|${options.default}`;

    it('is headed as this feeder\'s species until something is typed, then as all species', () => {
        expect(speciesPickerHeading(false, translate)).toBe('dashboard.review_session.seen_here|Seen at this feeder');
        expect(speciesPickerHeading(true, translate)).toBe('dashboard.review_session.all_species|All species');
    });

    it('says the feeder has recorded nothing yet when it has no history', () => {
        expect(feederSpeciesEmptyNote({ loading: false, failed: false, recordedCount: 0 }, translate)).toBe(
            'dashboard.review_session.no_suggestions|No species recorded yet. Search the full list above.'
        );
    });

    it('says no other species when the only one recorded is the one the capture already carries', () => {
        expect(feederSpeciesEmptyNote({ loading: false, failed: false, recordedCount: 1 }, translate)).toBe(
            'dashboard.review_session.no_other_suggestions|No other species recorded yet. Search the full list above.'
        );
    });

    it('says loading while the list is on its way, and points to the search when it cannot load', () => {
        expect(feederSpeciesEmptyNote({ loading: true, failed: false, recordedCount: 0 }, translate)).toBe('common.loading|Loading…');
        expect(feederSpeciesEmptyNote({ loading: false, failed: true, recordedCount: 0 }, translate)).toBe(
            "dashboard.review_session.suggestions_unavailable|Couldn't load this feeder's species. Search the full list above."
        );
    });
});
