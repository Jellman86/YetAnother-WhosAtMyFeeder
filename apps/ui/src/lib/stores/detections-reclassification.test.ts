import { describe, expect, it, vi } from 'vitest';

vi.mock('../api', () => ({
    fetchEvents: vi.fn(),
    fetchEventsCount: vi.fn()
}));

const { DetectionsStore } = await import('./detections.svelte');

describe('DetectionsStore settled reclassifications', () => {
    it('versions a finished run once and ignores progress ticks and repeated completions', () => {
        const store = new DetectionsStore();
        store.startReclassification('A', 4, 'video');
        store.updateReclassificationProgress('A', 1, 4, 0.5, 'Robin');
        expect(store.settledMediaVersion('A')).toBe(0);

        store.completeReclassification('A', [], 'success');
        store.completeReclassification('A', [], 'success');

        expect(store.settledMediaVersion('A')).toBe(1);
        expect(store.settledMediaVersion('B')).toBe(0);
    });

    it('versions a run that finishes after its overlay was dismissed or never opened', () => {
        const store = new DetectionsStore();
        store.startReclassification('A', 4, 'video');
        store.dismissReclassification('A');

        store.completeReclassification('A', [], 'no_result');
        store.completeReclassification('Q', [], 'success');

        expect(store.settledMediaVersion('A')).toBe(1);
        expect(store.settledMediaVersion('Q')).toBe(2);
        expect(store.getReclassificationProgress('A')).toBeUndefined();
    });

    it('gives a new run after an earlier completed one a new version', () => {
        const store = new DetectionsStore();
        store.startReclassification('A', 4, 'video');
        store.completeReclassification('A', [], 'success');
        store.startReclassification('A', 4, 'video');
        store.completeReclassification('A', [], 'failed', 'video_timeout');

        expect(store.settledMediaVersion('A')).toBe(2);
    });

    it('settles and closes a hard failure, but not a dismissal by the owner', () => {
        const store = new DetectionsStore();
        store.startReclassification('A', 4, 'video');
        store.dismissReclassification('A');
        expect(store.settledMediaVersion('A')).toBe(0);

        store.startReclassification('A', 4, 'video');
        store.failReclassification('A');

        expect(store.settledMediaVersion('A')).toBe(1);
        expect(store.getReclassificationProgress('A')).toBeUndefined();
    });

    it('never reuses a version after an access change forgets which runs settled', () => {
        const store = new DetectionsStore();
        store.completeReclassification('A', [], 'success');
        const beforeReset = store.settledMediaVersion('A');

        store.resetForAccessChange();
        expect(store.settledMediaVersion('A')).toBe(0);

        store.completeReclassification('A', [], 'success');
        expect(store.settledMediaVersion('A')).toBeGreaterThan(beforeReset);
    });

    it('never reopens a completed overlay on a late progress frame', () => {
        const store = new DetectionsStore();
        store.startReclassification('A', 5, 'video');
        store.updateReclassificationProgress('A', 2, 5, 0.8, 'Great tit');
        store.completeReclassification('A', [{ label: 'Great tit', score: 0.91 }], 'success');

        store.updateReclassificationProgress('A', 3, 5, 0.7, 'Unknown');

        const progress = store.getReclassificationProgress('A');
        expect(progress?.status).toBe('completed');
        expect(progress?.currentFrame).toBe(2);
    });

    it('updates a frame slot when localized names arrive for the same frame', () => {
        const store = new DetectionsStore();
        const names = { label: 'Great tit', scientificName: 'Parus major', commonNames: { ru: 'Большая синица' } };
        store.startReclassification('A', 5, 'video');
        store.updateReclassificationProgress('A', 2, 5, 0.9, 'Great tit', 'thumb', 'Focal', '1 GB', null);
        store.updateReclassificationProgress('A', 2, 5, 0.9, 'Great tit', 'thumb', 'Focal', '1 GB', names);

        expect(store.getReclassificationProgress('A')?.frameResults[1]?.names).toEqual(names);
    });
});

describe('a record the server moved to Garden', () => {
    const record = { frigate_event: 'hen', display_name: 'Red Junglefowl', camera_name: 'run', detection_time: '2026-10-31T09:00:00Z', score: 0.99 };

    it('leaves the list and is remembered for a page that still shows it', () => {
        const store = new DetectionsStore();
        store.updateDetection({ ...record, is_hidden: false }, { fromSse: true });
        store.updateDetection({ ...record, is_hidden: true }, { fromSse: true, movedToGarden: true });
        expect(store.detections).toEqual([]);
        expect(store.movedToGarden).toMatchObject({ frigate_event: 'hen', is_hidden: true });
    });

    it('is forgotten once the record is shown again, and an ordinary hide is not a move', () => {
        const store = new DetectionsStore();
        store.updateDetection({ ...record, is_hidden: true }, { fromSse: true });
        expect(store.movedToGarden).toBeNull();
        store.updateDetection({ ...record, is_hidden: true }, { fromSse: true, movedToGarden: true });
        store.updateDetection({ ...record, is_hidden: false }, { fromSse: true });
        expect(store.movedToGarden).toBeNull();
    });
});
