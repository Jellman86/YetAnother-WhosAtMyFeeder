import { describe, expect, it } from 'vitest';
import { rowFigureFor, speciesStatLead } from './row-figure';

const rows = [
    { species: 'Eurasian Blue Tit', count: 123, audio_only: false },
    { species: 'Tawny Owl', count: 0, audio_only: true }
];

describe('the figure a Leaderboard row showed', () => {
    it('is the row\'s own count, unit and window', () => {
        expect(rowFigureFor(rows, 'Eurasian Blue Tit', { countsAreVisits: true, span: 'month' })).toEqual({ unit: 'visits', count: 123, span: 'month' });
        expect(rowFigureFor(rows, 'Eurasian Blue Tit', { countsAreVisits: false, span: 'all' })).toEqual({ unit: 'detections', count: 123, span: 'all' });
    });

    it('is nothing for a species with no row, or a row that was only heard', () => {
        expect(rowFigureFor(rows, 'Mallard', { countsAreVisits: true, span: 'week' })).toBeNull();
        expect(rowFigureFor(rows, 'Tawny Owl', { countsAreVisits: true, span: 'week' })).toBeNull();
        expect(rowFigureFor(rows, null, { countsAreVisits: true, span: 'week' })).toBeNull();
        expect(rowFigureFor(rows, 'Eurasian Blue Tit', { countsAreVisits: true, span: undefined })).toBeNull();
    });

    it('follows the row to its new name when the species is renamed', () => {
        const renamed = [{ species: 'Our blue tit', scientific_name: 'Cyanistes caeruleus', count: 123, audio_only: false }];
        const view = { countsAreVisits: true, span: 'month' } as const;
        expect(rowFigureFor(renamed, 'Eurasian Blue Tit', view, 'Cyanistes caeruleus')).toEqual({ unit: 'visits', count: 123, span: 'month' });
        expect(rowFigureFor(renamed, 'Eurasian Blue Tit', view)).toBeNull();
        expect(rowFigureFor(renamed, 'Great Tit', view, 'Parus major')).toBeNull();
    });

    it('matches by scientific name first when two species share one custom name (#1326)', () => {
        const shared = [
            { species: 'Garden Bird', scientific_name: 'Erithacus rubecula', count: 42, audio_only: false },
            { species: 'Garden Bird', scientific_name: 'Prunella modularis', count: 7, audio_only: false }
        ];
        const view = { countsAreVisits: true, span: 'month' } as const;
        expect(rowFigureFor(shared, 'Garden Bird', view, 'Prunella modularis')).toEqual({
            unit: 'visits',
            count: 7,
            span: 'month'
        });
    });

    it('carries customRange only when opened from a custom span with valid bounds', () => {
        const customRange = { start: '2026-10-10', end: '2026-10-12' };
        expect(
            rowFigureFor(rows, 'Eurasian Blue Tit', { countsAreVisits: true, span: 'custom', customRange })
        ).toEqual({
            unit: 'visits',
            count: 123,
            span: 'custom',
            customRange
        });
        expect(
            rowFigureFor(rows, 'Eurasian Blue Tit', { countsAreVisits: true, span: 'week', customRange })
        ).toEqual({
            unit: 'visits',
            count: 123,
            span: 'week'
        });
    });
});

describe('what the species dialog leads with', () => {
    it('leads with the visits the row showed, then the all-time detections', () => {
        expect(speciesStatLead({ unit: 'visits', count: 123, span: 'month' })).toBe('row_visits');
    });

    it('leads with detections when the row showed detections, or the dialog was opened elsewhere', () => {
        expect(speciesStatLead({ unit: 'detections', count: 161, span: 'all' })).toBe('detections');
        expect(speciesStatLead(null)).toBe('detections');
        expect(speciesStatLead(undefined)).toBe('detections');
    });
});
