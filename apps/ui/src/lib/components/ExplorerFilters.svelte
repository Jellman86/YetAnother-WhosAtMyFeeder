<script lang="ts">
    import type { Snippet } from 'svelte';
    import { MediaQuery } from 'svelte/reactivity';
    import FilterSheet from './ui/FilterSheet.svelte';
    import type { EventFilterSpecies, EventFilters } from '../api';
    import { _ } from 'svelte-i18n';
    import { shownExplorerSpecies, sortExplorerSpecies } from '../utils/explorer-species';
    import type { ExplorerSubjects, GardenReview } from '../utils/garden-explorer';
    import { formatCalendarDay } from '../utils/datetime';
    import Disclosure from './ui/Disclosure.svelte';
    import Segmented from './ui/Segmented.svelte';
    import type { ExplorerDatePreset as DatePreset } from '../utils/explorer-query';
    import { savedVisitGapMs } from '../stores/public_settings.svelte';
    import type { ExplorerFacetCounts } from '../utils/explorer-facets';
    import { periodOutlastsHistory } from '../utils/explorer-history';
    import { msUntilNextLocalMidnight } from '../pages/audio-history-window';

    /** A species option, named as the owner names birds: a primary name and, when shown, the other. */
    type ExplorerSpeciesOption = EventFilterSpecies & { display_secondary?: string | null };

    interface Props {
        species: ExplorerSpeciesOption[];
        cameras: string[];
        /** Visits per camera, or null when no measured count describes what the results hold. */
        cameraCounts: Record<string, number> | null;
        filters: EventFilters | null;
        /** Desktop only: the rail folds away and gives its width to the results. */
        collapsed?: boolean;
        oncollapsechange?: (collapsed: boolean) => void;
        datePreset: DatePreset;
        speciesFilter: string;
        /** The group of species chosen in the search, named for its token; empty when none is. */
        taxonLabel?: string;
        cameraFilter: string;
        favoritesOnly: boolean;
        audioConfirmedOnly: boolean;
        multipleSpeciesOnly?: boolean;
        /** Owner-only: records an owner named a species for. */
        ownerConfirmedOnly?: boolean;
        /** The Explorer search, at the head of the rail on a phone; a desktop holds it in the page header. */
        search?: Snippet;
        /** The view switch, beside the Filters button where the page header does not hold it. */
        beside?: Snippet;
        /** Page controls used less often, opened with the filters where the page header does not hold them. */
        controls?: Snippet;
        /** How results are shown: a species' visits, or every capture on its own. */
        groupVisits?: boolean;
        /** Selecting works on captures, so the choice is held while selecting. */
        groupingLocked?: boolean;
        /** Owner-only: hidden detections are soft-deleted, not gone. */
        showHidden: boolean;
        /** Hidden records in all of history: whether the Hidden choice is offered, not its count. */
        hiddenCount: number;
        canSeeHidden: boolean;
        customStartDate: string;
        customEndDate: string;
        /** Owner-only: the days of history kept, 0 for everything; null where it is not the reader's to know. */
        historyDays?: number | null;
        refreshing?: boolean;
        /** Whether the counts beside each choice describe the results on screen. */
        counts?: ExplorerFacetCounts;
        /** The counts are visits rather than captures, as the read they came from counted them. */
        countsVisits?: boolean;
        /** Garden animals are on and readable here: the rail can show them instead of, or beside, birds. */
        gardenAvailable?: boolean;
        /** Owner-only: visitors see confirmed animals, so there is no review state to choose. */
        gardenReviewAvailable?: boolean;
        subjects?: ExplorerSubjects;
        gardenReview?: GardenReview;
        onchange: (next: {
            subjects?: ExplorerSubjects;
            gardenReview?: GardenReview;
            datePreset?: DatePreset;
            speciesFilter?: string;
            taxonFilter?: null;
            cameraFilter?: string;
            favoritesOnly?: boolean;
            audioConfirmedOnly?: boolean;
            multipleSpeciesOnly?: boolean;
            ownerConfirmedOnly?: boolean;
            groupVisits?: boolean;
            showHidden?: boolean;
            customStartDate?: string;
            customEndDate?: string;
        }) => void;
        onclear: () => void;
        onrefresh: () => void;
    }

    let {
        species,
        cameras,
        cameraCounts,
        filters,
        collapsed = false,
        oncollapsechange,
        datePreset,
        speciesFilter,
        taxonLabel = '',
        cameraFilter,
        favoritesOnly,
        audioConfirmedOnly,
        multipleSpeciesOnly = false,
        ownerConfirmedOnly = false,
        search,
        beside,
        controls,
        groupVisits = true,
        groupingLocked = false,
        showHidden,
        hiddenCount,
        canSeeHidden,
        customStartDate,
        customEndDate,
        historyDays = null,
        refreshing = false,
        counts = 'current',
        countsVisits = true,
        gardenAvailable = false,
        gardenReviewAvailable = true,
        subjects = 'birds',
        gardenReview = 'reviewable',
        onchange,
        onclear,
        onrefresh
    }: Props = $props();

    let panelOpen = $state(false);

    // On a desktop with the rail shown, the filters stand beside the results. Anywhere else the
    // Filters button opens them as a modal sheet over the page, the app's dialog pattern: named,
    // portalled, focus held inside, Escape and Close to leave. Tailwind's lg, as the layout uses.
    const wide = new MediaQuery('min-width: 1024px', false);
    const rail = $derived(wide.current && !collapsed);
    const sheetOpen = $derived(panelOpen && !rail);

    function closeSheet(): void {
        panelOpen = false;
    }

    function toggleFilters(event: MouseEvent): void {
        // Safari does not focus a button it clicks; the trap returns focus to whatever held it.
        if (event.currentTarget instanceof HTMLElement) event.currentTarget.focus();
        panelOpen = !panelOpen;
    }

    // Collapsing arrives from the header toolbar. The collapsed desktop shares
    // the phone's Filters button, so the moment the rail folds away the facets
    // close with it - leaving them open would show the facets under a control
    // reading "Show filters". Tracking the previous value keeps the valid
    // collapsed-with-panel-open state, which is what the Filters button opens.
    let previousCollapsed: boolean | null = null;
    $effect(() => {
        const current = collapsed;
        if (previousCollapsed !== null && current && current !== previousCollapsed) {
            panelOpen = false;
        }
        previousCollapsed = current;
    });
    const totals = $derived(filters?.totals ?? null);
    /** A count read aloud with its unit, as the heading beside the list shows it. */
    function spokenCount(count: number): string {
        return countsVisits
            ? $_('visits.total', { values: { count }, default: '{count, plural, one {# visit} other {# visits}}' })
            : $_('events.search.detections', { values: { count }, default: '{count, plural, one {# capture} other {# captures}}' });
    }
    const busy = $derived(counts === 'pending' || counts === 'updating');
    // The note names what the numbers count, or says why none are shown.
    const countNote = $derived(
        counts === 'pending' || counts === 'updating'
            ? $_('events.filters.counting', { default: 'Counting…' })
            : counts === 'unavailable'
              ? ''
              : countsVisits
                ? $_('events.filters.show_visits_short', { default: 'Visits' })
                : $_('events.filters.show_captures_short', { default: 'Captures' })
    );

    const datePresets: DatePreset[] = ['all', '24h', 'today', 'week', 'month', 'custom'];
    const DATE_PRESET_LABELS: Record<DatePreset, { key: string; fallback: string }> = {
        all: { key: 'all_time', fallback: 'All time' },
        '24h': { key: 'last_24_hours', fallback: 'Last 24 hours' },
        today: { key: 'today', fallback: 'Today' },
        week: { key: 'week', fallback: 'Last 7 days' },
        month: { key: 'month', fallback: 'Last 30 days' },
        custom: { key: 'custom', fallback: 'Custom' }
    };
    function datePresetLabel(preset: DatePreset): string {
        const { key, fallback } = DATE_PRESET_LABELS[preset];
        return $_(`events.filters.${key}`, { default: fallback });
    }

    // The duration is named as Settings offers it, so the owner recognises their own choice.
    const HISTORY_DURATION_LABELS: Readonly<Record<number, { key: string; fallback: string }>> = {
        7: { key: 'retention_week', fallback: '1 week' },
        14: { key: 'retention_weeks', fallback: '2 weeks' },
        30: { key: 'retention_month', fallback: '1 month' },
        90: { key: 'retention_months', fallback: '3 months' },
        365: { key: 'retention_year', fallback: '1 year' }
    };
    // A custom range holds one more day after each midnight, so the rail keeps the viewer's day
    // current while it stays open rather than judging the range against the day it was chosen on.
    let viewerToday = $state(new Date());
    $effect(() => {
        void viewerToday;
        const timer = setTimeout(() => { viewerToday = new Date(); }, msUntilNextLocalMidnight(new Date()) + 1000);
        return () => clearTimeout(timer);
    });
    // Clean-up can delete older captures (favourites and each species' newest stay), so a period
    // reaching past the history duration may show fewer results and counts than its name suggests (#1133).
    const historyHint = $derived.by(() => {
        if (historyDays === null || !periodOutlastsHistory(datePreset, { start: customStartDate, end: customEndDate }, historyDays, viewerToday)) return '';
        const named = HISTORY_DURATION_LABELS[historyDays];
        const duration = named
            ? $_(`settings.data.${named.key}`, { default: named.fallback })
            : $_('events.filters.history_days', { values: { days: historyDays }, default: '{days, plural, one {# day} other {# days}}' });
        return $_('events.filters.history_hint', {
            values: { duration },
            default: 'History duration is {duration}, so older days may be incomplete.'
        });
    });

    const speciesLabel = $derived(
        species.find((item) => item.value === speciesFilter)?.display_name ?? speciesFilter
    );

    const gardenOnly = $derived(gardenAvailable && subjects === 'garden');

    // A custom window is named by its dates, so the token says which range is applied.
    const customRangeLabel = $derived.by(() => {
        const start = customStartDate ? formatCalendarDay(customStartDate) : '';
        const end = customEndDate ? formatCalendarDay(customEndDate) : '';
        if (start && end) return $_('events.filters.custom_range', { values: { start, end }, default: '{start} to {end}' });
        if (start) return $_('events.filters.custom_from', { values: { start }, default: 'From {start}' });
        if (end) return $_('events.filters.custom_until', { values: { end }, default: 'Until {end}' });
        return $_('events.filters.custom', { default: 'Custom' });
    });
    // Set once and left: a compact switch, with the chosen option explained beneath it.
    // The switch and its token use one name per option, the name Settings gives Garden animals.
    const subjectOptions = $derived<{ value: ExplorerSubjects; label: string; hint: string }[]>([
        { value: 'birds', label: $_('garden.explorer.subjects_short_birds', { default: 'Birds' }), hint: $_('garden.explorer.subjects_birds_hint', { default: 'Bird visits only.' }) },
        { value: 'all', label: $_('garden.explorer.subjects_short_all', { default: 'Both' }), hint: $_('garden.explorer.subjects_all_hint', { default: 'Garden animals between the bird visits.' }) },
        { value: 'garden', label: $_('garden.explorer.subjects_short_garden', { default: 'Garden animals' }), hint: $_('garden.explorer.subjects_garden_hint', { default: 'Animals from Garden cameras only.' }) }
    ]);
    const showOptions = $derived([
        { grouped: true, short: $_('events.filters.show_visits_short', { default: 'Visits' }), hint: $_('events.filters.show_visits_hint', { values: { seconds: savedVisitGapMs() / 1000 }, default: "One bird's stay: its captures no more than {seconds, plural, one {# second} other {# seconds}} apart." }) },
        { grouped: false, short: $_('events.filters.show_captures_short', { default: 'Captures' }), hint: $_('events.filters.show_captures_hint', { default: 'Every capture on its own.' }) }
    ]);
    const reviewOptions = $derived<{ value: GardenReview; label: string }[]>([
        { value: 'reviewable', label: $_('garden.explorer.review_animals', { default: 'Animals and Needs your call' }) },
        { value: 'pending', label: $_('garden.pending', { default: 'Needs your call' }) },
        { value: 'confirmed', label: $_('garden.confirmed', { default: 'Confirmed animals' }) },
        { value: 'dismissed', label: $_('garden.dismissed', { default: 'Dismissed' }) }
    ]);

    // Every applied filter is a token: visible, and removable where it stands.
    const tokens = $derived.by(() => {
        const applied: { key: string; label: string; clear: () => void }[] = [];
        if (gardenAvailable && subjects !== 'all') {
            applied.push({
                key: 'subjects',
                label: subjectOptions.find((option) => option.value === subjects)?.label ?? subjects,
                clear: () => onchange({ subjects: 'all', gardenReview: 'reviewable' })
            });
        }
        if (gardenOnly && gardenReviewAvailable && gardenReview !== 'reviewable') {
            applied.push({
                key: 'garden-review',
                label: reviewOptions.find((option) => option.value === gardenReview)?.label ?? gardenReview,
                clear: () => onchange({ gardenReview: 'reviewable' })
            });
        }
        if (datePreset !== 'all') {
            applied.push({
                key: 'date',
                label: datePreset === 'custom' ? customRangeLabel : datePresetLabel(datePreset),
                clear: () => onchange({ datePreset: 'all' })
            });
        }
        if (speciesFilter) {
            applied.push({
                key: 'species',
                label: speciesLabel,
                clear: () => onchange({ speciesFilter: '' })
            });
        }
        if (taxonLabel) {
            applied.push({
                key: 'taxon',
                label: taxonLabel,
                clear: () => onchange({ taxonFilter: null })
            });
        }
        if (cameraFilter) {
            applied.push({
                key: 'camera',
                label: cameraFilter,
                clear: () => onchange({ cameraFilter: '' })
            });
        }
        if (favoritesOnly) {
            applied.push({
                key: 'favorites',
                label: $_('events.filters.favorites', { default: 'Favourites' }),
                clear: () => onchange({ favoritesOnly: false })
            });
        }
        if (audioConfirmedOnly) {
            applied.push({
                key: 'audio',
                label: $_('events.filters.audio_matches', { default: 'Audio matches' }),
                clear: () => onchange({ audioConfirmedOnly: false })
            });
        }
        if (multipleSpeciesOnly) applied.push({ key: 'multiple-species', label: $_('visits.multiple_species', { default: 'Multiple bird species' }), clear: () => onchange({ multipleSpeciesOnly: false }) });
        if (ownerConfirmedOnly) applied.push({ key: 'owner-confirmed', label: $_('visits.owner_confirmed', { default: 'Owner confirmed' }), clear: () => onchange({ ownerConfirmedOnly: false }) });
        if (showHidden) {
            applied.push({
                key: 'hidden',
                label: $_('events.filters.hidden', { default: 'Hidden' }),
                clear: () => onchange({ showHidden: false })
            });
        }
        return applied;
    });

    let speciesExpanded = $state(false);
    const shownSpecies = $derived(
        shownExplorerSpecies(sortExplorerSpecies(species), {
            expanded: speciesExpanded,
            selected: speciesFilter
        })
    );
    // A folded section names what is chosen inside it, so a choice is never out of sight.
    const onlyActiveCount = $derived([favoritesOnly, audioConfirmedOnly, multipleSpeciesOnly, ownerConfirmedOnly, showHidden].filter(Boolean).length);

    // One look for every choice: a chosen row is the kit's recessed brand key with a lit check, so it
    // reads by weight and shape as well as tint. Hover is a neutral wash; keyboard focus is a ring.
    const rowClass = 'flex min-h-11 w-full items-center justify-between gap-3 rounded-lg px-2 text-left text-xs transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus';
    const rowChosenClass = 'choice-active hover:bg-accent-soft';
    const rowIdleClass = 'text-ink hover:bg-surface-raised';
