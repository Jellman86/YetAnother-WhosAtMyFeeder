import type { Taxon } from '../api/taxonomy';
import { byRank } from './nomenclature';

/**
 * Pure lineage shaping for the compact ladder (`TaxonomyLineage`): top-down ordering,
 * coarser-than-species rank handling and explicit missing-rank gaps.
 */

const PRINCIPAL_RANKS = ['kingdom', 'phylum', 'class', 'order', 'family', 'genus', 'species'] as const;
const LADDER_START_RANK = 'class';

type LadderStep =
    | { kind: 'taxon'; taxon: Taxon }
    | { kind: 'missing'; rank: string };

export interface LineageLadder {
    steps: LadderStep[];
    /** Non-null when the identification stops above species (e.g. genus, family, order, class, kingdom). */
    coarserRank: string | null;
    /** True when the highest recorded taxon is below kingdom and has no parent in the catalogue. */
    missingHigherRanks: boolean;
}

function principalIndex(rank: string): number {
    return PRINCIPAL_RANKS.indexOf(rank.trim().toLowerCase() as (typeof PRINCIPAL_RANKS)[number]);
}

/**
 * Order a lineage from the highest taxon down to the subject, respecting parent links first
 * (so intermediate ranks stay attached to their true parent) and falling back to rank order.
 */
function orderLineageTopDown(lineage: readonly Taxon[]): Taxon[] {
    if (lineage.length <= 1) return [...lineage];
    const byId = new Map<number, Taxon>(lineage.map((taxon) => [taxon.taxon_id, taxon]));
    const children = new Map<number, Taxon[]>();
    const roots: Taxon[] = [];

    for (const taxon of lineage) {
        if (taxon.parent_id != null && byId.has(taxon.parent_id) && taxon.parent_id !== taxon.taxon_id) {
            const list = children.get(taxon.parent_id) ?? [];
            list.push(taxon);
            children.set(taxon.parent_id, list);
        } else {
            roots.push(taxon);
        }
    }

    if (roots.length === 1) {
        const ordered: Taxon[] = [];
        const visited = new Set<number>();
        let current: Taxon | undefined = roots[0];
        while (current && !visited.has(current.taxon_id)) {
            visited.add(current.taxon_id);
            ordered.push(current);
            const nextList = children.get(current.taxon_id);
            current = nextList && nextList.length > 0 ? nextList[0] : undefined;
        }
        if (ordered.length === lineage.length) return ordered;
    }

    return [...lineage].sort(byRank);
}

/**
 * Build the compact principal-rank ladder shown in detection, Garden, and species cards.
 *
 * Keeps coarser-than-species identifications at their own rank without fabricating finer ranks,
 * surfaces explicit missing-rank rows when a principal rank between two recorded ranks is absent,
 * and flags when higher ancestry above the top taxon is unrecorded.
 */
export function buildLineageLadder(lineage: readonly Taxon[]): LineageLadder {
    const ordered = orderLineageTopDown(lineage);
    if (ordered.length === 0) {
        return { steps: [], coarserRank: null, missingHigherRanks: false };
    }

    const top = ordered[0];
    const subject = ordered[ordered.length - 1];
    const missingHigherRanks = top.rank.toLowerCase() !== 'kingdom' && top.parent_id == null;
    const coarserRank = subject.rank.toLowerCase() !== 'species' ? subject.rank.toLowerCase() : null;

    const principal = ordered.filter((taxon) => taxon.principal).sort(byRank);
    if (principal.length === 0) {
        return {
            steps: ordered.map((taxon) => ({ kind: 'taxon' as const, taxon })),
            coarserRank,
            missingHigherRanks
        };
    }

    const subjectPrincipalIdx = principalIndex(subject.rank);
    const startRankIdx = principalIndex(LADDER_START_RANK);
    // For kingdom or phylum identifications, start at that rank rather than hiding everything above class.
    const cutoffIdx =
        subjectPrincipalIdx >= 0 && subjectPrincipalIdx < startRankIdx ? subjectPrincipalIdx : startRankIdx;

    const visiblePrincipal = principal.filter((taxon) => {
        const idx = principalIndex(taxon.rank);
        return idx < 0 || idx >= cutoffIdx;
    });
    const shown = visiblePrincipal.length > 0 ? visiblePrincipal : [principal[principal.length - 1]];

    const steps: LadderStep[] = [];
    for (let i = 0; i < shown.length; i++) {
        const current = shown[i];
        if (i > 0) {
            const prevIdx = principalIndex(shown[i - 1].rank);
            const curIdx = principalIndex(current.rank);
            if (prevIdx >= 0 && curIdx > prevIdx + 1) {
                for (let gap = prevIdx + 1; gap < curIdx; gap++) {
                    steps.push({ kind: 'missing', rank: PRINCIPAL_RANKS[gap] });
                }
            }
        }
        steps.push({ kind: 'taxon', taxon: current });
    }

    // If the subject itself sits at a non-principal rank (e.g. subspecies/suborder), keep it at the end.
    if (!subject.principal && !steps.some((step) => step.kind === 'taxon' && step.taxon.taxon_id === subject.taxon_id)) {
        steps.push({ kind: 'taxon', taxon: subject });
    }

    return { steps, coarserRank, missingHigherRanks };
}
