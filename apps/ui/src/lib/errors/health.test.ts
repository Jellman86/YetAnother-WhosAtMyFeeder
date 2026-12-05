import { describe, expect, it } from 'vitest';

import { getFrigateMediaAdvisory, getVideoClassifierCardState, getVideoMediaMissRate } from './health';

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
        expect(getFrigateMediaAdvisory(health(30, { classify_snapshot_unavailable: 6 }, false)).elevated).toBe(false);
    });

    it('counts snapshot timeout drops too, but not config-driven filter drops', () => {
        const advisory = getFrigateMediaAdvisory(
            health(100, { classify_snapshot_unavailable: 10, classify_snapshot_timeout: 8, filter_low_confidence: 500 }, true)
        );
        expect(advisory.dropped).toBe(18);
    });

    it.each([
        [30, { classify_snapshot_unavailable: 3, classify_snapshot_timeout: 3 }, true],
        [19, { classify_snapshot_unavailable: 6 }, false],
        [20, { classify_snapshot_unavailable: 4 }, false],
        [40, { classify_snapshot_unavailable: 5, filter_low_confidence: 20 }, false],
        [40, { classify_snapshot_unavailable: 6 }, true]
    ] as const)('preserves the advice on older backends with %i started events and drops %j', (started, reasons, elevated) => {
        expect(getFrigateMediaAdvisory(health(started, reasons)).elevated).toBe(elevated);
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
        expect(state.settledByReason).toEqual([]);
    });

    it('parses settled_jobs_by_reason as positive integers sorted by count descending then reason ascending', () => {
        const state = getVideoClassifierCardState({
            video_classifier: {
                active: 0,
                pending: 0,
                circuit_open: false,
                failure_count: 0,
                settled_jobs_by_reason: {
                    stale_timeout: 2,
                    auto_video_off: 7,
                    auto_video_backlog_expired: 2,
                    ignored_zero: 0,
                    ignored_negative: -3,
                    ignored_float: 1.5,
                    ignored_nan: Number.NaN,
                    ignored_string: '4'
                }
            }
        });

        expect(state.settledByReason).toEqual([
            { reason: 'auto_video_off', count: 7 },
            { reason: 'auto_video_backlog_expired', count: 2 },
            { reason: 'stale_timeout', count: 2 }
        ]);
    });

    it('defaults settledByReason to empty when absent or malformed', () => {
        expect(getVideoClassifierCardState(null).settledByReason).toEqual([]);
        expect(getVideoClassifierCardState({ video_classifier: { settled_jobs_by_reason: null } }).settledByReason).toEqual([]);
        expect(getVideoClassifierCardState({ video_classifier: { settled_jobs_by_reason: [] } }).settledByReason).toEqual([]);
    });
});

describe('video media miss rate', () => {
    it('reports measured recent counts and percentage only when misses are common', () => {
        expect(
            getVideoMediaMissRate({
                video_classifier: { media_misses_common: true, media_miss_count: 13, media_attempts: 50 }
            })
        ).toEqual({ misses: 13, attempts: 50, percent: 26 });

        expect(
            getVideoMediaMissRate({
                video_classifier: { media_misses_common: false, media_miss_count: 2, media_attempts: 50 }
            })
        ).toBeNull();
    });

    it('returns null when counts are absent or zero rather than claiming an unmeasured rate', () => {
        expect(getVideoMediaMissRate({ video_classifier: { media_misses_common: true } })).toBeNull();
        expect(getVideoMediaMissRate({ video_classifier: { media_misses_common: true, media_miss_count: 0, media_attempts: 50 } })).toBeNull();
        expect(getVideoMediaMissRate({ video_classifier: { media_misses_common: true, media_miss_count: 5, media_attempts: 0 } })).toBeNull();
        expect(getVideoMediaMissRate(null)).toBeNull();
    });
});
