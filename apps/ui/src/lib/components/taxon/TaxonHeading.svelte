<script lang="ts">
    import { _ } from 'svelte-i18n';
    import type { Taxon } from '../../api/taxonomy';
    import { currentNamingStyle } from '../../taxonomy/naming-style';
    import { taxonNames } from '../../taxonomy/nomenclature';
    import { authorityText } from '../../taxonomy/taxon-facts';
    import TaxonNameText from '../TaxonNameText.svelte';

    /**
     * What a taxon is called, set like a specimen label: its rank, the name the reader sees first,
     * the other one beneath it, and who named it, beside the scientific name that is theirs.
     */
    interface Props {
        taxon: Taxon;
        /** Words after the rank, such as "This bird". */
        note?: string | null;
        /** The heading level where the name titles a section of the page; plain text in a card. */
        level?: 2 | 3;
    }

    let { taxon, note = null, level }: Props = $props();

    const names = $derived(taxonNames(taxon, currentNamingStyle()));
    const authority = $derived(authorityText(taxon.authorship));
</script>

{#snippet authorityAfter(kind: 'common' | 'scientific')}
    {#if authority && kind === 'scientific'}<span class="font-normal not-italic text-muted" data-taxon-authority>{` ${authority}`}</span>{/if}
{/snippet}

<header class="min-w-0 space-y-0.5">
    <p class="taxon-rank" data-taxon-card-rank>
        {$_(`taxonomy.rank.${taxon.rank}`, { default: taxon.rank })}{#if note}<span class="font-normal normal-case tracking-normal">{` · ${note}`}</span>{/if}
    </p>
    <svelte:element this={level ? `h${level}` : 'p'} class="font-display text-lg font-bold leading-snug text-strong wrap-break-word">
        <TaxonNameText name={names.primary} />{@render authorityAfter(names.primary.kind)}
    </svelte:element>
    {#if names.secondary}
        <p class="text-sm text-muted wrap-break-word">
            <TaxonNameText name={names.secondary} />{@render authorityAfter(names.secondary.kind)}
        </p>
    {/if}
</header>
