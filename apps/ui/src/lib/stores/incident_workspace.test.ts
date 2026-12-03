import { describe, expect, it } from 'vitest';
import { asGuarded } from '../test-support/guarded';
import { createIncidentWorkspaceStore } from './incident_workspace.svelte';

describe('incidentWorkspaceStore', () => {
    it('correlates backend diagnostics and failed jobs into one current incident', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestBackendDiagnostics([
            {
                id: 'diag-1',
                component: 'classifier_supervisor',
                source: 'backend',
                reason_code: 'background_image_worker_unavailable',
                severity: 'error',
                message: 'Background workers unavailable',
                timestamp: '2026-03-12T10:00:00Z',
                job_id: 'job-1'
            }
        ]);
        store.ingestJobState({
            id: 'job-1',
            kind: 'backfill_detection',
            status: 'failed',
            message: 'classification failed'
        });

        expect(store.currentIssues).toHaveLength(1);
        expect(store.currentIssues[0].affected_area).toBe('backfill');
        expect(store.currentIssues[0].evidenceRefs).toContain('diag-1');
        expect(store.currentIssues[0].evidenceRefs).toContain('job:job-1');
    });

    it('moves resolved incidents out of current issues and keeps them in recent history', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestBackendDiagnostics([
            {
                id: 'diag-2',
                component: 'classifier_supervisor',
                source: 'backend',
                reason_code: 'background_image_worker_unavailable',
                severity: 'error',
                message: 'Background workers unavailable',
                timestamp: '2026-03-12T10:00:00Z',
                job_id: 'job-2'
            }
        ]);
        store.ingestJobState({
            id: 'job-2',
            kind: 'backfill_detection',
            status: 'failed'
        });
        store.ingestJobState({
            id: 'job-2',
            kind: 'backfill_detection',
            status: 'completed'
        });

        expect(store.currentIssues).toHaveLength(0);
        expect(store.recentIncidents).toHaveLength(1);
        expect(store.recentIncidents[0].status).toBe('resolved');
        expect(store.recentIncidents[0].evidenceRefs).toContain('diag-2');
    });

    it('builds an issue-ready draft with environment and incident summary', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestWorkspacePayload({
            workspace_schema_version: '2026-03-12.owner-incident-workspace.v1',
            backend_diagnostics: {
                captured_at: '2026-03-12T10:05:00Z',
                capacity: 500,
                total_events: 1,
                filtered_events: 1,
                returned_events: 1,
                severity_counts: { error: 1 },
                component_counts: { classifier_supervisor: 1 },
                events: [
                    {
                        id: 'diag-3',
                        component: 'classifier_supervisor',
                        source: 'backend',
                        reason_code: 'background_image_worker_unavailable',
                        severity: 'error',
                        message: 'Background workers unavailable',
                        timestamp: '2026-03-12T10:00:00Z',
                        job_id: 'job-3'
                    }
                ]
            },
            health: {
                status: 'degraded',
                service: 'ya-wamf-backend',
                version: '2.8.3-dev'
            },
            classifier: {},
            taxonomy_repair: {},
            maintenance_coordinator: {},
            focused_diagnostics: {},
            startup_warnings: []
        });
        store.ingestJobState({ id: 'job-3', kind: 'backfill_detection', status: 'failed' });

        const draft = store.buildIssueDraft(store.currentIssues[0], {
            bundleLabel: 'backfill failure',
            bundleSchemaVersion: 2
        });

        expect(draft.title).toMatch(/Background workers unavailable/i);
        expect(draft.body).toContain('Environment');
        expect(draft.body).toContain('Incident Summary');
        expect(draft.body).toContain('backfill');
        expect(draft.bundleSchemaVersion).toBe(2);
    });

    it('does not surface local-only diagnostic groups as live incidents', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestLocalDiagnosticGroups([
            {
                fingerprint: 'runtime|frontend|-|uncaught_exception',
                component: 'frontend',
                reasonCode: 'uncaught_exception',
                severity: 'error',
                message: 'Owner page crashed',
                firstSeen: Date.parse('2026-03-12T10:00:00Z'),
                lastSeen: Date.parse('2026-03-12T10:01:00Z')
            }
        ]);

        expect(store.currentIssues).toHaveLength(0);
        expect(store.recentIncidents).toHaveLength(0);
    });

    it('keeps info backend diagnostics out of live incidents', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestBackendDiagnostics([
            {
                id: 'diag-info-1',
                component: 'auto_video_classifier',
                source: 'backend',
                reason_code: 'auto_classify_retry_after_late_clip',
                severity: 'info',
                message: 'Recording clip arrived after auto-classify failed; re-queueing',
                timestamp: '2026-04-29T10:00:00Z'
            }
        ]);

        expect(store.backendEvents).toHaveLength(1);
        expect(store.currentIssues).toHaveLength(0);
        expect(store.recentIncidents).toHaveLength(0);
    });

    it('does not churn incident state when equivalent local diagnostic groups are re-ingested', () => {
        const store = createIncidentWorkspaceStore();
        const groups = [
            {
                fingerprint: 'runtime|frontend|-|uncaught_exception',
                component: 'frontend',
                reasonCode: 'uncaught_exception',
                severity: 'error' as const,
                message: 'Owner page crashed',
                firstSeen: Date.parse('2026-03-12T10:00:00Z'),
                lastSeen: Date.parse('2026-03-12T10:01:00Z')
            }
        ];

        store.ingestLocalDiagnosticGroups(groups);
        const firstCurrentIssues = store.currentIssues;

        store.ingestLocalDiagnosticGroups([{ ...groups[0] }]);

        expect(store.currentIssues).toBe(firstCurrentIssues);
    });

    it('does not surface local health circuit incidents in the live workspace', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestWorkspacePayload({
            workspace_schema_version: '2026-03-12.owner-incident-workspace.v1',
            backend_diagnostics: {
                captured_at: '2026-03-12T16:15:15Z',
                capacity: 500,
                total_events: 0,
                filtered_events: 0,
                returned_events: 0,
                severity_counts: {},
                component_counts: {},
                events: []
            },
            health: {
                status: 'degraded',
                video_classifier: {
                    circuit_open: true
                }
            },
            classifier: {},
            taxonomy_repair: {},
            maintenance_coordinator: {},
            focused_diagnostics: {},
            startup_warnings: []
        });
        store.ingestLocalDiagnosticGroups([
            {
                fingerprint: 'health|video_classifier|queue|circuit_open',
                source: 'health',
                component: 'video_classifier',
                reasonCode: 'circuit_open',
                severity: 'warning',
                message: 'Video classification queue paused by circuit breaker',
                firstSeen: Date.parse('2026-03-12T16:15:14Z'),
                lastSeen: Date.parse('2026-03-12T16:15:15Z')
            }
        ]);

        expect(store.currentIssues).toHaveLength(0);
        expect(store.recentIncidents).toHaveLength(0);

        store.ingestWorkspacePayload({
            workspace_schema_version: '2026-03-12.owner-incident-workspace.v1',
            backend_diagnostics: {
                captured_at: '2026-03-12T16:30:44Z',
                capacity: 500,
                total_events: 0,
                filtered_events: 0,
                returned_events: 0,
                severity_counts: {},
                component_counts: {},
                events: []
            },
            health: {
                status: 'ok',
                video_classifier: {
                    circuit_open: false
                }
            },
            classifier: {},
            taxonomy_repair: {},
            maintenance_coordinator: {},
            focused_diagnostics: {},
            startup_warnings: []
        });

        expect(store.currentIssues).toHaveLength(0);
        expect(store.recentIncidents).toHaveLength(0);
    });

    it('keeps video no-results current after the circuit breaker has recovered', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestWorkspacePayload({
            workspace_schema_version: '2026-03-12.owner-incident-workspace.v1',
            backend_diagnostics: {
                captured_at: '2026-03-12T16:30:44Z',
                capacity: 500,
                total_events: 2,
                filtered_events: 2,
                returned_events: 2,
                severity_counts: { warning: 2 },
                component_counts: { auto_video_classifier: 2 },
                events: [
                    {
                        id: 'diag-video-open',
                        component: 'auto_video_classifier',
                        source: 'backend',
                        reason_code: 'video_circuit_open',
                        severity: 'warning',
                        message: 'Video classification skipped because the circuit breaker is open',
                        timestamp: '2026-03-12T16:15:15Z',
                        correlation_key: 'video:circuit_open',
                        worker_pool: 'video'
                    },
                    {
                        id: 'diag-video-empty',
                        component: 'auto_video_classifier',
                        source: 'backend',
                        reason_code: 'video_no_results',
                        severity: 'warning',
                        message: 'Video classification completed without any candidate results',
                        timestamp: '2026-03-12T16:15:09Z',
                        event_id: 'evt-video-1',
                        correlation_key: 'video:evt-video-1',
                        worker_pool: 'video'
                    }
                ]
            },
            health: {
                status: 'ok',
                video_classifier: {
                    circuit_open: false
                }
            },
            classifier: {},
            taxonomy_repair: {},
            maintenance_coordinator: {},
            focused_diagnostics: {},
            startup_warnings: []
        });

        expect(store.currentIssues).toHaveLength(1);
        expect(store.currentIssues[0].primaryReasonCode).toBe('video_no_results');
        expect(store.currentIssues[0].evidenceRefs).toContain('diag-video-empty');
        expect(store.recentIncidents.some((incident) => incident.primaryReasonCode === 'video_circuit_open')).toBe(true);
    });

    it('returns grouped diagnostics for backend-only incidents', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestWorkspacePayload({
            workspace_schema_version: '2026-03-12.owner-incident-workspace.v1',
            backend_diagnostics: {
                captured_at: '2026-03-12T18:43:38Z',
                capacity: 500,
                total_events: 1,
                filtered_events: 1,
                returned_events: 1,
                severity_counts: { warning: 1 },
                component_counts: { auto_video_classifier: 1 },
                events: [
                    {
                        id: 'diag:1773341018219:2',
                        component: 'auto_video_classifier',
                        source: 'backend',
                        reason_code: 'video_no_results',
                        severity: 'warning',
                        message: 'Video classification completed without any candidate results',
                        timestamp: '2026-03-12T18:43:38Z',
                        correlation_key: 'video:evt-1',
                        worker_pool: 'video'
                    }
                ]
            },
            health: {
                status: 'ok'
            },
            classifier: {},
            taxonomy_repair: {},
            maintenance_coordinator: {},
            focused_diagnostics: {},
            startup_warnings: []
        });

        const incident = store.currentIssues[0];
        const groups = store.getDiagnosticGroups(incident);

        expect(groups).toHaveLength(1);
        expect(groups[0]).toMatchObject({
            source: 'backend',
            component: 'auto_video_classifier',
            reasonCode: 'video_no_results',
            count: 1
        });
    });

    it('excludes local-only groups from live incident diagnostic groups', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestWorkspacePayload({
            workspace_schema_version: '2026-03-12.owner-incident-workspace.v1',
            backend_diagnostics: {
                captured_at: '2026-03-12T18:43:38Z',
                capacity: 500,
                total_events: 1,
                filtered_events: 1,
                returned_events: 1,
                severity_counts: { warning: 1 },
                component_counts: { auto_video_classifier: 1 },
                events: [
                    {
                        id: 'diag:evt-2',
                        component: 'auto_video_classifier',
                        source: 'backend',
                        reason_code: 'video_no_results',
                        severity: 'warning',
                        message: 'Video classification completed without any candidate results',
                        timestamp: '2026-03-12T18:43:38Z',
                        correlation_key: 'video:evt-2'
                    }
                ]
            },
            health: {
                status: 'ok'
            },
            classifier: {},
            taxonomy_repair: {},
            maintenance_coordinator: {},
            focused_diagnostics: {},
            startup_warnings: []
        });
        store.ingestLocalDiagnosticGroups([
            {
                fingerprint: 'runtime|frontend|-|cache_status_failed',
                component: 'frontend',
                reasonCode: 'cache_status_failed',
                severity: 'warning',
                message: 'Failed to load cache status',
                firstSeen: Date.parse('2026-03-12T18:44:00Z'),
                lastSeen: Date.parse('2026-03-12T18:44:05Z')
            }
        ]);

        const groups = store.getDiagnosticGroups(store.currentIssues[0]);

        expect(groups).toHaveLength(1);
        expect(groups[0].source).toBe('backend');
    });

    it('clears backend, local, and derived incident state', () => {
        const store = createIncidentWorkspaceStore();

        store.ingestWorkspacePayload({
            workspace_schema_version: '2026-03-12.owner-incident-workspace.v1',
            backend_diagnostics: {
                captured_at: '2026-03-12T16:30:44Z',
                capacity: 500,
                total_events: 1,
                filtered_events: 1,
                returned_events: 1,
                severity_counts: { error: 1 },
                component_counts: { classifier_supervisor: 1 },
                events: [
                    {
                        id: 'diag-clear-1',
                        component: 'classifier_supervisor',
                        source: 'backend',
                        reason_code: 'background_image_worker_unavailable',
                        severity: 'error',
                        message: 'Background workers unavailable',
                        timestamp: '2026-03-12T16:15:09Z',
                        job_id: 'job-clear-1'
                    }
                ]
            },
            health: {
                status: 'degraded'
            },
            classifier: {},
            taxonomy_repair: {},
            maintenance_coordinator: {},
            focused_diagnostics: {},
            startup_warnings: []
        });
        store.ingestJobState({
            id: 'job-clear-1',
            kind: 'backfill_detection',
            status: 'failed',
            message: 'classification failed'
        });
        store.ingestLocalDiagnosticGroups([
            {
                fingerprint: 'runtime|frontend|-|uncaught_exception',
                component: 'frontend',
                reasonCode: 'uncaught_exception',
                severity: 'error',
                message: 'Owner page crashed',
                firstSeen: Date.parse('2026-03-12T10:00:00Z'),
                lastSeen: Date.parse('2026-03-12T10:01:00Z')
            }
        ]);

        expect(store.currentIssues.length).toBeGreaterThan(0);
        expect(store.workspacePayload).not.toBeNull();

        store.clear();

        expect(store.currentIssues).toEqual([]);
        expect(store.recentIncidents).toEqual([]);
        expect(store.backendEvents).toEqual([]);
        expect(store.localGroups).toEqual([]);
        expect(store.workspacePayload).toBeNull();
    });
});

