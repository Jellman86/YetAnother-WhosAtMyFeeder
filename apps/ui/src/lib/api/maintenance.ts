import { API_BASE, apiFetch, handleResponse, requestScope } from './core';
import type { components, paths } from './generated/openapi';
import { createSharedRead, STATUS_SHARE_MS } from './shared-read';
import { ResetCountChanged } from '../settings/reset-history';

export type CacheStats = paths['/api/cache/stats']['get']['response'];

export type CacheCleanupResult = paths['/api/cache/cleanup']['post']['response'];

export type MaintenanceStats = paths['/api/maintenance/stats']['get']['response'];

export type CleanupResult = paths['/api/maintenance/cleanup']['post']['response'];

export type PurgeMissingMediaResult = paths['/api/maintenance/purge-missing-media']['post']['response'];

export type AnalyzeUnknownsResult = paths['/api/maintenance/analyze-unknowns']['post']['response'];

export type AnalysisStatus = paths['/api/maintenance/analysis/status']['get']['response'];

export interface ResetDatabaseResult {
    status: string;
    message: string;
    deleted_count: number;
    cache_stats: CacheStats;
}

export type ClearFeedbackResult = paths['/api/maintenance/feedback/clear']['delete']['response'];
export type FeedbackClearSource = NonNullable<paths['/api/maintenance/feedback/clear']['delete']['query']['source']>;

export type TaxonomySyncStatus = paths['/api/maintenance/taxonomy/status']['get']['response'];

export type TimezoneRepairPreview = paths['/api/maintenance/timezone-repair/preview']['get']['response'];

export type TimezoneRepairApplyResult = paths['/api/maintenance/timezone-repair/apply']['post']['response'];

export type MaintenanceLastRun = components['schemas']['MaintenanceLastRun'];

/** When each Maintenance job last ran and what it found; a job with no entry has no recorded run. */
export async function fetchMaintenanceLastRuns(): Promise<MaintenanceLastRun[]> {
    const response = await apiFetch(`${API_BASE}/maintenance/last-runs`);
    const body = await handleResponse<Partial<components['schemas']['MaintenanceLastRunsResponse']> | null>(response);
    return body?.runs ?? [];
}

/** With `previewRetentionDays`, the stats also count what that window would delete. Read-only. */
export async function fetchMaintenanceStats(previewRetentionDays?: number): Promise<MaintenanceStats> {
    const query = previewRetentionDays === undefined ? '' : `?retention_days=${encodeURIComponent(previewRetentionDays)}`;
    const response = await apiFetch(`${API_BASE}/maintenance/stats${query}`);
    return handleResponse<MaintenanceStats>(response);
}

export async function runCleanup(): Promise<CleanupResult> {
    const response = await apiFetch(`${API_BASE}/maintenance/cleanup`, { method: 'POST' });
    return handleResponse<CleanupResult>(response);
}

export async function clearAllFavorites(): Promise<CleanupResult> {
    const response = await apiFetch(`${API_BASE}/maintenance/favorites/clear`, { method: 'POST' });
    return handleResponse<CleanupResult>(response);
}

export async function purgeMissingMedia(): Promise<PurgeMissingMediaResult> {
    const response = await apiFetch(`${API_BASE}/maintenance/purge-missing-media`, { method: 'POST' });
    return handleResponse<PurgeMissingMediaResult>(response);
}

export async function analyzeUnknowns(): Promise<AnalyzeUnknownsResult> {
    const response = await apiFetch(`${API_BASE}/maintenance/analyze-unknowns`, { method: 'POST' });
    return handleResponse<AnalyzeUnknownsResult>(response);
}

export async function fetchAnalysisStatus(): Promise<AnalysisStatus> {
    const response = await apiFetch(`${API_BASE}/maintenance/analysis/status`, {
        cache: 'no-store',
        timeoutMs: 10_000
    });
    return handleResponse<AnalysisStatus>(response);
}

// The shell's queue reading and the Notifications banner both read this as a page opens.
const sharedAnalysisStatus = createSharedRead(fetchAnalysisStatus, { shareForMs: STATUS_SHARE_MS, scope: () => requestScope() });

/** The analysis queue as it stands; readers asking at the same moment share one request. */
export function readAnalysisStatus(): Promise<AnalysisStatus> {
    return sharedAnalysisStatus.read();
}

/** The owner changed the queue: the next reader asks the server. */
export function invalidateAnalysisStatus(): void {
    sharedAnalysisStatus.invalidate();
}

export async function resetVideoCircuit(): Promise<{ status: string; message: string }> {
    const response = await apiFetch(`${API_BASE}/maintenance/video-classification/reset-circuit`, { method: 'POST' });
    return handleResponse<{ status: string; message: string }>(response);
}

