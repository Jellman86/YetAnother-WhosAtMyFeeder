import { describe, expect, it } from 'vitest';
import type { Detection } from '../api';
import { advance, advancePast, createReviewSession, refreshCurrent, remaining, retire, returnTo, stillSkipped } from './review-session';

function detection(id: string): Detection {
    return {
        frigate_event: id,
        display_name: 'Unknown Bird',
        score: 0.51,
        detection_time: '2026-08-11T05:19:00Z',
        camera_name: 'birdcam'
    } as Detection;
}

const queue = [detection('a'), detection('b'), detection('c')];

describe('review session', () => {
    it('starts on the longest-waiting item with nothing yet resolved', () => {
        const session = createReviewSession(queue);

        expect(session.current?.frigate_event).toBe('a');
        expect(session.position).toBe(1);
        expect(session.total).toBe(3);
        expect(session.resolved).toBe(0);
    });

    it('moves to the next item and counts the one just handled', () => {
        const session = advance(createReviewSession(queue), 'resolved');

        expect(session.current?.frigate_event).toBe('b');
        expect(session.position).toBe(2);
        expect(session.resolved).toBe(1);
    });

    it('counts a skip as progress through the queue but not as work done', () => {
        const session = advance(createReviewSession(queue), 'skipped');

        expect(session.current?.frigate_event).toBe('b');
        expect(session.position).toBe(2);
        expect(session.total).toBe(3);
        expect(session.resolved).toBe(0);
        expect(session.skipped).toBe(1);
    });

    it('keeps the total fixed and advances past a skipped capture without duplicating it (#1234)', () => {
        let session = createReviewSession([detection('a'), detection('b')]);
        expect(session.position).toBe(1);
        expect(session.total).toBe(2);

        session = advance(session, 'skipped');
        expect(session.current?.frigate_event).toBe('b');
        expect(session.position).toBe(2);
        expect(session.total).toBe(2);
        expect(session.handled).toBe(1);
        expect(session.skipped).toBe(1);
        expect(session.done).toBe(false);

        session = advance(session, 'skipped');
        expect(session.current).toBeNull();
        expect(session.position).toBe(2);
        expect(session.total).toBe(2);
        expect(session.handled).toBe(2);
        expect(session.skipped).toBe(2);
        expect(session.done).toBe(true);
    });

    it('ends after every capture is skipped once (#1234)', () => {
        let session = createReviewSession(queue);
        const seen: string[] = [];
        while (!session.done) {
            seen.push(session.current?.frigate_event ?? '');
            session = advance(session, 'skipped');
        }

        expect(seen).toEqual(['a', 'b', 'c']);
        expect(session.done).toBe(true);
        expect(session.skipped).toBe(3);
        expect(session.position).toBe(3);
        expect(session.total).toBe(3);
    });

    it('does not re-show a skipped capture after resolving the remaining captures (#1234)', () => {
        let session = advance(createReviewSession(queue), 'skipped');
        session = advance(advance(session, 'resolved'), 'resolved');

        expect(session.done).toBe(true);
        expect(session.current).toBeNull();
        expect(session.resolved).toBe(2);
        expect(session.skipped).toBe(1);
        expect(session.total).toBe(3);
    });

    it('finishes after the last item rather than wrapping around', () => {
        let session = createReviewSession(queue);
        session = advance(session, 'resolved');
        session = advance(session, 'resolved');
        session = advance(session, 'resolved');

        expect(session.current).toBeNull();
        expect(session.done).toBe(true);
        expect(session.resolved).toBe(3);
        expect(remaining(session)).toBe(0);
    });

    it('reports an empty queue as already done', () => {
        const session = createReviewSession([]);

        expect(session.done).toBe(true);
        expect(session.current).toBeNull();
        expect(session.total).toBe(0);
    });

    it('leaves the source queue untouched', () => {
        const session = createReviewSession(queue);
        advance(session, 'resolved');

        expect(queue.map((item) => item.frigate_event)).toEqual(['a', 'b', 'c']);
        expect(session.index).toBe(0);
    });

    it('knows how many are still ahead', () => {
        expect(remaining(createReviewSession(queue))).toBe(3);
        expect(remaining(advance(createReviewSession(queue), 'resolved'))).toBe(2);
        expect(remaining(advance(createReviewSession(queue), 'skipped'))).toBe(2);
    });
});

