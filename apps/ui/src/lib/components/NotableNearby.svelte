<script lang="ts">
    import { _ } from 'svelte-i18n';
    import { onDestroy } from 'svelte';
    import { fetchEbirdNotable, type EbirdNotableResult, type EbirdObservation } from '../api';
    import { formatDateTime } from '../utils/datetime';
    import StateBlock from './ui/StateBlock.svelte';
    import { groupNotableObservations } from '../utils/notable-grouping';
    import { getErrorMessage } from '../utils/error-handling';
    import { logger } from '../utils/logger';
    import { rereadWhenNamesChange } from '../i18n/api-language.svelte';
    import { authStore } from '../stores/auth.svelte';
    import { settingsStore } from '../stores/settings.svelte';
    import { publicSettingsStore } from '../stores/public_settings.svelte';
    import { formatDistance, resolveWeatherUnitSystem } from '../utils/weather-units';

    interface Props {
        canConfigure?: boolean;
        refreshKey?: number;
        onconfigure?: () => void;
        onselectspecies?: (species: string, ebirdSpeciesCode?: string, notableObservations?: EbirdObservation[]) => void;
    }

    let { canConfigure = false, refreshKey = 0, onconfigure, onselectspecies }: Props = $props();

    let result = $state<EbirdNotableResult | null>(null);
    let groups = $derived(result ? groupNotableObservations(result.results) : []);
    let loading = $state(false);
    let loaded = $state(false);
    let error = $state<string | null>(null);
    let requestVersion = 0;

    const ebirdEnabled = $derived(
        settingsStore.settings?.ebird_enabled ?? authStore.ebirdEnabled ?? false
    );
    const enrichmentMode = $derived(
        settingsStore.settings?.enrichment_mode ?? authStore.enrichmentMode ?? 'per_enrichment'
    );
    const raritySource = $derived(
        enrichmentMode === 'single'
            ? (settingsStore.settings?.enrichment_single_provider ?? authStore.enrichmentSingleProvider ?? 'wikipedia')
            : (settingsStore.settings?.enrichment_rarity_source ?? authStore.enrichmentRaritySource ?? 'disabled')
    );
    const sourceEnabled = $derived(ebirdEnabled && raritySource === 'ebird');
    const radius = $derived(
        settingsStore.settings?.ebird_default_radius_km ?? authStore.ebirdDefaultRadiusKm ?? 25
    );
    const daysBack = $derived(
        settingsStore.settings?.ebird_default_days_back ?? publicSettingsStore.settings?.ebird_default_days_back ?? 14
    );
    const weatherUnitSystem = $derived(
        resolveWeatherUnitSystem(
            settingsStore.settings?.location_weather_unit_system ?? authStore.locationWeatherUnitSystem,
            settingsStore.settings?.location_temperature_unit ?? authStore.locationTemperatureUnit
        )
    );
    const radiusLabel = $derived(
        formatDistance(radius, weatherUnitSystem, {
            metric: $_('common.unit_km', { default: 'km' }),
            imperial: $_('common.unit_mi', { default: 'mi' })
        })
    );

    async function loadNotableNearby(distKm: number, daysBack: number): Promise<void> {
        const version = ++requestVersion;
        loading = true;
        loaded = false;
        error = null;
        result = null;
        try {
            const response = await fetchEbirdNotable({ distKm, daysBack });
            if (version !== requestVersion) return;
            if (response.status === 'error') {
                error = response.message || $_('dashboard.notable_nearby.error');
                return;
            }
            result = response;
        } catch (cause) {
            if (version !== requestVersion) return;
            error = getErrorMessage(cause) || $_('dashboard.notable_nearby.error');
        } finally {
            if (version === requestVersion) {
                loading = false;
                loaded = true;
            }
        }
    }

    /**
     * The same reports with the names they go by now. What is on screen stays until they answer, and
     * stays if they cannot be read: only the names could have changed.
     */
    async function readNamesAgain(): Promise<void> {
        if (!sourceEnabled || !result) return;
        const version = requestVersion;
        try {
            const response = await fetchEbirdNotable({ distKm: radius, daysBack });
            if (version === requestVersion && response.status !== 'error') result = response;
        } catch (cause) {
            logger.warn('notable_nearby_names_failed', { error: cause });
        }
    }

    rereadWhenNamesChange(() => { void readNamesAgain(); });

    $effect(() => {
        // A dashboard refresh changes this key even when the search settings stay the same.
        refreshKey;
        if (!sourceEnabled) {
            requestVersion += 1;
            result = null;
            loading = false;
            loaded = false;
            error = null;
            return;
        }
        const searchRadius = radius;
        const searchDays = daysBack;
        void loadNotableNearby(searchRadius, searchDays);
    });

    onDestroy(() => {
        requestVersion += 1;
    });
</script>

<section
    class="panel space-y-4"
    data-dashboard-notable-nearby
    aria-labelledby="dashboard-notable-nearby-title"
