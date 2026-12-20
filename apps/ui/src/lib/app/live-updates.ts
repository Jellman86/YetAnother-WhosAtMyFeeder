import type { Detection } from '../api';
import type { AnalysisStatus } from '../api/maintenance';
import type { SystemStatus } from '../api/status';
import type { NotificationItem } from '../stores/notification_center.svelte';
import { describeBackfillProgress, withOutcomeNote, resolveRunningBackfillMessage } from '../backfill/progress';
import { formatTerminalBackfillMessage } from '../backfill/terminal-message';
import { notificationPolicy } from '../notifications/policy';
import { statusNotificationCause, verdictFor } from '../stores/system_status.svelte';
import { MAINTENANCE_JOBS_ROUTE } from '../settings/settings-route';
import { createRetryingReader, type RetryingReader } from './retrying-reader';
import { guardedValue, mapGuarded, type Guarded } from '../api/core';
import { newBirdAnnouncement } from './live-announcement';
import { finalResult, parseLiveLabelNames, type LiveLabelNames } from '../live-label-names';
import { isUnknownBirdLabel } from '../naming';
import {
    ANALYSIS_QUEUE_JOB_ID,
    ANALYSIS_QUEUE_KIND,
    isAnalysisQueueEmpty,
    readAnalysisQueueDepth,
    type AnalysisQueueDepth
} from '../jobs/analysis-queue';

const STALE_PROCESS_MAX_AGE_MS = 45 * 60 * 1000;
const ORPHAN_PROCESS_GRACE_MS = 2 * 60 * 1000;
const RECLASSIFY_STATE_MAX_IDLE_MS = 5 * 60 * 1000;
// Long-running batch kinds can legitimately go several minutes between SSE
// updates (frigate clip downloads, large backfill batch boundaries). A short
// 5-min idle threshold was demoting them to 'stale' while still active.
const LONG_RUNNING_JOB_IDLE_MS = 30 * 60 * 1000;
const JOB_STALE_OVERRIDES: Record<string, number> = {
    backfill: LONG_RUNNING_JOB_IDLE_MS,
    weather_backfill: LONG_RUNNING_JOB_IDLE_MS,
    reclassify_batch: LONG_RUNNING_JOB_IDLE_MS
};

type TranslationValue = string | number | boolean | Date | null | undefined;
type TranslateFn = (key: string, values?: Record<string, TranslationValue>) => string;
type NotificationInput = Omit<NotificationItem, 'timestamp' | 'read'> & {
    timestamp?: number;
    read?: boolean;
};

interface SseData extends Omit<Partial<Detection>, 'id'> {
    batch_analysis_active?: boolean;
    batch_analysis_circuit_open?: boolean;
    batch_analysis_complete?: number;
    batch_analysis_pending?: number;
    batch_analysis_title?: string;
    camera?: string;
    current_frame?: number;
    diagnostics?: Detection['video_classification_diagnostics'];
    display_name_names?: unknown;
    error?: string;
    errors?: number;
    event_id?: string;
    frame_score?: number;
    frame_thumb?: string;
    id?: string | number;
    job_id?: string;
    kind?: string;
    message?: string;
    model_name?: string | null;
    new_detections?: number;
    outcome?: 'success' | 'no_result' | 'failed';
    processed?: number;
    ram_usage?: string | null;
    reason?: string;
    results?: unknown;
    skipped?: number;
    strategy?: string;
    timestamp?: string;
    to?: string;
    from?: string;
    top_label?: string;
    top_label_names?: unknown;
    total?: number;
    total_frames?: number;
    updated?: number;
}

interface SsePayload {
    type?: string;
    message?: string;
    data?: SseData;
}

function isSsePayload(value: unknown): value is SsePayload {
    return typeof value === 'object' && value !== null;
}

interface NotificationCenterLike {
    items: NotificationItem[];
    add(item: NotificationInput): void;
    upsert(item: NotificationItem): void;
    remove(id: string): void;
    expireStoppedJobs?(): void;
}

interface DetectionsStoreLike {
    setConnected(value: boolean): void;
    addDetection(detection: Detection): void;
    updateDetection(detection: Detection, options?: { fromSse?: boolean }): void;
    removeDetection(eventId: string, timestamp?: string): void;
    startReclassification(eventId: string, totalFrames: number, strategy: string | null): void;
    updateReclassificationProgress(
        eventId: string,
        currentFrame: number,
        totalFrames: number,
        frameScore: number,
        topLabel: string,
        frameThumb: string,
        modelName: string,
        ramUsage: string | null | undefined,
        topLabelNames: LiveLabelNames | null
    ): void;
    completeReclassification(
        eventId: string,
        results: unknown,
        outcome: 'success' | 'no_result' | 'failed',
        reason: string | null,
        diagnostics: Detection['video_classification_diagnostics']
    ): void;
    failReclassification(eventId: string): void;
    markReclassificationStrategyChanged(
        eventId: string,
        from: string | null,
        to: string | null,
        reason: string | null
    ): void;
}

/** What applies on this device, of which the coordinator needs whether to speak new visits. */
interface AccessibilityLike {
    liveAnnouncements: boolean;
}

interface JobProgressLike {
    activeJobs?: Array<{
        id?: string;
        kind?: string;
        status?: string;
        current?: number;
        total?: number;
    }>;
    historyJobs?: Array<{ id?: string }>;
    upsertRunning(input: {
        id: string;
        kind: string;
        title: string;
        message?: string;
        route?: string;
        current?: number;
        total?: number;
        source?: 'sse' | 'poll' | 'ui' | 'system';
        serverJobId?: string;
        queue?: AnalysisQueueDepth;
    }): void;
    markCompleted(input: {
        id: string;
        kind: string;
        title: string;
        message?: string;
        route?: string;
        current?: number;
        total?: number;
        source?: 'sse' | 'poll' | 'ui' | 'system';
        serverJobId?: string;
    }): void;
    markFailed(input: {
        id: string;
        kind: string;
        title: string;
        message?: string;
        route?: string;
        current?: number;
        total?: number;
        source?: 'sse' | 'poll' | 'ui' | 'system';
        serverJobId?: string;
    }): void;
    markStale(maxIdleMs: number, perKindIdleMs?: Record<string, number>): void;
    expireStale?(maxStaleMs: number): void;
    remove?(id: string): void;
}

interface LoggerLike {
    warn(message: string, payload?: unknown): void;
    error(message: string, error?: unknown, payload?: unknown): void;
    sseEvent(event: string, payload?: unknown): void;
}

interface JobDiagnosticsLike {
    recordError(input: {
        source: 'health' | 'sse' | 'runtime' | 'job' | 'system';
        component: string;
        stage?: string;
        reasonCode: string;
        message: string;
        severity?: 'warning' | 'error' | 'critical';
        eventId?: string;
        context?: Record<string, unknown>;
        healthSnapshot?: unknown;
    }): void;
}

