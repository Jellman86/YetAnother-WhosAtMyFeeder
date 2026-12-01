import { describe, expect, it } from 'vitest';

import { camerasToOffer, nextBucketStart, placeRefills, refillAge, refillsPerBucket } from './refills';

const refill = (id: number, refilled_at: string, camera_name: string | null = null) => ({ id, refilled_at, camera_name, note: null });

describe('placeRefills', () => {
    const days = ['2026-11-25T00:00:00Z', '2026-11-26T00:00:00Z', '2026-11-27T00:00:00Z'];
    const start = '2026-11-25T00:00:00Z';
    const end = '2026-11-27T18:00:00Z';
    const lastEnd = '2026-11-28T00:00:00Z';

    it('puts each refill on the bucket it falls in, at its place across that bucket', () => {
        const markers = placeRefills(days, start, end, lastEnd, [refill(1, '2026-11-25T06:00:00Z'), refill(2, '2026-11-26T18:00:00Z')]);
        expect(markers.map(({ index, fraction, refill: { id } }) => ({ id, index, fraction }))).toEqual([
            { id: 1, index: 0, fraction: 0.25 },
            { id: 2, index: 1, fraction: 0.75 }
        ]);
    });

    it('measures the last bucket to its own end, not to where the window stops', () => {
        // The last day is still running at 18:00, but the bar it is drawn on is a whole day wide.
        const [marker] = placeRefills(days, start, end, lastEnd, [refill(3, '2026-11-27T12:00:00Z')]);
        expect(marker).toMatchObject({ index: 2, fraction: 0.5 });
    });

    it('places a refill in a lone hour that is still running by the whole hour', () => {
        // At 00:20 the only bucket is the hour from midnight; a 00:10 refill is a sixth of the way across.
        const [marker] = placeRefills(['2026-11-28T00:00:00Z'], '2026-11-28T00:00:00Z', '2026-11-28T00:20:00Z', '2026-11-28T01:00:00Z', [
            refill(9, '2026-11-28T00:10:00Z')
        ]);
        expect(marker.index).toBe(0);
        expect(marker.fraction).toBeCloseTo(1 / 6, 6);
    });

    it('places a refill on a short last day by that day\'s own 23 hours', () => {
        // London springs forward on 29 March 2026: that day runs from 00:00Z to 23:00Z.
        const [marker] = placeRefills(['2026-03-28T00:00:00Z', '2026-03-29T00:00:00Z'], '2026-03-28T00:00:00Z', '2026-03-29T20:00:00Z', '2026-03-29T23:00:00Z', [
            refill(10, '2026-03-29T11:30:00Z')
        ]);
        expect(marker).toMatchObject({ index: 1, fraction: 0.5 });
    });

    it('drops a refill outside the window or with a time that cannot be read', () => {
        const markers = placeRefills(days, start, end, lastEnd, [
            refill(4, '2026-11-24T23:59:59Z'),
            refill(5, '2026-11-27T18:00:01Z'),
            refill(6, 'not a time')
        ]);
        expect(markers).toEqual([]);
    });

    it('places nothing on a chart with no buckets', () => {
        expect(placeRefills([], start, end, lastEnd, [refill(7, '2026-11-26T00:00:00Z')])).toEqual([]);
    });

    it('keeps a refill exactly on a bucket boundary in the bucket it opens', () => {
        const [marker] = placeRefills(days, start, end, lastEnd, [refill(8, '2026-11-26T00:00:00Z')]);
        expect(marker).toMatchObject({ index: 1, fraction: 0 });
    });

    it('keeps only the instants inside the window down to the stored microsecond', () => {
        expect(placeRefills(days, '2026-11-25T00:00:00.000002Z', '2026-11-27T18:00:00.000002Z', lastEnd, [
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
        const markers = placeRefills(days, days[0], '2026-11-26T23:00:00Z', '2026-11-27T00:00:00Z', [
            refill(2, '2026-11-26T15:00:00Z'),
            refill(1, '2026-11-26T08:00:00Z')
        ]);
        expect(refillsPerBucket(markers, 2).map((bucket) => bucket.map(({ id }) => id))).toEqual([[], [1, 2]]);
    });
});

describe('nextBucketStart', () => {
    it('ends an hour an hour later', () => {
        expect(nextBucketStart('2026-11-28T00:00:00Z', 'hour', 'Europe/London')).toBe(Date.parse('2026-11-28T01:00:00Z'));
    });

    it('ends a day at the next local midnight, 23 or 25 hours on when the clocks change', () => {
        expect(nextBucketStart('2026-03-29T00:00:00Z', 'day', 'Europe/London')).toBe(Date.parse('2026-03-29T23:00:00Z'));
        expect(nextBucketStart('2026-10-24T23:00:00Z', 'day', 'Europe/London')).toBe(Date.parse('2026-10-26T00:00:00Z'));
        expect(nextBucketStart('2026-11-27T15:00:00Z', 'day', 'Asia/Tokyo')).toBe(Date.parse('2026-11-28T15:00:00Z'));
    });

    it('agrees with the timeline on both sides of a skipped local midnight', () => {
        // Havana jumps from 23:59 directly to 01:00 at 05:00 UTC.
        expect(nextBucketStart('2026-03-07T05:00:00Z', 'day', 'America/Havana')).toBe(Date.parse('2026-03-08T05:00:00Z'));
        expect(nextBucketStart('2026-03-08T05:00:00Z', 'day', 'America/Havana')).toBe(Date.parse('2026-03-09T04:00:00Z'));
    });

    it('ends a day at the first occurrence of an overlapping midnight', () => {
        expect(nextBucketStart('2026-10-31T04:00:00Z', 'day', 'America/Havana')).toBe(Date.parse('2026-11-01T04:00:00Z'));
    });

    it('ends a month at the start of the next one, however long it is', () => {
        expect(nextBucketStart('2026-02-01T00:00:00Z', 'month', 'Europe/London')).toBe(Date.parse('2026-03-01T00:00:00Z'));
        expect(nextBucketStart('2026-01-01T00:00:00Z', 'month', 'Europe/London')).toBe(Date.parse('2026-02-01T00:00:00Z'));
        expect(nextBucketStart('2026-03-01T00:00:00Z', 'month', 'Europe/London')).toBe(Date.parse('2026-03-31T23:00:00Z'));
    });

    it('ends half a day twelve local hours later', () => {
        expect(nextBucketStart('2026-11-28T00:00:00Z', 'halfday', 'Europe/London')).toBe(Date.parse('2026-11-28T12:00:00Z'));
    });

    it('has no end for a start that cannot be read', () => {
        expect(nextBucketStart('soon', 'day', 'Europe/London')).toBeNull();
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
    const read = (cameras: string[], source: 'chosen' | 'frigate' | 'frigate_unreadable' = 'chosen') => ({ state: 'read' as const, list: { cameras, source } });

    it('preselects the only camera when exactly one can be named', () => {
        expect(camerasToOffer(read(['birdcam']))).toEqual({ options: ['birdcam'], preselected: 'birdcam', unavailable: null });
    });

    it('preselects no camera when several can be named, and lists each name once', () => {
        expect(camerasToOffer(read(['birdcam', 'patiocam', 'birdcam', ' ']))).toEqual({ options: ['birdcam', 'patiocam'], preselected: '', unavailable: null });
    });

    it('offers Frigate\'s cameras when every Frigate camera is watched, as in #1174', () => {
        expect(camerasToOffer(read(['birdcam'], 'frigate'))).toEqual({ options: ['birdcam'], preselected: 'birdcam', unavailable: null });
    });

    it('says why only No camera can be chosen', () => {
        expect(camerasToOffer({ state: 'reading' }).unavailable).toBe('reading');
        expect(camerasToOffer({ state: 'failed' }).unavailable).toBe('failed');
        expect(camerasToOffer(read([], 'frigate_unreadable')).unavailable).toBe('frigate_unreadable');
        expect(camerasToOffer(read([], 'frigate')).unavailable).toBe('no_cameras');
        for (const state of [{ state: 'reading' as const }, { state: 'failed' as const }, read([], 'frigate_unreadable'), read([], 'frigate')]) {
            expect(camerasToOffer(state)).toMatchObject({ options: [], preselected: '' });
        }
    });
});