describe('RF-DETR CPU fallback health', () => {
    it('keeps CPU use open in System status and resolves it when the finder uses an accelerator', () => {
        const store = createIncidentWorkspaceStore();
        const event = { id: 'finder-cpu', component: 'bird_finder', source: 'backend',
            reason_code: 'rfdetr_cpu_fallback', severity: 'warning' as const,
            message: 'RF-DETR Nano uses CPU. Check devices to restore NPU or GPU.', timestamp: '2026-11-15T19:00:00Z' };
        store.ingestBackendDiagnostics([event]);
        expect(store.currentIssues).toHaveLength(1);
        store.ingestWorkspacePayload({ health: { ml: { bird_finder: { active: true } } }, workspace_schema_version: 'test', classifier: {}, taxonomy_repair: {}, maintenance_coordinator: {}, focused_diagnostics: {}, startup_warnings: [],
            backend_diagnostics: { captured_at: event.timestamp, capacity: 500, total_events: 1, filtered_events: 1,
                returned_events: 1, severity_counts: { warning: 1 }, component_counts: { bird_finder: 1 }, events: [event] } });
        expect(store.currentIssues).toHaveLength(1);
        store.ingestWorkspacePayload({ health: { ml: { bird_finder: { active: false } } }, workspace_schema_version: 'test', classifier: {}, taxonomy_repair: {}, maintenance_coordinator: {}, focused_diagnostics: {}, startup_warnings: [],
            backend_diagnostics: { captured_at: event.timestamp, capacity: 500, total_events: 1, filtered_events: 1,
                returned_events: 1, severity_counts: { warning: 1 }, component_counts: { bird_finder: 1 }, events: [event] } });
        expect(store.currentIssues).toHaveLength(0);
        expect(store.recentIncidents[0].status).toBe('resolved');
    });
});

