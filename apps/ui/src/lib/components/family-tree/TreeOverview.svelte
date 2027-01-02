<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { TaxonVisitors } from '../../api/taxonomy';
    import { groupVisitors } from '../../taxonomy/group-visitors';
    import type { VisitorIndex, VisitorSummary } from '../../taxonomy/visitor-tree';
    import { formatDay } from '../../utils/datetime';
    import type { TaxonFactsStore } from '../../utils/taxon-facts.svelte';
    import TreeScope from './TreeScope.svelte';
    import VisitorRow from './VisitorRow.svelte';

    /** The panel while nothing is chosen: how to start, the newest visitor and the three seen most. */
    interface Props {
        index: VisitorIndex;
        summary: VisitorSummary;
        reading: Pick<TaxonVisitors, 'scope' | 'shared_days' | 'kept_days'>;
        facts: TaxonFactsStore;
        onchoose: (taxonId: number) => void;
    }

    let { index, summary, reading, facts, onchoose }: Props = $props();

    const roots = $derived(index.children(null));
    const most = $derived(
        roots
            .flatMap((root) => groupVisitors(index, root.taxon_id, new Set()).most)
            .sort((a, b) => b.visits - a.visits)
            .slice(0, 3)
    );
    const visits = (count: number): string =>
        $_('taxonomy.visits_count', { values: { count }, default: '{count, plural, one {# visit} other {# visits}}' });
</script>

<div class="space-y-5" data-tree-overview>
    <div class="space-y-1">
        <h2 class="font-display text-lg font-bold leading-snug text-strong">{$_('taxonomy.page.start_title', { default: 'Choose an animal' })}</h2>
        <p class="text-sm text-muted">
            {$_('taxonomy.page.start', { default: 'Its branch lights up, back to everything it shares a group with. Choose a second to compare the two.' })}
        </p>
    </div>
    {#if summary.newest?.first_seen}
        <section class="space-y-1">
            <h3 class="eyebrow">{$_('taxonomy.page.newest_heading', { default: 'Newest visitor' })}</h3>
            <VisitorRow
                taxon={summary.newest}
                {facts}
                detail={$_('taxonomy.page.first_seen_on', { values: { day: formatDay(summary.newest.first_seen) }, default: 'First seen {day}' })}
                {onchoose}
            />
        </section>
    {/if}
    {#if most.length > 0}
        <section class="space-y-1">
            <h3 class="eyebrow">{$_('taxonomy.page.most_seen', { default: 'Seen most' })}</h3>
            <div class="flex flex-col">
                {#each most as taxon (taxon.taxon_id)}
                    <VisitorRow {taxon} {facts} detail={visits(taxon.visits)} {onchoose} />
                {/each}
            </div>
        </section>
    {/if}
    <div class="space-y-2 border-t border-line-soft pt-3">
        <TreeScope {reading} />
        <p class="text-xs text-muted">
            {$_('taxonomy.page.source_note', {
                default: 'Birds follow the IOC World Bird List. Other animals, and the ranks above birds, follow SpeciesNet and the Catalogue of Life (CC BY). The tree shows how species are grouped, not when they diverged.'
            })}
        </p>
    </div>
</div>
