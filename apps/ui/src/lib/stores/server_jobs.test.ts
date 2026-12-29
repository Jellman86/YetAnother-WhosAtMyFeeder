import { describe, expect, it } from 'vitest';
import { addMessages, init, locale } from 'svelte-i18n';
import { authoredLocale } from '../i18n/authored-locales';
import { ServerJobsStore } from './server_jobs.svelte';

const en = authoredLocale('en');

describe('ServerJobsStore', () => {
    it('describes photo work while the video job is still running', () => {
        addMessages('en', en);
        init({ fallbackLocale: 'en', initialLocale: 'en' });
        locale.set('en');
        const store = new ServerJobsStore();
        store.snapshot = {
            captured_at: '2026-10-04T10:00:00Z',
            items: [{ id: 'video:evt-photo', event_id: 'evt-photo', kind: 'video_analysis', source: 'maintenance',
                status: 'running', phase: 'updating_photo', current: 15, total: 15, unit: 'frames' }],
            lanes: []
        };
        expect(store.activeJobs[0].message).toBe('Updating photograph · evt-photo');
        expect(store.activeJobs[0].status).toBe('running');
    });

    it('names background work by what it is, not by a Frigate event id', () => {
        // The jobs view listed rows titled "1788274081.133679-ycxd6p". An identifier does not
        // tell an owner whether the row matters; the kind of work does.
        addMessages('en', en);
        init({ fallbackLocale: 'en', initialLocale: 'en' });
        locale.set('en');

        const store = new ServerJobsStore();
        store.snapshot = {
            captured_at: '2026-07-22T12:00:00Z',
            items: [{
                id: 'video:1788274081.133679-ycxd6p',
                event_id: '1788274081.133679-ycxd6p',
                kind: 'auto_video',
                source: 'maintenance',
                status: 'running',
                phase: 'analyzing',
                current: 3,
                total: 15,
                unit: 'frames',
                visibility: 'routine'
            }],
            lanes: []
        };

        expect(store.activeJobs[0].title).toBe('Automatic video analysis');
        expect(store.activeJobs[0].title).not.toContain('1788274081');
        // Two clips analysed at once would otherwise be two identical rows, so the event
        // stays visible as detail rather than disappearing with the id.
        expect(store.activeJobs[0].message).toBe('Analysing clips \u00b7 1788274081.133679-ycxd6p');
    });

    it('keeps queued server work distinct from running worker use', () => {
        const store = new ServerJobsStore();
        store.snapshot = {
            captured_at: '2026-07-22T12:00:00Z',
            items: [{
                id: 'video:evt-1',
                event_id: 'evt-1',
                kind: 'video_analysis',
                source: 'maintenance',
                status: 'queued',
                phase: 'waiting',
                current: 0,
                total: 15,
                unit: 'frames',
                visibility: 'prominent'
            }],
            lanes: [{
                kind: 'video_analysis',
                queued: 1,
                running: 0,
                completed: 0,
                failed: 0,
                capacity: 1000,
                max_concurrent_configured: 2,
                max_concurrent_effective: 1,
                state: 'queued'
            }]
        };

        expect(store.activeJobs[0]).toMatchObject({ status: 'queued', current: 0, total: 15 });
        expect(store.queueByKind.video_analysis).toMatchObject({
            queued: 1,
            running: 0,
            maxConcurrentConfigured: 2,
            maxConcurrentEffective: 1,
            durableBacklogCountedAt: null
        });
    });

    it('propagates durable_backlog_counted_at as a parsed timestamp or null when absent or invalid', () => {
        const store = new ServerJobsStore();
        store.snapshot = {
            captured_at: '2026-07-22T12:00:00Z',
            items: [],
            lanes: [
                {
                    kind: 'auto_video',
                    queued: 0,
                    durable_backlog: 14,
                    durable_backlog_counted_at: '2026-07-22T11:55:00Z',
                    running: 0,
                    completed: 0,
                    failed: 0,
                    state: 'queued'
                },
                {
                    kind: 'video_analysis',
                    queued: 1,
                    durable_backlog: 2,
                    durable_backlog_counted_at: 'not-a-timestamp',
                    running: 0,
                    completed: 0,
                    failed: 0,
                    state: 'queued'
                }
            ]
        };

        expect(store.queueByKind.auto_video.durableBacklogCountedAt).toBe(Date.parse('2026-07-22T11:55:00Z'));
        expect(store.queueByKind.video_analysis.durableBacklogCountedAt).toBeNull();
    });

    it('keeps server identity without rolling back fresher browser progress', () => {
        const store = new ServerJobsStore();
        store.snapshot = {
            captured_at: '2026-07-22T12:00:00Z',
            items: [{
                id: 'video:evt-2',
                event_id: 'evt-2',
                kind: 'video_analysis',
                source: 'maintenance',
                status: 'running',
                phase: 'analyzing',
                current: 0,
                total: 15,
                unit: 'frames',
                visibility: 'prominent'
            }],
            lanes: []
        };

        const merged = store.mergeActive([{
            id: 'reclassify:evt-2',
            kind: 'reclassify',
            title: 'Local duplicate',
            status: 'running',
            current: 2,
            total: 15,
            startedAt: 1,
            updatedAt: 2,
            source: 'sse'
        }]);

        expect(merged).toHaveLength(1);
        expect(merged[0].id).toBe('video:evt-2');
        expect(merged[0]).toMatchObject({ current: 2, total: 15, startedAt: 1 });
        expect(merged[0].updatedAt).toBeGreaterThanOrEqual(2);
    });

    it('keeps a missing server timestamp and progress monotonic across polls', () => {
        const store = new ServerJobsStore();
        store.snapshot = {
            captured_at: '2026-07-22T12:00:00Z',
            items: [{
                id: 'full_visit:evt-3', event_id: 'evt-3', kind: 'full_visit', source: 'automatic',
                status: 'running', phase: 'fetching_media', current: 4, total: 10, unit: 'items'
            }],
            lanes: []
        };
        const first = store.activeJobs[0];

        store.snapshot = {
            captured_at: '2026-07-22T12:00:05Z',
            items: [{
                id: 'full_visit:evt-3', event_id: 'evt-3', kind: 'full_visit', source: 'automatic',
                status: 'running', phase: 'fetching_media', current: 2, total: 10, unit: 'items'
            }],
            lanes: []
        };
        const second = store.activeJobs[0];

        expect(second.startedAt).toBe(first.startedAt);
        expect(second.current).toBe(4);
        expect(second.updatedAt).toBeGreaterThanOrEqual(first.updatedAt);
    });

    it('folds a backfill the browser already watches into the snapshot row with the same id', () => {
        const store = new ServerJobsStore();
        store.snapshot = {
            captured_at: '2026-09-10T07:10:40Z',
            items: [{
                id: 'backfill:weather:da620f73',
                event_id: null,
                kind: 'weather_backfill',
                source: 'owner',
                status: 'running',
                phase: 'processing',
                current: 40,
                total: 94,
                unit: 'detections',
                visibility: 'prominent'
            }],
            lanes: []
        };

        const merged = store.mergeActive([{
            id: 'backfill:weather:da620f73',
            kind: 'weather_backfill',
            title: 'Weather Backfill',
            message: '52 of 94 detections',
            status: 'running',
            current: 52,
            total: 94,
            startedAt: 1,
            updatedAt: 2,
            source: 'poll'
        }]);

        expect(merged).toHaveLength(1);
        expect(merged[0]).toMatchObject({ id: 'backfill:weather:da620f73', current: 52, total: 94, startedAt: 1 });
    });
});