interface LiveUpdateDeps {
    t: TranslateFn;
    shouldNotify: () => boolean;
    hasOwnerAccess?: () => boolean;
    refreshOwnerHistory?: () => Promise<void>;
    applyNotificationPolicy: (id: string, signature: string, throttleMs?: number) => boolean;
    notificationCenter: NotificationCenterLike;
    jobProgress: JobProgressLike;
    detectionsStore: DetectionsStoreLike;
    accessibility: AccessibilityLike;
    announcer: { announce(message: string): void };
    logger: LoggerLike;
    /** Names a classifier label in the reader's language, as the analysis overlays do. */
    nameLabel: (label: string, names: LiveLabelNames | null) => string;
    diagnostics?: JobDiagnosticsLike;
    /** The incident workspace read; guarded, so a stalled body cannot hold the retrying reader. */
    syncDiagnosticsWorkspace?: (signal: AbortSignal) => Guarded<unknown>;
    /** The server pushed a status snapshot; it is untrusted until the receiver has checked it. */
    onStatus?: (snapshot: unknown) => void;
    onConnected?: () => void;
    onPublicHistoryChanged?: () => void;
    /** Records left a visitor's history (a hide or a delete); sent to visitors only, with no fields. */
    onPublicHistoryNarrowed?: () => void;
    onGardenHistoryChanged?: () => void;
    /** A call was heard, hidden or restored; the server sends these to owners only. */
    onAudioChanged?: () => void;
    /**
     * Settings were saved here or elsewhere; readings that depend on them may be out of date. The
     * fields the server named, or null when it named none.
     */
    onSettingsChanged?: (changedFields: string[] | null) => void;
    onPublicAccessChanged?: () => void;
}

function changedSettingsFields(data: unknown): string[] | null {
    const fields = data && typeof data === 'object' ? (data as { changed_fields?: unknown }).changed_fields : undefined;
    return Array.isArray(fields) && fields.every((field) => typeof field === 'string') ? fields : null;
}

const ARCHIVE_STATES = new Set(['pending', 'durable', 'unavailable', 'failed']);
function archiveStateFrom(value: unknown): Detection['archive_state'] {
    return typeof value === 'string' && ARCHIVE_STATES.has(value) ? (value as Detection['archive_state']) : null;
}

export function toDetection(data: SseData): Detection {
    return {
        frigate_event: String(data.frigate_event ?? ''),
        display_name: String(data.display_name ?? ''),
        category_name: data.category_name,
        score: Number(data.score ?? 0),
        detection_time: String(data.timestamp ?? ''),
        camera_name: String(data.camera ?? ''),
        has_clip: data.has_clip,
        is_hidden: data.is_hidden,
        is_favorite: data.is_favorite,
        archive_state: archiveStateFrom(data.archive_state),
        frigate_score: data.frigate_score,
        sub_label: data.sub_label,
        manual_tagged: data.manual_tagged,
        classification_input: data.classification_input,
        initial_classification_input: data.initial_classification_input,
        audio_confirmed: data.audio_confirmed,
        audio_species: data.audio_species,
        audio_score: data.audio_score,
        temperature: data.temperature,
        weather_condition: data.weather_condition,
        weather_cloud_cover: data.weather_cloud_cover,
        weather_wind_speed: data.weather_wind_speed,
        weather_wind_direction: data.weather_wind_direction,
        weather_precipitation: data.weather_precipitation,
        weather_rain: data.weather_rain,
        weather_snowfall: data.weather_snowfall,
        illuminance_lux: data.illuminance_lux,
        scientific_name: data.scientific_name,
        common_name: data.common_name,
        taxa_id: data.taxa_id,
        species_id: data.species_id,
        model_id: data.model_id,
        model_name: data.model_name,
        model_artifact_id: data.model_artifact_id,
        model_output_index: data.model_output_index,
        video_classification_score: data.video_classification_score,
        video_classification_label: data.video_classification_label,
        video_classification_status: data.video_classification_status,
        video_classification_error: data.video_classification_error,
        video_classification_diagnostics: data.video_classification_diagnostics,
        video_classification_provider: data.video_classification_provider,
        video_classification_backend: data.video_classification_backend,
        video_classification_model_id: data.video_classification_model_id,
        video_classification_model_name: data.video_classification_model_name,
        video_classification_input_source: data.video_classification_input_source,
        video_classification_timestamp: data.video_classification_timestamp,
        video_result_blocked: data.video_result_blocked
    };
}

export class LiveUpdateCoordinator {
    private deps: LiveUpdateDeps;
    private activeReclassifyEvents = new Map<string, { strategy?: string; fallbackFrom?: string }>();
    private reclassifyProgressByEvent = new Map<string, { current: number; total: number }>();
    private reclassifyLastUpdateByEvent = new Map<string, number>();
    private reclassifyStartedCount = 0;
    private reclassifyCompletedCount = 0;
    private analysisQueueBaselineTotal = 0;
    private lastStartupInstanceId: string | null = null;
    private readonly workspaceReader: RetryingReader;

    constructor(deps: LiveUpdateDeps) {
        this.deps = deps;
        // Retried with the shared capped backoff while the owner is still signed in; an access change
        // cancels it, and a read that settles for the old access is ignored.
        this.workspaceReader = createRetryingReader({
            read: (signal) => {
                const sync = this.deps.syncDiagnosticsWorkspace;
                if (!sync || !this.ownerAccess()) return guardedValue(true);
                return mapGuarded(sync(signal), () => true, (error) => {
                    this.deps.logger.warn('diagnostics_workspace_sync_failed', { error });
                    return false;
                });
            },
            active: () => this.ownerAccess()
        });
    }

    private ownerAccess(): boolean {
        return !this.deps.hasOwnerAccess || this.deps.hasOwnerAccess();
    }

    /** Access changed (a sign-in, a sign-out): nothing read for the old access continues. */
    resetForAccessChange(): void {
        this.workspaceReader.cancel();
        this.analysisQueueBaselineTotal = 0;
    }

    pruneStaleProcessNotifications() {
        const stale = notificationPolicy.settleStale(this.deps.notificationCenter.items, STALE_PROCESS_MAX_AGE_MS);
        for (const item of stale) {
            this.deps.notificationCenter.upsert(item);
        }
        if (stale.some((item) => item.id === ANALYSIS_QUEUE_JOB_ID)) {
            this.analysisQueueBaselineTotal = 0;
        }
        this.settleOrphanProcessNotifications();
        this.deps.jobProgress.markStale(RECLASSIFY_STATE_MAX_IDLE_MS, JOB_STALE_OVERRIDES);
        this.deps.jobProgress.expireStale?.(STALE_PROCESS_MAX_AGE_MS);
        if (!this.deps.jobProgress.activeJobs?.some((job) => job.id === ANALYSIS_QUEUE_JOB_ID)) {
            const activeNotice = this.deps.notificationCenter.items.find(
                (item) => item.id === ANALYSIS_QUEUE_JOB_ID && item.type === 'process' && item.meta?.status !== 'stopped'
            );
            if (!activeNotice) {
                this.analysisQueueBaselineTotal = 0;
            }
        }
        this.deps.notificationCenter.expireStoppedJobs?.();
        this.pruneStaleReclassifyState();
    }

