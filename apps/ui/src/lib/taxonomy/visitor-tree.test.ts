import { describe, expect, it } from 'vitest';
import type { Taxon, TaxonVisitor } from '../api/taxonomy';
import { liveVisitors } from '../test-support/live-visitors';
import { layoutTree, type LayoutInput } from './tree-layout';
import { drawVisitors, indexVisitors, isAnimal, summariseVisitors, type DrawOptions, type TreeItem } from './visitor-tree';

const NOW = new Date('2027-01-02T12:00:00Z');
const live = liveVisitors({ now: NOW }).taxa;
const idOf = (scientificName: string): number => {
    const found = live.find((taxon) => taxon.scientific_name === scientificName);
    if (!found) throw new Error(`${scientificName} is not in the fixture`);
    return found.taxon_id;
};

const options = (overrides: Partial<DrawOptions> = {}): DrawOptions => ({
    show: 'all',
    heard: false,
    chosen: new Set(),
    opened: new Set(),
    ...overrides
});
const draw = (overrides: Partial<DrawOptions> = {}, added: readonly (readonly Taxon[])[] = []) =>
    drawVisitors(indexVisitors(live, added), options(overrides));

type Node = LayoutInput<TreeItem>;
const nodesOf = (root: Node | null): Node[] => (root ? [root, ...root.children.flatMap(nodesOf)] : []);
const named = (node: Node): string => {
    if (node.data.kind === 'life') return 'life';
    return `${node.data.stopped && node.id.startsWith('stopped:') ? 'stopped ' : ''}${node.data.taxon.scientific_name}`;
};
const find = (root: Node | null, scientificName: string): Node | undefined =>
    nodesOf(root).find((node) => named(node) === scientificName);
const taxonOf = (node: Node | undefined) => (node?.data.kind === 'taxon' ? node.data : null);

/** A taxon as a lineage states it, for the ones the feeder never recorded. */
const taxon = (taxon_id: number, parent_id: number | null, rank: string, scientific_name: string): Taxon => ({
    taxon_id,
    parent_id,
    rank,
    scientific_name,
    name: null,
    principal: true
});
const visitor = (base: Taxon, record: Partial<TaxonVisitor> = {}): TaxonVisitor => ({
    ...base,
    visits: 0,
    species_seen: 0,
    heard: 0,
    sources: [],
    ...record
});

