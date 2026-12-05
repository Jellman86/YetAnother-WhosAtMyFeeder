import { describe, expect, it } from 'vitest';
import { ebirdSightingStatus, ebirdStatusLabel, type EbirdSightingStatus } from './ebird-sighting-status';

// eBird says two things about a report: whether it is valid, and whether a reviewer looked at it
// (#1173). The card claims only what those two flags say.
describe('ebirdSightingStatus', () => {
    it.each<[boolean | null | undefined, boolean | null | undefined, EbirdSightingStatus]>([
        // eBird's filters accept most reports without a reviewer, so a valid report is valid either way.
        [true, false, 'valid'],
        [true, true, 'valid'],
        [true, null, 'valid'],
        [false, false, 'pending'],
        [false, true, 'not_confirmed'],
        [false, null, 'unconfirmed'],
        [false, undefined, 'unconfirmed'],
        [null, false, 'unknown'],
        [null, true, 'unknown'],
        [undefined, undefined, 'unknown']
    ])('valid %s and reviewed %s is %s', (valid, reviewed, status) => {
        expect(ebirdSightingStatus({ obs_valid: valid, obs_reviewed: reviewed })).toBe(status);
    });
});

describe('ebirdStatusLabel', () => {
    const english = (_key: string, options: { default: string }): string => options.default;

    it('names every status that makes a claim, and nothing for a report eBird did not judge', () => {
        expect(ebirdStatusLabel('valid', english)).toBe('Valid observation');
        expect(ebirdStatusLabel('pending', english)).toBe('Unconfirmed, not reviewed yet');
        expect(ebirdStatusLabel('not_confirmed', english)).toBe('Not confirmed by eBird reviewers');
        expect(ebirdStatusLabel('unconfirmed', english)).toBe('Unconfirmed');
        expect(ebirdStatusLabel('unknown', english)).toBeNull();
    });

    it('reads each label from its own key', () => {
        const keys: string[] = [];
        ebirdStatusLabel('not_confirmed', (key, options) => (keys.push(key), options.default));
        expect(keys).toEqual(['species_detail.ebird_status_not_confirmed']);
    });
});
