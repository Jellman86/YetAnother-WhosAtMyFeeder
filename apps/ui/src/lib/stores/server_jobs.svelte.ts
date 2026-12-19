import { get } from 'svelte/store';
import { _, locale } from 'svelte-i18n';
import type { JobsSnapshot, ServerJob } from '../api/jobs';
import type { QueueTelemetryByKind } from '../jobs/pipeline';
import type { JobProgressItem } from './job_progress.svelte';

function parseTimestamp(value: string | null | undefined, fallback: number): number {
    if (!value) return fallback;
    const parsed = Date.parse(value);
    return Number.isFinite(parsed) ? parsed : fallback;
}

function parseOptionalTimestamp(value: string | null | undefined): number | null {
    if (!value) return null;
    const parsed = Date.parse(value);
    return Number.isFinite(parsed) ? parsed : null;
}

function titleForJob(job: ServerJob): string {
    // A Frigate event id is an identifier, not a title. Naming the work is what tells an owner
    // whether a row matters to them; the event it belongs to is reachable by opening the row.
    const words = job.kind.replace(/_/g, ' ');
    const humanKind = words.charAt(0).toUpperCase() + words.slice(1);
    // A poll can materialize jobs before the locale finishes loading, and formatting then throws.
    if (!get(locale)) return humanKind;
    return get(_)(`jobs.kind_${job.kind}`, { default: humanKind });
}

/** Every step the server reports as a token, in words. */
const PHASE_LABELS: ReadonlyMap<string, { key: string; fallback: string }> = new Map([
    ['waiting', { key: 'jobs.activity_waiting', fallback: 'Waiting for a worker' }],
    ['preparing', { key: 'jobs.phase_preparing', fallback: 'Getting ready to analyse the clip' }],
    ['analyzing', { key: 'jobs.activity_reclassify_running', fallback: 'Analysing clips' }],
    ['updating_photo', { key: 'jobs.phase_updating_photo', fallback: 'Updating photograph' }],
    ['waiting_for_clip', { key: 'jobs.phase_waiting_for_clip', fallback: 'Waiting for the clip from Frigate' }],
    ['waiting_for_worker', { key: 'jobs.phase_waiting_for_worker', fallback: 'Waiting for worker recovery' }],
    ['waiting_for_frigate', { key: 'jobs.phase_waiting_for_frigate', fallback: 'Waiting for Frigate to answer' }],
    ['selecting_best_frame', { key: 'jobs.activity_selecting_best_frame', fallback: 'Choosing the best-quality frame' }],
    ['fetching_media', { key: 'jobs.activity_fetching_media', fallback: 'Fetching retained media' }],
    ['archiving', { key: 'jobs.phase_archiving', fallback: 'Saving the photograph and clip' }],
    ['processing', { key: 'jobs.activity_processing', fallback: 'Processing work' }]
]);
const UNNAMED_PHASE = { key: 'jobs.activity_processing', fallback: 'Processing work' };
const TOKEN = /^[a-z][a-z0-9]*(?:[_-][a-z0-9]+)*$/;

let activeLocale = $state<string | null>(get(locale) ?? null);
locale.subscribe((value) => {
    activeLocale = value ?? null;
});

/**
 * The step in words, never as its token. A finished import reports a sentence instead, which is
 * kept. A step with no words here is only described as work while it runs, and left out once the
 * job is over, when the row's own state says how it ended.
 */
function phaseInWords(job: ServerJob): string | undefined {
    const phase = job.phase;
    if (!phase) return undefined;
    const over = job.status === 'completed' || job.status === 'failed';
    const label = PHASE_LABELS.get(phase) ?? (TOKEN.test(phase) && !over ? UNNAMED_PHASE : undefined);
    if (label) return get(locale) ? get(_)(label.key, { default: label.fallback }) : label.fallback;
    return TOKEN.test(phase) ? undefined : phase;
}

/** Two jobs of one kind look identical without it, so the event stays visible as detail. */
function detailForJob(job: ServerJob): string | undefined {
    const parts = [phaseInWords(job), job.event_id].filter((part): part is string => Boolean(part));
    return parts.length > 0 ? parts.join(' \u00b7 ') : undefined;
}

