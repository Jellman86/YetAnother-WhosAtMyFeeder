import type { JobProgressItem } from '../stores/job_progress.svelte';

interface QueueTelemetrySnapshot {
    queued: number;
    durableBacklog?: number;
    durableBacklogCountedAt?: number | null;
    running?: number;
    queueDepthKnown: boolean;
    updatedAt: number;
    maxConcurrentConfigured?: number;
    maxConcurrentEffective?: number;
    mqttPressureLevel?: string;
    throttledForMqttPressure?: boolean;
    throttledForLivePressure?: boolean;
    liveInFlight?: number;
    liveQueued?: number;
    mqttInFlight?: number;
    mqttInFlightCapacity?: number;
}

export type QueueTelemetryByKind = Record<string, QueueTelemetrySnapshot>;

export interface JobPipelineKindRow {
    kind: string;
    queued: number | null;
    durableBacklog: number;
    durableBacklogCountedAt: number | null;
    queueDepthKnown: boolean;
    running: number;
    stale: number;
    completed: number;
    failed: number;
    queueUpdatedAt: number | null;
    maxConcurrentConfigured: number | null;
    maxConcurrentEffective: number | null;
    mqttPressureLevel: string | null;
    throttledForMqttPressure: boolean;
    throttledForLivePressure: boolean;
    liveInFlight: number | null;
    liveQueued: number | null;
    mqttInFlight: number | null;
    mqttInFlightCapacity: number | null;
}

export interface JobPipelineModel {
    lanes: {
        queuedKnown: number;
        queuedUnknownKinds: number;
        running: number;
        completed: number;
        failed: number;
    };
    kinds: JobPipelineKindRow[];
}

interface MutableCounters {
    running: number;
    stale: number;
    completed: number;
    failed: number;
}

const NON_QUEUED_KINDS = new Set([
    'backfill',
    'weather_backfill',
    'taxonomy_sync'
]);

function normalizeCount(value: unknown): number {
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return 0;
    return Math.max(0, Math.floor(parsed));
}

function normalizeTimestamp(value: unknown): number | null {
    if (typeof value !== 'number' || !Number.isFinite(value)) return null;
    return value;
}

function normalizeKind(value: unknown): string {
    if (typeof value !== 'string') return 'job';
    const trimmed = value.trim();
    return trimmed.length > 0 ? trimmed : 'job';
}

const KIND_DISPLAY_ORDER = [
    'reclassify_batch',
    'reclassify',
    'auto_video',
    'video_analysis',
    'high_quality_snapshot',
    'full_visit',
    'backfill',
    'weather_backfill',
    'taxonomy_sync'
] as const;

const KIND_DISPLAY_RANK = new Map<string, number>(KIND_DISPLAY_ORDER.map((kind, index) => [kind, index]));

export function buildJobsPipelineModel(
    activeJobs: JobProgressItem[],
    historyJobs: JobProgressItem[],
    queueByKind: QueueTelemetryByKind = {}
): JobPipelineModel {
    const countersByKind = new Map<string, MutableCounters>();

    const ensure = (kind: string): MutableCounters => {
        const key = normalizeKind(kind);
        const existing = countersByKind.get(key);
        if (existing) return existing;
        const created: MutableCounters = {
            running: 0,
            stale: 0,
            completed: 0,
            failed: 0
        };
        countersByKind.set(key, created);
        return created;
    };

    const shouldSuppressKind = (kind: string): boolean => {
        return false;
    };

    for (const item of activeJobs) {
        if (shouldSuppressKind(item.kind)) continue;
        const counters = ensure(item.kind);
        // The row that stands for a queue is not a job beside it: the lane counts what the queue runs.
        if (item.queue && queueByKind[item.kind]?.queueDepthKnown) continue;
        if (item.status === 'queued') {
            continue;
        } else if (item.status === 'stale') {
            counters.stale += 1;
        } else {
            counters.running += 1;
        }
    }

    for (const item of historyJobs) {
        if (shouldSuppressKind(item.kind)) continue;
        const counters = ensure(item.kind);
        if (item.status === 'failed') {
            counters.failed += 1;
        } else if (item.status === 'completed') {
            counters.completed += 1;
        }
    }

    for (const kind of Object.keys(queueByKind)) {
        ensure(kind);
    }

    const kinds: JobPipelineKindRow[] = [];
    let queuedKnown = 0;
    let queuedUnknownKinds = 0;
    let running = 0;
    let completed = 0;
    let failed = 0;

    for (const [kind, counters] of countersByKind.entries()) {
        const queue = queueByKind[kind];
        const nonQueuedKind = NON_QUEUED_KINDS.has(kind);
        const queueDepthKnown = nonQueuedKind || (queue?.queueDepthKnown === true);
        const queued = queueDepthKnown
            ? (nonQueuedKind ? 0 : normalizeCount(queue?.queued))
            : null;
        const durableBacklog = normalizeCount(queue?.durableBacklog);
        const runningFromQueue = normalizeCount(queue?.running);
        const runningCount = Math.max(counters.running, runningFromQueue);
        const hasJobActivity = runningCount > 0 || counters.completed > 0 || counters.failed > 0;
        const hasQueuePressure = (queued ?? 0) > 0 || runningFromQueue > 0 || durableBacklog > 0;

        // Hide idle queue-only rows (for example, reclassify queue reported at 0/0 after clear-all).
        if (!hasJobActivity && !hasQueuePressure) {
            continue;
        }

        const row: JobPipelineKindRow = {
            kind,
            queued,
            durableBacklog,
            durableBacklogCountedAt: normalizeTimestamp(queue?.durableBacklogCountedAt),
            queueDepthKnown,
            running: runningCount,
            stale: counters.stale,
            completed: counters.completed,
            failed: counters.failed,
            queueUpdatedAt: queue ? normalizeCount(queue.updatedAt) : null,
            maxConcurrentConfigured: queue ? normalizeCount(queue.maxConcurrentConfigured) || null : null,
            maxConcurrentEffective: queue ? normalizeCount(queue.maxConcurrentEffective) || null : null,
            mqttPressureLevel: typeof queue?.mqttPressureLevel === 'string' && queue.mqttPressureLevel.trim().length > 0
                ? queue.mqttPressureLevel.trim().toLowerCase()
                : null,
            throttledForMqttPressure: queue?.throttledForMqttPressure === true,
            throttledForLivePressure: queue?.throttledForLivePressure === true,
            liveInFlight: queue ? normalizeCount(queue.liveInFlight) || null : null,
            liveQueued: queue ? normalizeCount(queue.liveQueued) || null : null,
            mqttInFlight: queue ? normalizeCount(queue.mqttInFlight) || null : null,
            mqttInFlightCapacity: queue ? normalizeCount(queue.mqttInFlightCapacity) || null : null
        };
        kinds.push(row);

        if (queued !== null) {
            queuedKnown += queued;
        } else {
            queuedUnknownKinds += 1;
        }
        running += row.running;
        completed += row.completed;
        failed += row.failed;
    }

    kinds.sort((a, b) => {
        // Counts change on every live update. A fixed operational order keeps lanes
        // (including taxonomy/enrichment work) in one place while those counts change.
        const diff = (KIND_DISPLAY_RANK.get(a.kind) ?? KIND_DISPLAY_ORDER.length)
            - (KIND_DISPLAY_RANK.get(b.kind) ?? KIND_DISPLAY_ORDER.length);
        if (diff !== 0) return diff;
        return a.kind.localeCompare(b.kind);
    });

    return {
        lanes: {
            queuedKnown,
            queuedUnknownKinds,
            running,
            completed,
            failed
        },
        kinds
    };
}
