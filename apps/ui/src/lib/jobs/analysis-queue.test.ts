import { beforeAll, beforeEach, describe, expect, it } from 'vitest';
import { getMessageFormatter, init } from 'svelte-i18n';
import type { JobsSnapshot } from '../api/jobs';
import type { SystemStatus } from '../api/status';
import { LiveUpdateCoordinator } from '../app/live-updates';
import { AnalysisQueueStatusStore } from '../stores/analysis_queue_status.svelte';
import { jobProgressStore } from '../stores/job_progress.svelte';
import { notificationCenter } from '../stores/notification_center.svelte';
import { ServerJobsStore } from '../stores/server_jobs.svelte';
import { buildTimelineItems, progressOf, showsProgress } from '../utils/notification-timeline';
import { ANALYSIS_QUEUE_JOB_ID, foldAnalysisQueue } from './analysis-queue';
import { buildJobsPipelineModel } from './pipeline';
import { buildGlobalProgressSummary, presentWorkLane, type JobsTranslateFn } from './presenter';

/**
 * One pushed status, read by the banner and by Notifications through the app's own stores: both
 * must say the same depth and progress for the analysis queue (#1328).
 */

type ServerItem = JobsSnapshot['items'][number];
type ServerLane = JobsSnapshot['lanes'][number];

const t: JobsTranslateFn = (key, values, fallback) => String(getMessageFormatter(fallback ?? key).format(values ?? {}));
const WORDS: Record<string, string> = {
    'settings.data.batch_analysis_title': 'Batch analysis',
    'settings.data.batch_analysis_pending': 'Pending',
    'settings.data.batch_analysis_active': 'Active',
    'settings.data.batch_analysis_circuit_open': 'Circuit breaker open',
    'settings.data.batch_analysis_complete': 'Batch analysis complete',
    'jobs.lane_waiting_count': '{count, number} waiting to enter the queue'
};
const KIND_LABELS: Record<string, string> = { reclassify_batch: 'Batch analysis', backfill: 'Import', reclassify: 'Reclassification' };
const kindLabel = (kind: string): string => KIND_LABELS[kind] ?? kind;

function clip(eventId: string, kind: 'auto_video' | 'video_analysis' | 'reclassify', status: 'running' | 'queued', current = 0): ServerItem {
    return {
        id: kind === 'reclassify' ? `reclassify:${eventId}` : `video:${eventId}`, event_id: eventId, kind, source: 'live', status,
        phase: status === 'running' ? 'analyzing' : 'waiting', current, total: 30, unit: 'frames',
        visibility: kind === 'auto_video' ? 'routine' : 'prominent'
    };
}

const IMPORT: ServerItem = {
    id: 'backfill:detections:one', event_id: null, kind: 'backfill', source: 'owner', status: 'running', phase: 'processing',
    current: 40, total: 100, unit: 'detections', visibility: 'prominent'
};

function lanesOf(items: ServerItem[], waiting: Record<string, number>): ServerLane[] {
    return [...new Set([...items.map((item) => item.kind), ...Object.keys(waiting)])].map((kind) => ({
        kind,
        queued: items.filter((item) => item.kind === kind && item.status === 'queued').length,
        running: items.filter((item) => item.kind === kind && item.status === 'running').length,
        completed: 0, failed: 0, durable_backlog: waiting[kind] ?? 0, durable_backlog_counted_at: null, state: 'running'
    }));
}

/** As `summarise_jobs` in the backend: one bar only for running work of one kind. */
function summarisedProgress(items: ServerItem[]): SystemStatus['jobs_summary']['progress'] {
    const running = items.filter((item) => item.visibility === 'prominent' && item.status === 'running');
    if (running.length === 0 || new Set(running.map((item) => item.kind)).size > 1) return null;
    return {
        current: running.reduce((sum, item) => sum + (item.current ?? 0), 0),
        total: running.reduce((sum, item) => sum + (item.total ?? 0), 0),
        unit: running[0].unit ?? 'items'
    };
}

class Page {
    readonly serverJobs = new ServerJobsStore();
    readonly queueStatus = new AnalysisQueueStatusStore();
    private summary: SystemStatus['jobs_summary'] = { running: 0, queued: 0, progress: null };
    private previous: SystemStatus | null = null;
    private readonly coordinator: LiveUpdateCoordinator;

