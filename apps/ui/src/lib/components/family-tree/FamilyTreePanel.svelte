<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { TaxonVisitor, TaxonVisitors } from '../../api/taxonomy';
    import { isAnimal, type VisitorIndex, type VisitorSummary } from '../../taxonomy/visitor-tree';
    import type { TaxonFactsStore } from '../../utils/taxon-facts.svelte';
    import TaxonProfile from './TaxonProfile.svelte';
    import TreeComparison from './TreeComparison.svelte';
    import TreeOverview from './TreeOverview.svelte';
    import type { TreePanelActions } from './tree-panel';

    /** What is chosen, in words and photographs: nothing yet, one taxon, or two animals compared. */
    interface Props extends TreePanelActions {
        first: TaxonVisitor | null;
        second: TaxonVisitor | null;
        /** What the classification says of the two, when two are chosen. */
        sentence: string;
        index: VisitorIndex;
        summary: VisitorSummary;
        reading: TaxonVisitors;
        facts: TaxonFactsStore;
        fresh: ReadonlySet<number>;
        opened: ReadonlySet<number>;
        /** Absent in the sheet on a phone, whose own bar lets go of what is chosen. */
        onclear?: () => void;
    }

    let { first, second, sentence, index, summary, reading, facts, fresh, opened, onclear, onletgo, ...actions }: Props = $props();
</script>

{#if !first}
    <TreeOverview {index} {summary} {reading} {facts} onchoose={actions.onchoose} />
{:else}
    {#if onclear}
        <div class="mb-3 flex items-center justify-between gap-3">
            <p class="eyebrow">{second ? $_('taxonomy.page.comparing', { default: 'Comparing' }) : $_('taxonomy.page.chosen', { default: 'Chosen' })}</p>
            <button type="button" class="btn btn-ghost -mr-2 px-3 text-xs" onclick={onclear} data-tree-clear>{$_('taxonomy.page.clear', { default: 'Clear' })}</button>
        </div>
    {/if}
    {#if second}
        <TreeComparison {first} {second} {sentence} {index} {facts} {onletgo} />
    {:else}
        <TaxonProfile taxon={first} {index} {reading} {facts} {fresh} animal={isAnimal(first)} opened={opened.has(first.taxon_id)} {...actions} />
    {/if}
{/if}
