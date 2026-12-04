/**
 * Helpers for displaying eBird recent sightings: safe checklist links, honest bird counts,
 * chronological ordering, and grouping multiple checklists at the same place.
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
    /** Newest observation at this place. */
    latest: T;
    /** Every observation at this place, newest first. */
    checklists: T[];
    /** Distinct eBird checklists represented at this place (two taxa on one checklist count as 1). */
    checklistCount: number;
}

export type EbirdTranslator = (
    key: string,
    options?: { values?: Record<string, string | number>; default?: string }
) => string;

const EBIRD_CHECKLIST_ID_PATTERN = /^S[0-9]{1,20}$/;
const DATE_ONLY_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;
const LOCAL_DATETIME_PATTERN = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?$/;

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

interface ParsedTimestamp {
    ms: number | null;
    hasTime: boolean;
    raw: string;
}

function parseObservedTimestamp(value: string | null | undefined): ParsedTimestamp {
    const raw = (value ?? '').trim();
    if (!raw) return { ms: null, hasTime: false, raw: '' };

    const dateOnly = DATE_ONLY_PATTERN.exec(raw);
    if (dateOnly) {
        const ms = Date.UTC(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3]));
        return { ms: Number.isFinite(ms) ? ms : null, hasTime: false, raw };
    }

    const localDt = LOCAL_DATETIME_PATTERN.exec(raw);
    if (localDt) {
        const frac = localDt[7] ? Number(localDt[7].slice(0, 3).padEnd(3, '0')) : 0;
        const ms = Date.UTC(
            Number(localDt[1]),
            Number(localDt[2]) - 1,
            Number(localDt[3]),
            Number(localDt[4]),
            Number(localDt[5]),
            localDt[6] ? Number(localDt[6]) : 0,
            frac
        );
        return { ms: Number.isFinite(ms) ? ms : null, hasTime: true, raw };
    }

    const parsed = Date.parse(raw);
    if (Number.isFinite(parsed)) {
        return { ms: parsed, hasTime: true, raw };
    }
    return { ms: null, hasTime: false, raw };
}

/** Sort eBird observations newest first across ISO, offset, space-separated, date-only, and missing timestamps. */
function compareObservedDesc(a: EbirdSightingLike, b: EbirdSightingLike): number {
    const left = parseObservedTimestamp(a.observed_at);
    const right = parseObservedTimestamp(b.observed_at);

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
    const left = parseObservedTimestamp(a.observed_at);
    const right = parseObservedTimestamp(b.observed_at);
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

function samePlaceForMatch(a: EbirdSightingLike, b: EbirdSightingLike): boolean {
    const locA = trimmedId(a.location_id);
    const locB = trimmedId(b.location_id);
    if (locA && locB) return locA === locB;
    const nameA = normalizedText(a.location_name);
    const nameB = normalizedText(b.location_name);
    if (nameA && nameB) return nameA === nameB;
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

function isUnambiguousCrossSourceMatch(seed: EbirdSightingLike, fresh: EbirdSightingLike): boolean {
    const seedId = trimmedId(seed.checklist_id);
    const freshId = trimmedId(fresh.checklist_id);
    if (seedId && freshId) {
        return seedId === freshId && sameTaxon(seed, fresh);
    }
    // Only reconcile across missing checklist IDs when place, timestamp, taxon, and count all agree.
    if (!samePlaceForMatch(seed, fresh)) return false;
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

function buildNameToUniqueLocationId(items: readonly EbirdSightingLike[]): Map<string, string> {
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
    for (const [name, ids] of candidates.entries()) {
        if (ids.size === 1) {
            unique.set(name, [...ids][0]);
        }
    }
    return unique;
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
    let withoutId = 0;
    for (const entry of entries) {
        const id = trimmedId(entry.checklist_id);
        if (id) {
            ids.add(id);
        } else {
            withoutId += 1;
        }
    }
    return ids.size + withoutId;
}

/**
 * Merge optional Notable nearby checklists (which carry every checklist for a rare bird) with
 * `/api/ebird/nearby` results (which carry fresh review flags and the latest checklist per place),
 * reconciling missing IDs without collapsing distinct ID-less reports, and grouping by place newest first.
 */
export function mergeAndGroupEbirdSightings<T extends EbirdSightingLike>(
    nearby: readonly T[] | null | undefined,
    notable?: readonly T[] | null
): EbirdLocationGroup<T>[] {
    const combined: T[] = dedupeWithinSource(notable);
    const matchedSeedIndices = new Set<number>();

    for (const fresh of dedupeWithinSource(nearby)) {
        const freshExact = exactChecklistKey(fresh);
        let matchIndex = -1;

        if (freshExact !== null) {
            matchIndex = combined.findIndex(
                (seed, idx) => !matchedSeedIndices.has(idx) && exactChecklistKey(seed) === freshExact
            );
        }
        if (matchIndex === -1) {
            matchIndex = combined.findIndex(
                (seed, idx) => !matchedSeedIndices.has(idx) && isUnambiguousCrossSourceMatch(seed, fresh)
            );
        }

        if (matchIndex !== -1) {
            combined[matchIndex] = mergeMatchedObservation(combined[matchIndex], fresh);
            matchedSeedIndices.add(matchIndex);
        } else {
            combined.push(fresh);
        }
    }

    if (combined.length === 0) return [];

    const nameToLocId = buildNameToUniqueLocationId(combined);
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
                checklistCount: 1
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
