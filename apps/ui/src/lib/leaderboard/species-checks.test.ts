import { describe, expect, it } from 'vitest';
import type { AudioSpeciesLeaderboardItem, LeaderboardSpeciesResponse } from '../api';
import {
    heardFor,
    heardLookup,
    needsSpeciesCheck,
    parseSpeciesPageLink,
    readRangeCheck,
    speciesChecksLink,
    windowSpeciesChecks,
    type RangeCheckReading
} from './species-checks';

type WindowSpecies = LeaderboardSpeciesResponse['species'][number];

function species(name: string, overrides: Partial<WindowSpecies> = {}): WindowSpecies {
    return {
        species: name,
        scientific_name: null,
        common_name: name,
        taxa_id: null,
        window_count: 3,
        window_prev_count: 0,
        window_delta: 3,
        window_percent: 0,
        window_confirmed_count: 0,
        window_visit_count: 1,
        window_prev_visit_count: 0,
        reported_nearby: false,
        ...overrides
    } as WindowSpecies;
}

function response(rows: WindowSpecies[], nearbyCheck: LeaderboardSpeciesResponse['nearby_check'] = 'checked'): LeaderboardSpeciesResponse {
    return {
        span: 'day',
        window_start: '2026-11-01T12:00:00Z',
        window_end: '2026-11-02T12:00:00Z',
        nearby_check: nearbyCheck,
        nearby_radius_km: nearbyCheck === 'checked' ? 50 : null,
        species: rows
    } as LeaderboardSpeciesResponse;
}

function heard(name: string, scientificName: string | null, count: number): AudioSpeciesLeaderboardItem {
    return { species: name, scientific_name: scientificName, heard_count: count } as AudioSpeciesLeaderboardItem;
}

describe('needsSpeciesCheck', () => {
    it('flags a species only the camera backs that nobody reported nearby', () => {
        expect(needsSpeciesCheck({ count: 4, heard_count: 0, confirmed_count: 0, reported_nearby: false }, { audioKnown: true })).toBe(true);
    });

    it('never flags a species a person confirmed or BirdNET heard', () => {
        expect(needsSpeciesCheck({ count: 4, heard_count: 0, confirmed_count: 1, reported_nearby: false }, { audioKnown: true })).toBe(false);
        expect(needsSpeciesCheck({ count: 4, heard_count: 2, confirmed_count: 0, reported_nearby: false }, { audioKnown: true })).toBe(false);
    });

    it('never flags when the nearby reports are unknown or include it', () => {
        expect(needsSpeciesCheck({ count: 4, heard_count: 0, confirmed_count: 0, reported_nearby: null }, { audioKnown: true })).toBe(false);
        expect(needsSpeciesCheck({ count: 4, heard_count: 0, confirmed_count: 0, reported_nearby: true }, { audioKnown: true })).toBe(false);
    });

    it('does not count an unheard call as absence when BirdNET did not load', () => {
        expect(needsSpeciesCheck({ count: 4, heard_count: 3, confirmed_count: 0, reported_nearby: false }, { audioKnown: false })).toBe(true);
    });
});

describe('heardFor', () => {
    it('matches a call by scientific name before the localised name', () => {
        const lookup = heardLookup([heard('Bankivahuhn', 'Gallus gallus', 5), heard('Red Junglefowl', null, 1)]);
        expect(heardFor({ species: 'Red Junglefowl', scientific_name: 'Gallus gallus' }, lookup)?.heard_count).toBe(5);
        expect(heardFor({ species: 'red junglefowl', scientific_name: null }, lookup)?.heard_count).toBe(1);
        expect(heardFor({ species: 'Dunnock', scientific_name: 'Prunella modularis' }, lookup)).toBeUndefined();
    });

    it('does not mix up two different species given the same custom common name (#1326)', () => {
        const lookup = heardLookup([heard('Garden Bird', 'Prunella modularis', 4)]);
        expect(heardFor({ species: 'Garden Bird', scientific_name: 'Erithacus rubecula' }, lookup)).toBeUndefined();
        expect(heardFor({ species: 'Garden Bird', scientific_name: 'Prunella modularis' }, lookup)?.heard_count).toBe(4);
    });
});

describe('windowSpeciesChecks', () => {
    it('returns the flagged species of the window with their identity', () => {
        const checks = windowSpeciesChecks(
            response([
                species('Red Junglefowl', { scientific_name: 'Gallus gallus', taxa_id: 1 }),
                species('Dunnock', { reported_nearby: true }),
                species('European Robin', { window_confirmed_count: 2 })
            ]),
            []
        );
        expect(checks.map((check) => [check.species, check.scientific_name, check.taxa_id])).toEqual([['Red Junglefowl', 'Gallus gallus', 1]]);
    });

    it('clears a species BirdNET heard in the window, as the Species page does', () => {
        const rows = response([species('Red Junglefowl', { scientific_name: 'Gallus gallus' })]);
        expect(windowSpeciesChecks(rows, [heard('Red Junglefowl', 'Gallus gallus', 2)])).toEqual([]);
        expect(windowSpeciesChecks(rows, null)).toHaveLength(1);
    });

    it('never flags the unidentified row, which the visit queue already holds', () => {
        expect(windowSpeciesChecks(response([species('Unknown Bird', { reported_nearby: null })]), [])).toEqual([]);
    });
});

