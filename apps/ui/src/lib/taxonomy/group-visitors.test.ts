import { describe, expect, it } from 'vitest';
import { liveVisitors } from '../test-support/live-visitors';
import { groupVisitors } from './group-visitors';
import { indexVisitors } from './visitor-tree';

const index = indexVisitors(liveVisitors({ now: new Date('2027-01-02T12:00:00Z') }).taxa);
const idOf = (scientificName: string): number => {
    const found = index.taxa.find((taxon) => taxon.scientific_name === scientificName);
    if (!found) throw new Error(`${scientificName} is not in the fixture`);
    return found.taxon_id;
};
const names = (taxa: readonly { scientific_name: string }[]) => taxa.map((taxon) => taxon.scientific_name);

describe('who is in a group', () => {
    it('names the three seen most, and the most recent visitor', () => {
        const found = groupVisitors(index, idOf('Passeriformes'), new Set());
        expect(names(found.most)).toEqual(['Passer domesticus', 'Cyanistes caeruleus', 'Parus major']);
        expect(found.latest?.last_seen).toBe(
            index.taxa.filter((taxon) => taxon.rank === 'species' && taxon.last_seen).map((taxon) => taxon.last_seen).sort().at(-1)
        );
    });

    it('counts only what was seen, so a group that was only heard has no visitors', () => {
        expect(groupVisitors(index, idOf('Apodidae'), new Set())).toEqual({ most: [], latest: null, fresh: [] });
        expect(names(groupVisitors(index, idOf('Corvidae'), new Set()).most)).not.toContain('Garrulus glandarius');
    });

    it('names what is new this month in the group, and nothing from outside it', () => {
        const fresh = new Set([idOf('Ardea cinerea'), idOf('Accipiter nisus')]);
        expect(names(groupVisitors(index, idOf('Ardeidae'), fresh).fresh)).toEqual(['Ardea cinerea']);
        expect(groupVisitors(index, idOf('Corvidae'), fresh).fresh).toEqual([]);
    });
});