    /**
     * Follows the pushed status: the health and storage notifications, a backend restart, the
     * analysis queue, and the incident workspace when the server recorded a new fault. Replaces
     * the reads the shell used to take every two minutes.
     */
    applySystemStatus(snapshot: SystemStatus, previous: SystemStatus | null): void {
        if (this.deps.hasOwnerAccess && !this.deps.hasOwnerAccess()) return;
        const changed = previous === null
            || previous.revision !== snapshot.revision
            || previous.startup_instance_id !== snapshot.startup_instance_id;
        // Photograph work does not announce each capture; a change in the work is the cue.
        if (changed) {
            this.deps.refreshOwnerHistory?.().catch(() => this.deps.logger.warn('owner_history_refresh_failed'));
        }
        // The server names everything an incident can open or close on (a verdict, a fault, a video
        // breaker, a recovery) by one revision; when it moves, or the backend restarted, read again.
        const workspaceChanged = previous === null
            || previous.incident_revision !== snapshot.incident_revision
            || previous.diagnostics_revision !== snapshot.diagnostics_revision
            || previous.startup_instance_id !== snapshot.startup_instance_id;
        if (workspaceChanged) this.workspaceReader.request();
        if (!this.deps.shouldNotify()) return;

        const startupInstanceId = snapshot.startup_instance_id || 'unknown';
        this.reconcileBackendInstance(startupInstanceId);
        this.reconcileAnalysisQueueStatus(snapshot.analysis, snapshot.jobs);

        if (snapshot.overall.state === 'degraded') {
            // The message is the cause, not the backend's word for the state; a new cause replaces it.
            const cause = statusNotificationCause(snapshot);
            const id = `system:health:${startupInstanceId}:${cause}`;
            if (!this.deps.notificationCenter.items.some((item) => item.id === id)) {
                this.removeNotificationsByPrefix('system:health');
                this.deps.notificationCenter.add({
                    id,
                    type: 'system',
                    title: this.deps.t('notifications.system_health_title'),
                    message: this.deps.t(`notifications.system_health_cause.${cause}`),
                    meta: { source: 'health', route: '/system-health' }
                });
            }
        } else {
            this.removeNotificationsByPrefix('system:health');
        }

        // Photographs and visit media are always kept (#622). The one thing that stops it is a
        // media folder that cannot be written.
        this.removeNotificationsByPrefix('system:cache-disabled');
        if (verdictFor(snapshot, 'storage')?.state === 'error') {
            const id = `system:media-storage-unavailable:${startupInstanceId}`;
            this.removeNotificationsByPrefix('system:media-storage-unavailable');
            if (!this.deps.notificationCenter.items.some((item) => item.id === id)) {
                this.deps.notificationCenter.add({
                    id,
                    type: 'system',
                    title: this.deps.t('notifications.system_media_storage_unavailable_title'),
                    message: this.deps.t('notifications.system_media_storage_unavailable_message'),
                    meta: { source: 'cache', route: '/settings' }
                });
            }
        } else {
            this.removeNotificationsByPrefix('system:media-storage-unavailable');
        }
    }

