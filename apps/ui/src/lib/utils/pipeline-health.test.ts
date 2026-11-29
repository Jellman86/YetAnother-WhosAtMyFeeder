import { describe, expect, it } from 'vitest';

import {
    degradingFaultDropCount,
    eventPipelineVerdict,
    faultDiagnostics,
    faultDropCount,
    faultDropReasons,
    filteredDropCount,
    filteredDropReasons,
    heldBackDropReasons,
    keyedPipelineDetections,
    recentFaultDetections,
    recentFilteredDetections,
    recentHeldBackDetections
} from './pipeline-health';

describe('event pipeline verdict', () => {
    it('stays healthy when every drop was expected filtering', () => {
        // The live instance this was found on: 12 low-confidence rejections and
        // nothing else, reported healthy by the backend.
        const pipeline = {
            status: 'ok',
            critical_failure_active: false,
            critical_failures: 0,
            dropped_events: 12,
            expected_drops: 12,
            fault_drops: 0,
            expected_drop_reasons: { filter_low_confidence: 12 },
            fault_drop_reasons: {}
        };
        expect(eventPipelineVerdict(pipeline, 'ok')).toBe('ok');
    });

    it('degrades when a drop was caused by a fault', () => {
        const pipeline = {
            status: 'ok',
            dropped_events: 5,
            expected_drops: 4,
            fault_drops: 1,
            fault_drop_reasons: { classifier_empty_results: 1 }
        };
        expect(eventPipelineVerdict(pipeline, 'ok')).toBe('degraded');
    });

    it('stays healthy when Frigate had no snapshot for one event in many', () => {
        const pipeline = {
            status: 'ok',
            started_events: 247,
            dropped_events: 1,
            fault_drops: 1,
            fault_drop_reasons: { classify_snapshot_unavailable: 1 },
            snapshot_misses_common: false
        };
        expect(degradingFaultDropCount(pipeline)).toBe(0);
        expect(eventPipelineVerdict(pipeline, 'ok')).toBe('ok');
        // Still recorded: Health lists it with the other lost events.
        expect(faultDropReasons(pipeline)).toEqual([{ reason: 'classify_snapshot_unavailable', count: 1 }]);
    });

    it('degrades once the backend says snapshot misses are common', () => {
        const pipeline = {
            status: 'ok',
            started_events: 30,
            dropped_events: 6,
            fault_drops: 6,
            fault_drop_reasons: { classify_snapshot_unavailable: 6 },
            snapshot_misses_common: true
        };
        expect(eventPipelineVerdict(pipeline, 'ok')).toBe('degraded');
    });

    it('still degrades on a snapshot timeout alone, and on other faults beside a rare miss', () => {
        const timeout = {
            status: 'ok',
            started_events: 247,
            fault_drops: 1,
            fault_drop_reasons: { classify_snapshot_timeout: 1 },
            snapshot_misses_common: false
        };
        expect(eventPipelineVerdict(timeout, 'ok')).toBe('degraded');
        const mixed = {
            status: 'ok',
            started_events: 247,
            fault_drops: 2,
            fault_drop_reasons: { classify_snapshot_unavailable: 1, save_and_notify_failed: 1 },
            snapshot_misses_common: false
        };
        expect(degradingFaultDropCount(mixed)).toBe(1);
        expect(eventPipelineVerdict(mixed, 'ok')).toBe('degraded');
    });

    it('treats a snapshot miss as a fault when the backend does not say whether misses are common', () => {
        const pipeline = { status: 'ok', started_events: 247, fault_drops: 1, fault_drop_reasons: { classify_snapshot_unavailable: 1 } };
        expect(eventPipelineVerdict(pipeline, 'ok')).toBe('degraded');
    });

    it('stays healthy when the only other drop was work held back on purpose', () => {
        const pipeline = {
            status: 'ok',
            started_events: 3,
            dropped_events: 2,
            expected_drops: 2,
            fault_drops: 0,
            expected_drop_reasons: { filter_below_threshold: 1, update_recovery_cooldown: 1 },
            fault_drop_reasons: {}
        };
        expect(eventPipelineVerdict(pipeline, 'ok')).toBe('ok');
    });

    it('reports critical while a critical failure is still active', () => {
        expect(
            eventPipelineVerdict({ status: 'degraded', critical_failure_active: true, fault_drops: 0 }, 'ok')
        ).toBe('critical');
    });

    it('repeats the status the backend reported rather than inventing one', () => {
        expect(eventPipelineVerdict({ status: 'degraded', fault_drops: 0 }, 'ok')).toBe('degraded');
    });

    it('calls a pipeline that has had nothing to process idle, not healthy', () => {
        // "Processing detections normally" with nothing processed claims work that was not seen.
        expect(eventPipelineVerdict({ status: 'ok', started_events: 0, fault_drops: 0 }, 'ok')).toBe('idle');
        expect(eventPipelineVerdict({ status: 'ok', started_events: 3, fault_drops: 0 }, 'ok')).toBe('ok');
        expect(eventPipelineVerdict({ status: 'degraded', started_events: 0, fault_drops: 0 }, 'ok')).toBe('degraded');
    });

    it('falls back only when the backend sent no status', () => {
        expect(eventPipelineVerdict({}, 'unknown')).toBe('unknown');
        expect(eventPipelineVerdict(null, 'unknown')).toBe('unknown');
        expect(eventPipelineVerdict({ status: '   ' }, 'unknown')).toBe('unknown');
    });

    it('ignores an older backend that does not send the split counters', () => {
        expect(eventPipelineVerdict({ status: 'ok', dropped_events: 12 }, 'ok')).toBe('ok');
    });
});

