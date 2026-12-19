import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { locale } from 'svelte-i18n';
import type { Detection } from '../api';

const { announce } = vi.hoisted(() => ({ announce: vi.fn<(text: string) => void>() }));
vi.mock('../components/Announcer.svelte', () => ({ announcer: { announce } }));

import { activateApiLanguage } from '../i18n/api-language.svelte';
import { detectionsStore } from '../stores/detections.svelte';
import { installAnalysisAnnouncements } from './install-analysis-announcements';

beforeEach(() => {
    vi.useFakeTimers();
    announce.mockClear();
});

afterEach(() => {
    vi.useRealTimers();
    activateApiLanguage('en');
    void locale.set('en');
    detectionsStore.resetForAccessChange();
});

it('says the finished bird in the reader language when only the live stream has named the capture', async () => {
    await locale.set('ru');
    activateApiLanguage('ru');
    installAnalysisAnnouncements();
    detectionsStore.startReclassification('evt-ru', 1, 'video');
    detectionsStore.updateDetection({
        frigate_event: 'evt-ru', display_name: 'Dunnock', common_name: 'Dunnock', scientific_name: 'Prunella modularis',
        score: 0.99, detection_time: '2026-12-19T11:02:00Z', camera_name: 'birdcam'
    } as Detection, { fromSse: true });
    detectionsStore.completeReclassification('evt-ru', [{
        label: 'Prunella modularis', score: 0.99,
        label_names: { label: 'Prunella modularis', scientific_name: 'Prunella modularis', common_names: { en: 'Dunnock', ru: 'Лесная завирушка' } }
    }], 'success');
    vi.runAllTimers();

    const said = announce.mock.calls.map(([text]) => text).join(' ');
    expect(said).toContain('Лесная завирушка');
    expect(said).not.toContain('Dunnock');
});