describe('the link to the Species page checks', () => {
    it('opens the Dashboard\'s window at the checks', () => {
        expect(speciesChecksLink('rolling')).toBe('/species?span=day#checks');
        // On Today the Dashboard opens the Leaderboard on Today, the window its checks were read for.
        expect(speciesChecksLink('today')).toBe('/species?span=today#checks');
        expect(parseSpeciesPageLink('?span=today', '#checks')).toEqual({ span: 'today', customRange: null, focusChecks: true });
        expect(parseSpeciesPageLink('?span=day', '#checks')).toEqual({ span: 'day', customRange: null, focusChecks: true });
    });

    it('reads Today and keeps day for the last 24 hours', () => {
        expect(parseSpeciesPageLink('?span=today', '')).toEqual({ span: 'today', customRange: null, focusChecks: false });
        expect(parseSpeciesPageLink('?span=day', '')).toEqual({ span: 'day', customRange: null, focusChecks: false });
        expect(parseSpeciesPageLink('?span=week', '')).toEqual({ span: 'week', customRange: null, focusChecks: false });
        expect(parseSpeciesPageLink('?span=month', '')).toEqual({ span: 'month', customRange: null, focusChecks: false });
        expect(parseSpeciesPageLink('?span=Today', '')).toEqual({ span: null, customRange: null, focusChecks: false });
    });

    it('keeps the page default for a missing or unknown span', () => {
        expect(parseSpeciesPageLink('', '')).toEqual({ span: null, customRange: null, focusChecks: false });
        expect(parseSpeciesPageLink('?span=decade', '#other')).toEqual({ span: null, customRange: null, focusChecks: false });
        expect(parseSpeciesPageLink('?span=all', '')).toEqual({ span: 'all', customRange: null, focusChecks: false });
    });

    it('reads valid custom date range links and ignores inverted or incomplete ones', () => {
        expect(parseSpeciesPageLink('?span=custom&start=2026-10-01&end=2026-10-15', '')).toEqual({
            span: 'custom',
            customRange: { start: '2026-10-01', end: '2026-10-15' },
            focusChecks: false
        });
        expect(parseSpeciesPageLink('?start=2026-10-01&end=2026-10-15', '')).toEqual({
            span: 'custom',
            customRange: { start: '2026-10-01', end: '2026-10-15' },
            focusChecks: false
        });
        expect(parseSpeciesPageLink('?span=custom&start=2026-10-15&end=2026-10-01', '')).toEqual({
            span: null,
            customRange: null,
            focusChecks: false
        });
        expect(parseSpeciesPageLink('?span=custom&start=2026-10-01', '')).toEqual({
            span: null,
            customRange: null,
            focusChecks: false
        });
    });
});

describe('readRangeCheck', () => {
    const unread: RangeCheckReading = { status: 'loading', checks: [], nearbyRadiusKm: null };

    it('reads a check that ran as measured, with its radius', () => {
        const reading = readRangeCheck(unread, response([species('Red Junglefowl', { scientific_name: 'Gallus gallus' })]), []);
        expect(reading.status).toBe('ready');
        expect(reading.checks.map((check) => check.species)).toEqual(['Red Junglefowl']);
        expect(reading.nearbyRadiusKm).toBe(50);
    });

    it('does not read zero checks from a 200 whose nearby evidence was unavailable', () => {
        const unmeasured = response([species('Red Junglefowl', { reported_nearby: null }), species('Dunnock', { reported_nearby: null })], 'unavailable');
        expect(readRangeCheck(unread, unmeasured, [])).toEqual({ status: 'unavailable', checks: [], nearbyRadiusKm: null });
    });

    it('keeps the last measured list, marked unavailable, when a later read cannot measure', () => {
        const measured = readRangeCheck(unread, response([species('Red Junglefowl')]), []);
        const later = readRangeCheck(measured, response([species('Red Junglefowl', { reported_nearby: null })], 'unavailable'), []);
        expect(later.status).toBe('unavailable');
        expect(later.checks).toBe(measured.checks);
        expect(later.nearbyRadiusKm).toBe(50);
    });

    it('treats a check that is switched off as no pending work, not as a failure', () => {
        const measured = readRangeCheck(unread, response([species('Red Junglefowl')]), []);
        expect(readRangeCheck(measured, response([species('Red Junglefowl', { reported_nearby: null })], 'off'), [])).toEqual({
            status: 'off',
            checks: [],
            nearbyRadiusKm: null
        });
    });
});
