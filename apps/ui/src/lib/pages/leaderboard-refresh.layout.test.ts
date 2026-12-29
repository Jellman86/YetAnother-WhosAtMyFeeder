import { describe, expect, it } from 'vitest';

import leaderboardSource from './Species.svelte?raw';
import heatmapSource from '../components/ActivityHeatmap.svelte?raw';

describe('leaderboard field-journal layout', () => {
    it('names the sunrise and sunset windows instead of showing bare times', () => {
        expect(leaderboardSource).toContain("{$_('leaderboard.sunrise')} {timeline.sunrise_range}");
        expect(leaderboardSource).toContain("{$_('leaderboard.sunset')} {timeline.sunset_range}");
    });

    it('shows average confidence as a percentage like every other confidence', () => {
        expect(leaderboardSource).toContain(
            "{item.avg_confidence != null ? `${Math.round(item.avg_confidence * 100)}%` : '—'}"
        );
        expect(leaderboardSource).not.toContain('avg_confidence ?? 0).toFixed(2)');
    });

    it('puts the working ranking surface before secondary analytics', () => {
        const rankings = leaderboardSource.indexOf('data-leaderboard-rankings');
        const analytics = leaderboardSource.indexOf('data-leaderboard-analytics');

        expect(rankings).toBeGreaterThan(-1);
        expect(analytics).toBeGreaterThan(rankings);
    });

    it('ranks in stacked rows or a table by the room its own box has in rem, not by the window in px', () => {
        expect(leaderboardSource).toContain('<div class="@container relative" data-leaderboard-ranking-frame use:roomFor={(fits) => (rankingTableFits = fits)}>');
        // Only the arrangement that fits is built, measured against a 56rem ruler like the query.
        expect(leaderboardSource).toContain('<div class="h-0 w-4xl" data-room-ruler></div>');
        expect(leaderboardSource).toContain('{#if rankingTableFits === false}');
        expect(leaderboardSource).toContain('{#if rankingTableFits === true}');
        // One rule decides which is built: no container query also shows or hides either, which at a
        // fractional width a pixel either side of the ruler could disagree with and hide both.
        expect(leaderboardSource).not.toMatch(/@4xl:(?:hidden|block)/);
        expect(leaderboardSource).toMatch(/border-y border-line" data-leaderboard-stacked-rankings/);
        expect(leaderboardSource).toMatch(/border-y border-line" data-leaderboard-table-rankings/);
        // A column that appears by window width would stay while doubled text squeezed it.
        expect(leaderboardSource).not.toMatch(/\b(?:md|lg|xl):table-cell/);
        expect(leaderboardSource).not.toContain('min-w-[900px]');
        expect(leaderboardSource).not.toContain('role="button"');
    });

    it('sorts explicitly by the selected source and deduplicates audio-only rows', () => {
        expect(leaderboardSource).toContain('function leaderboardTableRows(mode: SourceMode)');
        expect(leaderboardSource).toContain("mode === 'heard'");
        expect(leaderboardSource).toContain("mode === 'both'");
        expect(leaderboardSource).toContain('if (sciKey) usedAudioKeys.add(sciKey)');
        expect(leaderboardSource).toContain('if (nmKey) usedAudioKeys.add(nmKey)');
    });

    it('removes the tiny-label, emoji-medal, and card-wall treatments', () => {
        expect(leaderboardSource).not.toMatch(/text-\[(?:9|10|11)px\]/);
        expect(leaderboardSource.match(/card-base/g) ?? []).toHaveLength(0);
        expect(leaderboardSource).not.toMatch(/[🐦🥇🥈🥉]/u);
        expect(leaderboardSource).not.toContain('topSpecies');
    });

    it('heads its sections in words alone, with touch-sized controls', () => {
        // The icon tiles beside each heading repeated it; one heading per section says enough.
        expect(leaderboardSource).not.toContain('data-leaderboard-section-icon');
        expect(leaderboardSource).toContain('min-h-11');
        expect(leaderboardSource).toContain('focus-visible:ring-2 focus-visible:ring-focus');
    });

    it('uses one round portrait for every ranking row, in both arrangements', () => {
        expect(leaderboardSource.match(/data-leaderboard-species-portrait/g) ?? []).toHaveLength(1);
        expect(leaderboardSource).toMatch(/data-leaderboard-species-portrait[^>]+rounded-full/);
        expect(leaderboardSource.match(/\{@render rowPortrait\(index, item, /g) ?? []).toHaveLength(2);
    });

    it('exposes toggle state and table headings to assistive technology', () => {
        // The span and the source are the shared choose-one control, which says which is chosen.
        expect(leaderboardSource).toMatch(/<Segmented\s+value=\{span\}/);
        expect(leaderboardSource).toMatch(/<Segmented\s+value=\{sourceMode\}/);
        expect(leaderboardSource.match(/scope="col"/g)?.length ?? 0).toBeGreaterThanOrEqual(6);
        expect(leaderboardSource).toContain('tabular-nums');
    });

    it('leaves the listening history link to the Explorer', () => {
        expect(leaderboardSource).not.toContain('data-leaderboard-audio-history-link');
        expect(leaderboardSource).not.toContain("toAppPath('/audio')");
    });

    it('does not turn an unavailable BirdNET result into measured zero activity', () => {
        expect(leaderboardSource).toContain("type AudioLoadState = 'disabled' | 'loading' | 'ready' | 'error'");
        expect(leaderboardSource).toContain("audioLoadState = 'error'");
        expect(leaderboardSource).toContain("sourceMode !== 'seen' && audioLoadState === 'error'");
        expect(leaderboardSource).toContain('leaderboard.audio_unavailable_title');
        expect(leaderboardSource).toContain('let leaderboardRows = $derived(leaderboardTableRows(sourceMode))');
    });

    it('uses source-aware comparisons in both ranking layouts', () => {
        expect(leaderboardSource).toContain('heard_prev_count: heard?.heard_prev_count ?? null');
        expect(leaderboardSource).toContain('trendForMode(item, sourceMode)');
        expect(leaderboardSource).toContain('deltaForMode(row, sourceMode)');
        expect(leaderboardSource).toContain('activityTimestampForMode(item, sourceMode)');
    });

    it('states the window in one standing band, with rising only when a trend was measured', () => {
        expect(leaderboardSource).toContain('data-leaderboard-standing');
        expect(leaderboardSource).toContain("trendMeasured(sourceMode, { seen: previousWindowComplete, heard: audioPreviousWindowComplete })");
        expect(leaderboardSource).toContain('audioPreviousWindowComplete = audioResult.value?.previous_window_complete ?? false');
        expect(leaderboardSource).toContain('!trendAvailable\n            ? null');
        expect(leaderboardSource).toContain('{#if trendAvailable}<th scope="col"');
        expect(leaderboardSource).toContain('data-leaderboard-trend-note');
    });

    it('says what stands behind each species besides the classifier', () => {
        expect(leaderboardSource).toContain("import { evidenceFor, trendMeasured, type SpeciesEvidence } from '../leaderboard/evidence'");
        // The corroboration counts named species only, as the Species figure does (#1146).
        expect(leaderboardSource).toContain('let standing = $derived(standingSpecies(leaderboardRows, evidenceOf));');
        expect(leaderboardSource).toContain("let audioKnown = $derived(birdnetEnabled && audioLoadState === 'ready')");
        expect(leaderboardSource).toContain('data-leaderboard-evidence={evidence}');
        expect(leaderboardSource).toContain('data-leaderboard-corroboration');
    });

    it('ranks a window by visits when the route counts them, and names the unit it shows', () => {
        expect(leaderboardSource).toContain('countsAreVisits = windowCountsAreVisits(response)');
        expect(leaderboardSource).toContain("const count = visits ? (s.window_visit_count ?? 0) : (s.window_count ?? 0)");
        expect(leaderboardSource).toContain('delta: compared ? count - prevCount : null');
    });

    it('keeps each picture on screen through a change of language until its new one arrives (#1132)', () => {
        // Only a few new-language pictures are read before the words change; the rest stand in from
        // the language just left, so the trim keeps both languages while the change is under way.
        expect(leaderboardSource).toContain('return pictureInLanguage(speciesInfoCache, speciesName, shownInfoLocale);');
        expect(leaderboardSource).toContain('prunePictureCache({ ...speciesInfoCache, [cacheKey]: info }, [shownInfoLocale, speciesInfoLocale], MAX_SPECIES_INFO_CACHE_ENTRIES)');
        expect(leaderboardSource).not.toContain('function pruneSpeciesInfoCache');
    });

    it('reads All time from the same route as every other range, so the unit never changes (#1148)', () => {
        expect(leaderboardSource).toContain('fetchLeaderboardSpecies(requestedSpan, controller.signal, requestedRange),');
        // The older all-species list knows captures only; asking it made All time switch units.
        expect(leaderboardSource).not.toContain('fetchSpecies(');
        expect(leaderboardSource).not.toContain('countsAreVisits = false;');
        // All time has no earlier window: its rows carry no previous count, and no dated window is printed.
        expect(leaderboardSource).toContain('species = mapWindowSpecies(response, countsAreVisits, !allTime);');
        expect(leaderboardSource).toContain('leaderboardWindow = allTime ? null : { start: response.window_start, end: response.window_end };');
    });

    it('draws weather under the detections on its own axis, never as a second y-axis', () => {
        expect(leaderboardSource).toContain('data-leaderboard-weather-panel={panel.key}');
        expect(leaderboardSource).not.toContain("yAxisID: item.name === temperatureName");
        expect(leaderboardSource).not.toContain("position: 'right' as const");
        expect(leaderboardSource).toContain('afterFit: alignValueAxis');
        expect(leaderboardSource).toContain('aria-pressed={showTemperature}');
    });

    it('flags a species nothing but the camera backs and no birder reported nearby, in words', () => {
        // The same range check the Dashboard's "Needs your call" counts, so the two never disagree.
        expect(leaderboardSource).toContain('leaderboardRows.filter((row) => needsSpeciesCheck(row, { audioKnown }))');
        expect(leaderboardSource).toContain('isFlagged: (row) => needsSpeciesCheck(row, { audioKnown })');
        expect(leaderboardSource).toContain('data-leaderboard-unlikely-note');
        expect(leaderboardSource).toContain('data-leaderboard-unlikely-reason');
        // Wash, dot and words together, never a coloured rule on the row's edge.
        expect(leaderboardSource).toContain("unlikelyHere(item) ? 'bg-status-attention-soft' : ''");
        expect(leaderboardSource).not.toMatch(/border-l-(2|4)[^"]*attention/);
    });

    it('fits the weekday heatmap to its column instead of scrolling it sideways', () => {
        // Columns shrink to fit, and cap at 3rem so cells stay square rather than stretching wide.
        expect(heatmapSource).toContain('repeat(24, minmax(0, 3rem))');
        expect(heatmapSource).toContain('aspect-square min-h-6 w-full');
        expect(leaderboardSource).not.toMatch(/min-w-\[650px\]/);
        expect(leaderboardSource).not.toContain('h-[260px] overflow-x-auto');
        // A display:none label leaves the grid and shifts every cell after it by one column.
        expect(heatmapSource).not.toContain('hidden sm:block');
    });

    it('reads a heatmap slot on hover, tap and arrow keys, not through a delayed native title', () => {
        expect(leaderboardSource).toContain('<ActivityHeatmap');
        expect(heatmapSource).not.toContain('title=');
        expect(heatmapSource).toContain('data-heatmap-tooltip');
        expect(heatmapSource).toContain("if (event.pointerType === 'touch') return;");
        expect(heatmapSource).toContain('role="grid"');
        expect(heatmapSource).toContain('aria-activedescendant=');
        expect(heatmapSource).toContain('role="gridcell"');
        expect(heatmapSource).toContain("event.key === 'Escape'");
    });

    it('can show one species\' weekly pattern, and never labels data it is not showing', () => {
        expect(leaderboardSource).toContain('data-leaderboard-heatmap-species');
        expect(leaderboardSource).toContain('fetchDetectionsActivityHeatmapSpan(requestedSpan, controller.signal, requested, requestedRange ?? undefined)');
        expect(leaderboardSource).toContain('let shownHeatmap = $derived(heatmapSpecies ? currentSpeciesHeatmap : activityHeatmap)');
        expect(leaderboardSource).toContain('shownHeatmap?.species');
    });

    it('gives a species the same colour in the timeline and the composition chart', () => {
        expect(leaderboardSource).toContain('speciesKeyColor(entry.species, speciesSlot(), isDark(), isHighContrast())');
        expect(leaderboardSource).toContain('speciesKeyColor(donutSeries().keys[index], speciesSlot(), isDark(), isHighContrast())');
        expect(leaderboardSource).toContain('backgroundColor: labels.map((_, index) => donutColor(index))');
        expect(leaderboardSource).toContain('data-leaderboard-timeline-legend');
    });
});
