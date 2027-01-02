import { byRank } from './nomenclature';
import type { Layout, PlacedNode } from './tree-layout';
import type { TreeItem } from './visitor-tree';

/**
 * Where the family tree page puts its branches and its rings. Everything is in rem, so the drawing
 * grows with the reader's text size, and pure: the browser's part is to measure words.
 */

/** The column every animal stands in, whatever depth its branch reached. */
export const TIP_COLUMN = 'animals';
/** The narrow first column of a tree whose classes meet above it. */
const JUNCTION_COLUMN = 'junction';

export interface AlignedLayout extends Layout<TreeItem> {
    /** Each node's `depth` is its place in this list: a rank, the junction, or the animals. */
    columns: string[];
    nodes: PlacedNode<TreeItem>[];
}

/**
 * One column per rank, and the animals all in the last one, so families line up with families
 * however many ranks the drawing folded away above them.
 */
export function alignColumns(layout: Layout<TreeItem>, junction: boolean): AlignedLayout {
    const parents = new Set(layout.nodes.map((node) => node.parentId));
    const isTip = (node: PlacedNode<TreeItem>): boolean => !parents.has(node.id);
    const ranks = [
        ...new Set(
            layout.nodes.flatMap((node) =>
                node.data.kind === 'taxon' && !isTip(node) && !(junction && node.parentId === null) ? [node.data.taxon.rank] : []
            )
        )
    ].sort((a, b) => byRank({ rank: a }, { rank: b }));
    const first = junction ? [JUNCTION_COLUMN] : [];

    const column = new Map<string, number>();
    let last = first.length + ranks.length - 1;
    for (const node of layout.nodes) {
        if (isTip(node)) continue;
        const above = node.parentId === null ? -1 : (column.get(node.parentId) ?? -1);
        const own = node.data.kind === 'taxon' && !(junction && node.parentId === null) ? first.length + ranks.indexOf(node.data.taxon.rank) : 0;
        // A source that files one rank beneath itself still has to read from left to right.
        const placed = Math.max(own, above + 1);
        column.set(node.id, placed);
        last = Math.max(last, placed);
    }
    const columns = [...first, ...ranks];
    while (columns.length <= last) columns.push('');
    columns.push(TIP_COLUMN);
    return {
        ...layout,
        columns,
        depth: columns.length - 1,
        nodes: layout.nodes.map((node) => ({ ...node, depth: column.get(node.id) ?? columns.length - 1 }))
    };
}

/** A node of the tree as it is written: a group's name with the small line beneath it, or an animal. */
export interface BranchNode {
    id: string;
    parentId: string | null;
    column: number;
    tip: boolean;
    name: string;
    detail: string | null;
}

/** How wide a text is drawn, in rem. The page measures with the reader's own typeface. */
export interface MeasureLabel {
    name: (text: string) => number;
    detail: (text: string) => number;
}

export interface BranchPlan {
    /** Where each node starts, where the branches beneath it part, and how wide its words may be. */
    places: Map<string, { x: number; parts: number; width: number }>;
    width: number;
}

/** The least room between a label and what hangs from it, where its branches part. */
const BRANCH_GAP = 1.1;
/** What stands either side of a name, so a branch never touches its letters. */
const LABEL_PADDING = 0.375;
const JUNCTION_WIDTH = 1.25;
const LABEL_MAX = 9;
const TIP_MIN = 13;
const TIP_MAX = 20;
/** A hair more than was measured, so rounding never pushes a word onto another line. */
const SLACK = 0.1;
/** Ranks that line up down the whole tree. Any other is drawn only where it forks, and stands close to its parent. */
const LINED_UP = new Set(['class', 'order', 'family']);

/** How many lines a text breaks into at a width, which a browser fills word by word. */
function linesAt(words: readonly string[], width: number, measure: (text: string) => number): number {
    let used = 1;
    let line = words[0];
    for (const word of words.slice(1)) {
        const fits = measure(`${line} ${word}`) <= width;
        if (!fits) used += 1;
        line = fits ? `${line} ${word}` : word;
    }
    return used;
}

/** The narrowest a text can be and still break into no more than this many lines. */
function narrowest(text: string, lines: number, measure: (text: string) => number): number {
    const words = text.split(/\s+/);
    const longestWord = Math.max(...words.map(measure));
    const runs = words.flatMap((_, from) => words.slice(from).map((_, count) => measure(words.slice(from, from + count + 1).join(' '))));
    return Math.min(...runs.filter((width) => width >= longestWord && linesAt(words, width, measure) <= lines));
}

/** The largest value from 0 to `most` whose tree is no wider than the room, found by halving. */
function largestThatFits(most: number, width: (value: number) => number, room: number): number {
    let [fits, over] = [0, most];
    if (width(over) <= room) return over;
    for (let step = 0; step < 24; step += 1) {
        const middle = (fits + over) / 2;
        if (width(middle) <= room) fits = middle;
        else over = middle;
    }
    return fits;
}

