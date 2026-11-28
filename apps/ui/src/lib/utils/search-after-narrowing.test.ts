import { describe, expect, it } from 'vitest';
import { createSearchAfterNarrowing } from './search-after-narrowing';

describe('the record search after records left a visitor history', () => {
    it('asks nothing until the scheduled history refresh, then asks once if the box is open', () => {
        const gate = createSearchAfterNarrowing();
        gate.narrowed();
        expect(gate.waitingForRefresh).toBe(true);
        expect(gate.reopened()).toBe(false);
        expect(gate.historyRefreshed(true)).toBe(true);
        expect(gate.waitingForRefresh).toBe(false);
        expect(gate.historyRefreshed(true)).toBe(false);
        expect(gate.reopened()).toBe(false);
    });

    it('waits for the next opening when the box was closed at the refresh, and asks exactly once then', () => {
        const gate = createSearchAfterNarrowing();
        gate.narrowed();
        expect(gate.historyRefreshed(false)).toBe(false);
        expect(gate.reopened()).toBe(true);
        expect(gate.reopened()).toBe(false);
        expect(gate.historyRefreshed(true)).toBe(false);
    });

    it('lets typed text ask straight away: that question is asked after the narrowing', () => {
        const gate = createSearchAfterNarrowing();
        gate.narrowed();
        gate.typed();
        expect(gate.waitingForRefresh).toBe(false);
        expect(gate.historyRefreshed(true)).toBe(false);
        expect(gate.reopened()).toBe(false);
    });

    it('never asks again for an ordinary refresh, such as one after a new capture', () => {
        const gate = createSearchAfterNarrowing();
        for (let i = 0; i < 10; i += 1) expect(gate.historyRefreshed(true)).toBe(false);
        expect(gate.reopened()).toBe(false);
    });

    it('asks once for several narrowings before one refresh', () => {
        const gate = createSearchAfterNarrowing();
        gate.narrowed();
        gate.narrowed();
        gate.narrowed();
        expect(gate.historyRefreshed(true)).toBe(true);
        expect(gate.historyRefreshed(true)).toBe(false);
    });

    it('waits again for a narrowing that arrives after the box was cleared but before it reopened', () => {
        const gate = createSearchAfterNarrowing();
        gate.narrowed();
        gate.historyRefreshed(false);
        gate.narrowed();
        expect(gate.reopened()).toBe(false);
        expect(gate.historyRefreshed(false)).toBe(false);
        expect(gate.reopened()).toBe(true);
    });
});
