import { beforeEach, expect, it, vi } from 'vitest';

import { activateApiLanguage, apiLanguage } from '../i18n/api-language.svelte';

const fetchEvents = vi.fn();
const fetchEventsCount = vi.fn();

vi.mock('../api', () => ({
    fetchEvents,
    fetchEventsCount
}));

beforeEach(() => {
    vi.resetAllMocks();
    activateApiLanguage('en');
});

/** What the server answers: the stored row, its common name in the language the read asked in. */
function greatTit(): Record<string, unknown> {
    return {
        frigate_event: 'great-tit',
        display_name: 'Great Tit',
        scientific_name: 'Parus major',
        common_name: apiLanguage.current === 'ru' ? 'Большая синица' : 'Great Tit'
    };
}

async function shownHistory() {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    fetchEvents.mockImplementation(async () => [greatTit()]);
    fetchEventsCount.mockResolvedValue({ count: 1 });
    store.follow();
    await vi.waitFor(() => expect(store.historyStatus).toBe('ready'));
    return store;
}

it('reads the shown history again, once, in the language just chosen', async () => {
    const store = await shownHistory();
    const versionBefore = store.mutationVersion;

    activateApiLanguage('ru');
    store.languageChanged();

    await vi.waitFor(() => expect(store.detections[0].common_name).toBe('Большая синица'));
    await vi.waitFor(() => expect(store.isLoading).toBe(false));
    expect(fetchEvents).toHaveBeenCalledTimes(2);
    // The same history in another language: views that reread after an edit do not read again.
    expect(store.mutationVersion).toBe(versionBefore);
});

it('reads again when the language changes while a read is on its way', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    let answerEnglish: (rows: unknown[]) => void = () => undefined;
    fetchEvents
        .mockImplementationOnce(() => new Promise((resolve) => { answerEnglish = resolve; }))
        .mockImplementation(async () => [greatTit()]);
    fetchEventsCount.mockResolvedValue({ count: 1 });
    store.follow();
    await vi.waitFor(() => expect(fetchEvents).toHaveBeenCalledTimes(1));

    activateApiLanguage('ru');
    store.languageChanged();
    answerEnglish([{ ...greatTit(), common_name: 'Great Tit' }]);

    await vi.waitFor(() => expect(store.isLoading).toBe(false));
    expect(fetchEvents).toHaveBeenCalledTimes(2);
    expect(store.detections[0].common_name).toBe('Большая синица');
});

it('keeps what an edit changed and drops only the names it was written in', async () => {
    const store = await shownHistory();
    store.updateDetection({ frigate_event: 'great-tit', is_favorite: true, common_name: 'Great Tit', audio_species: 'Great Tit' } as never);

    activateApiLanguage('ru');
    store.languageChanged();

    const patch = store.getDetectionPatch('great-tit');
    expect(patch).toMatchObject({ is_favorite: true });
    expect(patch).not.toHaveProperty('common_name');
    expect(patch).not.toHaveProperty('audio_species');
});

it('waits for a view to open before reading in the new language', async () => {
    const { DetectionsStore } = await import('./detections.svelte');
    const store = new DetectionsStore();
    fetchEvents.mockImplementation(async () => [greatTit()]);
    fetchEventsCount.mockResolvedValue({ count: 1 });
    const close = store.follow();
    await vi.waitFor(() => expect(store.historyStatus).toBe('ready'));
    close();

    activateApiLanguage('ru');
    store.languageChanged();
    expect(fetchEvents).toHaveBeenCalledTimes(1);

    store.follow();
    await vi.waitFor(() => expect(store.detections[0].common_name).toBe('Большая синица'));
    expect(fetchEvents).toHaveBeenCalledTimes(2);
});
