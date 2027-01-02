<script lang="ts">
    import { onMount, tick } from 'svelte';
    import { _ } from 'svelte-i18n';
    import { fetchTaxonSearch, type Taxon, type TaxonSearchHit } from '../../api/taxonomy';
    import { currentNamingStyle } from '../../taxonomy/naming-style';
    import { taxonNames } from '../../taxonomy/nomenclature';
    import { recordedFirst } from '../../taxonomy/search-order';
    import type { DrawnTaxon } from '../../taxonomy/visitor-tree';
    import { logger } from '../../utils/logger';
    import Separator from '../Separator.svelte';
    import TaxonNameText from '../TaxonNameText.svelte';

    /**
     * Finds any bird or animal in the whole catalogue by common name, scientific name or synonym,
     * recorded here or not. What was seen here comes first, and each result says which it is.
     */
    interface Props {
        recordOf: (taxonId: number) => DrawnTaxon['record'];
        onpick: (taxon: Taxon) => void;
        /** Cleared, or typed in again: a result still on its way must not take the focus back. */
        oncancel: () => void;
    }

    let { recordOf, onpick, oncancel }: Props = $props();

    const id = $props.id();
    const style = $derived(currentNamingStyle());
    const SEARCH_DELAY_MS = 250;
    const RESULT_LIMIT = 15;

    type Results =
        | { state: 'idle' }
        | { state: 'loading' }
        | { state: 'failed' }
        | { state: 'ready'; hits: TaxonSearchHit[]; truncated: boolean };

    let query = $state('');
    let open = $state(false);
    let results = $state.raw<Results>({ state: 'idle' });
    let active = $state(-1);
    let box = $state<HTMLElement | null>(null);
    let input = $state<HTMLInputElement | null>(null);

    const hits = $derived(results.state === 'ready' ? recordedFirst(results.hits, recordOf) : []);
    const listed = $derived(open && query.trim().length > 0);

    $effect(() => {
        const wanted = query.trim();
        active = -1;
        if (!wanted) {
            results = { state: 'idle' };
            return;
        }
        results = { state: 'loading' };
        const controller = new AbortController();
        const timer = setTimeout(() => {
            fetchTaxonSearch(wanted, { limit: RESULT_LIMIT, signal: controller.signal })
                .then((response) => {
                    if (controller.signal.aborted) return;
                    results = { state: 'ready', hits: response.results, truncated: response.truncated };
                    active = response.results.length > 0 ? 0 : -1;
                })
                .catch((error) => {
                    if (controller.signal.aborted) return;
                    logger.warn('Family tree search unavailable', { error });
                    results = { state: 'failed' };
                });
        }, SEARCH_DELAY_MS);
        return () => {
            clearTimeout(timer);
            controller.abort();
        };
    });

    function pick(hit: TaxonSearchHit): void {
        open = false;
        onpick(hit.taxon);
    }

    function clear(): void {
        oncancel();
        query = '';
        open = false;
        input?.focus();
    }

    function move(step: number): void {
        if (hits.length === 0) return;
        open = true;
        const from = active < 0 ? (step > 0 ? -1 : 0) : active;
        active = (from + step + hits.length) % hits.length;
        void tick().then(() => document.getElementById(`${id}-option-${active}`)?.scrollIntoView({ block: 'nearest' }));
    }

    function onkeydown(event: KeyboardEvent): void {
        if (event.key === 'Escape') {
            if (!listed) return;
            // Escape closes the results first; only then does it let go of what is chosen.
            event.preventDefault();
            event.stopPropagation();
            open = false;
        } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            if (hits.length === 0) return;
            event.preventDefault();
            move(event.key === 'ArrowDown' ? 1 : -1);
        } else if (event.key === 'Enter' && listed) {
            // Enter that confirms an input method's word is not a choice.
            if (event.isComposing || event.keyCode === 229) return;
            event.preventDefault();
            const chosen = hits[Math.max(0, active)];
            if (chosen) pick(chosen);
        }
    }

    onMount(() => {
        const outside = (event: PointerEvent): void => {
            if (event.target instanceof Node && box?.contains(event.target)) return;
            open = false;
        };
        document.addEventListener('pointerdown', outside, true);
        return () => document.removeEventListener('pointerdown', outside, true);
    });

    // The pointer resting where the results appear has not chosen one; only a pointer that moves does.
    let pointer = { x: -1, y: -1 };
    function onpointermove(event: PointerEvent, index: number): void {
        if (event.clientX === pointer.x && event.clientY === pointer.y) return;
        pointer = { x: event.clientX, y: event.clientY };
        active = index;
    }

    function recordWords(taxonId: number): string {
        const record = recordOf(taxonId);
        if (record === 'seen') return $_('taxonomy.page.seen_here', { default: 'Seen here' });
        if (record === 'heard') return $_('taxonomy.page.heard_only', { default: 'heard only' });
        return $_('taxonomy.page.not_recorded', { default: 'Not recorded here' });
    }
