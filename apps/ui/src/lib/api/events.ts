import { API_BASE, ApiRequestError, apiFetch, apiFetchJson, fetchWithAbort, handleResponse } from './core';
import type { components, paths } from './generated/openapi';
import type { Detection } from './types';
import type { SecondOpinionStage } from '../utils/second-opinion';

export type { SecondOpinionStage };

export interface FetchEventsOptions {
    limit?: number;
    offset?: number;
    startDate?: string;
    endDate?: string;
    /** An exact UTC instant; outranks `startDate`, for a window no calendar day states. */
    startTime?: string;
    endTime?: string;
    species?: string;
    camera?: string;
    sort?: 'newest' | 'oldest' | 'confidence';
    includeHidden?: boolean;
    onlyHidden?: boolean;
    favoritesOnly?: boolean;
    audioConfirmedOnly?: boolean;
    multipleSpeciesOnly?: boolean;
    /** Owner-only: records an owner named a species for; the server ignores it for visitors. */
    ownerConfirmedOnly?: boolean;
    /** A catalogue taxon: species at or beneath it, from the Explorer search. */
    taxon?: number;
    eventId?: string;
    fields?: 'list' | 'detail' | string;
    requestKey?: string | null;
    signal?: AbortSignal;
}

export async function fetchEvents(options: FetchEventsOptions = {}): Promise<Detection[]> {
    const { limit = 50, offset = 0, startDate, endDate, startTime, endTime, species, camera, sort, includeHidden, onlyHidden, favoritesOnly, audioConfirmedOnly, multipleSpeciesOnly, ownerConfirmedOnly, taxon, eventId, fields, requestKey, signal } = options;
    const params = new URLSearchParams();
    params.set('limit', limit.toString());
    params.set('offset', offset.toString());
    if (startDate) params.set('start_date', startDate);
    if (endDate) params.set('end_date', endDate);
    if (startTime) params.set('start_time', startTime);
    if (endTime) params.set('end_time', endTime);
    if (species) params.set('species', species);
    if (camera) params.set('camera', camera);
    if (sort) params.set('sort', sort);
    if (includeHidden) params.set('include_hidden', 'true');
    if (onlyHidden) params.set('only_hidden', 'true');
    if (favoritesOnly) params.set('favorites', 'true');
    if (audioConfirmedOnly) params.set('audio_confirmed_only', 'true');
    if (multipleSpeciesOnly) params.set('multiple_species_only', 'true');
    if (ownerConfirmedOnly) params.set('owner_confirmed_only', 'true');
    if (taxon) params.set('taxon', String(taxon));
    if (eventId) params.set('event_id', eventId);
    if (fields) params.set('fields', fields);

    const filterKey = [
        'events',
        species || 'all',
        camera || 'all',
        sort || 'newest',
        onlyHidden ? 'only-hidden' : includeHidden ? 'hidden' : 'visible',
        favoritesOnly ? 'favorites' : 'all',
        audioConfirmedOnly ? 'audio' : 'all',
        multipleSpeciesOnly ? 'multi-species' : 'all',
        ownerConfirmedOnly ? 'owner-confirmed' : 'all',
        taxon ? `taxon-${taxon}` : 'all-taxa',
        eventId || 'all-events',
        fields || 'full',
        startDate || 'none',
        endDate || 'none',
        startTime || 'none',
        endTime || 'none',
        String(limit),
        String(offset)
    ].join('-');

    return fetchWithAbort<Detection[]>(requestKey === undefined ? filterKey : requestKey, `${API_BASE}/events?${params.toString()}`, {
        timeoutMs: 15_000,
        signal
    });
}

export type EventClassificationStatusResponse =
    paths['/api/events/{event_id}/classification-status']['get']['response'];

