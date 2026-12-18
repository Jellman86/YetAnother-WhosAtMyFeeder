import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { openingAudioWindow, saveAudioWindow } from './audio-history-preference';

function memoryStorage(): Pick<Storage, 'getItem' | 'setItem'> {
    const held = new Map<string, string>();
    return { getItem: (key) => held.get(key) ?? null, setItem: (key, value) => { held.set(key, value); } };
}

const DEFAULTS = { window: '30d', customRange: null, customDatesRemembered: false };
const RANGE = { start: '2026-10-01', end: '2026-10-12' };

describe('the window Audio history opens with', () => {
    beforeEach(() => vi.stubGlobal('localStorage', memoryStorage()));
    afterEach(() => vi.unstubAllGlobals());

    it('is the last 30 days on a first visit', () => {
        expect(openingAudioWindow('')).toEqual(DEFAULTS);
    });

    it('is the last one chosen', () => {
        saveAudioWindow('90d');
        expect(openingAudioWindow('')).toEqual({ window: '90d', customRange: null, customDatesRemembered: false });
    });

    it('keeps the exact days of a custom range', () => {
        saveAudioWindow('custom', RANGE);
        expect(openingAudioWindow('')).toEqual({ window: 'custom', customRange: RANGE, customDatesRemembered: true });
    });

    it('offers the last custom days again after a named window was chosen', () => {
        saveAudioWindow('custom', RANGE);
        saveAudioWindow('7d');
        expect(openingAudioWindow('')).toEqual({ window: '7d', customRange: RANGE, customDatesRemembered: false });
    });

    it('is the link\'s own window, and leaves the saved one alone', () => {
        saveAudioWindow('90d');
        expect(openingAudioWindow('?window=7d')).toEqual({ window: '7d', customRange: null, customDatesRemembered: false });
        expect(openingAudioWindow('?start=2026-10-01&end=2026-10-12')).toEqual({ window: 'custom', customRange: RANGE, customDatesRemembered: false });
        expect(openingAudioWindow('').window).toBe('90d');
    });

    it.each(['?window=fortnight', '?window=custom', '?start=2026-10-01'])('opens a link it cannot read, %s, on the default as before', (search) => {
        saveAudioWindow('90d');
        expect(openingAudioWindow(search)).toEqual(DEFAULTS);
    });

    it('is the default for a saved window that is out of date, or when the browser blocks storage', () => {
        localStorage.setItem('yawamf.audio_history.window', 'fortnight');
        expect(openingAudioWindow('')).toEqual(DEFAULTS);
        const blocked = (): never => { throw new Error('SecurityError'); };
        vi.stubGlobal('localStorage', { getItem: blocked, setItem: blocked });
        expect(() => saveAudioWindow('custom', RANGE)).not.toThrow();
        expect(openingAudioWindow('')).toEqual(DEFAULTS);
    });
});
