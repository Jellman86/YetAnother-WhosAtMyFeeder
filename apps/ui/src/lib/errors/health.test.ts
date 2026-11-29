import { describe, expect, it } from 'vitest';

import { getFrigateMediaAdvisory, getVideoClassifierCardState } from './health';

describe('frigate media advisory', () => {
    const health = (started: number, dropReasons: Record<string, number>, common?: boolean) => ({
        event_pipeline: { started_events: started, drop_reasons: dropReasons, snapshot_misses_common: common }
    });

    it('is elevated exactly when the backend says snapshot misses are common', () => {
        const advisory = getFrigateMediaAdvisory(health(30, { classify_snapshot_unavailable: 6 }, true));
        expect(advisory.elevated).toBe(true);
        expect(advisory.dropped).toBe(6);
        expect(advisory.rate).toBeCloseTo(0.2);
        expect(getFrigateMediaAdvisory(health(247, { classify_snapshot_unavailable: 1 }, false)).elevated).toBe(false);
    });

    it('counts snapshot timeout drops too, but not config-driven filter drops', () => {
        const advisory = getFrigateMediaAdvisory(
            health(100, { classify_snapshot_unavailable: 10, classify_snapshot_timeout: 8, filter_low_confidence: 500 }, true)
        );
        expect(advisory.dropped).toBe(18);
    });

    it('makes no judgement of its own when the backend does not say', () => {
        expect(getFrigateMediaAdvisory(health(100, { classify_snapshot_unavailable: 30 })).elevated).toBe(false);
    });

    it('is safe with missing/empty health', () => {
        expect(getFrigateMediaAdvisory(null).elevated).toBe(false);
        expect(getFrigateMediaAdvisory({}).elevated).toBe(false);
        expect(getFrigateMediaAdvisory({ event_pipeline: {} }).dropped).toBe(0);
    });
});

describe('video classifier health card state', () => {
    it('derives processing when active jobs exist even if backend status is absent', () => {
        const state = getVideoClassifierCardState({
            video_classifier: {
                active: 1,
                pending: 0,
                circuit_open: false,
                failure_count: 0
            }
        });

        expect(state.status).toBe('processing');
        expect(state.active).toBe(1);
        // Not paused: there is no "Closed" breaker time to show.
        expect(state.pausedUntil).toBeNull();
    });

    it('reports when video analysis is paused after repeated failures, and until when', () => {
        const state = getVideoClassifierCardState({
            video_classifier: { circuit_open: true, failure_count: 5, open_until: '2026-11-15T14:05:00Z' }
        });
        expect(state.status).toBe('open');
        expect(state.paused).toBe(true);
        expect(state.pausedUntil).toBe('2026-11-15T14:05:00Z');
        expect(state.failureCount).toBe(5);
    });

    it('prefers the explicit backend status when it is available', () => {
        const state = getVideoClassifierCardState({
            video_classifier: {
                status: 'queued',
                active: 0,
                pending: 3,
                circuit_open: false,
                failure_count: 0
            }
        });

        expect(state.status).toBe('queued');
    });
});
