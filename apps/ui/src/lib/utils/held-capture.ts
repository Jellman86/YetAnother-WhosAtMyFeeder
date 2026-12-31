import type { Detection } from '../api';

/**
 * Whether a capture waits in Needs your call and is part of no history, count or list yet (#1389).
 * An owner's decision ends the wait, also on a row that was read before it.
 */
export function waitsForOwner(detection: Partial<Pick<Detection, 'held_for_review' | 'manual_tagged' | 'is_hidden'>>): boolean {
    return detection.held_for_review === true && detection.manual_tagged !== true && detection.is_hidden !== true;
}

/** Whether a change made a capture wait, so that it leaves the lists that may have shown it. */
export function startsWaiting(previous: Partial<Detection> | null, now: Partial<Detection>): boolean {
    return waitsForOwner(now) && !(previous && waitsForOwner(previous));
}