    constructor(notifies = true) {
        this.coordinator = new LiveUpdateCoordinator({
            t: (key, values) => String(getMessageFormatter(WORDS[key] ?? key).format(values ?? {})),
            shouldNotify: () => notifies,
            hasOwnerAccess: () => notifies,
            applyNotificationPolicy: () => true,
            notificationCenter,
            jobProgress: jobProgressStore,
            detectionsStore: {
                setConnected: () => undefined, addDetection: () => undefined, updateDetection: () => undefined,
                removeDetection: () => undefined, startReclassification: () => undefined,
                updateReclassificationProgress: () => undefined, completeReclassification: () => undefined,
                failReclassification: () => undefined, markReclassificationStrategyChanged: () => undefined
            },
            announcer: { announce: () => undefined },
            accessibility: { liveAnnouncements: false },
            logger: { sseEvent: () => undefined, warn: () => undefined, error: () => undefined },
            nameLabel: (label) => label
        });
    }

    frame(eventId: string): void {
        this.coordinator.handlePayload({ type: 'reclassification_progress', data: { event_id: eventId, current_frame: 13, total_frames: 30 } });
    }

    finishClip(eventId: string): void {
        this.coordinator.handlePayload({ type: 'reclassification_completed', data: { event_id: eventId, results: [{ label: 'Robin', score: 0.9 }] } });
    }

    pruneStale(): void {
        this.coordinator.pruneStaleProcessNotifications();
    }

    resetForAccessChange(): void {
        this.coordinator.resetForAccessChange();
    }

    /** The server's status for these jobs: its queue, its lanes, and the summary of what it announces. */
    push(items: ServerItem[], options: { paused?: boolean; waiting?: Record<string, number>; instance?: string } = {}): void {
        const waiting = options.waiting ?? {};
        const lanes = lanesOf(items, waiting);
        const clips = items.filter((item) => item.kind !== 'backfill');
        const announced = lanes.filter((lane) => lane.kind !== 'auto_video');
        this.summary = {
            running: announced.reduce((sum, lane) => sum + (lane.running ?? 0), 0),
            queued: announced.reduce((sum, lane) => sum + (lane.queued ?? 0), 0),
            progress: summarisedProgress(items)
        };
        const status: SystemStatus = {
            revision: (this.previous?.revision ?? 0) + 1,
            generated_at: '2026-12-20T08:47:00Z',
            startup_instance_id: options.instance ?? 'one',
            version: '2.26.5',
            overall: { state: 'ok', cause: 'ok', subsystem: null },
            subsystems: [],
            jobs_summary: this.summary,
            jobs: { captured_at: '2026-12-20T08:47:00Z', items, lanes },
            analysis: {
                pending: clips.filter((item) => item.status === 'queued').length,
                active: clips.filter((item) => item.status === 'running').length,
                circuit_open: options.paused ?? false,
                durable_backlog: Object.values(waiting).reduce((sum, value) => sum + value, 0)
            },
            model: { state: 'ok', cause: 'ready', revision: 'a' },
            connections: { mqtt: { state: 'connected', server: 'm', port: 1883 }, frigate: { state: 'reachable', url: 'f' }, generated_at: 'now' },
            diagnostics_revision: 0,
            incident_revision: 'i',
            health_revision: 'h'
        };
        this.serverJobs.ingest(status.jobs);
        this.queueStatus.ingest(status.analysis);
        this.coordinator.applySystemStatus(status, this.previous);
        this.previous = status;
    }

    /** As `GlobalProgress.svelte` reads it. */
    private work() {
        const announcedKinds = new Set(this.serverJobs.activeJobs.filter((job) => job.visibility === 'prominent').map((job) => job.kind));
        const queueByKind = Object.fromEntries(Object.entries(this.serverJobs.queueByKind)
            .filter(([kind, lane]) => announcedKinds.has(kind) || (lane.durableBacklog ?? 0) > 0));
        return foldAnalysisQueue({
            activeJobs: this.serverJobs.mergeActive(jobProgressStore.activeJobs, true),
            queueByKind,
            server: {
                running: this.summary.running + (queueByKind.auto_video?.running ?? 0),
                queued: this.summary.queued + (queueByKind.auto_video?.queued ?? 0),
                progress: this.summary.progress ?? null,
                browserOnly: this.serverJobs.browserOnlyActive(jobProgressStore.activeJobs)
            },
            serverLanes: this.serverJobs.queueByKind,
            serverEventIds: new Set((this.serverJobs.snapshot?.items ?? []).flatMap((job) => job.event_id ? [job.event_id] : [])),
            telemetry: this.queueStatus.queueByKind.reclassify
        });
    }

