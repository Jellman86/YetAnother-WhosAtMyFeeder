import { describe, expect, it } from 'vitest';
import eventsSource from './Events.svelte?raw';
import filtersSource from '../components/ExplorerFilters.svelte?raw';
import paginationSource from '../components/Pagination.svelte?raw';
import sidebarSource from '../components/Sidebar.svelte?raw';
import detectionSyncSource from '../utils/detection-sync.ts?raw';

describe('Explorer page layout', () => {
    it('replaces the stacked selects with a token bar and counted facets', () => {
        expect(eventsSource).toContain('<ExplorerFilters');
        expect(filtersSource).toContain('data-events-filter-bar');
        expect(filtersSource).toContain('data-explorer-token');
        expect(filtersSource).toContain('data-explorer-facets');
        // Every option states how many results it would return before it is applied.
        expect(filtersSource).toContain('chosenEnd(chosen, item.count ?? 0)');
        expect(filtersSource).toContain('(cameraCounts[camera] ?? 0)');
        expect(filtersSource).toContain('chosenEnd(favoritesOnly, totals?.favorites ?? 0)');
        // The panel is closed until asked for, so the photographs are not pushed down.
        expect(filtersSource).toContain('let panelOpen = $state(false)');
    });

    it('passes naming-aware species labels to the responsive filter panel', () => {
        expect(eventsSource).toContain('let displaySpecies = $derived(');
        // The rail names a species as the cards do, the other name on its own line beneath.
        expect(eventsSource).toContain('display_name: names.primary, display_secondary: names.secondary');
        expect(eventsSource).toContain('species={displaySpecies}');
        expect(eventsSource).not.toContain('species={availableSpecies}');
    });

    it('puts the window first and keeps every species reachable in one scrolling rail', () => {
        expect(filtersSource).toContain('sortExplorerSpecies(species)');
        // The short list hides nothing for good: Show all reaches every species, and the one search box finds any by name.
        expect(filtersSource).toContain('{@render search()}');
        expect(eventsSource).toContain('<ExplorerSearch');
        expect(filtersSource).toContain('shownExplorerSpecies(');
        expect(filtersSource).toContain('data-explorer-species-more');
        expect(filtersSource).toContain('data-explorer-species-facet');
        expect(filtersSource).toContain('data-explorer-species-list');
        expect(filtersSource).toContain('lg:max-h-[calc(100dvh-2rem)]');
        // The standing rail scrolls as one; the same filters in the phone's sheet scroll inside it.
        expect(filtersSource).toMatch(/\{#if rail\}\s*<div\s+id="explorer-facets"\s+class="[^"]*overflow-y-auto overscroll-contain"/);
        // A list scrolling inside the scrolling rail trapped the wheel.
        expect(filtersSource).not.toContain('max-h-64');
        expect(filtersSource.indexOf('data-explorer-date-facet')).toBeLessThan(filtersSource.indexOf('data-explorer-species-facet'));
        expect(filtersSource.indexOf('data-explorer-species-facet')).toBeLessThan(filtersSource.indexOf('data-explorer-camera-facet'));
    });

    it('separates the timeline and pagination with space, not rules', () => {
        expect(eventsSource).toContain('data-events-timeline');
        // Both used to be wrapped in a rule above and below. Against a grid of cards that
        // already carry strong edges, those read as lines drawn across the page.
        expect(eventsSource).not.toMatch(/data-events-timeline[^>]+border-y/);
        expect(paginationSource).toContain('data-pagination');
        expect(paginationSource).not.toMatch(/data-pagination[^>]+border-y/);
        expect(paginationSource).not.toContain('card-base');
        expect(paginationSource).toContain("$_('pagination.showing'");
        expect(paginationSource).not.toContain('Showing <span');
        expect(paginationSource).toContain('sm:hidden');
        expect(paginationSource).toContain('hidden flex-wrap items-center justify-center gap-1 sm:flex');
    });

    it('names the page-size select by its visible label and keeps the arrows at the touch floor', () => {
        // A hidden aria-label different from the visible "Show:" breaks WCAG 2.5.3, Label in Name.
        expect(paginationSource).toContain('<label for="page-size-selector">');
        expect(paginationSource).not.toContain('pagination.page_size_aria');
        expect(paginationSource.match(/class="btn btn-ghost btn-icon /g) ?? []).toHaveLength(2);
    });

    it('labels the page-level selection toggle as Multi Select', () => {
        expect(eventsSource).toContain('const multiSelectAvailable = $derived(authStore.hasOwnerAccess && !gardenOnly);');
        expect(eventsSource).toContain('{#if multiSelectAvailable}');
        expect(eventsSource).toContain("$_('common.multi_select', { default: 'Multi Select' })");
        // The way out of selecting is on the selection bar, wherever the switch itself is shown.
        expect(eventsSource).toContain('onclick={toggleSelectionMode} disabled={bulkDeleting || bulkReclassifying} data-explorer-selection-done');
        expect(eventsSource).not.toContain("selectionMode ? $_('common.cancel') : $_('common.select', { default: 'Select' })");
    });

    it('keeps selection wording in the bulk toolbar instead of inside each card', () => {
        expect(eventsSource).toContain('{#if authStore.hasOwnerAccess && selectionMode}');
        expect(eventsSource).toContain('{#if authStore.hasOwnerAccess && showBulkTagModal}');
        // One plural message, not a number glued to a word and a hard-coded English sentence.
        expect(eventsSource).toContain("$_('events.selection_count', {");
        expect(eventsSource).toContain('values: { count: selectedEventIds.length }');
        expect(eventsSource).not.toContain("$_('common.selected', { default: 'selected' })");
        expect(eventsSource).not.toContain("' events to act on.'");
    });

    it('decides the results pane in one tested place, so a failure never reads as an empty history', () => {
        expect(eventsSource).toContain('const pane = $derived(explorerPane({ loading, failed: error !== null, measured,');
        // Each empty state is reached only through the decision, never from an unchecked length.
        expect(eventsSource).not.toContain('!loading && entries.length === 0');
        expect(eventsSource).toContain("{:else if pane.state === 'empty' || pane.state === 'empty-filtered'}");
        // The failure is announced, worded, and offers a real button.
        expect(eventsSource).toMatch(/role="alert"[\s\S]{0,400}data-explorer-error=\{pane\.state\}/);
        expect(eventsSource).toContain("$_('events.try_again', { default: 'Try again' })");
        expect(eventsSource).not.toContain('class="ml-2 underline"');
    });

    it('states the count only once measured, as a status, and dims stale results while busy', () => {
        expect(eventsSource).toMatch(/role="status"\s+tabindex="-1"\s+data-explorer-count=\{pane\.count\}/);
        expect(eventsSource).toContain("$_('events.count_unavailable', { default: 'Count unavailable' })");
        expect(eventsSource).toContain('aria-busy={loading}');
        expect(eventsSource).toContain("{pane.stale ? 'opacity-60' : ''}");
        expect(eventsSource).toContain('<ExplorerPlaceholders view="cards" />');
        expect(eventsSource).toContain('<ExplorerPlaceholders view="list" />');
    });

    it('starts a new page at its top with focus on the count', () => {
        expect(eventsSource).toMatch(/function handlePageChange\(page: number\) \{[\s\S]*?revealResultsTop\(\);/);
        expect(eventsSource).toContain('count.focus({ preventScroll: true });');
    });

    it('treats AI analysis fields as part of selected-event sync state', () => {
        // The list and the open record share one sync signature.
        expect(eventsSource).toContain("import { withLiveFields } from '../utils/detection-sync';");
        expect(detectionSyncSource).toContain('asText(d.ai_analysis)');
        expect(detectionSyncSource).toContain('asText(d.ai_analysis_timestamp)');
    });

    it('reads the list, its counts and the hidden count once after a delete or a hide', () => {
        const refresh = eventsSource.slice(eventsSource.indexOf('async function refreshCurrentEventsPage('), eventsSource.indexOf('function scheduleEventMetadataRefresh('));
        expect(refresh).toContain('facetRefreshRequested = true;');
        expect(refresh).toContain('void loadHiddenCount();');
        expect(refresh).toContain('await loadEvents();');
        for (const [from, to] of [['onDeleteSuccess={async', 'onHideSuccess={async'], ['onHideSuccess={async', '{#if selectedGarden'], ['async function handleBulkDelete(', 'async function handleBulkReclassify(']]) {
            const handler = eventsSource.slice(eventsSource.indexOf(from), eventsSource.indexOf(to, eventsSource.indexOf(from)));
            expect(handler, from).toContain('await refreshCurrentEventsPage();');
        }
    });

    it('wires modal delete and hide success back into page refresh logic', () => {
        expect(eventsSource).toContain('onDeleteSuccess={async (deletedEventId: string, detectionTime?: string) => {');
        expect(eventsSource).toContain('onHideSuccess={async (hiddenEventId: string, detectionTime: string | undefined, isHidden: boolean) => {');
    });

    it('exposes hidden detections through an owner-only facet', () => {
        expect(eventsSource).toContain('canSeeHidden={authStore.hasOwnerAccess}');
        expect(filtersSource).toContain('{#if canSeeHidden && (hiddenCount > 0 || showHidden)}');
        expect(filtersSource).toContain("$_('events.filters.hidden', { default: 'Hidden' })");
        expect(filtersSource).toContain('data-explorer-hidden-facet');
    });

    it('keeps the capabilities the old filter bar carried', () => {
        // Custom range, refresh options and hidden all survived the rebuild.
        expect(filtersSource).toContain("datePreset === 'custom'");
        expect(filtersSource).toContain('events.filters.refresh_options');
        expect(eventsSource).toContain('onrefresh={() => refreshEventMetadata(true)}');
        expect(filtersSource).toContain('events.filters.start_date');
        expect(filtersSource).toContain('events.filters.end_date');
    });

    it('keeps the filters in the address by replacing the history entry, never adding one', () => {
        // Back leaves the Explorer; it does not step through every filter tried (FLT-01).
        expect(eventsSource).toContain('writeExplorerQuery(window.location.search, currentQuery()');
        expect(eventsSource).toContain('window.history.replaceState(window.history.state');
        expect(eventsSource).not.toContain('history.pushState');
        expect(eventsSource).toContain('openingExplorerQuery(window.location.search, window.history.state');
    });

    it('says the day chips describe the loaded page, not the whole filter', () => {
        // The chips group `events`, which is one page of results, while the heading
        // beside them counts the whole filter. Two numbers of different scope on one
        // row read as a fault, so the row states its own scope.
        expect(eventsSource).toContain("$_('events.timeline_scope'");
        expect(eventsSource).toContain('data-events-timeline-scope');
    });

    it('does not ask a guest for the owner-only hidden count', () => {
        // A guest is always refused this endpoint and never sees the value, so the
        // request only ever produced a console 403 on every Explorer load.
        const read = eventsSource.slice(eventsSource.indexOf('async function loadHiddenCount(): Promise<void> {'));
        expect(read.slice(0, read.indexOf('fetchHiddenCount()'))).toContain('if (!authStore.hasOwnerAccess) {');
    });

    it('exposes the day-chip scope and selection to a screen reader, not only to the eye', () => {
        // The scope label is useless to a screen reader unless it names the group,
        // and selection was carried by background colour alone, which section 5
        // forbids and WCAG 1.4.1 fails.
        expect(eventsSource).toContain('id="events-timeline-scope"');
        expect(eventsSource).toContain('aria-labelledby="events-timeline-scope"');
        expect(eventsSource).toMatch(/role="group"/);
        expect(eventsSource).toContain('{@const chosen = selectedTimelineBucket === key}');
        expect(eventsSource).toContain('aria-pressed={chosen}');
    });

    it('draws a day as its name and a plain count, with nothing nested or decorative inside it', () => {
        const chip = eventsSource.slice(eventsSource.indexOf('{#snippet dayChip('), eventsSource.indexOf('{/snippet}', eventsSource.indexOf('{#snippet dayChip(')));
        expect(chip).toContain('<span class="font-normal tabular-nums">{count}</span>');
        expect(chip).not.toContain('<svg');
        expect(chip.match(/rounded-full/g)).toHaveLength(1);
    });
});

it('withdraws stale guest rows and choices before reloading public history', () => {
    expect(eventsSource).toContain('events = [];\n        pageVisits = [];\n        totalCount = 0;\n        otherCount = null;\n        gardenLoadGeneration += 1;\n        gardenItems = null;\n        serverGardenVisits = [];\n        lateGarden = null;\n        loading = true;');
    expect(eventsSource).toContain('void refreshCurrentEventsPage(version);');
    expect(eventsSource).toContain('const filters = await eventMetadataRefresh.load(forceRefresh, explorerFacetOptions(choice, window), () => read.generation === facetGeneration);');
    // Answers read before the visitor's history changed are never shown.
    expect(eventsSource).toContain('eventMetadataRefresh.invalidate();\n        clearEventMetadata();');
});

describe('the listening history and the Explorer', () => {
    it('is opened from the sidebar, so the toolbar holds one audio control, not two with one icon', () => {
        expect(eventsSource).not.toContain('data-explorer-audio-history-link');
        expect(eventsSource).not.toContain("toAppPath('/audio')");
        expect(sidebarSource).toMatch(/path: '\/audio', label: \$_\('nav\.audio_history'[^\n]*available: audioHistoryAvailable/);
        expect(sidebarSource).toMatch(/audioHistoryAvailable = \$derived\([\s\S]*?authStore\.canViewAudio/);
    });

    it('offers heard calls only where they can be mixed into grouped bird visits', () => {
        expect(eventsSource).toMatch(/heardWanted = \$derived\(audioHistoryAvailable && explorerHeardStore\.enabled/);
        expect(eventsSource).toContain('const heardToggleAvailable = $derived(audioHistoryAvailable && groupVisits && !selectionMode && !gardenOnly);');
        expect(eventsSource).toContain('data-explorer-heard-toggle');
    });
});

describe('the Explorer list on a large display', () => {
    it('fills the page width like the rest of the app instead of a capped column', () => {
        const list = eventsSource.match(/<div class="([^"]*)" data-explorer-list>/)?.[1] ?? '';
        expect(list).not.toMatch(/max-w-/);
    });
});