describe('the tree of everything recorded here', () => {
    it('opens on every species seen, the birds first and the other animals after them on one tree', () => {
        const { root } = draw();
        const species = nodesOf(root).filter((node) => taxonOf(node)?.taxon.rank === 'species');
        expect(species).toHaveLength(29);
        expect(root?.children.map(named)).toEqual(['Aves', 'Mammalia']);
    });

    it('draws from the lowest group that holds everything, and writes the single line above it as text', () => {
        const { trunk, root, junction } = draw();
        expect(trunk.map((taxon) => taxon.name)).toEqual([
            'Animals', 'Chordates', 'Vertebrates', 'Jawed Vertebrates', 'Bony Vertebrates'
        ]);
        expect(root && named(root)).toBe('Tetrapoda');
        expect(junction).toBe(true);
    });

    it('starts at the class when one class holds everything shown, even below it', () => {
        const birds = draw({ show: 'birds' });
        expect(birds.root && named(birds.root)).toBe('Aves');
        expect(birds.junction).toBe(false);
        expect(birds.trunk.at(-1)?.scientific_name).toBe('Tetrapoda');

        const magpieOnly = live.filter((entry) => entry.rank !== 'species' || entry.scientific_name === 'Pica pica');
        const one = drawVisitors(indexVisitors(magpieOnly.map((entry) => ({ ...entry, stopped_here: null }))), options());
        expect(nodesOf(one.root).map(named)).toEqual(['Aves', 'Passeriformes', 'Corvidae', 'Pica pica']);
    });

    it('draws class, order, family and species, and any other rank only where it forks', () => {
        const { root } = draw();
        const ranks = new Map<string, string[]>();
        for (const node of nodesOf(root)) {
            const item = taxonOf(node);
            if (item) ranks.set(item.taxon.rank, [...(ranks.get(item.taxon.rank) ?? []), item.taxon.scientific_name]);
        }
        expect([...ranks.keys()].sort()).toEqual(['class', 'family', 'genus', 'megaclass', 'order', 'species', 'suborder']);
        // Corvus parts three crows from the other genera of its family. Sixteen genera hold one species
        // each, and Turdus and Columba hold all of their family here, so those are named in the panel.
        expect(ranks.get('genus')).toEqual(['Corvus']);
        expect(ranks.get('suborder')).toEqual(['Caniformia']);
    });

    it('folds a fork into the group above it when that group holds nothing else', () => {
        // Every mammal here is placental, so "Placental Mammals" would repeat "Mammals" one column on.
        const { root } = draw();
        expect(find(root, 'Eutheria')).toBeUndefined();
        expect(find(root, 'Mammalia')?.children.map(named)).toEqual(['Artiodactyla', 'Carnivora', 'Eulipotyphla', 'Rodentia']);
        // Columba is the only genus of its family here, so the two pigeons hang from the family.
        expect(find(root, 'Columbidae')?.children.map(named).sort()).toEqual(['Columba oenas', 'Columba palumbus']);
    });

    it('names the ranks it folded away on the taxon beneath them', () => {
        const badger = taxonOf(find(draw().root, 'Meles meles'));
        expect(badger?.folded.map((entry) => entry.scientific_name)).toEqual(['Melinae', 'Meles']);
    });

    it('counts the species on the drawing beneath a group, and none that was never recorded', () => {
        const pigeons = (overrides: Partial<DrawOptions>) => taxonOf(find(draw(overrides).root, 'Columbidae'))?.species;
        expect(pigeons({})).toBe(2);
        // With the birds that were only heard drawn beside them, the count is of what the reader sees.
        expect(pigeons({ heard: true })).toBe(4);
        expect(pigeons({ opened: new Set([idOf('Columbidae')]) })).toBe(4);
        expect(taxonOf(find(draw().root, 'Mammalia'))?.species).toBe(7);
    });

    it('draws a folded rank once it is chosen', () => {
        const { root } = draw({ chosen: new Set([idOf('Erithacus')]) });
        expect(find(root, 'Muscicapidae')?.children.map(named)).toEqual(['Erithacus']);
    });

    it('makes an identification above species its own tip, and never a species', () => {
        const deer = taxonOf(find(draw().root, 'Cervidae'));
        expect(deer).toMatchObject({ animal: true, stopped: true, record: 'seen' });
        // A species was named in the same group, so the group stays a group and the tip sits beside it.
        const rodents = find(draw().root, 'Rodentia');
        expect(taxonOf(rodents)).toMatchObject({ animal: false });
        expect(rodents?.children.map(named)).toEqual(['Muridae', 'stopped Rodentia']);
    });

    it('calls a group an animal only while nothing beneath it was named', () => {
        const held = (scientificName: string) => isAnimal(live.find((entry) => entry.taxon_id === idOf(scientificName)) as TaxonVisitor);
        expect([held('Pica pica'), held('Cervidae'), held('Rodentia'), held('Corvidae')]).toEqual([true, true, false, false]);
    });

    it('leaves out what was only heard until asked, then says it was only heard', () => {
        expect(find(draw().root, 'Apus apus')).toBeUndefined();
        const { root } = draw({ heard: true });
        expect(taxonOf(find(root, 'Apus apus'))).toMatchObject({ record: 'heard', animal: true });
        expect(nodesOf(root).filter((node) => taxonOf(node)?.taxon.rank === 'species')).toHaveLength(87);
        // Seen as well as heard is seen.
        expect(taxonOf(find(root, 'Erithacus rubecula'))?.record).toBe('seen');
    });

    it('keeps only birds, or only the other animals', () => {
        const birds = nodesOf(draw({ show: 'birds' }).root).map(named);
        expect(birds).toContain('Pica pica');
        expect(birds).not.toContain('Vulpes vulpes');
        const animals = nodesOf(draw({ show: 'animals' }).root).map(named);
        expect(animals).toContain('Vulpes vulpes');
        expect(animals).toContain('Cervidae');
        expect(animals).not.toContain('Pica pica');
    });

    it('always shows what is chosen, whatever the switches say', () => {
        const swift = taxonOf(find(draw({ chosen: new Set([idOf('Apus apus')]) }).root, 'Apus apus'));
        expect(swift?.record).toBe('heard');
        const swifts = taxonOf(find(draw({ chosen: new Set([idOf('Apodidae')]) }).root, 'Apodidae'));
        expect(swifts).toMatchObject({ record: 'heard', animal: false });
    });

    it('adds a taxon that was never recorded while it is chosen, and says so', () => {
        const corvidae = idOf('Corvidae');
        const lineage = [
            ...live.filter((entry) => ['Aves', 'Passeriformes', 'Corvidae'].includes(entry.scientific_name)),
            taxon(900_001, corvidae, 'genus', 'Nucifraga'),
            taxon(900_002, 900_001, 'species', 'Nucifraga caryocatactes')
        ];
        const added = draw({ chosen: new Set([900_002]) }, [lineage]);
        expect(taxonOf(find(added.root, 'Nucifraga caryocatactes'))).toMatchObject({ record: 'none', animal: true });
        expect(find(draw({}, [lineage]).root, 'Nucifraga caryocatactes')).toBeUndefined();
        // The record kept here is never replaced by the lineage's bare copy of it.
        expect(taxonOf(find(added.root, 'Corvidae'))?.taxon.visits).toBeGreaterThan(0);
    });

    it('opens every species of a group in the source order, recorded or not', () => {
        const turdus = idOf('Turdus');
        const beneath = [
            taxon(900_010, turdus, 'species', 'Turdus abyssinicus'),
            ...live.filter((entry) => entry.scientific_name === 'Turdus merula'),
            taxon(900_011, turdus, 'species', 'Turdus zzz'),
            ...live.filter((entry) => entry.parent_id === turdus && entry.scientific_name !== 'Turdus merula')
        ];
        const { root } = draw({ opened: new Set([turdus]) }, [beneath]);
        expect(find(root, 'Turdidae')?.children.map(named).slice(0, 3)).toEqual([
            'Turdus abyssinicus', 'Turdus merula', 'Turdus zzz'
        ]);
        expect(find(root, 'Turdidae')?.children).toHaveLength(beneath.length);
    });

    it('joins kingdoms that share nothing at one unnamed point', () => {
        const oak = [taxon(900_020, null, 'kingdom', 'Plantae'), taxon(900_021, 900_020, 'species', 'Quercus robur')];
        const { root, trunk, junction } = draw({ chosen: new Set([900_021]) }, [oak]);
        expect(root?.data.kind).toBe('life');
        expect(trunk).toEqual([]);
        expect(junction).toBe(true);
        expect(root?.children.map(named)).toContain('Quercus robur');
    });

    it('has nothing to draw when nothing is recorded', () => {
        expect(drawVisitors(indexVisitors([]), options())).toEqual({ trunk: [], root: null, junction: false });
    });

    it('survives a taxon whose parent is missing or circular', () => {
        const orphan = visitor(taxon(1, 99, 'species', 'Pica pica'), { visits: 1 });
        expect(nodesOf(drawVisitors(indexVisitors([orphan]), options()).root).map(named)).toEqual(['Pica pica']);
        const loop = [visitor(taxon(1, 2, 'genus', 'Pica')), visitor(taxon(2, 1, 'family', 'Corvidae'))];
        expect(drawVisitors(indexVisitors(loop), options()).root).toBeNull();
        expect(indexVisitors(loop).lineage(1).length).toBeLessThanOrEqual(2);
    });

    it('stays about five columns wide for a real feeder', () => {
        const { root } = draw();
        expect(root && layoutTree(root).depth).toBeLessThanOrEqual(5);
    });
});

describe('the sentence under the title', () => {
    it('counts species only, and tells birds from the other animals', () => {
        const summary = summariseVisitors(indexVisitors(live), 'all');
        expect(summary).toMatchObject({ animals: 29, birds: 22, others: 7 });
        expect(summary.newest?.scientific_name).toBe('Ardea cinerea');
    });

    it('names no newest visitor from a shared window, where every first visit is only the first that week', () => {
        expect(summariseVisitors(indexVisitors(live), 'shared')).toEqual({ animals: 29, birds: 22, others: 7, newest: null });
    });

    it('has no newest visitor when nothing was seen', () => {
        const heard = live.map((entry) => ({ ...entry, visits: 0, first_seen: null, last_seen: null, stopped_here: null }));
        expect(summariseVisitors(indexVisitors(heard), 'all')).toEqual({ animals: 0, birds: 0, others: 0, newest: null });
    });
});
