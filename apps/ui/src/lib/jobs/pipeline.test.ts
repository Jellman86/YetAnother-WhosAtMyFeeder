import { describe, expect, it } from 'vitest';
import type { JobProgressItem } from '../stores/job_progress.svelte';
import type { QueueTelemetryByKind } from './pipeline';
import { buildJobsPipelineModel } from './pipeline';

function runningJob(id: string, kind: string, status: 'running' | 'stale' = 'running'): JobProgressItem {
    const now = 1_000;
    return {
        id,
        kind,
        title: id,
        status,
        current: 1,
        total: 10,
        startedAt: now,
        updatedAt: now,
        source: 'sse'
    };
}

function terminalJob(id: string, kind: string, status: 'completed' | 'failed'): JobProgressItem {
    const now = 2_000;
    return {
        id,
        kind,
        title: id,
        status,
        current: 10,
        total: 10,
        startedAt: 1_000,
        updatedAt: now,
        finishedAt: now,
        source: 'sse'
    };
}

function queuedJob(id: string, kind: string): JobProgressItem {
    return {
        ...runningJob(id, kind),
        status: 'queued',
        current: 0
    };
}

describe('buildJobsPipelineModel', () => {
    it('keeps a lane with work waiting behind an empty queue and propagates durableBacklogCountedAt', () => {
        const model = buildJobsPipelineModel([], [], {
            auto_video: {
                queued: 0,
                durableBacklog: 12,
                durableBacklogCountedAt: 1_500,
                queueDepthKnown: true,
                updatedAt: 3_000
            }
        });

        expect(model.kinds).toHaveLength(1);
        expect(model.kinds[0]).toMatchObject({
            kind: 'auto_video',
            queued: 0,
            durableBacklog: 12,
            durableBacklogCountedAt: 1_500
        });
    });

    it('normalizes missing or non-finite durableBacklogCountedAt to null', () => {
        const model = buildJobsPipelineModel([], [], {
            auto_video: {
                queued: 0,
                durableBacklog: 4,
                durableBacklogCountedAt: Number.NaN,
                queueDepthKnown: true,
                updatedAt: 3_000
            }
        });

        expect(model.kinds[0].durableBacklogCountedAt).toBeNull();
    });

    it('aggregates queued/running/completed/failed across kinds and marks unknown queue depth', () => {
        const activeJobs: JobProgressItem[] = [
            runningJob('reclassify:evt-1', 'reclassify', 'running'),
            runningJob('reclassify:evt-2', 'reclassify', 'stale'),
            runningJob('backfill:detections:job-1', 'backfill', 'running')
        ];
        const historyJobs: JobProgressItem[] = [
            terminalJob('reclassify:evt-1', 'reclassify', 'completed'),
            terminalJob('backfill:detections:job-1', 'backfill', 'failed')
        ];
        const queueByKind: QueueTelemetryByKind = {
            reclassify: {
                queued: 12,
                running: 2,
                queueDepthKnown: true,
                updatedAt: 3_000
            }
        };

        const model = buildJobsPipelineModel(activeJobs, historyJobs, queueByKind);

        expect(model.lanes.running).toBe(3);
        expect(model.lanes.completed).toBe(1);
        expect(model.lanes.failed).toBe(1);
        expect(model.lanes.queuedKnown).toBe(12);
        expect(model.lanes.queuedUnknownKinds).toBe(0);

        const reclassify = model.kinds.find((k) => k.kind === 'reclassify');
        expect(reclassify).toMatchObject({
            queued: 12,
            queueDepthKnown: true,
            running: 2,
            stale: 1,
            completed: 1,
            failed: 0
        });

        const backfill = model.kinds.find((k) => k.kind === 'backfill');
        expect(backfill).toMatchObject({
            queued: 0,
            queueDepthKnown: true,
            running: 1,
            stale: 0,
            completed: 0,
            failed: 1
        });
    });

    it('keeps queue-only kinds visible even before active jobs appear', () => {
        const model = buildJobsPipelineModel([], [], {
            reclassify: {
                queued: 5,
                running: 0,
                queueDepthKnown: true,
                updatedAt: 8_000
            }
        });

        expect(model.lanes.queuedKnown).toBe(5);
        expect(model.lanes.running).toBe(0);
        expect(model.kinds).toHaveLength(1);
        expect(model.kinds[0]).toMatchObject({
            kind: 'reclassify',
            queued: 5,
            queueDepthKnown: true
        });
    });

    it('does not count a server-reported queued item as a running worker', () => {
        const model = buildJobsPipelineModel([queuedJob('video:evt-1', 'video_analysis')], [], {
            video_analysis: {
                queued: 1,
                running: 0,
                queueDepthKnown: true,
                updatedAt: 8_000
            }
        });

        expect(model.lanes.queuedKnown).toBe(1);
        expect(model.lanes.running).toBe(0);
        expect(model.kinds[0]).toMatchObject({ queued: 1, running: 0 });
    });

    it('hides idle queue-only kinds when queued and running are both zero', () => {
        const model = buildJobsPipelineModel([], [], {
            reclassify: {
                queued: 0,
                running: 0,
                queueDepthKnown: true,
                updatedAt: 9_000
            }
        });

        expect(model.lanes.queuedKnown).toBe(0);
        expect(model.lanes.running).toBe(0);
        expect(model.kinds).toHaveLength(0);
    });

    it('does not count stale reclassify jobs as running when backend reports lower active concurrency', () => {
        const activeJobs: JobProgressItem[] = [
            runningJob('reclassify:evt-1', 'reclassify', 'running'),
            runningJob('reclassify:evt-2', 'reclassify', 'stale'),
            runningJob('reclassify:evt-3', 'reclassify', 'stale')
        ];
        const model = buildJobsPipelineModel(activeJobs, [], {
            reclassify: {
                queued: 6,
                running: 1,
                queueDepthKnown: true,
                updatedAt: 10_000
            }
        });

        expect(model.lanes.running).toBe(1);
        expect(model.kinds[0]).toMatchObject({
            kind: 'reclassify',
            running: 1,
            stale: 2
        });
    });

    it('preserves queue telemetry needed for capacity and pressure labels', () => {
        const model = buildJobsPipelineModel([], [], {
            reclassify: {
                queued: 12,
                running: 2,
                queueDepthKnown: true,
                updatedAt: 11_000,
                maxConcurrentConfigured: 4,
                maxConcurrentEffective: 2,
                mqttPressureLevel: 'high',
                throttledForMqttPressure: true,
                mqttInFlight: 9,
                mqttInFlightCapacity: 10
            }
        });

        expect(model.kinds[0]).toMatchObject({
            kind: 'reclassify',
            queued: 12,
            running: 2,
            maxConcurrentConfigured: 4,
            maxConcurrentEffective: 2,
            mqttPressureLevel: 'high',
            throttledForMqttPressure: true,
            mqttInFlight: 9,
            mqttInFlightCapacity: 10
        });
    });

    it('keeps work and enrichment lanes in a fixed order as live counts change', () => {
        const first = buildJobsPipelineModel([
            runningJob('taxonomy:1', 'taxonomy_sync'),
            runningJob('video:1', 'auto_video')
        ], [], {
            reclassify: { queued: 10, running: 0, queueDepthKnown: true, updatedAt: 1 }
        });
        const second = buildJobsPipelineModel([
            runningJob('taxonomy:1', 'taxonomy_sync'),
            runningJob('video:1', 'auto_video')
        ], [], {
            reclassify: { queued: 1, running: 20, queueDepthKnown: true, updatedAt: 2 }
        });

        expect(first.kinds.map((row) => row.kind)).toEqual(['reclassify', 'auto_video', 'taxonomy_sync']);
        expect(second.kinds.map((row) => row.kind)).toEqual(first.kinds.map((row) => row.kind));
    });


});