describe('drop counts', () => {
    const pipeline = {
        expected_drops: 16,
        fault_drops: 2,
        expected_drop_reasons: {
            filter_low_confidence: 12,
            filter_blocked_label: 1,
            update_recovery_cooldown: 2,
            nest_mode_dedupe: 1
        },
        fault_drop_reasons: { classify_snapshot_timeout: 2 }
    };

    it('separates what the filter rejected from faults', () => {
        expect(filteredDropCount(pipeline)).toBe(13);
        expect(faultDropCount(pipeline)).toBe(2);
    });

    it('keeps work held back on purpose out of the filter, which is about identification settings', () => {
        expect(filteredDropReasons(pipeline).map(entry => entry.reason)).toEqual([
            'filter_low_confidence',
            'filter_blocked_label'
        ]);
        expect(heldBackDropReasons(pipeline)).toEqual([
            { reason: 'update_recovery_cooldown', count: 2 },
            { reason: 'nest_mode_dedupe', count: 1 }
        ]);
    });

    it('orders reasons by how often they happened', () => {
        expect(filteredDropReasons(pipeline)).toEqual([
            { reason: 'filter_low_confidence', count: 12 },
            { reason: 'filter_blocked_label', count: 1 }
        ]);
        expect(faultDropReasons(pipeline)).toEqual([{ reason: 'classify_snapshot_timeout', count: 2 }]);
    });

    it('treats missing, zero and unusable values as nothing to report', () => {
        expect(filteredDropCount({})).toBe(0);
        expect(filteredDropCount(null)).toBe(0);
        expect(faultDropCount({ fault_drops: 'lots' })).toBe(0);
        expect(faultDropCount({ fault_drops: -3 })).toBe(0);
        expect(filteredDropReasons({ expected_drop_reasons: [] })).toEqual([]);
        expect(filteredDropReasons({ expected_drop_reasons: { filter_low_confidence: 0 } })).toEqual([]);
        expect(heldBackDropReasons(null)).toEqual([]);
    });
});

