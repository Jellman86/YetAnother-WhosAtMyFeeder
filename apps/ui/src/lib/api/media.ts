import { createSlotGate } from '../utils/concurrency';
import { API_BASE, apiFetch, getHeaders, handleResponse, requestScope, withAuthParams } from './core';
import type { paths } from './generated/openapi';
import { createSharedRead, STATUS_SHARE_MS } from './shared-read';

export function getSnapshotUrl(frigateEvent: string): string {
    return withAuthParams(`${API_BASE}/frigate/${frigateEvent}/snapshot.jpg`);
}

export function getOriginalFrigateSnapshotUrl(frigateEvent: string): string {
    return withAuthParams(`${API_BASE}/frigate/${frigateEvent}/snapshot/original.jpg`);
}

/**
 * `version` is the capture's settled reclassification count: a finished run can save a new
 * photograph behind the same address, and a page that already drew the old one would keep it.
 */
export function getThumbnailUrl(frigateEvent: string, version = 0): string {
    const url = withAuthParams(`${API_BASE}/frigate/${frigateEvent}/thumbnail.jpg`);
    if (version === 0) return url;
    return `${url}${url.includes('?') ? '&' : '?'}v=${version}`;
}

export function getClipUrl(frigateEvent: string): string {
    return withAuthParams(`${API_BASE}/frigate/${encodeURIComponent(frigateEvent)}/clip.mp4`);
}

export function getRecordingClipUrl(frigateEvent: string): string {
    return withAuthParams(`${API_BASE}/frigate/${encodeURIComponent(frigateEvent)}/recording-clip.mp4`);
}

export function getHlsUrl(frigateEvent: string): string {
    return withAuthParams(`${API_BASE}/frigate/${encodeURIComponent(frigateEvent)}/hls/master.m3u8`);
}

export function getRecordingHlsUrl(frigateEvent: string): string {
    return withAuthParams(`${API_BASE}/frigate/${encodeURIComponent(frigateEvent)}/recording-hls/master.m3u8`);
}

const RECORDING_CLIP_READY_HEADER = 'X-YAWAMF-Recording-Clip-Ready';
export const RECORDING_CLIP_STATE_HEADER = 'X-YAWAMF-Recording-Clip-State';
const RECORDING_CLIP_DURATION_HEADER = 'X-YAWAMF-Recording-Clip-Duration';
type RecordingClipState = 'complete' | 'partial';

export type RecordingClipFetchResponse =
    paths['/api/frigate/{event_id}/recording-clip/fetch']['post']['response'];

export interface RecordingClipAvailabilityResponse {
    available: boolean;
    fetched: boolean;
    state: RecordingClipState | null;
    durationSeconds: number | null;
}

export type SnapshotStatusResponse = paths['/api/frigate/{event_id}/snapshot/status']['get']['response'];

export type SnapshotGenerateResponse = paths['/api/frigate/{event_id}/snapshot/hq-bird-crop']['post']['response'];

export type SnapshotCandidate =
    paths['/api/frigate/{event_id}/snapshot/candidates']['get']['response']['candidates'][number];

export type SnapshotCandidateListResponse = paths['/api/frigate/{event_id}/snapshot/candidates']['get']['response'];
export type BirdObservation = NonNullable<SnapshotCandidateListResponse['birds']>[number];
export type BirdScanResponse = paths['/api/frigate/{event_id}/birds/scan']['get']['response'];

export async function fetchBirdScan(eventId: string, candidateId: string, expectedMediaVersion: string, signal?: AbortSignal): Promise<BirdScanResponse> {
    const response = await apiFetch(`${API_BASE}/frigate/${encodeURIComponent(eventId)}/birds/scan?candidate_id=${encodeURIComponent(candidateId)}&expected_media_version=${encodeURIComponent(expectedMediaVersion)}`, {
        signal, cache: 'no-store', timeoutMs: 10_000
    });
    return handleResponse<BirdScanResponse>(response);
}

export async function startBirdScan(eventId: string, candidateId: string, expectedMediaVersion: string, force = false, signal?: AbortSignal): Promise<BirdScanResponse> {
    const response = await apiFetch(`${API_BASE}/frigate/${encodeURIComponent(eventId)}/birds/scan`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, signal, timeoutMs: 10_000,
        body: JSON.stringify({ candidate_id: candidateId, expected_media_version: expectedMediaVersion, force })
    });
    return handleResponse<BirdScanResponse>(response);
}

export type SnapshotApplyResponse = paths['/api/frigate/{event_id}/snapshot/apply']['post']['response'];

export async function fetchLatestCameraSnapshot(camera: string, signal?: AbortSignal): Promise<Blob> {
    const response = await apiFetch(`${API_BASE}/frigate/camera/${encodeURIComponent(camera)}/latest.jpg`, {
        cache: 'no-store',
        signal,
        timeoutMs: 10_000
    });
    if (!response.ok) {
        await handleResponse<never>(response);
        throw new Error(`Failed to load camera snapshot (${response.status})`);
    }
    return response.blob();
}

