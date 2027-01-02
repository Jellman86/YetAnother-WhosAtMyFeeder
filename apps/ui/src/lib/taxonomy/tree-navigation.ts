/**
 * Keyboard movement and connector lines for the family tree, as the WAI-ARIA tree pattern
 * describes them. Pure, so the tree, the fan and the outline move the same way.
 *
 * Nodes arrive in reading order: each parent before its children, children in source order.
 */

export interface NavigableNode {
    id: string;
    parentId: string | null;
    depth: number;
}

/**
 * The node a key moves to from the focused one, or null when it moves nowhere. Up and Down step
 * through the nodes, Home and End jump to the ends, Right steps into a group and Left out of one.
 * Every group is drawn open, so there is nothing for a key to open or close.
 */
export function treeKeyTarget(nodes: readonly NavigableNode[], focusedId: string, key: string): string | null {
    const index = nodes.findIndex((node) => node.id === focusedId);
    if (index < 0) return null;
    switch (key) {
        case 'ArrowDown':
            return nodes[index + 1]?.id ?? null;
        case 'ArrowUp':
            return nodes[index - 1]?.id ?? null;
        case 'Home':
            return nodes[0].id;
        case 'End':
            return nodes[nodes.length - 1].id;
        case 'ArrowRight':
            return nodes[index + 1]?.parentId === focusedId ? nodes[index + 1].id : null;
        case 'ArrowLeft':
            return nodes[index].parentId;
        default:
            return null;
    }
}

/**
 * The connector in each indent column of an outline row. `line` carries an ancestor's bracket
 * past this row, `tee` and `last` join the row to its parent with or without later siblings.
 */
export type OutlineGuide = 'none' | 'line' | 'tee' | 'last';

export function outlineGuides(nodes: readonly NavigableNode[]): Map<string, OutlineGuide[]> {
    const lastChild = new Map<string | null, string>();
    const parentOf = new Map<string, string | null>();
    for (const node of nodes) {
        lastChild.set(node.parentId, node.id);
        parentOf.set(node.id, node.parentId);
    }
    const hasLaterSibling = (id: string): boolean => lastChild.get(parentOf.get(id) ?? null) !== id;

    const guides = new Map<string, OutlineGuide[]>();
    for (const node of nodes) {
        const columns: OutlineGuide[] = [];
        if (node.parentId !== null) columns.unshift(hasLaterSibling(node.id) ? 'tee' : 'last');
        // Each ancestor below the root keeps its bracket open while it has siblings still to come.
        let ancestor = node.parentId;
        while (ancestor !== null && parentOf.get(ancestor) !== null && parentOf.has(ancestor)) {
            columns.unshift(hasLaterSibling(ancestor) ? 'line' : 'none');
            ancestor = parentOf.get(ancestor) ?? null;
        }
        guides.set(node.id, columns);
    }
    return guides;
}
