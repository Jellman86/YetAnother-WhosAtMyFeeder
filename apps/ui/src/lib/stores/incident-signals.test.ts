import { describe, expect, it } from 'vitest';
import { INCIDENT_SIGNAL_PATHS, NOTICE_INCIDENTS, STATEFUL_INCIDENTS, readSignal, type IncidentSignalPath } from './incident-signals';

describe('incident signals', () => {
    it('are exactly the paths the stateful and notice incidents are resolved from', () => {
        const read = new Set<IncidentSignalPath>();
        // A reading where every signal is set, so every branch of every predicate reads.
        const reading = (path: IncidentSignalPath) => {
            read.add(path);
            return path.endsWith('.queued') ? 1 : true;
        };
        for (const incident of STATEFUL_INCIDENTS) incident.isOpen(reading);
        for (const incident of NOTICE_INCIDENTS) incident.isCommon(reading);
        expect([...read].sort()).toEqual([...INCIDENT_SIGNAL_PATHS].sort());
    });

    it('calls Frigate snapshot misses common only when the backend says so', () => {
        const [incident] = NOTICE_INCIDENTS;
        const reading = (common: unknown) => (path: IncidentSignalPath) =>
            path === 'event_pipeline.snapshot_misses_common' ? common : undefined;
        expect(incident.reasons).toEqual(['drop_classify_snapshot_unavailable']);
        expect(incident.isCommon(reading(true))).toBe(true);
        expect(incident.isCommon(reading(false))).toBe(false);
        expect(incident.isCommon(reading(undefined))).toBeNull();
    });

    it('calls Frigate media misses in video analysis common only when the backend says so', () => {
        const incident = NOTICE_INCIDENTS.find((candidate) => candidate.component === 'auto_video_classifier');
        const reading = (common: unknown) => (path: IncidentSignalPath) =>
            path === 'video_classifier.media_misses_common' ? common : undefined;
        expect(incident?.reasons).toEqual(['event_not_found', 'clip_not_found', 'clip_not_retained', 'clip_unavailable']);
        expect(incident?.isCommon(reading(true))).toBe(true);
        expect(incident?.isCommon(reading(false))).toBe(false);
        expect(incident?.isCommon(reading(undefined))).toBeNull();
    });

    it('keeps the set-aside media incident open until the last file has gone back', () => {
        const incident = STATEFUL_INCIDENTS.find(
            (candidate) => candidate.component === 'media_cache' && candidate.reasons.includes('media_set_aside_unreturned')
        );
        const reading = (pending: unknown) => (path: IncidentSignalPath) =>
            path === 'media_storage.set_aside_pending' ? pending : undefined;
        expect(incident?.reasons).toEqual(['media_set_aside_unreturned']);
        expect(incident?.isOpen(reading(2))).toBe(true);
        expect(incident?.isOpen(reading(0))).toBe(false);
        // An older backend that does not report the count leaves the incident as recorded.
        expect(incident?.isOpen(reading(undefined))).toBeNull();
    });

    it('keeps the kept-copies incident open while any recovery copy is on disk', () => {
        const incident = STATEFUL_INCIDENTS.find(
            (candidate) => candidate.component === 'media_cache' && candidate.reasons.includes('media_kept_copies')
        );
        const reading = (kept: unknown) => (path: IncidentSignalPath) => (path === 'media_storage.kept_copies' ? kept : undefined);
        expect(incident?.isOpen(reading(1))).toBe(true);
        expect(incident?.isOpen(reading(0))).toBe(false);
        expect(incident?.isOpen(reading(undefined))).toBeNull();
    });

    it('reads worker pools under ml or at the top level, as /health has reported them', () => {
        expect(readSignal({ ml: { worker_pools: { background: { circuit_open: true } } } }, 'ml.worker_pools.background.circuit_open')).toBe(true);
        expect(readSignal({ worker_pools: { background: { circuit_open: true } } }, 'ml.worker_pools.background.circuit_open')).toBe(true);
        expect(readSignal(null, 'video_classifier.circuit_open')).toBeUndefined();
    });
});
