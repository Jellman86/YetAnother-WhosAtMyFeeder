import { beforeAll, describe, expect, it } from 'vitest';
import { addMessages, init, locale } from 'svelte-i18n';
import { authoredLocale, publishedTranslations } from '../i18n/authored-locales';
import { PUBLISHED_LOCALES } from '../i18n/languages';
import { ServerJobsStore } from './server_jobs.svelte';

/**
 * A job's step reaches the page as a token too, and stood as it was in the banner and in the Jobs
 * list: "Анализ видео: preparing · 1797606776.011398-q310dk" (#1320).
 */
const STEPS = [
    'waiting', 'preparing', 'analyzing', 'updating_photo', 'waiting_for_clip', 'waiting_for_worker', 'waiting_for_frigate',
    'selecting_best_frame', 'fetching_media', 'archiving', 'processing'
];

function detail(language: string, phase: string, eventId: string | null = 'evt-1', status: 'running' | 'completed' = 'running'): string | undefined {
    void locale.set(language);
    const store = new ServerJobsStore();
    store.ingest({
        captured_at: '2026-12-19T08:00:00Z',
        items: [{
            id: 'video:evt-1', event_id: eventId, kind: 'video_analysis', source: 'maintenance', status,
            phase, current: 1, total: 5, unit: 'frames', visibility: 'prominent'
        }],
        lanes: []
    });
    return [...store.activeJobs, ...store.historyJobs][0].message;
}

beforeAll(() => {
    for (const language of PUBLISHED_LOCALES) addMessages(language, authoredLocale(language));
    void init({ fallbackLocale: 'en', initialLocale: 'en' });
});

describe('the step of a server job', () => {
    it('is worded in every language, never shown as its token', () => {
        for (const step of STEPS) {
            const english = detail('en', step);
            expect(english, step).toMatch(/^[A-Z].* · evt-1$/);
            for (const [language] of publishedTranslations()) {
                const worded = detail(language, step);
                expect(worded, `${language} ${step}`).toMatch(/^.+ · evt-1$/);
                expect(worded, `${language} ${step}`).not.toContain(step);
                expect(worded, `${language} ${step}`).not.toBe(english);
            }
        }
    });

    it('says what is being prepared and what an archive job saves', () => {
        expect(detail('en', 'preparing')).toBe('Getting ready to analyse the clip · evt-1');
        expect(detail('ru', 'preparing')).toBe('Подготовка к анализу клипа · evt-1');
        expect(detail('en', 'archiving')).toBe('Saving the photograph and clip · evt-1');
    });

    it('is described in general while the job runs, when there are no words for it', () => {
        expect(detail('ru', 'a_later_step')).toBe('Обработка задач · evt-1');
        expect(detail('en', 'a_later_step')).toBe('Processing work · evt-1');
    });

    it('is left out once the job is over and it only repeats the state', () => {
        expect(detail('ru', 'completed', null, 'completed')).toBeUndefined();
        expect(detail('ru', 'a_later_step', 'evt-1', 'completed')).toBe('evt-1');
    });

    it('keeps a sentence the server wrote about a finished import', () => {
        expect(detail('en', 'Updated 94 detection(s)', null, 'completed')).toBe('Updated 94 detection(s)');
    });

    it('treats unknown tokens with digits or hyphens as steps, never raw text', () => {
        for (const token of ['step_2', 'retry-1', 'waiting-for-clip']) {
            expect(detail('ru', token), token).toBe('Обработка задач · evt-1');
            expect(detail('ru', token, 'evt-1', 'completed'), `${token} completed`).toBe('evt-1');
        }
    });

    it('re-words active and finished server jobs when the language changes without a new snapshot', async () => {
        await locale.set('en');
        const store = new ServerJobsStore();
        store.ingest({
            captured_at: '2026-12-19T08:00:00Z',
            items: [
                {
                    id: 'video:evt-1', event_id: 'evt-1', kind: 'video_analysis', source: 'maintenance', status: 'running',
                    phase: 'preparing', current: 0, total: 5, unit: 'frames', visibility: 'prominent'
                },
                {
                    id: 'video:evt-2', event_id: 'evt-2', kind: 'favorite_archive', source: 'automatic', status: 'completed',
                    phase: 'archiving', current: 1, total: 1, unit: 'items', visibility: 'routine'
                }
            ],
            lanes: []
        });

        expect(store.activeJobs[0].title).toBe('Video analysis');
        expect(store.activeJobs[0].message).toBe('Getting ready to analyse the clip · evt-1');
        expect(store.historyJobs[0].message).toBe('Saving the photograph and clip · evt-2');

        await locale.set('ru');

        expect(store.activeJobs[0].title).toBe('Анализ видео');
        expect(store.activeJobs[0].message).toBe('Подготовка к анализу клипа · evt-1');
        expect(store.historyJobs[0].message).toBe('Сохранение фотографии и клипа · evt-2');
    });
});
