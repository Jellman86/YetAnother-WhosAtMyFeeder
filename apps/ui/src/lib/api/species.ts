import { toLocalYMD } from '../utils/date-only';
import { API_BASE, apiFetch, handleResponse } from './core';
import { createSlotGate } from '../utils/concurrency';
import type { Detection } from './types';
import type { components, paths } from './generated/openapi';

interface CameraStats {
    camera_name: string;
    count: number;
    percentage: number;
}

export interface SpeciesStats {
    species_name: string;
    scientific_name?: string | null;
    common_name?: string | null;
    total_sightings: number;
    first_seen: string | null;
    last_seen: string | null;
    cameras: CameraStats[];
    hourly_distribution: number[];
    daily_distribution: number[];
    monthly_distribution: number[];
    avg_confidence: number;
    max_confidence: number;
    min_confidence: number;
    recent_sightings: Detection[];
    /** The first day counted, from stored captures or sealed daily totals. */
    history_first_day?: string | null;
    daily_totals?: components['schemas']['DailyTotalsCoverage'];
}

export interface SpeciesInfo {
    title: string;
    description: string | null;
    extract: string | null;
    thumbnail_url: string | null;
    wikipedia_url: string | null;
    source: string | null;
    source_url: string | null;
    summary_source: string | null;
    summary_source_url: string | null;
    scientific_name: string | null;
    conservation_status: string | null;
    taxa_id?: number | null;
    cached_at: string | null;
}

export async function fetchSpeciesStats(speciesName: string): Promise<SpeciesStats> {
    const response = await apiFetch(`${API_BASE}/species/${encodeURIComponent(speciesName)}/stats`);
    return handleResponse<SpeciesStats>(response);
}

// A page of species rows each asks for its info. Bounded here so a leaderboard of
// twenty does not fire twenty requests in one second at a five-connection pool;
// on a live install that burst alone produced a dozen 300 to 650 ms waits.
const speciesInfoGate = createSlotGate(3);

/**
 * Reference information for a species, or with `rank` for the family or order of that scientific
 * name. The scientific name binds the lookup to that taxon, so a name search never lands on the
 * wrong page.
 */
export async function fetchSpeciesInfo(
    speciesName: string,
    signal?: AbortSignal,
    scientificName?: string,
    rank?: 'family' | 'order'
): Promise<SpeciesInfo> {
    // An answer waiting for its language keeps no slot, so a change of language can look up every
    // picture on screen before its words are shown (#1132).
    const language: { shown?: Promise<void> } = {};
    const info = await speciesInfoGate.run(async () => {
        const params = new URLSearchParams(scientificName ? { scientific_name: scientificName } : {});
        if (scientificName && rank) params.set('rank', rank);
        const text = params.toString();
        const query = text ? `?${text}` : '';
        const response = await apiFetch(`${API_BASE}/species/${encodeURIComponent(speciesName)}/info${query}`, {
            signal,
            timeoutMs: 15_000,
            waitForLanguageApart: (shown) => { language.shown = shown; }
        });
        return handleResponse<SpeciesInfo>(response);
    });
    if (language.shown) {
        await language.shown;
        signal?.throwIfAborted();
    }
    return info;
}

export type CommonNameOverride = paths['/api/species/common-name-override']['get']['response'];

export async function fetchCommonNameOverride(scientificName: string): Promise<CommonNameOverride> {
    const params = new URLSearchParams({ scientific_name: scientificName });
    const response = await apiFetch(`${API_BASE}/species/common-name-override?${params.toString()}`);
    return handleResponse<CommonNameOverride>(response);
}

export async function setCommonNameOverride(
    scientificName: string,
    commonName: string
): Promise<CommonNameOverride> {
    const response = await apiFetch(`${API_BASE}/species/common-name-override`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scientific_name: scientificName, common_name: commonName })
    });
    return handleResponse<CommonNameOverride>(response);
}

export async function clearCommonNameOverride(scientificName: string): Promise<CommonNameOverride> {
    const params = new URLSearchParams({ scientific_name: scientificName });
    const response = await apiFetch(`${API_BASE}/species/common-name-override?${params.toString()}`, {
        method: 'DELETE'
    });
    return handleResponse<CommonNameOverride>(response);
}

type SpeciesHold = paths['/api/species/{species_name}/hold-for-review']['get']['response'];

/** Whether new captures of a species wait in Needs your call (#1389). Any name of the species finds it. */
export async function fetchSpeciesHold(speciesName: string): Promise<SpeciesHold> {
    const response = await apiFetch(`${API_BASE}/species/${encodeURIComponent(speciesName)}/hold-for-review`);
    return handleResponse<SpeciesHold>(response);
}

