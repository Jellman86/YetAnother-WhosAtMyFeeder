/**
 * Helpers for displaying eBird recent sightings: safe checklist links, honest bird counts,
 * chronological ordering, and grouping multiple checklists at the same place.
 */

import { parseTimestampString } from './timestamp';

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
    /** Newest observation at this place. */
    latest: T;
    /** Every observation at this place, newest first. */
    checklists: T[];
    /** Distinct known eBird checklist IDs represented at this place (two taxa on one checklist count as 1; ID-less reports do not inflate this). */
    checklistCount: number;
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
    if (typeof howMany === 'number' && Number.isFinite(howMany)) {
        const count = Math.trunc(howMany);
        if (count >= 1) {
            return t('species_detail.ebird_bird_count', {
                values: { count },
                default: '{count, plural, one {# bird} other {# birds}}'
            });
        }
    }
    return t('species_detail.ebird_count_present', { default: 'Present' });
}

/**
 * Label a multi-report place honestly: only say "N checklists" when every report at that place
 * carries a known checklist ID and more than one distinct checklist is represented.
 */
export function formatEbirdGroupCountLabel(group: EbirdLocationGroup, t: EbirdTranslator): string {
    const allHaveChecklistId =
        group.checklists.length > 0 && group.checklists.every((entry) => Boolean(trimmedId(entry.checklist_id)));
    if (allHaveChecklistId && group.checklistCount > 1) {
        return t('species_detail.ebird_checklists_count', {
            values: { count: group.checklistCount },
            default: '{count, plural, one {# checklist} other {# checklists}}'
        });
    }
    return t('dashboard.notable_nearby.reports', {
        values: { count: group.checklists.length },
        default: '{count, plural, one {# report} other {# reports}}'
    });
}

/** Count places that carry real location metadata (location ID, name, or coordinates). */
export function countKnownEbirdPlaces(groups: readonly EbirdLocationGroup[]): number {
    return groups.filter((group) => !group.key.startsWith('obs:')).length;
}

/** Stable, unique Svelte each-block key for an observation row inside a place disclosure. */
export function ebirdObservationRowKey(entry: EbirdSightingLike, groupKey: string, index: number): string {
    const checklistId = (entry.checklist_id ?? '').trim();
    const speciesCode = (entry.species_code ?? '').trim().toLowerCase();
    return `${groupKey}|${checklistId}|${speciesCode}|${index}`;
}

function normalizedText(value: string | null | undefined): string {
    return (value ?? '').trim().toLowerCase();
}

function trimmedId(value: string | null | undefined): string {
    return (value ?? '').trim();
}

/** Sort eBird observations newest first across ISO, offset, space-separated, date-only, and missing timestamps. */
function compareObservedDesc(a: EbirdSightingLike, b: EbirdSightingLike): number {
    const left = parseTimestampString(a.observed_at);
    const right = parseTimestampString(b.observed_at);

    if (left.ms !== null && right.ms !== null) {
        if (left.ms !== right.ms) return right.ms - left.ms;
        if (left.hasTime !== right.hasTime) return left.hasTime ? -1 : 1;
        return 0;
    }
    if (left.ms !== null) return -1;
    if (right.ms !== null) return 1;
    if (left.raw === right.raw) return 0;
    if (!left.raw) return 1;
    if (!right.raw) return -1;
    return right.raw.localeCompare(left.raw);
}

function exactChecklistKey(item: EbirdSightingLike): string | null {
    const checklistId = trimmedId(item.checklist_id);
    if (!checklistId) return null;
    const taxon = normalizedText(item.species_code) || normalizedText(item.common_name) || normalizedText(item.scientific_name);
    return `sub:${checklistId}:${taxon}`;
}

function sameTimestamp(a: EbirdSightingLike, b: EbirdSightingLike): boolean {
    const left = parseTimestampString(a.observed_at);
    const right = parseTimestampString(b.observed_at);
    if (left.ms !== null && right.ms !== null) {
        return left.ms === right.ms && left.hasTime === right.hasTime;
    }
    return left.raw === right.raw;
}

function sameTaxon(a: EbirdSightingLike, b: EbirdSightingLike): boolean {
    const codeA = normalizedText(a.species_code);
    const codeB = normalizedText(b.species_code);
    if (codeA && codeB) return codeA === codeB;
    const nameA = normalizedText(a.common_name) || normalizedText(a.scientific_name);
    const nameB = normalizedText(b.common_name) || normalizedText(b.scientific_name);
    if (nameA && nameB) return nameA === nameB;
    return !codeA && !codeB && !nameA && !nameB;
}