    banner() {
        const work = this.work();
        const rows = new Map(buildJobsPipelineModel(work.activeJobs, [], work.queueByKind).kinds.map((row) => [row.kind, row]));
        if (work.activeJobs.length === 0 && rows.size === 0) return null;
        const { headline, subline, progressLabel, percent } =
            buildGlobalProgressSummary(work.activeJobs, rows, this.queueStatus.analysisStatus, Date.now(), t, kindLabel, work.server);
        return { headline, subline, progressLabel, percent };
    }

    details(): string[] {
        const work = this.work();
        return buildJobsPipelineModel(work.activeJobs, [], work.queueByKind).kinds.map((row) => {
            const lane = presentWorkLane(row, this.queueStatus.analysisStatus, Date.now(), t, kindLabel, work.activeJobs.find((job) => job.id === ANALYSIS_QUEUE_JOB_ID && job.kind === row.kind));
            return [lane.title, lane.runningLabel, lane.queuedLabel, lane.progressLabel].filter(Boolean).join(' · ');
        });
    }

    /** The queue's entry in Notifications, and whether a bar is drawn on it. */
    entry() {
        const jobs = [
            ...this.serverJobs.mergeActive(jobProgressStore.activeJobs),
            ...this.serverJobs.mergeHistory(jobProgressStore.historyJobs)
        ];
        const item = buildTimelineItems(notificationCenter.items, jobs).find((row) => row.id === ANALYSIS_QUEUE_JOB_ID);
        if (!item) return null;
        const progress = progressOf(item);
        return {
            message: item.message,
            progress: progress && showsProgress(item) ? `${progress.current} / ${progress.total}` : null,
            percent: progress && showsProgress(item) ? progress.percent : null
        };
    }
}

const automatic = (running: number, queued: number): ServerItem[] => [
    ...Array.from({ length: running }, (_, index) => clip(`run-${index}`, 'auto_video', 'running', 13)),
    ...Array.from({ length: queued }, (_, index) => clip(`wait-${index}`, 'auto_video', 'queued'))
];

beforeAll(() => {
    init({ fallbackLocale: 'en', initialLocale: 'en' });
});

beforeEach(() => {
    jobProgressStore.clearAll();
    notificationCenter.clear();
});

