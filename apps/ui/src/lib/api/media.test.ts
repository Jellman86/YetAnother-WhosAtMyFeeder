import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
    fetchBirdScan,
    startBirdScan,
    checkRecordingClipAvailable,
    fetchSnapshotStatus,
    generateHighQualityBirdCropSnapshot,
    fetchSnapshotCandidates,
    dismissSnapshotCandidate,
    applySnapshotCandidate,
    getHlsUrl,
    getOriginalFrigateSnapshotUrl,
    getRecordingHlsUrl,
    getThumbnailUrl
} from './media';

describe('HLS media URLs', () => {
    it('builds event and recording playlist URLs through the auth parameter helper', () => {
        expect(getHlsUrl('evt/a')).toContain('/api/frigate/evt%2Fa/hls/master.m3u8');
        expect(getRecordingHlsUrl('evt/a')).toContain('/api/frigate/evt%2Fa/recording-hls/master.m3u8');
    });
});

describe('checkRecordingClipAvailable', () => {
    beforeEach(() => {
        vi.restoreAllMocks();
    });

    it('returns both availability and persisted fetch state from the recording HEAD response', async () => {
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(
            new Response(null, {
                status: 200,
                headers: {
                    'X-YAWAMF-Recording-Clip-Ready': 'cached',
                    'X-YAWAMF-Recording-Clip-State': 'complete',
                    'X-YAWAMF-Recording-Clip-Duration': '30.12'
                }
            })
        );

        await expect(checkRecordingClipAvailable('evt-3')).resolves.toEqual({
            available: true,
            fetched: true,
            state: 'complete',
            durationSeconds: 30.12
        });
    });

    it('reports a cached partial without promoting it as fetched', async () => {
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(
            new Response(null, {
                status: 200,
                headers: {
                    'X-YAWAMF-Recording-Clip-Ready': 'partial',
                    'X-YAWAMF-Recording-Clip-State': 'partial',
                    'X-YAWAMF-Recording-Clip-Duration': '20.00'
                }
            })
        );

        await expect(checkRecordingClipAvailable('evt-partial')).resolves.toEqual({
            available: true,
            fetched: false,
            state: 'partial',
            durationSeconds: 20
        });
    });
});

