import { API_BASE, apiFetchJson, type Guarded } from './core';
import type { components, paths } from './generated/openapi';

/** The broker session and Frigate's API as the server last measured them (owner only). */
export type ServiceConnections = paths['/api/diagnostics/connections']['get']['response'];

export type DiagnosticsHealthDetail = components['schemas']['DiagnosticsHealthDetailResponse'];
export type MeasuredHealthProblem = components['schemas']['MeasuredHealthProblem'];
export type RecentCaptureDiagnostics = components['schemas']['RecentCaptureDiagnosticsResponse'];
export type RecentCaptureDiagnostic = components['schemas']['RecentCaptureDiagnosticItem'];
export type RecentCaptureKind = RecentCaptureDiagnostic['capture_kind'];
export type SupportSnapshot = components['schemas']['SupportSnapshotResponse'];

/** Bounds every Health read, body included, so a stalled answer never holds the page or its follower. */
const HEALTH_READ_TIMEOUT_MS = 15_000;

/** Every part's live reading, the connections and the problems measured now; never history (owner only). */
export function fetchDiagnosticsHealth(signal?: AbortSignal): Guarded<DiagnosticsHealthDetail> {
    return apiFetchJson<DiagnosticsHealthDetail>(`${API_BASE}/diagnostics/health`, {
        cache: 'no-store',
        timeoutMs: HEALTH_READ_TIMEOUT_MS,
        signal
    });
}

/** The newest bird and Garden captures with how much of their handling was written down (owner only). */
export function fetchRecentCaptureDiagnostics(
    options: { limit?: number; kind?: RecentCaptureKind | null; signal?: AbortSignal } = {}
): Guarded<RecentCaptureDiagnostics> {
    const query = new URLSearchParams({ limit: String(Math.max(1, Math.floor(options.limit ?? 25))) });
    if (options.kind) query.set('kind', options.kind);
    return apiFetchJson<RecentCaptureDiagnostics>(`${API_BASE}/diagnostics/captures/recent?${query}`, {
        cache: 'no-store',
        timeoutMs: HEALTH_READ_TIMEOUT_MS,
        signal: options.signal
    });
}

/** One sanitized JSON document for a support request, built by the server when asked (owner only). */
export function fetchSupportSnapshot(signal?: AbortSignal): Guarded<SupportSnapshot> {
    return apiFetchJson<SupportSnapshot>(`${API_BASE}/diagnostics/snapshot`, {
        cache: 'no-store',
        timeoutMs: 30_000,
        signal
    });
}
