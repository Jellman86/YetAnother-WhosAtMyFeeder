import { beforeAll, describe, expect, it } from 'vitest';
import { getMessageFormatter, init } from 'svelte-i18n';
import type { AnalysisStatus } from '../api/maintenance';
import type { JobProgressItem } from '../stores/job_progress.svelte';
import type { JobPipelineKindRow } from './pipeline';
import { buildGlobalProgressSummary, presentPipelineKindRow, presentWorkLane } from './presenter';

beforeAll(() => {
    init({ fallbackLocale: 'en', initialLocale: 'en' });
});

// The English defaults go through the same ICU formatter the app uses, so plurals resolve.
function t(_key: string, values?: Record<string, string | number | boolean | Date | null | undefined>, fallback?: string): string {
    return String(getMessageFormatter(fallback ?? _key).format(values ?? {}));
}

function makeJob(overrides: Partial<JobProgressItem> = {}): JobProgressItem {
    return {
        id: 'reclassify:evt-1',
        kind: 'reclassify',
        title: 'Analyze event',
        status: 'running',
        current: 3,
        total: 10,
        startedAt: 1_000,
        updatedAt: 121_000,
        source: 'sse',
        ...overrides
    };
}

function makeRow(overrides: Partial<JobPipelineKindRow> = {}): JobPipelineKindRow {
    return {
        kind: 'reclassify',
        queued: 12,
        durableBacklog: 0,
        durableBacklogCountedAt: null,
        queueDepthKnown: true,
        running: 2,
        stale: 0,
        completed: 0,
        failed: 0,
        queueUpdatedAt: 120_000,
        maxConcurrentConfigured: 4,
        maxConcurrentEffective: 2,
        mqttPressureLevel: null,
        throttledForMqttPressure: false,
        throttledForLivePressure: false,
        liveInFlight: null,
        liveQueued: null,
        mqttInFlight: null,
        mqttInFlightCapacity: null,
        ...overrides
    };
}

