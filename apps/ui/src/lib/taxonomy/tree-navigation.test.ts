import { describe, expect, it } from 'vitest';
import { outlineGuides, treeKeyTarget, type NavigableNode } from './tree-navigation';

// Aves > (Passeriformes > (Corvidae, Prunellidae > Prunella), Columbiformes, Piciformes)
const nodes: NavigableNode[] = [
    { id: 'aves', parentId: null, depth: 0 },
    { id: 'passeriformes', parentId: 'aves', depth: 1 },
    { id: 'corvidae', parentId: 'passeriformes', depth: 2 },
    { id: 'prunellidae', parentId: 'passeriformes', depth: 2 },
    { id: 'prunella', parentId: 'prunellidae', depth: 3 },
    { id: 'columbiformes', parentId: 'aves', depth: 1 },
    { id: 'piciformes', parentId: 'aves', depth: 1 }
];

describe('moving through the family tree from the keyboard', () => {
    it('moves down and up through the nodes in reading order, stopping at the ends', () => {
        expect(treeKeyTarget(nodes, 'passeriformes', 'ArrowDown')).toBe('corvidae');
        expect(treeKeyTarget(nodes, 'prunella', 'ArrowDown')).toBe('columbiformes');
        expect(treeKeyTarget(nodes, 'corvidae', 'ArrowUp')).toBe('passeriformes');
        expect(treeKeyTarget(nodes, 'aves', 'ArrowUp')).toBeNull();
        expect(treeKeyTarget(nodes, 'piciformes', 'ArrowDown')).toBeNull();
    });

    it('jumps to the first and last node with Home and End', () => {
        expect(treeKeyTarget(nodes, 'prunella', 'Home')).toBe('aves');
        expect(treeKeyTarget(nodes, 'aves', 'End')).toBe('piciformes');
    });

    it('steps into a group with the right arrow, and out to its parent with the left', () => {
        expect(treeKeyTarget(nodes, 'prunellidae', 'ArrowRight')).toBe('prunella');
        expect(treeKeyTarget(nodes, 'prunella', 'ArrowRight')).toBeNull();
        expect(treeKeyTarget(nodes, 'corvidae', 'ArrowRight')).toBeNull();
        expect(treeKeyTarget(nodes, 'corvidae', 'ArrowLeft')).toBe('passeriformes');
        expect(treeKeyTarget(nodes, 'aves', 'ArrowLeft')).toBeNull();
    });

    it('ignores other keys and a node that is no longer shown', () => {
        expect(treeKeyTarget(nodes, 'aves', 'a')).toBeNull();
        expect(treeKeyTarget(nodes, 'gone', 'ArrowDown')).toBeNull();
    });
});

describe('the outline connector lines', () => {
    it('draws a tee for a node with later siblings, a corner for the last, and carries open lines down', () => {
        const guides = outlineGuides(nodes);
        expect(guides.get('aves')).toEqual([]);
        expect(guides.get('passeriformes')).toEqual(['tee']);
        expect(guides.get('corvidae')).toEqual(['line', 'tee']);
        expect(guides.get('prunellidae')).toEqual(['line', 'last']);
        expect(guides.get('prunella')).toEqual(['line', 'none', 'last']);
        expect(guides.get('columbiformes')).toEqual(['tee']);
        expect(guides.get('piciformes')).toEqual(['last']);
    });
});
