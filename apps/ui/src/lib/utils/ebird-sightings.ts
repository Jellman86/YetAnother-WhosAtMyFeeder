/**
 * Helpers for displaying eBird recent sightings: safe checklist links, honest bird counts,
 * and grouping multiple checklists at the same place.
 */

export interface EbirdSightingLike {
    species_code?: string | null;
    common_name?: string | null;
    scientific_name?: string | null;
    observed_at?: string | null;
    location_name?: string | null;
    location_id?: string | null;
    checklist_id?: string | null;
    how_many?: number | null;
    lat?: number | null;
    lng?: number | null;
    obs_valid?: boolean | null;
    obs_reviewed?: boolean | null;
}

export interface EbirdLocationGroup<T extends EbirdSightingLike = EbirdSightingLike> {
    key: string;
    locationName: string;
    lat: number | null;
    lng: number | null;
    /** Newest checklist at this place. */
    latest: T;
    /** Every checklist at this place, newest first. */
    checklists: T[];
}

export type EbirdTranslator = (
    key: string,
    options?: { values?: Record<string, string | number>; default?: string }
) => string;

const EBIRD_CHECKLIST_ID_PATTERN = /^S[0-9]{1,20}$/;

/** Build an eBird checklist URL only when the checklist ID matches eBird's `S<digits>` format. */
export function ebirdChecklistUrl(checklistId: string | null | undefined): string | null {
    if (typeof checklistId !== 'string') return null;
    const cleaned = checklistId.trim();
    if (!EBIRD_CHECKLIST_ID_PATTERN.test(cleaned)) return null;
    return `https://ebird.org/checklist/${cleaned}`;
}

/**
 * Format eBird's `howMany` as a bird count rather than an ambiguous `x1` that reads like a report count.
 * When a birder logged presence without an exact count (`X` on eBird), `howMany` is null.
 */
export function formatEbirdBirdCount(howMany: number | null | undefined, t: EbirdTranslator): string {
    if (typeof howMany === 'number' && Number.isFinite(howMany) && howMany > 0) {
        const count = Math.trunc(howMany);
        return t('species_detail.ebird_bird_count', {
            values: { count },
            default: '{count, plural, one {# bird} other {# birds}}'
        });
    }
    return t('species_detail.ebird_count_present', { default: 'Present' });
}

function normalizedText(value: string | null | undefined): string {
    return (value ?? '').trim().toLowerCase();
}

function locationKeyFor(item: EbirdSightingLike): string {
    const locationId = (item.location_id ?? '').trim();
    if (locationId) return `loc:${locationId}`;
    const name = normalizedText(item.location_name);
    if (name) return `name:${name}`;
    if (typeof item.lat === 'number' && typeof item.lng === 'number') {
        return `geo:${item.lat.toFixed(4)},${item.lng.toFixed(4)}`;
    }
    return `obs:${item.checklist_id ?? ''}:${item.observed_at ?? ''}`;
}

function dedupeKeyFor(item: EbirdSightingLike): string {
    const checklistId = (item.checklist_id ?? '').trim();
    if (checklistId) return `sub:${checklistId}:${normalizedText(item.species_code)}`;
    return [
        locationKeyFor(item),
        (item.observed_at ?? '').trim(),
        normalizedText(item.species_code),
        item.how_many ?? ''
    ].join('|');
}

function compareObservedDesc(a: EbirdSightingLike, b: EbirdSightingLike): number {
    const left = (a.observed_at ?? '').trim();
    const right = (b.observed_at ?? '').trim();
    if (left === right) return 0;
    if (!left) return 1;
    if (!right) return -1;
    return right.localeCompare(left);
}

/**
 * Merge optional Notable nearby checklists (which carry every checklist for a rare bird) with
 * `/api/ebird/nearby` results (which carry the latest checklist per place), deduplicating by
 * checklist ID and grouping checklists by place, newest first.
 */
export function mergeAndGroupEbirdSightings<T extends EbirdSightingLike>(
    nearby: readonly T[] | null | undefined,
    notable?: readonly T[] | null
): EbirdLocationGroup<T>[] {
    const combined: T[] = [];
    const seen = new Set<string>();

    for (const source of [notable, nearby]) {
        if (!source) continue;
        for (const item of source) {
            const key = dedupeKeyFor(item);
            if (seen.has(key)) continue;
            seen.add(key);
            combined.push(item);
        }
    }

    if (combined.length === 0) return [];

    const groups = new Map<string, EbirdLocationGroup<T>>();
    for (const item of combined) {
        const key = locationKeyFor(item);
        const existing = groups.get(key);
        const locationName = (item.location_name ?? '').trim();
        if (!existing) {
            groups.set(key, {
                key,
                locationName,
                lat: typeof item.lat === 'number' ? item.lat : null,
                lng: typeof item.lng === 'number' ? item.lng : null,
                latest: item,
                checklists: [item]
            });
            continue;
        }
        existing.checklists.push(item);
        if (!existing.locationName && locationName) existing.locationName = locationName;
        if (existing.lat === null && typeof item.lat === 'number') existing.lat = item.lat;
        if (existing.lng === null && typeof item.lng === 'number') existing.lng = item.lng;
    }

    const ordered = [...groups.values()];
    for (const group of ordered) {
        group.checklists.sort(compareObservedDesc);
        group.latest = group.checklists[0];
    }
    ordered.sort((a, b) => compareObservedDesc(a.latest, b.latest));
    return ordered;
}
