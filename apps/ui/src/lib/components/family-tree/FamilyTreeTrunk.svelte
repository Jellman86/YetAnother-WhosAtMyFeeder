<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { TaxonVisitor } from '../../api/taxonomy';
    import { currentNamingStyle } from '../../taxonomy/naming-style';
    import { taxonNames } from '../../taxonomy/nomenclature';
    import type { TreeChoice } from '../../taxonomy/tree-choice';
    import TaxonNameText from '../TaxonNameText.svelte';

    /**
     * The ranks above the drawing, from the kingdom down. They never fork here, so they are one line
     * of names and not a row of dots. A long line keeps its two ends and opens on request.
     */
    interface Props {
        taxa: readonly TaxonVisitor[];
        choice: TreeChoice;
        /** Where two compared animals meet, when that is above the drawing. */
        sharedId: number | null;
        onchoose: (taxonId: number) => void;
    }

    let { taxa, choice, sharedId, onchoose }: Props = $props();

    let opened = $state(false);
    const hidden = $derived(opened ? [] : taxa.slice(1, -1).filter((taxon) => taxon.taxon_id !== choice.first));
    const folds = $derived(hidden.length > 1);
    const shown = $derived(folds ? taxa.filter((taxon) => !hidden.includes(taxon)) : taxa);
</script>

{#snippet arrow()}<span class="text-subtle" aria-hidden="true">›</span>{/snippet}

{#if taxa.length > 0}
    <nav aria-label={$_('taxonomy.page.trunk_label', { default: 'Ranks above the tree' })} data-tree-trunk>
        <ol class="flex flex-wrap items-center gap-x-1 text-xs">
            {#each shown as taxon, index (taxon.taxon_id)}
                {@const names = taxonNames(taxon, currentNamingStyle())}
                <li class="flex min-w-0 items-center gap-1">
                    {#if index > 0}{@render arrow()}{/if}
                    <button
                        type="button"
                        class="min-h-11 min-w-0 rounded-lg text-left font-medium wrap-break-word focus-ring hover:bg-surface-raised hover:text-strong
                            {choice.first === taxon.taxon_id ? 'bg-accent-soft px-2.5 font-bold text-strong' : sharedId === taxon.taxon_id ? 'px-2.5 font-bold text-strong outline-3 -outline-offset-3 outline-strong' : 'px-1.5 text-muted'}"
                        aria-pressed={choice.first === taxon.taxon_id}
                        title={names.secondary?.text}
                        onclick={() => onchoose(taxon.taxon_id)}
                        data-tree-trunk-taxon={taxon.taxon_id}
                        data-tree-shared={sharedId === taxon.taxon_id || undefined}
                    >
                        <TaxonNameText name={names.primary} />
                    </button>
                </li>
                {#if folds && index === 0}
                    <li class="flex items-center gap-1">
                        {@render arrow()}
                        <button
                            type="button"
                            class="min-h-11 min-w-11 rounded-lg px-1.5 font-semibold text-muted focus-ring hover:bg-surface-raised hover:text-strong"
                            aria-label={$_('taxonomy.page.trunk_more', { values: { count: hidden.length }, default: '{count, plural, one {Show # more rank} other {Show # more ranks}}' })}
                            onclick={() => (opened = true)}
                            data-tree-trunk-more
                        >…</button>
                    </li>
                {/if}
            {/each}
        </ol>
    </nav>
{/if}
