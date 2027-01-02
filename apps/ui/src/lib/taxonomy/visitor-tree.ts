import type { Taxon, TaxonVisitor, TaxonVisitors } from '../api/taxonomy';
import type { LayoutInput } from './tree-layout';

/**
 * Which taxa the family tree page draws. Everything recorded here is one tree, but most of a
 * classification is a line with no fork, so only what a reader navigates by is drawn: class,
 * order, family and species, and any other rank where it parts two animals shown.
 *
 * Pure: the page passes in what it read and what is switched on, and draws what comes back.
 */

export type TreeShow = 'all' | 'birds' | 'animals';

export interface VisitorIndex {
    taxa: readonly TaxonVisitor[];
    get(taxonId: number): TaxonVisitor | undefined;
    children(taxonId: number | null): readonly TaxonVisitor[];
    /** From the kingdom down to the taxon itself; empty for one that is not held. */
    lineage(taxonId: number): TaxonVisitor[];
    isBird(taxonId: number): boolean;
}

export interface DrawnTaxon {
    kind: 'taxon';
    taxon: TaxonVisitor;
    /** A species, or a group an identification stopped at: one animal at the end of a branch. */
    animal: boolean;
    /** It stands for visits identified as this group and no further. */
    stopped: boolean;
    record: 'seen' | 'heard' | 'none';
    /** Species drawn at or beneath it that were recorded here. */
    species: number;
    /** Ranks between this and the drawn taxon above it, which are named in the panel instead. */
    folded: readonly TaxonVisitor[];
}

/** `life` joins kingdoms that share no group in the catalogue. It is not a taxon and cannot be chosen. */
export type TreeItem = DrawnTaxon | { kind: 'life' };

export interface DrawOptions {
    show: TreeShow;
    /** Draw the birds that were heard and never seen. */
    heard: boolean;
    /** Always drawn, whatever the switches say. */
    chosen: ReadonlySet<number>;
    /** Groups whose every species is drawn, recorded here or not. */
    opened: ReadonlySet<number>;
}

export interface DrawnVisitors {
    /** The ranks above the drawing, from the kingdom down: a line with no fork, written as text. */
    trunk: TaxonVisitor[];
    root: LayoutInput<TreeItem> | null;
    /** The root only joins classes, so it is named with the trunk and not beside its marker. */
    junction: boolean;
}

const ALWAYS_DRAWN = new Set(['class', 'order', 'family', 'species']);

function isBirdClass(taxon: Taxon): boolean {
    return taxon.rank === 'class' && taxon.scientific_name === 'Aves';
}

/** A taxon that was never recorded here, held with the same fields as one that was. */
function unrecorded(taxon: Taxon): TaxonVisitor {
    return { ...taxon, visits: 0, species_seen: 0, sources: [], heard: null };
}

/**
 * What was read, ready to walk. `added` holds lineages a search found and groups opened in full;
 * they never replace what was recorded here. A group listed whole takes the source's own order.
 */
export function indexVisitors(visitors: readonly TaxonVisitor[], added: readonly (readonly Taxon[])[] = []): VisitorIndex {
    const byId = new Map(visitors.map((taxon) => [taxon.taxon_id, taxon]));
    for (const taxon of added.flat()) {
        if (!byId.has(taxon.taxon_id)) byId.set(taxon.taxon_id, unrecorded(taxon));
    }

    const childrenOf = new Map<number | null, TaxonVisitor[]>();
    for (const taxon of byId.values()) {
        const parentId = taxon.parent_id ?? null;
        const parent = parentId !== null && byId.has(parentId) ? parentId : null;
        childrenOf.set(parent, [...(childrenOf.get(parent) ?? []), taxon]);
    }
    for (const list of added) {
        const place = new Map(list.map((taxon, index) => [taxon.taxon_id, index]));
        for (const siblings of childrenOf.values()) {
            if (siblings.length > 1 && siblings.every((taxon) => place.has(taxon.taxon_id))) {
                siblings.sort((a, b) => (place.get(a.taxon_id) ?? 0) - (place.get(b.taxon_id) ?? 0));
            }
        }
    }

    function lineage(taxonId: number): TaxonVisitor[] {
        const line: TaxonVisitor[] = [];
        const passed = new Set<number>();
        for (let taxon = byId.get(taxonId); taxon && !passed.has(taxon.taxon_id); ) {
            passed.add(taxon.taxon_id);
            line.unshift(taxon);
            taxon = taxon.parent_id == null ? undefined : byId.get(taxon.parent_id);
        }
        return line;
    }

    // This is a bird feeder: birds come first, and whatever else called comes after them.
    const birds = [...byId.values()].find(isBirdClass);
    for (const taxon of birds ? lineage(birds.taxon_id) : []) {
        childrenOf.get(taxon.parent_id ?? null)?.sort((a, b) => Number(b === taxon) - Number(a === taxon));
    }

    return {
        taxa: [...byId.values()],
        get: (taxonId) => byId.get(taxonId),
        children: (taxonId) => childrenOf.get(taxonId) ?? [],
        lineage,
        isBird: (taxonId) => lineage(taxonId).some(isBirdClass)
    };
}

export function recordOf(taxon: TaxonVisitor): DrawnTaxon['record'] {
    if (taxon.visits > 0) return 'seen';
    return (taxon.heard ?? 0) > 0 ? 'heard' : 'none';
}

/**
 * One animal and not a group of them: a species, or a group some visits were identified as when
 * nothing beneath it was ever seen. Only animals are compared with each other.
 */
export function isAnimal(taxon: TaxonVisitor): boolean {
    return taxon.rank === 'species' || (Boolean(taxon.stopped_here) && taxon.species_seen === 0);
}

