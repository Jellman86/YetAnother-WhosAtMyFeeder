import type { TaxonVisitor } from '../api/taxonomy';
import type { VisitorIndex } from './visitor-tree';

export interface GroupVisitors {
    /** The species seen most, at most three. */
    most: TaxonVisitor[];
    /** The species seen most recently. */
    latest: TaxonVisitor | null;
    /** The species first seen this month, newest first. */
    fresh: TaxonVisitor[];
}

const MOST_SEEN = 3;

/** Who was seen of a group: every species beneath it with a visit here. */
export function groupVisitors(index: VisitorIndex, taxonId: number, fresh: ReadonlySet<number>): GroupVisitors {
    const seen: TaxonVisitor[] = [];
    const passed = new Set<number>();
    const waiting = [...index.children(taxonId)];
    for (let taxon = waiting.pop(); taxon; taxon = waiting.pop()) {
        if (passed.has(taxon.taxon_id)) continue;
        passed.add(taxon.taxon_id);
        if (taxon.rank === 'species' && taxon.visits > 0) seen.push(taxon);
        waiting.push(...index.children(taxon.taxon_id));
    }
    const newestBy = (key: 'first_seen' | 'last_seen') => (a: TaxonVisitor, b: TaxonVisitor) => (b[key] ?? '').localeCompare(a[key] ?? '');
    return {
        most: [...seen].sort((a, b) => b.visits - a.visits).slice(0, MOST_SEEN),
        latest: [...seen].sort(newestBy('last_seen'))[0] ?? null,
        fresh: seen.filter((taxon) => fresh.has(taxon.taxon_id)).sort(newestBy('first_seen'))
    };
}