    handlePayload(payload: unknown) {
        if (!isSsePayload(payload)) {
            this.deps.logger.error('SSE Invalid payload structure', undefined, { payload });
            this.deps.diagnostics?.recordError({
                source: 'sse',
                component: 'sse',
                reasonCode: 'invalid_payload',
                message: 'SSE payload was not an object',
                severity: 'warning',
                context: { payload }
            });
            return;
        }
        if (!payload.type) {
            this.deps.logger.error('SSE Missing payload type', undefined, { payload });
            this.deps.diagnostics?.recordError({
                source: 'sse',
                component: 'sse',
                reasonCode: 'missing_type',
                message: 'SSE payload missing type field',
                severity: 'warning',
                context: { payload }
            });
            return;
        }

        try {
            if (payload.type === 'connected') {
                this.deps.detectionsStore.setConnected(true);
                this.deps.onConnected?.();
                this.deps.logger.sseEvent('connected', { message: payload.message });
                return;
            }

            if (payload.type === 'heartbeat') {
                return;
            }

            if (payload.type === 'status') {
                if (this.deps.hasOwnerAccess?.()) this.deps.onStatus?.((payload as { data?: unknown }).data);
                return;
            }

            if (payload.type === 'garden_history_changed') {
                if (this.deps.hasOwnerAccess?.()) this.deps.onGardenHistoryChanged?.();
                return;
            }

            if (payload.type === 'audio_detected' || payload.type === 'audio_history_changed') {
                if (this.deps.hasOwnerAccess?.()) this.deps.onAudioChanged?.();
                return;
            }

            if (payload.type === 'service_connections_changed') {
                // The server reads its status again on this announcement; the `status` push carries it.
                return;
            }

            if (payload.type === 'public_history_changed') {
                this.deps.onPublicHistoryChanged?.();
                return;
            }
            if (payload.type === 'public_history_narrowed') {
                if (!this.ownerAccess()) this.deps.onPublicHistoryNarrowed?.();
                return;
            }
            if (payload.type === 'public_access_changed') {
                this.deps.onPublicAccessChanged?.();
                return;
            }

            if (payload.type === 'detection') {
                if (!payload.data || !payload.data.frigate_event) {
                    this.deps.logger.error('SSE Invalid detection data', undefined, { payload });
                    return;
                }
                const newDetection = toDetection(payload.data);
                this.deps.detectionsStore.addDetection(newDetection);
                if (this.deps.accessibility.liveAnnouncements) {
                    this.deps.announcer.announce(newBirdAnnouncement(newDetection.display_name, newDetection.camera_name));
                }
                this.addDetectionNotification(newDetection);
                return;
            }

            if (payload.type === 'detection_updated') {
                if (!payload.data || !payload.data.frigate_event) {
                    this.deps.logger.error('SSE Invalid detection_updated data', undefined, { payload });
                    return;
                }
                this.deps.detectionsStore.updateDetection(toDetection(payload.data), { fromSse: true });
                this.reconcileReclassifyFromDetectionUpdate(payload.data);
                return;
            }

            if (payload.type === 'detection_deleted') {
                if (!payload.data || !payload.data.frigate_event) {
                    this.deps.logger.error('SSE Invalid detection_deleted data', undefined, { payload });
                    return;
                }
                this.deps.detectionsStore.removeDetection(payload.data.frigate_event, payload.data.timestamp);
                return;
            }

            if (payload.type === 'reclassification_started') {
                if (!payload.data || !payload.data.event_id) {
                    this.deps.logger.warn('SSE invalid reclassification_started payload', { payload });
                    return;
                }
                if (!this.deps.shouldNotify()) {
                    return;
                }
                this.markReclassifyStarted(payload.data.event_id, payload.data.total_frames ?? 0, payload.data.strategy);
                const isBatch = payload.data.strategy === 'auto_video';
                if (!isBatch) {
                    this.deps.jobProgress.upsertRunning({
                        id: `reclassify:${payload.data.event_id}`,
                        // Set only for a run in the video queue; a snapshot run has no server job.
                        serverJobId: typeof payload.data.job_id === 'string' ? payload.data.job_id : undefined,
                        kind: 'reclassify',
                        title: this.deps.t('actions.reclassify'),
                        route: `/events?event=${encodeURIComponent(payload.data.event_id)}`,
                        current: 0,
                        total: Number(payload.data.total_frames ?? 0),
                        source: 'sse'
                    });
                }
                this.deps.detectionsStore.startReclassification(
                    payload.data.event_id,
                    payload.data.total_frames ?? 15,
                    payload.data.strategy ?? null
                );
                this.updateReclassifyProgress(payload.data.event_id, 0, payload.data.total_frames ?? 0);
                return;
            }

            if (payload.type === 'reclassification_progress') {
                if (!payload.data || !payload.data.event_id) {
                    this.deps.logger.warn('SSE invalid reclassification_progress payload', { payload });
                    return;
                }
                if (!this.deps.shouldNotify()) {
                    return;
                }
                this.deps.detectionsStore.updateReclassificationProgress(
                    payload.data.event_id,
                    payload.data.current_frame ?? 0,
                    payload.data.total_frames ?? 0,
                    payload.data.frame_score ?? 0,
                    payload.data.top_label ?? '',
                    payload.data.frame_thumb ?? '',
                    payload.data.model_name ?? '',
                    payload.data.ram_usage,
                    parseLiveLabelNames(payload.data.top_label_names)
                );
                this.updateReclassifyProgress(
                    payload.data.event_id,
                    payload.data.current_frame ?? 0,
                    payload.data.total_frames ?? 0
                );
                return;
            }

            if (payload.type === 'reclassification_strategy_changed') {
                if (!payload.data || !payload.data.event_id) {
                    this.deps.logger.warn('SSE invalid reclassification_strategy_changed payload', { payload });
                    return;
                }
                this.deps.detectionsStore.markReclassificationStrategyChanged(
                    payload.data.event_id,
                    payload.data.from ?? null,
                    payload.data.to ?? null,
                    payload.data.reason ?? null
                );
                const active = this.activeReclassifyEvents.get(payload.data.event_id);
                if (active) {
                    this.activeReclassifyEvents.set(payload.data.event_id, {
                        ...active,
                        strategy: payload.data.to ?? active.strategy,
                        fallbackFrom: payload.data.from ?? active.fallbackFrom
                    });
                }
                return;
            }

            if (payload.type === 'reclassification_failed') {
                if (!payload.data || !payload.data.event_id) {
                    this.deps.logger.warn('SSE invalid reclassification_failed payload', { payload });
                    return;
                }
                const eventId = payload.data.event_id;
                const errorMessage = typeof payload.data.error === 'string' && payload.data.error.trim().length > 0
                    ? payload.data.error.trim()
                    : 'Unknown error';
                if (this.deps.shouldNotify()) {
                    const prior = this.reclassifyProgressByEvent.get(eventId);
                    this.deps.jobProgress.markFailed({
                        id: `reclassify:${eventId}`,
                        kind: 'reclassify',
                        title: this.deps.t('actions.reclassify'),
                        message: this.deps.t('notifications.reclassify_failed', { message: errorMessage }),
                        route: `/events?event=${encodeURIComponent(eventId)}`,
                        current: prior?.current ?? 0,
                        total: prior?.total ?? 0,
                        source: 'sse'
                    });
                    this.clearReclassifyProgressNotification(eventId);
                }
                this.deps.detectionsStore.failReclassification(eventId);
                return;
            }

            if (payload.type === 'reclassification_completed') {
                if (!payload.data || !payload.data.event_id) {
                    this.deps.logger.warn('SSE invalid reclassification_completed payload', { payload });
                    return;
                }
                const results = Array.isArray(payload.data.results) ? payload.data.results : [];
                const outcome = payload.data.outcome
                    ?? (results.length > 0 ? 'success' : 'no_result');
                if (this.deps.shouldNotify()) {
                    const prior = this.reclassifyProgressByEvent.get(payload.data.event_id);
                    const isBatch = this.activeReclassifyEvents.get(payload.data.event_id)?.strategy === 'auto_video';
                    if (!isBatch) {
                        const terminalJob = {
                            id: `reclassify:${payload.data.event_id}`,
                            kind: 'reclassify',
                            title: this.deps.t('actions.reclassify'),
                            message: outcome === 'failed'
                                ? this.deps.t('notifications.reclassify_failed', {
                                    message: payload.data.reason ?? 'Unknown error'
                                })
                                : this.deps.t(
                                    outcome === 'no_result'
                                        ? 'notifications.reclassify_no_result'
                                        : 'notifications.event_reclassify'
                                ),
                            route: `/events?event=${encodeURIComponent(payload.data.event_id)}`,
                            current: prior?.current ?? 0,
                            total: prior?.total ?? 0,
                            source: 'sse' as const
                        };
                        if (outcome === 'failed') {
                            this.deps.jobProgress.markFailed(terminalJob);
                        } else {
                            this.deps.jobProgress.markCompleted(terminalJob);
                        }
                    }
                    this.clearReclassifyProgressNotification(payload.data.event_id);
                }
                this.deps.detectionsStore.completeReclassification(
                    payload.data.event_id,
                    results,
                    outcome,
                    payload.data.reason ?? null,
                    payload.data.diagnostics ?? null
                );
                const displayName = typeof payload.data.display_name === 'string' && payload.data.display_name.trim().length > 0
                    ? payload.data.display_name.trim()
                    : null;
                const displayNameNames = parseLiveLabelNames(payload.data.display_name_names);
                const top = finalResult(results);
                const notificationSpecies = displayNameNames
                    ? this.deps.nameLabel(displayName ?? displayNameNames.label, displayNameNames)
                    : (displayName ?? (top ? this.deps.nameLabel(top.label, top.names) : null));
                if (outcome !== 'failed') {
                    this.addReclassifyNotification(
                        payload.data.event_id,
                        notificationSpecies,
                        outcome === 'no_result'
                    );
                }
                return;
            }

            if (payload.type === 'backfill_started' || payload.type === 'backfill_progress' || payload.type === 'backfill_complete' || payload.type === 'backfill_failed') {
                this.updateBackfillNotification(payload);
                return;
            }

            if (payload.type === 'settings_updated') {
                this.deps.onSettingsChanged?.(changedSettingsFields(payload.data));
                const signature = `${payload.type}|${JSON.stringify(payload.data ?? {})}`;
                if (this.deps.shouldNotify() && this.deps.applyNotificationPolicy('settings:updated', signature, 3000)) {
                    this.deps.notificationCenter.upsert({
                        id: 'settings:updated',
                        type: 'update',
                        title: this.deps.t('notifications.settings_updated_title'),
                        message: this.deps.t('notifications.settings_updated_message'),
                        timestamp: Date.now(),
                        read: false,
                        meta: { source: 'sse', route: '/settings' }
                    });
                }
                return;
            }

            console.warn('SSE Unknown message type:', payload.type);
        } catch (handlerError) {
            console.error(`SSE Handler error for type '${payload.type}':`, handlerError, 'Payload:', payload);
            this.deps.diagnostics?.recordError({
                source: 'sse',
                component: 'sse',
                stage: String(payload?.type ?? 'unknown'),
                reasonCode: 'handler_exception',
                message: this.toErrorMessage(handlerError, 'Unhandled SSE handler exception'),
                severity: 'error',
                context: { payload }
            });
        }
    }

