import type { Taxon } from '../api/taxonomy';
import { byRank } from './nomenclature';

/**
 * Pure lineage shaping for the compact ladder (`TaxonomyLineage`) and the full family tree
 * (`FamilyTreeDialog`): top-down ordering, coarser-than-species rank handling, explicit
 * missing-rank gaps, and search-target path extraction.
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

export interface TreeLineage {
    /** Principal ranks strictly above the tree's root (typically Kingdom and Phylum). */
    above: Taxon[];
    /** The root shown in the interactive tree (Class when present, else the top recorded taxon). */
    root: Taxon | null;
    /** Every taxon from `root` down to `current`, including intermediate non-principal ranks below class. */
    pathTaxa: Taxon[];
    /** The subject taxon the tree was opened for (at its actual rank). */
    current: Taxon | null;
    /** True when ancestry above the highest recorded taxon is unrecorded in the catalogue. */
    missingHigherRanks: boolean;
}

export interface SearchHighlight {
    targetId: number;
    /** Taxon ids from the open tree's root down to the matched taxon (inclusive). */
    pathIds: ReadonlySet<number>;
    /** Expandable ancestor ids from the open tree's root down to the matched taxon's parent. */
    ancestorsToExpand: number[];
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

/**
 * Split a lineage into the header breadcrumb above class and the connected path inside the tree.
 *
 * Intermediate non-principal ranks above class (such as Vertebrata through Tetrapoda) collapse out
 * of the breadcrumb, while intermediate ranks below class (such as Theria, Eutheria, Caniformia)
 * stay on `pathTaxa` so parent-child branch fetches connect continuously from root to subject.
 */
export function buildTreeLineage(lineage: readonly Taxon[]): TreeLineage {
    const ordered = orderLineageTopDown(lineage);
    if (ordered.length === 0) {
        return { above: [], root: null, pathTaxa: [], current: null, missingHigherRanks: false };
    }

    const top = ordered[0];
    const missingHigherRanks = top.rank.toLowerCase() !== 'kingdom' && top.parent_id == null;
    const classIndex = ordered.findIndex((taxon) => taxon.rank.toLowerCase() === 'class');
    const rootIndex = classIndex >= 0 ? classIndex : 0;
    const above = ordered.slice(0, rootIndex).filter((taxon) => taxon.principal);
    const pathTaxa = ordered.slice(rootIndex);

    return {
        above,
        root: pathTaxa[0] ?? null,
        pathTaxa,
        current: pathTaxa[pathTaxa.length - 1] ?? null,
        missingHigherRanks
    };
}

/**
 * Extract the path and expandable ancestors from an open tree's root down to a search match.
 * Returns null when the matched taxon is outside the open tree's subtree.
 */
export function extractSearchHighlight(targetLineage: readonly Taxon[], rootId: number): SearchHighlight | null {
    const ordered = orderLineageTopDown(targetLineage);
    const rootIndex = ordered.findIndex((taxon) => taxon.taxon_id === rootId);
    if (rootIndex < 0) return null;

    const slice = ordered.slice(rootIndex);
    const target = slice[slice.length - 1];
    if (!target) return null;

    const pathIds = new Set(slice.map((taxon) => taxon.taxon_id));
    // Expand every ancestor above the target so the target itself becomes visible without auto-opening
    // the target's own children unless it is already open.
    const ancestorsToExpand = slice
        .slice(0, -1)
        .filter((taxon) => taxon.rank.toLowerCase() !== 'species')
        .map((taxon) => taxon.taxon_id);

    return {
        targetId: target.taxon_id,
        pathIds,
        ancestorsToExpand
    };
}