export type ResetPreview = paths['/api/backfill/reset/preview']['get']['response'];

/** How many detections a reset would delete now: every row, hidden ones included. */
export async function fetchResetPreview(): Promise<ResetPreview> {
    const response = await apiFetch(`${API_BASE}/backfill/reset/preview`);
    return handleResponse<ResetPreview>(response);
}

/**
 * Deletes all history. With `expectedCount` the server deletes only if that is still the number of
 * detections; otherwise it refuses, and this throws `ResetCountChanged` with the count it reported.
 */
export async function resetDatabase(expectedCount: number | null = null): Promise<ResetDatabaseResult> {
    const query = expectedCount === null ? '' : `?expected_count=${encodeURIComponent(expectedCount)}`;
    const response = await apiFetch(`${API_BASE}/backfill/reset${query}`, { method: 'DELETE' });
    if (response.status === 409) {
        const refusal: unknown = await response.clone().json().catch(() => null);
        const count = resetCountFromRefusal(refusal);
        if (count !== null) throw new ResetCountChanged(count);
    }
    return handleResponse<ResetDatabaseResult>(response);
}

function resetCountFromRefusal(body: unknown): number | null {
    if (!body || typeof body !== 'object' || !('detail' in body)) return null;
    const detail = body.detail;
    if (!detail || typeof detail !== 'object' || !('code' in detail) || detail.code !== 'reset_count_changed') return null;
    return 'detection_count' in detail && typeof detail.detection_count === 'number' ? detail.detection_count : null;
}

export async function clearClassificationFeedback(source: FeedbackClearSource = 'all'): Promise<ClearFeedbackResult> {
    const query = source === 'all' ? '' : `?source=${encodeURIComponent(source)}`;
    const response = await apiFetch(`${API_BASE}/maintenance/feedback/clear${query}`, { method: 'DELETE' });
    return handleResponse<ClearFeedbackResult>(response);
}

let cacheStatsRequest: Promise<CacheStats> | null = null;
let pendingCacheMeasurementId: string | null = null;

export function fetchCacheStats(): Promise<CacheStats> {
    if (cacheStatsRequest === null) {
        cacheStatsRequest = collectCacheStats().finally(() => { cacheStatsRequest = null; });
    }
    return cacheStatsRequest;
}

async function collectCacheStats(): Promise<CacheStats> {
    const deadline = Date.now() + 10 * 60_000;
    let restarted = false;
    while (Date.now() < deadline) {
        const query = pendingCacheMeasurementId === null ? '' : `?measurement_id=${encodeURIComponent(pendingCacheMeasurementId)}`;
        const response = await apiFetch(`${API_BASE}/cache/measurement${query}`, { timeoutMs: 10_000, cache: 'no-store' });
        if (response.status === 404 && pendingCacheMeasurementId !== null && !restarted) {
            pendingCacheMeasurementId = null;
            restarted = true;
            continue;
        }
        const measurement = await handleResponse<paths['/api/cache/measurement']['get']['response']>(response);
        if (measurement.status === 'completed' && measurement.stats) {
            pendingCacheMeasurementId = null;
            return measurement.stats;
        }
        if (measurement.status === 'failed') {
            pendingCacheMeasurementId = null;
            throw new Error('Storage measurement failed');
        }
        if (measurement.status !== 'running' || !measurement.id) {
            pendingCacheMeasurementId = null;
            throw new Error('Invalid storage measurement response');
        }
        pendingCacheMeasurementId = measurement.id;
        // The filesystem scan continues independently. Each request stays well
        // below ordinary proxy timeouts, and polling never starts another scan.
        await new Promise<void>(resolve => setTimeout(resolve, 2000));
    }
    throw new Error('Storage measurement is still running. Retry to check its result.');
}

export async function runCacheCleanup(): Promise<CacheCleanupResult> {
    const response = await apiFetch(`${API_BASE}/cache/cleanup`, { method: 'POST' });
    return handleResponse<CacheCleanupResult>(response);
}

export async function fetchTaxonomyStatus(): Promise<TaxonomySyncStatus> {
    const response = await apiFetch(`${API_BASE}/maintenance/taxonomy/status`, { timeoutMs: 10_000 });
    return handleResponse<TaxonomySyncStatus>(response);
}

export async function startTaxonomySync(): Promise<paths['/api/maintenance/taxonomy/sync']['post']['response']> {
    const response = await apiFetch(`${API_BASE}/maintenance/taxonomy/sync`, { method: 'POST' });
    return handleResponse<paths['/api/maintenance/taxonomy/sync']['post']['response']>(response);
}

