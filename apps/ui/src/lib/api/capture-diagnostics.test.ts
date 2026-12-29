import { afterEach, describe, expect, it, vi } from 'vitest';
import { fetchCaptureDiagnosticLog } from './capture-diagnostics';
import { ApiRequestError } from './core';

afterEach(() => vi.unstubAllGlobals());

function answer(status: number, body: unknown) {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
}

describe('fetchCaptureDiagnosticLog', () => {
    it('reads each kind from its own address, with the identifier escaped', async () => {
        const fetchMock = answer(200, { capture_id: 'x' });
        await fetchCaptureDiagnosticLog('bird', '1700.5-a/../b?c');
        await fetchCaptureDiagnosticLog('garden', 'f0');
        const urls = fetchMock.mock.calls.map((call) => String((call as unknown[])[0]));
        expect(urls[0]).toMatch(/\/api\/diagnostics\/captures\/bird\/1700\.5-a%2F\.\.%2Fb%3Fc$/);
        expect(urls[1]).toMatch(/\/api\/diagnostics\/captures\/garden\/f0$/);
    });

    it('never keeps the owner-only answer in the browser cache', async () => {
        const fetchMock = answer(200, {});
        await fetchCaptureDiagnosticLog('bird', 'a');
        expect((fetchMock.mock.calls[0] as unknown[])[1]).toMatchObject({ cache: 'no-store' });
    });

    it('keeps the status of a refusal and stops when it is cancelled', async () => {
        answer(404, { detail: 'No' });
        await expect(fetchCaptureDiagnosticLog('bird', 'a')).rejects.toMatchObject({ status: 404 } satisfies Partial<ApiRequestError>);
        const controller = new AbortController();
        controller.abort();
        await expect(fetchCaptureDiagnosticLog('bird', 'a', controller.signal)).rejects.toThrow();
    });
});
