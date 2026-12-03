import { describe, expect, it } from 'vitest';
import notableNearbySource from './NotableNearby.svelte?raw';
import dashboardSource from '../pages/Dashboard.svelte?raw';
import speciesCardSource from './SpeciesDetailModal.svelte?raw';

describe('Notable nearby opens the species card', () => {
    it('each sighting is a real button that hands the species up', () => {
        expect(notableNearbySource).toContain('onselectspecies?: (species: string, ebirdSpeciesCode?: string) => void');
        // The report's own eBird code goes with the name, so the card does not look the name up again (#1173).
        expect(notableNearbySource).toContain('onselectspecies?.(observationName, observation.species_code ?? undefined)');
        // A row without a handler or a name is honestly inert, not silently dead.
        expect(notableNearbySource).toContain('disabled={!onselectspecies || !observationName}');
        // Keyboard-visible focus per the accessibility floor.
        expect(notableNearbySource).toContain('focus-visible:ring-2');
        expect(notableNearbySource).toContain('open_species');
    });

    it('the dashboard routes it into its existing species modal', () => {
        expect(dashboardSource).toContain('onselectspecies={(species, code) => openSpecies(species, code)}');
        expect(dashboardSource).toContain('<SpeciesDetailModal speciesName={selectedSpecies} ebirdSpeciesCode={selectedEbirdCode}');
        // Any other way into the card carries no code, and closing clears the last report's code.
        expect(dashboardSource).toContain('onViewSpecies={(species: string) => openSpecies(species)}');
        expect(dashboardSource).toContain('selectedEbirdCode = null;');
    });

    it('the species card asks eBird with that code and names each report taxon when results differ from the card', () => {
        expect(speciesCardSource).toContain('ebirdSpeciesCode?: string | null;');
        expect(speciesCardSource).toContain('fetchEbirdNearby(name, sciName, ebirdSpeciesCode ?? undefined)');
        expect(speciesCardSource).toContain('shouldShowEbirdReportTaxa');
        expect(speciesCardSource).toContain('data-ebird-report-taxon');
    });
});
