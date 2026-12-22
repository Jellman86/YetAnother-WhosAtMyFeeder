<script lang="ts">
    import { tick } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { searchGardenSpecies, type GardenSpecies } from '../api/garden';

    interface Props {
        busy: boolean;
        onsave: (id: number, name: string) => void;
        oncancel?: () => void;
        /** Optional pre-filled search term (e.g. from a second-opinion candidate). */
        initialQuery?: string;
        /** Custom save button label (e.g. "Confirm & save species" for pending captures). */
        saveLabel?: string;
        /** The review walkthrough's compact form: always open, so no Cancel, and Save appears with a choice. */
        inline?: boolean;
    }

    let { busy, onsave, oncancel, initialQuery = '', saveLabel, inline = false }: Props = $props();
    // Seed from initialQuery on mount (parent keys the picker when capture or seed changes).
    const seedQuery = (() => initialQuery)();
    let input = $state(seedQuery);
    let choice = $state<GardenSpecies | null>(null);
    let answer = $state.raw<{ term: string; values: GardenSpecies[]; failed: boolean } | null>(null);
    const term = $derived(input.trim());
    const current = $derived(answer?.term === term ? answer : null);
    let saveButton = $state<HTMLButtonElement | null>(null);

    /** The chosen row goes away with the list, so focus moves to what the choice made possible. */
    async function choose(species: GardenSpecies): Promise<void> {
        input = species.name;
        choice = species;
        await tick();
        saveButton?.focus();
    }

    // Search is external I/O; cancellation keeps an older answer out of this edit.
    $effect(() => {
        const query = term;
        if (choice || query.length < 2) return;
        const controller = new AbortController();
        const timer = setTimeout(async () => {
            try {
                const values = await searchGardenSpecies(query, controller.signal);
                if (!controller.signal.aborted) answer = { term: query, values, failed: false };
            } catch {
                if (!controller.signal.aborted) answer = { term: query, values: [], failed: true };
            }
        }, 200);
        return () => { clearTimeout(timer); controller.abort(); };
    });
</script>

<form
    class="space-y-2"
    onsubmit={(event) => { event.preventDefault(); if (choice && !busy) onsave(choice.species_id, choice.name); }}
    data-garden-species-picker
>
    <label class="block text-xs font-semibold text-strong">
        <span class={inline ? 'sr-only' : ''}>{$_('garden.rename.search', { default: 'Search animal species' })}</span>
        <input
            class="input-base min-h-11 {inline ? '' : 'mt-1'}"
            maxlength="120"
            placeholder={inline ? $_('garden.rename.search', { default: 'Search animal species' }) : undefined}
            bind:value={input}
            oninput={() => { choice = null; }}
            disabled={busy}
            autocomplete="off"
        />
    </label>
    <p class="text-xs text-muted" aria-live="polite">
        {#if !choice}
            {#if term.length < 2}{$_('garden.rename.help', { default: 'Type at least two letters, then choose a species.' })}
            {:else if !current}{$_('common.loading', { default: 'Loading…' })}
            {:else if current.failed}{$_('garden.rename.search_failed', { default: 'Could not search species. Edit the search to try again.' })}
            {:else if !current.values.length}{$_('garden.rename.no_matches', { default: 'No matching animal species in the Garden catalogue.' })}{/if}
        {:else}<span class="italic">{choice.scientific_name}</span>{/if}
    </p>
    {#if !choice && current?.values.length}
        <!-- One list, rows split by hairlines, as the bird walkthrough's. -->
        <ul class="max-h-60 divide-y divide-line-soft overflow-y-auto border-y border-line-soft" aria-label={$_('garden.rename.matches', { default: 'Matching animal species' })}>
            {#each current.values as species (species.species_id)}
                <li>
                    <button
                        type="button"
                        class="min-h-11 w-full px-2 py-2 text-left text-sm transition-colors hover:bg-accent-soft focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus disabled:opacity-50"
                        disabled={busy}
                        onclick={() => void choose(species)}
                    >
                        <span class="block wrap-break-word font-medium text-strong">{species.name}</span>
                        <span class="block wrap-break-word text-xs italic text-muted">{species.scientific_name}</span>
                    </button>
                </li>
            {/each}
        </ul>
    {/if}
    {#if !inline || choice}
        <div class="flex flex-wrap gap-2">
            <button
                bind:this={saveButton}
                type="submit"
                class="btn btn-primary min-h-11 px-3 text-xs {inline ? 'w-full' : ''}"
                disabled={busy || !choice}
                onkeydown={(event) => {
                    // Enter held on a match must not run on into Save, which has just taken the focus.
                    if (event.key === 'Enter' && event.repeat) event.preventDefault();
                }}
            >
                {saveLabel ?? $_('garden.rename.save', { default: 'Save species' })}
            </button>
            {#if !inline && oncancel}
                <button type="button" class="btn btn-ghost min-h-11 px-3 text-xs" disabled={busy} onclick={oncancel}>{$_('common.cancel', { default: 'Cancel' })}</button>
            {/if}
        </div>
        <p class="text-xs text-muted">{$_('garden.rename.scope', { default: 'Changes this capture only. The original model result is kept in Details.' })}</p>
    {/if}
</form>
