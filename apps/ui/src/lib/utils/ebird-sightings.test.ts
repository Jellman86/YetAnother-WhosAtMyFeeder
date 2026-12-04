import { describe, expect, it } from 'vitest';
import {
    countKnownEbirdPlaces,
    countKnownNotableEbirdSightings,
    ebirdChecklistUrl,
    ebirdMapPopupNotableLine,
    ebirdObservationRowKey,
    formatEbirdBirdCount,
    formatEbirdGroupCountLabel,
    formatEbirdNotableCount,
    formatEbirdNotableLabel,
    mergeAndGroupEbirdSightings,
    type EbirdSightingLike
} from './ebird-sightings';
import { groupNotableObservations } from './notable-grouping';
import { formatDateTime } from './datetime';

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

    it('sorts mixed ISO, offset, space-separated, date-only, and missing timestamps in display order', () => {
        // Pick an offset timestamp that sits strictly between 08:00 and 09:00 browser-local in every timezone
        // and another strictly after 09:00 browser-local, so the order matches what formatDateTime renders.
        const localEightThirty = new Date(2026, 11, 1, 8, 30, 0);
        const localNineThirty = new Date(2026, 11, 1, 9, 30, 0);
        const toPlusTwo = (date: Date): string => {
            const shifted = new Date(date.getTime() + 2 * 60 * 60 * 1000);
            const pad = (n: number) => String(n).padStart(2, '0');
            return `${shifted.getUTCFullYear()}-${pad(shifted.getUTCMonth() + 1)}-${pad(shifted.getUTCDate())}T${pad(shifted.getUTCHours())}:${pad(shifted.getUTCMinutes())}:00+02:00`;
        };
        const groups = mergeAndGroupEbirdSightings([
            sighting({ checklist_id: 'S1', observed_at: '2026-12-01T08:00:00' }),
            sighting({ checklist_id: 'S2', observed_at: '2026-12-01 09:00' }),
            sighting({ checklist_id: 'S3', observed_at: '2026-12-01' }),
            sighting({ checklist_id: 'S4', observed_at: null }),
            sighting({ checklist_id: 'S5', observed_at: toPlusTwo(localNineThirty) }),
            sighting({ checklist_id: 'S6', observed_at: toPlusTwo(localEightThirty) })
        ]);
        expect(groups[0].checklists.map((c) => c.checklist_id)).toEqual(['S5', 'S2', 'S6', 'S1', 'S3', 'S4']);
    });

    it('keeps sorted order aligned with browser-local formatDateTime for mixed offset and offset-less timestamps', () => {
        const items = [
            sighting({ checklist_id: 'S_LOCAL', observed_at: '2026-12-01 09:00' }),
            sighting({ checklist_id: 'S_OFFSET', observed_at: '2026-12-01T11:30:00+02:00' })
        ];
        const groups = mergeAndGroupEbirdSightings(items);
        const ordered = groups[0].checklists;
        const displayedTimes = ordered.map((item) => new Date(item.observed_at!).getTime());
        expect(displayedTimes[0]).toBeGreaterThanOrEqual(displayedTimes[1]);
        // Also ensure formatDateTime succeeds for each timestamp in order.
        expect(ordered.map((item) => formatDateTime(item.observed_at))).toHaveLength(2);
    });

    it('reconciles a known checklist when one source lacks a species code', () => {
        const notable = [sighting({ checklist_id: 'S101', species_code: null, obs_reviewed: false })];
        const nearby = [sighting({ checklist_id: 'S101', species_code: 'snogoo', obs_reviewed: true })];

        const [group] = mergeAndGroupEbirdSightings(nearby, notable);
        expect(group.checklists).toHaveLength(1);
        expect(group.latest).toMatchObject({ species_code: 'snogoo', obs_reviewed: true });
    });

    it('keeps a code-less taxon separate when a claimed and an unclaimed taxon could both match', () => {
        const notable = [
            sighting({ checklist_id: 'S1', species_code: 'snogoo' }),
            sighting({ checklist_id: 'S1', species_code: 'snogoo1' })
        ];
        const nearby = [
            sighting({ checklist_id: 'S1', species_code: 'snogoo' }),
            sighting({ checklist_id: 'S1', species_code: null })
        ];

        const [group] = mergeAndGroupEbirdSightings(nearby, notable);
        expect(group.checklists.map((entry) => entry.species_code)).toEqual(['snogoo', 'snogoo1', null]);
    });

    it('keeps an ID-less row when an exact match claimed one of two compatible checklists', () => {
        const notable = [sighting({ checklist_id: 'S1' }), sighting({ checklist_id: 'S2' })];
        const nearby = [sighting({ checklist_id: 'S1' }), sighting({ checklist_id: null })];

        const [group] = mergeAndGroupEbirdSightings(nearby, notable);
        expect(group.checklists.map((entry) => entry.checklist_id)).toEqual(['S1', 'S2', null]);
    });

    it('retains ambiguous location evidence even if a fresh exact match renames a seed location', () => {
        const notable = [
            sighting({ checklist_id: 'S1', location_id: 'L1', location_name: 'City Park', obs_reviewed: false }),
            sighting({ checklist_id: 'S2', location_id: 'L2', location_name: 'City Park', obs_reviewed: false })
        ];
        const nearby = [
            sighting({ checklist_id: 'S1', location_id: 'L1', location_name: 'New Park', obs_reviewed: true }),
            sighting({ checklist_id: null, location_id: null, location_name: 'City Park', obs_reviewed: true })
        ];

        const groups = mergeAndGroupEbirdSightings(nearby, notable);
        expect(groups.map((group) => group.key).sort()).toEqual(['loc:L1', 'loc:L2', 'name:city park']);
        expect(groups.find((group) => group.key === 'loc:L2')?.latest.obs_reviewed).toBe(false);
    });

    it('does not scan all seeds for each disjoint checklist ID', () => {
        let idReads = 0;
        const size = 300;
        const notable = Array.from({ length: size }, (_, index) => ({
            ...sighting(),
            get checklist_id() {
                idReads += 1;
                return `S${index}`;
            }
        }));
        const nearby = Array.from({ length: size }, (_, index) => sighting({ checklist_id: `S${size + index}` }));

        expect(mergeAndGroupEbirdSightings(nearby, notable)[0].checklists).toHaveLength(2 * size);
        expect(idReads).toBeLessThan(size * 20);
    });

    it('keeps two matching ID-less nearby rows separate even when the notable seed is empty', () => {
        const nearby = [
            sighting({ checklist_id: null, location_id: 'L100', location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1 }),
            sighting({ checklist_id: null, location_id: 'L100', location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1 })
        ];
        const groups = mergeAndGroupEbirdSightings(nearby, []);
        expect(groups).toHaveLength(1);
        expect(groups[0].checklists).toHaveLength(2);
    });

    it('never merges two ID-less rows across notable and nearby sources', () => {
        const notable = [
            sighting({ checklist_id: null, location_id: 'L100', location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1 })
        ];
        const nearby = [
            sighting({ checklist_id: null, location_id: 'L100', location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1 })
        ];
        const groups = mergeAndGroupEbirdSightings(nearby, notable);
        expect(groups).toHaveLength(1);
        expect(groups[0].checklists).toHaveLength(2);
    });

    it('matches exact checklist IDs before ID-less nearby rows so a seed is not stolen and duplicated', () => {
        const notable = [
            sighting({ checklist_id: 'S101', location_id: 'L100', location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1, obs_valid: false, obs_reviewed: false })
        ];
        const nearby = [
            sighting({ checklist_id: null, location_id: 'L100', location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1 }),
            sighting({ checklist_id: 'S101', location_id: 'L100', location_name: 'Pond', observed_at: '2026-12-02 09:00', how_many: 1, obs_valid: true, obs_reviewed: true })
        ];
        const groups = mergeAndGroupEbirdSightings(nearby, notable);
        expect(groups).toHaveLength(1);
        expect(groups[0].checklists).toHaveLength(2);
        const withId = groups[0].checklists.filter((c) => c.checklist_id === 'S101');
        expect(withId).toHaveLength(1);
        expect(withId[0].obs_valid).toBe(true);
        expect(groups[0].checklists.filter((c) => !c.checklist_id)).toHaveLength(1);
    });

    it('does not assign a name-only report to the first location when two location IDs share a name', () => {
        const notable = [
            sighting({ checklist_id: 'S1', location_id: 'L100', location_name: 'City Park', observed_at: '2026-12-02 09:00', how_many: 1, lat: 43.1, lng: -85.1 }),
            sighting({ checklist_id: 'S2', location_id: 'L200', location_name: 'City Park', observed_at: '2026-12-02 09:00', how_many: 1, lat: 43.2, lng: -85.2 })
        ];
        const nearby = [
            sighting({ checklist_id: null, location_id: null, location_name: 'City Park', observed_at: '2026-12-02 09:00', how_many: 1, lat: null, lng: null })
        ];
        const groups = mergeAndGroupEbirdSightings(nearby, notable);
        expect(groups).toHaveLength(3);
        expect(groups.find((g) => g.key === 'loc:L100')?.checklists).toHaveLength(1);
        expect(groups.find((g) => g.key === 'loc:L200')?.checklists).toHaveLength(1);
        expect(groups.find((g) => g.key === 'name:city park')?.checklists).toHaveLength(1);
        expect(countKnownEbirdPlaces(groups)).toBe(2);
    });

    it('counts only known checklist IDs and labels ID-less or mixed groups honestly as reports', () => {
        const t = (key: string, options?: { values?: { count?: number }; default?: string }) => {
            const count = options?.values?.count ?? 0;
            if (key === 'species_detail.ebird_checklists_count') return count === 1 ? '1 checklist' : `${count} checklists`;
            if (key === 'dashboard.notable_nearby.reports') return count === 1 ? '1 report' : `${count} reports`;
            return options?.default ?? key;
        };

        const twoIdless = mergeAndGroupEbirdSightings([
            sighting({ checklist_id: null, observed_at: '2026-12-02 09:00' }),
            sighting({ checklist_id: null, observed_at: '2026-12-02 08:00' })
        ]);
        expect(twoIdless[0].checklistCount).toBe(0);
        expect(formatEbirdGroupCountLabel(twoIdless[0], t)).toBe('2 reports');

        const mixed = mergeAndGroupEbirdSightings([
            sighting({ checklist_id: 'S1', observed_at: '2026-12-02 09:00' }),
            sighting({ checklist_id: 'S2', observed_at: '2026-12-02 08:30' }),
            sighting({ checklist_id: null, observed_at: '2026-12-02 08:00' })
        ]);
        expect(mixed[0].checklistCount).toBe(2);
        expect(formatEbirdGroupCountLabel(mixed[0], t)).toBe('3 reports');

        const twoKnown = mergeAndGroupEbirdSightings([
            sighting({ checklist_id: 'S1', observed_at: '2026-12-02 09:00' }),
            sighting({ checklist_id: 'S2', observed_at: '2026-12-02 08:00' })
        ]);
        expect(twoKnown[0].checklistCount).toBe(2);
        expect(formatEbirdGroupCountLabel(twoKnown[0], t)).toBe('2 checklists');
    });

    it('counts only places with known location metadata (ID, name, or coordinates)', () => {
        const groups = mergeAndGroupEbirdSightings([
            sighting({ checklist_id: 'S1', location_id: 'L100', location_name: 'Pond', observed_at: '2026-12-02 09:00' }),
            sighting({ checklist_id: 'S2', location_id: 'L200', location_name: null, lat: null, lng: null, observed_at: '2026-12-02 08:00' }),
            sighting({ checklist_id: 'S3', location_id: null, location_name: null, lat: null, lng: null, observed_at: '2026-12-02 07:00' })
        ]);
        expect(groups).toHaveLength(3);
        expect(countKnownEbirdPlaces(groups)).toBe(2);
    });

    it('marks seed reports as notable and unmatched nearby reports as non-notable while counting notable reports per place and overall', () => {
        const notable = [
            sighting({
                species_code: 'swaspa',
                common_name: 'Swamp Sparrow',
                scientific_name: 'Melospiza georgiana',
                checklist_id: 'S101',
                location_id: 'L1',
                location_name: 'Muskegon State Game Area',
                observed_at: '2026-12-03 15:00',
                obs_valid: false,
                obs_reviewed: false
            }),
            sighting({
                species_code: 'swaspa',
                common_name: 'Swamp Sparrow',
                scientific_name: 'Melospiza georgiana',
                checklist_id: 'S202',
                location_id: 'L2',
                location_name: 'Myers Lake Park',
                observed_at: '2026-12-02 09:00',
                obs_valid: true,
                obs_reviewed: true
            })
        ];
        const nearby = [
            // Fresh copy of notable S101 with updated review flags; must keep is_notable: true.
            sighting({
                species_code: 'swaspa',
                common_name: 'Swamp Sparrow',
                scientific_name: 'Melospiza georgiana',
                checklist_id: 'S101',
                location_id: 'L1',
                location_name: 'Muskegon State Game Area',
                observed_at: '2026-12-03 15:00',
                obs_valid: true,
                obs_reviewed: true
            }),
            // Newer non-notable checklist at the same place as older notable S202.
            sighting({
                species_code: 'swaspa',
                common_name: 'Swamp Sparrow',
                scientific_name: 'Melospiza georgiana',
                checklist_id: 'S201',
                location_id: 'L2',
                location_name: 'Myers Lake Park',
                observed_at: '2026-12-03 12:00'
            }),
            sighting({
                species_code: 'swaspa',
                common_name: 'Swamp Sparrow',
                scientific_name: 'Melospiza georgiana',
                checklist_id: 'S301',
                location_id: 'L3',
                location_name: 'Millennium Park',
                observed_at: '2026-12-02 14:00'
            }),
            sighting({
                species_code: 'swaspa',
                common_name: 'Swamp Sparrow',
                scientific_name: 'Melospiza georgiana',
                checklist_id: 'S401',
                location_id: 'L4',
                location_name: 'Grand Ravines',
                observed_at: '2026-12-01 11:00'
            }),
            sighting({
                species_code: 'swaspa',
                common_name: 'Swamp Sparrow',
                scientific_name: 'Melospiza georgiana',
                checklist_id: 'S501',
                location_id: 'L5',
                location_name: 'Reeds Lake',
                observed_at: '2026-11-30 08:30'
            })
        ];

        const groups = mergeAndGroupEbirdSightings(nearby, notable);
        expect(groups).toHaveLength(5);
        expect(groups.flatMap((g) => g.checklists)).toHaveLength(6);
        expect(countKnownNotableEbirdSightings(groups)).toBe(2);

        const placeOne = groups.find((g) => g.key === 'loc:L1');
        expect(placeOne?.latest.is_notable).toBe(true);
        expect(placeOne?.latest.obs_valid).toBe(true);
        expect(placeOne?.notableCount).toBe(1);

        const placeTwo = groups.find((g) => g.key === 'loc:L2');
        expect(placeTwo?.checklists.map((c) => [c.checklist_id, c.is_notable])).toEqual([
            ['S201', false],
            ['S202', true]
        ]);
        expect(placeTwo?.latest.is_notable).toBe(false);
        expect(placeTwo?.notableCount).toBe(1);

        for (const key of ['loc:L3', 'loc:L4', 'loc:L5']) {
            const regular = groups.find((g) => g.key === key);
            expect(regular?.latest.is_notable).toBe(false);
            expect(regular?.notableCount).toBe(0);
        }
    });

    it('leaves notable status unknown when no notable seed was supplied', () => {
        const nearby = [
            sighting({ checklist_id: 'S1', location_id: 'L1', observed_at: '2026-12-03 10:00' }),
            sighting({ checklist_id: 'S2', location_id: 'L2', observed_at: '2026-12-02 10:00' })
        ];

        for (const seed of [undefined, null, []] as const) {
            const groups = mergeAndGroupEbirdSightings(nearby, seed);
            expect(countKnownNotableEbirdSightings(groups)).toBeNull();
            for (const group of groups) {
                expect(group.notableCount).toBe(0);
                for (const entry of group.checklists) {
                    expect(entry.is_notable).toBeNull();
                }
            }
        }
    });

    it('keeps Dashboard Notable nearby report count equal to the card notable count across duplicates and ID-less reports', () => {
        const rawNotable = [
            sighting({ checklist_id: 'S1', location_id: 'L1', location_name: 'Marsh', observed_at: '2026-12-03 15:00' }),
            // Duplicate checklist ID in raw notable feed should dedupe identically in Dashboard and card.
            sighting({ checklist_id: 'S1', location_id: 'L1', location_name: 'Marsh', observed_at: '2026-12-03 15:00' }),
            sighting({ checklist_id: null, location_id: 'L1', location_name: 'Marsh', observed_at: '2026-12-02 09:00', how_many: 1 }),
            sighting({ checklist_id: null, location_id: 'L1', location_name: 'Marsh', observed_at: '2026-12-02 09:00', how_many: 1 })
        ];
        const nearby = [
            sighting({ checklist_id: 'S1', location_id: 'L1', location_name: 'Marsh', observed_at: '2026-12-03 15:00' }),
            sighting({ checklist_id: 'S2', location_id: 'L1', location_name: 'Marsh', observed_at: '2026-12-02 09:00', how_many: 1 }),
            sighting({ checklist_id: 'S3', location_id: 'L2', location_name: 'Woods', observed_at: '2026-12-01 08:00' })
        ];

        const [dashboardGroup] = groupNotableObservations(rawNotable);
        const modalGroups = mergeAndGroupEbirdSightings(nearby, dashboardGroup.observations);

        expect(dashboardGroup.reports).toBe(3);
        expect(countKnownNotableEbirdSightings(modalGroups)).toBe(dashboardGroup.reports);
    });
});