    handleDisconnect(err: unknown, isDocumentHidden: boolean) {
        this.deps.detectionsStore.setConnected(false);
        if (!this.deps.shouldNotify()) return;
        const id = 'system:sse-disconnected';
        const errorType = err instanceof Event ? err.type : 'error';
        const signature = `${errorType}|${isDocumentHidden ? 'hidden' : 'visible'}`;
        if (!this.deps.applyNotificationPolicy(id, signature, 120000)) return;
        this.deps.notificationCenter.upsert({
            id,
            type: 'update',
            title: this.deps.t('notifications.live_updates_disconnected_title'),
            message: this.deps.t('notifications.live_updates_disconnected_message'),
            timestamp: Date.now(),
            read: false,
            meta: { source: 'sse', route: '/notifications' }
        });
        this.deps.diagnostics?.recordError({
            source: 'sse',
            component: 'sse',
            reasonCode: 'disconnected',
            message: this.toErrorMessage(err, 'Live updates disconnected'),
            severity: 'warning',
            context: {
                hidden: isDocumentHidden,
                signature
            }
        });
    }

    private toErrorMessage(error: unknown, fallback: string): string {
        if (error instanceof Error) {
            return error.message || fallback;
        }
        if (typeof error === 'string' && error.trim().length > 0) {
            return error.trim();
        }
        return fallback;
    }

    private removeNotificationsByPrefix(prefix: string) {
        const ids = this.deps.notificationCenter.items
            .filter((item) => item.id === prefix || item.id.startsWith(`${prefix}:`))
            .map((item) => item.id);
        for (const id of ids) {
            this.deps.notificationCenter.remove(id);
        }
    }

    /** The entries that follow single clips. The queue's own entry ends with the queue. */
    private removeClipProgressNotifications(): void {
        const ids = this.deps.notificationCenter.items
            .map((item) => item.id)
            .filter((id) => id.startsWith(`${ANALYSIS_QUEUE_JOB_ID}:`));
        for (const id of ids) this.deps.notificationCenter.remove(id);
    }

    private settleOrphanProcessNotifications(): void {
        const activeJobs = Array.isArray(this.deps.jobProgress.activeJobs)
            ? this.deps.jobProgress.activeJobs
            : [];
        const activeJobIds = new Set<string>();
        const activeJobKinds = new Set<string>();
        for (const job of activeJobs) {
            if (!job || typeof job !== 'object') continue;
            const id = typeof job.id === 'string' ? job.id.trim() : '';
            if (id) activeJobIds.add(id);
            const kind = typeof job.kind === 'string' ? job.kind.trim().toLowerCase() : '';
            if (kind) activeJobKinds.add(kind);
        }

        const now = Date.now();
        for (const item of [...this.deps.notificationCenter.items]) {
            if (item.type !== 'process' || item.read) continue;
            const itemTs = Number.isFinite(Number(item.timestamp)) ? Number(item.timestamp) : 0;
            if (itemTs > 0 && now - itemTs < ORPHAN_PROCESS_GRACE_MS) continue;
            if (this.hasBackingActiveJob(item, activeJobIds, activeJobKinds)) continue;
            this.deps.notificationCenter.upsert({
                ...item,
                type: 'update',
                read: true,
                timestamp: now,
                message: item.message ? `${item.message} • sync cleared` : 'Process notification cleared after state sync',
                meta: {
                    ...(item.meta ?? {}),
                    stale: true,
                    source: item.meta?.source ?? 'system'
                }
            });
        }
    }

    private hasBackingActiveJob(
        item: NotificationItem,
        activeJobIds: Set<string>,
        activeJobKinds: Set<string>
    ): boolean {
        const id = typeof item?.id === 'string' ? item.id.trim() : '';
        const metaKind = typeof item?.meta?.kind === 'string' ? item.meta.kind.trim().toLowerCase() : '';
        if (!id) return true;

        if (id === ANALYSIS_QUEUE_JOB_ID || id.startsWith(`${ANALYSIS_QUEUE_JOB_ID}:`)) {
            return activeJobIds.has(ANALYSIS_QUEUE_JOB_ID)
                || activeJobKinds.has('reclassify')
                || activeJobKinds.has('reclassify_batch');
        }
        if (id.startsWith('reclassify:')) {
            return activeJobIds.has(id) || activeJobKinds.has('reclassify');
        }
        if (id.startsWith('backfill:weather:') || metaKind === 'weather') {
            return activeJobIds.has(id) || activeJobKinds.has('weather_backfill');
        }
        if (id.startsWith('backfill:detections:') || metaKind === 'detections') {
            return activeJobIds.has(id) || activeJobKinds.has('backfill');
        }
        return true;
    }

    private pruneStaleReclassifyState() {
        const now = Date.now();
        let removedAny = false;
        for (const [eventId] of this.activeReclassifyEvents) {
            const lastUpdate = this.reclassifyLastUpdateByEvent.get(eventId) ?? 0;
            if (lastUpdate > 0 && now - lastUpdate <= RECLASSIFY_STATE_MAX_IDLE_MS) continue;
            this.activeReclassifyEvents.delete(eventId);
            this.reclassifyProgressByEvent.delete(eventId);
            this.reclassifyLastUpdateByEvent.delete(eventId);
            removedAny = true;
        }
        if (!removedAny) return;
        if (this.activeReclassifyEvents.size <= 0) {
            this.removeClipProgressNotifications();
            this.reclassifyStartedCount = 0;
            this.reclassifyCompletedCount = 0;
            this.reclassifyProgressByEvent.clear();
            this.reclassifyLastUpdateByEvent.clear();
        }
    }

    private addDetectionNotification(det: Detection) {
        if (!this.deps.shouldNotify()) return;
        const id = `detection:${det.frigate_event}`;
        const signature = `${det.frigate_event}|${det.display_name}|${det.camera_name}|${det.detection_time}`;
        if (!this.deps.applyNotificationPolicy(id, signature, 4000)) return;
        const title = this.deps.t('notifications.event_detection');
        const message = this.deps.t('notifications.event_detection_desc', {
            species: det.display_name,
            camera: det.camera_name
        });
        this.deps.notificationCenter.upsert({
            id,
            type: 'detection',
            title,
            message,
            timestamp: Date.now(),
            read: false,
            meta: {
                source: 'sse',
                route: `/events?event=${encodeURIComponent(det.frigate_event)}`,
                event_id: det.frigate_event,
                open_label: this.deps.t('notifications.open_action')
            }
        });
    }

