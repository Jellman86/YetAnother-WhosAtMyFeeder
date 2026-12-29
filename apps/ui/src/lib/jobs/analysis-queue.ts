import type { AnalysisStatus } from '../api/maintenance';
import type { JobProgressItem } from '../stores/job_progress.svelte';
import type { QueueTelemetryByKind } from './pipeline';
import type { ServerJobCounts } from './presenter';

/**
 * The video analysis queue as one job. Its row in the jobs store holds the depth and the progress
 * from the pushed status, and both the banner and Notifications read that row, so they cannot
 * describe one queue differently (#1328).
 */
export const ANALYSIS_QUEUE_JOB_ID = 'reclassify:progress';
export const ANALYSIS_QUEUE_KIND = 'reclassify_batch';

/** The kinds of clip that share the queue. The server lists each clip; the queue's row counts them all. */
const QUEUED_CLIP_KINDS: ReadonlySet<string> = new Set(['auto_video', 'video_analysis', 'reclassify']);

export interface AnalysisQueueDepth {
    queued: number;
    running: number;
    /** Waiting in the database to enter the queue, as last counted. Never part of the progress total. */
    waiting: number;
}

function count(value: unknown): number {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? Math.max(0, Math.floor(parsed)) : 0;
}

export function readAnalysisQueueDepth(status: AnalysisStatus): AnalysisQueueDepth {
    return { queued: count(status.pending), running: count(status.active), waiting: count(status.durable_backlog) };
}

export function isAnalysisQueueEmpty(depth: AnalysisQueueDepth): boolean {
    return depth.queued + depth.running + depth.waiting === 0;
}

export interface BannerWork {
    activeJobs: JobProgressItem[];
    queueByKind: QueueTelemetryByKind;
    server: ServerJobCounts | undefined;
}

export interface BannerWorkInput extends BannerWork {
    /** Every lane the server reports, routine ones included. */
    serverLanes: QueueTelemetryByKind;
    /** Events the server lists as work, so a clip followed over the stream is known to be queued. */
    serverEventIds: ReadonlySet<string>;
    /** The queue's worker and pressure readings from the same status. */
    telemetry: QueueTelemetryByKind[string] | undefined;
}

function eventIdOf(job: JobProgressItem): string {
    return job.id.slice(job.id.indexOf(':') + 1);
}

/**
 * Puts the analysis queue's one row in place of the clips it counts. A clip the owner asked for that
 * is the whole queue keeps its own row: it has a name and a frame count, and is no batch.
 */
export function foldAnalysisQueue(input: BannerWorkInput): BannerWork {
    const { activeJobs, queueByKind, server, serverLanes, serverEventIds, telemetry } = input;
    const queueJob = activeJobs.find((job) => job.id === ANALYSIS_QUEUE_JOB_ID);
    const queue = queueJob?.queue;
    // A row that stopped hearing from the server no longer knows the depth, so it claims none.
    if (!queueJob || !queue || queueJob.status === 'stale') return { activeJobs, queueByKind, server };

    const isQueuedClip = (job: JobProgressItem): boolean => QUEUED_CLIP_KINDS.has(job.kind)
        && (job.source === 'system' || job.serverJobId !== undefined || serverEventIds.has(eventIdOf(job)));
    const announcedClips = activeJobs.filter((job) => QUEUED_CLIP_KINDS.has(job.kind) && job.source === 'system');
    if (queueJob.total === 1 && queue.waiting === 0 && announcedClips.length === 1) {
        return { activeJobs: activeJobs.filter((job) => job !== queueJob), queueByKind, server };
    }

    const otherLanes = Object.entries(queueByKind).filter(([kind]) => !QUEUED_CLIP_KINDS.has(kind));
    // The counts hold the clips the server announces, and the automatic lane where the banner shows
    // it; the queue's own count replaces them all.
    const announced = [serverLanes.video_analysis, serverLanes.reclassify, queueByKind.auto_video];
    const without = (total: number, counted: (number | undefined)[]): number =>
        Math.max(0, total - counted.reduce<number>((sum, value) => sum + (value ?? 0), 0));
    return {
        activeJobs: activeJobs.filter((job) => !isQueuedClip(job)),
        queueByKind: {
            ...Object.fromEntries(otherLanes),
            [ANALYSIS_QUEUE_KIND]: {
                updatedAt: queueJob.updatedAt,
                ...telemetry,
                queued: queue.queued,
                running: queue.running,
                durableBacklog: queue.waiting,
                queueDepthKnown: true
            }
        },
        server: server && {
            running: without(server.running, announced.map((lane) => lane?.running)) + queue.running,
            queued: without(server.queued, announced.map((lane) => lane?.queued)) + queue.queued,
            progress: null,
            browserOnly: server.browserOnly.filter((job) => !isQueuedClip(job))
        }
    };
}