/** A taxon that has something to show: itself, or what is beneath it. */
interface Branch {
    taxon: TaxonVisitor;
    branches: Branch[];
    /** Visits that were identified as this group and no further are shown with it. */
    stopped: boolean;
}

function shownBranches(index: VisitorIndex, { show, heard, chosen, opened }: DrawOptions): Branch[] {
    function branch(taxon: TaxonVisitor, inBirds: boolean, inOpened: boolean): Branch | null {
        const bird = inBirds || isBirdClass(taxon);
        const open = inOpened || opened.has(taxon.taxon_id);
        const wanted = show === 'all' || (show === 'birds') === bird;
        const branches = index
            .children(taxon.taxon_id)
            .map((child) => branch(child, bird, open))
            .filter((child) => child !== null);
        const stopped = wanted && Boolean(taxon.stopped_here);
        if (branches.length > 0 || stopped || chosen.has(taxon.taxon_id)) return { taxon, branches, stopped };
        if (taxon.rank !== 'species') return null;
        const record = recordOf(taxon);
        const shown = wanted && (record === 'seen' || (record === 'heard' && heard) || open);
        return shown ? { taxon, branches, stopped } : null;
    }
    return index
        .children(null)
        .map((taxon) => branch(taxon, false, false))
        .filter((child) => child !== null);
}

/** Each taxon from the top down to the first that forks or ends, which is where the drawing can start. */
function singleLine(top: Branch): Branch[] {
    const line = [top];
    for (let last = top; last.branches.length === 1 && !last.stopped; ) {
        last = last.branches[0];
        line.push(last);
    }
    return line;
}

function drawBranch(start: Branch, chosen: ReadonlySet<number>): LayoutInput<TreeItem> {
    const speciesIn = ({ taxon, branches }: Branch): number =>
        taxon.rank === 'species' ? Number(recordOf(taxon) !== 'none') : branches.reduce((sum, child) => sum + speciesIn(child), 0);

    function drawn(branch: Branch, folded: readonly TaxonVisitor[]): LayoutInput<TreeItem> {
        const { taxon, branches, stopped } = branch;
        const ends = branches.length === 0;
        const item: DrawnTaxon = {
            kind: 'taxon',
            taxon,
            animal: taxon.rank === 'species' || (stopped && ends),
            stopped: stopped && ends,
            record: recordOf(taxon),
            species: speciesIn(branch),
            folded
        };
        const alone = branches.length === 1 && !stopped;
        const children = branches.flatMap((child) => beneath(child, [], alone));
        if (stopped && !ends) {
            children.push({
                id: `stopped:${taxon.taxon_id}`,
                data: { ...item, animal: true, stopped: true, record: 'seen', species: 0, folded: [] },
                children: []
            });
        }
        return { id: `taxon:${taxon.taxon_id}`, data: item, children };
    }

    /** `alone`: the drawn taxon above holds nothing but this, so a fork here is that taxon's own. */
    function beneath(child: Branch, folded: readonly TaxonVisitor[], alone: boolean): LayoutInput<TreeItem>[] {
        const ways = child.branches.length + (child.stopped ? 1 : 0);
        const kept =
            ALWAYS_DRAWN.has(child.taxon.rank) ||
            chosen.has(child.taxon.taxon_id) ||
            child.stopped ||
            child.branches.length === 0 ||
            (ways > 1 && !alone);
        if (kept) return [drawn(child, folded)];
        return child.branches.flatMap((next) => beneath(next, [...folded, child.taxon], alone && ways === 1));
    }

    return drawn(start, []);
}

export function drawVisitors(index: VisitorIndex, options: DrawOptions): DrawnVisitors {
    const tops = shownBranches(index, options);
    if (tops.length === 0) return { trunk: [], root: null, junction: false };
    if (tops.length > 1) {
        // Nothing holds two kingdoms, so each starts at the first place it forks or ends.
        const children = tops.map((top) => {
            const line = singleLine(top);
            return drawBranch(line[line.length - 1], options.chosen);
        });
        return { trunk: [], root: { id: 'life', data: { kind: 'life' }, children }, junction: true };
    }

    const line = singleLine(tops[0]);
    const classAt = line.findIndex(({ taxon }) => taxon.rank === 'class');
    const start = classAt >= 0 ? classAt : line.length - 1;
    const root = drawBranch(line[start], options.chosen);
    return {
        trunk: line.slice(0, start).map(({ taxon }) => taxon),
        root,
        junction: classAt < 0 && root.children.length > 0 && !ALWAYS_DRAWN.has(line[start].taxon.rank)
    };
}

export interface VisitorSummary {
    animals: number;
    birds: number;
    others: number;
    /** The species whose first visit here is the most recent. Null where only part of the history can be seen. */
    newest: TaxonVisitor | null;
}

/** Species seen here. One that was only heard, or identified no further than a group, is not counted. */
export function summariseVisitors(index: VisitorIndex, scope: TaxonVisitors['scope']): VisitorSummary {
    const seen = index.taxa.filter((taxon) => taxon.rank === 'species' && taxon.visits > 0);
    const birds = seen.filter((taxon) => index.isBird(taxon.taxon_id)).length;
    // In a shared window a first visit is only the first of those days, which says nothing of who is new.
    const newest = (scope === 'all' ? seen : []).reduce<TaxonVisitor | null>(
        (latest, taxon) => (taxon.first_seen && (!latest?.first_seen || taxon.first_seen > latest.first_seen) ? taxon : latest),
        null
    );
    return { animals: seen.length, birds, others: seen.length - birds, newest };
}
