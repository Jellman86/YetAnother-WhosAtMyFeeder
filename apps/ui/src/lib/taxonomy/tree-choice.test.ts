import { describe, expect, it } from 'vitest';
import { liveVisitors } from '../test-support/live-visitors';
import { layoutTree } from './tree-layout';
import { choose, compareTaxa, lightTree, NOTHING_CHOSEN, settleChoice } from './tree-choice';
import { drawVisitors, indexVisitors, type DrawnVisitors, type DrawOptions } from './visitor-tree';

const live = liveVisitors({ now: new Date('2027-01-02T12:00:00Z') }).taxa;
const index = indexVisitors(live);
const idOf = (scientificName: string): number => {
    const found = live.find((taxon) => taxon.scientific_name === scientificName);
    if (!found) throw new Error(`${scientificName} is not in the fixture`);
    return found.taxon_id;
};
const robin = idOf('Erithacus rubecula');
const dunnock = idOf('Prunella modularis');
const magpie = idOf('Pica pica');
const perching = idOf('Passeriformes');
const isAnimal = (id: number) => id !== perching;

const drawn = (overrides: Partial<DrawOptions> = {}): DrawnVisitors =>
    drawVisitors(index, { show: 'all', heard: false, chosen: new Set(), opened: new Set(), ...overrides });
const placed = (tree: DrawnVisitors) => (tree.root ? layoutTree(tree.root).nodes : []);

describe('choosing in the tree', () => {
    it('chooses one animal, compares a second, and lets a third replace the second', () => {
        const one = choose(NOTHING_CHOSEN, robin, isAnimal);
        expect(one).toEqual({ first: robin, second: null });
        const two = choose(one, dunnock, isAnimal);
        expect(two).toEqual({ first: robin, second: dunnock });
        expect(choose(two, magpie, isAnimal)).toEqual({ first: robin, second: magpie });
    });

    it('lets go of an animal that is chosen again, and keeps the other', () => {
        const two = { first: robin, second: dunnock };
        expect(choose(two, dunnock, isAnimal)).toEqual({ first: robin, second: null });
        expect(choose(two, robin, isAnimal)).toEqual({ first: dunnock, second: null });
        expect(choose({ first: robin, second: null }, robin, isAnimal)).toEqual(NOTHING_CHOSEN);
    });

    it('compares animals only, so a group is always chosen on its own', () => {
        expect(choose({ first: robin, second: dunnock }, perching, isAnimal)).toEqual({ first: perching, second: null });
        expect(choose({ first: perching, second: null }, robin, isAnimal)).toEqual({ first: robin, second: null });
    });

    it('drops what an address asks for and the tree does not hold', () => {
        const held = (id: number) => id !== 404;
        expect(settleChoice({ first: 404, second: null }, held, isAnimal)).toEqual(NOTHING_CHOSEN);
        expect(settleChoice({ first: 404, second: robin }, held, isAnimal)).toEqual({ first: robin, second: null });
        expect(settleChoice({ first: robin, second: 404 }, held, isAnimal)).toEqual({ first: robin, second: null });
        expect(settleChoice({ first: robin, second: perching }, held, isAnimal)).toEqual({ first: robin, second: null });
        expect(settleChoice({ first: perching, second: robin }, held, isAnimal)).toEqual({ first: perching, second: null });
        expect(settleChoice({ first: robin, second: robin }, held, isAnimal)).toEqual({ first: robin, second: null });
    });
});

