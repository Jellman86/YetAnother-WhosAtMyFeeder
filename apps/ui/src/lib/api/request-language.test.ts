import { afterEach, expect, it, vi } from 'vitest';

import { activateApiLanguage } from '../i18n/api-language.svelte';
import { getHeaders, requestScope } from './core';

afterEach(() => vi.unstubAllGlobals());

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
