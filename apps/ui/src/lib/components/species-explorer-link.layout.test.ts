import { describe, expect, it } from 'vitest';
import appSource from '../../App.svelte?raw';
import modalSource from './SpeciesDetailModal.svelte?raw';
import speciesSource from '../pages/Species.svelte?raw';
import dashboardSource from '../pages/Dashboard.svelte?raw';
import eventsSource from '../pages/Events.svelte?raw';
import audioHistorySource from '../pages/AudioHistory.svelte?raw';
import aboutSource from '../pages/About.svelte?raw';

describe('species detail modal Explorer link (#1391)', () => {
    it('places an accessible Explorer link beneath the Recent captures grid and omits it for no_local_visits', () => {
        const recentSectionStart = modalSource.indexOf('data-species-recent-sightings');
        const noLocalStart = modalSource.indexOf('data-species-no-local-visits');
        const linkPos = modalSource.indexOf('data-species-view-in-explorer');

        expect(recentSectionStart).toBeGreaterThan(-1);
        expect(noLocalStart).toBeGreaterThan(recentSectionStart);
        expect(linkPos).toBeGreaterThan(recentSectionStart);
        expect(linkPos).toBeLessThan(noLocalStart);

        expect(modalSource).toContain('buildSpeciesExplorerLink');
        expect(modalSource).toContain('resolveSpeciesExplorerFilter');
        expect(modalSource).toContain('isPlainClick');
        expect(modalSource).toContain('btn btn-secondary');
    });

    it('passes the Leaderboard custom date range and SPA navigation into SpeciesDetailModal', () => {
        expect(speciesSource).toContain('customRange: shownCustomRange');
        expect(speciesSource).toContain('onNavigate');
        expect(appSource).toMatch(/loader=\{loadSpeciesPage\}\s*props=\{\{\s*onNavigate: navigate\s*\}\}/);
        expect(appSource).toMatch(/loader=\{loadAudioHistoryPage\}\s*props=\{\{\s*onNavigate: navigate\s*\}\}/);
        expect(appSource).toMatch(/loader=\{loadAboutPage\}\s*props=\{\{\s*onNavigate: navigate\s*\}\}/);
    });

    it('wires in-app navigation for every page that opens SpeciesDetailModal', () => {
        expect(dashboardSource).toMatch(/<SpeciesDetailModal[\s\S]*?onNavigate=\{onnavigate\}/);
        expect(audioHistorySource).toMatch(/<SpeciesDetailModal[\s\S]*?\{onNavigate\}/);
        expect(aboutSource).toMatch(/<SpeciesDetailModal[\s\S]*?\{onNavigate\}/);
        expect(eventsSource).toMatch(/<SpeciesDetailModal[\s\S]*?onNavigate=\{/);
    });
});