    /**
     * Writes the queue's depth and progress from one status to its one row, which the banner and
     * Notifications both show. Progress counts from when this page first saw the batch.
     */
    private reconcileAnalysisQueueStatus(status: AnalysisStatus, jobs?: SystemStatus['jobs']) {
        const queue = readAnalysisQueueDepth(status);
        if (isAnalysisQueueEmpty(queue)) {
            this.settleSyntheticBatchAnalysisState();
            return;
        }

        const remaining = queue.queued + queue.running;
        const notification = this.deps.notificationCenter.items.find((item) => item.id === ANALYSIS_QUEUE_JOB_ID) ?? null;
        // An entry that has ended belongs to an earlier batch, whose count is not this one's.
        const earlier = notification?.type === 'process' && notification.meta?.status !== 'stopped' ? notification.meta : undefined;
        const existingJob = this.deps.jobProgress.activeJobs?.find((job) => job.id === ANALYSIS_QUEUE_JOB_ID) ?? null;
        if (!earlier && !existingJob) {
            this.analysisQueueBaselineTotal = 0;
            // One clip the owner asked to reclassify has its own row and frames, and is no batch.
            if (remaining === 1 && queue.waiting === 0 && this.isSingleManualReclassify(jobs)) {
                return;
            }
        }
        const priorCompleted = Math.max(
            0,
            Number(earlier?.current ?? 0),
            Number(existingJob?.current ?? 0),
            this.analysisQueueBaselineTotal - remaining
        );
        const total = Math.max(
            this.analysisQueueBaselineTotal,
            Number(earlier?.total ?? 0),
            Number(existingJob?.total ?? 0),
            remaining + priorCompleted
        );
        this.analysisQueueBaselineTotal = total;
        const current = total - remaining;
        const title = this.deps.t('settings.data.batch_analysis_title');
        const message = this.analysisQueueMessage(queue, Boolean(status.circuit_open));

        const notificationSignature = [
            'running',
            queue.queued,
            queue.running,
            queue.waiting,
            current,
            total,
            status.circuit_open ? 1 : 0,
            status.open_until ?? '',
            status.failure_count ?? 0
        ].join('|');
        if (this.deps.applyNotificationPolicy('reclassify:progress:sync', notificationSignature, 1000)) {
            this.deps.notificationCenter.upsert({
                id: ANALYSIS_QUEUE_JOB_ID,
                type: 'process',
                title,
                message,
                timestamp: Date.now(),
                read: false,
                meta: {
                    source: 'poll',
                    route: MAINTENANCE_JOBS_ROUTE,
                    kind: ANALYSIS_QUEUE_KIND,
                    current,
                    total,
                    waiting: queue.waiting,
                    open_label: this.deps.t('notifications.open_action')
                }
            });
        }

        // A finished row never runs again, so the last batch's makes way for this one.
        if (this.deps.jobProgress.historyJobs?.some((job) => job.id === ANALYSIS_QUEUE_JOB_ID)) {
            this.deps.jobProgress.remove?.(ANALYSIS_QUEUE_JOB_ID);
        }
        this.deps.jobProgress.upsertRunning({
            id: ANALYSIS_QUEUE_JOB_ID,
            // The row stands for the analysis queue, which the server counts in its lanes.
            serverJobId: 'lane:video_analysis',
            kind: ANALYSIS_QUEUE_KIND,
            title,
            message,
            route: MAINTENANCE_JOBS_ROUTE,
            current,
            total,
            queue,
            source: 'poll'
        });
    }

    private isSingleManualReclassify(jobs: SystemStatus['jobs'] | undefined): boolean {
        const items = jobs?.items ?? [];
        const clipItems = items.filter(
            (item) => (item.kind === 'auto_video' || item.kind === 'video_analysis' || item.kind === 'reclassify')
                && item.status !== 'completed'
                && item.status !== 'failed'
        );
        return clipItems.length === 1 && clipItems[0].kind === 'reclassify' && clipItems[0].visibility === 'prominent';
    }

    private analysisQueueMessage(queue: AnalysisQueueDepth, paused: boolean): string {
        const pendingLabel = this.deps.t('settings.data.batch_analysis_pending', { default: 'Pending' });
        const activeLabel = this.deps.t('settings.data.batch_analysis_active', { default: 'Active' });
        return [
            paused ? this.deps.t('settings.data.batch_analysis_circuit_open', { default: 'Circuit breaker open' }) : null,
            `${pendingLabel}: ${queue.queued.toLocaleString()}`,
            `${activeLabel}: ${queue.running.toLocaleString()}`,
            queue.waiting > 0 ? this.deps.t('jobs.lane_waiting_count', { count: queue.waiting }) : null
        ].filter((part): part is string => part !== null).join(' • ');
    }

    private settleSyntheticBatchAnalysisState() {
        const existingProgressNotification = this.deps.notificationCenter.items.find((item) => item.id === ANALYSIS_QUEUE_JOB_ID) ?? null;
        const existingNotificationTotal = Number(existingProgressNotification?.meta?.total ?? 0);
        const existingNotificationCurrent = Number(existingProgressNotification?.meta?.current ?? 0);
        const existingBatchJob = this.deps.jobProgress.activeJobs?.find((job) => job.id === ANALYSIS_QUEUE_JOB_ID) ?? null;
        const existingJobTotal = Number(existingBatchJob?.total ?? 0);
        const existingJobCurrent = Number(existingBatchJob?.current ?? 0);
        const completedTotal = Math.max(
            0,
            this.analysisQueueBaselineTotal,
            existingNotificationTotal,
            existingJobTotal,
            existingNotificationCurrent,
            existingJobCurrent
        );
        const stoppedNotification = !existingBatchJob && existingProgressNotification?.meta?.status === 'stopped';
        const alreadySettled = stoppedNotification
            || (!existingBatchJob
                && this.analysisQueueBaselineTotal === 0
                && Boolean(existingProgressNotification)
                && existingProgressNotification?.type === 'update'
                && existingProgressNotification?.read === true);
        if (alreadySettled) {
            this.analysisQueueBaselineTotal = 0;
            return;
        }
        const completionMessage = this.deps.t('settings.data.batch_analysis_complete', { default: 'Batch analysis complete' });

        if (existingProgressNotification) {
            const { status: _stoppedStatus, stale: _stale, stopped_at: _stoppedAt, ...restMeta } =
                existingProgressNotification.meta ?? {};
            this.deps.notificationCenter.upsert({
                ...existingProgressNotification,
                type: 'update',
                title: this.deps.t('settings.data.batch_analysis_title'),
                message: completionMessage,
                timestamp: Date.now(),
                read: true,
                meta: {
                    ...restMeta,
                    source: 'poll',
                    kind: 'reclassify_batch',
                    current: completedTotal,
                    total: completedTotal,
                    route: MAINTENANCE_JOBS_ROUTE,
                    open_label: this.deps.t('notifications.open_action')
                }
            });
        }

        if (existingBatchJob || completedTotal > 0) {
            this.deps.jobProgress.markCompleted({
                id: ANALYSIS_QUEUE_JOB_ID,
                kind: 'reclassify_batch',
                title: this.deps.t('settings.data.batch_analysis_title'),
                message: completionMessage,
                route: MAINTENANCE_JOBS_ROUTE,
                current: completedTotal,
                total: completedTotal,
                source: 'poll'
            });
        } else {
            this.deps.jobProgress.remove?.(ANALYSIS_QUEUE_JOB_ID);
        }

        this.analysisQueueBaselineTotal = 0;
    }

    private reconcileBackendInstance(startupInstanceId: string) {
        const normalized = typeof startupInstanceId === 'string' ? startupInstanceId.trim() : '';
        if (!normalized) return;
        const prior = this.lastStartupInstanceId;
        this.lastStartupInstanceId = normalized;
        if (!prior || prior === normalized) return;
        this.clearSyntheticBatchAnalysisState();
    }