function samePlaceForMatch(
    a: EbirdSightingLike,
    b: EbirdSightingLike,
    ambiguousLocationNames: ReadonlySet<string>
): boolean {
    const locA = trimmedId(a.location_id);
    const locB = trimmedId(b.location_id);
    if (locA && locB) return locA === locB;
    const nameA = normalizedText(a.location_name);
    const nameB = normalizedText(b.location_name);
    if (nameA && nameB) {
        if (nameA !== nameB) return false;
        // When two distinct location IDs share a name, a name-only report cannot safely claim either one.
        if ((locA || locB) && ambiguousLocationNames.has(nameA)) {
            return false;
        }
        return true;
    }
    if (
        typeof a.lat === 'number' &&
        typeof a.lng === 'number' &&
        typeof b.lat === 'number' &&
        typeof b.lng === 'number'
    ) {
        return a.lat.toFixed(4) === b.lat.toFixed(4) && a.lng.toFixed(4) === b.lng.toFixed(4);
    }
    return false;
}

function isUnambiguousCrossSourceMatch(
    seed: EbirdSightingLike,
    fresh: EbirdSightingLike,
    ambiguousLocationNames: ReadonlySet<string>
): boolean {
    const seedId = trimmedId(seed.checklist_id);
    const freshId = trimmedId(fresh.checklist_id);
    // Exact ID matches are handled in pass 1; distinct known IDs never merge.
    if (seedId && freshId) return false;
    // Never merge two ID-less rows with each other.
    if (!seedId && !freshId) return false;

    // Only reconcile one missing checklist ID when place, timestamp, taxon, and count all agree.
    if (!samePlaceForMatch(seed, fresh, ambiguousLocationNames)) return false;
    if (!sameTimestamp(seed, fresh)) return false;
    if (!sameTaxon(seed, fresh)) return false;
    const countA = typeof seed.how_many === 'number' && Number.isFinite(seed.how_many) ? Math.trunc(seed.how_many) : null;
    const countB = typeof fresh.how_many === 'number' && Number.isFinite(fresh.how_many) ? Math.trunc(fresh.how_many) : null;
    if (countA !== null && countB !== null && countA !== countB) return false;
    return true;
}

/** Prefer fresh `/nearby` fields (including updated review decisions) while keeping seed-only metadata. */
function mergeMatchedObservation<T extends EbirdSightingLike>(seed: T, fresh: T): T {
    const merged: Record<string, unknown> = { ...(seed as unknown as Record<string, unknown>) };
    for (const [key, value] of Object.entries(fresh as unknown as Record<string, unknown>)) {
        if (value === undefined || value === null) continue;
        if (typeof value === 'string' && value.trim() === '') continue;
        merged[key] = value;
    }
    if (typeof fresh.obs_valid === 'boolean') merged.obs_valid = fresh.obs_valid;
    if (typeof fresh.obs_reviewed === 'boolean') merged.obs_reviewed = fresh.obs_reviewed;
    return merged as T;
}

function dedupeWithinSource<T extends EbirdSightingLike>(source: readonly T[] | null | undefined): T[] {
    if (!source) return [];
    const result: T[] = [];
    const seenExact = new Map<string, number>();
    for (const item of source) {
        const key = exactChecklistKey(item);
        if (key !== null) {
            const existingIndex = seenExact.get(key);
            if (existingIndex !== undefined) {
                result[existingIndex] = mergeMatchedObservation(result[existingIndex], item);
                continue;
            }
            seenExact.set(key, result.length);
        }
        result.push(item);
    }
    return result;
}

function buildLocationNameIndex(items: readonly EbirdSightingLike[]): {
    unique: Map<string, string>;
    ambiguous: Set<string>;
} {
    const candidates = new Map<string, Set<string>>();
    for (const item of items) {
        const name = normalizedText(item.location_name);
        const locId = trimmedId(item.location_id);
        if (!name || !locId) continue;
        let set = candidates.get(name);
        if (!set) {
            set = new Set<string>();
            candidates.set(name, set);
        }
        set.add(locId);
    }
    const unique = new Map<string, string>();
    const ambiguous = new Set<string>();
    for (const [name, ids] of candidates.entries()) {
        if (ids.size === 1) {
            unique.set(name, [...ids][0]);
        } else if (ids.size > 1) {
            ambiguous.add(name);
        }
    }
    return { unique, ambiguous };
}

function locationKeyFor(item: EbirdSightingLike, nameToLocId: Map<string, string>, fallbackIndex: number): string {
    const locationId = trimmedId(item.location_id);
    if (locationId) return `loc:${locationId}`;
    const name = normalizedText(item.location_name);
    if (name) {
        const inferredId = nameToLocId.get(name);
        if (inferredId) return `loc:${inferredId}`;
        return `name:${name}`;
    }
    if (typeof item.lat === 'number' && typeof item.lng === 'number') {
        return `geo:${item.lat.toFixed(4)},${item.lng.toFixed(4)}`;
    }
    return `obs:${trimmedId(item.checklist_id)}:${(item.observed_at ?? '').trim()}:${fallbackIndex}`;
}

