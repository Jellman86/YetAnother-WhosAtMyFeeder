import { describe, expect, it } from 'vitest';
import notableNearbySource from './NotableNearby.svelte?raw';
import dashboardSource from '../pages/Dashboard.svelte?raw';
import speciesCardSource from './SpeciesDetailModal.svelte?raw';
import recordReferenceSource from './record/RecordSpeciesReference.svelte?raw';

describe('Notable nearby opens the species card', () => {
    it('each sighting is a real button that hands the species and its notable checklists up', () => {
        expect(notableNearbySource).toContain('onselectspecies?: (species: string, ebirdSpeciesCode?: string, notableObservations?: EbirdObservation[]) => void');
        // The report's own eBird code and grouped checklists go with the name (#1173).
        expect(notableNearbySource).toContain('onselectspecies?.(observationName, observation.species_code ?? undefined, group.observations)');
        // A row without a handler or a name is honestly inert, not silently dead.
        expect(notableNearbySource).toContain('disabled={!onselectspecies || !observationName}');
        // Keyboard-visible focus per the accessibility floor.
        expect(notableNearbySource).toContain('focus-visible:ring-2');
        expect(notableNearbySource).toContain('open_species');
    });

    it('the dashboard routes it into its existing species modal', () => {
        expect(dashboardSource).toContain('onselectspecies={(species, code, observations) => openSpecies(species, code, observations)}');
        expect(dashboardSource).toContain('<SpeciesDetailModal speciesName={selectedSpecies} scientificName={selectedScientificName} ebirdSpeciesCode={selectedEbirdCode} ebirdNotableObservations={selectedNotableObservations}');
        // Any other way into the card carries no code or notable seed, and closing clears both.
        expect(dashboardSource).toContain('onViewSpecies={(species: string, scientificName?: string | null) => openSpecies(species, undefined, undefined, scientificName)}');
        expect(dashboardSource).toContain('selectedEbirdCode = null;');
        expect(dashboardSource).toContain('selectedNotableObservations = null;');
    });

    it('the species card asks eBird with that code, groups checklists, shows bird counts, and links checklists', () => {
        expect(speciesCardSource).toContain('ebirdSpeciesCode?: string | null;');
        expect(speciesCardSource).toContain('ebirdNotableObservations?: EbirdObservation[] | null;');
        expect(speciesCardSource).toContain('fetchEbirdNearby(name, sciName, speciesCode ?? undefined)');
        expect(speciesCardSource).toContain('mergeAndGroupEbirdSightings');
        expect(speciesCardSource).toContain('formatEbirdBirdCount');
        expect(speciesCardSource).toContain('ebirdChecklistUrl');
        expect(speciesCardSource).toContain('shouldShowEbirdReportTaxa');
        expect(speciesCardSource).toContain('data-ebird-report-taxon');
        expect(speciesCardSource).toContain('data-ebird-checklist-link');
        expect(speciesCardSource).toContain('data-ebird-show-all-locations');
        expect(speciesCardSource).toContain('countKnownEbirdPlaces');
        expect(speciesCardSource).toContain('formatEbirdGroupCountLabel');
        expect(notableNearbySource).toContain('group.placeCount');
    });

    it('guards seasonality and range map loaders against late responses after switching species', () => {
        expect(speciesCardSource).toContain('seasonalityRequestVersion');
        expect(speciesCardSource).toContain('rangeMapRequestVersion');
        expect(speciesCardSource).toMatch(/async function loadSeasonality[\s\S]*?version !== seasonalityRequestVersion/);
        expect(speciesCardSource).toMatch(/async function loadRangeMap[\s\S]*?version !== rangeMapRequestVersion/);
    });

    it('surfaces eBird fallback warnings honestly in both the record and the species modal', () => {
        // Record renders sightings.warning even when the fallback returned zero rows.
        const warningPos = recordReferenceSource.indexOf('data-ebird-warning');
        const emptyPos = recordReferenceSource.indexOf('detection.ebird_none_nearby');
        expect(warningPos).toBeGreaterThan(-1);
        expect(emptyPos).toBeGreaterThan(warningPos);

        // Modal uses a dedicated Notable-only notice instead of claiming general sightings are listed.
        expect(speciesCardSource).toContain('species_detail.ebird_fallback_notable_only');
    });

    it('tags taxon lines in map popups with data-ebird-report-taxon in both the record and modal', () => {
        expect(recordReferenceSource).toContain("dataAttribute: 'data-ebird-report-taxon'");
        expect(speciesCardSource).toContain("dataAttribute: 'data-ebird-report-taxon'");
    });

    it('marks notable eBird reports with a shared info StatusChip and map popup chip in both the record and modal', () => {
        for (const source of [speciesCardSource, recordReferenceSource]) {
            expect(source).toContain('countKnownNotableEbirdSightings');
            expect(source).toContain('formatEbirdNotableLabel');
            expect(source).toContain('formatEbirdNotableCount');
            expect(source).toContain('ebirdMapPopupNotableLine');
            expect(source).toContain('tone="info"');
            expect(source).toContain('data-ebird-notable');
        }
        // RecordSpeciesReference must not issue a new eBird notable call on its own.
        expect(recordReferenceSource).not.toContain('fetchEbirdNotable');
    });

    it('resets observedLocalRecord when switching species in-place and guards stale guest history refreshes', () => {
        // Switching from a locally observed species to a catalogue-only species must clear
        // observedLocalRecord so a subsequent guest publicHistoryVersion tick cannot close the modal.
        expect(speciesCardSource).toMatch(/async function loadSpeciesDetails\(\)[\s\S]*?stats = null;\s*observedLocalRecord = false;/);
        // statsLoader.clear is invoked by invalidate() during same-species refresh, so it must not clear observedLocalRecord.
        expect(speciesCardSource).toContain('clear: () => { stats = null; },');
        // Stale or superseded guest history refreshes must check applied and detailsRequestVersion before closing.
        expect(speciesCardSource).toMatch(/const detailsVersion = detailsRequestVersion;[\s\S]*?statsLoader\.load\(\)\.then\(\(applied\) => \{[\s\S]*?!applied[\s\S]*?detailsVersion !== detailsRequestVersion/);
    });
});