    private clearSyntheticBatchAnalysisState() {
        this.analysisQueueBaselineTotal = 0;
        this.deps.jobProgress.remove?.(ANALYSIS_QUEUE_JOB_ID);
        this.deps.notificationCenter.remove(ANALYSIS_QUEUE_JOB_ID);
    }

    private reconcileReclassifyFromDetectionUpdate(data: SseData) {
        if (!data || typeof data !== 'object') return;
        const eventId = typeof data.frigate_event === 'string' ? data.frigate_event.trim() : '';
        if (!eventId) return;
        const statusRaw = data.video_classification_status;
        const status = typeof statusRaw === 'string' ? statusRaw.trim().toLowerCase() : '';
        if (!status) return;

        const isTracked = this.activeReclassifyEvents.has(eventId) || this.reclassifyProgressByEvent.has(eventId);
        if (!isTracked) return;

        const prior = this.reclassifyProgressByEvent.get(eventId);
        const current = prior?.current ?? 0;
        const total = prior?.total ?? 0;
        const route = `/events?event=${encodeURIComponent(eventId)}`;
        const title = this.deps.t('actions.reclassify');

        if (status === 'completed') {
            this.deps.jobProgress.markCompleted({
                id: `reclassify:${eventId}`,
                kind: 'reclassify',
                title,
                message: this.deps.t('notifications.event_reclassify'),
                route,
                current,
                total,
                source: 'sse'
            });
            this.clearReclassifyProgressNotification(eventId);
            return;
        }

        if (status === 'failed' || status === 'error') {
            const activeStrategy = this.activeReclassifyEvents.get(eventId);
            if (activeStrategy?.strategy === 'snapshot' && activeStrategy.fallbackFrom === 'video') {
                return;
            }
            const errorMessage = typeof data.video_classification_error === 'string' && data.video_classification_error.trim().length > 0
                ? data.video_classification_error.trim()
                : 'Unknown error';
            this.deps.jobProgress.markFailed({
                id: `reclassify:${eventId}`,
                kind: 'reclassify',
                title,
                message: this.deps.t('notifications.reclassify_failed', { message: errorMessage }),
                route,
                current,
                total,
                source: 'sse'
            });
            this.clearReclassifyProgressNotification(eventId);
            return;
        }

        if (status === 'processing') {
            this.reclassifyLastUpdateByEvent.set(eventId, Date.now());
            this.deps.jobProgress.upsertRunning({
                id: `reclassify:${eventId}`,
                kind: 'reclassify',
                title,
                message: total > 0
                    ? this.deps.t('notifications.event_reclassify_progress', {
                        current: current.toLocaleString(),
                        total: total.toLocaleString()
                    })
                    : undefined,
                route,
                current,
                total,
                source: 'sse'
            });
        }
    }

    private resolveReclassifySpeciesLabel(label: string | null): string {
        const trimmed = typeof label === 'string' ? label.trim() : '';
        // Configured custom unknown_bird_labels are normalized on the backend by
        // resolve_notification_display_name(); client fallback covers default placeholders.
        if (!trimmed || isUnknownBirdLabel(trimmed)) {
            return this.deps.t('common.unknown_bird', { default: 'Unknown bird' });
        }
        return trimmed;
    }

    private addReclassifyNotification(eventId: string, label: string | null, noResult: boolean = false) {
        if (!this.deps.shouldNotify()) return;
        const speciesLabel = noResult ? null : this.resolveReclassifySpeciesLabel(label);
        const id = `reclassify:${eventId}`;
        const signature = `${eventId}|${noResult ? 'no_result' : speciesLabel ?? 'unknown'}`;
        if (!this.deps.applyNotificationPolicy(id, signature, 1500)) return;
        const title = this.deps.t('notifications.event_reclassify');
        const message = noResult
            ? this.deps.t('notifications.reclassify_no_result')
            : this.deps.t('notifications.event_reclassify_desc', { species: speciesLabel });
        this.deps.notificationCenter.upsert({
            id,
            type: 'update',
            title,
            message,
            timestamp: Date.now(),
            read: false,
            meta: {
                source: 'sse',
                route: `/events?event=${encodeURIComponent(eventId)}`,
                event_id: eventId,
                open_label: this.deps.t('notifications.open_action')
            }
        });
    }

    private markReclassifyStarted(eventId: string, totalFrames: number = 0, strategy?: string) {
        if (!eventId) return;
        const normalizedTotal = Number.isFinite(totalFrames) ? Math.max(0, Math.floor(totalFrames)) : 0;
        if (!this.activeReclassifyEvents.has(eventId) && this.activeReclassifyEvents.size === 0) {
            this.reclassifyStartedCount = 0;
            this.reclassifyCompletedCount = 0;
        }
        if (!this.activeReclassifyEvents.has(eventId)) {
            this.reclassifyStartedCount += 1;
        }
        this.activeReclassifyEvents.set(eventId, { strategy });
        this.reclassifyLastUpdateByEvent.set(eventId, Date.now());
        if (!this.reclassifyProgressByEvent.has(eventId)) {
            this.reclassifyProgressByEvent.set(eventId, { current: 0, total: normalizedTotal });
        }
    }

    private markReclassifyCompleted(eventId: string) {
        const wasActive = this.activeReclassifyEvents.delete(eventId);
        this.reclassifyProgressByEvent.delete(eventId);
        this.reclassifyLastUpdateByEvent.delete(eventId);
        if (wasActive) {
            this.reclassifyCompletedCount = Math.min(this.reclassifyStartedCount, this.reclassifyCompletedCount + 1);
        }
    }

    private updateReclassifyProgress(eventId: string, current: number, total: number) {
        if (!this.deps.shouldNotify()) return;
        if (!eventId) return;
        const parsedCurrent = Number.isFinite(current) ? Math.max(0, Math.floor(current)) : 0;
        const parsedTotal = Number.isFinite(total) ? Math.max(0, Math.floor(total)) : 0;
        
        const existingMeta = this.activeReclassifyEvents.get(eventId);
        if (!existingMeta) {
            this.markReclassifyStarted(eventId, parsedTotal);
        }
        this.reclassifyLastUpdateByEvent.set(eventId, Date.now());

        if (parsedCurrent <= 0 && parsedTotal <= 0) return;

        const normalizedTotal = parsedTotal > 0 ? parsedTotal : Math.max(1, parsedCurrent);
        const normalizedCurrent = Math.min(normalizedTotal, parsedCurrent);
        this.reclassifyProgressByEvent.set(eventId, { current: normalizedCurrent, total: normalizedTotal });

        const strategy = this.activeReclassifyEvents.get(eventId)?.strategy;
        const isBatch = strategy === 'auto_video';

        if (isBatch) {
            this.deps.jobProgress.remove?.(`reclassify:${eventId}`);
            return;
        }

        const notificationId = `reclassify:progress:${eventId}`;
        const signature = `single|${eventId}|${normalizedCurrent}|${normalizedTotal}`;
        if (!this.deps.applyNotificationPolicy(notificationId, signature, 1200)) return;

        this.deps.jobProgress.upsertRunning({
            id: `reclassify:${eventId}`,
            kind: 'reclassify',
            title: this.deps.t('actions.reclassify'),
            message: this.deps.t('notifications.event_reclassify_progress', {
                current: normalizedCurrent.toLocaleString(),
                total: normalizedTotal.toLocaleString()
            }),
            route: `/events?event=${encodeURIComponent(eventId)}`,
            current: normalizedCurrent,
            total: normalizedTotal,
            source: 'sse'
        });
        this.deps.notificationCenter.upsert({
            id: notificationId,
            type: 'process',
            title: this.deps.t('actions.reclassify'),
            message: this.deps.t('notifications.event_reclassify_progress', {
                current: normalizedCurrent.toLocaleString(),
                total: normalizedTotal.toLocaleString()
            }),
            timestamp: Date.now(),
            read: false,
            meta: {
                source: 'sse',
                route: `/events?event=${encodeURIComponent(eventId)}`,
                event_id: eventId,
                current: normalizedCurrent,
                total: normalizedTotal,
                open_label: this.deps.t('notifications.open_action')
            }
        });
    }

