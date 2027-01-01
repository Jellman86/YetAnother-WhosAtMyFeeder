import type { Detection } from '../api';
import { buildReviewQueue } from '../utils/review-queue';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const fetchEvents = vi.fn();
const fetchEventsCount = vi.fn();

vi.mock('../api', () => ({
    fetchEvents,
    fetchEventsCount
}));

beforeEach(() => vi.resetAllMocks());

it('keeps an accepted species choice while an older list waits for its count', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    const before = { frigate_event: 'older-choice', manual_tagged: false, display_name: 'Dunnock', classification_input: { source: 'full_frame', is_cropped: false } };
    const after = { ...before, manual_tagged: true, classification_input: { source: 'owner_species_choice' } };
    let releaseCount: (value: { count: number }) => void = () => undefined;
    fetchEvents.mockResolvedValueOnce([before]).mockResolvedValueOnce([after]);
    fetchEventsCount.mockImplementationOnce(() => new Promise(resolve => { releaseCount = resolve; })).mockResolvedValueOnce({ count: 1 });
    store.historyStatus = 'ready';
    store.detections = [before as never];
    const olderRead = store.loadInitial();
    await Promise.resolve();
    store.recordOwnerSpeciesChoice(after as never);
    releaseCount({ count: 1 });
    await olderRead;
    expect(store.detections[0].manual_tagged).toBe(true);
    await vi.waitFor(() => expect(fetchEvents).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(store.isLoading).toBe(false));
    expect(store.detections[0].manual_tagged).toBe(true);
});

it('retains accepted owner evidence when fresh recent history omits that visit', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    fetchEvents.mockResolvedValue([]);
    fetchEventsCount.mockResolvedValue({ count: 0 });
    store.recordOwnerSpeciesChoice({ frigate_event: 'outside-recent-page', manual_tagged: true, classification_input: { source: 'owner_species_choice' } } as never);
    await vi.waitFor(() => expect(fetchEvents).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(store.isLoading).toBe(false));
    expect(store.detections).toEqual([]);
    expect(store.getDetectionPatch('outside-recent-page')).toMatchObject({ manual_tagged: true, classification_input: { source: 'owner_species_choice' } });
});

it('allows a later authoritative reanalysis to reopen a saved choice even after it leaves the page', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    const chosen = { frigate_event: 'reopened', manual_tagged: true, classification_input: { source: 'owner_species_choice' } };
    const reanalysed = { ...chosen, manual_tagged: false, classification_input: { source: 'full_frame', is_cropped: false } };
    fetchEvents.mockResolvedValueOnce([chosen]).mockResolvedValueOnce([reanalysed]).mockResolvedValueOnce([]);
    fetchEventsCount.mockResolvedValue({ count: 1 });
    store.recordOwnerSpeciesChoice(chosen as never);
    await vi.waitFor(() => expect(fetchEvents).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(store.isLoading).toBe(false));
    const waiting = { entries: [{ detection: reanalysed as never, reason: 'new_species' as const, sightings: 1 }], total: 1 };
    const queue = () => buildReviewQueue(waiting, { reviewThreshold: 0.6, knownDetections: store.detections, localChoices: store.patchMap });
    expect(queue().total).toBe(0);
    await store.loadInitial();
    expect(queue().total).toBe(1);
    await store.loadInitial();
    expect(queue().total).toBe(1);
});

it('keeps a successfully saved species choice when its follow-up history request fails', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    store.historyStatus = 'ready';
    store.detections = [{ frigate_event: 'saved', manual_tagged: false } as never];
    fetchEvents.mockRejectedValue(new Error('503'));
    fetchEventsCount.mockResolvedValue({ count: 1 });
    store.recordOwnerSpeciesChoice({ frigate_event: 'saved', manual_tagged: true, classification_input: { source: 'owner_species_choice' } } as never);
    await vi.waitFor(() => expect(fetchEvents).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(store.isLoading).toBe(false));
    expect(store.historyStatus).toBe('ready');
    expect(store.detections[0].manual_tagged).toBe(true);
});