describe('Frigate availability incidents', () => {
    const offline = { id: 'frigate-offline', component: 'mqtt_service', source: 'mqtt',
        reason_code: 'frigate_went_offline', severity: 'warning' as const,
        message: 'Frigate has gone offline (frigate/available: offline). No new detections until Frigate restarts.',
        timestamp: '2026-11-18T06:58:43Z' };
    const workspaceWith = (status: string | undefined) => ({ health: { mqtt: { frigate_availability: { status } } },
        workspace_schema_version: 'test', classifier: {}, taxonomy_repair: {}, maintenance_coordinator: {}, focused_diagnostics: {}, startup_warnings: [],
        backend_diagnostics: { captured_at: offline.timestamp, capacity: 500, total_events: 1, filtered_events: 1,
            returned_events: 1, severity_counts: { warning: 1 }, component_counts: { mqtt_service: 1 }, events: [offline] } });

    it('keeps a restart blip in history as resolved once Frigate says it is online again', () => {
        const store = createIncidentWorkspaceStore();
        store.ingestWorkspacePayload(workspaceWith('online'));
        expect(store.currentIssues).toHaveLength(0);
        expect(store.recentIncidents.map((incident) => [incident.primaryReasonCode, incident.status]))
            .toEqual([['frigate_went_offline', 'resolved']]);
    });

    it('keeps an outage open while Frigate is still offline, or while its availability is unknown', () => {
        const store = createIncidentWorkspaceStore();
        store.ingestWorkspacePayload(workspaceWith('offline'));
        expect(store.currentIssues.map((incident) => incident.status)).toEqual(['open']);
        store.ingestWorkspacePayload(workspaceWith('unknown'));
        expect(store.currentIssues.map((incident) => incident.status)).toEqual(['open']);
    });
});

