import { addMessages, init } from 'svelte-i18n';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AnalyzeUnknownsResult } from '../api/maintenance';
import en from '../i18n/locales/en';
import { toastStore } from './toast.svelte';
import { UnknownAnalysisStore } from './unknown_analysis.svelte';

const queued: AnalyzeUnknownsResult = { status: 'queued', count: 2, accepted: 2, message: 'Queued 2 unknown detections (batch limit 50, ...)' };

describe('UnknownAnalysisStore', () => {
    beforeEach(() => {
        addMessages('en', en);
        void init({ fallbackLocale: 'en', initialLocale: 'en' });
        toastStore.toasts = [];
    });

    it('sends one request however often it is pressed, then reads the queue again', async () => {
        let answer: (result: AnalyzeUnknownsResult) => void = () => {};
        const request = vi.fn(() => new Promise<AnalyzeUnknownsResult>((resolve) => (answer = resolve)));
        const refreshQueue = vi.fn(async () => {});
        const store = new UnknownAnalysisStore({ request, refreshQueue });

        const first = store.start();
        await store.start();
        expect(store.starting).toBe(true);
        expect(request).toHaveBeenCalledOnce();

        answer(queued);
        await first;
        expect(store.starting).toBe(false);
        expect(refreshQueue).toHaveBeenCalledOnce();
    });

    it("answers in the reader's words, not the server's diagnostic line", async () => {
        // Another count than above: the toast store drops an identical message shown moments ago.
        const three = { ...queued, count: 3, accepted: 3 };
        await new UnknownAnalysisStore({ request: async () => three, refreshQueue: async () => {} }).start();
        expect(toastStore.toasts.map((toast) => [toast.type, toast.message])).toEqual([['success', '3 Unknown bird visits queued for video analysis.']]);
    });

    it('can be started again after a failure', async () => {
        const request = vi.fn(async (): Promise<AnalyzeUnknownsResult> => { throw new Error('The server is starting.'); });
        const store = new UnknownAnalysisStore({ request, refreshQueue: async () => {} });
        await store.start();
        expect(toastStore.toasts.map((toast) => toast.type)).toEqual(['error']);
        expect(store.starting).toBe(false);
        await store.start();
        expect(request).toHaveBeenCalledTimes(2);
    });
});
