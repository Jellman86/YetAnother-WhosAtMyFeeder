import { byRank } from './nomenclature';
import type { Layout, PlacedNode } from './tree-layout';
import type { TreeItem } from './visitor-tree';

/**
 * Where the family tree page puts its columns and its rings. Everything is in rem, so the drawing
 * grows with the reader's text size, and pure, so the widths can be tested without a browser.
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

export interface ColumnPlan {
    /** Where each column starts, and how wide the animals' column is. */
    starts: number[];
    tipWidth: number;
    width: number;
}

/** The room between a label and the next column, where its branches part. */
export const BRANCH_GAP = 1.5;
const JUNCTION_WIDTH = 1.25;
const CHARACTER = 0.45;
const LABEL_MIN = 3.25;
const LABEL_MAX = 9;
const TIP_MIN = 12.25;
const TIP_MAX = 20;

/** The narrowest a label can be and still sit on two lines, estimated from its letters. */
function labelWidth(text: string): number {
    const longestWord = Math.max(0, ...text.split(/[\s-]+/).map((word) => word.length));
    const characters = text.length <= 12 ? text.length : Math.max(longestWord, Math.ceil(text.length / 2) + 3);
    return Math.min(LABEL_MAX, Math.max(LABEL_MIN, characters * CHARACTER));
}

/**
 * Column widths for the room there is. Labels take what they need, the animals take the spare room
 * up to a comfortable width, and what is left spreads the branches out. Short of room, the tree
 * keeps its size and scrolls sideways inside its own frame.
 */
export function columnPlan(columns: readonly string[], labels: readonly { column: number; text: string }[], room: number): ColumnPlan {
    const widths = columns.slice(0, -1).map((name, index) => {
        if (name === JUNCTION_COLUMN) return JUNCTION_WIDTH;
        return Math.max(LABEL_MIN, ...labels.filter((label) => label.column === index).map((label) => labelWidth(label.text))) + BRANCH_GAP;
    });
    const needed = widths.reduce((sum, width) => sum + width, 0);
    const tipWidth = Math.min(TIP_MAX, Math.max(TIP_MIN, room - needed));
    const spread = widths.length > 0 ? Math.max(0, room - needed - tipWidth) / widths.length : 0;

    const starts = [0];
    for (const width of widths) starts.push(starts[starts.length - 1] + width + spread);
    return { starts, tipWidth, width: starts[starts.length - 1] + tipWidth };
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
