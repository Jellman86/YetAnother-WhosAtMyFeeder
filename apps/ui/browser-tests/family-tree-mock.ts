import type { Page } from '@playwright/test';
import type { Taxon, TaxonFacts, TaxonVisitor, TaxonVisitors } from '../src/lib/api/taxonomy';
import { liveVisitors } from '../src/lib/test-support/live-visitors';
import { replayFeeder, type Theme } from './accessibility-mock';

/**
 * The app on a feeder shaped like a live one (`liveVisitors`): 29 species seen, 58 more only heard,
 * and two kinds of visit identified no further than a group. Every read the family tree page makes
 * is answered here and written down, so a test can say how many it took.
 */
export interface FamilyTreeOptions {
    theme?: Theme;
    visitors?: TaxonVisitors;
    /** Answer the visitors read with this status instead, until the value is cleared. */
    failure?: { status: number | null };
    overrides?: Record<string, unknown>;
}

export interface FamilyTreeRequests {
    visitors: number;
    facts: number[][];
    /** Every other taxonomy read, by path. */
    other: string[];
}

const visitorsNow = liveVisitors();

/** Identity of a taxon of the fixture, by scientific name. */
export function taxonId(scientificName: string): number {
    const found = visitorsNow.taxa.find((taxon) => taxon.scientific_name === scientificName);
    if (!found) throw new Error(`${scientificName} is not in the fixture`);
    return found.taxon_id;
}

/** A stand-in photograph, so each bird is told from its neighbour without shipping a picture of it. */
function photograph(id: number): string {
    const hue = (id * 47) % 360;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 36"><rect width="64" height="36" fill="hsl(${(hue + 90) % 360} 24% 76%)"/><path d="M0 29h64v7H0z" fill="hsl(30 22% 48%)"/><path d="M20 27c-1-9 5-14 12-14 2-4 9-4 10 1l4 2-4 1c0 8-6 11-13 11l-12 3z" fill="hsl(${hue} 42% 40%)"/><circle cx="39" cy="14" r="1" fill="#111"/></svg>`;
}

function factsOf(taxon: TaxonVisitor, all: readonly TaxonVisitor[]): TaxonFacts {
    const beneath = (id: number): TaxonVisitor[] => all.filter((entry) => entry.parent_id === id).flatMap((entry) => [entry, ...beneath(entry.taxon_id)]);
    // As the service does: a group is pictured by its most-seen member, or by itself where a visit stopped at it.
    const members = beneath(taxon.taxon_id).filter((entry) => entry.rank === 'species' && entry.visits > 0).sort((a, b) => b.visits - a.visits);
    const pictured = taxon.rank === 'species' || (members.length === 0 && taxon.stopped_here) ? taxon : members[0];
    return {
        taxon_id: taxon.taxon_id,
        rank: taxon.rank,
        visits: taxon.visits,
        species_seen: taxon.species_seen,
        first_seen: taxon.first_seen,
        last_seen: taxon.last_seen,
        heard: taxon.heard,
        last_heard: taxon.last_heard,
        sources: taxon.sources,
        photo: pictured && pictured.visits > 0
            ? {
                  url: `/api/about/showcase/tree-${pictured.taxon_id}.jpg`,
                  kind: pictured.sources.includes('garden') ? 'garden' : 'camera',
                  species_id: pictured.taxon_id,
                  scientific_name: pictured.scientific_name,
                  name: pictured.name,
                  taken_at: pictured.last_seen ?? new Date().toISOString()
              }
            : null
    };
}

const unrecorded = (taxon_id: number, parent_id: number, rank: string, scientific_name: string, name: string | null, species_count = 1): Taxon => ({
    taxon_id, parent_id, rank, scientific_name, name, principal: true, species_count, seen_species: 0, seen_count: 0
});
/** Two taxa the feeder never recorded: a crow of a genus of its own, and nothing else of its kind here. */
const NUTCRACKER_GENUS = unrecorded(900_001, taxonId('Corvidae'), 'genus', 'Nucifraga', null, 4);
export const NUTCRACKER = unrecorded(900_002, 900_001, 'species', 'Nucifraga caryocatactes', 'Northern Nutcracker');

