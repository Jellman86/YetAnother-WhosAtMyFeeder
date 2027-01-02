import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { fetchDailySummary } from './stats';

let requests: AbortSignal[] = [];

function stalledBodyFetch(): typeof fetch {
    return ((_url: RequestInfo | URL, init?: RequestInit) => {
        const signal = init?.signal ?? new AbortController().signal;
        requests.push(signal);
        const body = new ReadableStream<Uint8Array>({
            start(controller) {
                controller.enqueue(new TextEncoder().encode('{"partial": '));
                signal.addEventListener('abort', () => controller.error(new DOMException('The operation was aborted.', 'AbortError')));
            }
        });
        return Promise.resolve(new Response(body, { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }) as typeof fetch;
}

beforeEach(() => {
    requests = [];
    vi.useFakeTimers();
    vi.stubGlobal('fetch', stalledBodyFetch());
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
});

describe('fetchDailySummary', () => {
    it('times out when the body stalls after the headers, so a queued read cannot hang the desk', async () => {
        const outcome = fetchDailySummary('today').then(() => 'resolved', () => 'rejected');
        await vi.advanceTimersByTimeAsync(30_001);
        expect(requests[0]?.aborted).toBe(true);
        await expect(outcome).resolves.toBe('rejected');
    });

    it('honours the caller abort while the body is still arriving', async () => {
        const controller = new AbortController();
        const outcome = fetchDailySummary('today', controller.signal).then(() => 'resolved', () => 'rejected');
        await vi.advanceTimersByTimeAsync(0);
        controller.abort();
        await vi.advanceTimersByTimeAsync(0);
        expect(requests[0]?.aborted).toBe(true);
        await expect(outcome).resolves.toBe('rejected');
    });
});
