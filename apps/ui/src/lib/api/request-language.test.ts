import { afterEach, expect, it, vi } from 'vitest';

import { activateApiLanguage, askInBeforeShowing, stopHolding } from '../i18n/api-language.svelte';
import { apiFetch, apiFetchJson, getHeaders, handleResponse, requestActivity, requestScope } from './core';
import { fetchSpeciesInfo } from './species';

afterEach(() => {
    stopHolding();
    vi.unstubAllGlobals();
});

it('asks the server in the language on screen, not the one stored', () => {
    vi.stubGlobal('localStorage', { getItem: () => 'de', setItem: () => undefined, removeItem: () => undefined });
    activateApiLanguage('ru');

    expect((getHeaders() as Record<string, string>)['Accept-Language']).toBe('ru');
});

it('keeps shared readings for each language apart', () => {
    activateApiLanguage('en');
    const english = requestScope();
    activateApiLanguage('ru');

    expect(requestScope()).not.toBe(english);
    expect(requestScope().endsWith('|ru')).toBe(true);
});

it('holds an answer asked in a language not yet on screen until that language is shown', async () => {
    activateApiLanguage('en');
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ common_name: 'Большая синица' }))));
    askInBeforeShowing('ru');

    let landed = false;
    const read = apiFetchJson<{ common_name: string }>('/api/species', { timeoutMs: 1000 }).then((answer) => {
        landed = true;
        return answer;
    });
    const sent = vi.mocked(fetch).mock.calls[0]?.[1]?.headers as Record<string, string>;
    expect(sent['Accept-Language']).toBe('ru');
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(landed).toBe(false);
    expect(requestActivity().onTheirWay).toBe(0);

    activateApiLanguage('ru');
    stopHolding();

    await expect(read).resolves.toEqual({ common_name: 'Большая синица' });
});

it('reads a held response while it waits, so its answer is ready the moment the language is shown', async () => {
    activateApiLanguage('en');
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ common_name: 'Большая синица' })));
    askInBeforeShowing('ru');

    const response = apiFetch('/api/leaderboard/species');
    await new Promise((resolve) => setTimeout(resolve, 20));
    activateApiLanguage('ru');
    stopHolding();

    const answer = await response;
    await expect(handleResponse(answer)).resolves.toEqual({ common_name: 'Большая синица' });
    expect(answer.bodyUsed).toBe(false);
});

it('passes a failed read on at once while a language is being shown', async () => {
    activateApiLanguage('en');
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"Unavailable"}', { status: 503 })));
    askInBeforeShowing('ru');

    await expect(apiFetchJson('/api/species', { timeoutMs: 1000 })).rejects.toThrow();
    stopHolding();
});

it('cancels a held answer whose read was cancelled while it waited for the language', async () => {
    activateApiLanguage('en');
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ common_name: 'Большая синица' })));
    askInBeforeShowing('ru');
    const cancel = new AbortController();

    const read = apiFetchJson('/api/species', { timeoutMs: 1000, signal: cancel.signal });
    await new Promise((resolve) => setTimeout(resolve, 20));
    cancel.abort();
    activateApiLanguage('ru');
    stopHolding();

    await expect(read).rejects.toMatchObject({ name: 'AbortError' });
});

it('sends every reference-picture lookup while the language waits, three at a time', async () => {
    activateApiLanguage('en');
    let onTheirWay = 0;
    let most = 0;
    vi.stubGlobal('fetch', vi.fn(async () => {
        onTheirWay += 1;
        most = Math.max(most, onTheirWay);
        await new Promise((resolve) => setTimeout(resolve, 5));
        onTheirWay -= 1;
        return Response.json({ title: 'Большая синица', thumbnail_url: '/picture.jpg' });
    }));
    askInBeforeShowing('ru');

    let landed = 0;
    const lookups = ['a', 'b', 'c', 'd', 'e'].map((name) => fetchSpeciesInfo(name).then((info) => {
        landed += 1;
        return info;
    }));
    await new Promise((resolve) => setTimeout(resolve, 60));
    // An answer held for its language keeps no slot, so the fourth and fifth do not wait for the words.
    expect(vi.mocked(fetch)).toHaveBeenCalledTimes(5);
    expect(most).toBe(3);
    expect(landed).toBe(0);

    activateApiLanguage('ru');
    stopHolding();
    await Promise.all(lookups);
    expect(landed).toBe(5);
});

it('cancels a reference-picture lookup cancelled while its answer waited for the language', async () => {
    activateApiLanguage('en');
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ title: 'Большая синица' })));
    askInBeforeShowing('ru');
    const cancel = new AbortController();

    const lookup = fetchSpeciesInfo('Great Tit', cancel.signal);
    await new Promise((resolve) => setTimeout(resolve, 20));
    cancel.abort();
    activateApiLanguage('ru');
    stopHolding();

    await expect(lookup).rejects.toMatchObject({ name: 'AbortError' });
});