export async function fetchEventClassificationStatus(frigateEventId: string): Promise<EventClassificationStatusResponse> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(frigateEventId)}/classification-status`);
    return handleResponse<EventClassificationStatusResponse>(response);
}

export type EventFilters = paths['/api/events/filters']['get']['response'];
export type EventFilterSpecies = EventFilters['species'][number];

/** The options are every species and camera the viewer may see; their counts follow these filters. */
export interface FetchEventFiltersOptions {
    forceRefresh?: boolean;
    /** What each count counts; captures when not given. */
    unit?: 'visits' | 'captures';
    startDate?: string;
    endDate?: string;
    startTime?: string;
    endTime?: string;
    species?: string;
    taxon?: number;
    camera?: string;
    favoritesOnly?: boolean;
    audioConfirmedOnly?: boolean;
    multipleSpeciesOnly?: boolean;
    ownerConfirmedOnly?: boolean;
    onlyHidden?: boolean;
    signal?: AbortSignal;
}

export async function fetchEventFilters(options: FetchEventFiltersOptions = {}): Promise<EventFilters> {
    const params = new URLSearchParams();
    if (options.forceRefresh) params.set('force_refresh', 'true');
    if (options.unit) params.set('unit', options.unit);
    if (options.startDate) params.set('start_date', options.startDate);
    if (options.endDate) params.set('end_date', options.endDate);
    if (options.startTime) params.set('start_time', options.startTime);
    if (options.endTime) params.set('end_time', options.endTime);
    if (options.species) params.set('species', options.species);
    if (options.taxon) params.set('taxon', String(options.taxon));
    if (options.camera) params.set('camera', options.camera);
    if (options.favoritesOnly) params.set('favorites', 'true');
    if (options.audioConfirmedOnly) params.set('audio_confirmed_only', 'true');
    if (options.multipleSpeciesOnly) params.set('multiple_species_only', 'true');
    if (options.ownerConfirmedOnly) params.set('owner_confirmed_only', 'true');
    if (options.onlyHidden) params.set('only_hidden', 'true');
    const query = params.toString();
    const response = await apiFetch(`${API_BASE}/events/filters${query ? `?${query}` : ''}`, { signal: options.signal });
    return handleResponse<EventFilters>(response);
}

export interface EventsCountOptions {
    startDate?: string;
    endDate?: string;
    startTime?: string;
    endTime?: string;
    species?: string;
    camera?: string;
    includeHidden?: boolean;
    onlyHidden?: boolean;
    favoritesOnly?: boolean;
    audioConfirmedOnly?: boolean;
    multipleSpeciesOnly?: boolean;
    ownerConfirmedOnly?: boolean;
    taxon?: number;
    /** Also count the visits the counted captures belong to, in the same reading. */
    withVisitCount?: boolean;
    requestKey?: string | null;
}

export type EventsCountResponse = paths['/api/events/count']['get']['response'];

export async function fetchEventsCount(options: EventsCountOptions = {}): Promise<EventsCountResponse> {
    const { startDate, endDate, startTime, endTime, species, camera, includeHidden, onlyHidden, favoritesOnly, audioConfirmedOnly, multipleSpeciesOnly, ownerConfirmedOnly, taxon, withVisitCount, requestKey } = options;
    const params = new URLSearchParams();
    if (startDate) params.set('start_date', startDate);
    if (endDate) params.set('end_date', endDate);
    if (startTime) params.set('start_time', startTime);
    if (endTime) params.set('end_time', endTime);
    if (species) params.set('species', species);
    if (camera) params.set('camera', camera);
    if (includeHidden) params.set('include_hidden', 'true');
    if (onlyHidden) params.set('only_hidden', 'true');
    if (favoritesOnly) params.set('favorites', 'true');
    if (audioConfirmedOnly) params.set('audio_confirmed_only', 'true');
    if (multipleSpeciesOnly) params.set('multiple_species_only', 'true');
    if (ownerConfirmedOnly) params.set('owner_confirmed_only', 'true');
    if (taxon) params.set('taxon', String(taxon));
    if (withVisitCount) params.set('with_visit_count', 'true');

    const filterKey = [
        'events-count',
        species || 'all',
        camera || 'all',
        onlyHidden ? 'only-hidden' : includeHidden ? 'hidden' : 'visible',
        favoritesOnly ? 'favorites' : 'all',
        audioConfirmedOnly ? 'audio' : 'all',
        multipleSpeciesOnly ? 'multi-species' : 'all',
        ownerConfirmedOnly ? 'owner-confirmed' : 'all',
        taxon ? `taxon-${taxon}` : 'all-taxa',
        startDate || 'none',
        endDate || 'none',
        startTime || 'none',
        endTime || 'none',
        withVisitCount ? 'with-visits' : 'captures-only'
    ].join('-');
    return fetchWithAbort<EventsCountResponse>(
        requestKey === undefined ? filterKey : requestKey,
        `${API_BASE}/events/count?${params.toString()}`,
        { timeoutMs: 15_000 }
    );
}

export async function deleteDetection(frigateEventId: string): Promise<{ status: string }> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(frigateEventId)}`, {
        method: 'DELETE'
    });
    return handleResponse<{ status: string }>(response);
}

