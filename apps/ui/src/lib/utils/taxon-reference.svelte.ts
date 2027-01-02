import { untrack } from 'svelte';
import type { Taxon } from '../api/taxonomy';
import { iucnCategory, type IucnCategory } from '../taxonomy/taxon-facts';
import { groupReference, speciesReference, type TaxonReference } from './taxon-pictures';
import { speciesOtherNames, type OtherNamesResult } from './taxon-facts.svelte';

/** The rank a summary can be asked for by name; a genus can share its name with a plant, so it is not one. */
function describedRank(taxon: Taxon): 'species' | 'family' | 'order' | null {
    return taxon.rank === 'species' || taxon.rank === 'family' || taxon.rank === 'order' ? taxon.rank : null;
}

/**
 * The reference detail of whichever taxon a surface is describing: its photograph, summary and
 * IUCN category, and a species' names in other languages. One for the card a name opens and one
 * for the family tree's panel, so both look things up, wait and fail the same way.
 *
 * Made while a component initialises. An answer for a taxon the reader has moved on from is dropped.
 */
export class TaxonReferenceReader {
    private readonly taxon: () => Taxon | null;
    private picture = $state.raw<{ key: string; reference: TaxonReference | null } | null>(null);
    private otherNames = $state.raw<{ id: number; result: OtherNamesResult | null } | null>(null);

    // Keyed by the name, not the taxon object: hovering or pinning the same species hands over a new
    // object, and looking it up again for that once stranded the card loading.
    private readonly key = $derived.by(() => {
        const taxon = this.taxon();
        const rank = taxon && describedRank(taxon);
        return taxon && rank ? `${rank}:${taxon.scientific_name}` : null;
    });
    private readonly namesId = $derived.by(() => {
        const taxon = this.taxon();
        return taxon?.rank === 'species' ? taxon.taxon_id : null;
    });

    /** Whether this taxon is one a reference can be asked about at all. */
    readonly described = $derived(this.key !== null);
    readonly reference = $derived(this.picture && this.picture.key === this.key ? this.picture.reference : null);
    readonly loading = $derived(this.described && this.reference === null);
    readonly names = $derived(this.otherNames && this.otherNames.id === this.namesId ? this.otherNames.result : null);
    readonly conservation: IucnCategory | null = $derived(
        this.namesId !== null && this.reference?.state === 'ready' ? iucnCategory(this.reference.conservation) : null
    );

    constructor(taxon: () => Taxon | null) {
        this.taxon = taxon;
        $effect(() => {
            const key = this.key;
            if (!key || untrack(() => this.picture?.key) === key) return;
            this.picture = { key, reference: null };
            const separator = key.indexOf(':');
            const rank = key.slice(0, separator);
            const name = key.slice(separator + 1);
            void (rank === 'family' || rank === 'order' ? groupReference(name, rank) : speciesReference(name)).then((reference) => {
                if (this.picture?.key === key) this.picture = { key, reference };
            });
        });
        $effect(() => {
            const id = this.namesId;
            if (id === null || untrack(() => this.otherNames?.id) === id) return;
            this.otherNames = { id, result: null };
            void speciesOtherNames(id).then((result) => {
                if (this.otherNames?.id === id) this.otherNames = { id, result };
            });
        });
    }
}
