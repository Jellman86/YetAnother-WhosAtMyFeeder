<script lang="ts">
    import { _, locale } from 'svelte-i18n';
    import { fetchSpeciesLineage, fetchTaxonLineage, type Taxon } from '../api/taxonomy';
    import { buildLineageLadder } from '../taxonomy/lineage-model';
    import { currentNamingStyle } from '../taxonomy/naming-style';
    import { taxonNames, withRecordName } from '../taxonomy/nomenclature';
    import { logger } from '../utils/logger';
    import { TaxonFactsStore } from '../utils/taxon-facts.svelte';
    import { isHoverPointer, isKeyboardFocus, TaxonPeek } from '../utils/taxon-peek.svelte';
    import FamilyTreeDialog from './FamilyTreeDialog.svelte';
    import TaxonCard from './TaxonCard.svelte';
    import TaxonNameText from './TaxonNameText.svelte';

    /**
     * Where this bird or animal belongs, in a line from its class down to its identified rank, with
     * one line of context and the way into the full family tree. Coarser-than-species identifications
     * stop at their actual rank with an explicit note, and missing principal ranks show as gaps
     * rather than invented taxa. Quiet when the catalogue does not hold the taxon at all.
     */
    interface Props {
        scientificName: string;
        /** Optional catalogue identity, used directly when known (including coarser-than-species records). */
        taxonId?: number | null;
        /** Optional explicit rank when resolving a coarser-than-species identification by scientific name. */
        rank?: string | null;
        /** The common name the record's heading gives this taxon, so the tree names it the same way. */
        commonName?: string | null;
        /** A Garden animal: the catalogue holds only the model's animals, so no count is worldwide. */
        subject?: 'bird' | 'animal';
        /** Chrome around the lineage, such as a rule above it, drawn only when there is a lineage. */
        class?: string;
    }

    let { scientificName, taxonId = null, rank = null, commonName = null, subject = 'bird', class: className = '' }: Props = $props();

    let catalogueLineage = $state.raw<Taxon[] | null>(null);
    // One bird, one name: the taxon this record is about is named as its heading names it.
    const lineage = $derived(catalogueLineage ? [...withRecordName(catalogueLineage, scientificName, commonName)] : null);
    let loading = $state(true);
    let open = $state(false);
    const peek = new TaxonPeek();
    // What this install recorded, shared by the ladder's card and the tree it opens. Asked for when
    // a card first opens, so a record that is only read costs nothing more.
    const facts = new TaxonFactsStore();

    $effect(() => {
        const name = scientificName.trim();
        const id = taxonId != null && taxonId > 0 ? taxonId : null;
        const requestedRank = rank?.trim().toLowerCase() || null;
        const isCoarser = Boolean(requestedRank && requestedRank !== 'species');
        catalogueLineage = null;
        loading = Boolean(id || name);
        if (!id && !name) return;
        const controller = new AbortController();
        // Species records query by scientific name (matching existing fixtures and synonym resolution);
        // coarser-than-species records send their explicit rank and fall back to taxonId when known.
        const request = !name && id
            ? fetchTaxonLineage(id, controller.signal)
            : fetchSpeciesLineage(name, {
                  rank: isCoarser ? requestedRank : null,
                  kingdom: isCoarser ? 'Animalia' : null,
                  signal: controller.signal
              }).catch((error) => {
                  if (controller.signal.aborted || !id || !isCoarser) throw error;
                  return fetchTaxonLineage(id, controller.signal);
              });
        request
            .then((response) => {
                if (!controller.signal.aborted) catalogueLineage = response.lineage;
            })
            .catch((error) => {
                if (controller.signal.aborted) return;
                catalogueLineage = null;
                logger.debug('Lineage unavailable', { scientificName: name, taxonId: id, rank: requestedRank, error });
            })
            .finally(() => {
                if (!controller.signal.aborted) loading = false;
            });
        return () => controller.abort();
    });

    const ladder = $derived(buildLineageLadder(lineage ?? []));
    const steps = $derived(ladder.steps);
    const taxonSteps = $derived(
        steps.filter((step): step is { kind: 'taxon'; taxon: Taxon } => step.kind === 'taxon').map((step) => step.taxon)
    );
    const family = $derived(taxonSteps.find((taxon) => taxon.rank === 'family') ?? null);
    const style = $derived(currentNamingStyle());

    function rankLabel(value: string): string {
        return $_(`taxonomy.rank.${value}`, { default: value });
    }

    function lookCloser(): void {
        facts.request(taxonSteps.map((taxon) => taxon.taxon_id));
    }
</script>

