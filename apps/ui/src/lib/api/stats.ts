import { API_BASE, apiFetch, apiFetchJson, handleResponse } from './core';
import type { paths } from './generated/openapi';

export type DailySpeciesSummary = paths['/api/stats/daily-summary']['get']['response']['top_species'][number];
export type DailySummary = paths['/api/stats/daily-summary']['get']['response'];

type DailySummaryWindow = NonNullable<paths['/api/stats/daily-summary']['get']['query']['window']>;

/** How long the day's figures may take, body included, before the desk can try again. */
const DAILY_SUMMARY_TIMEOUT_MS = 30_000;

/** The day's figures for `rolling` (the last 24 hours) or `today` (from the viewer's local midnight). */
export function fetchDailySummary(window: DailySummaryWindow = 'rolling', signal?: AbortSignal): Promise<DailySummary> {
    return apiFetchJson<DailySummary>(`${API_BASE}/stats/daily-summary?window=${window}`, {
        signal,
        timeoutMs: DAILY_SUMMARY_TIMEOUT_MS
    });
}
export type AIUsageResponse = paths['/api/stats/ai/usage']['get']['response'];

export async function fetchAiUsage(span: string = '30d'): Promise<AIUsageResponse> {
    const response = await apiFetch(`${API_BASE}/stats/ai/usage?span=${span}`);
    return handleResponse<AIUsageResponse>(response);
}

export async function clearAiUsage(): Promise<{ status: string; deleted_count: number }> {
    const response = await apiFetch(`${API_BASE}/stats/ai/usage`, {
        method: 'DELETE'
    });
    return handleResponse<{ status: string; deleted_count: number }>(response);
}
