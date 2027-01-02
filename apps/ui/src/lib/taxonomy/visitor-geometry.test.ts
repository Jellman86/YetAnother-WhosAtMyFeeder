import { describe, expect, it } from 'vitest';
import { liveVisitors } from '../test-support/live-visitors';
import { layoutTree } from './tree-layout';
import { alignColumns, columnPlan, fanPlan, TIP_COLUMN } from './visitor-geometry';
import { drawVisitors, indexVisitors, type DrawOptions } from './visitor-tree';

const index = indexVisitors(liveVisitors({ now: new Date('2027-01-02T12:00:00Z') }).taxa);
function aligned(overrides: Partial<DrawOptions> = {}) {
    const drawn = drawVisitors(index, { show: 'all', heard: false, chosen: new Set(), opened: new Set(), ...overrides });
    if (!drawn.root) throw new Error('nothing drawn');
    return alignColumns(layoutTree(drawn.root), drawn.junction);
}
const named = (layout: ReturnType<typeof aligned>, scientificName: string) => {
    const node = layout.nodes.find((entry) => entry.data.kind === 'taxon' && entry.data.taxon.scientific_name === scientificName);
    if (!node) throw new Error(`${scientificName} is not drawn`);
    return node;
};

describe('the columns of the tree', () => {
    it('puts each rank in its own column, and every animal in the last one', () => {
        const layout = aligned();
        expect(layout.columns).toEqual(['junction', 'class', 'order', 'suborder', 'family', 'genus', TIP_COLUMN]);
        expect(named(layout, 'Columbidae').depth).toBe(named(layout, 'Canidae').depth);
        expect(named(layout, 'Pica pica').depth).toBe(6);
        expect(named(layout, 'Corvus corone').depth).toBe(6);
        // A deer identified no further is one animal at the end of its branch, like a species.
        expect(named(layout, 'Cervidae').depth).toBe(6);
    });

    it('starts at the class when there is no junction above it', () => {
        expect(aligned({ show: 'birds' }).columns).toEqual(['class', 'order', 'family', 'genus', TIP_COLUMN]);
    });

    it('never puts a taxon level with or before the one above it, even at a rank it does not know', () => {
        const layout = aligned({ heard: true });
        const depth = new Map(layout.nodes.map((node) => [node.id, node.depth]));
        for (const node of layout.nodes) {
            if (node.parentId !== null) expect(node.depth).toBeGreaterThan(depth.get(node.parentId) ?? -1);
        }
    });
});

describe('the widths of the columns', () => {
    const labels = (layout: ReturnType<typeof aligned>) =>
        layout.nodes.map((node) => ({ column: node.depth, text: node.data.kind === 'taxon' ? (node.data.taxon.name ?? node.data.taxon.scientific_name) : '' }));

    it('gives spare room to the animals first, and fills the width it has', () => {
        const layout = aligned();
        const narrow = columnPlan(layout.columns, labels(layout), 40);
        const wide = columnPlan(layout.columns, labels(layout), 80);
        expect(wide.width).toBeCloseTo(80);
        expect(wide.tipWidth).toBeGreaterThan(narrow.tipWidth);
    });

    it('scrolls inside itself rather than squeeze the names', () => {
        const layout = aligned();
        const plan = columnPlan(layout.columns, labels(layout), 20);
        expect(plan.width).toBeGreaterThan(40);
        expect(plan.starts).toEqual([...plan.starts].sort((a, b) => a - b));
        expect(plan.starts[0]).toBe(0);
    });

    it('fits a real feeder beside the panel on a 1440px desktop', () => {
        // 744px of room at the standard text size, where one rem is about 14.5px.
        const layout = aligned();
        expect(columnPlan(layout.columns, labels(layout), 51).width).toBeLessThanOrEqual(51);
    });
});

describe('the fan', () => {
    it('fits the room it has while the animals stay far enough apart to choose', () => {
        const plan = fanPlan({ rows: 31, room: 52, label: 9 });
        expect(plan.size).toBeCloseTo(52);
        expect(plan.spacing).toBeGreaterThanOrEqual(1.75);
    });

    it('grows past the room rather than put animals on top of one another', () => {
        const plan = fanPlan({ rows: 90, room: 30, label: 9 });
        expect(plan.size).toBeGreaterThan(30);
        expect(plan.spacing).toBeGreaterThanOrEqual(1.75);
    });

    it('holds a single animal', () => {
        expect(fanPlan({ rows: 1, room: 30, label: 9 }).size).toBeGreaterThan(0);
    });
});