describe('jobs presenter', () => {
    it('surfaces circuit-open pause state for queue rows', () => {
        const analysisStatus: AnalysisStatus = {
            pending: 12,
            active: 0,
            circuit_open: true,
            failure_count: 4
        };

        const presented = presentPipelineKindRow(makeRow({ running: 0 }), analysisStatus, t);

        expect(presented.activityLabel).toBe('Paused after repeated failures');
        expect(presented.blockerLabel).toBe('Repeated failures paused the analysis');
    });

    it('surfaces queue depth and free-capacity labels for throughput rows', () => {
        const analysisStatus: AnalysisStatus = {
            pending: 12,
            active: 2,
            circuit_open: false,
            pending_capacity: 200,
            pending_available: 188
        };

        const presented = presentPipelineKindRow(
            makeRow({ queued: null, queueDepthKnown: false }),
            analysisStatus,
            t
        );

        expect(presented.queueDepthLabel).toBe('Queue depth not reported');
        expect(presented.queueCapacityLabel).toBe('188 of 200 queue slots free');
    });

    it('presents analyze unknowns as a clear work lane with batch and scan limits', () => {
        const analysisStatus: AnalysisStatus = {
            pending: 18,
            active: 2,
            circuit_open: false,
            max_concurrent_configured: 4,
            max_concurrent_effective: 2,
            queue_limit: 50,
            scan_limit: 200,
            remaining_candidates: 132,
            scan_truncated: true
        };

        const presented = presentWorkLane(
            makeRow({ queued: 18, running: 2, maxConcurrentConfigured: 4, maxConcurrentEffective: 2 }),
            analysisStatus,
            125_000,
            t,
            (kind) => kind === 'reclassify' ? 'Reclassification' : kind
        );

        expect(presented.title).toBe('Naming Unknown bird visits');
        expect(presented.stateLabel).toBe('Running');
        expect(presented.runningLabel).toBe('2 running');
        expect(presented.queuedLabel).toBe('18 queued');
        expect(presented.capacityLabel).toBe('2 of 2 worker slots busy');
        expect(presented.batchLabel).toBe('Up to 50 at a time, from the newest 200');
        expect(presented.candidateLabel).toBe('132 more may remain');
    });

    it('gives the batch lane its own name instead of a second copy of the lane name', () => {
        // Both reclassify kinds share queue telemetry, so both lanes were titled
        // the lane name and the same work read as two unrelated jobs.
        const presented = presentWorkLane(
            makeRow({ kind: 'reclassify_batch', queued: 4, running: 1 }),
            null,
            125_000,
            t,
            (kind) => (kind === 'reclassify_batch' ? 'Batch Analysis' : kind)
        );

        expect(presented.title).toBe('Batch Analysis');
    });

    it('does not leak reclassify circuit and queue telemetry into unrelated job rows', () => {
        const analysisStatus: AnalysisStatus = {
            pending: 12,
            active: 0,
            circuit_open: true,
            pending_capacity: 200,
            pending_available: 188
        };

        const presented = presentPipelineKindRow(
            makeRow({
                kind: 'backfill',
                queued: 0,
                queueDepthKnown: true,
                running: 1,
                maxConcurrentConfigured: null,
                maxConcurrentEffective: null
            }),
            analysisStatus,
            t
        );

        expect(presented.activityLabel).toBe('Processing work');
        expect(presented.blockerLabel).toBeNull();
        expect(presented.queueCapacityLabel).toBeNull();
    });

    it('builds an indeterminate banner summary for mixed-unit jobs', () => {
        const summary = buildGlobalProgressSummary(
            [
                makeJob({ id: 'reclassify:evt-1', kind: 'reclassify', total: 10, current: 3 }),
                makeJob({ id: 'backfill:job-1', kind: 'backfill', total: 100, current: 20, title: 'Backfill' })
            ],
            new Map([
                ['reclassify', makeRow({ queued: 12, running: 1, maxConcurrentConfigured: 2 })],
                ['backfill', makeRow({ kind: 'backfill', queued: 0, running: 1, maxConcurrentConfigured: null, maxConcurrentEffective: null })]
            ]),
            {
                pending: 12,
                active: 1,
                circuit_open: false
            },
            125_000,
            t,
            (kind) => kind === 'reclassify' ? 'Reclassification' : 'Backfill'
        );

        expect(summary.headline).toBe('2 jobs running');
        // The subline says what the leading job is doing; the headline already holds the counts.
        expect(summary.subline).toBe('Reclassification: analysing clips');
        // No common total, so no bar and no placeholder words standing in for progress.
        expect(summary.determinate).toBe(false);
        expect(summary.progressLabel).toBeNull();
    });

    it('counts the server\'s work from its own totals, not from the hundred jobs the snapshot lists', () => {
        // 151 queued video analyses; the snapshot lists only the newest 100 of them.
        const listed = Array.from({ length: 100 }, (_, index) =>
            makeJob({ id: `video:${index}`, kind: 'video_analysis', status: 'queued', current: 0, total: 0 })
        );
        const rows = new Map([
            ['video_analysis', makeRow({ kind: 'video_analysis', queued: 151, running: 0 })]
        ]);
        const summary = buildGlobalProgressSummary(listed, rows, null, 125_000, t, () => 'Video analysis', {
            running: 0,
            queued: 151,
            progress: null,
            browserOnly: []
        });

        expect(summary.headline).toBe('151 jobs queued');
        expect(summary.headline).not.toContain('100');
    });

    it('adds the work only this browser is following to the server\'s counts', () => {
        const browserOnly = [makeJob({ id: 'model-download:x', kind: 'model_download', status: 'running', total: 0 })];
        const summary = buildGlobalProgressSummary(
            [makeJob({ id: 'backfill:1', kind: 'backfill', current: 40, total: 100 }), ...browserOnly],
            new Map([['backfill', makeRow({ kind: 'backfill', queued: 3, running: 1 })]]),
            null,
            125_000,
            t,
            (kind) => kind,
            { running: 1, queued: 3, progress: { current: 40, total: 100, unit: 'detections' }, browserOnly }
        );

        expect(summary.headline).toBe('5 jobs: 2 running, 3 queued');
        // Unlike work shares no total, so no bar is drawn.
        expect(summary.determinate).toBe(false);
    });

    it('shows the server\'s progress when the server holds all the work', () => {
        const summary = buildGlobalProgressSummary(
            [makeJob({ id: 'backfill:1', kind: 'backfill', current: 40, total: 100 })],
            new Map([['backfill', makeRow({ kind: 'backfill', queued: 0, running: 1 })]]),
            null,
            125_000,
            t,
            (kind) => kind,
            { running: 1, queued: 0, progress: { current: 40, total: 100, unit: 'detections' }, browserOnly: [] }
        );

        expect(summary.headline).toBe('1 job running');
        expect(summary.determinate).toBe(true);
        expect(summary.percent).toBe(40);
    });

    it('shows queue-only analyze unknowns work in the global banner', () => {
        const summary = buildGlobalProgressSummary(
            [],
            new Map([
                ['reclassify', makeRow({ queued: 18, running: 0, maxConcurrentConfigured: 2, maxConcurrentEffective: 2 })]
            ]),
            {
                pending: 18,
                active: 0,
                circuit_open: false,
                queue_limit: 50,
                scan_limit: 200
            },
            125_000,
            t,
            (kind) => kind === 'reclassify' ? 'Reclassification' : kind
        );

        expect(summary.headline).toBe('Naming Unknown bird visits: queued');
        expect(summary.subline).toBe('0 running · 18 queued');
        expect(summary.progressLabel).toBe('Up to 50 at a time, from the newest 200');
        expect(summary.determinate).toBe(false);
    });

    it('shows work waiting to enter the queue even when no job is listed', () => {
        const row = makeRow({ kind: 'auto_video', queued: 0, running: 0, durableBacklog: 17 });
        const summary = buildGlobalProgressSummary([], new Map([[row.kind, row]]), null, 125_000, t, () => 'Automatic video analysis');
        const lane = presentWorkLane(row, null, 125_000, t, () => 'Automatic video analysis');

        expect(summary.headline).toBe('17 waiting to enter the queue');
        expect(summary.determinate).toBe(false);
        expect(lane.stateLabel).toBe('Waiting');
        expect(lane.waitingLabel).toBe('17 waiting to enter the queue');
        expect(lane.waitingFreshnessLabel).toBeNull();
    });

    it('surfaces waitingFreshnessLabel only when durable backlog is positive and counted more than two minutes ago', () => {
        const now = 500_000;
        const fresh = presentWorkLane(
            makeRow({ kind: 'auto_video', queued: 0, running: 0, durableBacklog: 9, durableBacklogCountedAt: now - 120_000 }),
            null,
            now,
            t,
            () => 'Automatic video analysis'
        );
        expect(fresh.waitingFreshnessLabel).toBeNull();

        const stale = presentWorkLane(
            makeRow({ kind: 'auto_video', queued: 0, running: 0, durableBacklog: 9, durableBacklogCountedAt: now - 185_000 }),
            null,
            now,
            t,
            () => 'Automatic video analysis'
        );
        expect(stale.waitingFreshnessLabel).toBe('counted 3m 5s ago');

        const emptyBacklog = presentWorkLane(
            makeRow({ kind: 'auto_video', queued: 1, running: 0, durableBacklog: 0, durableBacklogCountedAt: now - 300_000 }),
            null,
            now,
            t,
            () => 'Automatic video analysis'
        );
        expect(emptyBacklog.waitingFreshnessLabel).toBeNull();

        const missingTimestamp = presentWorkLane(
            makeRow({ kind: 'auto_video', queued: 0, running: 0, durableBacklog: 9, durableBacklogCountedAt: null }),
            null,
            now,
            t,
            () => 'Automatic video analysis'
        );
        expect(missingTimestamp.waitingFreshnessLabel).toBeNull();

        const futureClockSkew = presentWorkLane(
            makeRow({ kind: 'auto_video', queued: 0, running: 0, durableBacklog: 9, durableBacklogCountedAt: now + 60_000 }),
            null,
            now,
            t,
            () => 'Automatic video analysis'
        );
        expect(futureClockSkew.waitingFreshnessLabel).toBeNull();
    });

    it('counts running, queued and waiting jobs separately in the header', () => {
        const row = makeRow({ queued: 3, running: 1, durableBacklog: 17 });
        const summary = buildGlobalProgressSummary(
            [makeJob()], new Map([[row.kind, row]]), null, 125_000, t, () => 'Video analysis',
            { running: 1, queued: 3, browserOnly: [], progress: { current: 3, total: 10, unit: 'frames' } }
        );

        expect(summary.headline).toBe('1 running · 3 queued · 17 waiting to enter the queue');
        expect(summary.determinate).toBe(false);
    });

    it('chooses the highest-pressure job family for the banner summary, not just the newest update', () => {
        const summary = buildGlobalProgressSummary(
            [
                makeJob({ id: 'backfill:job-1', kind: 'backfill', total: 100, current: 20, title: 'Backfill', updatedAt: 130_000 }),
                makeJob({ id: 'reclassify:evt-1', kind: 'reclassify', total: 10, current: 3, updatedAt: 120_000 })
            ],
            new Map([
                ['reclassify', makeRow({ queued: 12, running: 1, maxConcurrentConfigured: 2 })],
                ['backfill', makeRow({ kind: 'backfill', queued: 0, running: 1, maxConcurrentConfigured: null, maxConcurrentEffective: null })]
            ]),
            {
                pending: 12,
                active: 1,
                circuit_open: false
            },
            130_000,
            t,
            (kind) => kind === 'reclassify' ? 'Reclassification' : 'Backfill'
        );

        expect(summary.subline).toBe('Reclassification: analysing clips');
    });


    it('uses the model download title for the global banner summary', () => {
        const summary = buildGlobalProgressSummary(
            [
                makeJob({
                    id: 'model-download:hieradet_small_inat21',
                    kind: 'model_download',
                    title: 'Download HieraDet Small',
                    message: 'Downloading model weights',
                    current: 42,
                    total: 100
                })
            ],
            new Map(),
            null,
            125_000,
            t,
            (kind) => kind === 'model_download' ? 'Model Download' : kind
        );

        expect(summary.headline).toBe('1 job running');
        expect(summary.subline).toBe('Download HieraDet Small');
        expect(summary.progressLabel).toBe('42% downloaded');
        expect(summary.percent).toBe(42);
    });

    it('shows zero-percent progress for a not-yet-started known batch', () => {
        const summary = buildGlobalProgressSummary(
            [makeJob({ kind: 'backfill', current: 0, total: 200, title: 'Backfill' })],
            new Map([['backfill', makeRow({ kind: 'backfill', queued: 0, running: 1, maxConcurrentConfigured: null, maxConcurrentEffective: null })]]),
            null,
            125_000,
            t,
            () => 'Backfill'
        );

        expect(summary.determinate).toBe(true);
        expect(summary.percent).toBe(0);
        expect(summary.progressLabel).toBe('0 of 200 captures checked');
    });

    it('builds a determinate banner summary when active jobs share a unit', () => {
        const summary = buildGlobalProgressSummary(
            [
                makeJob({ id: 'reclassify:evt-1', current: 3, total: 10 }),
                makeJob({ id: 'reclassify:evt-2', current: 5, total: 10 })
            ],
            new Map([['reclassify', makeRow({ queued: 4, running: 2, maxConcurrentConfigured: 2 })]]),
            {
                pending: 4,
                active: 2,
                circuit_open: false
            },
            125_000,
            t,
            () => 'Reclassification'
        );

        expect(summary.determinate).toBe(true);
        expect(summary.percent).toBe(40);
        expect(summary.headline).toBe('2 jobs running');
        expect(summary.progressLabel).toBe('8 of 20 frames');
    });

    it('does not call a job that stopped reporting running', () => {
        const rows = new Map([['reclassify', makeRow({ queued: 0, running: 0, stale: 1 })]]);
        const onlyStale = buildGlobalProgressSummary([makeJob({ status: 'stale' })], rows, null, 125_000, t, () => 'Reclassification');
        expect(onlyStale.headline).toBe('1 not responding');

        const mixed = buildGlobalProgressSummary(
            [makeJob({ id: 'a', status: 'stale' }), makeJob({ id: 'b' }), makeJob({ id: 'c' })],
            rows,
            null,
            125_000,
            t,
            () => 'Reclassification'
        );
        expect(mixed.headline).toBe('3 jobs: 2 running, 1 not responding');
    });

    it('counts restored work waiting for Frigate as one running and the rest queued, and names the wait', () => {
        const restored = [
            makeJob({ id: 'video:a', kind: 'video_analysis', status: 'running', phase: 'waiting_for_frigate', current: 0, total: 15, unit: 'frames' }),
            makeJob({ id: 'video:b', kind: 'video_analysis', status: 'queued', phase: 'waiting', current: 0, total: 15, unit: 'frames' }),
            makeJob({ id: 'video:c', kind: 'video_analysis', status: 'queued', phase: 'waiting', current: 0, total: 15, unit: 'frames' }),
            makeJob({ id: 'video:d', kind: 'video_analysis', status: 'queued', phase: 'waiting', current: 0, total: 15, unit: 'frames' })
        ];
        const summary = buildGlobalProgressSummary(
            restored,
            new Map([['video_analysis', makeRow({ kind: 'video_analysis', queued: 3, running: 1, maxConcurrentConfigured: 1, maxConcurrentEffective: 1 })]]),
            null,
            125_000,
            t,
            () => 'Video analysis'
        );

        expect(summary.headline).toBe('4 jobs: 1 running, 3 queued');
        expect(summary.subline).toBe('Video analysis: waiting for Frigate to answer');
        expect(summary.headline).not.toMatch(/capacity/i);
        expect(summary.subline).not.toMatch(/capacity/i);
    });

    it('says queued work is queued, not running', () => {
        const summary = buildGlobalProgressSummary(
            [makeJob({ id: 'a', status: 'queued' }), makeJob({ id: 'b', status: 'queued' })],
            new Map([['reclassify', makeRow({ queued: 2, running: 0 })]]),
            null,
            125_000,
            t,
            () => 'Reclassification'
        );
        expect(summary.headline).toBe('2 jobs queued');
    });
});