it('keeps detail-only comparisons out of shared list patches when a record is edited', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    const row = { frigate_event: 'edited-record', display_name: 'Dunnock' } as Detection;
    const reading = { label: 'Prunella modularis', scientific_name: 'Prunella modularis', common_name: 'Dunnock', score: 0.9 };
    store.detections = [row];
    store.updateDetection({
        ...row,
        is_favorite: true,
        reading_agreement: 'disagree',
        snapshot_reading: reading,
        video_reading: { ...reading, label: 'Erithacus rubecula' }
    });

    const updated = store.detections[0];
    const patch = store.getDetectionPatch(row.frigate_event);
    expect(updated.is_favorite).toBe(true);
    expect(patch?.is_favorite).toBe(true);
    for (const field of ['reading_agreement', 'snapshot_reading', 'video_reading']) {
        expect(updated).not.toHaveProperty(field);
        expect(patch).not.toHaveProperty(field);
    }
});

describe('DetectionsStore loading', () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    it('shares one initial load across concurrent application consumers', async () => {
        fetchEvents.mockResolvedValue([]);
        fetchEventsCount.mockResolvedValue({ count: 0 });
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();

        await Promise.all([store.loadInitial(), store.loadInitial(), store.loadInitial()]);

        expect(fetchEvents).toHaveBeenCalledTimes(1);
        expect(fetchEventsCount).toHaveBeenCalledTimes(1);
    });

    it('says the history is unknown until it has been read, and keeps it known after a later failure', async () => {
        fetchEvents.mockResolvedValueOnce([]).mockRejectedValueOnce(new Error('offline'));
        fetchEventsCount.mockResolvedValue({ count: 0 });
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        expect(store.historyStatus).toBe('pending');
        await store.loadInitial();
        expect(store.historyStatus).toBe('ready');
        await store.loadInitial();
        expect(store.historyStatus).toBe('ready');
        store.resetForAccessChange();
        expect(store.historyStatus).toBe('pending');
    });

    it('treats the first read as loaded history, not as an edit pages must reload after', async () => {
        const row = { frigate_event: 'first', display_name: 'Dunnock' };
        fetchEvents.mockResolvedValue([row]);
        fetchEventsCount.mockResolvedValue({ count: 1 });
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        store.resetForAccessChange();
        await store.loadInitial();
        expect(store.historyStatus).toBe('ready');
        expect(store.detections).toEqual([row]);
        expect(store.mutationVersion).toBe(0);
    });

    it('counts a later read as a change only when it brings different history', async () => {
        const row = { frigate_event: 'first', display_name: 'Dunnock' };
        fetchEvents.mockResolvedValueOnce([row]).mockResolvedValueOnce([row]).mockResolvedValueOnce([row, { frigate_event: 'second' }]);
        fetchEventsCount.mockResolvedValue({ count: 1 });
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        await store.loadInitial();
        await store.loadInitial();
        expect(store.mutationVersion).toBe(0);
        await store.loadInitial();
        expect(store.mutationVersion).toBe(1);
    });

    it('leaves the first read of an access to the app instead of starting a second one when asked to refresh', async () => {
        fetchEvents.mockResolvedValue([]);
        fetchEventsCount.mockResolvedValue({ count: 0 });
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        await store.refreshIfStale();
        expect(fetchEvents).not.toHaveBeenCalled();
        await store.loadInitial();
        await store.refreshIfStale();
        expect(fetchEvents).toHaveBeenCalledTimes(1);
    });

    it('reports a first read that failed rather than an empty history', async () => {
        fetchEvents.mockRejectedValueOnce(new Error('offline'));
        fetchEventsCount.mockResolvedValue({ count: 0 });
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        await store.loadInitial();
        expect(store.historyStatus).toBe('failed');
    });

    it('refetches after an older in-flight response when guest history is invalidated', async () => {
        let release: (value: []) => void = () => undefined;
        fetchEvents.mockImplementationOnce(() => new Promise<[]>((resolve) => { release = resolve; }))
            .mockResolvedValueOnce([]);
        fetchEventsCount.mockResolvedValue({ count: 0 });
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        // The Dashboard is open, so the list is shown and must be read again.
        const stopFollowing = store.follow();
        const initial = store.loadInitial();
        const refresh = store.refreshPublicHistory();
        release([]);
        await Promise.all([initial, refresh]);
        expect(fetchEvents).toHaveBeenCalledTimes(2);
        expect(fetchEventsCount).toHaveBeenCalledTimes(2);
        expect(store.publicHistoryVersion).toBe(1);
        stopFollowing();
    });
});

