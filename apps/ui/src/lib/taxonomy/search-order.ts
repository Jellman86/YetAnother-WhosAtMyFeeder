import type { TaxonSearchHit } from '../api/taxonomy';
import type { DrawnTaxon } from './visitor-tree';

const ORDER: Record<DrawnTaxon['record'], number> = { seen: 0, heard: 1, none: 2 };

/** Search results with what was recorded here first, each part in the order the search gave it. */
export function recordedFirst(hits: readonly TaxonSearchHit[], recordOf: (taxonId: number) => DrawnTaxon['record']): TaxonSearchHit[] {
    return hits
        .map((hit, index) => ({ hit, index, place: ORDER[recordOf(hit.taxon.taxon_id)] }))
        .sort((a, b) => a.place - b.place || a.index - b.index)
        .map(({ hit }) => hit);
}