function countDistinctChecklists(entries: readonly EbirdSightingLike[]): number {
    const ids = new Set<string>();
    for (const entry of entries) {
        const id = trimmedId(entry.checklist_id);
        if (id) {
            ids.add(id);
        }
    }
    return ids.size;
}

/**
 * Merge optional Notable nearby checklists (which carry every checklist for a rare bird) with
 * `/api/ebird/nearby` results (which carry fresh review flags and the latest checklist per place),
 * matching exact checklist IDs first, never collapsing ID-less rows with each other, and grouping by place newest first.
 */
export function mergeAndGroupEbirdSightings<T extends EbirdSightingLike>(
    nearby: readonly T[] | null | undefined,
    notable?: readonly T[] | null
): EbirdLocationGroup<T>[] {
    const seeds: T[] = dedupeWithinSource(notable);
    const freshItems: T[] = dedupeWithinSource(nearby);
    const matchedSeedIndices = new Set<number>();
    const matchedFreshIndices = new Set<number>();

    // Pass 1: exact checklist ID + taxon matches always claim their seed before any ID-less reconciliation.
    for (const [freshIdx, fresh] of freshItems.entries()) {
        const freshExact = exactChecklistKey(fresh);
        if (freshExact === null) continue;
        const seedIdx = seeds.findIndex(
            (seed, idx) => !matchedSeedIndices.has(idx) && exactChecklistKey(seed) === freshExact
        );
        if (seedIdx !== -1) {
            seeds[seedIdx] = mergeMatchedObservation(seeds[seedIdx], fresh);
            matchedSeedIndices.add(seedIdx);
            matchedFreshIndices.add(freshIdx);
        }
    }

    // Pass 2: reconcile missing checklist IDs across sources only when one side carries an ID and the match is unambiguous.
    const { ambiguous: ambiguousLocationNames } = buildLocationNameIndex([...seeds, ...freshItems]);
    for (const [freshIdx, fresh] of freshItems.entries()) {
        if (matchedFreshIndices.has(freshIdx)) continue;
        const candidates: number[] = [];
        for (const [seedIdx, seed] of seeds.entries()) {
            if (matchedSeedIndices.has(seedIdx)) continue;
            if (isUnambiguousCrossSourceMatch(seed, fresh, ambiguousLocationNames)) {
                candidates.push(seedIdx);
            }
        }
        if (candidates.length === 1) {
            const targetIdx = candidates[0];
            seeds[targetIdx] = mergeMatchedObservation(seeds[targetIdx], fresh);
            matchedSeedIndices.add(targetIdx);
            matchedFreshIndices.add(freshIdx);
        } else if (candidates.length > 1) {
            const allSeedsIdless = candidates.every((idx) => !trimmedId(seeds[idx].checklist_id));
            const distinctSeedLocs = new Set(candidates.map((idx) => trimmedId(seeds[idx].location_id)));
            if (allSeedsIdless && distinctSeedLocs.size <= 1) {
                const targetIdx = candidates[0];
                seeds[targetIdx] = mergeMatchedObservation(seeds[targetIdx], fresh);
                matchedSeedIndices.add(targetIdx);
                matchedFreshIndices.add(freshIdx);
            }
        }
    }

    const combined: T[] = [...seeds, ...freshItems.filter((_, idx) => !matchedFreshIndices.has(idx))];
    if (combined.length === 0) return [];

    const { unique: nameToLocId } = buildLocationNameIndex(combined);
    const groups = new Map<string, EbirdLocationGroup<T>>();
    for (const [index, item] of combined.entries()) {
        const key = locationKeyFor(item, nameToLocId, index);
        const existing = groups.get(key);
        const locationName = (item.location_name ?? '').trim();
        if (!existing) {
            groups.set(key, {
                key,
                locationName,
                lat: typeof item.lat === 'number' && Number.isFinite(item.lat) ? item.lat : null,
                lng: typeof item.lng === 'number' && Number.isFinite(item.lng) ? item.lng : null,
                latest: item,
                checklists: [item],
                checklistCount: 0
            });
            continue;
        }
        existing.checklists.push(item);
        if (!existing.locationName && locationName) existing.locationName = locationName;
        if (existing.lat === null && typeof item.lat === 'number' && Number.isFinite(item.lat)) existing.lat = item.lat;
        if (existing.lng === null && typeof item.lng === 'number' && Number.isFinite(item.lng)) existing.lng = item.lng;
    }

    const ordered = [...groups.values()];
    for (const group of ordered) {
        group.checklists.sort(compareObservedDesc);
        group.latest = group.checklists[0];
        group.checklistCount = countDistinctChecklists(group.checklists);
    }
    ordered.sort((a, b) => compareObservedDesc(a.latest, b.latest));
    return ordered;
}