export async function openFamilyTree(page: Page, path = '/family-tree', options: FamilyTreeOptions = {}): Promise<FamilyTreeRequests> {
    const requests: FamilyTreeRequests = { visitors: 0, facts: [], other: [] };
    const visitors = options.visitors ?? visitorsNow;
    const catalogue: Taxon[] = [...visitors.taxa, NUTCRACKER_GENUS, NUTCRACKER];
    const lineageOf = (id: number | null | undefined): Taxon[] => {
        const taxon = catalogue.find((entry) => entry.taxon_id === id);
        return taxon ? [...lineageOf(taxon.parent_id), taxon] : [];
    };
    const beneath = (id: number): Taxon[] => catalogue.filter((entry) => entry.parent_id === id).flatMap((entry) => [entry, ...beneath(entry.taxon_id)]);

    await replayFeeder(page, options.theme ?? 'light', options.overrides);
    await page.route((url) => /^\/api\/about\/showcase\/tree-\d+\.jpg$/.test(url.pathname), (route) =>
        route.fulfill({ contentType: 'image/svg+xml', body: photograph(Number(new URL(route.request().url()).pathname.match(/\d+/)?.[0] ?? 0)) }));
    await page.route((url) => /^\/api\/species\/.+\/info$/.test(url.pathname), (route) => {
        const name = decodeURIComponent(new URL(route.request().url()).pathname.split('/')[3]);
        return route.fulfill({
            json: {
                title: name, scientific_name: name, thumbnail_url: null, source: 'Wikipedia', summary_source: 'Wikipedia', conservation_status: 'LC',
                extract: `${name} is described here in a sentence or two, as an encyclopedia would introduce it to a reader who had just met it.`
            }
        });
    });
    await page.route((url) => url.pathname.startsWith('/api/taxonomy/'), (route) => {
        const url = new URL(route.request().url());
        if (url.pathname === '/api/taxonomy/visitors') {
            requests.visitors += 1;
            if (options.failure?.status) return route.fulfill({ status: options.failure.status, json: { detail: 'unavailable' } });
            return route.fulfill({ json: visitors });
        }
        if (url.pathname === '/api/taxonomy/facts') {
            const ids = url.searchParams.getAll('ids').map(Number);
            requests.facts.push(ids);
            const held = ids.flatMap((id) => visitors.taxa.find((taxon) => taxon.taxon_id === id) ?? []);
            return route.fulfill({ json: { scope: visitors.scope, shared_days: visitors.shared_days, facts: held.map((taxon) => factsOf(taxon, visitors.taxa)) } });
        }
        requests.other.push(url.pathname);
        if (url.pathname === '/api/taxonomy/lineage') {
            const named = url.searchParams.get('scientific_name');
            const wanted = Number(url.searchParams.get('taxon_id')) || catalogue.find((taxon) => taxon.scientific_name === named)?.taxon_id;
            return route.fulfill({ json: { lineage: lineageOf(wanted) } });
        }
        if (url.pathname === '/api/taxonomy/search') {
            const query = (url.searchParams.get('q') ?? '').toLowerCase();
            const found = [...catalogue].reverse().filter((taxon) => `${taxon.name ?? ''} ${taxon.scientific_name}`.toLowerCase().includes(query));
            return route.fulfill({
                json: { query, truncated: found.length > 15, results: found.slice(0, 15).map((taxon) => ({ taxon, matched_name: taxon.name ?? taxon.scientific_name, matched_kind: 'common' })) }
            });
        }
        const [, id, read] = url.pathname.match(/^\/api\/taxonomy\/(\d+)\/(\w+)$/) ?? [];
        if (read === 'lineage') {
            const lineage = lineageOf(Number(id));
            return lineage.length ? route.fulfill({ json: { lineage } }) : route.fulfill({ status: 404, json: { detail: 'Taxon not found' } });
        }
        if (read === 'beneath') return route.fulfill({ json: { parent_id: Number(id), taxa: beneath(Number(id)) } });
        if (read === 'names') {
            return route.fulfill({
                json: { taxon_id: Number(id), languages: 2, truncated: false, names: [{ language: 'de', name: 'Ein Name', preferred: true }, { language: 'fr', name: 'Un nom', preferred: true }] }
            });
        }
        return route.fulfill({ status: 404, json: { detail: 'Not part of this fixture' } });
    });
    await page.goto(path);
    return requests;
}
