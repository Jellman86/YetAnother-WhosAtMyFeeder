import type { Taxon } from '../api/taxonomy';
import type { PlacedNode } from './tree-layout';
import type { TreeItem } from './visitor-tree';

/**
 * Picking animals out of the family tree: which are chosen, which branches that lights, and what
 * the classification says two of them share. Pure, so the tree, the fan, the list and the panel
 * all tell the same story.
 */

/** One taxon chosen, or two animals compared. */
export interface TreeChoice {
    first: number | null;
    second: number | null;
}

export const NOTHING_CHOSEN: TreeChoice = { first: null, second: null };

/**
 * What choosing a taxon does. A second animal is compared with the first and a third takes the
 * second's place; choosing one that is already chosen lets it go. Only animals are compared, so a
 * group always stands alone.
 */
export function choose(choice: TreeChoice, taxonId: number, isAnimal: (taxonId: number) => boolean): TreeChoice {
    if (taxonId === choice.second) return { first: choice.first, second: null };
    if (taxonId === choice.first) return { first: choice.second, second: null };
    if (choice.first === null || !isAnimal(taxonId) || !isAnimal(choice.first)) return { first: taxonId, second: null };
    return { first: choice.first, second: taxonId };
}

/** What is left of a choice an address made, once the tree knows which taxa it holds. */
export function settleChoice(
    choice: TreeChoice,
    isHeld: (taxonId: number) => boolean,
    isAnimal: (taxonId: number) => boolean
): TreeChoice {
    const [first, second] = [choice.first, choice.second].filter((id): id is number => id !== null && isHeld(id));
    if (first === undefined) return NOTHING_CHOSEN;
    const compared = second !== undefined && second !== first && isAnimal(first) && isAnimal(second);
    return { first, second: compared ? second : null };
}

/** The ranks a reader knows, from the top down: the first at which two animals differ is the one named. */
const PARTING_RANKS = ['kingdom', 'phylum', 'class', 'order', 'family', 'genus'] as const;
export type PartingRank = (typeof PARTING_RANKS)[number];

export interface TaxonComparison {
    /** The group they both belong to, or null when the catalogue holds none. */
    shared: Taxon | null;
    parted: { rank: PartingRank; first: Taxon; second: Taxon } | null;
    /** One of the two is itself the group that holds the other. */
    contains: 'first' | 'second' | null;
}

/**
 * Compares two lineages, each from the kingdom down. The shared group is the lowest one the
 * drawing shows, so the words name the group that is ringed.
 */
export function compareTaxa(
    first: readonly Taxon[],
    second: readonly Taxon[],
    isDrawn: (taxonId: number) => boolean
): TaxonComparison {
    const inSecond = new Set(second.map((taxon) => taxon.taxon_id));
    const common = first.filter((taxon) => inSecond.has(taxon.taxon_id));
    const shared = common.filter((taxon) => isDrawn(taxon.taxon_id)).at(-1) ?? common.at(-1) ?? null;
    if (!shared) return { shared: null, parted: null, contains: null };

    const lowest = common[common.length - 1].taxon_id;
    if (first.at(-1)?.taxon_id === lowest) return { shared, parted: null, contains: 'first' };
    if (second.at(-1)?.taxon_id === lowest) return { shared, parted: null, contains: 'second' };

    for (const rank of PARTING_RANKS) {
        const a = first.find((taxon) => taxon.rank === rank);
        const b = second.find((taxon) => taxon.rank === rank);
        if (a && b && a.taxon_id !== b.taxon_id) return { shared, parted: { rank, first: a, second: b }, contains: null };
    }
    return { shared, parted: null, contains: null };
}

/** How one node stands out. Each is also said in words or shape, never by colour alone. */
export interface NodeLight {
    /** The branch it lies on: the first animal's, the second's, or the part they share. */
    path: 'first' | 'second' | 'both' | null;
    chosen: 'first' | 'second' | null;
    /** The group where two compared animals meet. */
    shared: boolean;
    dimmed: boolean;
}

/**
 * What is lit in the drawing. `fresh` holds the animals new this month while that switch is on;
 * something chosen takes over from it, because it is the later question.
 */
export function lightTree(
    nodes: readonly PlacedNode<TreeItem>[],
    trunk: ReadonlySet<number>,
    choice: TreeChoice,
    fresh: ReadonlySet<number> | null
): Map<string, NodeLight> {
    const parentOf = new Map(nodes.map((node) => [node.id, node.parentId]));
    const upFrom = (id: string): string[] => {
        const line: string[] = [];
        for (let at: string | null | undefined = id; at != null && parentOf.has(at); at = parentOf.get(at)) line.push(at);
        return line;
    };
    const pathTo = (taxonId: number | null): Set<string> => new Set(taxonId === null ? [] : upFrom(`taxon:${taxonId}`));
    const first = pathTo(choice.first);
    const second = pathTo(choice.second);

    // A group lights everything beneath it, and a rank above the drawing holds all of it.
    if (choice.first !== null && choice.second === null) {
        const everything = trunk.has(choice.first);
        const top = `taxon:${choice.first}`;
        for (const node of nodes) if (everything || upFrom(node.id).includes(top)) first.add(node.id);
    }
    const bright = new Set<string>();
    if (choice.first === null && fresh) {
        for (const node of nodes) {
            if (node.data.kind === 'taxon' && fresh.has(node.data.taxon.taxon_id)) upFrom(node.id).forEach((id) => bright.add(id));
        }
    }

    // Parents come before children, so the last node on both paths is the group where they meet.
    const meeting = choice.second === null ? undefined : nodes.filter((node) => first.has(node.id) && second.has(node.id)).at(-1);
    return new Map(
        nodes.map((node): [string, NodeLight] => {
            const onFirst = first.has(node.id);
            const onSecond = second.has(node.id);
            const path = onFirst && onSecond ? 'both' : onFirst ? 'first' : onSecond ? 'second' : null;
            const chosen = node.id === `taxon:${choice.first}` ? 'first' : node.id === `taxon:${choice.second}` ? 'second' : null;
            const dimmed = choice.first !== null ? path === null : fresh !== null && !bright.has(node.id);
            return [node.id, { path, chosen, shared: node === meeting, dimmed }];
        })
    );
}