export async function setSpeciesHold(speciesName: string, held: boolean): Promise<SpeciesHold> {
    const response = await apiFetch(`${API_BASE}/species/${encodeURIComponent(speciesName)}/hold-for-review`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ held_for_review: held })
    });
    return handleResponse<SpeciesHold>(response);
}

export type EbirdNearbyResult = paths['/api/ebird/nearby']['get']['response'];
export type EbirdNotableResult = paths['/api/ebird/notable']['get']['response'];
export type EbirdObservation = EbirdNearbyResult['results'][number];

/** Recent sightings of one species; `speciesCode` is the eBird code a report carried, used before the names. */
export async function fetchEbirdNearby(speciesName?: string, scientificName?: string, speciesCode?: string): Promise<EbirdNearbyResult> {
    const params = new URLSearchParams();
    if (speciesName) params.append('species_name', speciesName);
    if (scientificName) params.append('scientific_name', scientificName);
    if (speciesCode) params.append('species_code', speciesCode);
    const response = await apiFetch(`${API_BASE}/ebird/nearby?${params.toString()}`);
    return handleResponse<EbirdNearbyResult>(response);
}

export interface EbirdNotableQuery {
    distKm?: number;
    daysBack?: number;
}

export async function fetchEbirdNotable(query?: EbirdNotableQuery): Promise<EbirdNotableResult> {
    const params = new URLSearchParams();
    if (query?.distKm !== undefined) params.set('dist_km', String(query.distKm));
    if (query?.daysBack !== undefined) params.set('days_back', String(query.daysBack));
    const suffix = params.size > 0 ? `?${params.toString()}` : '';
    const response = await apiFetch(`${API_BASE}/ebird/notable${suffix}`);
    return handleResponse<EbirdNotableResult>(response);
}

export interface EbirdExportRange {
    from?: string;
    to?: string;
}

export async function exportEbirdCsv(range?: EbirdExportRange): Promise<void> {
    const params = new URLSearchParams();
    if (range?.from) {
        params.set('from', range.from);
    }
    if (range?.to) {
        params.set('to', range.to);
    }
    const suffix = params.toString() ? `?${params.toString()}` : '';
    const response = await apiFetch(`${API_BASE}/ebird/export${suffix}`);
    if (!response.ok) {
        throw new Error('Failed to export eBird CSV');
    }
    const blob = await response.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `ebird_export_${toLocalYMD()}.csv`;
    document.body.appendChild(a);
    a.click();
    window.URL.revokeObjectURL(url);
    document.body.removeChild(a);
}

export type SearchResult = paths['/api/species/search']['get']['response'][number];

export async function searchSpecies(
    query: string,
    limit?: number,
    hydrateMissing: boolean = false,
    signal?: AbortSignal
): Promise<SearchResult[]> {
    const params = new URLSearchParams();
    params.set('q', query);
    if (limit !== undefined) {
        params.set('limit', String(limit));
    }
    if (hydrateMissing) {
        params.set('hydrate_missing', 'true');
    }
    const response = await apiFetch(`${API_BASE}/species/search?${params.toString()}`, { signal });
    return handleResponse<SearchResult[]>(response);
}

/**
 * The opening list of every "which species is it?" picker: for an owner, only the species
 * this feeder has recorded, most visits first (#503, #1175). One source, so the review
 * queue and the reclassify pickers always offer the same list. Fifty fits a well-watched
 * garden's whole list, rare visitors included, in a list that scrolls; typing finds the rest.
 */
export async function fetchFeederSpecies(limit: number = 50): Promise<SearchResult[]> {
    return searchSpecies('', limit, true);
}

export type SeasonalityResult = paths['/api/inaturalist/seasonality']['get']['response'];

export interface SpeciesRangeMap {
    status: string;
    taxon_key?: number | null;
    map_tile_url?: string | null;
    source?: string | null;
    source_url?: string | null;
    message?: string | null;
}

export async function fetchSeasonality(taxonId: number, lat?: number, lng?: number): Promise<SeasonalityResult> {
    const params = new URLSearchParams({ taxon_id: String(taxonId) });
    if (lat !== undefined && lng !== undefined) {
        params.set('lat', String(lat));
        params.set('lng', String(lng));
    }
    const response = await apiFetch(`${API_BASE}/inaturalist/seasonality?${params.toString()}`);
    return handleResponse<SeasonalityResult>(response);
}

export async function fetchSpeciesRange(speciesName: string, scientificName?: string): Promise<SpeciesRangeMap> {
    const params = new URLSearchParams();
    if (scientificName) params.set('scientific_name', scientificName);
    const suffix = params.toString() ? `?${params.toString()}` : '';
    const response = await apiFetch(`${API_BASE}/species/${encodeURIComponent(speciesName)}/range${suffix}`);
    return handleResponse<SpeciesRangeMap>(response);
}
