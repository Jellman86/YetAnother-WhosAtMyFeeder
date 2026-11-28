/**
 * When the Explorer's record search may ask the server again after records left a visitor's
 * history. The answers it held are dropped at the narrowing itself; asking again waits for the
 * scheduled history refresh, so a narrowing spends no more of the visitor's request budget than
 * the refresh already does. If the box is closed when the refresh comes, the next opening asks.
 * Text typed after the narrowing asks as usual: that question is newer than the narrowing.
 */
export interface SearchAfterNarrowing {
    /** Whether the search is waiting for the history refresh before it may ask again. */
    readonly waitingForRefresh: boolean;
    narrowed(): void;
    /** The history was read again; returns whether to ask now. */
    historyRefreshed(open: boolean): boolean;
    /** The box was opened; returns whether to ask now. */
    reopened(): boolean;
    typed(): void;
}

type Stage = 'answered' | 'waiting' | 'cleared';

export function createSearchAfterNarrowing(): SearchAfterNarrowing {
    let stage: Stage = 'answered';
    return {
        get waitingForRefresh(): boolean {
            return stage === 'waiting';
        },
        narrowed(): void {
            stage = 'waiting';
        },
        historyRefreshed(open: boolean): boolean {
            if (stage !== 'waiting') return false;
            stage = open ? 'answered' : 'cleared';
            return open;
        },
        reopened(): boolean {
            if (stage !== 'cleared') return false;
            stage = 'answered';
            return true;
        },
        typed(): void {
            stage = 'answered';
        }
    };
}
