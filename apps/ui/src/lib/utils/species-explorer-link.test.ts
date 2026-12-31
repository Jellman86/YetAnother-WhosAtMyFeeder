import { describe, expect, it } from 'vitest';
import { parseExplorerQuery } from './explorer-query';
import {
    buildSpeciesExplorerLink,
    resolveSpeciesExplorerFilter,
    type SpeciesExplorerWindow
} from './species-explorer-link';

describe('resolveSpeciesExplorerFilter', () => {
    it('maps Unknown Bird to the canonical Explorer alias regardless of missing scientific name', () => {
        expect(resolveSpeciesExplorerFilter({ isUnknownBird: true })).toBe('Unknown Bird');
        expect(
            resolveSpeciesExplorerFilter({
                isUnknownBird: true,
                statsScientificName: null,
                openedScientificName: null,
                statsSpeciesName: 'Background'
            })
        ).toBe('Unknown Bird');
    });

    it('prefers the local scientific name, then opened scientific name, then stored species label', () => {
        expect(
            resolveSpeciesExplorerFilter({
                isUnknownBird: false,
                statsScientificName: 'Erithacus rubecula',
                openedScientificName: 'Other species',
                statsSpeciesName: 'Rotkehlchen'
            })
        ).toBe('Erithacus rubecula');

        expect(
            resolveSpeciesExplorerFilter({
                isUnknownBird: false,
                statsScientificName: null,
                openedScientificName: 'Cyanistes caeruleus',
                statsSpeciesName: 'Custom Backyard Name'
            })
        ).toBe('Cyanistes caeruleus');

        expect(
            resolveSpeciesExplorerFilter({
                isUnknownBird: false,
                statsScientificName: null,
                openedScientificName: null,
                statsSpeciesName: 'Custom Unmapped Bird'
            })
        ).toBe('Custom Unmapped Bird');
    });

    it('rejects empty, oversized, or control-character labels instead of producing a broken filter', () => {
        expect(resolveSpeciesExplorerFilter({ isUnknownBird: false })).toBeNull();
        expect(
            resolveSpeciesExplorerFilter({
                isUnknownBird: false,
                statsScientificName: '   ',
                openedScientificName: '',
                statsSpeciesName: null
            })
        ).toBeNull();
        expect(
            resolveSpeciesExplorerFilter({
                isUnknownBird: false,
                statsScientificName: 'x'.repeat(257)
            })
        ).toBeNull();
        expect(
            resolveSpeciesExplorerFilter({
                isUnknownBird: false,
                statsScientificName: 'Erithacus\nrubecula'
            })
        ).toBeNull();
    });
});