function toProgressItem(
    job: ServerJob,
    capturedAt: number,
    previous?: JobProgressItem
): JobProgressItem {
    const reportedStartedAt = parseTimestamp(job.created_at, capturedAt);
    const startedAt = previous ? Math.min(previous.startedAt, reportedStartedAt) : reportedStartedAt;
    const reportedUpdatedAt = parseTimestamp(job.updated_at, startedAt);
    const updatedAt = previous ? Math.max(previous.updatedAt, reportedUpdatedAt) : reportedUpdatedAt;
    const terminal = job.status === 'completed' || job.status === 'failed';
    const reportedCurrent = Math.max(0, Math.floor(job.current ?? 0));
    const reportedTotal = Math.max(0, Math.floor(job.total ?? 0));
    const current = previous ? Math.max(previous.current, reportedCurrent) : reportedCurrent;
    const total = previous ? Math.max(previous.total, reportedTotal, current) : Math.max(reportedTotal, current);
    return {
        id: job.id,
        kind: job.kind,
        title: titleForJob(job),
        message: detailForJob(job),
        route: job.route ?? undefined,
        status: job.status === 'failed'
            ? 'failed'
            : terminal
                ? 'completed'
                : job.status === 'stale'
                    ? 'stale'
                    : job.status === 'queued' || job.status === 'retrying'
                        ? 'queued'
                        : 'running',
        current,
        total,
        startedAt,
        updatedAt,
        finishedAt: terminal ? parseTimestamp(job.finished_at, updatedAt) : undefined,
        source: 'system',
        phase: job.phase,
        unit: job.unit,
        visibility: job.visibility
    };
}

function correlationEventId(job: JobProgressItem): string | null {
    if (job.id.startsWith('reclassify:') && !job.id.startsWith('reclassify:progress')) {
        return job.id.slice('reclassify:'.length) || null;
    }
    if (job.id.startsWith('video:')) return job.id.slice('video:'.length) || null;
    return null;
}

/** The server's jobs, as the pushed status snapshot last reported them. */
export class ServerJobsStore {
    snapshot = $state.raw<JobsSnapshot | null>(null);
    /** Finished server job ids dismissed by the owner, keyed by their terminal timestamp so a newer run reappears. */
    private dismissedHistory = $state.raw<ReadonlyMap<string, number>>(new Map());
    private materializedSnapshot: JobsSnapshot | null = null;
    private materializedLocale: string | null = null;
    private materializedActive: JobProgressItem[] = [];
    private materializedHistory: JobProgressItem[] = [];
    private previousById = new Map<string, JobProgressItem>();

    ingest(snapshot: JobsSnapshot): void {
        this.snapshot = snapshot;
        if (this.dismissedHistory.size > 0) {
            const presentIds = new Set(snapshot.items.map((job) => job.id));
            let changed = false;
            const next = new Map<string, number>();
            for (const [id, dismissedAt] of this.dismissedHistory) {
                if (presentIds.has(id)) next.set(id, dismissedAt);
                else changed = true;
            }
            if (changed) this.dismissedHistory = next;
        }
    }

    clear(): void {
        this.snapshot = null;
        this.dismissedHistory = new Map();
    }

    private materializeSnapshot(): void {
        const snapshot = this.snapshot;
        const currentLocale = activeLocale ?? get(locale) ?? null;
        if (snapshot === this.materializedSnapshot && currentLocale === this.materializedLocale) return;
        this.materializedSnapshot = snapshot;
        this.materializedLocale = currentLocale;
        if (!snapshot) {
            this.materializedActive = [];
            this.materializedHistory = [];
            this.previousById.clear();
            return;
        }

        const capturedAt = parseTimestamp(snapshot.captured_at, Date.now());
        const nextById = new Map<string, JobProgressItem>();
        for (const job of snapshot.items) {
            const item = toProgressItem(job, capturedAt, this.previousById.get(job.id));
            nextById.set(item.id, item);
        }
        this.previousById = nextById;
        const items = [...nextById.values()];
        this.materializedActive = items.filter((job) => job.status !== 'completed' && job.status !== 'failed');
        this.materializedHistory = items.filter((job) => job.status === 'completed' || job.status === 'failed');
    }

    get activeJobs(): JobProgressItem[] {
        this.materializeSnapshot();
        return this.materializedActive;
    }

    get historyJobs(): JobProgressItem[] {
        this.materializeSnapshot();
        if (this.dismissedHistory.size === 0) return this.materializedHistory;
        return this.materializedHistory.filter((job) => {
            const dismissedAt = this.dismissedHistory.get(job.id);
            if (dismissedAt === undefined) return true;
            return (job.finishedAt ?? job.updatedAt) > dismissedAt;
        });
    }

