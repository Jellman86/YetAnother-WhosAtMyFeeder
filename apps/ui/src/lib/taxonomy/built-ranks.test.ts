// @ts-nocheck: reads bundled catalogue assets and locale JSON under Vitest's Node environment.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { PUBLISHED_LOCALES } from '../i18n/languages';
import { byRank, isItalicRank } from './nomenclature';

interface ColTaxon {
    col_id: string;
    parent_col_id?: string | null;
    rank: string;
}

const LINEAGES_PATH = join(process.cwd(), '../../backend/app/assets/col_nonbird_lineages.json');
const LOCALES_DIR = join(process.cwd(), 'src/lib/i18n/locales');

const lineages = JSON.parse(readFileSync(LINEAGES_PATH, 'utf8')) as { taxa: ColTaxon[] };
const builtRanks = [...new Set(lineages.taxa.map((taxon) => taxon.rank))].sort();

describe('built catalogue taxonomy ranks', () => {
    it('places every rank from the bundled non-bird lineages in RANK_ORDER in parent-before-child order', () => {
        const byId = new Map(lineages.taxa.map((taxon) => [taxon.col_id, taxon]));
        const unknown = builtRanks.filter((rank) => byRank({ rank }, { rank: '__unknown__' }) >= 0);
        expect(unknown).toEqual([]);

        const inverted: string[] = [];
        for (const taxon of lineages.taxa) {
            if (!taxon.parent_col_id) continue;
            const parent = byId.get(taxon.parent_col_id);
            if (!parent || parent.rank === taxon.rank) continue;
            if (byRank({ rank: parent.rank }, { rank: taxon.rank }) >= 0) {
                inverted.push(`${parent.rank} -> ${taxon.rank}`);
            }
        }
        expect([...new Set(inverted)].sort()).toEqual([]);
        expect(isItalicRank('section botany')).toBe(true);
        for (const upright of [
            'gigaclass',
            'subterclass',
            'nanorder',
            'series zoology',
            'section zoology',
            'subsection zoology',
            'supertribe',
            'infratribe'
        ]) {
            expect(isItalicRank(upright), upright).toBe(false);
        }
    });

    it('provides a non-empty taxonomy.rank label in all 9 published locales for every rank in the built data', () => {
        const missing: string[] = [];
        for (const locale of PUBLISHED_LOCALES) {
            const taxonomy = JSON.parse(readFileSync(join(LOCALES_DIR, locale, 'taxonomy.json'), 'utf8')) as {
                rank?: Record<string, string>;
            };
            const labels = taxonomy.rank ?? {};
            for (const rank of builtRanks) {
                const value = labels[rank];
                if (typeof value !== 'string' || !value.trim()) {
                    missing.push(`${locale}:${rank}`);
                }
            }
        }
        expect(missing).toEqual([]);
    });
});
