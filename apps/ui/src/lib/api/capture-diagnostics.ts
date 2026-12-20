import { API_BASE, apiFetchJson, type Guarded } from './core';
import type { components } from './generated/openapi';

export type CaptureDiagnosticLog = components['schemas']['CaptureDiagnosticLogResponse'];
export type CaptureDiagnosticStep = components['schemas']['CaptureDiagnosticStep'];
export type CaptureDiagnosticKind = CaptureDiagnosticLog['capture_kind'];
export type CaptureDiagnosticStage = CaptureDiagnosticStep['stage'];
export type CaptureDiagnosticStepStatus = CaptureDiagnosticStep['status'];

/** What happened to one capture, from Frigate's event to the saved record (owner only). Never cached. */
export function fetchCaptureDiagnosticLog(kind: CaptureDiagnosticKind, captureId: string, signal?: AbortSignal): Guarded<CaptureDiagnosticLog> {
    return apiFetchJson<CaptureDiagnosticLog>(`${API_BASE}/diagnostics/captures/${kind}/${encodeURIComponent(captureId)}`, {
        cache: 'no-store',
        timeoutMs: 15_000,
        signal
    });
}
