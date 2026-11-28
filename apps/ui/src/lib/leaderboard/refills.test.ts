import { describe, expect, it } from 'vitest';

import {
    camerasToOffer,
    newerRefill,
    placeRefills,
    refillAge,
    refillsPerBucket,
    refillsShown,
    type RefillEdits
} from './refills';

const refill = (id: number, refilled_at: string, camera_name: string | null = null) => ({ id, refilled_at, camera_name, note: null });

describe('placeRefills', () => {
    const days = ['2026-11-25T00:00:00Z', '2026-11-26T00:00:00Z', '2026-11-27T00:00:00Z'];
    const start = '2026-11-25T00:00:00Z';
    const end = '2026-11-27T18:00:00Z';

    it('puts each refill on the bucket it falls in, at its place across that bucket', () => {
        const markers = placeRefills(days, start, end, [refill(1, '2026-11-25T06:00:00Z'), refill(2, '2026-11-26T18:00:00Z')]);
        expect(markers.map(({ index, fraction, refill: { id } }) => ({ id, index, fraction }))).toEqual([
            { id: 1, index: 0, fraction: 0.25 },
            { id: 2, index: 1, fraction: 0.75 }
        ]);
    });

    it('measures the last bucket by the one before it, not by where the window stops', () => {
        // The last day is still running at 18:00, but the bar it is drawn on is a whole day wide.
        const [marker] = placeRefills(days, start, end, [refill(3, '2026-11-27T12:00:00Z')]);
        expect(marker).toMatchObject({ index: 2, fraction: 0.5 });
    });

    it('drops a refill outside the window or with a time that cannot be read', () => {
        const markers = placeRefills(days, start, end, [
            refill(4, '2026-11-24T23:59:59Z'),
            refill(5, '2026-11-27T18:00:01Z'),
            refill(6, 'not a time')
        ]);
        expect(markers).toEqual([]);
    });

    it('places nothing on a chart with no buckets', () => {
        expect(placeRefills([], start, end, [refill(7, '2026-11-26T00:00:00Z')])).toEqual([]);
    });

    it('keeps a refill exactly on a bucket boundary in the bucket it opens', () => {
        const [marker] = placeRefills(days, start, end, [refill(8, '2026-11-26T00:00:00Z')]);
        expect(marker).toMatchObject({ index: 1, fraction: 0 });
    });

    it('keeps only the instants inside the window down to the stored microsecond', () => {
        expect(placeRefills(days, '2026-11-25T00:00:00.000002Z', '2026-11-27T18:00:00.000002Z', [
            refill(1, '2026-11-25T05:30:00.000001+05:30'),
            refill(2, '2026-11-25T05:30:00.000002+05:30'),
            refill(3, '2026-11-27T18:00:00.000002Z'),
            refill(4, '2026-11-27T18:00:00.000003Z')
        ]).map(({ refill }) => refill.id)).toEqual([2, 3]);
    });
});

describe('refillsPerBucket', () => {
    it('lists the refills of each bucket in time order and leaves the others empty', () => {
        const days = ['2026-11-25T00:00:00Z', '2026-11-26T00:00:00Z'];
        const markers = placeRefills(days, days[0], '2026-11-26T23:00:00Z', [
            refill(2, '2026-11-26T15:00:00Z'),
            refill(1, '2026-11-26T08:00:00Z')
        ]);
        expect(refillsPerBucket(markers, 2).map((bucket) => bucket.map(({ id }) => id))).toEqual([[], [1, 2]]);
    });
});