it('withdraws invalidated public rows when list/count refresh fails and signals consumers', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    store.follow();
    store.addDetection({ frigate_event: 'now-private', detection_time: new Date().toISOString(), camera_name: 'Owner camera' } as never);
    fetchEvents.mockRejectedValueOnce(new Error('503'));
    fetchEventsCount.mockResolvedValueOnce({ count: 1 });
    await expect(store.refreshPublicHistory()).rejects.toThrow();
    expect(store.detections).toEqual([]);
    expect(store.totalToday).toBe(0);
    expect(store.patchMap.size).toBe(0);
    expect(store.publicHistoryVersion).toBe(1);
});

it('clears owner patches and rejects an old owner response after an access change', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    store.addDetection({ frigate_event: 'owner-event', camera_name: 'Private camera', detection_time: new Date().toISOString() } as never);
    store.progressMap.set('owner-event', {} as never);
    let releaseOwner: (value: unknown[]) => void = () => undefined;
    fetchEvents.mockImplementationOnce(() => new Promise((resolve) => { releaseOwner = resolve; }))
        .mockResolvedValueOnce([{ frigate_event: 'public-event', camera_name: 'Hidden' }]);
    fetchEventsCount.mockResolvedValue({ count: 1 });
    const oldLoad = store.loadInitial();
    store.resetForAccessChange();
    expect(store.detections).toEqual([]);
    expect(store.patchMap.size).toBe(0);
    expect(store.progressMap.size).toBe(0);
    const guestLoad = store.loadInitial();
    await guestLoad;
    releaseOwner([{ frigate_event: 'owner-event', camera_name: 'Private camera' }]);
    await oldLoad;
    expect(store.detections.map((item) => item.frigate_event)).toEqual(['public-event']);
    expect(store.isLoading).toBe(false);
});


it('does not release a pending guest request when a superseded owner request finishes', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    let releaseOwner: (value: unknown[]) => void = () => undefined;
    let releaseGuest: (value: unknown[]) => void = () => undefined;
    fetchEvents.mockImplementationOnce(() => new Promise((resolve) => { releaseOwner = resolve; }))
        .mockImplementationOnce(() => new Promise((resolve) => { releaseGuest = resolve; }));
    fetchEventsCount.mockResolvedValue({ count: 1 });
    const oldLoad = store.loadInitial();
    const oldInvalidation = store.refreshPublicHistory();
    store.resetForAccessChange();
    const guestLoad = store.loadInitial();
    releaseOwner([{ frigate_event: 'owner-event', camera_name: 'Private camera' }]);
    await Promise.all([oldLoad, oldInvalidation]);
    expect(store.isLoading).toBe(true);
    expect(store.detections).toEqual([]);
    const joiningGuest = store.loadInitial();
    expect(fetchEvents).toHaveBeenCalledTimes(2);
    releaseGuest([{ frigate_event: 'guest-event', camera_name: 'Hidden' }]);
    await Promise.all([guestLoad, joiningGuest]);
    expect(store.detections.map((item) => item.frigate_event)).toEqual(['guest-event']);
    expect(store.publicHistoryVersion).toBe(0);
});

it('withdraws invalidated rows even if only the count request fails', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    store.follow();
    store.addDetection({ frigate_event: 'now-private', detection_time: new Date().toISOString() } as never);
    fetchEvents.mockResolvedValue([]);
    fetchEventsCount.mockRejectedValueOnce(new Error('503'));
    await expect(store.refreshPublicHistory()).rejects.toThrow();
    expect(store.detections).toEqual([]);
    expect(store.totalToday).toBe(0);
});