describe('buildSpeciesExplorerLink', () => {
    const owner = { owner: true };
    const guest = { owner: false };

    it('maps every bounded Leaderboard span to its matching Explorer URL query and window kind', () => {
        const cases: Array<[SpeciesExplorerWindow, string, string]> = [
            [{ span: 'today' }, 'today', 'today'],
            [{ span: 'day' }, '24h', '24h'],
            [{ span: 'week' }, 'week', 'week'],
            [{ span: 'month' }, 'month', 'month']
        ];

        for (const [window, expectedKind, expectedDateParam] of cases) {
            const link = buildSpeciesExplorerLink({
                speciesFilter: 'Erithacus rubecula',
                window
            });
            expect(link).not.toBeNull();
            expect(link?.window).toEqual({ kind: expectedKind });
            expect(link?.path.startsWith('/events?')).toBe(true);

            const search = link!.path.slice('/events'.length);
            const params = new URLSearchParams(search);
            expect(params.get('visitors')).toBe('birds');
            expect(params.get('species')).toBe('Erithacus rubecula');
            expect(params.get('date')).toBe(expectedDateParam);

            for (const access of [owner, guest]) {
                const parsed = parseExplorerQuery(search, access);
                expect(parsed.subjects).toBe('birds');
                expect(parsed.speciesFilter).toBe('Erithacus rubecula');
                expect(parsed.datePreset).toBe(expectedDateParam);
            }
        }
    });

    it('maps custom date ranges (single-day and multi-day) to date=custom with start and end', () => {
        const singleDay = buildSpeciesExplorerLink({
            speciesFilter: 'Parus major',
            window: { span: 'custom', customRange: { start: '2026-10-15', end: '2026-10-15' } }
        });
        expect(singleDay).toEqual({
            path: '/events?visitors=birds&date=custom&start=2026-10-15&end=2026-10-15&species=Parus+major',
            window: { kind: 'custom', start: '2026-10-15', end: '2026-10-15' }
        });

        const multiDay = buildSpeciesExplorerLink({
            speciesFilter: 'Parus major',
            window: { span: 'custom', customRange: { start: '2026-10-01', end: '2026-10-12' } }
        });
        expect(multiDay?.window).toEqual({ kind: 'custom', start: '2026-10-01', end: '2026-10-12' });
        const parsed = parseExplorerQuery(multiDay!.path.slice('/events'.length), owner);
        expect(parsed.subjects).toBe('birds');
        expect(parsed.speciesFilter).toBe('Parus major');
        expect(parsed.datePreset).toBe('custom');
        expect(parsed.customStartDate).toBe('2026-10-01');
        expect(parsed.customEndDate).toBe('2026-10-12');
    });

    it('maps all-time and absent windows to an unfiltered date preset without a date query parameter', () => {
        for (const window of [null, undefined, { span: 'all' as const }]) {
            const link = buildSpeciesExplorerLink({
                speciesFilter: 'Cyanistes caeruleus',
                window
            });
            expect(link).toEqual({
                path: '/events?visitors=birds&species=Cyanistes+caeruleus',
                window: { kind: 'all' }
            });
            const parsed = parseExplorerQuery(link!.path.slice('/events'.length), guest);
            expect(parsed.datePreset).toBe('all');
            expect(parsed.speciesFilter).toBe('Cyanistes caeruleus');
            expect(parsed.subjects).toBe('birds');
        }
    });

    it('falls back honestly to all-time when a custom span has missing, inverted, or over-limit dates', () => {
        const invalidRanges: Array<SpeciesExplorerWindow> = [
            { span: 'custom', customRange: null },
            { span: 'custom', customRange: { start: '', end: '2026-10-12' } },
            { span: 'custom', customRange: { start: '2026-10-20', end: '2026-10-12' } },
            { span: 'custom', customRange: { start: '2025-01-01', end: '2026-10-12' } },
            { span: 'custom', customRange: { start: '2026-02-30', end: '2026-03-02' } }
        ];

        for (const window of invalidRanges) {
            const link = buildSpeciesExplorerLink({
                speciesFilter: 'Erithacus rubecula',
                window
            });
            expect(link?.window).toEqual({ kind: 'all' });
            const params = new URLSearchParams(link!.path.slice('/events'.length));
            expect(params.has('date')).toBe(false);
            expect(params.has('start')).toBe(false);
            expect(params.has('end')).toBe(false);
        }
    });

    it('encodes Unknown Bird and never emits owner-only query parameters', () => {
        const link = buildSpeciesExplorerLink({
            speciesFilter: 'Unknown Bird',
            window: { span: 'today' }
        });
        expect(link).toEqual({
            path: '/events?visitors=birds&date=today&species=Unknown+Bird',
            window: { kind: 'today' }
        });
        const params = new URLSearchParams(link!.path.slice('/events'.length));
        for (const ownerKey of ['hidden', 'confirmed', 'multiple', 'review']) {
            expect(params.has(ownerKey)).toBe(false);
        }
    });

    it('returns null when the species filter cannot be represented safely in the URL', () => {
        expect(buildSpeciesExplorerLink({ speciesFilter: '' })).toBeNull();
        expect(buildSpeciesExplorerLink({ speciesFilter: '   ' })).toBeNull();
        expect(buildSpeciesExplorerLink({ speciesFilter: 'a'.repeat(257) })).toBeNull();
        expect(buildSpeciesExplorerLink({ speciesFilter: 'Bad\u0000Name' })).toBeNull();
    });
});