describe('the analysis queue in the banner and in Notifications', () => {
    it('has one depth and one progress as the queue drains (#1328)', () => {
        const page = new Page();
        page.push(automatic(1, 23));
        page.push(automatic(1, 11));

        expect(page.banner()).toEqual({
            headline: 'Batch analysis: running', subline: '1 running · 11 queued', progressLabel: '12 of 24 captures checked', percent: 50
        });
        expect(page.entry()).toEqual({ message: 'Pending: 11 • Active: 1', progress: '12 / 24', percent: 50 });
    });

    it('counts clips the server announces once, as the queue', () => {
        const page = new Page();
        page.push([clip('a', 'video_analysis', 'running', 4), clip('b', 'video_analysis', 'queued'), clip('c', 'reclassify', 'queued'), ...automatic(0, 2)]);

        expect(page.banner()).toEqual({
            headline: 'Batch analysis: running', subline: '1 running · 4 queued', progressLabel: '0 of 5 captures checked', percent: 0
        });
        expect(page.entry()?.message).toBe('Pending: 4 • Active: 1');
    });

    it('says pending work with none active is queued, and active work with none pending is running', () => {
        const page = new Page();
        page.push(automatic(0, 4));
        expect(page.banner()).toMatchObject({ headline: 'Batch analysis: queued', subline: '0 running · 4 queued' });
        expect(page.entry()?.message).toBe('Pending: 4 • Active: 0');

        page.push(automatic(1, 0));
        expect(page.banner()).toMatchObject({ headline: 'Batch analysis: running', subline: '1 running · 0 queued', percent: 75 });
        expect(page.entry()).toEqual({ message: 'Pending: 0 • Active: 1', progress: '3 / 4', percent: 75 });
    });

    it('says the queue is paused and keeps its measured progress', () => {
        const page = new Page();
        page.push(automatic(1, 3));
        page.push(automatic(0, 2), { paused: true });

        expect(page.banner()).toEqual({
            headline: 'Batch analysis: paused', subline: '0 running · 2 queued · Repeated failures paused the analysis',
            progressLabel: '2 of 4 captures checked', percent: 50
        });
        expect(page.entry()).toEqual({ message: 'Circuit breaker open • Pending: 2 • Active: 0', progress: '2 / 4', percent: 50 });
    });

    it('adds an import to the counts and draws no bar over unlike work, while the details keep each job\'s own', () => {
        const page = new Page();
        page.push([IMPORT, ...automatic(1, 5)]);

        expect(page.banner()).toEqual({
            headline: '7 jobs: 2 running, 5 queued', subline: 'Batch analysis: 1 running · 5 queued', progressLabel: null, percent: null
        });
        expect(page.details()[0]).toBe('Batch analysis · 1 running · 5 queued · 0 of 6 captures checked');
        expect(page.entry()).toMatchObject({ message: 'Pending: 5 • Active: 1', progress: '0 / 6' });

        page.push([IMPORT]);
        expect(page.banner()).toMatchObject({ headline: '1 job running', progressLabel: '40 of 100 captures checked', percent: 40 });
    });

    it('keeps the queue when frames arrive for a clip that started before the page opened, and after it ends', () => {
        const page = new Page();
        page.push(automatic(1, 3));
        page.frame('run-0');
        expect(page.banner()).toMatchObject({ headline: 'Batch analysis: running', subline: '1 running · 3 queued', percent: 0 });

        page.finishClip('run-0');
        expect(notificationCenter.items.some((item) => item.id === ANALYSIS_QUEUE_JOB_ID)).toBe(true);
        expect(page.entry()?.message).toBe('Pending: 3 • Active: 1');
    });

    it('still counts a photograph reclassified outside the queue as work of its own', () => {
        const page = new Page();
        page.push(automatic(1, 3));
        page.frame('photo-only');
        expect(page.banner()).toMatchObject({ headline: '5 jobs: 2 running, 3 queued', percent: null });
    });

    it('shows one clip the owner asked for as itself, with its frames, and leaves no batch notice behind even if first seen queued', () => {
        const page = new Page();
        page.push([clip('a', 'reclassify', 'queued', 0)]);
        expect(page.entry()).toBeNull();

        page.push([clip('a', 'reclassify', 'running', 13)]);
        expect(page.banner()).toEqual({
            headline: '1 job running', subline: 'Reclassification: analysing clips', progressLabel: '13 of 30 frames', percent: 43
        });
        expect(page.entry()).toBeNull();

        page.push([]);
        expect(page.entry()).toBeNull();
    });

    it('starts a fresh count after a stale batch is written off, settled via Settings refresh, or cleared on access change', () => {
        const page = new Page();
        page.push(automatic(1, 99));
        // Simulate a 45+ minute stall write-off as notificationPolicy.settleStale() writes it:
        // type remains 'process', read becomes true, and meta carries status: 'stopped'.
        const current = notificationCenter.items.find((item) => item.id === ANALYSIS_QUEUE_JOB_ID);
        expect(current).toBeTruthy();
        notificationCenter.upsert({
            ...current!,
            type: 'process',
            read: true,
            message: 'Pending: 99 • Active: 1',
            meta: { ...(current!.meta ?? {}), status: 'stopped', stale: true, stopped_at: Date.now() }
        });
        jobProgressStore.remove(ANALYSIS_QUEUE_JOB_ID);

        // An idle push arriving after the stall write-off must NOT corrupt it into "Batch analysis complete".
        page.push([]);
        const afterIdle = notificationCenter.items.find((item) => item.id === ANALYSIS_QUEUE_JOB_ID);
        expect(afterIdle?.meta?.status).toBe('stopped');
        expect(afterIdle?.message).toBe('Pending: 99 • Active: 1');

        page.push(automatic(1, 4));
        expect(page.banner()).toMatchObject({ subline: '1 running · 4 queued', progressLabel: '0 of 5 captures checked', percent: 0 });
        expect(page.entry()).toEqual({ message: 'Pending: 4 • Active: 1', progress: '0 / 5', percent: 0 });

        // Simulate Settings calling analysisQueueStatusStore.refresh() on an empty queue before the next pushed batch.
        page.push(automatic(1, 19));
        page.queueStatus.ingest({ pending: 0, active: 0, circuit_open: false, durable_backlog: 0 });
        page.push(automatic(1, 2));
        expect(page.banner()).toMatchObject({ subline: '1 running · 2 queued', progressLabel: '0 of 3 captures checked', percent: 0 });
        expect(page.entry()).toEqual({ message: 'Pending: 2 • Active: 1', progress: '0 / 3', percent: 0 });

        // Access change resets baseline too.
        page.push(automatic(1, 14));
        page.resetForAccessChange();
        notificationCenter.clear();
        jobProgressStore.clearAll();
        page.push(automatic(1, 1));
        expect(page.banner()).toMatchObject({ subline: '1 running · 1 queued', progressLabel: '0 of 2 captures checked', percent: 0 });
    });

    it('does not re-bump or overwrite a settled batch notice on later idle pushes', () => {
        const page = new Page();
        page.push(automatic(1, 3));
        page.push([]);

        const settled = notificationCenter.items.find((item) => item.id === ANALYSIS_QUEUE_JOB_ID);
        expect(settled).toBeTruthy();
        notificationCenter.upsert({
            ...settled!,
            message: 'Stapelanalyse abgeschlossen',
            timestamp: 1_700_000_000_000
        });

        page.push([]);
        const afterIdle = notificationCenter.items.find((item) => item.id === ANALYSIS_QUEUE_JOB_ID);
        expect(afterIdle?.message).toBe('Stapelanalyse abgeschlossen');
        expect(afterIdle?.timestamp).toBe(1_700_000_000_000);
    });

    it('ends with the queue, and gives the next batch its own count', () => {
        const page = new Page();
        page.push(automatic(1, 5));
        page.push([]);
        expect(page.banner()).toBeNull();
        expect(page.entry()).toEqual({ message: 'Batch analysis complete', progress: null, percent: null });

        page.push(automatic(1, 4));
        expect(page.banner()).toMatchObject({ subline: '1 running · 4 queued', progressLabel: '0 of 5 captures checked' });
        expect(page.entry()).toEqual({ message: 'Pending: 4 • Active: 1', progress: '0 / 5', percent: 0 });
    });

    it('counts afresh after the server restarts', () => {
        const page = new Page();
        page.push(automatic(1, 5));
        page.push(automatic(1, 2));
        page.push(automatic(1, 2), { instance: 'two' });
        expect(page.banner()).toMatchObject({ progressLabel: '0 of 3 captures checked' });
        expect(page.entry()?.progress).toBe('0 / 3');
    });

    it('carries on from the entry this browser kept when a page is opened part-way', () => {
        const page = new Page();
        notificationCenter.upsert({
            id: ANALYSIS_QUEUE_JOB_ID, type: 'process', title: 'Batch analysis', timestamp: Date.now(), read: false, meta: { current: 411, total: 435 }
        });
        page.push(automatic(1, 23));
        expect(page.banner()).toMatchObject({ subline: '1 running · 23 queued', progressLabel: '411 of 435 captures checked', percent: 94 });
        expect(page.entry()).toEqual({ message: 'Pending: 23 • Active: 1', progress: '411 / 435', percent: 94 });
    });

    it('says what waits in the database in both places, draws no bar over it, and is not complete until it is gone', () => {
        const page = new Page();
        page.push(automatic(1, 3), { waiting: { auto_video: 17 } });
        expect(page.banner()).toEqual({
            headline: '1 running · 3 queued · 17 waiting to enter the queue', subline: 'Batch analysis', progressLabel: null, percent: null
        });
        expect(page.entry()).toEqual({ message: 'Pending: 3 • Active: 1 • 17 waiting to enter the queue', progress: null, percent: null });

        page.push([], { waiting: { auto_video: 17 } });
        expect(page.banner()?.headline).toBe('17 waiting to enter the queue');
        expect(page.entry()?.message).toBe('Pending: 0 • Active: 0 • 17 waiting to enter the queue');
    });

    it('says the depth is not reported once the server has gone quiet', () => {
        const page = new Page();
        page.push(automatic(1, 3));
        jobProgressStore.closeActiveByPrefix(ANALYSIS_QUEUE_JOB_ID, 'stale');
        expect(page.banner()).toMatchObject({
            headline: '1 not responding', subline: 'Batch analysis: queue depth not reported', percent: null
        });
    });

    it('creates nothing for a visitor', () => {
        const page = new Page(false);
        page.push(automatic(1, 3));
        expect(jobProgressStore.items).toEqual([]);
        expect(notificationCenter.items).toEqual([]);
    });
});
