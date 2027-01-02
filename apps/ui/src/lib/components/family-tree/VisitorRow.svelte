<script lang="ts">
    import type { TaxonVisitor } from '../../api/taxonomy';
    import { currentNamingStyle } from '../../taxonomy/naming-style';
    import { taxonNames } from '../../taxonomy/nomenclature';
    import { ownPhoto } from '../../taxonomy/taxon-facts';
    import { recordOf } from '../../taxonomy/visitor-tree';
    import type { TaxonFactsStore } from '../../utils/taxon-facts.svelte';
    import TaxonNameText from '../TaxonNameText.svelte';
    import TreePhoto from './TreePhoto.svelte';

    /** One visitor in the panel: its photograph, its name and one fact. Choosing it finds it in the tree. */
    interface Props {
        taxon: TaxonVisitor;
        facts: TaxonFactsStore;
        detail: string;
        onchoose: (taxonId: number) => void;
    }

    let { taxon, facts, detail, onchoose }: Props = $props();
</script>

<button
    type="button"
    class="-mx-2 flex min-h-11 items-center gap-3 rounded-xl px-2 py-1 text-left focus-ring hover:bg-surface-raised"
    onclick={() => onchoose(taxon.taxon_id)}
    data-tree-visitor={taxon.taxon_id}
>
    <TreePhoto record={recordOf(taxon)} url={ownPhoto(facts.get(taxon.taxon_id))?.url ?? null} size={2.5} />
    <span class="min-w-0">
        <TaxonNameText name={taxonNames(taxon, currentNamingStyle()).primary} class="block text-sm font-medium leading-tight text-strong wrap-break-word" />
        <span class="block text-xs tabular-nums text-muted">{detail}</span>
    </span>
</button>