describe('ServerJobsStore browser-only work', () => {
    it('keeps only the rows that follow no server job', () => {
        const store = new ServerJobsStore();
        store.ingest({
            captured_at: '2026-11-16T10:00:00Z',
            items: [
                { id: 'video:evt-1', event_id: 'evt-1', kind: 'video_analysis', source: 'maintenance', status: 'running', phase: 'processing', current: 1, total: 15, unit: 'frames', visibility: 'prominent' },
                { id: 'backfill:detections:b1', kind: 'backfill', source: 'owner', status: 'running', phase: 'processing', current: 3, total: 9, unit: 'detections', visibility: 'prominent' }
            ],
            lanes: []
        });
        const local = (id: string, kind: string, serverJobId?: string) => ({ id, kind, title: kind, status: 'running' as const, current: 0, total: 0, startedAt: 1, updatedAt: 1, source: 'sse' as const, serverJobId });
        const only = store.browserOnlyActive([
            local('reclassify:evt-1', 'reclassify', 'video:evt-1'),
            local('backfill:detections:b1', 'backfill', 'backfill:detections:b1'),
            local('model-download:x', 'model_download')
        ]);
        expect(only.map((job) => job.id)).toEqual(['model-download:x']);
    });
});

describe('ServerJobsStore browser-owned work, by the server job a row mirrors', () => {
    const local = (id: string, kind: string, serverJobId?: string) => ({
        id, kind, title: kind, status: 'running' as const, current: 0, total: 0, startedAt: 1, updatedAt: 1, source: 'sse' as const,
        ...(serverJobId ? { serverJobId } : {})
    });

    it('does not count a row that mirrors a server job, even when the capped list leaves that job out', () => {
        const store = new ServerJobsStore();
        const listed = Array.from({ length: 100 }, (_, index) => ({
            id: `reclassify:evt-${index}`, event_id: `evt-${index}`, kind: 'reclassify', source: 'manual',
            status: 'queued' as const, phase: 'waiting', current: 0, total: 0, unit: 'frames', visibility: 'prominent' as const
        }));
        store.ingest({ captured_at: 't', items: listed, lanes: [{ kind: 'reclassify', queued: 151, running: 0 }] } as never);
        const only = store.browserOnlyActive([
            local('reclassify:evt-150', 'reclassify', 'reclassify:evt-150'),
            local('model-download:large', 'model_download')
        ]);
        expect(only.map((job) => job.id)).toEqual(['model-download:large']);
    });

    it('counts a snapshot reclassification, which runs outside the video queue and has no server job', () => {
        const store = new ServerJobsStore();
        store.ingest({ captured_at: 't', items: [], lanes: [] });
        expect(store.browserOnlyActive([local('reclassify:evt-9', 'reclassify')]).map((job) => job.id)).toEqual(['reclassify:evt-9']);
    });
});