>
    <header class="flex flex-wrap items-start justify-between gap-2">
        <div>
            <h2 id="dashboard-notable-nearby-title" class="font-display text-xl font-bold text-strong">
                {$_('dashboard.notable_nearby.title')}
            </h2>
            <p class="text-sm text-muted">
                {$_('dashboard.notable_nearby.subtitle')}
            </p>
        </div>
        {#if sourceEnabled}
            <span class="shrink-0 rounded-full border border-line px-2.5 py-1 text-xs font-semibold tabular-nums text-muted">
                {$_('dashboard.notable_nearby.scope', { values: { distance: radiusLabel, days: daysBack } })}
            </span>
        {/if}
    </header>

    {#if !sourceEnabled}
        <!-- One quiet line with its reason and the way to switch it on, not a second box in the panel. -->
        <StateBlock
            variant="inline"
            state="off"
            cause={$_('dashboard.notable_nearby.unavailable')}
            action={canConfigure ? { label: $_('dashboard.notable_nearby.configure'), onclick: () => onconfigure?.() } : undefined}
            data-notable-unavailable
        />
    {:else if loading || !loaded}
        <div class="grid gap-2 sm:grid-cols-2" aria-label={$_('common.loading')}>
            {#each [1, 2] as item (item)}
                <div class="h-20 animate-pulse rounded-xl bg-surface-raised motion-reduce:animate-none"></div>
            {/each}
        </div>
    {:else if error}
        <StateBlock
            variant="inline"
            state="failed"
            cause={error}
            action={{ label: $_('dashboard.notable_nearby.retry'), onclick: () => void loadNotableNearby(radius, daysBack) }}
        />
    {:else if result && result.results.length === 0}
        <StateBlock
            variant="inline"
            state="empty"
            cause={$_('dashboard.notable_nearby.empty', { values: { distance: radiusLabel, days: daysBack } })}
        >
            <p class="text-xs text-muted">{$_('dashboard.notable_nearby.empty_hint')}</p>
        </StateBlock>
    {:else if result}
        <!-- One sighting in a two-column grid leaves half a row empty, which
             reads as something that failed to load rather than as the answer.
             Two or more still pair up. -->
        <ul class="grid gap-2 {groups.length > 1 ? 'sm:grid-cols-2 xl:grid-cols-1' : ''}">
            {#each groups.slice(0, 4) as group (group.key)}
                {@const observation = group.latest}
                {@const observationName = observation.common_name || observation.scientific_name || ''}
                <li class="min-w-0">
                    <!-- The whole sighting is the control: it opens the same
                         species card the rest of the dashboard uses. -->
                    <button
                        type="button"
                        disabled={!onselectspecies || !observationName}
                        onclick={() => observationName && onselectspecies?.(observationName, observation.species_code ?? undefined, group.observations)}
                        aria-label={$_('dashboard.notable_nearby.open_species', { values: { species: observationName || $_('common.unknown_species') } })}
                        class="flex min-h-11 w-full min-w-0 cursor-pointer items-center gap-3 rounded-xl p-2 text-left transition-colors hover:bg-surface-raised focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus disabled:cursor-default disabled:hover:bg-transparent"
                    >
                    {#if group.thumbnail_url}
                        <img
                            src={group.thumbnail_url}
                            alt=""
                            width="48"
                            height="48"
                            loading="lazy"
                            class="h-12 w-12 shrink-0 rounded-lg object-cover"
                        />
                    {:else}
                        <span class="flex h-12 w-12 shrink-0 items-center justify-center rounded-lg bg-surface-raised text-muted" aria-hidden="true">
                            <svg class="h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
                                <path stroke-linecap="round" stroke-linejoin="round" d="M5 19c5.5 0 10-4.5 10-10V5l4 4-4 4M5 5v14" />
                            </svg>
                        </span>
                    {/if}
                    <div class="min-w-0">
                        <p class="flex min-w-0 items-center gap-2 text-base font-semibold text-strong">
                            <span class="truncate">{observation.common_name || observation.scientific_name || $_('common.unknown_species')}</span>
                            {#if group.reports > 1}
                                <!-- Four people saw it is the news; one card says so instead of four saying nothing. -->
                                <span class="shrink-0 rounded-full border border-line px-2 py-px text-xs font-semibold tabular-nums text-muted">
                                    {$_('dashboard.notable_nearby.reports', { values: { count: group.reports }, default: '{count, plural, one {# report} other {# reports}}' })}
                                </span>
                            {/if}
                        </p>
                        {#if observation.common_name && observation.scientific_name}
                            <p class="truncate text-xs italic text-muted">{observation.scientific_name}</p>
                        {/if}
                        <p class="truncate text-xs text-muted">
                            {group.placeCount > 1
                                ? $_('dashboard.notable_nearby.places', { values: { count: group.placeCount }, default: '{count, plural, one {# place} other {# places}}' })
                                : observation.location_name || group.locations[0] || '—'} · {observation.observed_at ? formatDateTime(observation.observed_at) : '—'}
                        </p>
                    </div>
                    </button>
                </li>
            {/each}
        </ul>
    {/if}
</section>