{#if loading}
    <div class={className} aria-hidden="true">
        <div class="h-16 animate-pulse rounded-xl bg-surface-raised motion-reduce:animate-none"></div>
    </div>
{:else if steps.length > 0}
    <section class="space-y-3 {className}" aria-labelledby="taxonomy-lineage-heading" data-taxonomy-lineage>
        <h4 id="taxonomy-lineage-heading" class="eyebrow">
            {$_('taxonomy.small_heading', { default: 'Family tree' })}
        </h4>
        {#if ladder.missingHigherRanks}
            <p class="text-xs text-muted" data-taxonomy-missing-higher>
                {$_('taxonomy.higher_ranks_not_recorded', { default: 'Higher ranks are not recorded in this catalogue.' })}
            </p>
        {/if}
        <!-- An indented ladder drawn as a cladogram: each rank one step in from the rank above,
             joined by a right-angled branch, ranks in their own column on the left. Rows touch, so
             each branch runs from the centre of the row above to the centre of its own. -->
        <ol aria-label={$_('taxonomy.lineage_label', { default: 'Classification, from class to species' })} data-taxonomy-ladder>
            {#each steps as step, index (step.kind === 'taxon' ? `taxon:${step.taxon.taxon_id}` : `missing:${step.rank}`)}
                {@const last = index === steps.length - 1}
                {#if step.kind === 'missing'}
                    <li class="relative flex min-h-11 items-stretch gap-3" data-taxon-rank={step.rank} data-taxon-missing={step.rank}>
                        <span class="taxon-rank w-20 shrink-0 self-center text-right">
                            {rankLabel(step.rank)}
                        </span>
                        <span class="relative flex min-w-0 flex-1 items-center" style:padding-left="{index}rem">
                            {#if index > 0}
                                <span
                                    class="pointer-events-none absolute -top-1/2 bottom-1/2 w-4 border-b border-l border-dashed border-line-strong"
                                    style:left="{index - 0.5}rem"
                                    aria-hidden="true"
                                ></span>
                            {/if}
                            <span class="relative flex w-4 shrink-0 items-center justify-center" aria-hidden="true">
                                <span class="block h-2 w-2 rounded-full border border-dashed border-subtle bg-surface" data-taxonomy-marker="missing"></span>
                            </span>
                            <span class="ml-2 px-2 text-xs text-muted">
                                {$_('taxonomy.rank_not_recorded', { default: 'Not recorded' })}
                            </span>
                        </span>
                    </li>
                {:else}
                    {@const taxon = step.taxon}
                    {@const names = taxonNames(taxon, style)}
                    <li class="relative flex min-h-11 items-stretch gap-3" aria-current={last ? 'true' : undefined} data-taxon-rank={taxon.rank}>
                        <span class="taxon-rank w-20 shrink-0 self-center text-right">
                            {rankLabel(taxon.rank)}
                        </span>
                        <span class="relative flex min-w-0 flex-1 items-center" style:padding-left="{index}rem">
                            {#if index > 0}
                                <span
                                    class="pointer-events-none absolute -top-1/2 bottom-1/2 w-4 border-b border-l border-line-strong "
                                    style:left="{index - 0.5}rem"
                                    aria-hidden="true"
                                ></span>
                            {/if}
                            <span class="relative flex w-4 shrink-0 items-center justify-center" aria-hidden="true">
                                {#if last}
                                    <span class="block h-2.5 w-2.5 rounded-full bg-strong ring-2 ring-strong ring-offset-2 ring-offset-surface " data-taxonomy-marker="current"></span>
                                {:else}
                                    <span class="block h-2 w-2 rounded-full bg-subtle " data-taxonomy-marker="path"></span>
                                {/if}
                            </span>
                            <button
                                type="button"
                                class="ml-2 flex min-h-11 min-w-0 flex-col justify-center rounded-lg px-2 text-left hover:bg-surface-raised focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-focus"
                                aria-expanded={peek.isOpen(taxon.taxon_id)}
                                onpointerenter={(event) => {
                                    if (!isHoverPointer(event)) return;
                                    lookCloser();
                                    peek.hover(taxon, last, event.currentTarget);
                                }}
                                onpointerleave={() => peek.leave()}
                                onfocus={(event) => {
                                    if (!isKeyboardFocus(event.currentTarget)) return;
                                    lookCloser();
                                    peek.focus(taxon, last, event.currentTarget);
                                }}
                                onblur={() => peek.leave()}
                                onclick={(event) => {
                                    lookCloser();
                                    peek.toggle(taxon, last, event.currentTarget);
                                }}
                                data-taxon-peek-trigger
                            >
                                <TaxonNameText
                                    name={names.primary}
                                    class="truncate text-sm leading-5 {last ? 'font-bold text-strong' : 'font-medium text-ink'}"
                                />
                                {#if names.secondary}
                                    <TaxonNameText name={names.secondary} class="truncate text-2xs leading-4 text-muted" />
                                {/if}
                            </button>
                        </span>
                    </li>
                {/if}
            {/each}
        </ol>
        {#if ladder.coarserRank}
            {@const coarseLabel = ($locale ?? 'en').split('-')[0].toLowerCase() === 'de'
                ? rankLabel(ladder.coarserRank)
                : rankLabel(ladder.coarserRank).toLocaleLowerCase($locale ?? undefined)}
            <p class="text-xs text-muted" data-taxonomy-coarser-rank>
                {$_('taxonomy.coarser_rank_note', {
                    values: { rank: coarseLabel },
                    default: 'Identified to {rank}; finer ranks are not determined.'
                })}
            </p>
        {/if}
        {#if subject === 'bird' && family && family.species_count}
            <p class="text-xs tabular-nums text-muted" data-taxonomy-lineage-context>
                {$_('taxonomy.context', {
                    values: { group: taxonNames(family, style).primary.text, total: family.species_count, seen: family.seen_species ?? 0 },
                    default: '{group}: {total, plural, one {# species} other {# species}} worldwide, {seen} seen at this feeder.'
                })}
            </p>
        {/if}
        <button type="button" class="btn btn-secondary min-h-11 px-4" onclick={() => {
                peek.close();
                open = true;
            }} data-taxonomy-open-tree>
            {$_('taxonomy.open', { default: 'Open the family tree' })}
        </button>
    </section>
{/if}

<TaxonCard {peek} {facts} {subject} />

{#if open && lineage}
    <FamilyTreeDialog {lineage} {facts} {subject} onclose={() => (open = false)} />
{/if}