it('reads no history for a visitor whose page does not show it, and withdraws anything held', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    fetchEvents.mockClear();
    fetchEventsCount.mockClear();
    store.addDetection({ frigate_event: 'now-private', detection_time: new Date().toISOString() } as never);
    await store.refreshPublicHistory();
    expect(fetchEvents).not.toHaveBeenCalled();
    expect(fetchEventsCount).not.toHaveBeenCalled();
    expect(store.detections).toEqual([]);
    expect(store.publicHistoryVersion).toBe(1);
});

it('reads the history for a live announcement even when no page shows it', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    fetchEvents.mockClear();
    fetchEvents.mockResolvedValue([]);
    fetchEventsCount.mockResolvedValue({ count: 0 });
    await store.refreshPublicHistory({ includeList: true });
    expect(fetchEvents).toHaveBeenCalledTimes(1);
});

it('reads once for the view that shows it, and again only when stale', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    fetchEvents.mockClear();
    fetchEvents.mockResolvedValue([]);
    fetchEventsCount.mockResolvedValue({ count: 0 });
    const release = store.follow();
    await vi.waitFor(() => expect(store.historyStatus).toBe('ready'));
    store.follow()();
    await Promise.resolve();
    expect(fetchEvents).toHaveBeenCalledTimes(1);
    release();
});

/** History read by a view that has since closed, and now older than its 30 s freshness. */
async function staleHistoryNobodyShows() {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    fetchEvents.mockResolvedValue([]);
    fetchEventsCount.mockResolvedValue({ count: 0 });
    vi.useFakeTimers();
    const release = store.follow();
    await vi.waitFor(() => expect(store.historyStatus).toBe('ready'));
    release();
    vi.advanceTimersByTime(31_000);
    fetchEvents.mockClear();
    return store;
}

describe('recent history is read only while a view shows it', () => {
    afterEach(() => vi.useRealTimers());

    it('the refresh sweep reads nothing once the Dashboard has closed', async () => {
        const store = await staleHistoryNobodyShows();
        await store.refreshIfStale();
        expect(fetchEvents).not.toHaveBeenCalled();
    });

    it("a visitor's history change reads nothing once the Dashboard has closed", async () => {
        const store = await staleHistoryNobodyShows();
        await store.refreshPublicHistory();
        expect(fetchEvents).not.toHaveBeenCalled();
        expect(store.detections).toEqual([]);
    });

    it('opening the Dashboard again reads the history again', async () => {
        const store = await staleHistoryNobodyShows();
        await store.refreshPublicHistory();
        const release = store.follow();
        await vi.waitFor(() => expect(fetchEvents).toHaveBeenCalledTimes(1));
        release();
    });

    it('a live announcement still reads the list with no view open', async () => {
        const store = await staleHistoryNobodyShows();
        await store.refreshPublicHistory({ includeList: true });
        expect(fetchEvents).toHaveBeenCalledTimes(1);
    });

    it('counts each view: the sweep keeps reading while any one is still open', async () => {
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        fetchEvents.mockResolvedValue([]);
        fetchEventsCount.mockResolvedValue({ count: 0 });
        vi.useFakeTimers();
        const first = store.follow();
        const second = store.follow();
        await vi.waitFor(() => expect(store.historyStatus).toBe('ready'));
        first();
        first();
        vi.advanceTimersByTime(31_000);
        fetchEvents.mockClear();
        await store.refreshIfStale();
        expect(fetchEvents).toHaveBeenCalledTimes(1);
        second();
    });
});

it('does not replay an owner summary read before a bird edit, and coalesces the follow-up load', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    let releaseOld: (value: unknown[]) => void = () => undefined;
    const before = { frigate_event: 'flock', bird_summary: { counted: 2, unknown: 0, excluded: 0, species: [], hint_only: false } };
    const after = { frigate_event: 'flock', bird_summary: { counted: 1, unknown: 0, excluded: 1, species: [], hint_only: false } };
    fetchEvents.mockImplementationOnce(() => new Promise((resolve) => { releaseOld = resolve; }))
        .mockResolvedValueOnce([after]);
    fetchEventsCount.mockResolvedValue({ count: 1 });

    const oldLoad = store.loadInitial();
    const refreshes = [store.refreshAfterOwnerEdit(), store.refreshAfterOwnerEdit(), store.refreshAfterOwnerEdit()];
    releaseOld([before]);
    await oldLoad;
    expect(store.detections).toEqual([]);
    await Promise.all(refreshes);

    expect(fetchEvents).toHaveBeenCalledTimes(2);
    expect(store.detections).toEqual([after]);
});