describe('snapshot HQ crop helpers', () => {
    beforeEach(() => {
        vi.restoreAllMocks();
    });

    it('fetches snapshot status from the media proxy', async () => {
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(
            Response.json({
                event_id: 'evt-7',
                cached: true,
                source: 'high_quality_snapshot',
                high_quality_event_snapshots_enabled: true,
                high_quality_bird_crop_enabled: true,
                already_hq_bird_crop: false,
                can_generate_hq_bird_crop: true
            })
        );

        await expect(fetchSnapshotStatus('evt-7')).resolves.toMatchObject({
            event_id: 'evt-7',
            source: 'high_quality_snapshot',
            can_generate_hq_bird_crop: true
        });
        expect(globalThis.fetch).toHaveBeenCalledWith(
            '/api/frigate/evt-7/snapshot/status',
            expect.objectContaining({ headers: expect.any(Object) })
        );
    });

    it('posts manual HQ bird crop generation requests', async () => {
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(
            Response.json({
                event_id: 'evt-8',
                status: 'generated_hq_bird_crop',
                result: 'bird_crop_replaced',
                cached: true,
                source: 'high_quality_bird_crop',
                high_quality_event_snapshots_enabled: true,
                high_quality_bird_crop_enabled: true,
                already_hq_bird_crop: true,
                can_generate_hq_bird_crop: false
            })
        );

        await expect(generateHighQualityBirdCropSnapshot('evt-8')).resolves.toMatchObject({
            event_id: 'evt-8',
            status: 'generated_hq_bird_crop',
            source: 'high_quality_bird_crop'
        });
        expect(globalThis.fetch).toHaveBeenCalledWith(
            '/api/frigate/evt-8/snapshot/hq-bird-crop?regenerate=true',
            expect.objectContaining({
                method: 'POST',
                headers: expect.any(Object)
            })
        );
    });

    it('fetches snapshot candidates and auth-wraps thumbnail URLs', async () => {
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(
            Response.json({
                event_id: 'evt-9',
                current_source: 'hq_candidate_model_crop',
                current_candidate_id: 'cand-1',
                candidates: [
                    {
                        candidate_id: 'cand-1',
                        frame_index: 12,
                        source_mode: 'model_crop',
                        clip_variant: 'recording',
                        ranking_score: 0.92,
                        selected: true,
                        image_url: '/api/frigate/evt-9/snapshot/candidates/cand-1/image.jpg',
                        thumbnail_url: '/api/frigate/evt-9/snapshot/candidates/cand-1/thumbnail.jpg'
                    }
                ]
            })
        );

        await expect(fetchSnapshotCandidates('evt-9')).resolves.toMatchObject({
            event_id: 'evt-9',
            current_candidate_id: 'cand-1',
            candidates: [
                expect.objectContaining({
                    candidate_id: 'cand-1',
                    image_url: expect.stringContaining('/api/frigate/evt-9/snapshot/candidates/cand-1/image.jpg'),
                    thumbnail_url: expect.stringContaining('/api/frigate/evt-9/snapshot/candidates/cand-1/thumbnail.jpg')
                })
            ]
        });
    });

    it('stops a snapshot-candidate read when the caller aborts it', async () => {
        const signals: AbortSignal[] = [];
        vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => {
            const signal = init?.signal ?? new AbortController().signal;
            signals.push(signal);
            return new Promise((_resolve, reject) => {
                signal.addEventListener('abort', () => reject(new DOMException('The operation was aborted.', 'AbortError')));
            });
        });
        const controller = new AbortController();
        const pending = fetchSnapshotCandidates('evt-9', controller.signal);
        controller.abort();
        await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
        expect(signals[0]?.aborted).toBe(true);
    });

    it('posts snapshot apply requests', async () => {
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(
            Response.json({
                event_id: 'evt-10',
                status: 'applied',
                applied_mode: 'candidate',
                applied_candidate_id: 'cand-2',
                cached: true,
                source: 'hq_candidate_model_crop',
                high_quality_event_snapshots_enabled: true,
                high_quality_bird_crop_enabled: true,
                already_hq_bird_crop: false,
                can_generate_hq_bird_crop: true
            })
        );

        await expect(applySnapshotCandidate('evt-10', { mode: 'candidate', candidate_id: 'cand-2' })).resolves.toMatchObject({
            event_id: 'evt-10',
            applied_candidate_id: 'cand-2',
            source: 'hq_candidate_model_crop'
        });
        expect(globalThis.fetch).toHaveBeenCalledWith(
            '/api/frigate/evt-10/snapshot/apply',
            expect.objectContaining({
                method: 'POST',
                headers: expect.any(Object),
                body: JSON.stringify({ mode: 'candidate', candidate_id: 'cand-2' })
            })
        );
    });

    it('removes one photo choice with the same body as before when it has no other framings', async () => {
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ event_id: 'evt-12', candidates: [] }));

        await dismissSnapshotCandidate('evt-12', 'as-recorded', true);

        expect(globalThis.fetch).toHaveBeenCalledWith(
            '/api/frigate/evt-12/snapshot/candidates/as-recorded',
            expect.objectContaining({ method: 'PATCH', body: JSON.stringify({ dismissed: true }) })
        );
    });

    it('removes every framing of a folded choice in one request and returns what it removed (#1107)', async () => {
        const removed = [
            { candidate_id: 'crop', content_identity: 'a'.repeat(64) },
            { candidate_id: 'scene', content_identity: 'b'.repeat(64) }
        ];
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({
            event_id: 'evt-13',
            changed_dismissals: removed,
            candidates: [{
                candidate_id: 'crop',
                frame_index: 1,
                source_mode: 'model_crop',
                clip_variant: 'event',
                ranking_score: 0.5,
                selected: false,
                photo_hidden: true,
                thumbnail_url: '/api/frigate/evt-13/snapshot/candidates/crop/thumbnail.jpg'
            }]
        }));

        const response = await dismissSnapshotCandidate('evt-13', 'crop', false, {
            companionCandidateIds: ['scene'],
            expectedContentIdentities: { crop: removed[0].content_identity, scene: removed[1].content_identity }
        });

        expect(response.changed_dismissals).toEqual(removed);
        expect(response.candidates[0].thumbnail_url).toContain('/api/frigate/evt-13/snapshot/candidates/crop/thumbnail.jpg');
        expect(globalThis.fetch).toHaveBeenCalledWith(
            '/api/frigate/evt-13/snapshot/candidates/crop',
            expect.objectContaining({
                method: 'PATCH',
                body: JSON.stringify({
                    dismissed: false,
                    companion_candidate_ids: ['scene'],
                    expected_content_identities: { crop: removed[0].content_identity, scene: removed[1].content_identity }
                })
            })
        );
    });

    it('builds an original Frigate snapshot URL through auth params', () => {
        expect(getOriginalFrigateSnapshotUrl('evt-11')).toContain('/api/frigate/evt-11/snapshot/original.jpg');
    });
});