describe('incident workspace refresh', () => {
    it('never lets an older reading overwrite a newer one, and says which read was applied', async () => {
        const releases: Array<(payload: never) => void> = [];
        const store = createIncidentWorkspaceStore(() => asGuarded(new Promise((resolve) => { releases.push(resolve as (payload: never) => void); })));
        const older = store.refresh();
        const newer = store.refresh();
        releases[1]({ workspace_schema_version: 'newer', backend_diagnostics: { events: [] } } as never);
        expect(await newer).toBe(true);
        releases[0]({ workspace_schema_version: 'older', backend_diagnostics: { events: [] } } as never);
        expect(await older).toBe(false);
        expect(store.workspacePayload?.workspace_schema_version).toBe('newer');
    });

    it('stays stale through a retry, and turns fresh only when a read succeeds, whoever started it', async () => {
        let next: () => Promise<never> = () => Promise.resolve({ workspace_schema_version: 'one', backend_diagnostics: { events: [] } } as never);
        const store = createIncidentWorkspaceStore(() => asGuarded(next()));
        await store.refresh();
        expect(store.readFreshness).toBe('read');

        next = () => Promise.reject(new Error('HTTP 500'));
        await expect(store.refresh()).rejects.toThrow('HTTP 500');
        expect(store.readFreshness).toBe('stale');
        expect(store.readSettled.error).toBe('HTTP 500');

        // A retry in flight does not make the kept reading current.
        let release: (payload: never) => void = () => undefined;
        next = () => new Promise((resolve) => { release = resolve as (payload: never) => void; });
        const retry = store.refresh();
        expect(store.readFreshness).toBe('stale');
        release({ workspace_schema_version: 'two', backend_diagnostics: { events: [] } } as never);
        await retry;
        expect(store.readFreshness).toBe('read');
    });

    it('clears an earlier failure after clear-and-refresh, and is reading, not failed, in between', async () => {
        let next: () => Promise<never> = () => Promise.reject(new Error('HTTP 500'));
        const store = createIncidentWorkspaceStore(() => asGuarded(next()));
        await expect(store.refresh()).rejects.toThrow();
        expect(store.readFreshness).toBe('failed');
        store.clear();
        expect(store.readFreshness).toBe('reading');
        next = () => Promise.resolve({ workspace_schema_version: 'fresh', backend_diagnostics: { events: [] } } as never);
        await store.refresh();
        expect(store.readFreshness).toBe('read');
        expect(store.readSettled.error).toBeNull();
    });

    it('ignores a failure that arrives after a newer read succeeded', async () => {
        const pending: Array<{ resolve: (payload: never) => void; reject: (error: Error) => void }> = [];
        const store = createIncidentWorkspaceStore(() => asGuarded(new Promise((resolve, reject) => { pending.push({ resolve: resolve as (payload: never) => void, reject }); })));
        const older = store.refresh();
        const newer = store.refresh();
        pending[1].resolve({ workspace_schema_version: 'newer', backend_diagnostics: { events: [] } } as never);
        await newer;
        pending[0].reject(new Error('late'));
        await expect(older).rejects.toThrow('late');
        expect(store.readFreshness).toBe('read');
    });
});

