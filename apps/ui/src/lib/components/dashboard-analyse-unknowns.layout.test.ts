import { describe, expect, it } from 'vitest';
import cardSource from './ReviewQueueCard.svelte?raw';
import settingsSource from '../pages/Settings.svelte?raw';

describe('Analyse all unknowns on the Dashboard (#1358)', () => {
    const waiting = cardSource.slice(cardSource.indexOf('data-review-queue-score'), cardSource.indexOf('{#if showGardenSection}'));

    it('sits beside Work through the queue as the secondary action', () => {
        expect(waiting.indexOf('dashboard.review_queue.work_through')).toBeLessThan(waiting.indexOf('data-review-queue-analyse'));
        expect(waiting).toMatch(/btn btn-secondary min-h-11[\s\S]*?unknownAnalysisStore\.start\(\)/);
    });

    it('is off while a request or a batch is running, and says so', () => {
        expect(waiting).toContain('disabled={unknownAnalysisStore.starting || analysisRemaining > 0}');
        expect(waiting).toContain('aria-describedby="review-queue-analyse-note"');
        expect(waiting).toContain('jobs.analyse_unknowns.running');
    });

    it('is the same action Settings runs', () => {
        expect(settingsSource).toContain('handleAnalyzeUnknowns={() => unknownAnalysisStore.start()}');
    });
});
