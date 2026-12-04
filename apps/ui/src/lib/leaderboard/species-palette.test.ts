import { describe, expect, it } from 'vitest';
// @ts-expect-error -- node:fs resolves at runtime, not in the app tsconfig
import { readFileSync } from 'node:fs';
import { contrastRatio, type Rgb } from '../utils/contrast';
import { readableInk } from './wall';
import {
    buildCompositionSlices,
    buildSpeciesSlotMap,
    isUnknownBirdSpecies,
    otherSeriesColor,
    selectCompareSpecies,
    speciesKeyColor,
    speciesSeriesColor,
    SPECIES_SERIES_SLOTS,
    UNKNOWN_BIRD_SPECIES,
    unknownHatchGradient,
    unknownSeriesColor,
    type CompositionRow,
    type NamedSeriesRow
} from './species-palette';

const appCss: string = readFileSync(new URL('../../app.css', import.meta.url), 'utf8');

function hexToRgb(hex: string): Rgb {
    const clean = hex.replace('#', '');
    return [
        parseInt(clean.slice(0, 2), 16),
        parseInt(clean.slice(2, 4), 16),
        parseInt(clean.slice(4, 6), 16)
    ];
}

function cssTokenHex(selector: string, property: string): string {
    const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/,\s*/g, ',\\s*');
    let raw: string | null = null;
    for (const block of appCss.matchAll(new RegExp(`(?:^|\\n)${escaped} \\{([^}]*)\\}`, 'g'))) {
        for (const decl of block[1].matchAll(/(--[\w-]+):\s*([^;]+);/g)) {
            if (decl[1] === property) raw = decl[2].trim();
        }
    }
    if (!raw) throw new Error(`Missing ${property} in ${selector}`);
    const triplet = raw.match(/^(\d+)\s+(\d+)\s+(\d+)$/);
    if (!triplet) throw new Error(`Expected RGB triplet for ${property} in ${selector}, got ${raw}`);
    return `#${[triplet[1], triplet[2], triplet[3]].map((n) => Number(n).toString(16).padStart(2, '0')).join('')}`;
}

function namedRow(name: string, count: number, scientific?: string): CompositionRow {
    return {
        species: name,
        scientific_name: scientific ?? null,
        displayName: name,
        count
    };
}

const SEVEN_NAMED: CompositionRow[] = [
    namedRow('Great Tit', 420, 'Parus major'),
    namedRow('Blue Tit', 210, 'Cyanistes caeruleus'),
    namedRow('European Robin', 150, 'Erithacus rubecula'),
    namedRow('Dunnock', 110, 'Prunella modularis'),
    namedRow('House Sparrow', 90, 'Passer domesticus'),
    namedRow('Eurasian Wren', 65, 'Troglodytes troglodytes'),
    namedRow('Goldfinch', 40, 'Carduelis carduelis')
];

const HEAVY_UNKNOWN: CompositionRow = {
    species: UNKNOWN_BIRD_SPECIES,
    scientific_name: null,
    displayName: 'Unknown bird',
    count: 357
};