it('drops a queued owner refresh when access changes before it starts', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    let releaseOld: (value: unknown[]) => void = () => undefined;
    fetchEvents.mockImplementationOnce(() => new Promise((resolve) => { releaseOld = resolve; }));
    fetchEventsCount.mockResolvedValue({ count: 0 });

    const oldLoad = store.loadInitial();
    const refresh = store.refreshAfterOwnerEdit();
    store.resetForAccessChange();
    releaseOld([{ frigate_event: 'owner-event', bird_summary: { counted: 3 } }]);
    await Promise.all([oldLoad, refresh]);

    expect(fetchEvents).toHaveBeenCalledTimes(1);
    expect(store.detections).toEqual([]);
});

it('keeps authoritative bird summaries out of unrelated detection patches', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    const summary = { counted: 2, unknown: 1, excluded: 0, species: [], hint_only: false };
    fetchEvents.mockResolvedValue([{ frigate_event: 'flock', bird_summary: summary }]);
    fetchEventsCount.mockResolvedValue({ count: 1 });
    await store.loadInitial();

    // A manual parent tag can copy an older full Detection. A stats/SSE projection
    // can instead carry null because that endpoint does not read bird evidence.
    store.updateDetection({ frigate_event: 'flock', display_name: 'Blue Jay', bird_summary: { ...summary, counted: 99 } } as never);
    store.updateDetection({ frigate_event: 'flock', score: 0.8, bird_summary: null } as never);

    expect(store.detections[0].bird_summary).toEqual(summary);
    expect(store.getDetectionPatch('flock')).not.toHaveProperty('bird_summary');
    expect(store.getDetectionPatch('flock')).toMatchObject({ display_name: 'Blue Jay', score: 0.8 });
});

describe('a visitor history change queued behind a read', () => {
    it('reads nothing more when the Dashboard closes while it waits', async () => {
        let release: (value: []) => void = () => undefined;
        fetchEvents.mockImplementationOnce(() => new Promise<[]>((resolve) => { release = resolve; })).mockResolvedValue([]);
        fetchEventsCount.mockResolvedValue({ count: 0 });
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        const stopFollowing = store.follow();
        const refresh = store.refreshPublicHistory();
        stopFollowing();
        release([]);
        await refresh;
        expect(fetchEvents).toHaveBeenCalledTimes(1);
        expect(store.detections).toEqual([]);
        expect(store.historyStatus).toBe('pending');
        expect(store.publicHistoryVersion).toBe(1);
    });

    it('still reads for a live announcement when the Dashboard closes while it waits', async () => {
        let release: (value: []) => void = () => undefined;
        fetchEvents.mockImplementationOnce(() => new Promise<[]>((resolve) => { release = resolve; })).mockResolvedValue([]);
        fetchEventsCount.mockResolvedValue({ count: 0 });
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        const stopFollowing = store.follow();
        const refresh = store.refreshPublicHistory({ includeList: true });
        stopFollowing();
        release([]);
        await refresh;
        expect(fetchEvents).toHaveBeenCalledTimes(2);
    });
});

it('counts one correction as one change when both the patch and the list row move', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    store.historyStatus = 'ready';
    store.detections = [{ frigate_event: 'edited', display_name: 'Dunnock', detection_time: '2026-12-31T12:00:00' } as never];
    const before = store.mutationVersion;

    store.updateDetection({ frigate_event: 'edited', display_name: 'Robin', detection_time: '2026-12-31T12:00:00' } as never);

    expect(store.mutationVersion).toBe(before + 1);
});

