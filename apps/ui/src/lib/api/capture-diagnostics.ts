import { API_BASE, apiFetchJson, type Guarded } from './core';

export type CaptureDiagnosticKind = 'bird' | 'garden';
export type CaptureDiagnosticStepStatus = 'ok' | 'info' | 'skipped' | 'fallback' | 'veto' | 'error';
export type CaptureDiagnosticStage =
    | 'trigger'
    | 'frigate'
    | 'media'
    | 'crop'
    | 'classification'
    | 'audio'
    | 'video'
    | 'policy'
    | 'storage'
    | 'notification'
    | 'owner_action'
    | 'second_opinion';

export interface CaptureDiagnosticStep {
    id: string;
    timestamp: string;
    stage: CaptureDiagnosticStage;
    title: string;
    status: CaptureDiagnosticStepStatus;
    summary?: string | null;
    duration_ms?: number | null;
    data: Record<string, unknown>;
}

interface CaptureDiagnosticSummary {
    camera: string;
    observed_at: string;
    outcome: string;
    display_name?: string | null;
    scientific_name?: string | null;
    score?: number | null;
    model_id?: string | null;
    provider?: string | null;
    source_kind?: string | null;
    has_snapshot: boolean;
    has_clip: boolean;
    decision_reason?: string | null;
}

export interface CaptureDiagnosticLog {
    schema_version: string;
    generated_at: string;
    app_version: string;
    capture_kind: CaptureDiagnosticKind;
    capture_id: string;
    trace_source: 'recorded' | 'reconstructed' | 'hybrid';
    trace_truncated: boolean;
    summary: CaptureDiagnosticSummary;
    steps: CaptureDiagnosticStep[];
    evidence: Record<string, unknown>;
}

/** What happened to one capture, from Frigate's event to the saved record (owner only). Never cached. */
export function fetchCaptureDiagnosticLog(kind: CaptureDiagnosticKind, captureId: string, signal?: AbortSignal): Guarded<CaptureDiagnosticLog> {
    return apiFetchJson<CaptureDiagnosticLog>(`${API_BASE}/diagnostics/captures/${kind}/${encodeURIComponent(captureId)}`, {
        cache: 'no-store',
        timeoutMs: 15_000,
        signal
    });
}
