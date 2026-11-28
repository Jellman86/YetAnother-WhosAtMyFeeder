import { describe, expect, it } from 'vitest';
import eventsSource from './Events.svelte?raw';
import searchSource from '../components/ExplorerSearch.svelte?raw';

function effectAfter(source: string, marker: string): string {
    const start = source.indexOf(marker);
    expect(start, marker).toBeGreaterThan(-1);
    const end = source.indexOf('\n    });\n', start);
    expect(end).toBeGreaterThan(start);
    return source.slice(start, end);
}

// The browser spec explorer-guest-narrowing.spec.ts proves the behaviour; these pin the budget.
describe('the Explorer after records leave a visitor history', () => {
    it('only discards on a narrowing; the version effect, after the scheduled refresh, reads again', () => {
        const narrowing = effectAfter(eventsSource, 'let handledNarrowingEpoch = detectionsStore.publicNarrowingEpoch;');
        expect(narrowing).toContain('if (authStore.isGuest) untrack(discardGuestAnswers);');
        expect(narrowing).not.toContain('refreshCurrentEventsPage');
        expect(narrowing).not.toContain('loadEvents');
        const refreshed = effectAfter(eventsSource, 'let handledPublicHistoryVersion = detectionsStore.publicHistoryVersion;');
        expect(refreshed).toContain('discardGuestAnswers();');
        expect(refreshed).toContain('void refreshCurrentEventsPage(version);');
    });

    it('gives the record search the counts for a visitor only', () => {
        expect(eventsSource).toContain('historyNarrowings={authStore.isGuest ? detectionsStore.publicNarrowingEpoch : 0}');
        expect(eventsSource).toContain('historyVersion={authStore.isGuest ? detectionsStore.publicHistoryVersion : 0}');
    });

    it('drops the search answers on a narrowing without asking, and asks only through the gate', () => {
        const narrowing = effectAfter(searchSource, 'let handledNarrowings = untrack(() => historyNarrowings);');
        expect(narrowing).toContain('cancelPending();');
        expect(narrowing).toContain('response = null;');
        expect(narrowing).not.toContain('scheduleAsk');
        expect(narrowing).not.toContain('text =');
        const refreshed = effectAfter(searchSource, 'let handledHistoryVersion = untrack(() => historyVersion);');
        expect(refreshed).toContain('if (afterNarrowing.historyRefreshed(open && text.trim() !== \'\')) scheduleAsk();');
    });
});