describe('Unknown bird neutral colour token and contrast', () => {
    it('matches the --series-unknown design token in light, dark and high contrast', () => {
        expect(unknownSeriesColor(false, false)).toBe(cssTokenHex(':root', '--series-unknown'));
        expect(unknownSeriesColor(true, false)).toBe(cssTokenHex("html.dark, html[data-theme='dark']", '--series-unknown'));
        expect(unknownSeriesColor(true, true)).toBe(cssTokenHex('html.high-contrast.high-contrast.high-contrast', '--series-unknown'));
    });

    it('stays a quiet mid-tone neutral meeting WCAG 1.4.11 (3:1) on every chart surface and distinct from Other and every species hue', () => {
        const modes: Array<{
            label: string;
            dark: boolean;
            highContrast: boolean;
            surfaces: Rgb[];
            minSurfaceContrast: number;
            maxSurfaceContrast: number;
        }> = [
            { label: 'light', dark: false, highContrast: false, surfaces: [[255, 255, 255]], minSurfaceContrast: 3, maxSurfaceContrast: 6 },
            { label: 'dark', dark: true, highContrast: false, surfaces: [[15, 23, 42], [10, 18, 37]], minSurfaceContrast: 3, maxSurfaceContrast: 6 },
            { label: 'high contrast', dark: true, highContrast: true, surfaces: [[0, 0, 0]], minSurfaceContrast: 7, maxSurfaceContrast: 15 }
        ];

        for (const mode of modes) {
            const unknownHex = unknownSeriesColor(mode.dark, mode.highContrast);
            const unknownRgb = hexToRgb(unknownHex);
            const otherHex = otherSeriesColor(mode.dark);

            for (const surface of mode.surfaces) {
                const ratio = contrastRatio(unknownRgb, surface);
                expect(ratio, `${mode.label} vs surface`).toBeGreaterThanOrEqual(mode.minSurfaceContrast);
                expect(ratio, `${mode.label} stays quiet`).toBeLessThanOrEqual(mode.maxSurfaceContrast);
            }
            expect(unknownHex).not.toBe(otherHex);
            expect(unknownHatchGradient(mode.dark, mode.highContrast)).toContain('repeating-linear-gradient(-45deg');
            expect(unknownHatchGradient(mode.dark, mode.highContrast, true)).toContain('repeating-linear-gradient(-45deg');

            const inkRgb = hexToRgb(readableInk(unknownHex));
            expect(contrastRatio(inkRgb, unknownRgb), `${mode.label} readableInk`).toBeGreaterThanOrEqual(4.5);

            for (let slot = 0; slot < SPECIES_SERIES_SLOTS; slot += 1) {
                expect(unknownHex).not.toBe(speciesSeriesColor(slot, mode.dark));
            }
        }
    });

    it('recognises Unknown Bird regardless of letter case or surrounding space', () => {
        expect(isUnknownBirdSpecies('Unknown Bird')).toBe(true);
        expect(isUnknownBirdSpecies(' unknown bird ')).toBe(true);
        expect(isUnknownBirdSpecies('Unknown Bird of Paradise')).toBe(false);
        expect(isUnknownBirdSpecies(null)).toBe(false);
    });
});

describe('species slots and colours never shift when Include Unknown bird toggles', () => {
    it('gives all seven named species identical slots and colours with or without a high-count Unknown bird', () => {
        const withoutUnknown = buildSpeciesSlotMap(SEVEN_NAMED);
        const withHeavyUnknown = buildSpeciesSlotMap([SEVEN_NAMED[0], HEAVY_UNKNOWN, ...SEVEN_NAMED.slice(1)]);

        for (const dark of [false, true]) {
            for (const row of SEVEN_NAMED) {
                const key = row.scientific_name ?? row.species;
                expect(withHeavyUnknown.get(key)).toBe(withoutUnknown.get(key));
                expect(withHeavyUnknown.get(row.species)).toBe(withoutUnknown.get(row.species));
                expect(speciesKeyColor(key, withHeavyUnknown, dark)).toBe(speciesKeyColor(key, withoutUnknown, dark));
            }
            expect(withHeavyUnknown.has(UNKNOWN_BIRD_SPECIES)).toBe(false);
            expect(speciesKeyColor(UNKNOWN_BIRD_SPECIES, withHeavyUnknown, dark, false)).toBe(unknownSeriesColor(dark, false));
            expect(speciesKeyColor(UNKNOWN_BIRD_SPECIES, withHeavyUnknown, dark, true)).toBe(unknownSeriesColor(dark, true));
        }
    });

    it('keeps distinct slots for two taxa that share a translated common name', () => {
        const rows: NamedSeriesRow[] = [
            { species: 'Kleiber', scientific_name: 'Sitta europaea', count: 49 },
            { species: 'Kleiber', scientific_name: 'Sittidae', count: 33 }
        ];
        const slots = buildSpeciesSlotMap(rows);
        expect(slots.get('Sitta europaea')).toBe(0);
        expect(slots.get('Sittidae')).toBe(1);
    });
});