export type BulkDeleteResult = paths['/api/events/bulk/delete']['post']['response'];

export async function bulkDeleteDetections(eventIds: string[]): Promise<BulkDeleteResult> {
    const response = await apiFetch(`${API_BASE}/events/bulk/delete`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ event_ids: eventIds }),
    });
    return handleResponse<BulkDeleteResult>(response);
}

export type HideDetectionResult = paths['/api/events/{event_id}/hide']['post']['response'];

export type FavoriteDetectionResult = paths['/api/events/{event_id}/favorite']['post']['response'];

/**
 * Hides or shows a detection. With `hidden` the server sets that state and changes nothing if the
 * detection already reads that way, so a stale click can never flip it back; without it, it toggles.
 */
export async function hideDetection(frigateEventId: string, hidden?: boolean): Promise<HideDetectionResult> {
    const body: components['schemas']['HideRequest'] | undefined = hidden === undefined ? undefined : { hidden };
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(frigateEventId)}/hide`, {
        method: 'POST',
        ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {})
    });
    return handleResponse<HideDetectionResult>(response);
}

export type ReviewDeferralResult = paths['/api/events/{event_id}/defer-review']['post']['response'];

/** Skip for now: the capture waits at the back of Needs your call, on every device (#1183). Owner only. */
export async function deferReview(frigateEventId: string): Promise<ReviewDeferralResult> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(frigateEventId)}/defer-review`, {
        method: 'POST'
    });
    return handleResponse<ReviewDeferralResult>(response);
}

export type MoveToGardenResult = paths['/api/events/{event_id}/move-to-garden']['post']['response'];

/** Records a declared domestic bird's detection as a Garden animal; the bird record is hidden, not deleted. */
export async function moveDetectionToGarden(frigateEventId: string): Promise<MoveToGardenResult> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(frigateEventId)}/move-to-garden`, {
        method: 'POST'
    });
    return handleResponse<MoveToGardenResult>(response);
}

export async function favoriteDetection(frigateEventId: string): Promise<FavoriteDetectionResult> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(frigateEventId)}/favorite`, {
        method: 'POST'
    });
    return handleResponse<FavoriteDetectionResult>(response);
}

export async function unfavoriteDetection(frigateEventId: string): Promise<FavoriteDetectionResult> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(frigateEventId)}/favorite`, {
        method: 'DELETE'
    });
    return handleResponse<FavoriteDetectionResult>(response);
}

export type ArchiveStatus = paths['/api/events/{event_id}/archive']['get']['response'];

/** What a favourite's archive holds, per asset (#178). Owner only. */
export async function fetchArchiveStatus(frigateEventId: string): Promise<ArchiveStatus> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(frigateEventId)}/archive`);
    return handleResponse<ArchiveStatus>(response);
}

/** Try a failed archive again now. Owner only. */
export async function retryArchive(frigateEventId: string): Promise<ArchiveStatus> {
    const response = await apiFetch(`${API_BASE}/events/${encodeURIComponent(frigateEventId)}/archive/retry`, {
        method: 'POST'
    });
    return handleResponse<ArchiveStatus>(response);
}

export async function fetchHiddenCount(): Promise<paths['/api/events/hidden-count']['get']['response']> {
    const response = await apiFetch(`${API_BASE}/events/hidden-count`);
    return handleResponse<paths['/api/events/hidden-count']['get']['response']>(response);
}

export type ReviewQueueResponse = paths['/api/events/review-queue']['get']['response'];

/** Everything waiting on a person, oldest first and skipped captures last, with the full count. Owner only. */
type ReviewQueueWindow = NonNullable<paths['/api/events/review-queue']['get']['query']['window']>;

/** How long one read of the queue may take, body included, before it fails and can be tried again. */
const REVIEW_QUEUE_TIMEOUT_MS = 30_000;

/** What waits on the owner in `window`: the Dashboard's Today or its last 24 hours. */
export function fetchReviewQueue(options: { limit: number; window?: ReviewQueueWindow; signal?: AbortSignal }): Promise<ReviewQueueResponse> {
    return apiFetchJson<ReviewQueueResponse>(
        `${API_BASE}/events/review-queue?limit=${options.limit}&window=${options.window ?? 'rolling'}`,
        { signal: options.signal, timeoutMs: REVIEW_QUEUE_TIMEOUT_MS }
    );
}

