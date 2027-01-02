<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { TaxonVisitor, TaxonVisitors } from '../../api/taxonomy';
    import { isPlainClick } from '../../app/add-observation';
    import { toAppPath } from '../../app/url-base';
    import { capturesPath } from '../../taxonomy/family-tree-query';
    import { groupVisitors } from '../../taxonomy/group-visitors';
    import { currentNamingStyle } from '../../taxonomy/naming-style';
    import { taxonNames } from '../../taxonomy/nomenclature';
    import { recordOf, type VisitorIndex } from '../../taxonomy/visitor-tree';
    import { formatDay } from '../../utils/datetime';
    import type { TaxonFactsStore } from '../../utils/taxon-facts.svelte';
    import { TaxonReferenceReader } from '../../utils/taxon-reference.svelte';
    import TaxonNameText from '../TaxonNameText.svelte';
    import TaxonBadges from '../taxon/TaxonBadges.svelte';
    import TaxonFigure from '../taxon/TaxonFigure.svelte';
    import TaxonHeading from '../taxon/TaxonHeading.svelte';
    import TaxonNotes from '../taxon/TaxonNotes.svelte';
    import TaxonVisits from '../taxon/TaxonVisits.svelte';
    import OpenGroup from './OpenGroup.svelte';
    import TreeScope from './TreeScope.svelte';
    import VisitorRow from './VisitorRow.svelte';
    import type { TreePanelActions } from './tree-panel';

    /**
     * The panel for one chosen taxon: what it is, what was recorded of it here, where that can be
     * seen, who is in it when it is a group, and the ranks above it, the folded ones included.
     */
    interface Props extends Omit<TreePanelActions, 'onletgo'> {
        taxon: TaxonVisitor;
        index: VisitorIndex;
        reading: Pick<TaxonVisitors, 'scope' | 'shared_days' | 'kept_days'>;
        facts: TaxonFactsStore;
        fresh: ReadonlySet<number>;
        /** The chosen node is an animal, so a second one can be compared with it. */
        animal: boolean;
        opened: boolean;
    }

    let { taxon, index, reading, facts, fresh, animal, opened, onchoose, onnavigate, ondetails, onopen, onclosegroup }: Props = $props();

    /** Opening more at once than this would be the catalogue, not a family. */
    const OPENABLE_SPECIES = 500;

    const reader = new TaxonReferenceReader(() => taxon);
    const isSpecies = $derived(taxon.rank === 'species');
    const isBird = $derived(index.isBird(taxon.taxon_id));
    const record = $derived(recordOf(taxon));
    const captures = $derived(capturesPath(taxon));
    const group = $derived(groupVisitors(index, taxon.taxon_id, fresh));
    const style = $derived(currentNamingStyle());
    /** From the class down; the ranks above it are the line of names over the tree. */
    const above = $derived.by(() => {
        const line = index.lineage(taxon.taxon_id).slice(0, -1);
        const from = line.findIndex((entry) => entry.rank === 'class');
        return from < 0 ? [] : line.slice(from);
    });
    const worldwide = $derived(!isSpecies && isBird ? (taxon.species_count ?? 0) : 0);
    const openable = $derived(worldwide > taxon.species_seen && worldwide <= OPENABLE_SPECIES);
    const visits = (count: number): string =>
        $_('taxonomy.visits_count', { values: { count }, default: '{count, plural, one {# visit} other {# visits}}' });

    function seenLine(): string | null {
        if (isSpecies || taxon.species_seen === 0) return null;
        return worldwide > 0
            ? $_('taxonomy.page.group_seen_of', {
                  values: { seen: taxon.species_seen, total: worldwide },
                  default: '{seen, plural, one {# species seen here} other {# species seen here}}, of {total} in the world'
              })
            : $_('taxonomy.page.group_seen', {
                  values: { seen: taxon.species_seen },
                  default: '{seen, plural, one {# species seen here} other {# species seen here}}'
              });
    }
</script>