describe('selectCompareSpecies keeps Unknown bird outside the seven named slots', () => {
    it('keeps named species in the same order and appends Unknown Bird when ticked', () => {
        const rows = [SEVEN_NAMED[0], HEAVY_UNKNOWN, SEVEN_NAMED[1], SEVEN_NAMED[2]];
        expect(selectCompareSpecies(rows, false)).toEqual(['Parus major', 'Cyanistes caeruleus', 'Erithacus rubecula']);
        expect(selectCompareSpecies(rows, true)).toEqual(['Parus major', 'Cyanistes caeruleus', 'Erithacus rubecula', UNKNOWN_BIRD_SPECIES]);
    });

    it('requests all seven named species plus Unknown Bird so Other stays 0', () => {
        const rows = [SEVEN_NAMED[0], HEAVY_UNKNOWN, ...SEVEN_NAMED.slice(1)];
        const unticked = selectCompareSpecies(rows, false);
        const ticked = selectCompareSpecies(rows, true);

        expect(unticked).toHaveLength(SPECIES_SERIES_SLOTS);
        expect(ticked).toEqual([...unticked, UNKNOWN_BIRD_SPECIES]);
        expect(ticked).toHaveLength(SPECIES_SERIES_SLOTS + 1);
    });

    it('caps named species at seven and still includes Unknown Bird when nine named species are present', () => {
        const nine = [...SEVEN_NAMED, namedRow('Chaffinch', 20, 'Fringilla coelebs'), namedRow('Greenfinch', 10, 'Chloris chloris')];
        const rows = [HEAVY_UNKNOWN, ...nine];
        const unticked = selectCompareSpecies(rows, false);
        const ticked = selectCompareSpecies(rows, true);

        expect(unticked).toEqual(SEVEN_NAMED.map((r) => r.scientific_name));
        expect(ticked).toEqual([...unticked, UNKNOWN_BIRD_SPECIES]);
    });

    it('omits Unknown Bird when the window has no Unknown Bird row', () => {
        expect(selectCompareSpecies(SEVEN_NAMED.slice(0, 3), true)).toEqual(['Parus major', 'Cyanistes caeruleus', 'Erithacus rubecula']);
    });
});

describe('buildCompositionSlices keeps seven named slices, adds Unknown bird in neutral, and keeps Other as named remainder', () => {
    it('leaves Other absent when there are seven named species plus Unknown bird', () => {
        const sortedWithUnknown = [SEVEN_NAMED[0], HEAVY_UNKNOWN, ...SEVEN_NAMED.slice(1)];
        const slots = buildSpeciesSlotMap(sortedWithUnknown);
        const slices = buildCompositionSlices(sortedWithUnknown, 'Other');

        expect(slices.map((slice) => slice.name)).toEqual([
            ...SEVEN_NAMED.map((row) => row.displayName),
            'Unknown bird'
        ]);
        expect(slices.some((slice) => slice.name === 'Other')).toBe(false);
        expect(speciesKeyColor(slices.at(-1)?.key, slots, false)).toBe(unknownSeriesColor(false));
        for (let i = 0; i < SEVEN_NAMED.length; i += 1) {
            expect(speciesKeyColor(slices[i].key, slots, false)).toBe(speciesSeriesColor(i, false));
        }
    });

    it('sums only the eighth and ninth named species into Other when Unknown bird is included', () => {
        const extra = [namedRow('Chaffinch', 20, 'Fringilla coelebs'), namedRow('Greenfinch', 10, 'Chloris chloris')];
        const sortedWithUnknown = [SEVEN_NAMED[0], HEAVY_UNKNOWN, ...SEVEN_NAMED.slice(1), ...extra];
        const slots = buildSpeciesSlotMap(sortedWithUnknown);
        const slices = buildCompositionSlices(sortedWithUnknown, 'Other');

        expect(slices.map((slice) => [slice.name, slice.value])).toEqual([
            ...SEVEN_NAMED.map((row) => [row.displayName, row.count]),
            ['Unknown bird', 357],
            ['Other', 30]
        ]);
        expect(speciesKeyColor(slices[7].key, slots, true)).toBe(unknownSeriesColor(true));
        expect(speciesKeyColor(slices[8].key, slots, true)).toBe(otherSeriesColor(true));
    });

    it('shows Unknown bird alone when a window has no named species', () => {
        const slices = buildCompositionSlices([HEAVY_UNKNOWN], 'Other');
        expect(slices).toEqual([{ key: UNKNOWN_BIRD_SPECIES, name: 'Unknown bird', qualifier: null, value: 357 }]);
    });
});