describe('notable label and popup formatting', () => {
    const t = (key: string, options?: { values?: { count?: number }; default?: string }) => {
        if (key === 'species_detail.ebird_notable_label') return 'Notable';
        if (key === 'species_detail.ebird_notable_count') return `${options?.values?.count ?? 0} notable`;
        return options?.default ?? key;
    };

    it('formats notable labels, counts, and map popup chip lines honestly', () => {
        expect(formatEbirdNotableLabel(t)).toBe('Notable');
        expect(formatEbirdNotableCount(2, t)).toBe('2 notable');

        const [singleNotable] = mergeAndGroupEbirdSightings(null, [
            sighting({ checklist_id: 'S1', location_id: 'L1', observed_at: '2026-12-03 15:00' })
        ]);
        expect(ebirdMapPopupNotableLine(singleNotable, t)).toEqual({
            text: 'Notable',
            dataAttribute: 'data-ebird-notable',
            chip: 'info'
        });

        const [olderNotable] = mergeAndGroupEbirdSightings(
            [sighting({ checklist_id: 'S2', location_id: 'L1', observed_at: '2026-12-03 16:00' })],
            [sighting({ checklist_id: 'S1', location_id: 'L1', observed_at: '2026-12-02 09:00' })]
        );
        expect(ebirdMapPopupNotableLine(olderNotable, t)).toEqual({
            text: '1 notable',
            dataAttribute: 'data-ebird-notable',
            chip: 'info'
        });

        const [unknownGroup] = mergeAndGroupEbirdSightings([
            sighting({ checklist_id: 'S3', location_id: 'L1', observed_at: '2026-12-03 16:00' })
        ]);
        expect(ebirdMapPopupNotableLine(unknownGroup, t)).toBeNull();
    });
});