describe('refreshCurrent', () => {
    it('shows what a visit says now, in place, without moving the session on', () => {
        const items = [
            { frigate_event: 'a', display_name: 'Eurasian Bullfinch', category_name: 'Pyrrhula pyrrhula' },
            { frigate_event: 'b', display_name: 'Dunnock', category_name: 'Prunella modularis' }
        ] as Detection[];
        const session = createReviewSession(items);
        const refreshed = refreshCurrent(session, { display_name: 'Common Chaffinch', category_name: 'Fringilla coelebs', manual_tagged: true });
        expect(refreshed.current).toMatchObject({ frigate_event: 'a', display_name: 'Common Chaffinch', category_name: 'Fringilla coelebs', manual_tagged: true });
        expect(refreshed.position).toBe(1);
        expect(refreshed.resolved).toBe(0);
        expect(refreshed.items[1]).toBe(items[1]);
    });

    it('leaves a finished session alone', () => {
        const done = advance(createReviewSession([{ frigate_event: 'a' } as Detection]), 'resolved');
        expect(refreshCurrent(done, { display_name: 'Robin' })).toBe(done);
    });
});

describe('returnTo', () => {
    it('goes back to an undone pick and no longer counts it as decided (#1179)', () => {
        const before = createReviewSession(queue);
        const decided = advance(before, 'resolved');
        const restored = { ...queue[0], display_name: 'Tree Sparrow' } as Detection;

        const back = returnTo(before, 'a', restored);

        expect(decided.resolved).toBe(1);
        expect(back.current).toEqual(restored);
        expect(back.position).toBe(1);
        expect(back.resolved).toBe(0);
        expect(back.skipped).toBe(0);
        expect(back.items[1]).toBe(queue[1]);
    });

    it('takes back the skips made after the undone decision, since those captures come round again', () => {
        const before = createReviewSession(queue);
        const skippedSince = advance(advance(before, 'resolved'), 'skipped');
        expect(skippedSince.current?.frigate_event).toBe('c');
        expect(skippedSince.position).toBe(3);
        expect(skippedSince.total).toBe(3);

        const back = returnTo(before, 'a', queue[0]);

        expect(back.items.map((item) => item.frigate_event)).toEqual(['a', 'b', 'c']);
        expect(back.current?.frigate_event).toBe('a');
        expect(back.resolved).toBe(0);
        expect(back.skipped).toBe(0);
        expect(back.total).toBe(3);
    });

    it('keeps the skips made before the undone decision', () => {
        const before = advance(createReviewSession(queue), 'skipped');

        const back = returnTo(before, 'b', queue[1]);

        expect(back.current?.frigate_event).toBe('b');
        expect(back.skipped).toBe(1);
        expect(stillSkipped(back)).toEqual(['a']);
        expect(back.position).toBe(2);
        expect(back.total).toBe(3);
    });

    it('reopens a finished queue when its last decision is undone', () => {
        let session = createReviewSession(queue);
        session = advance(advance(session, 'resolved'), 'resolved');
        const before = session;
        session = advance(session, 'resolved');
        expect(session.done).toBe(true);

        const back = returnTo(before, 'c', queue[2]);

        expect(back.done).toBe(false);
        expect(back.position).toBe(3);
        expect(back.resolved).toBe(2);
    });

    it('stays on a blocked capture, which never moved the session on', () => {
        const before = createReviewSession(queue);
        const restored = { ...queue[0], display_name: "Tristram's Starling" } as Detection;

        const back = returnTo(before, 'a', restored);

        expect(back.current).toEqual(restored);
        expect(back.index).toBe(0);
        expect(back.resolved).toBe(0);
    });

    it('leaves the session alone for a capture it does not hold', () => {
        const before = createReviewSession(queue);
        expect(returnTo(before, 'elsewhere', queue[0])).toBe(before);
    });
});