    private clearReclassifyProgressNotification(eventId: string) {
        const strategy = this.activeReclassifyEvents.get(eventId)?.strategy;
        this.markReclassifyCompleted(eventId);

        if (strategy !== 'auto_video') {
            this.deps.notificationCenter.remove(`reclassify:progress:${eventId}`);
        }

        if (this.activeReclassifyEvents.size <= 0) {
            this.removeClipProgressNotifications();
            this.reclassifyStartedCount = 0;
            this.reclassifyCompletedCount = 0;
            this.reclassifyProgressByEvent.clear();
            this.reclassifyLastUpdateByEvent.clear();
        }
    }

    private updateBackfillNotification(payload: SsePayload) {
        if (!this.deps.shouldNotify()) return;
        if (!payload || typeof payload !== 'object') return;
        const data = payload.data ?? {};
        const jobId = data.id ?? data.job_id ?? 'unknown';
        const kind = data.kind ?? 'detections';
        const isWeather = kind === 'weather';
        const total = Number.isFinite(Number(data.total)) ? Math.max(0, Math.floor(Number(data.total))) : 0;
        const processed = Number.isFinite(Number(data.processed)) ? Math.max(0, Math.floor(Number(data.processed))) : 0;
        const updated = Number.isFinite(Number(data.updated))
            ? Math.max(0, Math.floor(Number(data.updated)))
            : 0;
        const newDetections = isWeather ? undefined : Number.isFinite(Number(data.new_detections))
            ? Math.max(0, Math.floor(Number(data.new_detections)))
            : 0;
        const skipped = Number.isFinite(Number(data.skipped)) ? Math.max(0, Math.floor(Number(data.skipped))) : 0;
        const errors = Number.isFinite(Number(data.errors)) ? Math.max(0, Math.floor(Number(data.errors))) : 0;
        const normalizedTotal = total > 0 ? total : 0;

        let title = isWeather ? this.deps.t('notifications.event_weather_backfill') : this.deps.t('notifications.event_backfill');
        if (payload.type === 'backfill_complete') {
            title = isWeather ? this.deps.t('notifications.event_weather_backfill_done') : this.deps.t('notifications.event_backfill_done');
        }
        if (payload.type === 'backfill_failed') {
            title = isWeather ? this.deps.t('notifications.event_weather_backfill_failed') : this.deps.t('notifications.event_backfill_failed');
        }

        const countedText = (key: string, values: Record<string, number>): string => this.deps.t(key, values);
        let message = '';
        if (payload.type === 'backfill_progress' || payload.type === 'backfill_started') {
            message = resolveRunningBackfillMessage(
                {
                    status: 'running',
                    message: typeof data.message === 'string' ? data.message : ''
                },
                describeBackfillProgress(countedText, processed, normalizedTotal, updated, skipped, errors, newDetections)
            );
        } else if (payload.type === 'backfill_complete') {
            // A finished job is summed up from its counts, in the reader's language. The server's
            // own sentence is English and is not the copy; a reason it gives beyond the counts follows.
            message = withOutcomeNote(
                describeBackfillProgress(countedText, processed, normalizedTotal, updated, skipped, errors, newDetections, true),
                typeof data.message === 'string' ? data.message : null,
                (key, values) => this.deps.t(key, values)
            );
        } else if (payload.type === 'backfill_failed') {
            message = formatTerminalBackfillMessage(
                isWeather ? 'weather' : 'detections',
                data.message,
                isWeather ? this.deps.t('notifications.event_weather_backfill_failed') : this.deps.t('notifications.event_backfill_failed')
            );
        }

        const id = `backfill:${kind}:${jobId}`;
        const legacyId = `backfill:${jobId}`;
        if (legacyId !== id) {
            this.deps.notificationCenter.remove(legacyId);
        }
        const signature = `${payload.type}|${jobId}|${processed}|${total}|${newDetections}|${updated}|${skipped}|${errors}`;
        const throttleMs = payload.type === 'backfill_progress' ? 1200 : 0;
        if (!this.deps.applyNotificationPolicy(id, signature, throttleMs)) return;
        const isTerminal = payload.type === 'backfill_complete' || payload.type === 'backfill_failed';
        const jobTitle = isWeather ? this.deps.t('notifications.event_weather_backfill') : this.deps.t('notifications.event_backfill');
        const progressTotal = total > 0 ? total : (isTerminal ? processed : 0);
        const progressMessage = resolveRunningBackfillMessage(
            {
                status: 'running',
                message: typeof data.message === 'string' ? data.message : ''
            },
            describeBackfillProgress(countedText, processed, normalizedTotal, updated, skipped, errors, newDetections)
        );
        if (payload.type === 'backfill_failed') {
            this.deps.jobProgress.markFailed({
                id,
                kind: isWeather ? 'weather_backfill' : 'backfill',
                // A backfill row carries the server's own job id, so the server's count already includes it.
                serverJobId: id,
                title: jobTitle,
                message,
                route: '/settings',
                current: processed,
                total: progressTotal,
                source: 'sse'
            });
        } else if (payload.type === 'backfill_complete') {
            this.deps.jobProgress.markCompleted({
                id,
                kind: isWeather ? 'weather_backfill' : 'backfill',
                // A backfill row carries the server's own job id, so the server's count already includes it.
                serverJobId: id,
                title: jobTitle,
                message,
                route: '/settings',
                current: processed,
                total: progressTotal,
                source: 'sse'
            });
        } else {
            this.deps.jobProgress.upsertRunning({
                id,
                kind: isWeather ? 'weather_backfill' : 'backfill',
                // A backfill row carries the server's own job id, so the server's count already includes it.
                serverJobId: id,
                title: jobTitle,
                message: progressMessage,
                route: '/settings',
                current: processed,
                total: progressTotal,
                source: 'sse'
            });
        }

        this.deps.notificationCenter.upsert({
            id,
            type: isTerminal ? 'update' : 'process',
            title,
            message,
            timestamp: Date.now(),
            read: isTerminal,
            meta: {
                source: 'sse',
                route: '/settings',
                kind,
                processed,
                total: normalizedTotal
            }
        });
    }
}
