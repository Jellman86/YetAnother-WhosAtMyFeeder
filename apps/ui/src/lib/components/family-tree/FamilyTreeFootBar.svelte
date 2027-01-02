<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { TaxonVisitor } from '../../api/taxonomy';
    import { currentNamingStyle } from '../../taxonomy/naming-style';
    import { taxonNames } from '../../taxonomy/nomenclature';
    import { ownPhoto } from '../../taxonomy/taxon-facts';
    import { isAnimal, recordOf } from '../../taxonomy/visitor-tree';
    import type { TaxonFactsStore } from '../../utils/taxon-facts.svelte';
    import TaxonNameText from '../TaxonNameText.svelte';
    import TreePhoto from './TreePhoto.svelte';

    /**
     * On a phone the panel is a sheet, and this is its edge: who is chosen, with the tree still in
     * reach, so a second animal can be tapped without closing anything first.
     */
    interface Props {
        chosen: TaxonVisitor[];
        sentence: string;
        facts: TaxonFactsStore;
        expanded: boolean;
        sheetId: string;
        ondetails: () => void;
        onclear: () => void;
    }

    let { chosen, sentence, facts, expanded, sheetId, ondetails, onclear }: Props = $props();

    const style = $derived(currentNamingStyle());
</script>

<div class="foot-bar fixed inset-x-0 bottom-0 z-30 border-t border-line bg-surface px-4 pt-3 shadow-2xl" data-tree-foot-bar>
    <div class="flex items-center gap-3">
        <div class="flex shrink-0 gap-4 px-1.5" aria-hidden="true">
            {#each chosen as taxon, index (taxon.taxon_id)}
                {@const line = index === 0 ? 'first' : 'second'}
                <TreePhoto record={recordOf(taxon)} url={ownPhoto(facts.get(taxon.taxon_id))?.url ?? null} light={{ path: line, chosen: line, shared: false, dimmed: false }} size={2.5} />
            {/each}
        </div>
        <p class="min-w-0 flex-1 text-sm leading-tight text-strong wrap-break-word">
            {#if chosen.length === 2}
                {sentence}
            {:else}
                <TaxonNameText name={taxonNames(chosen[0], style).primary} class="block font-bold" />
                {#if isAnimal(chosen[0])}<span class="block text-xs text-muted">{$_('taxonomy.page.compare_hint', { default: 'Choose another animal to compare.' })}</span>{/if}
            {/if}
        </p>
    </div>
    <div class="mt-1 flex items-center justify-end gap-2">
        <button type="button" class="btn btn-ghost" onclick={onclear} data-tree-clear>{$_('taxonomy.page.clear', { default: 'Clear' })}</button>
        <button type="button" class="btn btn-secondary" aria-haspopup="dialog" aria-expanded={expanded} aria-controls={sheetId} onclick={ondetails} data-tree-open-sheet>
            {$_('taxonomy.page.open_details', { default: 'Details' })}
        </button>
    </div>
</div>

<style>
    .foot-bar {
        padding-bottom: calc(env(safe-area-inset-bottom, 0px) + 0.5rem);
    }
</style>
