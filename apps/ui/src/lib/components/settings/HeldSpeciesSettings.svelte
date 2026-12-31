<script lang="ts">
    import { _ } from 'svelte-i18n';
    import { searchSpecies, type SearchResult } from '../../api';
    import type { BlockedSpeciesEntry } from '../../api/settings';
    import { getManualTagSearchOptions } from '../../search/manual-tag-search';
    import {
        blockedSpeciesKey,
        buildBlockedSpeciesEntry,
        formatBlockedSpeciesLabel,
        mergeBlockedSpeciesEntries
    } from '../../settings/blocked-species';
    import { followSpeciesEntryNames } from '../../settings/species-entry-names.svelte';
    import { speciesPickerNames } from '../../utils/species-picker';
    import StateBlock from '../ui/StateBlock.svelte';
    import SettingsCard from './_primitives/SettingsCard.svelte';
    import SettingsInput from './_primitives/SettingsInput.svelte';
    import SettingsRow from './_primitives/SettingsRow.svelte';
    import SettingsToggle from './_primitives/SettingsToggle.svelte';

    let {
        heldSpecies = $bindable<BlockedSpeciesEntry[]>([]),
        notifyOnHeldSpecies = $bindable(false)
    }: {
        /** Species whose new captures wait in Needs your call; saved with the rest of the form. */
        heldSpecies: BlockedSpeciesEntry[];
        notifyOnHeldSpecies: boolean;
    } = $props();

    const SEARCH_ID = 'held-species-search';
    const names = followSpeciesEntryNames(() => heldSpecies);

    let input = $state('');
    let answer = $state.raw<{ term: string; results: SearchResult[]; failed: boolean } | null>(null);
    const term = $derived(input.trim());
    const current = $derived(answer?.term === term ? answer : null);
    // The saved list can name one species twice; it is shown, and removed, as the one species it is.
    const listed = $derived(mergeBlockedSpeciesEntries(heldSpecies));
    const heldKeys = $derived(new Set(listed.map(blockedSpeciesKey)));
    const matches = $derived(
        (current?.results ?? []).map((result) => {
            const entry = entryFor(result);
            return { id: result.id, entry, held: heldKeys.has(blockedSpeciesKey(entry)), ...speciesPickerNames(result) };
        })
    );

    // The species are found by the server, so each pause in typing is a request to send.
    $effect(() => {
        const query = term;
        if (!query) return;
        const controller = new AbortController();
        const timer = setTimeout(async () => {
            const options = getManualTagSearchOptions(query);
            try {
                const results = await searchSpecies(query, options.limit, options.hydrateMissing, controller.signal);
                if (!controller.signal.aborted) answer = { term: query, results, failed: false };
            } catch {
                if (!controller.signal.aborted) answer = { term: query, results: [], failed: true };
            }
        }, 300);
        return () => {
            clearTimeout(timer);
            controller.abort();
        };
    });

    /** A label the taxonomy cannot place is still matched by the name it is shown under. */
    function entryFor(result: SearchResult): BlockedSpeciesEntry {
        return buildBlockedSpeciesEntry(result) ?? { scientific_name: null, common_name: result.display_name || result.id, taxa_id: null };
    }

    // The button just pressed is gone from the page, so focus would otherwise fall back to its top.
    function focusSearch(): void {
        document.getElementById(SEARCH_ID)?.focus();
    }

    function hold(entry: BlockedSpeciesEntry): void {
        heldSpecies = mergeBlockedSpeciesEntries([...heldSpecies, entry]);
        input = '';
        focusSearch();
    }

    function release(entry: BlockedSpeciesEntry): void {
        const key = blockedSpeciesKey(entry);
        heldSpecies = heldSpecies.filter((held) => blockedSpeciesKey(held) !== key);
        focusSearch();
    }
</script>

<SettingsCard
    nested
    id="settings-group-detection-held-species"
    title={$_('settings.detection.held_species', { default: 'Always hold for review' })}
    description={$_('settings.detection.held_species_desc', { default: 'A new capture named as one of these species waits in Needs your call. It stays out of your history, counts and exports until you confirm it or pick another species.' })}
