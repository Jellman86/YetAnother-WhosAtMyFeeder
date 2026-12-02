import type { Detection } from '../api';

/**
 * Working through the review queue one detection at a time. Immutable: each step
 * returns a new session, so the modal can render from a single piece of state.
 *
 * Skip for now sends a capture to the end of the walkthrough the first time (#1183), so it comes
 * round again after the others. Skipped a second time, it is left for the next session, so the
 * walkthrough always ends.
 */
export interface ReviewSession {
    /** The captures in the order they come up; those before `index` have been handled. */
    readonly items: readonly Detection[];
    readonly index: number;
    readonly resolved: number;
    /** Captures skipped in this session and not decided since. */
    readonly skipped: number;
    /** Every capture already sent to the end once in this session. */
    readonly sentToEnd: ReadonlySet<string>;
    readonly current: Detection | null;
    /** Steps already taken through the walkthrough. */
    readonly handled: number;
    /** One-based step through the walkthrough, for "3 of 7". */
    readonly position: number;
    /** Steps in the walkthrough: one per capture, and one more for each capture sent to the end. */
    readonly total: number;
    readonly done: boolean;
}

export type ReviewOutcome = 'resolved' | 'skipped';

function build(
    items: readonly Detection[],
    index: number,
    resolved: number,
    skipped: number,
    sentToEnd: ReadonlySet<string>
): ReviewSession {
    const total = items.length + sentToEnd.size;
    const handled = Math.min(index + sentToEnd.size, total);
    return {
        items,
        index,
        resolved,
        skipped,
        sentToEnd,
        current: items[index] ?? null,
        handled,
        position: Math.min(handled + 1, total),
        total,
        done: index >= items.length
    };
}

export function createReviewSession(items: readonly Detection[]): ReviewSession {
    return build([...items], 0, 0, 0, new Set());
}

export function advance(session: ReviewSession, outcome: ReviewOutcome): ReviewSession {
    const { items, index, resolved, skipped, sentToEnd, current } = session;
    if (!current) return session;
    const seenBefore = sentToEnd.has(current.frigate_event);
    if (outcome === 'resolved') {
        return build(items, index + 1, resolved + 1, seenBefore ? skipped - 1 : skipped, sentToEnd);
    }
    if (seenBefore) return build(items, index + 1, resolved, skipped, sentToEnd);
    const reordered = [...items.slice(0, index), ...items.slice(index + 1), current];
    return build(reordered, index, resolved, skipped + 1, new Set([...sentToEnd, current.frigate_event]));
}

/**
 * The visit in hand as it reads now, when it was changed elsewhere while this session held an
 * older copy. The session stays on it, so the owner sees the change before moving on.
 */
export function refreshCurrent(session: ReviewSession, changes: Partial<Detection>): ReviewSession {
    if (!session.current) return session;
    const items = session.items.map((item, index) => (index === session.index ? { ...item, ...changes } : item));
    return build(items, session.index, session.resolved, session.skipped, session.sentToEnd);
}

/**
 * Back on a capture whose decision was undone (#1179), as it reads now, from the session as it
 * stood just before that decision. Every step taken since was a skip (any other decision replaces
 * the one that can be undone), and those captures come round again, so they no longer count as
 * skipped either.
 */
export function returnTo(before: ReviewSession, eventId: string, restored: Detection): ReviewSession {
    const index = before.items.findIndex((item) => item.frigate_event === eventId);
    if (index === -1) return before;
    const items = before.items.map((item, at) => (at === index ? restored : item));
    return build(items, index, before.resolved, before.skipped, before.sentToEnd);
}

export function remaining(session: ReviewSession): number {
    return Math.max(session.items.length - session.index, 0);
}
