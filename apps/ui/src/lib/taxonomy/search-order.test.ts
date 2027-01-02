import { describe, expect, it } from 'vitest';
import type { Taxon } from '../api/taxonomy';
import { recordedFirst } from './search-order';

const hit = (taxon_id: number, scientific_name: string) => ({
    taxon: { taxon_id, scientific_name, rank: 'species', principal: true } satisfies Taxon,
    matched_kind: 'common' as const,
    matched_name: scientific_name
});

describe('search results in the family tree', () => {
    it('puts what was seen here first, then what was heard, and keeps the search order within each', () => {
        const records = new Map([
            [2, 'heard'],
            [3, 'seen'],
            [5, 'seen']
        ] as const);
        const hits = [hit(1, 'Unseen'), hit(2, 'Heard'), hit(3, 'Seen'), hit(4, 'Unseen too'), hit(5, 'Seen too')];
        expect(recordedFirst(hits, (id) => records.get(id as 2 | 3 | 5) ?? 'none').map((entry) => entry.taxon.taxon_id)).toEqual([3, 5, 2, 1, 4]);
    });
});