export type CameraStatusResponse = paths['/api/frigate/cameras/status']['get']['response'];

async function fetchCameraStatuses(signal?: AbortSignal): Promise<CameraStatusResponse> {
    const response = await apiFetch(`${API_BASE}/frigate/cameras/status`, {
        cache: 'no-store',
        signal,
        timeoutMs: 10_000
    });
    return handleResponse<CameraStatusResponse>(response);
}

// The shell's camera list, the Dashboard's camera rows and About's pipeline all show this reading.
const sharedCameraStatuses = createSharedRead(() => fetchCameraStatuses(), { shareForMs: STATUS_SHARE_MS, scope: () => requestScope() });

/** Camera reachability for a view that shows it; views mounting together share one request. */
export function readCameraStatuses(signal?: AbortSignal): Promise<CameraStatusResponse> {
    return sharedCameraStatuses.read(signal);
}

export type VideoShareCreateResponse = paths['/api/video-share']['post']['response'];

export type VideoShareInfoResponse = paths['/api/video-share/{event_id}']['get']['response'];

export type VideoShareLinkItem = paths['/api/video-share/{event_id}/links/{link_id}']['patch']['response'];

export type VideoShareLinkListResponse = paths['/api/video-share/{event_id}/links']['get']['response'];

export async function createVideoShareLink(
    eventId: string,
    options: { expiresInMinutes?: number; watermarkLabel?: string | null } = {}
): Promise<VideoShareCreateResponse> {
    const response = await apiFetch(`${API_BASE}/video-share`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            event_id: eventId,
            expires_in_minutes: options.expiresInMinutes ?? 24 * 60,
            watermark_label: options.watermarkLabel ?? null,
        }),
    });
    return handleResponse<VideoShareCreateResponse>(response);
}

export async function fetchVideoShareInfo(eventId: string, shareToken: string): Promise<VideoShareInfoResponse> {
    const response = await fetch(`${API_BASE}/video-share/${encodeURIComponent(eventId)}?share=${encodeURIComponent(shareToken)}`, {
        headers: getHeaders(),
    });
    return handleResponse<VideoShareInfoResponse>(response);
}

export async function listVideoShareLinks(eventId: string): Promise<VideoShareLinkListResponse> {
    const response = await apiFetch(`${API_BASE}/video-share/${encodeURIComponent(eventId)}/links`);
    return handleResponse<VideoShareLinkListResponse>(response);
}

export async function updateVideoShareLink(
    eventId: string,
    linkId: number,
    updates: { expiresInMinutes?: number; watermarkLabel?: string | null }
): Promise<VideoShareLinkItem> {
    const payload: Record<string, unknown> = {};
    if (typeof updates.expiresInMinutes === 'number') {
        payload.expires_in_minutes = updates.expiresInMinutes;
    }
    if ('watermarkLabel' in updates) {
        payload.watermark_label = updates.watermarkLabel ?? null;
    }

    const response = await apiFetch(`${API_BASE}/video-share/${encodeURIComponent(eventId)}/links/${linkId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    });
    return handleResponse<VideoShareLinkItem>(response);
}

export async function revokeVideoShareLink(
    eventId: string,
    linkId: number
): Promise<paths['/api/video-share/{event_id}/links/{link_id}/revoke']['post']['response']> {
    const response = await apiFetch(`${API_BASE}/video-share/${encodeURIComponent(eventId)}/links/${linkId}/revoke`, {
        method: 'POST',
    });
    return handleResponse<paths['/api/video-share/{event_id}/links/{link_id}/revoke']['post']['response']>(response);
}

// The dashboard and the explorer probe every visit on the page for a clip. Bounded here so
// thirty cards do not become thirty probes in one second; each probe takes a pooled
// database connection on the server for its access check.
const clipProbeGate = createSlotGate(3);

export async function checkRecordingClipAvailable(frigateEvent: string): Promise<RecordingClipAvailabilityResponse> {
    return clipProbeGate.run(async () => {
        try {
            const response = await apiFetch(`${API_BASE}/frigate/${encodeURIComponent(frigateEvent)}/recording-clip.mp4`, {
                method: 'HEAD',
                timeoutMs: 10_000
            });
            const rawState = response.headers.get(RECORDING_CLIP_STATE_HEADER)?.toLowerCase();
            const state: RecordingClipState | null = rawState === 'complete' || rawState === 'partial' ? rawState : null;
            const rawDuration = Number.parseFloat(response.headers.get(RECORDING_CLIP_DURATION_HEADER) ?? '');
            return {
                available: response.ok,
                fetched: state === 'complete' || (
                    state === null && response.headers.get(RECORDING_CLIP_READY_HEADER)?.toLowerCase() === 'cached'
                ),
                state,
                durationSeconds: Number.isFinite(rawDuration) && rawDuration > 0 ? rawDuration : null
            };
        } catch {
            return { available: false, fetched: false, state: null, durationSeconds: null };
        }
    });
}

export async function fetchRecordingClip(frigateEvent: string): Promise<RecordingClipFetchResponse> {
    const response = await apiFetch(`${API_BASE}/frigate/${encodeURIComponent(frigateEvent)}/recording-clip/fetch`, {
        method: 'POST',
        timeoutMs: 60_000
    });
    return handleResponse<RecordingClipFetchResponse>(response);
}

export async function fetchSnapshotStatus(frigateEvent: string): Promise<SnapshotStatusResponse> {
    const response = await apiFetch(`${API_BASE}/frigate/${frigateEvent}/snapshot/status`);
    return handleResponse<SnapshotStatusResponse>(response);
}

export async function generateHighQualityBirdCropSnapshot(frigateEvent: string): Promise<SnapshotGenerateResponse> {
    const response = await apiFetch(`${API_BASE}/frigate/${frigateEvent}/snapshot/hq-bird-crop?regenerate=true`, {
        method: 'POST',
    });
    return handleResponse<SnapshotGenerateResponse>(response);
}

export type SnapshotDismissResponse = paths['/api/frigate/{event_id}/snapshot/candidates/{candidate_id}']['patch']['response'];
export type SnapshotDismissalTarget = NonNullable<SnapshotDismissResponse['changed_dismissals']>[number];

export interface PhotoChoiceChange {
    /** The other framings behind the same thumbnail, removed or restored with it in one step. */
    companionCandidateIds?: string[];
    /** On restore, the pixels each removal was bound to; a later removal of other pixels stays. */
    expectedContentIdentities?: Record<string, string>;
}

export async function dismissSnapshotCandidate(
    frigateEvent: string,
    candidateId: string,
    dismissed: boolean,
    change: PhotoChoiceChange = {}
): Promise<SnapshotDismissResponse> {
    const body: paths['/api/frigate/{event_id}/snapshot/candidates/{candidate_id}']['patch']['requestBody'] = { dismissed };
    if (change.companionCandidateIds?.length) body.companion_candidate_ids = change.companionCandidateIds;
    if (change.expectedContentIdentities) body.expected_content_identities = change.expectedContentIdentities;
    const response = await apiFetch(`${API_BASE}/frigate/${encodeURIComponent(frigateEvent)}/snapshot/candidates/${encodeURIComponent(candidateId)}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
    });
    return withCandidateMediaAuth(await handleResponse<SnapshotDismissResponse>(response));
}