describe('recent filtered detections', () => {
    const outcomes = [
        { event_id: 'a', outcome: 'completed', duration_ms: 3 },
        { event_id: 'b', outcome: 'dropped', reason: 'filter_low_confidence', label: 'Catharus fuscescens', score: 0.1115, timestamp: '2026-08-15T05:53:06Z' },
        { event_id: 'c', outcome: 'dropped', reason: 'classifier_empty_results' },
        { event_id: 'd', outcome: 'dropped', reason: 'filter_low_confidence', label: 'Oryctolagus cuniculus', score: 0.2074, timestamp: '2026-08-15T06:15:57Z' }
    ];

    it('lists what the filter rejected, newest first', () => {
        expect(recentFilteredDetections({ recent_outcomes: outcomes })).toEqual([
            { eventId: 'd', reason: 'filter_low_confidence', label: 'Oryctolagus cuniculus', score: 0.2074, timestamp: '2026-08-15T06:15:57Z' },
            { eventId: 'b', reason: 'filter_low_confidence', label: 'Catharus fuscescens', score: 0.1115, timestamp: '2026-08-15T05:53:06Z' }
        ]);
    });

    it('leaves fault drops to the pipeline card', () => {
        const reasons = recentFilteredDetections({ recent_outcomes: outcomes }).map(entry => entry.reason);
        expect(reasons).not.toContain('classifier_empty_results');
    });

    it('exposes fault drops separately for the health activity timeline', () => {
        expect(recentFaultDetections({ recent_outcomes: outcomes })).toEqual([
            {
                eventId: 'c',
                reason: 'classifier_empty_results',
                label: null,
                score: null,
                timestamp: null
            }
        ]);
    });

    it('keeps work held back on purpose off the fault list but still on the record', () => {
        const withHeldBack = [
            ...outcomes,
            { event_id: 'e', outcome: 'dropped', reason: 'update_recovery_cooldown', severity: 'info', timestamp: '2026-08-15T06:16:30Z' },
            { event_id: 'f', outcome: 'dropped', reason: 'live_event_coalesced', severity: 'warning' }
        ];
        expect(recentFaultDetections({ recent_outcomes: withHeldBack }).map(entry => entry.eventId)).toEqual(['f', 'c']);
        expect(recentFilteredDetections({ recent_outcomes: withHeldBack }).map(entry => entry.eventId)).toEqual(['d', 'b']);
        expect(recentHeldBackDetections({ recent_outcomes: withHeldBack })).toEqual([
            { eventId: 'e', reason: 'update_recovery_cooldown', label: null, score: null, timestamp: '2026-08-15T06:16:30Z', camera: null }
        ]);
    });

    it('says which camera a skipped event came from and names the species nest mode already saved', () => {
        const skipped = [
            { event_id: 'p', outcome: 'dropped', reason: 'update_recovery_cooldown', severity: 'info', camera: 'patiocam', timestamp: '2026-08-15T06:16:30Z' },
            { event_id: 'n', outcome: 'dropped', reason: 'nest_mode_dedupe', severity: 'info', camera: 'nestbox', species: 'Parus major', dedupe_minutes: 30, timestamp: '2026-08-15T06:17:00Z' }
        ];
        expect(recentHeldBackDetections({ recent_outcomes: skipped })).toEqual([
            { eventId: 'n', reason: 'nest_mode_dedupe', label: 'Parus major', score: null, timestamp: '2026-08-15T06:17:00Z', camera: 'nestbox' },
            { eventId: 'p', reason: 'update_recovery_cooldown', label: null, score: null, timestamp: '2026-08-15T06:16:30Z', camera: 'patiocam' }
        ]);
    });

    it('keeps a drop graded by an older backend without a severity on the fault list', () => {
        const older = [{ event_id: 'g', outcome: 'dropped', reason: 'update_recovery_cooldown' }];
        expect(recentFaultDetections({ recent_outcomes: older }).map(entry => entry.eventId)).toEqual(['g']);
        expect(recentHeldBackDetections({ recent_outcomes: older })).toEqual([]);
    });

    it('honours the limit and tolerates unusable payloads', () => {
        expect(recentFilteredDetections({ recent_outcomes: outcomes }, 1)).toHaveLength(1);
        expect(recentFilteredDetections({ recent_outcomes: 'nope' })).toEqual([]);
        expect(recentFilteredDetections({})).toEqual([]);
        expect(recentFilteredDetections(null)).toEqual([]);
    });

    it('skips rows with no event id or missing label', () => {
        const entries = recentFilteredDetections({
            recent_outcomes: [
                { outcome: 'dropped', reason: 'filter_low_confidence', label: 'No id' },
                { event_id: 'e', outcome: 'dropped', reason: 'filter_blocked_label' }
            ]
        });
        expect(entries).toEqual([
            { eventId: 'e', reason: 'filter_blocked_label', label: null, score: null, timestamp: null }
        ]);
    });
});

describe('backend diagnostics list', () => {
    it('keeps warnings and errors and drops expected filtering noise', () => {
        const events = [
            { id: '1', severity: 'info', reason_code: 'drop_filter_low_confidence' },
            { id: '2', severity: 'warning', reason_code: 'drop_classifier_empty_results' },
            { id: '3', severity: 'error', reason_code: 'drop_save_and_notify_failed' },
            { id: '4', severity: 'INFO', reason_code: 'drop_filter_blocked_label' }
        ];
        expect(faultDiagnostics(events).map(event => event.id)).toEqual(['2', '3']);
    });

    it('treats a missing severity as a warning rather than hiding it', () => {
        const withoutSeverity: Array<{ id: string; severity?: string }> = [{ id: '1' }];
        expect(faultDiagnostics(withoutSeverity)).toHaveLength(1);
        expect(faultDiagnostics(null)).toEqual([]);
    });
});


describe('pipeline attempt identity', () => {
    const entry = { eventId: 'event', timestamp: null, reason: 'filter_low_confidence', label: null, score: null };

    it('preserves repeated attempts, including identical records', () => {
        const rows = keyedPipelineDetections([entry, { ...entry }]);
        expect(rows.map(row => row.entry)).toEqual([entry, entry]);
        expect(new Set(rows.map(row => row.key)).size).toBe(2);
    });

    it('keeps existing keys stable when a new attempt arrives at the front', () => {
        const before = keyedPipelineDetections([entry, { ...entry }]);
        const after = keyedPipelineDetections([{ ...entry }, entry, { ...entry }]);
        expect(after.slice(1)).toEqual(before);
        expect(new Set(after.map(row => row.key)).size).toBe(3);
    });

    it('keeps delimiter-like event metadata distinct without changing the inputs', () => {
        const entries = [entry, { ...entry, eventId: 'event:null', timestamp: 'null' }];
        const rows = keyedPipelineDetections(entries);
        expect(new Set(rows.map(row => row.key)).size).toBe(2);
        expect(entries).toEqual([entry, { ...entry, eventId: 'event:null', timestamp: 'null' }]);
    });
});
