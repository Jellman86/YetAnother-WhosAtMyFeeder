import { describe, expect, it } from 'vitest';
import { liveVisitors } from '../test-support/live-visitors';
import { layoutTree } from './tree-layout';
import { alignColumns, branchPlan, fanPlan, TIP_COLUMN, type BranchNode } from './visitor-geometry';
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

describe('where the branches stand', () => {
    /** Letters as wide as a bold 12px sans on average, which is what the page draws names in. */
    const measure = { name: (text: string) => text.length * 0.45, detail: (text: string) => text.length * 0.4 };
    const GAP = 1.1;
    function plan(room: number, overrides: Partial<DrawOptions> = {}) {
        const layout = aligned(overrides);
        const nodes = layout.nodes.flatMap((node): BranchNode[] => {
            if (node.data.kind !== 'taxon' || node.data.taxon.rank === 'infraphylum' || node.parentId === null) return [];
            const { taxon } = node.data;
            const name = taxon.name ?? taxon.scientific_name;
            const tip = node.depth === layout.depth;
            return [{ id: node.id, parentId: node.parentId, column: node.depth, tip, name, detail: taxon.species_seen > 1 ? `${taxon.species_seen} species` : null }];
        });
        const drawn = branchPlan(layout.columns, nodes, room, measure);
        const at = (scientificName: string) => {
            const place = drawn.places.get(named(layout, scientificName).id);
            if (!place) throw new Error(`${scientificName} has no place`);
            return place;
        };
        return { ...drawn, nodes, at };
    }

    it('lines up classes, orders, families and animals, and keeps any other rank close to its parent', () => {
        const { at } = plan(54);
        expect(at('Columbidae').x).toBe(at('Canidae').x);
        expect(at('Passeriformes').x).toBe(at('Carnivora').x);
        expect(at('Vulpes vulpes').x).toBe(at('Pica pica').x);
        expect(at('Corvus').x).toBeLessThan(at('Pica pica').x);
        expect(at('Corvus').x).toBeGreaterThan(at('Corvidae').x);
    });

    it('never lets a name reach the branches beneath it', () => {
        for (const room of [20, 46, 54, 90]) {
            const { places, nodes } = plan(room, { heard: true });
            for (const node of nodes.filter((entry) => !entry.tip)) {
                const place = places.get(node.id);
                const longestWord = Math.max(...node.name.split(' ').map(measure.name));
                expect(place?.width).toBeGreaterThanOrEqual(longestWord);
                expect((place?.x ?? 0) + (place?.width ?? 0)).toBeLessThan(place?.parts ?? 0);
            }
        }
    });

    it('ends a name that breaks onto another line where its longest line ends, so its branch starts there', () => {
        const { at } = plan(54);
        // "Hawks, Eagles, New" over "World Vultures", or the break one word on: never the whole column.
        const name = 'Hawks, Eagles, New World Vultures';
        expect(at('Accipitriformes').width).toBeLessThanOrEqual(measure.name('Hawks, Eagles, New World') + 0.9);
        expect(at('Accipitriformes').width).toBeLessThan(measure.name(name));
        // One that fits on a line keeps it.
        expect(at('Galliformes').width).toBeGreaterThanOrEqual(measure.name('Gamebirds'));
    });

    it('fills the width it has, and gives spare room to the animals first', () => {
        expect(plan(54).width).toBeCloseTo(54);
        expect(plan(90).width).toBeCloseTo(90);
        expect(plan(50).at('Pica pica').width).toBeGreaterThan(plan(47).at('Pica pica').width);
        expect(plan(90).at('Pica pica').width).toBe(20);
    });

    it('fits a real feeder beside the panel on a 1280px desktop', () => {
        // 655px of room where one rem is 14px.
        expect(plan(46.5).width).toBeLessThanOrEqual(46.6);
    });

    it('scrolls inside itself rather than squeeze the names', () => {
        expect(plan(20).width).toBeGreaterThan(35);
        expect(plan(20).width).toBe(plan(10).width);
    });

    it('breaks names onto a third line when that is all it takes to fit', () => {
        const one = (room: number) => {
            const nodes: BranchNode[] = [
                { id: 'order', parentId: null, column: 0, tip: false, name: 'Woodpeckers, Toucans and Allies', detail: null },
                { id: 'animal', parentId: 'order', column: 1, tip: true, name: 'Great Spotted Woodpecker', detail: null }
            ];
            return branchPlan(['order', TIP_COLUMN], nodes, room, measure);
        };
        expect(one(21).width).toBeCloseTo(21);
        expect(one(21).places.get('order')?.width).toBeLessThan(one(100).places.get('order')?.width ?? 0);
    });

    it('makes room for the count beneath a short name', () => {
        const nodes: BranchNode[] = [
            { id: 'order', parentId: null, column: 0, tip: false, name: 'Auks', detail: '22 species' },
            { id: 'animal', parentId: 'order', column: 1, tip: true, name: 'Razorbill', detail: null }
        ];
        const place = branchPlan(['order', TIP_COLUMN], nodes, 10, measure).places;
        expect(place.get('order')?.width).toBeGreaterThanOrEqual(10 * 0.4);
        expect(place.get('animal')?.x).toBeCloseTo((place.get('order')?.width ?? 0) + GAP);
    });

    it('holds a single animal with nothing above it', () => {
        const only: BranchNode[] = [{ id: 'animal', parentId: null, column: 0, tip: true, name: 'Red Fox', detail: null }];
        expect(branchPlan([TIP_COLUMN], only, 30, measure).places.get('animal')?.x).toBe(0);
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