describe('incident workspace across an access change', () => {
    it('ignores a read that lands after the workspace was cleared for a new access', async () => {
        type Payload = Awaited<ReturnType<typeof import('../api/diagnostics').fetchDiagnosticsWorkspace>>;
        let answer: (payload: Payload) => void = () => undefined;
        const store = createIncidentWorkspaceStore(() => asGuarded(new Promise<Payload>((resolve) => { answer = resolve; })));
        const pending = store.refresh();
        store.clear();
        answer({ backend_diagnostics: { events: [] }, health: { status: 'ok' } } as unknown as Payload);
        await expect(pending).resolves.toBe(false);
        expect(store.workspacePayload).toBeNull();
    });

    it('ignores a read that fails after the workspace was cleared for a new access', async () => {
        type Payload = Awaited<ReturnType<typeof import('../api/diagnostics').fetchDiagnosticsWorkspace>>;
        let fail: (error: Error) => void = () => undefined;
        const store = createIncidentWorkspaceStore(() => asGuarded(new Promise<Payload>((_resolve, reject) => { fail = reject; })));
        const pending = store.refresh();
        store.clear();
        const settledBefore = store.readSettled;
        fail(new Error('HTTP 502 for the old session'));
        await expect(pending).resolves.toBe(false);
        expect(store.readSettled).toEqual(settledBefore);
        expect(store.readFreshness).not.toBe('failed');
    });
});

