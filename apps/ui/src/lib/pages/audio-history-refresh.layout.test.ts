import { describe, expect, it } from 'vitest';

import audioHistorySource from './AudioHistory.svelte?raw';

describe('BirdNET history listening-log layout', () => {
    it('keeps each history page short enough that supporting context remains reachable', () => {
        expect(audioHistorySource).toContain('const PAGE_SIZE = 25;');
    });

    it('puts the filterable detection record before secondary analytics', () => {
        const log = audioHistorySource.indexOf('data-audio-history-log');
        const analytics = audioHistorySource.indexOf('data-audio-history-analytics');

        expect(log).toBeGreaterThan(-1);
        expect(analytics).toBeGreaterThan(log);
    });

    it('uses one semantic table that reflows for phones without horizontal scrolling', () => {
        expect(audioHistorySource).toContain('data-audio-history-table');
        expect(audioHistorySource).toContain('@2xl:table-row');
        expect(audioHistorySource).toContain('@2xl:table-cell');
        expect(audioHistorySource).toContain('scope="col"');
        expect(audioHistorySource).not.toContain('overflow-x-auto');
    });

    it('removes the card wall, tiny labels, and emoji fallbacks', () => {
        expect(audioHistorySource.match(/card-base/g) ?? []).toHaveLength(0);
        expect(audioHistorySource).not.toMatch(/text-\[(?:9|10|11)px\]/);
        expect(audioHistorySource).not.toMatch(/[🐦🥇🥈🥉]/u);
    });

    it('heads its sections in words alone, with accessible interaction states', () => {
        // The icon beside each heading repeated it.
        expect(audioHistorySource).not.toContain('data-audio-section-icon');
        expect(audioHistorySource).toContain('min-h-11');
        expect(audioHistorySource).toContain('focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus');
        expect(audioHistorySource).toContain('role="alert"');
        expect(audioHistorySource).toContain("$_('common.retry')");
        expect(audioHistorySource).toContain('animation: reduceMotion ? false');
    });

    it('keeps the spectrogram as the meaningful per-detection artifact', () => {
        expect(audioHistorySource).toContain('data-audio-spectrogram');
        expect(audioHistorySource).toContain('loading="lazy"');
        expect(audioHistorySource).toContain('alt={specAlt}');
    });

    it('opens the existing species detail modal from each top-species row', () => {
        expect(audioHistorySource).toContain("import { loadSpeciesDetailModal } from '../components/lazy-dialogs'");
        expect(audioHistorySource).toContain('data-audio-top-species-button');
        expect(audioHistorySource).toContain('onclick={() => (selectedSpecies = { name: item.species, scientificName: item.scientific_name ?? null })}');
        // The row is named by what it shows (rank, species, last heard, count), not by a label that hides it.
        expect(audioHistorySource).not.toContain("$_('leaderboard.view_species'");
        expect(audioHistorySource).toContain('<SpeciesDetailModal');
        expect(audioHistorySource).toContain('onclose={() => (selectedSpecies = null)}');
    });

    it('links automatic visual matches to their exact detection', () => {
        expect(audioHistorySource).toContain("import { appApiPath, toAppPath } from '../app/url-base'");
        expect(audioHistorySource).toContain('detection.matched_visual_event_id');
        expect(audioHistorySource).toContain('data-audio-visual-match-link');
        expect(audioHistorySource).toContain("toAppPath(`/events?event=${encodeURIComponent(detection.matched_visual_event_id)}`)");
        expect(audioHistorySource).toContain("$_('audio.table.open_visual_match')");
        expect(audioHistorySource).toContain('min-h-11 min-w-11');
    });
});

it('revalidates newly admitted guest history versions without repeating mount loads', () => {
    expect(audioHistorySource).toContain('let handledPublicHistoryVersion = detectionsStore.publicHistoryVersion;');
    expect(audioHistorySource).toContain('if (version === handledPublicHistoryVersion) return;');
    expect(audioHistorySource).toContain('if (version > 0 && authStore.isGuest) untrack(() => { void audioHistoryLoader.load(); });');
    expect(audioHistorySource).toContain('selectedSpecies = null;');
    expect(audioHistorySource).toContain('audioHistoryLoader.dispose();');
});

it('withdraws a visitor\'s rows only when records left what they may see, and keeps them through an ordinary refresh', () => {
    expect(audioHistorySource).toContain('let handledNarrowingEpoch = detectionsStore.publicNarrowingEpoch;');
    expect(audioHistorySource).toContain('untrack(audioHistoryLoader.invalidate);');
});

it('keeps the reading on screen while the same question is read again, and shows the skeleton only for a new one', () => {
    expect(audioHistorySource).toContain('begin: ({ refreshing: sameRequest }) => {');
    expect(audioHistorySource).toContain('loading = !sameRequest;');
    expect(audioHistorySource).toContain('refreshing = sameRequest;');
    // Every region the reading fills says it is being read again.
    expect(audioHistorySource.match(/aria-busy=\{reading === 'loading' \|\| refreshing\}/g)?.length).toBe(4);
    expect(audioHistorySource).toContain('data-audio-refreshing');
});

it('takes a hidden or restored call off the page as soon as the server accepts it', () => {
    expect(audioHistorySource).toContain('removeCallsThatLeftTheReading([id], hidden);');
    expect(audioHistorySource).toContain('removeCallsThatLeftTheReading(updatedIds, hidden);');
});