describe('retire (#1183)', () => {
    it('drops a skipped capture the server says was already decided and clears it from stillSkipped', () => {
        let session = advance(createReviewSession(queue), 'skipped');
        expect(session.current?.frigate_event).toBe('b');

        session = retire(session, new Set(['a']));

        expect(session.items.map((item) => item.frigate_event)).toEqual(['b', 'c']);
        expect(session.current?.frigate_event).toBe('b');
        expect(session.position).toBe(1);
        expect(session.total).toBe(2);
        expect(session.skipped).toBe(0);
        expect(stillSkipped(session)).toEqual([]);
        session = advance(advance(session, 'skipped'), 'skipped');
        expect(session.done).toBe(true);
        expect(session.skipped).toBe(2);
        expect(stillSkipped(session)).toEqual(['b', 'c']);
    });

    it('moves on from the capture in hand when it is the one retired, so no decision is offered on it', () => {
        const session = retire(createReviewSession([detection('a'), detection('b')]), new Set(['a']));

        expect(session.current?.frigate_event).toBe('b');
        expect(session.position).toBe(1);
        expect(session.total).toBe(1);
        expect(session.leftElsewhere).toBe(1);
    });

    it('leaves alone a capture decided in this walkthrough', () => {
        let session = createReviewSession(queue);
        session = advance(advance(advance(session, 'resolved'), 'resolved'), 'resolved');
        expect(session.done).toBe(true);

        expect(retire(session, new Set(['a']))).toBe(session);
    });

    it('clears the skipped count when a skipped capture leaves after the walkthrough finishes', () => {
        let session = advance(createReviewSession(queue), 'skipped');
        session = advance(advance(session, 'resolved'), 'resolved');
        expect(session.done).toBe(true);

        session = retire(session, new Set(['a']));

        expect(session.done).toBe(true);
        expect(session.resolved).toBe(2);
        expect(session.skipped).toBe(0);
        expect(session.leftElsewhere).toBe(1);
        expect(stillSkipped(session)).toEqual([]);
    });

    it('is the same session when nothing it holds was retired', () => {
        const session = createReviewSession(queue);
        expect(retire(session, new Set(['elsewhere']))).toBe(session);
        expect(retire(session, new Set())).toBe(session);
    });
});

describe('advancePast', () => {
    it('moves on from the capture just decided', () => {
        const session = advancePast(createReviewSession(queue), 'a', 'resolved');
        expect(session.current?.frigate_event).toBe('b');
        expect(session.resolved).toBe(1);
    });

    it('stays put when that capture already left while the decision was saving', () => {
        const session = retire(createReviewSession(queue), new Set(['a']));
        expect(advancePast(session, 'a', 'resolved')).toBe(session);
    });
});

describe('stillSkipped', () => {
    it('lists the captures skipped and not retired, in the order they were skipped', () => {
        let session = advance(createReviewSession(queue), 'skipped');
        session = advance(session, 'skipped');
        session = advance(session, 'resolved');

        expect(stillSkipped(session)).toEqual(['a', 'b']);
        expect(session.skipped).toBe(2);
    });
});

describe('leftElsewhere', () => {
    it('counts the captures that left because they no longer wait, through every later step', () => {
        let session = advance(createReviewSession(queue), 'skipped');
        session = retire(session, new Set(['a']));
        expect(session.leftElsewhere).toBe(1);

        session = advance(advance(session, 'resolved'), 'skipped');

        expect(session.done).toBe(true);
        expect(session.resolved).toBe(1);
        expect(session.skipped).toBe(1);
        expect(session.leftElsewhere).toBe(1);
        expect(retire(session, new Set(['a']))).toBe(session);
    });
});
