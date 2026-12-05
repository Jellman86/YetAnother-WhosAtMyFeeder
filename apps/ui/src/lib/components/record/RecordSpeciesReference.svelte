<script lang="ts">
    import { onDestroy, tick } from 'svelte';
    import { _, locale } from 'svelte-i18n';
    import { fetchEbirdNearby, fetchSpeciesInfo, type EbirdNearbyResult, type EbirdObservation, type SpeciesInfo } from '../../api';
    import { authStore } from '../../stores/auth.svelte';
    import { publicSettingsStore } from '../../stores/public_settings.svelte';
    import { settingsStore } from '../../stores/settings.svelte';
    import { formatDateTime } from '../../utils/datetime';
    import { getErrorMessage } from '../../utils/error-handling';
    import { summaryInAnotherLanguage } from '../../utils/summary-language';
    import { formatDistance, type WeatherUnitSystem } from '../../utils/weather-units';
    import Map from '../Map.svelte';
    import StatusChip from '../ui/StatusChip.svelte';
    import { ebirdSightingStatus, ebirdStatusLabel } from '../../utils/ebird-sighting-status';
    import { ebirdReportTaxonName, shouldShowEbirdReportTaxa } from '../../utils/ebird-sighting-taxon';
    import {
        countKnownEbirdPlaces,
        countKnownNotableEbirdSightings,
        ebirdChecklistUrl,
        ebirdMapPopupNotableLine,
        ebirdObservationRowKey,
        formatEbirdBirdCount,
        formatEbirdGroupCountLabel,
        formatEbirdNotableCount,
        formatEbirdNotableLabel,
        mergeAndGroupEbirdSightings,
        type EbirdLocationGroup
    } from '../../utils/ebird-sightings';
    import { toAppPath } from '../../app/url-base';
    import { settingsPartPath } from '../../settings/settings-route';

    /**
     * What the record can say about the species beyond this sighting: a few lines to recognise it by,
     * with a link for the rest, and eBird's recent sightings nearby when a provider is chosen. Each is
     * fetched once per species and provider choice.
     */
    type Props = {
        speciesName: string;
        scientificName?: string | null;
        primaryName: string;
        unitSystem: WeatherUnitSystem;
        /** Optional notable seed observations when known; omitted leaves notable status unclaimed. */
        ebirdNotableObservations?: EbirdObservation[] | null;
        /** The fetched summary, for the reference photograph beside the identification. */
        info?: SpeciesInfo | null;
    };

    let {
        speciesName,
        scientificName,
        primaryName,
        unitSystem,
        ebirdNotableObservations = null,
        info = $bindable(null)
    }: Props = $props();

    const mode = $derived(settingsStore.settings?.enrichment_mode ?? authStore.enrichmentMode ?? 'per_enrichment');
    const singleProvider = $derived(settingsStore.settings?.enrichment_single_provider ?? authStore.enrichmentSingleProvider ?? 'wikipedia');
    const summaryProvider = $derived(mode === 'single' ? singleProvider : (settingsStore.settings?.enrichment_summary_source ?? authStore.enrichmentSummarySource ?? 'wikipedia'));
    const sightingsProvider = $derived(mode === 'single' ? singleProvider : (settingsStore.settings?.enrichment_sightings_source ?? authStore.enrichmentSightingsSource ?? 'disabled'));
    const seasonalityProvider = $derived(mode === 'single' ? singleProvider : (settingsStore.settings?.enrichment_seasonality_source ?? authStore.enrichmentSeasonalitySource ?? 'disabled'));
    const ebirdEnabled = $derived(settingsStore.settings?.ebird_enabled ?? authStore.ebirdEnabled ?? false);
    const ebirdRadius = $derived(settingsStore.settings?.ebird_default_radius_km ?? authStore.ebirdDefaultRadiusKm ?? 25);
    const ebirdDaysBack = $derived(settingsStore.settings?.ebird_default_days_back ?? publicSettingsStore.settings?.ebird_default_days_back ?? 14);
    const showSightings = $derived(sightingsProvider === 'ebird' || seasonalityProvider === 'ebird');
    const radiusLabel = $derived(formatDistance(ebirdRadius, unitSystem, { metric: $_('common.unit_km', { default: 'km' }), imperial: $_('common.unit_mi', { default: 'mi' }) }));

    const showCommon = $derived(settingsStore.settings?.display_common_names ?? authStore.displayCommonNames ?? true);
    const preferSci = $derived(settingsStore.settings?.scientific_name_primary ?? authStore.scientificNamePrimary ?? false);
    const userLocation = $derived.by((): [number, number] | null => {
        if (!authStore.canModify) return null;
        const lat = settingsStore.settings?.location_latitude;
        const lng = settingsStore.settings?.location_longitude;
        return typeof lat === 'number' && Number.isFinite(lat) && typeof lng === 'number' && Number.isFinite(lng)
            ? [lat, lng]
            : null;
    });

    const INITIAL_LOCATIONS = 5;
    let infoLoading = $state(false);
    let infoError = $state<string | null>(null);
    let sightings = $state.raw<EbirdNearbyResult | null>(null);
    let sightingsLoading = $state(false);
    let sightingsError = $state<string | null>(null);
    let showAllLocations = $state(false);
    let expandedLocations = $state<Record<string, boolean>>({});
    let sightingsListElement = $state<HTMLElement | null>(null);
    const locationGroups = $derived(mergeAndGroupEbirdSightings(sightings?.results, ebirdNotableObservations));
    const allSightings = $derived(locationGroups.flatMap((group) => group.checklists));
    const totalReports = $derived(allSightings.length);
    const notableCount = $derived(countKnownNotableEbirdSightings(locationGroups));
    const placeCount = $derived(countKnownEbirdPlaces(locationGroups));
    const visibleGroups = $derived(
        showAllLocations ? locationGroups : locationGroups.slice(0, INITIAL_LOCATIONS)
    );
    const visibleSightings = $derived(
        visibleGroups.flatMap((group) =>
            expandedLocations[group.key] ? group.checklists : [group.latest]
        )
    );
    const locatedGroups = $derived(
        locationGroups.filter(
            (group): group is EbirdLocationGroup<EbirdObservation> & { lat: number; lng: number } =>
                group.lat !== null && group.lng !== null
        )
    );
    const showReportTaxa = $derived(
        shouldShowEbirdReportTaxa(allSightings, {
            searchedCode: sightings?.species_code,
            cardScientificName: scientificName ?? info?.scientific_name ?? null,
            generalFallback: Boolean(sightings?.warning)
        })
    );
    // The note about pending reports belongs only where a shown report is still waiting (#1173).
    const showsPending = $derived(visibleSightings.some((sighting) => ebirdSightingStatus(sighting) === 'pending'));
    let loadedFor: string | null = null;
    let infoRequestVersion = 0;
    let sightingsRequestVersion = 0;

    function toggleLocation(key: string): void {
        expandedLocations = {
            ...expandedLocations,
            [key]: !expandedLocations[key]
        };
    }

    async function toggleShowAllLocations(): Promise<void> {
        const expanding = !showAllLocations;
        showAllLocations = expanding;
        if (expanding) {
            await tick();
            const newlyRevealed = sightingsListElement?.querySelectorAll<HTMLElement>(':scope > li')[INITIAL_LOCATIONS];
            newlyRevealed?.focus();
        }
    }

    async function loadInfo(name: string): Promise<void> {
        const version = ++infoRequestVersion;
        infoLoading = true;
        infoError = null;
        try {
            const fetched = await fetchSpeciesInfo(name);
            if (version !== infoRequestVersion) return;
            info = fetched;
        } catch (e) {
            if (version !== infoRequestVersion) return;
            infoError = getErrorMessage(e) || 'Failed to load species info';
        } finally {
            if (version === infoRequestVersion) {
                infoLoading = false;
            }
        }
    }

    async function loadSightings(name: string, scientific?: string): Promise<void> {
        const version = ++sightingsRequestVersion;
        sightingsLoading = true;
        sightingsError = null;
        try {
            const result = await fetchEbirdNearby(name, scientific);
            if (version !== sightingsRequestVersion) return;
            if (result.status === 'error') {
                sightingsError = result.message || 'Failed to load eBird sightings';
                sightings = null;
            } else {
                sightings = result;
            }
        } catch (e) {
            if (version !== sightingsRequestVersion) return;
            sightingsError = getErrorMessage(e) || 'Failed to load eBird sightings';
        } finally {
            if (version === sightingsRequestVersion) {
                sightingsLoading = false;
            }
        }
    }

    // Fetching is the outside system here: ask again only when the species or a provider choice changes.
    $effect(() => {
        const key = [speciesName, scientificName ?? '', summaryProvider, sightingsProvider, seasonalityProvider, ebirdEnabled, ebirdRadius, ebirdDaysBack].join('|');
        if (key === loadedFor) return;
        loadedFor = key;
        infoRequestVersion += 1;
        sightingsRequestVersion += 1;
        infoLoading = false;
        sightingsLoading = false;
        info = null;
        infoError = null;
        sightings = null;
        sightingsError = null;
        showAllLocations = false;
        expandedLocations = {};
        if (summaryProvider !== 'disabled') void loadInfo(speciesName);
        if (ebirdEnabled && showSightings) void loadSightings(speciesName, scientificName ?? undefined);
    });

    onDestroy(() => {
        infoRequestVersion += 1;
        sightingsRequestVersion += 1;
    });

    const shown = $derived(infoLoading || !!info || !!infoError || showSightings);

    function observedLabel(value?: string | null): string {
        return value ? formatDateTime(value) : '—';
    }
