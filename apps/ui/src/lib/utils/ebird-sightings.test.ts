import { describe, expect, it } from 'vitest';
import {
    ebirdChecklistUrl,
    ebirdObservationRowKey,
    formatEbirdBirdCount,
    mergeAndGroupEbirdSightings,
    type EbirdSightingLike
} from './ebird-sightings';

function sighting(overrides: Partial<EbirdSightingLike> = {}): EbirdSightingLike {
    return {
        species_code: 'snogoo',
        common_name: 'Snow Goose',
        scientific_name: 'Anser caerulescens',
        observed_at: '2026-12-03 16:06',
        location_name: 'Myers Lake Park',
        location_id: 'L1000001',
        checklist_id: 'S414825703',
        how_many: 1,
        lat: 43.13,
        lng: -85.49,
        obs_valid: true,
        obs_reviewed: true,
        ...overrides
    };
}

describe('ebirdChecklistUrl', () => {
    it('builds an https eBird checklist link for valid checklist IDs', () => {
        expect(ebirdChecklistUrl('S414825703')).toBe('https://ebird.org/checklist/S414825703');
        expect(ebirdChecklistUrl(' S12345 ')).toBe('https://ebird.org/checklist/S12345');
    });

    it('returns null for missing or unsafe checklist IDs', () => {
        expect(ebirdChecklistUrl(null)).toBeNull();
        expect(ebirdChecklistUrl(undefined)).toBeNull();
        expect(ebirdChecklistUrl('')).toBeNull();
        expect(ebirdChecklistUrl('s414825703')).toBeNull();
        expect(ebirdChecklistUrl('S123/../evil')).toBeNull();
        expect(ebirdChecklistUrl('javascript:alert(1)')).toBeNull();
    });
});

describe('formatEbirdBirdCount', () => {
    const t = (key: string, options?: { values?: { count?: number }; default?: string }) => {
        if (key === 'species_detail.ebird_bird_count') {
            const count = options?.values?.count ?? 0;
            return count === 1 ? '1 bird' : `${count} birds`;
        }
        if (key === 'species_detail.ebird_count_present') return 'Present';
        return options?.default ?? key;
    };

    it('names singular and plural bird counts clearly instead of an ambiguous xN', () => {
        expect(formatEbirdBirdCount(1, t)).toBe('1 bird');
        expect(formatEbirdBirdCount(5, t)).toBe('5 birds');
    });

    it('uses Present when the birder recorded presence without an exact count or fractional < 1', () => {
        expect(formatEbirdBirdCount(null, t)).toBe('Present');
        expect(formatEbirdBirdCount(undefined, t)).toBe('Present');
        expect(formatEbirdBirdCount(0, t)).toBe('Present');
        expect(formatEbirdBirdCount(0.5, t)).toBe('Present');
        expect(formatEbirdBirdCount(-3, t)).toBe('Present');
        expect(formatEbirdBirdCount(Number.NaN, t)).toBe('Present');
    });
});