describe('Frigate snapshot misses', () => {
    const miss = { id: 'snapshot-miss', component: 'event_processor', source: 'event_pipeline',
        reason_code: 'drop_classify_snapshot_unavailable', severity: 'error' as const,
        message: 'Dropped event due to classify_snapshot_unavailable', timestamp: '2026-11-29T08:19:00Z',
        context: { camera: 'greenhousecam' } };
    const workspaceWith = (eventPipeline: Record<string, unknown>) => ({ health: { event_pipeline: eventPipeline },
        workspace_schema_version: 'test', classifier: {}, taxonomy_repair: {}, maintenance_coordinator: {}, focused_diagnostics: {}, startup_warnings: [],
        backend_diagnostics: { captured_at: miss.timestamp, capacity: 500, total_events: 1, filtered_events: 1,
            returned_events: 1, severity_counts: { error: 1 }, component_counts: { event_processor: 1 }, events: [miss] } });

    it('lists one miss in many events as a notice with its count, camera and time, not as an open issue', () => {
        const store = createIncidentWorkspaceStore();
        store.ingestWorkspacePayload(workspaceWith({ started_events: 247, snapshot_misses_common: false }));
        expect(store.currentIssues).toHaveLength(0);
        expect(store.recentIncidents).toHaveLength(0);
        expect(store.notices.map((incident) => [incident.primaryReasonCode, incident.status, incident.count, incident.cameras]))
            .toEqual([['drop_classify_snapshot_unavailable', 'notice', 1, ['greenhousecam']]]);
        expect(store.notices[0].live).toBe(false);
        expect(store.isListed(`incident:${store.notices[0].id}`)).toBe(true);
        expect(store.exportIncidents().current.map((incident) => incident.status)).toEqual(['notice']);
    });

    it('opens an issue once misses are common, or when the reading does not say', () => {
        const store = createIncidentWorkspaceStore();
        store.ingestWorkspacePayload(workspaceWith({ started_events: 30, snapshot_misses_common: true }));
        expect(store.currentIssues.map((incident) => incident.status)).toEqual(['open']);
        expect(store.notices).toHaveLength(0);
        store.ingestWorkspacePayload(workspaceWith({ started_events: 30 }));
        expect(store.currentIssues.map((incident) => incident.status)).toEqual(['open']);
    });

    it('keeps a snapshot timeout an open issue however rare', () => {
        const store = createIncidentWorkspaceStore();
        const timeout = { ...miss, id: 'snapshot-timeout', reason_code: 'drop_classify_snapshot_timeout' };
        store.ingestWorkspacePayload({ ...workspaceWith({ started_events: 247, snapshot_misses_common: false }),
            backend_diagnostics: { ...workspaceWith({}).backend_diagnostics, events: [timeout] } });
        expect(store.currentIssues.map((incident) => incident.primaryReasonCode)).toEqual(['drop_classify_snapshot_timeout']);
        expect(store.notices).toHaveLength(0);
    });
});