    /** Hides finished server jobs currently shown in the timeline, preserving active jobs and returning entries for undo. */
    clearHistory(): Array<readonly [string, number]> {
        const visibleHistory = this.historyJobs;
        if (visibleHistory.length === 0) return [];
        const next = new Map(this.dismissedHistory);
        const dismissed: Array<readonly [string, number]> = [];
        for (const job of visibleHistory) {
            const stamp = job.finishedAt ?? job.updatedAt;
            next.set(job.id, stamp);
            dismissed.push([job.id, stamp] as const);
        }
        this.dismissedHistory = next;
        return dismissed;
    }

    /** Restores finished server jobs previously hidden by `clearHistory`. */
    restoreHistory(entries: ReadonlyArray<readonly [string, number]>): void {
        if (entries.length === 0 || this.dismissedHistory.size === 0) return;
        const next = new Map(this.dismissedHistory);
        let changed = false;
        for (const [id, stamp] of entries) {
            if (next.get(id) === stamp) {
                next.delete(id);
                changed = true;
            }
        }
        if (changed) this.dismissedHistory = next;
    }

    get queueByKind(): QueueTelemetryByKind {
        const capturedAt = parseTimestamp(this.snapshot?.captured_at, Date.now());
        return Object.fromEntries((this.snapshot?.lanes ?? []).map((lane) => [
            lane.kind,
            {
                queued: Math.max(0, Math.floor(lane.queued ?? 0)),
                durableBacklog: lane.durable_backlog,
                durableBacklogCountedAt: parseOptionalTimestamp(lane.durable_backlog_counted_at),
                running: Math.max(0, Math.floor(lane.running ?? 0)),
                queueDepthKnown: true,
                updatedAt: capturedAt,
                maxConcurrentConfigured: lane.max_concurrent_configured ?? undefined,
                maxConcurrentEffective: lane.max_concurrent_effective ?? undefined,
                throttledForLivePressure: lane.blocker === 'waiting_for_live_detections'
            }
        ]));
    }

    mergeActive(localJobs: JobProgressItem[], prominentOnly = false): JobProgressItem[] {
        const serverJobs = this.activeJobs.filter((job) => !prominentOnly || job.visibility === 'prominent');
        const localByEventId = new Map(
            localJobs
                .map((job) => [correlationEventId(job), job] as const)
                .filter((entry): entry is [string, JobProgressItem] => Boolean(entry[0]))
        );
        // A backfill the browser watches over the stream and the same backfill in the server
        // snapshot share an id; they are one job, whichever side reported last.
        const localById = new Map(localJobs.map((job) => [job.id, job] as const));
        const reconciledServerJobs = serverJobs.map((serverJob) => {
            const eventId = correlationEventId(serverJob);
            const localJob = (eventId ? localByEventId.get(eventId) : undefined) ?? localById.get(serverJob.id);
            if (!localJob) return serverJob;
            const current = Math.max(serverJob.current, localJob.current);
            const total = Math.max(serverJob.total, localJob.total, current);
            return {
                ...serverJob,
                current,
                total,
                startedAt: Math.min(serverJob.startedAt, localJob.startedAt),
                updatedAt: Math.max(serverJob.updatedAt, localJob.updatedAt),
                ratePerMinute: localJob.ratePerMinute ?? serverJob.ratePerMinute,
                etaSeconds: localJob.etaSeconds ?? serverJob.etaSeconds
            };
        });
        return [...reconciledServerJobs, ...this.withoutServerJobs(localJobs, reconciledServerJobs)];
    }

    /**
     * The jobs only this browser owns: rows that follow no server job. Ownership is carried by the
     * row (`serverJobId`, set where the row starts following server work), never inferred from a
     * job's absence in the server's list, which stops at a hundred while its lane totals count
     * every job. The banner adds these to the server's own totals.
     */
    browserOnlyActive(localJobs: JobProgressItem[]): JobProgressItem[] {
        return localJobs.filter((job) => !job.serverJobId);
    }

    private withoutServerJobs(localJobs: JobProgressItem[], serverJobs: JobProgressItem[]): JobProgressItem[] {
        const serverEventIds = new Set(serverJobs.map(correlationEventId).filter((id): id is string => Boolean(id)));
        const serverIds = new Set(serverJobs.map((job) => job.id));
        return localJobs.filter((job) => {
            if (serverIds.has(job.id)) return false;
            const eventId = correlationEventId(job);
            return !eventId || !serverEventIds.has(eventId);
        });
    }

    mergeHistory(localJobs: JobProgressItem[]): JobProgressItem[] {
        const byId = new Map(localJobs.map((job) => [job.id, job]));
        for (const job of this.historyJobs) byId.set(job.id, job);
        return [...byId.values()];
    }
}

export const serverJobsStore = new ServerJobsStore();
