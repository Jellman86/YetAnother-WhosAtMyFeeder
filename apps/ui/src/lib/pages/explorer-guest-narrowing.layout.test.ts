import { describe, expect, it } from 'vitest';
import eventsSource from './Events.svelte?raw';
import searchSource from '../components/ExplorerSearch.svelte?raw';

function blockAfter(source: string, marker: string, end = '\n    });\n'): string {
    const start = source.indexOf(marker);
    expect(start, marker).toBeGreaterThan(-1);
    const stop = source.indexOf(end, start);
    expect(stop).toBeGreaterThan(start);
    return source.slice(start, stop);
}

// The browser spec explorer-guest-narrowing.spec.ts proves the behaviour; these pin the budget and the split.
describe('the Explorer after records leave a visitor history', () => {
    it('only discards on a narrowing; the version effect, after the scheduled refresh, reads again', () => {
        const narrowing = blockAfter(eventsSource, 'let handledNarrowingEpoch = detectionsStore.publicNarrowingEpoch;');
        expect(narrowing).toContain('if (authStore.isGuest) untrack(discardGuestNarrowedAnswers);');
        expect(narrowing).not.toContain('refreshCurrentEventsPage');
        expect(narrowing).not.toContain('loadEvents');
        const refreshed = blockAfter(eventsSource, 'let handledPublicHistoryVersion = detectionsStore.publicHistoryVersion;');
        expect(refreshed).toContain('discardGuestRows();');
        expect(refreshed).toContain('void refreshCurrentEventsPage(version);');
    });

    it('cancels a record being opened and withdraws Garden captures on a narrowing only, not at an ordinary refresh', () => {
        const narrowed = blockAfter(eventsSource, 'function discardGuestNarrowedAnswers(): void {', '\n    }\n');
        expect(narrowed).toContain('cancelSearchedRecordRead();');
        expect(narrowed).toContain('dropPendingLinks();');
        expect(narrowed).toContain('gardenLoadGeneration += 1;');
        expect(narrowed).toContain('gardenItems = null;');
        const rows = blockAfter(eventsSource, 'function discardGuestRows(): void {', '\n    }\n');
        expect(rows).not.toContain('cancelSearchedRecordRead');
        expect(rows).not.toContain('gardenItems');
        const refreshed = blockAfter(eventsSource, 'let handledPublicHistoryVersion = detectionsStore.publicHistoryVersion;');
        expect(refreshed).not.toContain('discardGuestNarrowedAnswers');
        expect(refreshed).not.toContain('Link');
    });

    it('reads the narrowing count untracked where a link read starts, so a narrowing never starts a read', () => {
        expect(eventsSource).toContain('const narrowing = untrack(() => detectionsStore.publicNarrowingEpoch);');
        const gardenLink = blockAfter(eventsSource, '// Reading the linked record is I/O; it waits until Garden is known to be readable here.');
        expect(gardenLink).not.toContain('publicNarrowingEpoch');
    });

    it('gives the record search the narrowing count for a visitor only', () => {
        expect(eventsSource).toContain('historyNarrowings={authStore.isGuest ? detectionsStore.publicNarrowingEpoch : 0}');
    });

    it('drops the search answer on a narrowing and never asks by itself', () => {
        const narrowing = blockAfter(searchSource, 'let handledNarrowings = untrack(() => historyNarrowings);');
        expect(narrowing).toContain('cancelPending();');
        expect(narrowing).toContain('response = null;');
        expect(narrowing).toContain('cleared = true;');
        expect(narrowing).not.toContain('ask(');
        expect(narrowing).not.toContain('setTimeout');
        expect(narrowing).not.toContain('text =');
    });
});