</script>

<div bind:this={box} class="relative min-w-0" data-family-tree-search>
    <svg class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true">
        <circle cx="7" cy="7" r="4.5" /><path d="m10.5 10.5 3 3" />
    </svg>
    <input
        bind:this={input}
        bind:value={query}
        type="search"
        class="input-base input-own-clear min-h-11 pl-9 pr-11"
        role="combobox"
        aria-label={$_('taxonomy.page.search_label', { default: 'Search any bird or animal' })}
        aria-autocomplete="list"
        aria-expanded={listed}
        aria-controls="{id}-results"
        aria-activedescendant={listed && active >= 0 ? `${id}-option-${active}` : undefined}
        placeholder={$_('taxonomy.page.search_label', { default: 'Search any bird or animal' })}
        onfocus={() => (open = query.trim().length > 0)}
        oninput={() => {
            oncancel();
            open = query.trim().length > 0;
        }}
        {onkeydown}
        data-family-tree-search-input
    />
    {#if query}
        <button
            type="button"
            class="btn btn-ghost absolute right-0 top-0 h-11 w-11 p-0"
            aria-label={$_('taxonomy.search_clear', { default: 'Clear search' })}
            onclick={clear}
            data-family-tree-search-clear
        >
            <svg class="h-4 w-4" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true"><path d="M4.5 4.5l7 7m0-7-7 7" /></svg>
        </button>
    {/if}
    {#if listed}
        <div class="absolute inset-x-0 top-full z-30 mt-1 max-h-half-screen overflow-y-auto rounded-xl border border-line bg-surface shadow-lg" data-family-tree-search-results>
            {#if results.state === 'loading' || results.state === 'idle'}
                <p class="px-3 py-3 text-sm text-muted" role="status">{$_('taxonomy.search_loading', { default: 'Searching…' })}</p>
            {:else if results.state === 'failed'}
                <p class="px-3 py-3 text-sm text-status-fail" role="status">{$_('taxonomy.search_failed', { default: 'Search could not load.' })}</p>
            {:else if hits.length === 0}
                <p class="px-3 py-3 text-sm text-muted" role="status" data-family-tree-search-empty>
                    {$_('taxonomy.page.search_empty', { default: 'The catalogue holds no bird or animal by that name.' })}
                </p>
            {/if}
            <ul id="{id}-results" role="listbox" aria-label={$_('taxonomy.page.search_label', { default: 'Search any bird or animal' })}>
                {#each hits as hit, index (hit.taxon.taxon_id)}
                    {@const names = taxonNames(hit.taxon, style)}
                    <!-- Keys are read by the field, which keeps the focus while the results are open. -->
                    <!-- svelte-ignore a11y_click_events_have_key_events -->
                    <li
                        id="{id}-option-{index}"
                        role="option"
                        aria-selected={index === active}
                        class="flex min-h-11 cursor-pointer items-center justify-between gap-3 px-3 py-2 {index === active ? 'bg-surface-raised' : ''}"
                        onclick={() => pick(hit)}
                        onpointermove={(event) => onpointermove(event, index)}
                        data-family-tree-search-option={hit.taxon.taxon_id}
                    >
                        <span class="min-w-0">
                            <TaxonNameText name={names.primary} class="block text-sm font-medium text-strong wrap-break-word" />
                            <span class="block text-xs text-muted wrap-break-word">
                                {#if names.secondary}<TaxonNameText name={names.secondary} />{/if}
                                {#if hit.matched_kind === 'synonym'}
                                    {#if names.secondary}<Separator spaced />{/if}
                                    {$_('taxonomy.matched_synonym', { values: { name: hit.matched_name }, default: 'Synonym: {name}' })}
                                {/if}
                            </span>
                        </span>
                        <span class="flex shrink-0 flex-col items-end text-right text-xs text-muted">
                            <span class="taxon-rank">{$_(`taxonomy.rank.${hit.taxon.rank}`, { default: hit.taxon.rank })}</span>
                            <span class={recordOf(hit.taxon.taxon_id) === 'seen' ? 'font-semibold text-strong' : ''}>{recordWords(hit.taxon.taxon_id)}</span>
                        </span>
                    </li>
                {/each}
            </ul>
            {#if results.state === 'ready' && results.truncated}
                <p class="border-t border-line-soft px-3 py-2 text-xs text-muted">
                    {$_('taxonomy.search_truncated', {
                        values: { count: hits.length },
                        default: '{count, plural, one {Showing the closest # match. Type more to narrow.} other {Showing the closest # matches. Type more to narrow.}}'
                    })}
                </p>
            {/if}
        </div>
    {/if}
</div>
