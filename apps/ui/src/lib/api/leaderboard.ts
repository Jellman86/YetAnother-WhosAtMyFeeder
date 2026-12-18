import { API_BASE, apiFetch, apiFetchJson, handleResponse } from './core';
import type { paths } from './generated/openapi';

export type LeaderboardSpan = paths['/api/leaderboard/species']['get']['query']['span'];

export interface LeaderboardDateRange {
    startDate?: string;
    endDate?: string;
}

function appendCustomRange(params: URLSearchParams, span: LeaderboardSpan, range?: LeaderboardDateRange): void {
    if (span !== 'custom' || !range) return;
    if (range.startDate) params.set('start_date', range.startDate);
    if (range.endDate) params.set('end_date', range.endDate);
}

export type LeaderboardSpeciesResponse = paths['/api/leaderboard/species']['get']['response'];

export async function fetchLeaderboardSpecies(
    span: LeaderboardSpan = 'week',
    signal?: AbortSignal,
    range?: LeaderboardDateRange,
    /** With `day`, the exact 24 hours to now, as the Dashboard's other figures count them. */
    rolling = false
): Promise<LeaderboardSpeciesResponse> {
    const params = new URLSearchParams({ span: span ?? 'week' });
    appendCustomRange(params, span, range);
    if (rolling) params.set('rolling', 'true');
    const response = await apiFetch(`${API_BASE}/leaderboard/species?${params.toString()}`, {
        signal,
        timeoutMs: 15_000
    });
    return handleResponse<LeaderboardSpeciesResponse>(response);
}

export type LeaderboardPortraitsResponse = paths['/api/leaderboard/portraits']['get']['response'];
export type LeaderboardPortrait = LeaderboardPortraitsResponse['portraits'][number];

/** This feeder's own photograph of each leading species, the newest stored crop, or none. */
export async function fetchLeaderboardPortraits(
    span: LeaderboardSpan = 'month',
    signal?: AbortSignal,
    limit?: number,
    range?: LeaderboardDateRange
): Promise<LeaderboardPortraitsResponse> {
    const params = new URLSearchParams({ span: span ?? 'month' });
    appendCustomRange(params, span, range);
    if (limit !== undefined) params.set('limit', String(limit));
    const response = await apiFetch(`${API_BASE}/leaderboard/portraits?${params.toString()}`, {
        signal,
        timeoutMs: 15_000
    });
    return handleResponse<LeaderboardPortraitsResponse>(response);
}

export type DetectionsTimelineSpanResponse = paths['/api/stats/detections/timeline']['get']['response'];

export type DetectionsActivityHeatmapResponse = paths['/api/stats/detections/activity-heatmap']['get']['response'];

export async function fetchDetectionsTimelineSpan(
    span: LeaderboardSpan = 'week',
    opts: { includeWeather?: boolean; compareSpecies?: string[]; startDate?: string; endDate?: string; signal?: AbortSignal } = {}
): Promise<DetectionsTimelineSpanResponse> {
    const params = new URLSearchParams();
    params.set('span', span ?? 'week');
    appendCustomRange(params, span, opts);
    if (opts.includeWeather) params.set('include_weather', 'true');
    for (const species of opts.compareSpecies ?? []) {
        if (species) params.append('compare_species', species);
    }
    return apiFetchJson<DetectionsTimelineSpanResponse>(`${API_BASE}/stats/detections/timeline?${params.toString()}`, {
        signal: opts.signal,
        timeoutMs: 15_000
    });
}

export async function fetchDetectionsActivityHeatmapSpan(
    span: LeaderboardSpan = 'week',
    signal?: AbortSignal,
    species?: string | null,
    range?: LeaderboardDateRange
): Promise<DetectionsActivityHeatmapResponse> {
    const params = new URLSearchParams();
    params.set('span', span ?? 'week');
    appendCustomRange(params, span, range);
    if (species) params.set('species', species);
    const response = await apiFetch(`${API_BASE}/stats/detections/activity-heatmap?${params.toString()}`, {
        signal,
        timeoutMs: 15_000
    });
    return handleResponse<DetectionsActivityHeatmapResponse>(response);
}

export type LeaderboardAnalysisResponse = paths['/api/leaderboard/analysis']['get']['response'];

export async function fetchLeaderboardAnalysis(configKey: string): Promise<LeaderboardAnalysisResponse> {
    const response = await apiFetch(`${API_BASE}/leaderboard/analysis?config_key=${encodeURIComponent(configKey)}`);
    if (response.status === 204) {
        return { analysis: '', analysis_timestamp: '' };
    }
    return handleResponse<LeaderboardAnalysisResponse>(response);
}

export async function analyzeLeaderboardGraph(
    payload: paths['/api/leaderboard/analyze']['post']['requestBody']
): Promise<LeaderboardAnalysisResponse> {
    const response = await apiFetch(`${API_BASE}/leaderboard/analyze`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    });
    return handleResponse<LeaderboardAnalysisResponse>(response);
}

export type UptimeWindowResponse = paths['/api/stats/uptime']['get']['response'];

export async function fetchUptimeWindow(
    hours: number = 24,
    signal?: AbortSignal
): Promise<UptimeWindowResponse> {
    const params = new URLSearchParams({ hours: String(hours) });
    const response = await apiFetch(`${API_BASE}/stats/uptime?${params.toString()}`, { signal });
    return handleResponse<UptimeWindowResponse>(response);
}