/**
 * Where each node of the tree stands for the room there is. Labels take what two lines need, the
 * animals take the spare room up to a comfortable width, and what is left spreads the branches out.
 * A little short of room, names break onto a third line; further short, the tree keeps its size and
 * scrolls sideways inside its own frame.
 */
export function branchPlan(columns: readonly string[], nodes: readonly BranchNode[], room: number, measure: MeasureLabel): BranchPlan {
    const labels = nodes.filter((node) => !node.tip).sort((a, b) => a.column - b.column);
    const start = columns[0] === JUNCTION_COLUMN ? JUNCTION_WIDTH : 0;
    const widths = (lines: number): Map<string, number> =>
        new Map(
            labels.map(({ id, name, detail }) => {
                const text = Math.max(narrowest(name, lines, measure.name), detail === null ? 0 : measure.detail(detail));
                return [id, Math.min(LABEL_MAX, text + SLACK) + 2 * LABEL_PADDING];
            })
        );

    function place(width: ReadonlyMap<string, number>, gap: number): { x: Map<string, number>; tips: number } {
        const x = new Map<string, number>();
        const end = (id: string | null): number => (id !== null && x.has(id) ? (x.get(id) ?? 0) + (width.get(id) ?? 0) + gap : start);
        columns.forEach((rank, column) => {
            const here = labels.filter((label) => label.column === column);
            const aligned = LINED_UP.has(rank) ? Math.max(...here.map((label) => end(label.parentId))) : null;
            for (const label of here) x.set(label.id, aligned ?? end(label.parentId));
        });
        return { x, tips: Math.max(start, ...labels.map((label) => end(label.id))) };
    }

    const easy = widths(2);
    const tight = widths(3);
    const between = (share: number): Map<string, number> =>
        new Map([...easy].map(([id, width]) => [id, (tight.get(id) ?? width) + (width - (tight.get(id) ?? width)) * share]));
    const forLabels = room - TIP_MIN;
    const squeezes = place(easy, BRANCH_GAP).tips > forLabels && place(tight, BRANCH_GAP).tips <= forLabels;
    const width = squeezes ? between(largestThatFits(1, (share) => place(between(share), BRANCH_GAP).tips, forLabels)) : easy;

    const closest = place(width, BRANCH_GAP).tips;
    const tipWidth = Math.min(TIP_MAX, Math.max(TIP_MIN, room - closest));
    const gap = labels.length > 0 ? BRANCH_GAP + largestThatFits(room, (spread) => place(width, BRANCH_GAP + spread).tips, room - tipWidth) : BRANCH_GAP;

    const { x, tips } = place(width, gap);
    const at = (node: BranchNode): number => x.get(node.id) ?? tips;
    const nearest = new Map<string, number>();
    for (const node of nodes) {
        if (node.parentId !== null) nearest.set(node.parentId, Math.min(nearest.get(node.parentId) ?? Infinity, at(node)));
    }
    /** As wide as its words on the lines they need: a name that wraps must not hold its branch away. */
    const labelWidth = ({ name, detail }: BranchNode, space: number): number => {
        const inner = space - 2 * LABEL_PADDING;
        const lines = linesAt(name.split(/\s+/), inner, measure.name);
        const text = Math.max(narrowest(name, lines, measure.name), detail === null ? 0 : measure.detail(detail));
        return Math.min(space, text + SLACK + 2 * LABEL_PADDING);
    };
    const places = new Map(
        nodes.map((node) => {
            const own = at(node);
            const parts = (nearest.get(node.id) ?? own) - BRANCH_GAP / 2;
            return [node.id, { x: own, parts, width: node.tip ? tipWidth : labelWidth(node, parts - BRANCH_GAP / 2 - own) }];
        })
    );
    return { places, width: tips + tipWidth };
}

export interface FanPlan {
    /** The side of the square the fan is drawn in, and how far its animals stand from its centre. */
    size: number;
    radius: number;
    /** Room between two neighbouring animals along the edge. */
    spacing: number;
}

/** The fan leaves a gap at its foot, so it opens upwards from its root. */
export const FAN_SWEEP = Math.PI * 1.75;
/** At least 24px at the smallest text size, the least a pointer target may be. */
const FAN_SPACING = 1.75;
const FAN_RADIUS_MIN = 9;

/** The fan that fills its room, or a larger one when its animals would otherwise touch. */
export function fanPlan({ rows, room, label }: { rows: number; room: number; label: number }): FanPlan {
    const gaps = Math.max(1, rows - 1);
    const radius = Math.max(room / 2 - label, (FAN_SPACING * gaps) / FAN_SWEEP, FAN_RADIUS_MIN);
    return { size: 2 * (radius + label), radius, spacing: (radius * FAN_SWEEP) / gaps };
}
