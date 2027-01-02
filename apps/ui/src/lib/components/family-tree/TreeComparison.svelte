<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { TaxonVisitor } from '../../api/taxonomy';
    import { currentNamingStyle } from '../../taxonomy/naming-style';
    import { taxonNames } from '../../taxonomy/nomenclature';
    import { ownPhoto } from '../../taxonomy/taxon-facts';
    import { nodeWords } from '../../taxonomy/tree-words';
    import { recordOf, type VisitorIndex } from '../../taxonomy/visitor-tree';
    import type { TaxonFactsStore } from '../../utils/taxon-facts.svelte';
    import TaxonNameText from '../TaxonNameText.svelte';
    import TreePhoto from './TreePhoto.svelte';

    /**
     * Two animals side by side: what they share in a sentence, then the ranks beneath it where they
     * part. Each carries the line its branch is drawn with, so the panel and the tree read together.
     */
    interface Props {
        first: TaxonVisitor;
        second: TaxonVisitor;
        sentence: string;
        index: VisitorIndex;
        facts: TaxonFactsStore;
        onletgo: (taxonId: number) => void;
    }

    let { first, second, sentence, index, facts, onletgo }: Props = $props();

    const style = $derived(currentNamingStyle());
    const RANKS = ['class', 'order', 'family', 'genus'];
    const rows = $derived.by(() => {
        const [a, b] = [index.lineage(first.taxon_id), index.lineage(second.taxon_id)];
        return RANKS.map((rank) => ({
            rank,
            first: a.find((taxon) => taxon.rank === rank) ?? null,
            second: b.find((taxon) => taxon.rank === rank) ?? null
        })).filter((row) => row.first !== null || row.second !== null);
    });
    const words = (taxon: TaxonVisitor): string =>
        nodeWords(
            { kind: 'taxon', taxon, animal: true, stopped: taxon.rank !== 'species' && Boolean(taxon.stopped_here), record: recordOf(taxon), species: 0, folded: [] },
            false,
            $_
        ).join(', ');
</script>

{#snippet animal(taxon: TaxonVisitor, line: 'first' | 'second')}
    <div class="flex min-w-0 flex-col items-center gap-2 text-center">
        <TreePhoto
            record={recordOf(taxon)}
            url={ownPhoto(facts.get(taxon.taxon_id))?.url ?? null}
            light={{ path: line, chosen: line, shared: false, dimmed: false }}
            size={5.5}
        />
        <span class="min-w-0 max-w-full pt-1">
            <TaxonNameText name={taxonNames(taxon, style).primary} class="block text-sm font-bold leading-tight text-strong wrap-break-word" />
            <span class="block text-xs tabular-nums text-muted">{words(taxon)}</span>
        </span>
        <button type="button" class="btn btn-ghost px-3 text-xs" onclick={() => onletgo(taxon.taxon_id)} data-tree-let-go={taxon.taxon_id}>
            {$_('taxonomy.page.let_go', { default: 'Remove' })}<span class="sr-only">: {taxonNames(taxon, style).primary.text}</span>
        </button>
    </div>
{/snippet}

<div class="space-y-5" data-tree-comparison>
    <div class="grid grid-cols-2 gap-3">
        {@render animal(first, 'first')}
        {@render animal(second, 'second')}
    </div>
    <p class="text-base text-strong" data-tree-sentence>{sentence}</p>
    <dl class="divide-y divide-line-soft border-y border-line-soft">
        {#each rows as row (row.rank)}
            {@const same = row.first !== null && row.first.taxon_id === row.second?.taxon_id}
            <div class="grid grid-cols-2 gap-x-3 gap-y-0.5 py-2.5" data-tree-compare-rank={row.rank}>
                <dt class="taxon-rank col-span-2">{$_(`taxonomy.rank.${row.rank}`, { default: row.rank })}</dt>
                {#if same && row.first}
                    <dd class="col-span-2 text-sm font-semibold text-strong wrap-break-word">
                        <TaxonNameText name={taxonNames(row.first, style).primary} />
                        <span class="font-normal text-muted">({$_('taxonomy.page.same', { default: 'the same' })})</span>
                    </dd>
                {:else}
                    {#each [row.first, row.second] as taxon, side (side)}
                        <dd class="min-w-0 text-sm text-ink wrap-break-word">
                            {#if taxon}<TaxonNameText name={taxonNames(taxon, style).primary} />{:else}<span class="text-muted">{$_('taxonomy.page.rank_unknown', { default: 'Not known' })}</span>{/if}
                        </dd>
                    {/each}
                {/if}
            </div>
        {/each}
    </dl>
    <p class="text-sm text-muted">{$_('taxonomy.page.replace_hint', { default: 'Choose a third animal to compare it with the first.' })}</p>
</div>
