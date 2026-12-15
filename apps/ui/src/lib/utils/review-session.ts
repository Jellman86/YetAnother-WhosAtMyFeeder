import type { Detection } from '../api';

/**
 * Working through the review queue one detection at a time. Immutable: each step
 * returns a new session, so the modal can render from a single piece of state.
 *
 * Skip for now advances past the capture and leaves it deferred on the server for
 * the next session (#1183, #1234), keeping the walkthrough total fixed at the unique
 * capture count.
 */
/** What a walkthrough holds; everything else in a session is read from it. */
interface Walk {
    /** The captures in the order they come up; those before `index` have been handled. */
    readonly items: readonly Detection[];
    readonly index: number;
    readonly resolved: number;
    /** Captures skipped in this session and still waiting. */
    readonly skipped: number;
    /** Every capture skipped in this session, in click order. */
    readonly skippedIds: ReadonlySet<string>;
    /** Every capture decided in this session. */
    readonly decided: ReadonlySet<string>;
    /** Captures that left because the server said they no longer wait (decided or hidden elsewhere). */
    readonly leftElsewhere: number;
}

export interface ReviewSession extends Walk {
    readonly current: Detection | null;
    /** Steps already taken through the walkthrough. */
    readonly handled: number;
    /** One-based step through the walkthrough, for "3 of 7". */
    readonly position: number;
    /** Captures in the walkthrough. */
    readonly total: number;
    readonly done: boolean;
}

export type ReviewOutcome = 'resolved' | 'skipped';

function build(walk: Walk): ReviewSession {
    const { items, index, resolved, skipped, skippedIds, decided, leftElsewhere } = walk;
    const total = items.length;
    const handled = Math.min(index, total);
    return {
        items,
        index,
        resolved,
        skipped,
        skippedIds,
        decided,
        leftElsewhere,
        current: items[index] ?? null,
        handled,
        position: Math.min(handled + 1, total),
        total,
        done: index >= items.length
    };
}

export function createReviewSession(items: readonly Detection[]): ReviewSession {
    return build({ items: [...items], index: 0, resolved: 0, skipped: 0, skippedIds: new Set(), decided: new Set(), leftElsewhere: 0 });
}

export function advance(session: ReviewSession, outcome: ReviewOutcome): ReviewSession {
    const { index, resolved, skipped, skippedIds, decided, current } = session;
    if (!current) return session;
    if (outcome === 'resolved') {
        return build({
            ...session,
            index: index + 1,
            resolved: resolved + 1,
            decided: new Set([...decided, current.frigate_event])
        });
    }
    return build({
        ...session,
        index: index + 1,
        skipped: skipped + 1,
        skippedIds: new Set([...skippedIds, current.frigate_event])
    });
}

/**
 * Moves on from a capture once its decision is saved, unless it already left the walkthrough
 * while the decision was on its way.
 */
export function advancePast(session: ReviewSession, eventId: string, outcome: ReviewOutcome): ReviewSession {
    return session.current?.frigate_event === eventId ? advance(session, outcome) : session;
}

/**
 * Without the captures the server said were already decided elsewhere (#1183).
 * They no longer wait, so they are dropped from the walkthrough and no decision is offered on them.
 * A capture decided in this walkthrough stays, so Undo can still go back to it.
 */
export function retire(session: ReviewSession, eventIds: ReadonlySet<string>): ReviewSession {
    const leaving = session.items.filter(
        (item) => eventIds.has(item.frigate_event) && !session.decided.has(item.frigate_event)
    );
    if (leaving.length === 0) return session;
    const gone = new Set(leaving.map((item) => item.frigate_event));
    const before = session.items.slice(0, session.index).filter((item) => gone.has(item.frigate_event)).length;
    const wereSkipped = leaving.filter((item) => session.skippedIds.has(item.frigate_event)).length;
    return build({
        ...session,
        items: session.items.filter((item) => !gone.has(item.frigate_event)),
        index: session.index - before,
        skipped: Math.max(session.skipped - wereSkipped, 0),
        skippedIds: new Set([...session.skippedIds].filter((eventId) => !gone.has(eventId))),
        leftElsewhere: session.leftElsewhere + leaving.length
    });
}

/** The captures skipped in this walkthrough that still wait, in the order they were skipped. */
export function stillSkipped(session: ReviewSession): string[] {
    const waiting = new Set(session.items.map((item) => item.frigate_event));
    return [...session.skippedIds].filter((eventId) => waiting.has(eventId) && !session.decided.has(eventId));
}

/**
 * The visit in hand as it reads now, when it was changed elsewhere while this session held an
 * older copy. The session stays on it, so the owner sees the change before moving on.
 */
export function refreshCurrent(session: ReviewSession, changes: Partial<Detection>): ReviewSession {
    if (!session.current) return session;
    const items = session.items.map((item, index) => (index === session.index ? { ...item, ...changes } : item));
    return build({ ...session, items });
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
    return build({ ...before, items, index });
}

export function remaining(session: ReviewSession): number {
    return Math.max(session.items.length - session.index, 0);
}
