/**
 * One colour per species slot, shared by the stacked timeline, the composition chart and the
 * capture wall so a species wears the same colour everywhere on the page. The order is the
 * colour-blind safety mechanism, not decoration: it clears the adjacent-pair CVD and normal-vision
 * checks on both of the app's surfaces (dark #0a1225, light #ffffff). The previous palette put
 * teal beside pink, which a deuteranope cannot tell apart. Re-validate before reordering or adding
 * a slot.
 *
 * Unknown Bird is not a species and never competes for the seven species slots: it uses a quiet
 * mid-tone neutral matching `--series-unknown` in app.css in light, dark and high contrast, paired
 * with a subtle diagonal hatch so it stays subordinate to the named species while remaining
 * clearly distinct from the flat muted slate used for "Other" (remaining named species beyond the
 * seven slots).
 */
const SERIES_LIGHT = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#4a3aa7'];
const SERIES_DARK = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#008300', '#9085e9'];
const OTHER_LIGHT = '#94a3b8';
const OTHER_DARK = '#64748b';
const UNKNOWN_LIGHT = '#64748b';
const UNKNOWN_DARK = '#7b8ca2';
const UNKNOWN_HIGH_CONTRAST = '#c8c8c8';

export const UNKNOWN_BIRD_SPECIES = 'Unknown Bird';

/**
 * Named species slots before the rest fold into "Other". Seven named slots plus one dedicated
 * Unknown Bird series fit inside the eight-series compare cap in stats.py.
 */
export const SPECIES_SERIES_SLOTS = SERIES_LIGHT.length;

export interface NamedSeriesRow {
    species: string;
    scientific_name?: string | null;
    count?: number | null;
}

export interface CompositionRow extends NamedSeriesRow {
    displayName: string;
}

export interface CompositionSlice {
    key: string | null;
    name: string;
    qualifier?: string | null;
    value: number;
}

export function isUnknownBirdSpecies(species: string | null | undefined): boolean {
    return (species ?? '').trim().toLowerCase() === UNKNOWN_BIRD_SPECIES.toLowerCase();
}

export function speciesSeriesColor(slot: number, dark: boolean): string {
    const palette = dark ? SERIES_DARK : SERIES_LIGHT;
    return palette[slot] ?? otherSeriesColor(dark);
}

export function otherSeriesColor(dark: boolean): string {
    return dark ? OTHER_DARK : OTHER_LIGHT;
}

export function unknownSeriesColor(dark: boolean, highContrast = false): string {
    if (highContrast) return UNKNOWN_HIGH_CONTRAST;
    return dark ? UNKNOWN_DARK : UNKNOWN_LIGHT;
}

/** Stroke colour for the subtle diagonal hatch layered over Unknown bird series and segments. */
export function unknownHatchStroke(dark: boolean, highContrast = false): string {
    if (highContrast) return 'rgba(0, 0, 0, 0.34)';
    return dark ? 'rgba(15, 23, 42, 0.26)' : 'rgba(255, 255, 255, 0.22)';
}

/** CSS background-image matching the canvas hatch for the share bar and legend swatches. */
export function unknownHatchGradient(dark: boolean, highContrast = false, swatch = false): string {
    const stripe = unknownHatchStroke(dark, highContrast);
    return swatch
        ? `repeating-linear-gradient(-45deg, transparent 0 2.5px, ${stripe} 2.5px 4px)`
        : `repeating-linear-gradient(-45deg, transparent 0 4px, ${stripe} 4px 5.5px)`;
}

/**
 * Assign colour slots 0..SPECIES_SERIES_SLOTS-1 to the top named species only. Unknown Bird never
 * occupies a slot, so toggling Include Unknown bird leaves every named species' colour unchanged.
 */
export function buildSpeciesSlotMap(rows: readonly NamedSeriesRow[]): Map<string, number> {
    const slots = new Map<string, number>();
    [...rows]
        .filter((row) => !isUnknownBirdSpecies(row.species))
        .sort((a, b) => (b.count || 0) - (a.count || 0))
        .slice(0, SPECIES_SERIES_SLOTS)
        .forEach((row, index) => {
            if (row.scientific_name) slots.set(row.scientific_name, index);
            if (!slots.has(row.species)) slots.set(row.species, index);
        });
    return slots;
}

/** Resolve one colour for a species key across the timeline, composition chart and capture wall. */
export function speciesKeyColor(
    key: string | null | undefined,
    slots: ReadonlyMap<string, number>,
    dark: boolean,
    highContrast = false
): string {
    if (!key) return otherSeriesColor(dark);
    if (isUnknownBirdSpecies(key)) return unknownSeriesColor(dark, highContrast);
    const slot = slots.get(key);
    return slot !== undefined ? speciesSeriesColor(slot, dark) : otherSeriesColor(dark);
}

/**
 * Pick the compare_species list for Captures over time: always the top seven named species in rank
 * order, plus Unknown Bird as its own series when Include Unknown bird is ticked and Unknown Bird
 * is present in the window.
 */
export function selectCompareSpecies(rows: readonly NamedSeriesRow[], includeUnknownBird: boolean): string[] {
    const named = [...rows]
        .filter((item) => !isUnknownBirdSpecies(item.species))
        .sort((a, b) => (b.count || 0) - (a.count || 0))
        .map((item) => item.scientific_name || item.species)
        .filter((name): name is string => Boolean(name))
        .slice(0, SPECIES_SERIES_SLOTS);
    if (!includeUnknownBird) return named;
    const unknown = rows.find((item) => isUnknownBirdSpecies(item.species));
    return unknown ? [...named, unknown.species] : named;
}

/**
 * Build Species composition slices matching Captures over time: up to seven named species, then
 * Unknown Bird (if present in the sorted rows), then Other for named species beyond the seven slots.
 */
export function buildCompositionSlices(rows: readonly CompositionRow[], otherLabel: string): CompositionSlice[] {
    if (!rows.length) return [];
    const named = rows.filter((row) => !isUnknownBirdSpecies(row.species));
    const unknown = rows.find((row) => isUnknownBirdSpecies(row.species));
    const topNamed = named.slice(0, SPECIES_SERIES_SLOTS);
    const restNamed = named.slice(SPECIES_SERIES_SLOTS);
    const slices: CompositionSlice[] = topNamed.map((row) => ({
        key: row.scientific_name || row.species,
        name: row.displayName,
        qualifier: row.scientific_name ?? null,
        value: row.count || 0
    }));
    if (unknown && (unknown.count || 0) > 0) {
        slices.push({
            key: unknown.species,
            name: unknown.displayName,
            qualifier: null,
            value: unknown.count || 0
        });
    }
    const otherCount = restNamed.reduce((sum, row) => sum + (row.count || 0), 0);
    if (otherCount > 0) {
        slices.push({
            key: null,
            name: otherLabel,
            qualifier: null,
            value: otherCount
        });
    }
    return slices;
}
