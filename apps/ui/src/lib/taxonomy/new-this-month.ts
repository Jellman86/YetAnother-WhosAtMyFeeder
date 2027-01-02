import type { TaxonVisitor } from '../api/taxonomy';

const DAY_MS = 86_400_000;
/** How long an animal counts as new, and how much history must come before that for "new" to mean anything. */
export const NEW_FOR_DAYS = 30;

/**
 * The species first seen here in the last 30 days, or null when that cannot be told.
 *
 * It can be told only when the history the reader can see began at least 30 days before those 30.
 * On a fresh install, or for a visitor who is shared a week, every animal would be new.
 */
export function newThisMonth(
    taxa: readonly Pick<TaxonVisitor, 'taxon_id' | 'rank' | 'visits' | 'first_seen'>[],
    now: Date
): ReadonlySet<number> | null {
    const since = now.getTime() - NEW_FOR_DAYS * DAY_MS;
    const firstSeen = taxa.flatMap((taxon) => {
        const at = taxon.visits > 0 && taxon.first_seen ? Date.parse(taxon.first_seen) : Number.NaN;
        return Number.isNaN(at) ? [] : [{ taxon, at }];
    });
    const began = Math.min(...firstSeen.map(({ at }) => at));
    if (firstSeen.length === 0 || began > since - NEW_FOR_DAYS * DAY_MS) return null;
    return new Set(firstSeen.filter(({ taxon, at }) => taxon.rank === 'species' && at >= since).map(({ taxon }) => taxon.taxon_id));
}
