import { describe, expect, it } from 'vitest';
import speciesSource from './Species.svelte?raw';
import audioHistorySource from './AudioHistory.svelte?raw';
import modalSource from '../components/SpeciesDetailModal.svelte?raw';

describe('standardised custom date range across Leaderboard and Audio history (#1305)', () => {
    it('offers Custom in both period selectors with From/To date inputs and max=today', () => {
        expect(speciesSource).toContain("{ value: 'custom', label: $_('events.filters.custom', { default: 'Custom' }) }");
        expect(speciesSource).toContain('data-leaderboard-custom-range');
        expect(speciesSource).toContain('data-leaderboard-custom-start');
        expect(speciesSource).toContain('data-leaderboard-custom-end');
        expect(speciesSource).toContain("$_('events.filters.start_date', { default: 'From' })");
        expect(speciesSource).toContain("$_('events.filters.end_date', { default: 'To' })");
        expect(speciesSource).toContain('max={todayYmd}');

        expect(audioHistorySource).toContain("if (window === 'custom') return $_('events.filters.custom', { default: 'Custom' });");
        expect(audioHistorySource).toContain('data-audio-custom-range');
        expect(audioHistorySource).toContain('data-audio-custom-start');
        expect(audioHistorySource).toContain('data-audio-custom-end');
        expect(audioHistorySource).toContain("$_('events.filters.start_date', { default: 'From' })");
        expect(audioHistorySource).toContain("$_('events.filters.end_date', { default: 'To' })");
        expect(audioHistorySource).toContain('max={todayYmd}');
    });

    it('validates custom dates before requesting and explains incomplete, inverted, or over-limit ranges', () => {
        expect(speciesSource).toContain('validateCustomDateRange(customStartDate, customEndDate)');
        expect(speciesSource).toContain("$_('events.filters.custom_range_inverted'");
        expect(speciesSource).toContain("$_('events.filters.custom_range_incomplete'");
        expect(speciesSource).toContain("$_('events.filters.custom_range_too_long'");
        expect(speciesSource).toContain("dateRange={loadedSpan === 'custom' && leaderboardWindow");

        expect(audioHistorySource).toContain('validateCustomDateRange(customStartDate, customEndDate)');
        expect(audioHistorySource).toContain("$_('events.filters.custom_range_inverted'");
        expect(audioHistorySource).toContain("$_('events.filters.custom_range_incomplete'");
        expect(audioHistorySource).toContain("$_('events.filters.custom_range_too_long'");
    });

    it('names custom visits in the species detail modal when opened from a custom Leaderboard row', () => {
        expect(modalSource).toContain("if (openedFrom?.span === 'custom') return $_('species_detail.visits_custom', { default: 'Visits, custom range' });");
    });
});
