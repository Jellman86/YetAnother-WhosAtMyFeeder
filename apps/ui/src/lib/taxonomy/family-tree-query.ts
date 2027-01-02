import type { TaxonVisitor } from '../api/taxonomy';
import { flag, oneOf, taxonId } from '../utils/address-values';
import type { TreeChoice } from './tree-choice';
import type { TreeShow } from './visitor-tree';

/**
 * The family tree page as an address, so a view can be linked, reloaded and gone back to. The
 * address is untrusted: whatever the page could not have written itself is ignored. Whether a
 * taxon it names is one the catalogue holds is settled once the tree has been read.
 */
export interface FamilyTreeQuery {
    choice: TreeChoice;
    show: TreeShow;
    /** Keep the animals new this month bright and dim the rest. */
    fresh: boolean;
    /** Draw the birds that were only heard. */
    heard: boolean;
}

const OWNED_KEYS = ['taxon', 'with', 'show', 'new', 'heard'] as const;
const SHOWN: readonly TreeShow[] = ['birds', 'animals'];

export function parseFamilyTreeQuery(search: string | URLSearchParams): FamilyTreeQuery {
    const params = new URLSearchParams(search);
    const first = taxonId(params.get('taxon'));
    const second = first === null ? null : taxonId(params.get('with'));
    return {
        choice: { first, second: second === first ? null : second },
        show: oneOf(params.get('show'), SHOWN) ?? 'all',
        fresh: flag(params.get('new')),
        heard: flag(params.get('heard'))
    };
}

/** The address search for this view without its leading `?`, keeping any key the page does not own. */
export function writeFamilyTreeQuery(current: string | URLSearchParams, query: FamilyTreeQuery): string {
    const params = new URLSearchParams(current);
    for (const key of OWNED_KEYS) params.delete(key);
    const { first, second } = query.choice;
    if (first !== null) params.set('taxon', String(first));
    if (first !== null && second !== null) params.set('with', String(second));
    if (query.show !== 'all') params.set('show', query.show);
    if (query.fresh) params.set('new', '1');
    if (query.heard) params.set('heard', '1');
    return params.toString();
}

/** The page, with one taxon chosen when a record or a species opens it. */
export function familyTreePath(chosen?: number | null): string {
    return chosen == null ? '/family-tree' : `/family-tree?taxon=${chosen}`;
}

/**
 * The Explorer on everything captured at or beneath a taxon, over all dates, or null where there
 * is nothing to open. It names the visitors to show, because the Explorer otherwise keeps the
 * choice this device last made and could hide them.
 */
export function capturesPath(taxon: Pick<TaxonVisitor, 'taxon_id' | 'visits' | 'sources'>): string | null {
    if (taxon.visits <= 0) return null;
    const birds = taxon.sources.includes('camera');
    const garden = taxon.sources.includes('garden');
    return `/events?taxon=${taxon.taxon_id}&visitors=${birds && garden ? 'all' : garden ? 'garden' : 'birds'}`;
}
