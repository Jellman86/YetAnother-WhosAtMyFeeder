import { describe, expect, it } from 'vitest';
import recordSource from './record/RecordSpeciesReference.svelte?raw';
import speciesSource from './SpeciesDetailModal.svelte?raw';

// eBird's species read includes reports it has not judged yet (#1173). Each surface reads one status
// from eBird's two flags, so the list, the chip and the map pin cannot disagree, and the note about
// pending reports appears only when a shown report is still waiting.
describe.each([
    ['the bird record', recordSource],
    ['species details', speciesSource]
])('eBird report status on %s', (_surface, source) => {
    it('reads the status from the shared rule, never from one flag alone', () => {
        expect(source).toMatch(/import \{ ebirdSightingStatus, ebirdStatusLabel \} from '(?:\.\.\/)+utils\/ebird-sighting-status';/);
        expect(source).not.toMatch(/obs_valid === false|\.obs_valid\}/);
    });

    it('names the status in words on a chip, and on the map pin', () => {
        expect(source).toContain('<StatusChip tone="neutral" label={statusLabel} />');
        expect(source).toMatch(/ebirdStatusLabel\(ebirdSightingStatus\((?:r|sighting)\), (?:t|\$_)\)/);
    });

    it('explains pending reports only when a shown report is pending', () => {
        expect(source).toMatch(/ebirdSightingStatus\((?:obs|sighting)\) === 'pending'/);
        expect(source).toMatch(/\{#if (?:ebirdShowsPending|showsPending)\}\s*<p class="[^"]*text-muted[^"]*" data-ebird-pending-note>/);
        expect(source).toContain("$_('species_detail.ebird_pending_note'");
    });
});
