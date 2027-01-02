import { describe, expect, it } from 'vitest';
import type { Taxon } from '../api/taxonomy';
import { comparisonSentence, rankWithin, type CompareTranslate } from './comparison-words';

/** The English each call falls back to, with its values filled in. */
const english: CompareTranslate = (_key, { default: text, values = {} }) => text.replace(/\{(\w+)\}/g, (_match, name: string) => String(values[name] ?? ''));

const taxon = (taxon_id: number, rank: string, scientific_name: string, name: string | null = null): Taxon => ({
    taxon_id, rank, scientific_name, name, principal: true
});
const robin = taxon(1, 'species', 'Erithacus rubecula', 'European Robin');
const dunnock = taxon(2, 'species', 'Prunella modularis', 'Dunnock');
const perching = taxon(3, 'order', 'Passeriformes', 'Perching Birds');
const chats = taxon(4, 'family', 'Muscicapidae', 'Chats, Old World Flycatchers');
const accentors = taxon(5, 'family', 'Prunellidae', 'Accentors');
const say = (comparison: Parameters<typeof comparisonSentence>[0], first = robin, second = dunnock, style: 'standard' | 'scientific' = 'standard') =>
    comparisonSentence(comparison, first, second, style, 'en', english);

describe('what the comparison says', () => {
    it('names the group both belong to and the families that part them', () => {
        expect(say({ shared: perching, parted: { rank: 'family', first: chats, second: accentors }, contains: null })).toBe(
            'European Robin and Dunnock are both Perching Birds. They belong to different families: Chats, Old World Flycatchers, and Accentors.'
        );
    });

    it('names the rank of a group that has no common name', () => {
        const passer = taxon(6, 'genus', 'Passer');
        const house = taxon(7, 'species', 'Passer domesticus', 'House Sparrow');
        const tree = taxon(8, 'species', 'Passer montanus', 'Eurasian Tree Sparrow');
        expect(say({ shared: passer, parted: null, contains: null }, house, tree)).toBe(
            'House Sparrow and Eurasian Tree Sparrow both belong to the genus Passer. They are two species of that genus.'
        );
        expect(say({ shared: perching, parted: { rank: 'family', first: chats, second: accentors }, contains: null }, robin, dunnock, 'scientific')).toBe(
            'Erithacus rubecula and Prunella modularis both belong to the order Passeriformes. They belong to different families: Muscicapidae, and Prunellidae.'
        );
    });

    it('says when one is a group that holds the other, whichever was chosen first', () => {
        const deer = taxon(9, 'family', 'Cervidae', 'Deer');
        const roe = taxon(10, 'species', 'Capreolus capreolus', 'Roe Deer');
        expect(say({ shared: deer, parted: null, contains: 'first' }, deer, roe)).toBe('Roe Deer belongs to this group: Deer.');
        expect(say({ shared: deer, parted: null, contains: 'second' }, roe, deer)).toBe('Roe Deer belongs to this group: Deer.');
    });

    it('claims nothing shared where the classification holds nothing', () => {
        expect(say({ shared: null, parted: null, contains: null })).toBe('European Robin and Dunnock share no group in this classification.');
    });

    it('writes a rank in lowercase inside a sentence, but never a German noun', () => {
        const label: CompareTranslate = (key) => (key === 'taxonomy.rank.genus' ? 'Gattung' : 'Genus');
        expect(rankWithin('genus', 'de', label)).toBe('Gattung');
        expect(rankWithin('genus', 'fr', () => 'Genre')).toBe('genre');
    });
});