function withCandidateMediaAuth<T extends { candidates: SnapshotCandidate[] }>(body: T): T {
    return {
        ...body,
        candidates: (body.candidates || []).map((candidate) => ({
            ...candidate,
            image_url: candidate.image_url ? withAuthParams(candidate.image_url) : candidate.image_url,
            thumbnail_url: candidate.thumbnail_url ? withAuthParams(candidate.thumbnail_url) : candidate.thumbnail_url
        }))
    };
}

/** How long a capture's photograph choices may take before the review walk-through can move on. */
const SNAPSHOT_CANDIDATES_TIMEOUT_MS = 15_000;

export async function fetchSnapshotCandidates(
    frigateEvent: string,
    signal?: AbortSignal
): Promise<SnapshotCandidateListResponse> {
    const response = await apiFetch(`${API_BASE}/frigate/${frigateEvent}/snapshot/candidates`, {
        signal,
        timeoutMs: SNAPSHOT_CANDIDATES_TIMEOUT_MS
    });
    return withCandidateMediaAuth(await handleResponse<SnapshotCandidateListResponse>(response));
}

export async function updateCountedBird(
    frigateEvent: string,
    birdId: number,
    /** `undo_token` ties a rename to the species pick it goes with, so undoing the pick puts the bird back too. */
    change: { species: string; undo_token?: string } | { is_hidden: boolean }
): Promise<BirdObservation> {
    const response = await apiFetch(`${API_BASE}/frigate/${encodeURIComponent(frigateEvent)}/birds/${birdId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(change)
    });
    return handleResponse<BirdObservation>(response);
}

export async function applySnapshotCandidate(
    frigateEvent: string,
    input: {
        mode: paths['/api/frigate/{event_id}/snapshot/apply']['post']['requestBody']['mode'];
        candidate_id?: string | null;
    }
): Promise<SnapshotApplyResponse> {
    const response = await apiFetch(`${API_BASE}/frigate/${frigateEvent}/snapshot/apply`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(input),
    });
    return handleResponse<SnapshotApplyResponse>(response);
}

export type ReadinessResponse = paths['/ready']['get']['response'];

/**
 * The readiness probe carries the process start time, which is the only uptime
 * source this application has. It answers 503 with the same report while a startup
 * warning stands; the process is running then, so that report is read, not discarded.
 */
export async function fetchReadiness(signal?: AbortSignal): Promise<ReadinessResponse> {
    const response = await apiFetch('/ready', { signal, timeoutMs: 8_000 });
    if (response.status === 503 && response.headers.get('content-type')?.includes('application/json')) {
        return (await response.json()) as ReadinessResponse;
    }
    return handleResponse<ReadinessResponse>(response);
}