export type SecondOpinionCandidate = components['schemas']['SecondOpinionCandidate'];
export type SecondOpinionResponse = paths['/api/events/{event_id}/second-opinion']['post']['response'] & {
    cold_start?: boolean;
};

const SECOND_OPINION_TIMEOUT_MS = 90_000;

const SECOND_OPINION_STAGES = new Set<SecondOpinionStage>([
    'preparing',
    'loading_model',
    'classifying',
    'comparing'
]);

function isSecondOpinionStage(value: unknown): value is SecondOpinionStage {
    return typeof value === 'string' && SECOND_OPINION_STAGES.has(value as SecondOpinionStage);
}

async function readSecondOpinionStream(
    stream: ReadableStream<Uint8Array>,
    onStage?: (stage: SecondOpinionStage, meta: { warm?: boolean }) => void
): Promise<SecondOpinionResponse> {
    const reader = stream.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let finalResult: SecondOpinionResponse | null = null;

    const processLine = (rawLine: string): void => {
        const line = rawLine.trim();
        if (!line) return;
        let parsed: unknown;
        try {
            parsed = JSON.parse(line);
        } catch {
            return;
        }
        if (typeof parsed !== 'object' || parsed === null) return;
        const frame = parsed as Record<string, unknown>;
        if (frame.type === 'stage' && isSecondOpinionStage(frame.stage)) {
            onStage?.(frame.stage, { warm: typeof frame.warm === 'boolean' ? frame.warm : undefined });
        } else if (frame.type === 'result' && typeof frame.data === 'object' && frame.data !== null) {
            finalResult = frame.data as SecondOpinionResponse;
        } else if (frame.type === 'error') {
            const status = typeof frame.status === 'number' ? frame.status : 503;
            const detail =
                typeof frame.detail === 'string' && frame.detail.trim()
                    ? frame.detail
                    : 'Second opinion failed';
            throw new ApiRequestError(detail, status);
        }
    };

    try {
        while (true) {
            const { done, value } = await reader.read();
            if (done) {
                buffer += decoder.decode();
                break;
            }
            buffer += decoder.decode(value, { stream: true });
            let newlineIndex = buffer.indexOf('\n');
            while (newlineIndex !== -1) {
                const line = buffer.slice(0, newlineIndex);
                buffer = buffer.slice(newlineIndex + 1);
                processLine(line);
                newlineIndex = buffer.indexOf('\n');
            }
        }
        if (buffer.trim()) {
            for (const trailing of buffer.split('\n')) {
                processLine(trailing);
            }
        }
    } catch (err) {
        try {
            await reader.cancel();
        } catch {
            // Stream may already be closed or errored.
        }
        throw err;
    } finally {
        reader.releaseLock();
    }

    if (!finalResult) {
        throw new ApiRequestError('Second opinion stream ended unexpectedly', 502);
    }
    return finalResult;
}

/** Run an on-demand second-opinion bird model on one capture's snapshot without changing the record. Owner only. */
export async function requestSecondOpinion(
    frigateEventId: string,
    options: {
        modelId?: string;
        signal?: AbortSignal;
        onStage?: (stage: SecondOpinionStage, meta: { warm?: boolean }) => void;
    } = {}
): Promise<SecondOpinionResponse> {
    const body = options.modelId ? { model_id: options.modelId } : undefined;
    const response = await apiFetch(
        `${API_BASE}/events/${encodeURIComponent(frigateEventId)}/second-opinion`,
        {
            method: 'POST',
            headers: body
                ? { Accept: 'application/x-ndjson, application/json', 'Content-Type': 'application/json' }
                : { Accept: 'application/x-ndjson, application/json' },
            ...(body ? { body: JSON.stringify(body) } : {}),
            signal: options.signal,
            timeoutMs: SECOND_OPINION_TIMEOUT_MS
        }
    );
    if (!response.ok) {
        return handleResponse<SecondOpinionResponse>(response);
    }
    const contentType = (response.headers.get('content-type') || '').toLowerCase();
    if (contentType.includes('application/x-ndjson') && response.body) {
        return readSecondOpinionStream(response.body, options.onStage);
    }
    return handleResponse<SecondOpinionResponse>(response);
}