describe('mergeAndGroupEbirdSightings', () => {
    it('merges notable checklists with nearby results, deduplicating by checklist_id and grouping by place', () => {
        const notable = [
            sighting({ checklist_id: 'S101', observed_at: '2026-12-03 16:06', how_many: 1 }),
            sighting({ checklist_id: 'S102', observed_at: '2026-12-01 13:43', how_many: 1 }),
            sighting({ checklist_id: 'S103', observed_at: '2026-11-29 15:05', how_many: 2 }),
            sighting({
                location_id: 'L2000002',
                location_name: 'Muskegon Wastewater System',
                checklist_id: 'S201',
                observed_at: '2026-11-29 15:10',
                how_many: null,
                lat: 43.25,
                lng: -86.05
            })
        ];
        const nearby = [
            // Duplicate of S101 at Myers Lake Park — must not double-count.
            sighting({ checklist_id: 'S101', observed_at: '2026-12-03 16:06', how_many: 1 }),
            // Additional non-notable location from /nearby — must be preserved.
            sighting({
                location_id: 'L3000003',
                location_name: 'Little Myers Lake',
                checklist_id: 'S301',
                observed_at: '2026-11-28 10:42',
                how_many: 5,
                lat: 43.14,
                lng: -85.48
            })
        ];

        const groups = mergeAndGroupEbirdSightings(nearby, notable);
        expect(groups).toHaveLength(3);
        expect(groups.map((g) => g.locationName)).toEqual([
            'Myers Lake Park',
            'Muskegon Wastewater System',
            'Little Myers Lake'
        ]);
        expect(groups[0].checklists.map((c) => c.checklist_id)).toEqual(['S101', 'S102', 'S103']);
        expect(groups[0].latest.checklist_id).toBe('S101');
        expect(groups[1].checklists).toHaveLength(1);
        expect(groups[2].checklists).toHaveLength(1);
    });

    it('falls back to location_name when location_id is absent and sorts newest checklists first', () => {
        const groups = mergeAndGroupEbirdSightings([
            sighting({ location_id: null, checklist_id: 'S1', observed_at: '2026-12-01 08:00', location_name: 'Pond' }),
            sighting({ location_id: null, checklist_id: 'S2', observed_at: '2026-12-02 09:00', location_name: 'Pond ' })
        ]);
        expect(groups).toHaveLength(1);
        expect(groups[0].checklists.map((c) => c.checklist_id)).toEqual(['S2', 'S1']);
        expect(groups[0].latest.checklist_id).toBe('S2');
    });

    it('returns an empty list when given no sightings', () => {
        expect(mergeAndGroupEbirdSightings([], null)).toEqual([]);
    });

    it('counts distinct checklist IDs and produces unique row keys when two taxa share one checklist', () => {
        const groups = mergeAndGroupEbirdSightings([
            sighting({
                species_code: 'foxsp1',
                common_name: 'Fox Sparrow (Red)',
                checklist_id: 'S500',
                observed_at: '2026-12-03 10:00'
            }),
            sighting({
                species_code: 'foxspa',
                common_name: 'Fox Sparrow',
                checklist_id: 'S500',
                observed_at: '2026-12-03 10:00'
            })
        ]);
        expect(groups).toHaveLength(1);
        expect(groups[0].checklists).toHaveLength(2);
        expect(groups[0].checklistCount).toBe(1);
        const keys = groups[0].checklists.map((entry, idx) => ebirdObservationRowKey(entry, groups[0].key, idx));
        expect(new Set(keys).size).toBe(2);
    });

    it('prefers fresh nearby review flags while keeping metadata only present in the notable seed', () => {
        const notable = [
            {
                ...sighting({ checklist_id: 'S101', obs_valid: false, obs_reviewed: false }),
                thumbnail_url: 'https://img/snow-goose.jpg'
            }
        ];
        const nearby = [
            sighting({ checklist_id: 'S101', obs_valid: true, obs_reviewed: true, how_many: 4 })
        ];
        const groups = mergeAndGroupEbirdSightings(nearby, notable);
        expect(groups).toHaveLength(1);
        expect(groups[0].checklists).toHaveLength(1);
        expect(groups[0].latest.obs_valid).toBe(true);
        expect(groups[0].latest.obs_reviewed).toBe(true);
        expect(groups[0].latest.how_many).toBe(4);
        expect((groups[0].latest as { thumbnail_url?: string }).thumbnail_url).toBe('https://img/snow-goose.jpg');
    });

    it('reconciles missing checklist_id across sources and missing location_id within a place without collapsing distinct ID-less reports', () => {
        const notable = [
            // Two distinct ID-less reports at the same hotspot in the same minute must both stay.
            sighting({ checklist_id: null, location_id: null, location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1 }),
            sighting({ checklist_id: null, location_id: null, location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1 })
        ];
        const nearby = [
            // Fresh nearby carries checklist_id & location_id for one of those two observations.
            sighting({ checklist_id: 'S900', location_id: 'L900', location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1 })
        ];
        const groups = mergeAndGroupEbirdSightings(nearby, notable);
        expect(groups).toHaveLength(1);
        expect(groups[0].checklists).toHaveLength(2);
        expect(groups[0].checklists.some((c) => c.checklist_id === 'S900')).toBe(true);
    });

    it('sorts mixed ISO, offset, space-separated, date-only, and missing timestamps chronologically', () => {
        const groups = mergeAndGroupEbirdSightings([
            sighting({ checklist_id: 'S1', observed_at: '2026-12-01T08:00:00' }),
            sighting({ checklist_id: 'S2', observed_at: '2026-12-01 09:00' }),
            sighting({ checklist_id: 'S3', observed_at: '2026-12-01' }),
            sighting({ checklist_id: 'S4', observed_at: null }),
            sighting({ checklist_id: 'S5', observed_at: '2026-12-01T11:30:00+02:00' }) // 09:30Z -> newest!
        ]);
        expect(groups[0].checklists.map((c) => c.checklist_id)).toEqual(['S5', 'S2', 'S1', 'S3', 'S4']);
    });
});