{#snippet visitors(title: string, taxa: readonly TaxonVisitor[], detail: (entry: TaxonVisitor) => string)}
    {#if taxa.length > 0}
        <section class="space-y-1">
            <h3 class="eyebrow">{title}</h3>
            <div class="flex flex-col">
                {#each taxa as entry (entry.taxon_id)}<VisitorRow taxon={entry} {facts} detail={detail(entry)} {onchoose} />{/each}
            </div>
        </section>
    {/if}
{/snippet}

<div class="space-y-4" data-tree-profile={taxon.taxon_id}>
    <TaxonFigure {taxon} entry={facts.get(taxon.taxon_id)} reference={reader.reference} referenceLoading={reader.loading} class="rounded-xl" />
    <TaxonHeading {taxon} level={2} note={!isSpecies && animal ? $_('taxonomy.page.species_unknown', { default: 'species not known' }) : null} />
    <TaxonBadges calls={(taxon.heard ?? 0) > 0 ? (taxon.heard ?? null) : null} conservation={reader.conservation} />

    <section class="space-y-2" aria-label={$_('taxonomy.facts.heading', { default: 'Recorded here' })}>
        {#if seenLine()}<p class="text-sm font-semibold text-strong" data-tree-group-seen>{seenLine()}</p>{/if}
        {#if record === 'seen' && taxon.first_seen && taxon.last_seen}
            <TaxonVisits visits={taxon.visits} firstSeen={taxon.first_seen} lastSeen={taxon.last_seen} group={!isSpecies && !animal} />
        {:else if record === 'heard'}
            <p class="text-sm text-ink" data-tree-heard-only>
                {taxon.last_heard
                    ? $_('taxonomy.page.heard_last', { values: { day: formatDay(taxon.last_heard) }, default: 'Heard and not seen. Last heard {day}.' })
                    : $_('taxonomy.page.heard_not_seen', { default: 'Heard and not seen.' })}
            </p>
        {:else}
            <p class="text-sm text-ink" data-tree-not-recorded>{$_('taxonomy.page.not_recorded', { default: 'Not recorded here' })}</p>
        {/if}
        {#if taxon.stopped_here && !isSpecies}
            <p class="text-sm text-muted" data-tree-stopped>
                {$_('taxonomy.page.stopped', {
                    values: { count: taxon.stopped_here.visits },
                    default: '{count, plural, one {# visit was identified as this group and no further.} other {# visits were identified as this group and no further.}}'
                })}
            </p>
        {/if}
        {#if record !== 'none'}<TreeScope {reading} />{/if}
    </section>

    {#if captures || (isSpecies && isBird) || openable}
        <div class="flex flex-wrap gap-2">
            {#if captures}
                <a
                    href={toAppPath(captures)}
                    class="btn btn-primary"
                    onclick={(event) => {
                        if (!isPlainClick(event)) return;
                        event.preventDefault();
                        onnavigate(captures);
                    }}
                    data-tree-captures
                >{$_('taxonomy.page.captures', { default: 'See captures' })}</a>
            {/if}
            {#if isSpecies && isBird}
                <button type="button" class="btn btn-secondary" onclick={() => ondetails(taxon)} data-tree-details>
                    {$_('taxonomy.page.details', { default: 'Species details' })}
                </button>
            {/if}
            {#if openable}
                {#key taxon.taxon_id}
                    <OpenGroup total={worldwide} {opened} onopen={() => onopen(taxon.taxon_id)} onclose={() => onclosegroup(taxon.taxon_id)} />
                {/key}
            {/if}
        </div>
    {/if}
    {#if animal}
        <p class="text-sm text-muted">{$_('taxonomy.page.compare_hint', { default: 'Choose another animal to compare.' })}</p>
    {/if}

    {#if !isSpecies}
        {@render visitors($_('taxonomy.page.new_heading', { default: 'New this month' }), group.fresh, (entry) =>
            $_('taxonomy.page.first_seen_on', { values: { day: formatDay(entry.first_seen ?? '') }, default: 'First seen {day}' }))}
        {@render visitors($_('taxonomy.page.latest_visitor', { default: 'Most recent visitor' }), group.latest && group.most.length > 1 ? [group.latest] : [], (entry) => formatDay(entry.last_seen ?? ''))}
        {@render visitors($_('taxonomy.page.most_seen', { default: 'Seen most' }), group.most, (entry) => visits(entry.visits))}
    {/if}

    {#if above.length > 0}
        <section class="space-y-1 border-t border-line-soft pt-3" data-tree-above>
            <h3 class="eyebrow">{$_('taxonomy.page.above', { default: 'Belongs to' })}</h3>
            <ol>
                {#each above as rank (rank.taxon_id)}
                    <li>
                        <button
                            type="button"
                            class="-mx-2 flex min-h-9 items-baseline gap-3 rounded-lg px-2 py-1.5 text-left focus-ring hover:bg-surface-raised"
                            onclick={() => onchoose(rank.taxon_id)}
                            data-tree-rank={rank.rank}
                        >
                            <span class="taxon-rank w-20 shrink-0">{$_(`taxonomy.rank.${rank.rank}`, { default: rank.rank })}</span>
                            <TaxonNameText name={taxonNames(rank, style).primary} class="min-w-0 text-sm text-ink wrap-break-word" />
                        </button>
                    </li>
                {/each}
            </ol>
        </section>
    {/if}

    <TaxonNotes {reader} {isSpecies} />
</div>
