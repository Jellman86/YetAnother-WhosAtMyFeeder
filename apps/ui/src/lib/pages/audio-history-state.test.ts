import { describe, expect, it } from 'vitest';
import { audioReading, withoutCalls } from './audio-history-state';
import type { AudioHistoryResponse } from '../api';

describe('audioReading', () => {
    it('is loading until an answer arrives, so nothing shows a zero that was not measured', () => {
        expect(audioReading({ loading: true, error: null, stale: false, total: null })).toBe('loading');
        expect(audioReading({ loading: false, error: null, stale: false, total: null })).toBe('loading');
    });

    it('is failed when the read failed and nothing from it is on screen', () => {
        expect(audioReading({ loading: false, error: 'boom', stale: false, total: null })).toBe('failed');
    });

    it('is stale when a refresh failed but the earlier reading for the same request is kept', () => {
        expect(audioReading({ loading: false, error: 'boom', stale: true, total: 12 })).toBe('stale');
    });

    it('is empty only when the window was measured and held nothing', () => {
        expect(audioReading({ loading: false, error: null, stale: false, total: 0 })).toBe('empty');
        expect(audioReading({ loading: false, error: null, stale: false, total: 3 })).toBe('ready');
    });
});

describe('withoutCalls', () => {
    const page = {
        items: [{ id: 1, species: 'Robin' }, { id: 2, species: 'Wren' }, { id: 3, species: 'Dunnock' }],
        total: 40,
        limit: 25,
        offset: 0
    } as unknown as AudioHistoryResponse;

    it('takes the calls just hidden or restored off the page at once and keeps the rest in order', () => {
        expect(withoutCalls(page, [2])?.items.map((item) => item.id)).toEqual([1, 3]);
        expect(withoutCalls(page, [1, 3])?.items.map((item) => item.id)).toEqual([2]);
    });

    it('leaves the counted total to the next reading, which measures it', () => {
        expect(withoutCalls(page, [2])?.total).toBe(40);
    });

    it('returns the same page when none of the calls is on it, and nothing when nothing was read', () => {
        expect(withoutCalls(page, [99])).toBe(page);
        expect(withoutCalls(null, [1])).toBeNull();
    });
});
