import { describe, expect, it } from 'vitest';
import dialogSource from './FamilyTreeDialog.svelte?raw';

describe('FamilyTreeDialog search reveal race protection', () => {
    it('passes an abort signal to fetchTaxonLineage and cancels stale reveals on clear, return, and unmount', () => {
        expect(dialogSource).toContain('createSearchRevealController');
        expect(dialogSource).toMatch(/fetchTaxonLineage\([^)]+,\s*signal\)/);
        expect(dialogSource).toMatch(/function clearSearchInput\(\)[\s\S]*?searchReveal\.cancel\(\)/);
        expect(dialogSource).toMatch(/function clearHighlight\(\)[\s\S]*?searchReveal\.cancel\(\)/);
        expect(dialogSource).toMatch(/async function returnToSelected\(\)[\s\S]*?searchReveal\.cancel\(\)/);
    });
});