export async function fetchTimezoneRepairPreview(): Promise<TimezoneRepairPreview> {
    const response = await apiFetch(`${API_BASE}/maintenance/timezone-repair/preview`, { cache: 'no-store' });
    return handleResponse<TimezoneRepairPreview>(response);
}

export async function applyTimezoneRepair(): Promise<TimezoneRepairApplyResult> {
    const response = await apiFetch(`${API_BASE}/maintenance/timezone-repair/apply`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirm: true })
    });
    return handleResponse<TimezoneRepairApplyResult>(response);
}

export async function testNotification(platform: string, credentials: Record<string, unknown> = {}): Promise<{ status: string; message: string }> {
    const response = await apiFetch(`${API_BASE}/settings/notifications/test`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ platform, ...credentials })
    });
    return handleResponse<{ status: string; message: string }>(response);
}

export async function testBirdWeather(token?: string): Promise<{ status: string; message: string }> {
    const response = await apiFetch(`${API_BASE}/settings/birdweather/test`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token })
    });
    return handleResponse<{ status: string; message: string }>(response);
}

type LlmTestApiResponse = paths['/api/settings/llm/test']['post']['response'];
type LlmTestFailureStage = NonNullable<LlmTestApiResponse['failure_stage']>;
export type LlmTestResult = LlmTestApiResponse & {
    failure_stage: LlmTestFailureStage | null;
    retryable: boolean;
    retry_after_seconds: number | null;
    http_status: number;
};

function readLlmTestResult(raw: unknown, httpStatus: number): LlmTestResult {
    const data = raw && typeof raw === 'object' ? raw as Record<string, unknown> : {};
    const failureStage = data.failure_stage;
    const validFailureStages: LlmTestFailureStage[] = [
        'configuration',
        'provider',
        'vision',
        'multi_frame',
        'response'
    ];
    return {
        status: data.status === 'ok' ? 'ok' : 'error',
        message: typeof data.message === 'string' ? data.message : `AI test failed (HTTP ${httpStatus}).`,
        provider: typeof data.provider === 'string' ? data.provider : '',
        model: typeof data.model === 'string' ? data.model : '',
        frame_count: typeof data.frame_count === 'number' ? data.frame_count : 5,
        failure_stage: typeof failureStage === 'string' && validFailureStages.includes(failureStage as LlmTestFailureStage)
            ? failureStage as LlmTestFailureStage
            : null,
        retryable: data.retryable === true,
        retry_after_seconds: typeof data.retry_after_seconds === 'number' ? data.retry_after_seconds : null,
        http_status: httpStatus
    };
}

export async function testLlm(
    config: paths['/api/settings/llm/test']['post']['requestBody']
): Promise<LlmTestResult> {
    const response = await apiFetch(`${API_BASE}/settings/llm/test`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(config)
    });
    const payload: unknown = await response.json();
    return readLlmTestResult(payload, response.status);
}

export async function testBirdNET(): Promise<{ status: string; message: string }> {
    const response = await apiFetch(`${API_BASE}/settings/birdnet/test`, { method: 'POST' });
    return handleResponse<{ status: string; message: string }>(response);
}

export async function checkBirdNetReachability(url?: string): Promise<{ status: string; message: string }> {
    const query = url?.trim() ? `?${new URLSearchParams({ url: url.trim() }).toString()}` : '';
    const response = await apiFetch(`${API_BASE}/settings/birdnet/reachability${query}`);
    return handleResponse<{ status: string; message: string }>(response);
}

export type MQTTTestRequest = paths['/api/settings/mqtt/test-publish']['post']['requestBody'];

export async function testMQTTPublish(options: MQTTTestRequest = {}): Promise<{ status: string; message: string }> {
    const response = await apiFetch(`${API_BASE}/settings/mqtt/test-publish`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(options)
    });
    return handleResponse<{ status: string; message: string }>(response);
}

export type HaWeatherTestResult = components['schemas']['HaWeatherTestResponse'];

export async function testHaWeather(options: {
    baseUrl?: string;
    accessToken?: string;
    weatherEntity?: string;
    illuminanceEntity?: string;
    scope?: components['schemas']['HaWeatherTestRequest']['scope'];
} = {}): Promise<HaWeatherTestResult> {
    const response = await apiFetch(`${API_BASE}/settings/ha-weather/test`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            base_url: options.baseUrl || undefined,
            access_token: options.accessToken || undefined,
            weather_entity: options.weatherEntity || undefined,
            illuminance_entity: options.illuminanceEntity || undefined,
            scope: options.scope
        })
    });
    return handleResponse<HaWeatherTestResult>(response);
}