it('marks a mutation when a removed event was outside the recent history buffer', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    store.detections = [{ frigate_event: 'newest-1', detection_time: new Date().toISOString() } as never];
    const before = store.mutationVersion;

    store.removeDetection('older-outside-page');

    expect(store.mutationVersion).toBe(before + 1);
    expect(store.detections.map((item) => item.frigate_event)).toEqual(['newest-1']);
});

describe('a narrowing of what a visitor may see', () => {
    it('advances the narrowing count at once, while an older read is still in flight', async () => {
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        let releaseList: (value: unknown[]) => void = () => undefined;
        fetchEvents.mockImplementationOnce(() => new Promise(resolve => { releaseList = resolve; }));
        fetchEventsCount.mockResolvedValue({ count: 0 });
        const olderRead = store.loadInitial();
        const before = store.publicNarrowingEpoch;
        store.markPublicHistoryNarrowed();
        expect(store.publicNarrowingEpoch).toBe(before + 1);
        expect(store.publicHistoryVersion).toBe(0);
        releaseList([]);
        await olderRead;
        expect(store.publicNarrowingEpoch).toBe(before + 1);
    });

    it('is not advanced by an ordinary history refresh, so new captures discard nothing', async () => {
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        fetchEvents.mockResolvedValue([]);
        fetchEventsCount.mockResolvedValue({ count: 0 });
        await store.loadInitial();
        for (let i = 0; i < 3; i += 1) await store.refreshPublicHistory({ includeList: true });
        expect(store.publicNarrowingEpoch).toBe(0);
        expect(store.publicHistoryVersion).toBe(3);
    });

    it('is assumed at the first refresh after the live stream dropped, which may have missed one (#1390)', async () => {
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        fetchEvents.mockResolvedValue([]);
        fetchEventsCount.mockResolvedValue({ count: 0 });

        // The first connection breaks nothing: the page is only just reading.
        store.setConnected(true);
        await store.refreshPublicHistory();
        expect(store.publicNarrowingEpoch).toBe(0);

        store.setConnected(false);
        await store.refreshPublicHistory();
        expect(store.publicNarrowingEpoch).toBe(1);
        // Still down, so another may be missed before it is back.
        store.setConnected(true);
        await store.refreshPublicHistory();
        expect(store.publicNarrowingEpoch).toBe(2);
        await store.refreshPublicHistory();
        expect(store.publicNarrowingEpoch).toBe(2);
        // Each of them still ended by telling the page to read again.
        expect(store.publicHistoryVersion).toBe(4);
    });

    it('waits for the trailing refresh when records leave during the scheduled history read', async () => {
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        const removed = { frigate_event: 'removed' };
        let releaseList: (value: typeof removed[]) => void = () => undefined;
        fetchEvents.mockImplementationOnce(() => new Promise(resolve => { releaseList = resolve; })).mockResolvedValue([]);
        fetchEventsCount.mockResolvedValueOnce({ count: 1 }).mockResolvedValue({ count: 0 });

        const earlierRefresh = store.refreshPublicHistory({ includeList: true });
        store.markPublicHistoryNarrowed();
        releaseList([removed]);
        await earlierRefresh;

        expect(store.publicHistoryVersion).toBe(0);
        expect(store.detections).toEqual([]);
        expect(store.totalToday).toBe(0);
        expect(fetchEvents).toHaveBeenCalledTimes(1);

        await store.refreshPublicHistory({ includeList: true });
        expect(store.publicHistoryVersion).toBe(1);
        expect(fetchEvents).toHaveBeenCalledTimes(2);
    });

    it('leaves the next scheduled refresh to read when a narrowing overtakes a queued refresh', async () => {
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        let releaseList: (value: []) => void = () => undefined;
        fetchEvents.mockImplementationOnce(() => new Promise(resolve => { releaseList = resolve; })).mockResolvedValue([]);
        fetchEventsCount.mockResolvedValue({ count: 0 });
        const initial = store.loadInitial();
        const queuedRefresh = store.refreshPublicHistory({ includeList: true });

        store.markPublicHistoryNarrowed();
        releaseList([]);
        await initial;
        await queuedRefresh;

        expect(store.publicHistoryVersion).toBe(0);
        expect(fetchEvents).toHaveBeenCalledTimes(1);
        await store.refreshPublicHistory({ includeList: true });
        expect(store.publicHistoryVersion).toBe(1);
        expect(fetchEvents).toHaveBeenCalledTimes(2);
    });

    it('moves on, never back, when access changes, so an answer from before cannot match it again', async () => {
        const { DetectionsStore } = await import('./detections.svelte');
        const store = new DetectionsStore();
        store.markPublicHistoryNarrowed();
        const requestedAt = store.publicNarrowingEpoch;
        store.resetForAccessChange();
        expect(store.publicNarrowingEpoch).toBeGreaterThan(requestedAt);
        store.markPublicHistoryNarrowed();
        expect(store.publicNarrowingEpoch).not.toBe(requestedAt);
        expect(store.publicNarrowingEpoch).toBeGreaterThan(requestedAt);
    });
});

