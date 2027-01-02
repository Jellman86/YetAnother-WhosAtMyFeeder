import { API_BASE, apiFetch, handleResponse } from './core';
import type { components } from './generated/openapi';

export type Taxon = components['schemas']['TaxonResponse'];
type TaxonLineage = components['schemas']['TaxonLineageResponse'];
type TaxonChildren = components['schemas']['TaxonChildrenResponse'];
export type TaxonSearchHit = components['schemas']['TaxonSearchHitResponse'];
export type TaxonSearchResponse = components['schemas']['TaxonSearchResponse'];
export type TaxonFacts = components['schemas']['TaxonFactsItem'];
export type TaxonFactsPage = components['schemas']['TaxonFactsResponse'];
export type TaxonPhoto = components['schemas']['TaxonPhotoResponse'];
export type TaxonOtherName = components['schemas']['TaxonOtherNameResponse'];
export type TaxonNames = components['schemas']['TaxonNamesResponse'];
export type TaxonVisitor = components['schemas']['TaxonVisitorResponse'];
export type TaxonVisitors = components['schemas']['TaxonVisitorsResponse'];

export interface SpeciesLineageOptions {
    rank?: string | null;
    kingdom?: string | null;
    signal?: AbortSignal;
}

/** Where a species or coarser-rank taxon sits, by scientific name, root first. */
export async function fetchSpeciesLineage(
    scientificName: string,
    signalOrOptions?: AbortSignal | SpeciesLineageOptions
): Promise<TaxonLineage> {
    const options: SpeciesLineageOptions =
        signalOrOptions instanceof AbortSignal ? { signal: signalOrOptions } : (signalOrOptions ?? {});
    const params = new URLSearchParams({ scientific_name: scientificName });
    const rank = options.rank?.trim().toLowerCase();
    if (rank && rank !== 'species') {
        params.set('rank', rank);
        if (options.kingdom?.trim()) params.set('kingdom', options.kingdom.trim());
    }
    const response = await apiFetch(`${API_BASE}/taxonomy/lineage?${params.toString()}`, {
        signal: options.signal,
        timeoutMs: 15_000
    });
    return handleResponse<TaxonLineage>(response);
}

export interface TaxonSearchOptions {
    rootId?: number | null;
    limit?: number;
    signal?: AbortSignal;
}

/** Search the family tree by common name, scientific name, or synonym. */
export async function fetchTaxonSearch(query: string, options: TaxonSearchOptions = {}): Promise<TaxonSearchResponse> {
    const params = new URLSearchParams({ q: query });
    if (options.rootId != null) params.set('root_id', String(options.rootId));
    if (options.limit != null) params.set('limit', String(options.limit));
    const response = await apiFetch(`${API_BASE}/taxonomy/search?${params.toString()}`, {
        signal: options.signal,
        timeoutMs: 15_000
    });
    return handleResponse<TaxonSearchResponse>(response);
}

/** Where a taxon sits, root first; the last entry is the taxon itself. */
export async function fetchTaxonLineage(taxonId: number, signal?: AbortSignal): Promise<TaxonLineage> {
    const response = await apiFetch(`${API_BASE}/taxonomy/${encodeURIComponent(String(taxonId))}/lineage`, {
        signal,
        timeoutMs: 15_000
    });
    return handleResponse<TaxonLineage>(response);
}

/** The taxa directly beneath one, in the source's order. */
export async function fetchTaxonChildren(taxonId: number, signal?: AbortSignal): Promise<TaxonChildren> {
    const response = await apiFetch(`${API_BASE}/taxonomy/${encodeURIComponent(String(taxonId))}/children`, {
        signal,
        timeoutMs: 15_000
    });
    return handleResponse<TaxonChildren>(response);
}

/** Every taxon at or above a species recorded here, with what was recorded: the whole tree in one read. */
export async function fetchTaxonVisitors(signal?: AbortSignal): Promise<TaxonVisitors> {
    // The first read of a long history builds the summary every later one reuses.
    const response = await apiFetch(`${API_BASE}/taxonomy/visitors`, { signal, timeoutMs: 30_000 });
    return handleResponse<TaxonVisitors>(response);
}

/** Everything the catalogue holds beneath one group, recorded here or not. A very large group is refused. */
export async function fetchTaxaBeneath(taxonId: number, signal?: AbortSignal): Promise<Taxon[]> {
    const response = await apiFetch(`${API_BASE}/taxonomy/${encodeURIComponent(String(taxonId))}/beneath`, {
        signal,
        timeoutMs: 15_000
    });
    const beneath = await handleResponse<components['schemas']['TaxonBeneathResponse']>(response);
    return beneath.taxa;
}

/** What this install recorded of each taxon, one open level of the tree in one request. */
export async function fetchTaxonFacts(taxonIds: readonly number[], signal?: AbortSignal): Promise<TaxonFactsPage> {
    const params = new URLSearchParams(taxonIds.map((id) => ['ids', String(id)]));
    const response = await apiFetch(`${API_BASE}/taxonomy/facts?${params.toString()}`, { signal, timeoutMs: 15_000 });
    return handleResponse<TaxonFactsPage>(response);
}

/** A taxon's common names in the catalogue's other languages. */
export async function fetchTaxonNames(taxonId: number, signal?: AbortSignal): Promise<TaxonNames> {
    const response = await apiFetch(`${API_BASE}/taxonomy/${encodeURIComponent(String(taxonId))}/names`, {
        signal,
        timeoutMs: 15_000
    });
    return handleResponse<TaxonNames>(response);
}
