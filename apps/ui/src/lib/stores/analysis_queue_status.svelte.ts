import { get } from 'svelte/store';
import { _, locale } from 'svelte-i18n';
import { invalidateAnalysisStatus, readAnalysisStatus, type AnalysisStatus } from '../api/maintenance';
import { isTransientGatewayError } from '../api/error-message';
import { ANALYSIS_QUEUE_JOB_ID, isAnalysisQueueEmpty, readAnalysisQueueDepth } from '../jobs/analysis-queue';
import type { QueueTelemetryByKind } from '../jobs/pipeline';
import { authStore } from './auth.svelte';
import { jobProgressStore } from './job_progress.svelte';
import { notificationCenter } from './notification_center.svelte';
import { MAINTENANCE_JOBS_ROUTE } from '../settings/settings-route';
import { logger } from '../utils/logger';


const DEFAULT_BATCH_ANALYSIS_TITLE = 'Batch Analysis';
const DEFAULT_BATCH_ANALYSIS_COMPLETE_MESSAGE = 'Batch analysis complete';

function localizedBatchLabel(key: string, fallback: string): string {
    if (!get(locale)) return fallback;
    return get(_)(key, { default: fallback });
}

interface AnalysisQueueStatusStoreOptions {
    fetchAnalysisStatus?: () => Promise<AnalysisStatus>;
    invalidateAnalysisStatus?: () => void;
    hasOwnerAccess?: () => boolean;
    recordError?: (input: {
        source: 'job';
        component: string;
        stage: 'poll';
        reasonCode: string;
        message: string;
        severity: 'warning';
        context: Record<string, unknown>;
    }) => void;
}

function toErrorMessage(error: unknown, fallback: string): string {
    if (error instanceof Error) return error.message || fallback;
    if (typeof error === 'string' && error.trim().length > 0) return error.trim();
    return fallback;
}

function normalizeCount(value: unknown): number {
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return 0;
    return Math.max(0, Math.floor(parsed));
}

function parseCountedAt(value: string | null | undefined): number | null {
    const parsed = value ? Date.parse(value) : Number.NaN;
    return Number.isFinite(parsed) ? parsed : null;
}

function settleSyntheticBatchProgress(status: AnalysisStatus): void {
    if (!isAnalysisQueueEmpty(readAnalysisQueueDepth(status))) return;

    const existingBatchJob = jobProgressStore.activeJobs.find((job) => job.id === ANALYSIS_QUEUE_JOB_ID) ?? null;
    const existingProgressNotification = notificationCenter.items.find((item) => item.id === ANALYSIS_QUEUE_JOB_ID) ?? null;
    const alreadySettled = !existingBatchJob
        && Boolean(existingProgressNotification)
        && (existingProgressNotification?.meta?.status === 'stopped'
            || (existingProgressNotification?.type === 'update' && existingProgressNotification?.read === true));
    if (alreadySettled) return;
    const completedTotal = Math.max(
        0,
        normalizeCount(existingBatchJob?.total),
        normalizeCount(existingBatchJob?.current),
        normalizeCount(existingProgressNotification?.meta?.total),
        normalizeCount(existingProgressNotification?.meta?.current)
    );
    const title = existingBatchJob?.title
        || existingProgressNotification?.title
        || localizedBatchLabel('settings.data.batch_analysis_title', DEFAULT_BATCH_ANALYSIS_TITLE);
    const completeMessage = localizedBatchLabel(
        'settings.data.batch_analysis_complete',
        DEFAULT_BATCH_ANALYSIS_COMPLETE_MESSAGE
    );

    if (existingProgressNotification) {
        if (completedTotal > 0) {
            const { status: _stoppedStatus, stale: _stale, stopped_at: _stoppedAt, ...restMeta } =
                existingProgressNotification.meta ?? {};
            notificationCenter.upsert({
                ...existingProgressNotification,
                type: 'update',
                title,
                message: completeMessage,
                timestamp: Date.now(),
                read: true,
                meta: {
                    ...restMeta,
                    kind: 'reclassify_batch',
                    current: completedTotal,
                    total: completedTotal,
                    route: MAINTENANCE_JOBS_ROUTE,
                    open_label: existingProgressNotification.meta?.open_label
                }
            });
        } else {
            notificationCenter.remove(ANALYSIS_QUEUE_JOB_ID);
        }
    }

    if (existingBatchJob || completedTotal > 0) {
        jobProgressStore.markCompleted({
            id: ANALYSIS_QUEUE_JOB_ID,
            kind: 'reclassify_batch',
            title,
            message: completeMessage,
            route: MAINTENANCE_JOBS_ROUTE,
            current: completedTotal,
            total: completedTotal,
            source: 'poll'
        });
        return;
    }

    jobProgressStore.remove(ANALYSIS_QUEUE_JOB_ID);
}