it('keeps localized common_name when an unlocalized SSE detection_updated arrives for the same species in a non-English UI', async () => {
    const { activateApiLanguage } = await import('../i18n/api-language.svelte');
    const { DetectionsStore } = await import('./detections.svelte');
    activateApiLanguage('ru');
    try {
        const store = new DetectionsStore();
        const localized = {
            frigate_event: 'sse-ru-1',
            display_name: 'Great Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Большая синица',
            taxa_id: 145252,
            manual_tagged: true,
            score: 0.9,
            detection_time: '2026-08-12T08:00:00Z',
            camera_name: 'front'
        } as Detection;
        store.detections = [localized];
        store.updateDetection(localized);

        // SSE broadcasts raw stored English common_name for the same species.
        store.updateDetection(
            { ...localized, common_name: 'Great Tit', is_favorite: true },
            { fromSse: true }
        );

        expect(store.detections[0].common_name).toBe('Большая синица');
        expect(store.detections[0].is_favorite).toBe(true);
        expect(store.getDetectionPatch('sse-ru-1')?.common_name).toBe('Большая синица');

        // When SSE reports a genuinely different species, it replaces the old name.
        store.updateDetection(
            {
                ...localized,
                display_name: 'Blue Tit',
                category_name: 'Cyanistes caeruleus',
                scientific_name: 'Cyanistes caeruleus',
                common_name: 'Blue Tit',
                taxa_id: 144028
            },
            { fromSse: true }
        );
        expect(store.detections[0].common_name).toBe('Blue Tit');
        expect(store.detections[0].taxa_id).toBe(144028);
    } finally {
        activateApiLanguage('en');
    }
});

it('never hands a page the stored English name of a capture the store does not hold', async () => {
    const { activateApiLanguage } = await import('../i18n/api-language.svelte');
    const { DetectionsStore } = await import('./detections.svelte');
    const { withLiveFields } = await import('../utils/detection-sync');
    const update = {
        frigate_event: 'sse-ru-2', display_name: 'Dunnock', category_name: 'Prunella modularis',
        scientific_name: 'Prunella modularis', common_name: 'Dunnock', taxa_id: 13988, score: 0.99,
        detection_time: '2026-12-19T11:02:00Z', camera_name: 'birdcam', video_classification_status: 'completed'
    } as Detection;
    activateApiLanguage('ru');
    try {
        const store = new DetectionsStore();
        store.updateDetection(update, { fromSse: true });

        // The Explorer's own row, read in Russian, follows the update without losing its name.
        const row = { ...update, common_name: 'Лесная завирушка', score: 0.9, video_classification_status: 'processing' } as Detection;
        const shown = withLiveFields(row, store.getDetectionPatch('sse-ru-2'));
        expect(shown.common_name).toBe('Лесная завирушка');
        expect(shown.video_classification_status).toBe('completed');
        // An open record follows the store's list instead.
        expect(withLiveFields(row, store.detections[0]).common_name).toBe('Лесная завирушка');
    } finally {
        activateApiLanguage('en');
    }
    const english = new DetectionsStore();
    english.updateDetection(update, { fromSse: true });
    expect(english.getDetectionPatch('sse-ru-2')?.common_name).toBe('Dunnock');
});
