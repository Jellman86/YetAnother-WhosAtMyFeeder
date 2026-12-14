import { afterEach, describe, expect, it, vi } from 'vitest';

import { randomUuid } from './uuid';

const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

describe('the client-side attempt id', () => {
    afterEach(() => vi.unstubAllGlobals());

    it('uses crypto.randomUUID where the browser offers it', () => {
        vi.stubGlobal('crypto', { randomUUID: () => '11111111-2222-4333-8444-555555555555' });
        expect(randomUuid()).toBe('11111111-2222-4333-8444-555555555555');
    });

    it('assembles a version 4 UUID from getRandomValues on an insecure origin', () => {
        vi.stubGlobal('crypto', {
            getRandomValues: (bytes: Uint8Array) => {
                bytes.fill(0x11);
                return bytes;
            }
        });
        expect(randomUuid()).toMatch(UUID_V4);
        expect(randomUuid()).toBe('11111111-1111-4111-9111-111111111111');
    });

    it('keeps the version 4 shape with no Web Crypto at all', () => {
        vi.stubGlobal('crypto', undefined);
        expect(randomUuid()).toMatch(UUID_V4);
    });

    it('does not repeat itself', () => {
        vi.stubGlobal('crypto', undefined);
        expect(randomUuid()).not.toBe(randomUuid());
    });
});