describe('what two animals share', () => {
    const everyDrawn = new Set(
        placed(drawn()).flatMap((node) => (node.data.kind === 'taxon' ? [node.data.taxon.taxon_id] : []))
    );
    const compare = (a: string, b: string) => {
        const result = compareTaxa(index.lineage(idOf(a)), index.lineage(idOf(b)), (id) => everyDrawn.has(id));
        return {
            shared: result.shared?.scientific_name ?? null,
            parted: result.parted && [result.parted.rank, result.parted.first.scientific_name, result.parted.second.scientific_name]
        };
    };

    it('names the group where they meet and the first rank that parts them', () => {
        expect(compare('Erithacus rubecula', 'Prunella modularis')).toEqual({
            shared: 'Passeriformes',
            parted: ['family', 'Muscicapidae', 'Prunellidae']
        });
        expect(compare('Erithacus rubecula', 'Columba palumbus')).toEqual({
            shared: 'Aves',
            parted: ['order', 'Passeriformes', 'Columbiformes']
        });
        expect(compare('Erithacus rubecula', 'Vulpes vulpes')).toEqual({
            shared: 'Tetrapoda',
            parted: ['class', 'Aves', 'Mammalia']
        });
    });

    it('names the group the drawing rings, not one it folded away', () => {
        // Both are placental mammals, but the fork is drawn at Mammals.
        expect(compare('Vulpes vulpes', 'Rattus norvegicus').shared).toBe('Mammalia');
        expect(compare('Vulpes vulpes', 'Meles meles').shared).toBe('Caniformia');
    });

    it('says nothing parts two species of one genus beyond being two species', () => {
        expect(compare('Corvus corone', 'Corvus frugilegus')).toEqual({ shared: 'Corvus', parted: null });
    });

    it('goes no further than an identification that stopped at a group', () => {
        expect(compare('Cervidae', 'Vulpes vulpes')).toEqual({
            shared: 'Mammalia',
            parted: ['order', 'Artiodactyla', 'Carnivora']
        });
    });

    it('says when one is a group that holds the other', () => {
        const result = compareTaxa(index.lineage(perching), index.lineage(robin), () => true);
        expect(result).toMatchObject({ contains: 'first', parted: null });
        expect(compareTaxa(index.lineage(robin), index.lineage(perching), () => true).contains).toBe('second');
    });

    it('claims no shared group when the catalogue holds none', () => {
        const oak = indexVisitors([], [[{ taxon_id: 1, rank: 'kingdom', scientific_name: 'Plantae', principal: true }]]);
        expect(compareTaxa(index.lineage(robin), oak.lineage(1), () => true)).toEqual({ shared: null, parted: null, contains: null });
    });
});

describe('what is lit', () => {
    const light = (tree: DrawnVisitors, choice: { first: number | null; second: number | null }, fresh: ReadonlySet<number> | null = null) =>
        lightTree(placed(tree), new Set(tree.trunk.map((taxon) => taxon.taxon_id)), choice, fresh);

    it('leaves everything as it is when nothing is chosen', () => {
        const lights = [...light(drawn(), NOTHING_CHOSEN).values()];
        expect(lights.every((entry) => !entry.dimmed && entry.path === null && entry.chosen === null && !entry.shared)).toBe(true);
    });

    it('lights the path to one animal and dims the rest', () => {
        const lights = light(drawn(), { first: robin, second: null });
        expect(lights.get(`taxon:${robin}`)).toEqual({ path: 'first', chosen: 'first', shared: false, dimmed: false });
        expect(lights.get(`taxon:${perching}`)).toEqual({ path: 'first', chosen: null, shared: false, dimmed: false });
        expect(lights.get(`taxon:${dunnock}`)).toEqual({ path: null, chosen: null, shared: false, dimmed: true });
    });

    it('lights two paths apart, and rings only the group where they meet', () => {
        const lights = light(drawn(), { first: robin, second: dunnock });
        expect(lights.get(`taxon:${idOf('Muscicapidae')}`)?.path).toBe('first');
        expect(lights.get(`taxon:${idOf('Prunellidae')}`)?.path).toBe('second');
        expect(lights.get(`taxon:${dunnock}`)?.chosen).toBe('second');
        expect(lights.get(`taxon:${idOf('Aves')}`)).toEqual({ path: 'both', chosen: null, shared: false, dimmed: false });
        const ringed = [...lights].filter(([, entry]) => entry.shared).map(([id]) => id);
        expect(ringed).toEqual([`taxon:${perching}`]);
    });

    it('lights everything beneath a group, and everything for a rank above the drawing', () => {
        const corvids = light(drawn(), { first: idOf('Corvidae'), second: null });
        expect(corvids.get(`taxon:${magpie}`)).toMatchObject({ path: 'first', chosen: null, dimmed: false });
        expect(corvids.get(`taxon:${robin}`)?.dimmed).toBe(true);
        const chordates = light(drawn(), { first: idOf('Chordata'), second: null });
        expect([...chordates.values()].some((entry) => entry.dimmed)).toBe(false);
    });

    it('lights the tip for visits that stopped at a group along with the group', () => {
        const rodents = idOf('Rodentia');
        expect(light(drawn(), { first: rodents, second: null }).get(`stopped:${rodents}`)?.dimmed).toBe(false);
    });

    it('keeps new animals and their branches bright, until something is chosen', () => {
        const heron = idOf('Ardea cinerea');
        const fresh = new Set([heron]);
        const lights = light(drawn(), NOTHING_CHOSEN, fresh);
        expect(lights.get(`taxon:${heron}`)?.dimmed).toBe(false);
        expect(lights.get(`taxon:${idOf('Ardeidae')}`)?.dimmed).toBe(false);
        expect(lights.get(`taxon:${robin}`)?.dimmed).toBe(true);
        expect(light(drawn(), { first: robin, second: null }, fresh).get(`taxon:${heron}`)?.dimmed).toBe(true);
    });
});