export class AnalysisQueueStatusStore {
    analysisStatus = $state<AnalysisStatus | null>(null);
    queueByKind = $state<QueueTelemetryByKind>({});
    private analysisStatusSignature = '';
    private readonly fetcher: () => Promise<AnalysisStatus>;
    private readonly invalidateShared: () => void;
    private readonly hasOwnerAccess: () => boolean;
    private readonly recordError?: AnalysisQueueStatusStoreOptions['recordError'];

    constructor(options: AnalysisQueueStatusStoreOptions = {}) {
        this.fetcher = options.fetchAnalysisStatus ?? readAnalysisStatus;
        this.invalidateShared = options.invalidateAnalysisStatus ?? invalidateAnalysisStatus;
        this.hasOwnerAccess = options.hasOwnerAccess ?? (() => authStore.showSettings);
        this.recordError = options.recordError;
    }

    ingest(status: AnalysisStatus): void {
        settleSyntheticBatchProgress(status);
        const signature = [
            status.pending ?? 0,
            status.active ?? 0,
            status.circuit_open ? 1 : 0,
            status.open_until ?? '',
            status.failure_count ?? '',
            status.pending_capacity ?? '',
            status.pending_available ?? '',
            status.max_concurrent_configured ?? '',
            status.max_concurrent_effective ?? '',
            status.mqtt_pressure_level ?? '',
            status.throttled_for_mqtt_pressure ? 1 : 0,
            status.throttled_for_live_pressure ? 1 : 0,
            status.maintenance_starvation_relief_active ? 1 : 0,
            status.live_pressure_active ? 1 : 0,
            status.live_in_flight ?? '',
            status.live_queued ?? '',
            status.mqtt_in_flight ?? '',
            status.mqtt_in_flight_capacity ?? '',
            status.oldest_maintenance_pending_age_seconds ?? ''
        ].join('|');
        if (signature !== this.analysisStatusSignature) {
            this.analysisStatus = status;
            this.analysisStatusSignature = signature;
        }
        this.queueByKind = {
            ...this.queueByKind,
            reclassify: {
                queued: normalizeCount(status.pending),
                running: normalizeCount(status.active),
                queueDepthKnown: true,
                durableBacklogCountedAt: parseCountedAt(status.durable_backlog_counted_at),
                updatedAt: Date.now(),
                maxConcurrentConfigured: normalizeCount(status.max_concurrent_configured),
                maxConcurrentEffective: normalizeCount(status.max_concurrent_effective),
                mqttPressureLevel: typeof status.mqtt_pressure_level === 'string' ? status.mqtt_pressure_level : undefined,
                throttledForMqttPressure: status.throttled_for_mqtt_pressure === true,
                throttledForLivePressure: status.throttled_for_live_pressure === true,
                liveInFlight: normalizeCount(status.live_in_flight),
                liveQueued: normalizeCount(status.live_queued),
                mqttInFlight: normalizeCount(status.mqtt_in_flight),
                mqttInFlightCapacity: normalizeCount(status.mqtt_in_flight_capacity)
            }
        };
    }

    /** Reads the queue, sharing a reading taken this moment; `fresh` after the owner changed it. */
    async refresh({ fresh = false }: { fresh?: boolean } = {}): Promise<void> {
        if (!this.hasOwnerAccess()) return;
        if (fresh) this.invalidateShared();
        try {
            const status = await this.fetcher();
            this.ingest(status);
        } catch (error) {
            // Transient gateway errors (502/503/504) are startup/infra noise — self-heal on next tick.
            if (!isTransientGatewayError(error)) {
                this.recordError?.({
                    source: 'job',
                    component: 'reclassify_queue',
                    stage: 'poll',
                    reasonCode: 'status_fetch_failed',
                    message: toErrorMessage(error, 'Failed to fetch reclassification queue status'),
                    severity: 'warning',
                    context: { route: '/api/maintenance/analysis/status' }
                });
            }
            if (!this.queueByKind.reclassify) {
                this.queueByKind = {
                    ...this.queueByKind,
                    reclassify: {
                        queued: 0,
                        running: 0,
                        queueDepthKnown: false,
                        updatedAt: Date.now()
                    }
                };
            }
        }
    }
}

export const analysisQueueStatusStore = new AnalysisQueueStatusStore({
    recordError: ({ component, reasonCode, message, context }) => {
        logger.warn('analysis_queue_status_unread', { component, reasonCode, message, ...context });
    }
});
