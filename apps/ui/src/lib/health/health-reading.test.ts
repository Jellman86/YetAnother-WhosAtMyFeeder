import { describe, expect, it } from 'vitest';
import { asGuarded } from '../test-support/guarded';
import type { DiagnosticsHealthDetail } from '../api/diagnostics';
import { HealthReading } from './health-reading.svelte';

function detail(generatedAt: string): DiagnosticsHealthDetail {
    return {
        generated_at: generatedAt,
        health: { status: 'ok' },
        connections: {
            mqtt: { state: 'connected', server: 'mqtt', port: 1883 },
            frigate: { state: 'reachable', url: 'http://frigate:5000', availability: 'online' },
            generated_at: generatedAt
        },
        measured_problems: []
    } as DiagnosticsHealthDetail;
}

/** A fetch whose answers the test settles by hand, recording the signal each read was given. */
function heldFetch() {
    const reads: Array<{ signal: AbortSignal; resolve: (value: DiagnosticsHealthDetail) => void; reject: (error: Error) => void }> = [];
    const fetch = (signal: AbortSignal) => asGuarded(new Promise<DiagnosticsHealthDetail>((resolve, reject) => {
        reads.push({ signal, resolve, reject });
        signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
    }));
    return { reads, fetch };
}

describe('Health reading', () => {
    it('claims no state before its first read settles, then is read', async () => {
        const { reads, fetch } = heldFetch();
        const reading = new HealthReading(fetch);
        expect(reading.freshness).toBe('reading');
        const read = reading.refresh();
        expect(reading.refreshing).toBe(true);
        reads[0].resolve(detail('2026-12-20T00:00:00Z'));
        await expect(read).resolves.toBe(true);
        expect(reading.freshness).toBe('read');
        expect(reading.refreshing).toBe(false);
    });

    it('says a first read that failed failed, and a later failure keeps the last reading as stale', async () => {
        const { reads, fetch } = heldFetch();
        const reading = new HealthReading(fetch);
        const first = reading.refresh();
        reads[0].reject(new Error('HTTP 502'));
        await expect(first).resolves.toBe(false);
        expect(reading.freshness).toBe('failed');
        const second = reading.refresh();
        reads[1].resolve(detail('2026-12-20T00:01:00Z'));
        await second;
        const third = reading.refresh();
        reads[2].reject(new Error('HTTP 502'));
        await expect(third).resolves.toBe(false);
        expect(reading.freshness).toBe('stale');
        expect(reading.detail?.generated_at).toBe('2026-12-20T00:01:00Z');
        expect(reading.settled.error).toBe('HTTP 502');
    });

    it('cancels a read in flight when a newer one starts, so an older answer never lands', async () => {
        const { reads, fetch } = heldFetch();
        const reading = new HealthReading(fetch);
        const older = reading.refresh();
        const newer = reading.refresh();
        expect(reads[0].signal.aborted).toBe(true);
        // The newer read answers for the older one, so a follower does not retry it.
        await expect(older).resolves.toBe(true);
        reads[1].resolve(detail('2026-12-20T00:02:00Z'));
        await expect(newer).resolves.toBe(true);
        expect(reading.detail?.generated_at).toBe('2026-12-20T00:02:00Z');
    });

    it('lets nothing land after the page stops, and cancels with the follower that asked', async () => {
        const { reads, fetch } = heldFetch();
        const reading = new HealthReading(fetch);
        const follower = new AbortController();
        const read = reading.refresh(follower.signal);
        follower.abort();
        expect(reads[0].signal.aborted).toBe(true);
        await expect(read).resolves.toBe(false);
        reading.refresh();
        reading.stop();
        expect(reads[1].signal.aborted).toBe(true);
        expect(reading.detail).toBeNull();
        expect(reading.refreshing).toBe(false);
    });
});
