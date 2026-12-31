import type { Detection } from '../api';

/**
 * Whether a capture waits in Needs your call and is part of no history, count or list yet (#1389).
 * An owner's decision ends the wait, also on a row that was read before it.
 */
export function waitsForOwner(detection: Pick<Detection, 'held_for_review' | 'manual_tagged' | 'is_hidden'>): boolean {
    return detection.held_for_review === true && detection.manual_tagged !== true && detection.is_hidden !== true;
}