describe('Frigate media misses in video analysis', () => {
    const miss = (reason: string) => ({ id: `video-${reason}`, component: 'auto_video_classifier', source: 'video_classifier',
        reason_code: reason, severity: 'warning' as const, message: 'Frigate event precheck failed during video classification',
        timestamp: '2026-12-01T22:36:53Z', correlation_key: `video:${reason}` });
    const workspaceWith = (videoClassifier: Record<string, unknown>, reasons: string[] = ['event_not_found']) => ({
        health: { video_classifier: videoClassifier },
        workspace_schema_version: 'test', classifier: {}, taxonomy_repair: {}, maintenance_coordinator: {}, focused_diagnostics: {}, startup_warnings: [],
        backend_diagnostics: { captured_at: '2026-12-01T22:40:00Z', capacity: 500, total_events: reasons.length, filtered_events: reasons.length,
            returned_events: reasons.length, severity_counts: { warning: reasons.length }, component_counts: { auto_video_classifier: reasons.length },
            events: reasons.map(miss) } });
    const mediaReasons = ['event_not_found', 'clip_not_found', 'clip_not_retained', 'clip_unavailable'];

    it('lists rare misses as notices, not open issues', () => {
        const store = createIncidentWorkspaceStore();
        store.ingestWorkspacePayload(workspaceWith({ circuit_open: false, media_misses_common: false }, mediaReasons));
        expect(store.currentIssues).toHaveLength(0);
        expect(store.notices.map((incident) => incident.primaryReasonCode).sort()).toEqual([...mediaReasons].sort());
        expect(store.notices.every((incident) => !incident.live)).toBe(true);
    });

    it('opens an issue once misses are common, or when the reading does not say', () => {
        const store = createIncidentWorkspaceStore();
        store.ingestWorkspacePayload(workspaceWith({ circuit_open: false, media_misses_common: true }));
        expect(store.currentIssues.map((incident) => incident.status)).toEqual(['open']);
        expect(store.notices).toHaveLength(0);
        store.ingestWorkspacePayload(workspaceWith({ circuit_open: false }));
        expect(store.currentIssues.map((incident) => incident.status)).toEqual(['open']);
    });

    it('keeps a clip that would not decode, or a run that took too long, an open issue however rare', () => {
        const store = createIncidentWorkspaceStore();
        store.ingestWorkspacePayload(workspaceWith({ circuit_open: false, media_misses_common: false }, ['clip_decode_failed', 'video_timeout']));
        expect(store.currentIssues.map((incident) => incident.primaryReasonCode).sort()).toEqual(['clip_decode_failed', 'video_timeout']);
        expect(store.notices).toHaveLength(0);
    });
});