>
    <SettingsRow
        labelId="setting-held-species"
        label={$_('settings.detection.held_species_list', { default: 'Species to hold' })}
        description={$_('settings.detection.held_species_scope', { default: 'Captures already in your history stay there. If you take a species off this list, captures already waiting still need your decision.' })}
        layout="block"
    >
        <div class="space-y-3">
            <SettingsInput
                id={SEARCH_ID}
                type="text"
                value={input}
                placeholder={$_('settings.detection.held_species_placeholder', { default: 'Search for a species to hold' })}
                ariaLabel={$_('settings.detection.held_species_placeholder', { default: 'Search for a species to hold' })}
                autocomplete="off"
                oninput={(value) => (input = value)}
            />

            {#if term}
                {#if !current}
                    <StateBlock state="loading" cause={$_('common.loading', { default: 'Loading…' })} />
                {:else if current.failed}
                    <StateBlock state="failed" cause={$_('dashboard.review_session.search_failed', { default: 'Couldn’t search species. Edit the search to try again.' })} />
                {:else if matches.length === 0}
                    <StateBlock state="empty" cause={$_('settings.detection.no_blocked_species_results', { default: 'No matching species found.' })} />
                {:else}
                    <ul
                        class="max-h-64 divide-y divide-line-soft overflow-y-auto rounded-xl border border-line-soft"
                        aria-label={$_('detection.counted_birds.suggestions', { default: 'Matching species' })}
                        data-held-species-results
                    >
                        {#each matches as match (match.id)}
                            <li>
                                <button
                                    type="button"
                                    class="focus-ring flex min-h-11 w-full items-center justify-between gap-3 px-4 py-2 text-left text-sm hover:bg-surface-raised disabled:cursor-default"
                                    disabled={match.held}
                                    onclick={() => hold(match.entry)}
                                >
                                    <span class="min-w-0">
                                        <span class="block wrap-break-word font-medium {match.held ? 'text-muted' : 'text-strong'}">{match.primary}</span>
                                        {#if match.secondary}
                                            <span class="block wrap-break-word text-xs italic text-muted">{match.secondary}</span>
                                        {/if}
                                    </span>
                                    {#if match.held}
                                        <span class="shrink-0 text-xs font-semibold text-muted">{$_('common.added', { default: 'Added' })}</span>
                                    {/if}
                                </button>
                            </li>
                        {/each}
                    </ul>
                {/if}
            {/if}

            {#if listed.length > 0}
                <ul class="flex flex-wrap gap-2" aria-labelledby="setting-held-species">
                    {#each listed as entry (blockedSpeciesKey(entry))}
                        {@const label = formatBlockedSpeciesLabel(entry, names.shownName(entry))}
                        <li
                            class="flex min-h-11 max-w-full items-center rounded-xl border border-line bg-surface-raised pl-3 text-sm font-medium text-strong"
                            data-held-species-chip
                        >
                            <span class="min-w-0 wrap-break-word">{label}</span>
                            <button
                                type="button"
                                class="focus-ring inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-muted hover:text-strong"
                                aria-label={$_('settings.detection.held_species_remove', { values: { species: label }, default: 'Stop holding {species}' })}
                                onclick={() => release(entry)}
                            >
                                <svg class="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true">
                                    <path d="M6 6l12 12M18 6 6 18" />
                                </svg>
                            </button>
                        </li>
                    {/each}
                </ul>
            {:else}
                <StateBlock
                    state="empty"
                    cause={$_('settings.detection.held_species_empty', { default: 'No species is held yet.' })}
                />
            {/if}
        </div>
    </SettingsRow>

    <SettingsRow
        labelId="setting-notify-held-species"
        label={$_('settings.detection.held_species_notify', { default: 'Send alerts for held captures' })}
        description={$_('settings.detection.held_species_notify_desc', { default: 'The alert asks you to check the capture, and your notification rules still apply. While this is off, a held capture sends no alert.' })}
    >
        <SettingsToggle
            checked={notifyOnHeldSpecies}
            labelledBy="setting-notify-held-species"
            srLabel={$_('settings.detection.held_species_notify', { default: 'Send alerts for held captures' })}
            onchange={(value) => (notifyOnHeldSpecies = value)}
        />
    </SettingsRow>
</SettingsCard>
