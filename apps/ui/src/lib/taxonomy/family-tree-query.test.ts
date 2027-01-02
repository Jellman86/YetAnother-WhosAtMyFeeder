import { describe, expect, it } from 'vitest';
import { capturesPath, familyTreePath, parseFamilyTreeQuery, writeFamilyTreeQuery, type FamilyTreeQuery } from './family-tree-query';

const plain: FamilyTreeQuery = { choice: { first: null, second: null }, show: 'all', fresh: false, heard: false };

describe('the family tree address', () => {
    it('opens the plain tree from an empty address, and writes nothing for it', () => {
        expect(parseFamilyTreeQuery('')).toEqual(plain);
        expect(writeFamilyTreeQuery('', plain)).toBe('');
    });

    it('reads back every choice it writes', () => {
        const query: FamilyTreeQuery = { choice: { first: 12, second: 34 }, show: 'birds', fresh: true, heard: true };
        const address = writeFamilyTreeQuery('', query);
        expect(address).toBe('taxon=12&with=34&show=birds&new=1&heard=1');
        expect(parseFamilyTreeQuery(address)).toEqual(query);
    });

    it('ignores what it could not have written', () => {
        for (const address of ['taxon=robin', 'taxon=0', 'taxon=-4', 'taxon=1.5', 'taxon=99999999999', 'show=fish', 'new=maybe', 'heard=', 'with=12']) {
            expect(parseFamilyTreeQuery(address), address).toEqual(plain);
        }
        expect(parseFamilyTreeQuery('taxon=12&with=12').choice).toEqual({ first: 12, second: null });
        expect(parseFamilyTreeQuery('taxon=12&with=x').choice).toEqual({ first: 12, second: null });
    });

    it('leaves the keys it does not own as they are', () => {
        expect(writeFamilyTreeQuery('theme=dark&taxon=9&show=animals', { ...plain, choice: { first: 12, second: null } })).toBe('theme=dark&taxon=12');
    });

    it('links to the tree with one taxon chosen', () => {
        expect(familyTreePath()).toBe('/family-tree');
        expect(familyTreePath(12)).toBe('/family-tree?taxon=12');
    });
});

describe('the captures of a taxon', () => {
    it('opens the Explorer on the animals that were recorded, whatever it was last left on', () => {
        expect(capturesPath({ taxon_id: 7, visits: 3, sources: ['camera'] })).toBe('/events?taxon=7&visitors=birds');
        expect(capturesPath({ taxon_id: 7, visits: 3, sources: ['garden'] })).toBe('/events?taxon=7&visitors=garden');
        expect(capturesPath({ taxon_id: 7, visits: 3, sources: ['camera', 'garden'] })).toBe('/events?taxon=7&visitors=all');
    });

    it('is not offered where there are none, such as a bird that was only heard', () => {
        expect(capturesPath({ taxon_id: 7, visits: 0, sources: [] })).toBeNull();
    });
});
