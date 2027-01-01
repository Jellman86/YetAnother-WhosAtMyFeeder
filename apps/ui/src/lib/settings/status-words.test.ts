import { describe, expect, it } from 'vitest';
import { PUBLISHED_LOCALES } from '../i18n/languages';
import { showsCause, statusCauseKey, statusCauses, statusStateKey, statusTone } from './status-words';

describe('the words of a status chip', () => {
    it('says a missing model and a finder to download in their own words, as the Models line does', () => {
        expect(statusStateKey('classifier', { state: 'error', cause: 'model_missing' })).toBe('settings.status.cause.classifier.model_missing');
        expect(statusStateKey('finder', { state: 'degraded', cause: 'not_downloaded' })).toBe('settings.status.cause.finder.not_downloaded');
    });

    it('says the state for every other cause, and "not measured" for no reading', () => {
        expect(statusStateKey('classifier', { state: 'error', cause: 'runtime_failed' })).toBe('settings.status.state.error');
        expect(statusStateKey('finder', { state: 'degraded', cause: 'cpu_fallback' })).toBe('settings.status.state.degraded');
        expect(statusStateKey('mqtt', null)).toBe('settings.status.state.unknown');
    });
});

describe('the colour of a status chip', () => {
    it('is green only for a part that works with nothing left out', () => {
        expect(statusTone('audio', { state: 'ok', cause: 'hearing' })).toBe('ok');
        expect(statusTone('audio', { state: 'ok', cause: 'hearing_unlinked' })).toBe('neutral');
        expect(statusStateKey('audio', { state: 'ok', cause: 'hearing_unlinked' })).toBe('settings.status.cause.audio.hearing_unlinked');
    });

    it('follows the state for every other verdict', () => {
        expect(statusTone('finder', { state: 'degraded', cause: 'not_downloaded' })).toBe('attention');
        expect(statusTone('classifier', { state: 'error', cause: 'model_missing' })).toBe('fail');
        expect(statusTone('audio', { state: 'off', cause: 'disabled' })).toBe('neutral');
        expect(statusTone('mqtt', null)).toBe('neutral');
    });
});

describe('a status cause in words', () => {
    // Node types are absent from the app tsconfig; this check reads the shared fixture from disk.
    // @ts-expect-error -- node:fs resolves at runtime, not in the app tsconfig
    const load = () => import('node:fs').then(({ readFileSync }) => JSON.parse(
        readFileSync(new URL('../../../../../backend/tests/fixtures/status_causes.json', import.meta.url), 'utf8')
    ) as { causes: Record<string, string[]> });

    it('knows exactly the causes the backend can send', async () => {
        const { causes } = await load();
        expect(statusCauses()).toEqual(causes);
    });

    it('has words for every cause and every part, in every language', async () => {
        const { causes } = await load();
        for (const locale of PUBLISHED_LOCALES) {
            // @ts-expect-error -- node:fs resolves at runtime, not in the app tsconfig
            const { readFileSync } = await import('node:fs');
            const status = JSON.parse(readFileSync(new URL(`../i18n/locales/${locale}/settings.json`, import.meta.url), 'utf8')).status;
            for (const [key, list] of Object.entries(causes)) {
                expect(status.purpose[key], `${locale} purpose.${key}`).toBeTruthy();
                for (const cause of list) expect(status.why[key]?.[cause], `${locale} why.${key}.${cause}`).toBeTruthy();
            }
        }
    });

    it('never words a cause it does not know, so no raw code reaches the page', () => {
        expect(statusCauseKey('frigate', 'cameras_offline')).toBe('settings.status.why.frigate.cameras_offline');
        expect(statusCauseKey('frigate', 'something_new')).toBeNull();
        expect(statusCauseKey('mqtt', undefined)).toBeNull();
    });
});

describe('when the column words a cause', () => {
    it('never from a stale reading, and above the settings only for a part that needs a look', () => {
        expect(showsCause('frigate', { state: 'ok', cause: 'reachable' }, { detailed: true, stale: false })).toBe(true);
        expect(showsCause('frigate', { state: 'error', cause: 'unreachable' }, { detailed: true, stale: true })).toBe(false);
        expect(showsCause('frigate', { state: 'error', cause: 'unreachable' }, { detailed: false, stale: true })).toBe(false);
        expect(showsCause('frigate', { state: 'ok', cause: 'reachable' }, { detailed: false, stale: false })).toBe(false);
        expect(showsCause('frigate', { state: 'degraded', cause: 'cameras_offline' }, { detailed: false, stale: false })).toBe(true);
    });

    it('above the settings too when the chip says more than "working"', () => {
        expect(showsCause('audio', { state: 'ok', cause: 'hearing_unlinked' }, { detailed: false, stale: false })).toBe(true);
        expect(showsCause('audio', { state: 'ok', cause: 'hearing' }, { detailed: false, stale: false })).toBe(false);
    });
});