describe('refillsShown', () => {
    const start = '2026-11-20T00:00:00Z';
    const end = '2026-11-28T00:00:00Z';
    const none: RefillEdits<ReturnType<typeof refill>> = { added: [], removed: [] };

    it('is what the timeline carried when nothing was changed on the page', () => {
        const base = [refill(1, '2026-11-21T08:00:00Z'), refill(2, '2026-11-25T08:00:00Z')];
        expect(refillsShown(base, none, start, end)).toEqual(base);
    });

    it('sorts refills by their full timestamp before using id to break ties', () => {
        const base = [
            refill(1, '2026-11-25T08:00:00.000003Z'),
            refill(2, '2026-11-25T08:00:00.000002Z')
        ];
        expect(refillsShown(base, none, start, end).map(({ id }) => id)).toEqual([2, 1]);
    });

    it('shows no refills when the chart has no readable window', () => {
        expect(refillsShown([refill(1, '2026-11-25T08:00:00Z')], none, '', end)).toEqual([]);
    });

    it('adds a refill recorded here in time order, once, and only inside the window', () => {
        const base = [refill(1, '2026-11-21T08:00:00Z'), refill(2, '2026-11-25T08:00:00Z')];
        const edits = {
            added: [refill(3, '2026-11-23T08:00:00Z'), refill(2, '2026-11-25T08:00:00Z'), refill(4, '2026-11-29T08:00:00Z')],
            removed: []
        };
        expect(refillsShown(base, edits, start, end).map(({ id }) => id)).toEqual([1, 3, 2]);
    });

    it('takes away a refill deleted here', () => {
        const base = [refill(1, '2026-11-21T08:00:00Z'), refill(2, '2026-11-25T08:00:00Z')];
        expect(refillsShown(base, { added: [], removed: [1] }, start, end).map(({ id }) => id)).toEqual([2]);
    });

    it('shows nothing for a timeline that carried no refills, as a guest receives', () => {
        expect(refillsShown(null, none, start, end)).toEqual([]);
    });
});

describe('newerRefill', () => {
    it('keeps whichever refill was later, and either one when the other is missing', () => {
        const older = refill(1, '2026-11-21T08:00:00Z');
        const newer = refill(2, '2026-11-25T08:00:00Z');
        expect(newerRefill(older, newer)).toBe(newer);
        expect(newerRefill(newer, older)).toBe(newer);
        expect(newerRefill(null, older)).toBe(older);
        expect(newerRefill(older, null)).toBe(older);
        expect(newerRefill(null, null)).toBeNull();
    });

    it('agrees with latest on timestamps within one millisecond and uses the higher id on ties', () => {
        const older = refill(3, '2026-11-25T08:00:00.000001Z');
        const later = refill(1, '2026-11-25T08:00:00.000002Z');
        const tie = refill(2, '2026-11-25T13:30:00.000002+05:30');
        expect(newerRefill(older, later)).toBe(later);
        expect(newerRefill(later, tie)).toBe(tie);
        expect(newerRefill(tie, later)).toBe(tie);
    });
});

describe('refillAge', () => {
    const now = Date.parse('2026-11-28T12:00:00Z');

    it('says minutes within the hour, hours within the day and days after that', () => {
        expect(refillAge('2026-11-28T11:59:40Z', now)).toEqual({ unit: 'minutes', count: 0 });
        expect(refillAge('2026-11-28T11:15:00Z', now)).toEqual({ unit: 'minutes', count: 45 });
        expect(refillAge('2026-11-28T02:00:00Z', now)).toEqual({ unit: 'hours', count: 10 });
        expect(refillAge('2026-11-25T11:00:00Z', now)).toEqual({ unit: 'days', count: 3 });
    });

    it('reads a time a moment ahead of this clock as just now rather than in the future', () => {
        expect(refillAge('2026-11-28T12:00:30Z', now)).toEqual({ unit: 'minutes', count: 0 });
    });

    it('has no age for a time that cannot be read', () => {
        expect(refillAge('soon', now)).toBeNull();
    });
});

describe('camerasToOffer', () => {
    it('preselects the only camera when exactly one is configured', () => {
        expect(camerasToOffer(['birdcam'])).toEqual({ options: ['birdcam'], preselected: 'birdcam' });
    });

    it('preselects no camera when several or none are configured, and lists each name once', () => {
        expect(camerasToOffer(['birdcam', 'patiocam', 'birdcam', ' '])).toEqual({ options: ['birdcam', 'patiocam'], preselected: '' });
        expect(camerasToOffer(undefined)).toEqual({ options: [], preselected: '' });
    });
});