</script>

{#snippet chosenEnd(chosen: boolean, count?: number)}
    <!-- Right-aligned, so a choice never shifts its name; the count stays at the end of the line.
         A count read for other filters is never shown as this one's: it waits in a fixed slot. -->
    <span class="flex shrink-0 items-center gap-2">
        {#if chosen}
            <svg class="h-3.5 w-3.5" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true" data-explorer-chosen-mark>
                <path stroke-linecap="round" stroke-linejoin="round" d="m4.5 10.5 3.5 3.5 7.5-8" />
            </svg>
        {/if}
        <!-- One slot width for a number and its placeholder, so a count arriving never rewraps a name. -->
        {#if count !== undefined && (counts === 'current' || counts === 'updating')}
            <!-- While the same filters are read again, the last number stays at full contrast; the list says it is counting. -->
            <span class="min-w-12 text-right tabular-nums font-normal text-muted" data-explorer-facet-slot>
                <span aria-hidden="true" data-explorer-facet-count>{count}</span>
                <span class="sr-only">{spokenCount(count)}</span>
            </span>
        {:else if count !== undefined && counts === 'pending'}
            <span class="inline-flex min-w-12 justify-end" aria-hidden="true" data-explorer-facet-slot>
                <span class="h-3 w-4 rounded-sm bg-line animate-pulse motion-reduce:animate-none" data-explorer-facet-count-pending></span>
            </span>
        {/if}
    </span>
{/snippet}

<section
    class="pb-4 pt-1 {collapsed
        ? ''
        : 'lg:flex lg:h-[calc(100dvh-2rem)] lg:max-h-[calc(100dvh-2rem)] lg:flex-col lg:rounded-2xl lg:border lg:border-line-soft lg:bg-surface lg:p-3'}"
    data-events-filter-bar
>
    <div class="flex shrink-0 flex-wrap items-center gap-2">
        <!-- The toolbar above the list already counts the results; the rail names itself, with Clear all beside it. -->
        <div class="hidden w-full items-center justify-between gap-2 {collapsed ? '' : 'lg:flex'}">
            <h2 class="text-sm font-semibold text-strong">
                {$_('events.filters.title', { default: 'Filters' })}
            </h2>
            {#if tokens.length > 0}
                <button class="btn btn-ghost min-h-11 px-3 py-2 text-xs" onclick={onclear} data-explorer-clear-all>
                    {$_('events.filters.clear_all', { default: 'Clear all' })}
                </button>
            {/if}
        </div>

        {#if search}
            <div class="w-full">{@render search()}</div>
        {/if}

        {#each tokens as token (token.key)}
            <button
                class="inline-flex min-h-11 items-center gap-1.5 rounded-full border border-transparent bg-accent-soft px-3 py-1 text-xs font-semibold text-accent-ink transition-colors hover:border-accent-line focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus"
                onclick={token.clear}
                data-explorer-token
            >
                {token.label}
                <span aria-hidden="true">&times;</span>
                <span class="sr-only">{$_('common.clear', { default: 'Clear' })}</span>
            </button>
        {/each}

        <button
            class="btn min-h-11 px-3 py-2 text-xs {panelOpen
                ? 'border border-accent-line bg-accent-soft text-accent-ink'
                : 'btn-secondary'} {collapsed ? '' : 'lg:hidden'}"
            aria-expanded={panelOpen}
            aria-haspopup="dialog"
            onclick={toggleFilters}
            data-explorer-filter-toggle
        >
            {$_('events.filters.title', { default: 'Filters' })}
        </button>

        {#if tokens.length > 0}
            <!-- Beside the tokens on a phone, or on a collapsed desktop; the rail's header holds it otherwise. -->
            <button class="btn btn-ghost min-h-11 px-3 py-2 text-xs {collapsed ? '' : 'lg:hidden'}" onclick={onclear}>
                {$_('events.filters.clear_all', { default: 'Clear all' })}
            </button>
        {/if}

        {#if beside}
            <div class="ml-auto" data-explorer-beside-filters>{@render beside()}</div>
        {/if}
    </div>

    {#snippet facets()}
            {#if controls}
                <div class="min-w-0 shrink-0" role="group" aria-labelledby="explorer-page-controls-heading">
                    <p id="explorer-page-controls-heading" class="eyebrow">{$_('events.filters.page_controls', { default: 'View' })}</p>
                    <div class="mt-2">{@render controls()}</div>
                </div>
            {/if}
            {#if gardenAvailable}
                <!-- Garden animals are stored apart from birds; this chooses which the results hold. -->
                <div class="min-w-0 shrink-0" role="group" aria-labelledby="explorer-visitors-heading" data-explorer-visitors-facet>
                    <p id="explorer-visitors-heading" class="eyebrow">{$_('garden.explorer.visitors', { default: 'Visitors' })}</p>
                    <!-- Three names of unequal length do not share a rail's width evenly in every language
                         and text size, so each option takes a full line. -->
                    <Segmented
                        value={subjects}
                        options={subjectOptions.map((option) => ({ value: option.value, label: option.label }))}
                        onchange={(next) => onchange({ subjects: next, gardenReview: 'reviewable' })}
                        labelledBy="explorer-visitors-heading"
                        describedBy="explorer-visitors-hint"
                        layout="stack"
                        size="sm"
                        optionAttribute="data-explorer-subjects-option"
                        class="mt-2"
                        data-explorer-subjects
                    />
                    <p id="explorer-visitors-hint" class="mt-1.5 px-1 text-2xs leading-snug text-muted">
                        {subjectOptions.find((option) => option.value === subjects)?.hint ?? ''}
                    </p>
                </div>
                {#if gardenOnly && gardenReviewAvailable}
                    <div class="min-w-0 shrink-0" role="group" aria-labelledby="explorer-garden-review-heading" data-explorer-garden-review-facet>
                        <p id="explorer-garden-review-heading" class="eyebrow">{$_('garden.explorer.review_heading', { default: 'Garden status' })}</p>
                        <div class="mt-2 space-y-0.5">
                            {#each reviewOptions as option (option.value)}
                                {@const chosen = gardenReview === option.value}
                                <button
                                    type="button"
                                    class="{rowClass} {chosen ? rowChosenClass : rowIdleClass}"
                                    aria-pressed={chosen}
                                    onclick={() => onchange({ gardenReview: option.value })}
                                    data-explorer-garden-review={option.value}
                                >
                                    <span class="min-w-0">{option.label}</span>
                                    {@render chosenEnd(chosen)}
                                </button>
                            {/each}
                        </div>
                    </div>
                {/if}
            {/if}

            {#if !gardenOnly}
            <!-- How results are shown, not what they are: Clear all leaves it as it is. -->
            <div class="min-w-0 shrink-0" role="group" aria-labelledby="explorer-show-heading" data-explorer-show-facet>
                <p id="explorer-show-heading" class="eyebrow">
                    {$_('events.filters.show', { default: 'Show' })}
                </p>
                <Segmented
                    value={groupingLocked ? null : groupVisits ? 'visits' : 'captures'}
                    options={showOptions.map((option) => ({ value: option.grouped ? 'visits' : 'captures', label: option.short, disabled: groupingLocked }))}
                    onchange={(next) => onchange({ groupVisits: next === 'visits' })}
                    labelledBy="explorer-show-heading"
                    describedBy="explorer-show-hint"
                    size="sm"
                    optionAttribute="data-explorer-show"
                    class="mt-2"
                />
                <p id="explorer-show-hint" class="mt-1.5 px-1 text-2xs leading-snug text-muted">
                    {groupingLocked
                        ? $_('events.filters.show_locked', { default: 'Selecting works on individual captures.' })
                        : (showOptions.find((option) => option.grouped === groupVisits)?.hint ?? '')}
                </p>
            </div>
            {/if}

            <!-- The window is the filter most often changed, so it is never folded away. -->
            <div class="min-w-0 shrink-0" role="group" aria-labelledby="explorer-when-heading" data-explorer-date-facet>
                <p id="explorer-when-heading" class="eyebrow">{$_('events.filters.when', { default: 'When' })}</p>
                <Segmented
                    value={datePreset}
                    options={datePresets.map((preset) => ({ value: preset, label: datePresetLabel(preset) }))}
                    onchange={(next) => onchange({ datePreset: next })}
                    labelledBy="explorer-when-heading"
                    describedBy={historyHint ? 'explorer-history-hint' : undefined}
                    layout="wrap"
                    size="sm"
                    class="mt-2"
                />

                {#if datePreset === 'custom'}
                    <div class="mt-2 grid grid-cols-2 gap-2">
                        <label class="block min-w-0">
                            <span class="mb-1 block px-1 text-2xs font-semibold text-muted">{$_('events.filters.start_date', { default: 'From' })}</span>
                            <input
                                class="input-base input-focus-inset text-xs"
                                type="date"
                                value={customStartDate}
                                max={customEndDate || undefined}
                                aria-describedby={historyHint ? 'explorer-history-hint' : undefined}
                                onchange={(event) =>
                                    onchange({ customStartDate: (event.currentTarget as HTMLInputElement).value })}
                            />
                        </label>
                        <label class="block min-w-0">
                            <span class="mb-1 block px-1 text-2xs font-semibold text-muted">{$_('events.filters.end_date', { default: 'To' })}</span>
                            <input
                                class="input-base input-focus-inset text-xs"
                                type="date"
                                value={customEndDate}
                                min={customStartDate || undefined}
                                onchange={(event) =>
                                    onchange({ customEndDate: (event.currentTarget as HTMLInputElement).value })}
                            />
                        </label>
                    </div>
                {/if}
                {#if historyHint}
                    <p id="explorer-history-hint" class="mt-1.5 px-1 text-2xs leading-snug text-muted" data-explorer-history-hint>{historyHint}</p>
                {/if}
            </div>

            {#if !gardenOnly}
            <div class="min-w-0 shrink-0" data-explorer-species-facet>
                <!-- The numbers count what the Show choice above shows, so the list names that unit. -->
                <div class="flex items-baseline justify-between gap-2">
                    <p class="eyebrow">
                        {$_('events.filters.all_species')}
                    </p>
                    <p class="text-2xs text-muted" data-explorer-facet-unit>{countNote}</p>
                </div>
                <!-- Always present, so a failure is announced when it happens rather than only seen. -->
                <p role="status" class="px-1 text-2xs leading-4 text-muted {counts === 'unavailable' ? 'mt-1' : ''}" data-explorer-facet-counts-unavailable>
                    {#if counts === 'unavailable'}
                        {$_('events.filters.counts_unavailable', { default: 'The counts for these filters could not be read. Refresh options tries again.' })}
                    {/if}
                </p>
                <!-- One scrolling rail: the list grows in place rather than scrolling inside it. -->
                <div id="explorer-species-list" class="mt-2 space-y-0.5" aria-busy={busy} data-explorer-species-list>
                    {#each shownSpecies.items as item (item.value)}
                        {@const chosen = speciesFilter === item.value}
                        <button
                            type="button"
                            class="{rowClass} {chosen ? rowChosenClass : rowIdleClass}"
                            aria-pressed={chosen}
                            onclick={() => onchange({ speciesFilter: chosen ? '' : item.value })}
                        >
                            <span class="min-w-0 py-1.5 leading-4">
                                <span class="block wrap-anywhere">{item.display_name}</span>
                                {#if item.display_secondary}
                                    <span class="block text-2xs font-normal italic text-muted wrap-anywhere">{item.display_secondary}</span>
                                {/if}
                            </span>
                            {@render chosenEnd(chosen, item.count ?? 0)}
                        </button>
                    {:else}
                        <!-- Said only once a read has found none: before then the list is still counting, or failed. -->
                        {#if counts === 'current' || counts === 'updating'}
                            <p class="px-2 py-2 text-xs text-muted" data-explorer-no-species>
                                {$_('events.filters.no_species', { default: 'No species recorded yet.' })}
                            </p>
                        {/if}
                    {/each}
                </div>
                {#if shownSpecies.more > 0 || speciesExpanded}
                    <button
                        type="button"
                        class="mt-1 inline-flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-xs font-semibold text-accent-ink transition-colors hover:text-accent-ink focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus"
                        aria-expanded={speciesExpanded}
                        aria-controls="explorer-species-list"
                        onclick={() => (speciesExpanded = !speciesExpanded)}
                        data-explorer-species-more
                    >
                        {speciesExpanded
                            ? $_('events.filters.show_fewer_species', { default: 'Show fewer' })
                            : $_('events.filters.show_all_species', { default: '{count, plural, one {Show # species} other {Show all # species}}', values: { count: species.length } })}
                    </button>
                {/if}
            </div>

            {/if}

            <!-- With no camera to offer (a visitor not shown camera names), the section would open on nothing. -->
            {#if cameras.length > 0}
            <Disclosure
                label={$_('events.filters.cameras', { default: 'Cameras' })}
                note={cameraFilter || undefined}
                class="shrink-0 border-t border-line-soft pt-1"
                data-explorer-camera-facet
            >
                <div class="space-y-0.5" aria-busy={cameraCounts !== null && busy}>
                    {#each cameras as camera (camera)}
                        {@const chosen = cameraFilter === camera}
                        <button
                            type="button"
                            class="{rowClass} {chosen ? rowChosenClass : rowIdleClass}"
                            aria-pressed={chosen}
                            onclick={() => onchange({ cameraFilter: chosen ? '' : camera })}
                        >
                            <span class="min-w-0 wrap-break-word">{camera}</span>
                            {@render chosenEnd(chosen, cameraCounts ? (cameraCounts[camera] ?? 0) : undefined)}
                        </button>
                    {/each}
                </div>
            </Disclosure>
            {/if}

            {#if !gardenOnly}
            <Disclosure
                label={$_('events.filters.only', { default: 'Only' })}
                note={onlyActiveCount > 0 ? $_('events.filters.only_active', { default: '{count} on', values: { count: onlyActiveCount } }) : undefined}
                class="shrink-0 border-t border-line-soft pt-1"
                data-explorer-only-facet
            >
                <div class="space-y-1" aria-busy={busy}>
                    {#if canSeeHidden}
                        <button
                            type="button"
                            class="{rowClass} {multipleSpeciesOnly ? rowChosenClass : rowIdleClass}"
                            aria-pressed={multipleSpeciesOnly}
                            aria-describedby="explorer-multiple-species-hint"
                            onclick={() => onchange({ multipleSpeciesOnly: !multipleSpeciesOnly })}
                            data-explorer-multiple-species-facet
                        >
                            <span>{$_('visits.multiple_species', { default: 'Multiple bird species' })}</span>
                            {@render chosenEnd(multipleSpeciesOnly)}
                        </button>
                        <p id="explorer-multiple-species-hint" class="px-2 text-2xs leading-4 text-muted">{$_('visits.multiple_species_hint', { default: 'Two or more named species in one analyzed capture.' })}</p>

                        <button
                            type="button"
                            class="{rowClass} {ownerConfirmedOnly ? rowChosenClass : rowIdleClass}"
                            aria-pressed={ownerConfirmedOnly}
                            aria-describedby="explorer-owner-confirmed-hint"
                            onclick={() => onchange({ ownerConfirmedOnly: !ownerConfirmedOnly })}
                            data-explorer-owner-confirmed-facet
                        >
                            <span>{$_('visits.owner_confirmed', { default: 'Owner confirmed' })}</span>
                            {@render chosenEnd(ownerConfirmedOnly)}
                        </button>
                        <p id="explorer-owner-confirmed-hint" class="px-2 text-2xs leading-4 text-muted">{$_('visits.owner_confirmed_filter_hint', { default: 'An owner named the species. A visit counts when one of its captures was named.' })}</p>
                    {/if}

                    <button
                        type="button"
                        class="{rowClass} {favoritesOnly ? rowChosenClass : rowIdleClass}"
                        aria-pressed={favoritesOnly}
                        onclick={() => onchange({ favoritesOnly: !favoritesOnly })}
                    >
                        <span>{$_('events.filters.favorites', { default: 'Favourites' })}</span>
                        {@render chosenEnd(favoritesOnly, totals?.favorites ?? 0)}
                    </button>
                    <button
                        type="button"
                        class="{rowClass} {audioConfirmedOnly ? rowChosenClass : rowIdleClass}"
                        aria-pressed={audioConfirmedOnly}
                        onclick={() => onchange({ audioConfirmedOnly: !audioConfirmedOnly })}
                    >
                        <span>{$_('events.filters.audio_matches', { default: 'Audio matches' })}</span>
                        {@render chosenEnd(audioConfirmedOnly, totals?.audio_matched ?? 0)}
                    </button>

                    {#if canSeeHidden && (hiddenCount > 0 || showHidden)}
                        <button
                            type="button"
                            class="{rowClass} {showHidden ? rowChosenClass : rowIdleClass}"
                            aria-pressed={showHidden}
                            onclick={() => onchange({ showHidden: !showHidden })}
                            data-explorer-hidden-facet
                        >
                            <span>{$_('events.filters.hidden', { default: 'Hidden' })}</span>
                            {@render chosenEnd(showHidden, totals?.hidden ?? 0)}
                        </button>
                    {/if}
                </div>
            </Disclosure>
            {/if}

            <!-- Options are counted when the page loads; this re-reads them, it changes no filter. -->
            <button
                type="button"
                class="mt-auto inline-flex min-h-11 shrink-0 items-center gap-1.5 self-start rounded-lg text-xs font-semibold text-muted transition-colors hover:text-strong focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus disabled:opacity-50"
                disabled={refreshing}
                onclick={onrefresh}
            >
                <svg class="h-3.5 w-3.5 {refreshing ? 'animate-spin motion-reduce:animate-none' : ''}" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M16 10a6 6 0 1 1-1.8-4.3M16 4v3.5h-3.5" /></svg>
                {refreshing
                    ? $_('events.filters.refreshing_options', { default: 'Refreshing options' })
                    : $_('events.filters.refresh_options', { default: 'Refresh options' })}
            </button>
    {/snippet}

    <!-- The rail's list is positioned so it, not the sticky rail, holds each count's absolutely positioned
         spoken words: otherwise they escape the scrolling list, hang below the rail and stretch the page
         past its footer (#1228). -->
    {#if rail}
        <div
            id="explorer-facets"
            class="relative mt-2 flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto overscroll-contain"
            data-explorer-facets
        >
            {@render facets()}
        </div>
    {:else if sheetOpen}
        <FilterSheet
            title={$_('events.filters.title', { default: 'Filters' })}
            id="explorer-facets"
            onclose={closeSheet}
            closeData={{ 'data-explorer-sheet-close': true }}
            data-explorer-filter-sheet
        >
            <div class="flex min-h-0 flex-1 flex-col gap-3" data-explorer-facets>
                {@render facets()}
            </div>
        </FilterSheet>
    {/if}
</section>
