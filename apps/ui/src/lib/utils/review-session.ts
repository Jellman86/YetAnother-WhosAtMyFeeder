import type { Detection } from '../api';

/**
 * Working through the review queue one detection at a time. Immutable: each step
 * returns a new session, so the modal can render from a single piece of state.
 */
export interface ReviewSession {
    readonly items: readonly Detection[];
    readonly index: number;
    readonly resolved: number;
    readonly skipped: number;
    readonly current: Detection | null;
    /** One-based, for "3 of 7". */
    readonly position: number;
    readonly total: number;
    readonly done: boolean;
}

export type ReviewOutcome = 'resolved' | 'skipped';

function build(
    items: readonly Detection[],
    index: number,
    resolved: number,
    skipped: number
): ReviewSession {
    return {
        items,
        index,
        resolved,
        skipped,
        current: items[index] ?? null,
        position: Math.min(index + 1, items.length),
        total: items.length,
        done: index >= items.length
    };
}

export function createReviewSession(items: readonly Detection[]): ReviewSession {
    return build([...items], 0, 0, 0);
}

export function advance(session: ReviewSession, outcome: ReviewOutcome): ReviewSession {
    return build(
        session.items,
        session.index + 1,
        session.resolved + (outcome === 'resolved' ? 1 : 0),
        session.skipped + (outcome === 'skipped' ? 1 : 0)
    );
}

/**
 * The visit in hand as it reads now, when it was changed elsewhere while this session held an
 * older copy. The session stays on it, so the owner sees the change before moving on.
 */
export function refreshCurrent(session: ReviewSession, changes: Partial<Detection>): ReviewSession {
    if (!session.current) return session;
    const items = session.items.map((item, index) => (index === session.index ? { ...item, ...changes } : item));
    return build(items, session.index, session.resolved, session.skipped);
}

/** How an undone decision had left the session: moved on to the next capture, or still on it (a block). */
export type DecidedStep = 'resolved' | 'stayed';

/**
 * Back on a capture whose decision was undone (#1179), as it reads now. Every step taken since
 * that decision was a skip (any other decision replaces the one that can be undone), and those
 * captures come round again, so they no longer count as skipped either.
 */
export function returnTo(session: ReviewSession, eventId: string, restored: Detection, step: DecidedStep): ReviewSession {
    const index = session.items.findIndex((item) => item.frigate_event === eventId);
    if (index === -1) return session;
    const resolved = step === 'resolved' ? 1 : 0;
    const skippedSince = Math.max(session.index - index - resolved, 0);
    const items = session.items.map((item, at) => (at === index ? restored : item));
    return build(items, index, Math.max(session.resolved - resolved, 0), Math.max(session.skipped - skippedSince, 0));
}

export function remaining(session: ReviewSession): number {
    return Math.max(session.total - session.index, 0);
}
