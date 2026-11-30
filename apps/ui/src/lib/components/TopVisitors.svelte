<script lang="ts">
    import type { DeskWindowKind } from '../utils/desk-window';
    import { _ } from 'svelte-i18n';
    import { untrack } from 'svelte';
    import { apiLanguage } from '../i18n/api-language.svelte';
    import {
        fetchSpeciesInfo,
        type DailySpeciesSummary,
        type SpeciesInfo
    } from '../api';
    import { birdNames } from '../naming';
    import { authStore } from '../stores/auth.svelte';
    import { settingsStore } from '../stores/settings.svelte';
    import { pictureInLanguage } from '../utils/species-picture-cache';

    interface Props {
        species: DailySpeciesSummary[];
        onSpeciesClick?: (speciesFilter: string) => void;
        /** The Dashboard's window, which the species were counted over. */
        windowKind?: DeskWindowKind;
    }

    let { species, onSpeciesClick, windowKind = 'rolling' }: Props = $props();

    let speciesInfoCache = $state<Record<string, SpeciesInfo>>({});
    let speciesInfoPending = $state<Record<string, boolean>>({});
    // Keyed by the language the server is asked in, so an answer is filed under the one it is in.
    const speciesInfoLocale = $derived(apiLanguage.current ?? 'en');

    function speciesInfoKey(name: string): string {
        return `${speciesInfoLocale}:${name}`;
    }

    // Pictures follow the words on screen, and one held in the language just left stands in until its
    // new one arrives, so a change of language never blanks them.
    const shownLocale = $derived(apiLanguage.shown ?? 'en');

    function cachedSpeciesThumb(name?: string | null): string | null {
        if (!name) return null;
        return pictureInLanguage(speciesInfoCache, name, shownLocale)?.thumbnail_url ?? null;
    }

    async function loadSpeciesInfo(name: string) {
        const key = speciesInfoKey(name);
        if (!name || name === 'Unknown Bird' || speciesInfoCache[key] || speciesInfoPending[key]) {
            return;
        }
        speciesInfoPending = { ...speciesInfoPending, [key]: true };
        try {
            const info = await fetchSpeciesInfo(name);
            speciesInfoCache = { ...speciesInfoCache, [key]: info };
        } catch {
            // Species enrichment is optional; use the neutral bird mark when unavailable.
        } finally {
            const { [key]: _discarded, ...rest } = speciesInfoPending;
            speciesInfoPending = rest;
        }
    }

    let processedSpecies = $derived.by(() => {
        if (!species) return [];
        const showCommon = settingsStore.settings?.display_common_names ?? authStore.displayCommonNames ?? true;
        const preferSci = settingsStore.settings?.scientific_name_primary ?? authStore.scientificNamePrimary ?? false;

        // The API once returned the same species twice when catalogue identity
        // was patchy across its rows, and a duplicate key here took the whole
        // lower dashboard down. Merge duplicates instead of trusting the list.
        const merged = new Map<string, (typeof species)[number]>();
        for (const item of species) {
            const key = (item.species ?? '').trim().toLowerCase();
            const existing = merged.get(key);
            if (existing) {
                merged.set(key, {
                    ...existing,
                    count: existing.count + item.count,
                    visit_count: (existing.visit_count ?? 0) + (item.visit_count ?? 0)
                });
            } else {
                merged.set(key, item);
            }
        }

        return [...merged.values()]
            .sort((left, right) => (right.visit_count ?? 0) - (left.visit_count ?? 0) || right.count - left.count)
            .slice(0, 5)
            .map((item) => {
                const naming = $birdNames(item, showCommon, preferSci);
                return {
                    ...item,
                    displayName: naming.primary,
                    subName: naming.secondary
                };
            });
    });

    // Asked for when the list or the language changes, not when a lookup settles: a failed one is not
    // asked again in a loop. A new language's pictures are asked for while its names are read, so
    // they are there when its words are shown.
    $effect(() => {
        const shown = processedSpecies;
        void speciesInfoLocale;
        untrack(() => {
            for (const item of shown) void loadSpeciesInfo(item.species);
        });
    });
</script>

<section class="panel space-y-4" aria-labelledby="dashboard-visitors-title">
    <div>
        <h2 id="dashboard-visitors-title" class="flex items-center gap-2 font-display text-xl font-bold text-strong">
            <svg class="h-5 w-5 text-accent-ink" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M20.24 4.24a6 6 0 0 0-8.49 0L5 11v9h9l6.24-6.24a6 6 0 0 0 0-8.49ZM16 8 2 22M17.5 15H9" /></svg>
            {$_('dashboard.top_visitors_title')}
        </h2>
        <p class="mt-0.5 text-sm text-muted">{windowKind === 'today' ? $_('dashboard.day_bar.window_today', { default: 'Today' }) : $_('dashboard.day_bar.window', { default: 'Last 24 hours' })}</p>
    </div>

    {#if processedSpecies.length > 0}
        <ol class="divide-y divide-line">
            {#each processedSpecies as item, index (item.species)}
                <li>
                    <button
                        type="button"
                        onclick={() => onSpeciesClick?.(item.taxa_id ? `taxa:${item.taxa_id}` : item.species)}
                        class="group flex min-h-12 w-full flex-wrap items-center gap-x-3 gap-y-1 py-2 text-left focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus"
                    >
                        <span class="w-4 shrink-0 text-xs tabular-nums text-muted" aria-hidden="true">{index + 1}</span>
                        <span
                            data-dashboard-species-portrait
                            class="flex h-9 w-9 shrink-0 items-center justify-center overflow-hidden rounded-full bg-surface-raised text-muted"
                        >
                            {#if cachedSpeciesThumb(item.species)}
                                <img src={cachedSpeciesThumb(item.species) ?? undefined} alt="" class="h-full w-full object-cover" loading="lazy" />
                            {:else}
                                <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path stroke-linecap="round" stroke-linejoin="round" d="M20.24 4.24a6 6 0 0 0-8.49 0L5 11v9h9l6.24-6.24a6 6 0 0 0 0-8.49ZM16 8 2 22M17.5 15H9" /></svg>
                            {/if}
                        </span>
                        <span class="min-w-0 flex-1">
                            <span class="block wrap-break-word text-sm font-semibold text-strong transition-colors group-hover:text-accent-ink">{item.displayName}</span>
                            {#if item.subName}
                                <span class="block wrap-break-word text-xs italic text-muted">{item.subName}</span>
                            {/if}
                        </span>
                        <span class="ml-auto shrink-0 text-sm tabular-nums text-ink">{$_('dashboard.top_visitors_count', { values: { count: item.visit_count ?? item.count } })}</span>
                    </button>
                </li>
            {/each}
        </ol>
    {:else}
        <p class="text-xs text-muted">{windowKind === 'today' ? $_('dashboard.top_visitors_empty_today', { default: 'No visits yet today.' }) : $_('dashboard.top_visitors_empty_window', { default: 'No visits in the last 24 hours.' })}</p>
    {/if}
</section>
