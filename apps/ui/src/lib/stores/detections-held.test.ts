import type { Detection } from '../api';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { toLocalYMD } from '../utils/date-only';

const fetchEvents = vi.fn();
const fetchEventsCount = vi.fn();

vi.mock('../api', () => ({ fetchEvents, fetchEventsCount }));

beforeEach(() => vi.resetAllMocks());

const finch = {
    frigate_event: 'finch-1',
    display_name: 'Purple Finch',
    score: 0.94,
    detection_time: `${toLocalYMD()}T09:00:00`,
    camera_name: 'feeder',
    manual_tagged: false,
    is_hidden: false
} as Detection;
const waiting = { ...finch, held_for_review: true };

async function openStore() {
    const { DetectionsStore } = await import('./detections.svelte');
    return new DetectionsStore();
}

describe('a capture held for review and the open recent history (#1389)', () => {
    it('never lists or counts a new capture that waits for the owner, but says something changed', async () => {
        const store = await openStore();
        const before = store.mutationVersion;
        store.addDetection(waiting);
        expect(store.detections).toEqual([]);
        expect(store.totalToday).toBe(0);
        expect(store.mutationVersion).toBeGreaterThan(before);
    });

    it('takes a listed capture away when the clip check turns it into a held species', async () => {
        const store = await openStore();
        store.addDetection({ ...finch, display_name: 'House Finch' });
        expect(store.totalToday).toBe(1);
        store.updateDetection(waiting, { fromSse: true });
        expect(store.detections).toEqual([]);
        expect(store.totalToday).toBe(0);
    });

    it('does not lower the count again for a waiting capture that was never listed', async () => {
        const store = await openStore();
        store.addDetection({ ...finch, frigate_event: 'robin-1', display_name: 'Robin' });
        store.addDetection(waiting);
        store.updateDetection({ ...waiting, video_classification_status: 'completed' }, { fromSse: true });
        expect(store.detections.map((item) => item.frigate_event)).toEqual(['robin-1']);
        expect(store.totalToday).toBe(1);
    });

    it('lists and counts the capture once it is released, by the clip check or by the owner', async () => {
        const store = await openStore();
        store.addDetection(waiting);
        store.updateDetection({ ...finch, display_name: 'House Finch', held_for_review: false }, { fromSse: true });
        expect(store.detections.map((item) => item.display_name)).toEqual(['House Finch']);
        expect(store.totalToday).toBe(1);

        const other = await openStore();
        other.addDetection(waiting);
        // An owner's decision ends the wait even where the row it was made on still says otherwise.
        other.updateDetection({ ...waiting, manual_tagged: true });
        expect(other.detections).toHaveLength(1);
        expect(other.totalToday).toBe(1);
    });

    it('tells a list on screen that the capture left when it starts to wait, and once only', async () => {
        const store = await openStore();
        const heard: { kind: string; hidden: boolean }[] = [];
        store.onRecordChange(({ kind, hidden }) => heard.push({ kind, hidden }));
        store.addDetection({ ...finch, display_name: 'House Finch' });
        store.updateDetection(waiting, { fromSse: true });
        store.updateDetection({ ...waiting, video_classification_status: 'completed' }, { fromSse: true });
        store.updateDetection({ ...finch, held_for_review: false }, { fromSse: true });
        // A better frame can name it a held species too, for a list whose row this store does not hold.
        store.addDetection(waiting);
        expect(heard).toEqual(['arrived', 'left', 'updated', 'updated', 'left'].map((kind) => ({ kind, hidden: false })));
    });

    it('keeps the waiting state for an open record, and forgets a hidden one', async () => {
        const store = await openStore();
        store.addDetection(waiting);
        expect(store.getDetectionPatch('finch-1')).toMatchObject({ held_for_review: true });
        store.updateDetection({ ...waiting, is_hidden: true }, { fromSse: true });
        expect(store.detections).toEqual([]);
        expect(store.totalToday).toBe(0);
    });
});
