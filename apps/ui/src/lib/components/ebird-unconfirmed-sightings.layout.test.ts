import { describe, expect, it } from 'vitest';
import recordSource from './record/RecordSpeciesReference.svelte?raw';
import speciesSource from './SpeciesDetailModal.svelte?raw';

// The species read includes reports eBird has not reviewed yet, as Notable nearby does (#1173).
// Each one is labelled in words, never by colour alone, and the list says what the label means.
describe.each([
    ['the bird record', recordSource],
    ['species details', speciesSource]
])('an unreviewed eBird sighting on %s', (_surface, source) => {
    it('carries an Unconfirmed chip in words', () => {
        expect(source).toContain('obs_valid === false');
        expect(source).toMatch(/<StatusChip tone="neutral"[^>]*label=\{\$_\('species_detail\.ebird_unconfirmed'/);
    });

    it('is marked on the map as well as in the list', () => {
        expect(source).toMatch(/obs_valid === false\s*\?\s*\[[^\]]*species_detail\.ebird_unconfirmed'/);
    });

    it('explains the label under the list only when a shown sighting is unconfirmed', () => {
        expect(source).toMatch(/\{#if (?:ebirdShowsUnconfirmed|showsUnconfirmed)\}\s*<p class="[^"]*text-muted[^"]*" data-ebird-unconfirmed-note>/);
        expect(source).toContain("$_('species_detail.ebird_unconfirmed_note'");
    });
});