describe('getThumbnailUrl', () => {
    it('keeps the plain URL until a run has settled, then versions it by the settled count', () => {
        expect(getThumbnailUrl('evt-1')).toMatch(/\/api\/frigate\/evt-1\/thumbnail\.jpg$/);
        expect(getThumbnailUrl('evt-1', 0)).toMatch(/\/api\/frigate\/evt-1\/thumbnail\.jpg$/);
        expect(getThumbnailUrl('evt-1', 2)).toMatch(/\/api\/frigate\/evt-1\/thumbnail\.jpg\?v=2$/);
    });
});

describe('manual bird scan API', () => {
    beforeEach(() => vi.restoreAllMocks());
    it('reads only the requested scene and starts an explicit scan without applying a photo', async () => {
        const payload = { event_id: 'event/a', candidate_id: 'scene b', status: 'queued', available: true, unavailable_reason: null, error: null, result_count: null, retained_previous: false, updated_at: null };
        const fetcher = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } }));
        await fetchBirdScan('event/a', 'scene b', 'old-revision');
        expect(fetcher.mock.calls[0][0]).toBe('/api/frigate/event%2Fa/birds/scan?candidate_id=scene%20b&expected_media_version=old-revision');
        await startBirdScan('event/a', 'scene b', 'old-revision', true);
        expect(fetcher.mock.calls[1][0]).toBe('/api/frigate/event%2Fa/birds/scan');
        expect(fetcher.mock.calls[1][1]?.method).toBe('POST');
        expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body))).toEqual({ candidate_id: 'scene b', expected_media_version: 'old-revision', force: true });
        expect(fetcher).toHaveBeenCalledTimes(2);
    });
});

describe('fetchReadiness', () => {
    beforeEach(() => {
        vi.restoreAllMocks();
    });

    const body = { ready: false, db_pool_initialized: true, startup_warnings: [{ phase: 'telemetry_start', error: 'boom' }], startup_instance_id: 'abc', startup_started_at: '2026-11-13T17:00:00Z' };

    it('keeps the start time when the instance is running but not ready', async () => {
        // A startup warning makes the probe answer 503, but the process is still up and its
        // start time is still known; discarding it left About saying "Running for: unknown".
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(body), { status: 503, headers: { 'Content-Type': 'application/json' } }));
        const { fetchReadiness } = await import('./media');
        const readiness = await fetchReadiness();
        expect(readiness.ready).toBe(false);
        expect(readiness.startup_started_at).toBe('2026-11-13T17:00:00Z');
    });

    it('still fails when the answer is not a readiness report', async () => {
        vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('<html>Bad gateway</html>', { status: 502, headers: { 'Content-Type': 'text/html' } }));
        const { fetchReadiness } = await import('./media');
        await expect(fetchReadiness()).rejects.toThrow();
    });
});