describe('ServerJobsStore clearing and restoring finished job history (#1292)', () => {
    it('hides finished jobs across subsequent polls, keeps active jobs visible, and restores on undo', () => {
        const store = new ServerJobsStore();
        const snapshot = {
            captured_at: '2026-11-16T10:00:00Z',
            items: [
                {
                    id: 'video:evt-active',
                    event_id: 'evt-active',
                    kind: 'video_analysis',
                    source: 'manual',
                    status: 'running' as const,
                    phase: 'analyzing',
                    current: 4,
                    total: 15,
                    unit: 'frames',
                    updated_at: '2026-11-16T10:00:00Z',
                    visibility: 'prominent' as const
                },
                {
                    id: 'video:evt-done',
                    event_id: 'evt-done',
                    kind: 'video_analysis',
                    source: 'manual',
                    status: 'completed' as const,
                    phase: 'done',
                    current: 15,
                    total: 15,
                    unit: 'frames',
                    finished_at: '2026-11-16T09:59:00Z',
                    updated_at: '2026-11-16T09:59:00Z',
                    visibility: 'routine' as const
                }
            ],
            lanes: []
        };
        store.ingest(snapshot);

        expect(store.activeJobs.map((job) => job.id)).toEqual(['video:evt-active']);
        expect(store.historyJobs.map((job) => job.id)).toEqual(['video:evt-done']);

        const dismissed = store.clearHistory();
        expect(dismissed).toHaveLength(1);
        expect(store.historyJobs).toEqual([]);
        expect(store.activeJobs.map((job) => job.id)).toEqual(['video:evt-active']);

        // Subsequent polls with the same finished timestamp keep the dismissed row hidden.
        store.ingest({ ...snapshot, captured_at: '2026-11-16T10:00:05Z' });
        expect(store.historyJobs).toEqual([]);

        // Undo brings the dismissed row back immediately.
        store.restoreHistory(dismissed);
        expect(store.historyJobs.map((job) => job.id)).toEqual(['video:evt-done']);

        // Dismiss again, then verify a newer completion for the same event reappears.
        store.clearHistory();
        expect(store.historyJobs).toEqual([]);
        store.ingest({
            ...snapshot,
            captured_at: '2026-11-16T10:05:00Z',
            items: [
                snapshot.items[0],
                {
                    ...snapshot.items[1],
                    finished_at: '2026-11-16T10:04:00Z',
                    updated_at: '2026-11-16T10:04:00Z'
                }
            ]
        });
        expect(store.historyJobs.map((job) => job.id)).toEqual(['video:evt-done']);
    });
});