</script>

{#if shown}
    <section data-detection-reference class="space-y-4">
        <h4 class="text-xs font-semibold text-muted">
            {$_('detection.reference_disclosure', { values: { species: primaryName }, default: 'About {species}, and nearby sightings' })}
        </h4>

        {#if summaryProvider !== 'disabled'}
            <!-- A few lines to recognise the bird by, and a link for the rest: the full article
                 belongs at its source, not in the record. -->
            <div data-detection-reference-summary>
                {#if infoLoading}
                    <div class="flex flex-col gap-2" role="status" aria-label={$_('common.loading', { default: 'Loading' })}>
                        <div class="h-3 w-3/4 rounded-sm bg-line motion-safe:animate-pulse"></div>
                        <div class="h-3 w-full rounded-sm bg-line motion-safe:animate-pulse"></div>
                        <div class="h-3 w-5/6 rounded-sm bg-line motion-safe:animate-pulse"></div>
                    </div>
                {:else if infoError}
                    <p class="text-xs text-muted" role="status">{infoError}</p>
                {:else if info}
                    {@const summaryText = info.extract || info.description}
                    {@const summaryUrl = info.summary_source_url || info.wikipedia_url || info.source_url}
                    {@const summaryLabel = info.summary_source || info.source}
                    {@const summaryLanguage = summaryInAnotherLanguage(info, $locale)}
                    {#if summaryText}
                        <!-- Only shortened when the rest can be reached. -->
                        <p class="text-sm leading-relaxed text-ink {summaryUrl ? 'line-clamp-3' : ''}" lang={summaryLanguage?.code} data-detection-reference-text>{summaryText}</p>
                        {#if summaryLanguage}
                            <p class="mt-1 text-xs text-muted" data-reference-summary-language={summaryLanguage.code}>
                                {$_('species_detail.summary_language_note', { default: 'Description from {language} Wikipedia', values: { language: summaryLanguage.name } })}
                            </p>
                        {/if}
                    {:else}
                        <p class="text-xs text-muted">{$_('species_detail.no_info')}</p>
                    {/if}
                    <div class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                        {#if summaryUrl}
                            <a
                                href={summaryUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                class="inline-flex min-h-6 items-center gap-1 rounded-sm font-semibold text-accent-ink underline underline-offset-2 focus-ring"
                                data-detection-reference-link
                            >
                                {summaryLabel
                                    ? $_('detection.reference_read_more_on', { values: { source: summaryLabel }, default: 'Read more on {source}' })
                                    : $_('detection.reference_read_more', { default: 'Read more' })}
                                <svg class="h-3 w-3 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14" />
                                </svg>
                            </a>
                        {:else if summaryLabel}
                            <span>{$_('detection.reference_source', { values: { source: summaryLabel }, default: 'Source: {source}' })}</span>
                        {/if}
                        {#if info.conservation_status}
                            <span>{$_('detection.reference_conservation', { values: { status: info.conservation_status }, default: 'Conservation status: {status}' })}</span>
                        {/if}
                    </div>
                {/if}
            </div>
        {/if}

        {#if showSightings}
            <!-- Rows under one heading, not a card of cards. -->
            <div class="space-y-3" data-detection-reference-sightings>
                <div>
                    <p class="text-xs font-semibold text-strong">{$_('species_detail.recent_sightings')}</p>
                    <p class="text-xs text-muted" data-ebird-nearby-summary>
                        eBird · {radiusLabel} · {ebirdDaysBack}d{#if !sightingsLoading && totalReports > 0}{` · ${$_('dashboard.notable_nearby.reports', { values: { count: totalReports }, default: '{count, plural, one {# report} other {# reports}}' })}`}{#if notableCount !== null && notableCount > 0}{` · ${formatEbirdNotableCount(notableCount, $_)}`}{/if}{#if placeCount > 0}{` · ${$_('dashboard.notable_nearby.places', { values: { count: placeCount }, default: '{count, plural, one {# place} other {# places}}' })}`}{/if}{/if}
                    </p>
                </div>

                {#if !ebirdEnabled}
                    <p class="text-xs text-muted">
                        {$_('detection.ebird_enable_sightings')}
                        <a href={toAppPath(settingsPartPath('networks'))} class="ml-1 inline-flex min-h-6 items-center rounded-sm font-semibold text-accent-ink underline underline-offset-2 focus-ring">{$_('detection.ebird_configure_settings')}</a>
                    </p>
                {:else if sightingsLoading}
                    <div class="space-y-3" role="status" aria-label={$_('common.loading', { default: 'Loading' })}>
                        {#each [1, 2, 3] as row (row)}
                            <div class="flex justify-between gap-4">
                                <div class="h-3 w-2/3 rounded-sm bg-line motion-safe:animate-pulse"></div>
                                <div class="h-3 w-1/4 rounded-sm bg-line motion-safe:animate-pulse"></div>
                            </div>
                        {/each}
                    </div>
                {:else if sightingsError}
                    <p class="text-xs font-semibold text-status-fail" role="status">{sightingsError}</p>
                {:else}
                    {#if sightings?.warning}
                        <p class="text-xs font-medium text-muted" role="status" data-ebird-warning>{sightings.warning}</p>
                    {/if}
                    {#if locationGroups.length === 0}
                        <p class="text-sm text-muted">
                            {$_('detection.ebird_none_nearby')}
                            <span class="block text-xs">{$_('detection.ebird_try_radius')}</span>
                        </p>
                    {:else}
                    {#if locatedGroups.length > 0}
                        <div class="relative z-0 h-48 overflow-hidden rounded-xl border border-line-soft">
                            <Map
                                markers={locatedGroups.map((group) => {
                                    const sighting = group.latest;
                                    const taxon = showReportTaxa ? ebirdReportTaxonName(sighting, showCommon, preferSci) : null;
                                    const checklistHref = ebirdChecklistUrl(sighting.checklist_id);
                                    const notableLine = ebirdMapPopupNotableLine(group, $_);
                                    return {
                                        lat: group.lat,
                                        lng: group.lng,
                                        title: group.locationName || $_('common.unknown_location', { default: 'Unknown Location' }),
                                        popupLines: [
                                            ...(taxon ? [{ text: taxon, dataAttribute: 'data-ebird-report-taxon' }] : []),
                                            observedLabel(sighting.observed_at),
                                            formatEbirdBirdCount(sighting.how_many, $_),
                                            ...(group.checklists.length > 1
                                                ? [
                                                      sighting.is_notable === true && group.notableCount > 0
                                                          ? `${formatEbirdGroupCountLabel(group, $_)} · ${formatEbirdNotableCount(group.notableCount, $_)}`
                                                          : formatEbirdGroupCountLabel(group, $_)
                                                  ]
                                                : []),
                                            ...(notableLine ? [notableLine] : []),
                                            ...[ebirdStatusLabel(ebirdSightingStatus(sighting), $_)].filter((line): line is string => line !== null)
                                        ],
                                        popupLink: checklistHref
                                            ? {
                                                  href: checklistHref,
                                                  label: $_('species_detail.ebird_view_checklist', { default: 'View checklist on eBird' })
                                              }
                                            : null
                                    };
                                })}
                                {userLocation}
                                zoom={10}
                                obfuscate={!authStore.canModify}
                            />
                        </div>
                    {/if}
                    <ul bind:this={sightingsListElement} class="divide-y divide-line-soft border-y border-line-soft">
                        {#each visibleGroups as group (group.key)}
                            {@const sighting = group.latest}
                            {@const status = ebirdSightingStatus(sighting)}
                            {@const statusLabel = ebirdStatusLabel(status, $_)}
                            {@const reportTaxon = showReportTaxa ? ebirdReportTaxonName(sighting, showCommon, preferSci) : null}
                            {@const checklistHref = ebirdChecklistUrl(sighting.checklist_id)}
                            {@const hasMultiple = group.checklists.length > 1}
                            {@const expanded = Boolean(expandedLocations[group.key])}
                            <li tabindex="-1" class="rounded-lg py-2 focus:outline-hidden focus-ring">
                                <div class="flex items-start justify-between gap-3">
                                    <div class="min-w-0">
                                        <p class="text-xs font-semibold text-ink wrap-break-word">{group.locationName || $_('common.unknown_location')}</p>
                                        {#if reportTaxon && (!hasMultiple || !expanded)}
                                            <p class="text-xs font-medium text-ink wrap-break-word" data-ebird-report-taxon>{reportTaxon}</p>
                                        {/if}
                                        <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                                            <p class="text-xs text-muted">
                                                {observedLabel(sighting.observed_at)}{#if status === 'valid' && statusLabel}{` · ${statusLabel}`}{/if}
                                            </p>
                                            {#if sighting.is_notable === true}
                                                <StatusChip tone="info" label={formatEbirdNotableLabel($_)} data-ebird-notable />
                                            {/if}
                                            {#if status !== 'valid' && statusLabel}
                                                <StatusChip tone="neutral" label={statusLabel} />
                                            {/if}
                                        </div>
                                        {#if hasMultiple}
                                            <div class="mt-1 flex flex-wrap items-center gap-2">
                                                <button
                                                    type="button"
                                                    aria-expanded={expanded}
                                                    onclick={() => toggleLocation(group.key)}
                                                    class="inline-flex min-h-6 items-center gap-1 rounded-sm text-xs font-semibold text-accent-ink hover:underline underline-offset-2 focus-ring"
                                                    data-ebird-location-toggle
                                                >
                                                    {formatEbirdGroupCountLabel(group, $_)}{#if sighting.is_notable === true && group.notableCount > 0}{` · ${formatEbirdNotableCount(group.notableCount, $_)}`}{/if}
                                                    <svg class="h-3.5 w-3.5 transition-transform {expanded ? 'rotate-180' : ''}" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                                                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                                                    </svg>
                                                </button>
                                                {#if sighting.is_notable !== true && group.notableCount > 0}
                                                    <StatusChip tone="info" label={formatEbirdNotableCount(group.notableCount, $_)} data-ebird-notable />
                                                {/if}
                                            </div>
                                        {:else if checklistHref}
                                            <a
                                                href={checklistHref}
                                                target="_blank"
                                                rel="noopener noreferrer"
                                                class="mt-0.5 inline-flex min-h-6 items-center gap-1 rounded-sm text-xs font-semibold text-accent-ink underline underline-offset-2 focus-ring"
                                                data-ebird-checklist-link
                                            >
                                                {$_('species_detail.ebird_view_checklist', { default: 'View checklist on eBird' })}
                                                <svg class="h-3 w-3 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14" />
                                                </svg>
                                            </a>
                                        {/if}
                                    </div>
                                    <span class="shrink-0 text-xs font-semibold tabular-nums text-ink" data-ebird-bird-count>
                                        {formatEbirdBirdCount(sighting.how_many, $_)}
                                    </span>
                                </div>
                                {#if hasMultiple && expanded}
                                    <div class="mt-2 space-y-2 border-t border-line-soft pt-2" data-ebird-location-checklists>
                                        {#each group.checklists as entry, entryIndex (ebirdObservationRowKey(entry, group.key, entryIndex))}
                                            {@const entryStatus = ebirdSightingStatus(entry)}
                                            {@const entryStatusLabel = ebirdStatusLabel(entryStatus, $_)}
                                            {@const entryTaxon = showReportTaxa ? ebirdReportTaxonName(entry, showCommon, preferSci) : null}
                                            {@const entryHref = ebirdChecklistUrl(entry.checklist_id)}
                                            <div class="flex items-start justify-between gap-3 text-xs">
                                                <div class="min-w-0">
                                                    {#if entryTaxon}
                                                        <p class="font-medium text-ink wrap-break-word" data-ebird-report-taxon>{entryTaxon}</p>
                                                    {/if}
                                                    <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                                                        <p class="text-muted">
                                                            {observedLabel(entry.observed_at)}{#if entryStatus === 'valid' && entryStatusLabel}{` · ${entryStatusLabel}`}{/if}
                                                        </p>
                                                        {#if entry.is_notable === true}
                                                            <StatusChip tone="info" label={formatEbirdNotableLabel($_)} data-ebird-notable />
                                                        {/if}
                                                        {#if entryStatus !== 'valid' && entryStatusLabel}
                                                            <StatusChip tone="neutral" label={entryStatusLabel} />
                                                        {/if}
                                                    </div>
                                                    {#if entryHref}
                                                        <a
                                                            href={entryHref}
                                                            target="_blank"
                                                            rel="noopener noreferrer"
                                                            class="mt-0.5 inline-flex min-h-6 items-center gap-1 rounded-sm font-semibold text-accent-ink underline underline-offset-2 focus-ring"
                                                            data-ebird-checklist-link
                                                        >
                                                            {$_('species_detail.ebird_view_checklist', { default: 'View checklist on eBird' })}
                                                            <svg class="h-3 w-3 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                                                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14" />
                                                            </svg>
                                                        </a>
                                                    {/if}
                                                </div>
                                                <span class="shrink-0 font-semibold tabular-nums text-ink" data-ebird-bird-count>
                                                    {formatEbirdBirdCount(entry.how_many, $_)}
                                                </span>
                                            </div>
                                        {/each}
                                    </div>
                                {/if}
                            </li>
                        {/each}
                    </ul>
                    {#if locationGroups.length > INITIAL_LOCATIONS}
                        <button
                            type="button"
                            aria-expanded={showAllLocations}
                            onclick={() => void toggleShowAllLocations()}
                            class="inline-flex min-h-8 items-center rounded-lg border border-line px-2.5 py-1 text-xs font-semibold text-accent-ink transition-colors hover:bg-surface-raised focus-ring"
                            data-ebird-show-all-locations
                        >
                            {showAllLocations
                                ? $_('species_detail.ebird_show_fewer_locations', { default: 'Show fewer places' })
                                : $_('species_detail.ebird_show_all_locations', {
                                      values: { count: locationGroups.length },
                                      default: '{count, plural, one {Show # place} other {Show all # places}}'
                                  })}
                        </button>
                    {/if}
                    {#if showsPending}
                        <p class="text-xs text-muted" data-ebird-pending-note>
                            {$_('species_detail.ebird_pending_note', { default: "Reports not reviewed yet may still be rejected by eBird's reviewers." })}
                        </p>
                    {/if}
                    {/if}
                {/if}
            </div>
        {/if}
    </section>
{/if}
