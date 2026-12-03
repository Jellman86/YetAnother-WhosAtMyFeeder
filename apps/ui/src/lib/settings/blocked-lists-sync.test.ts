import { describe, expect, it } from 'vitest';
import { blockedListBases, blockedListsEdited, blockedListsMayHaveChanged } from './blocked-lists-sync';

const robin = { scientific_name: 'Erithacus rubecula', common_name: 'European Robin', taxa_id: 13094 };
const pigeon = { scientific_name: 'Columba livia', common_name: 'Rock Pigeon', taxa_id: 3017 };

describe('blocked lists changed elsewhere', () => {
    it('reads the lists again after Block this species, its Undo, or another save that names them', () => {
        expect(blockedListsMayHaveChanged(['blocked_species'])).toBe(true);
        expect(blockedListsMayHaveChanged(['blocked_labels', 'classification_threshold'])).toBe(true);
    });

    it('leaves the lists alone after a save that names other settings only', () => {
        expect(blockedListsMayHaveChanged(['classification_threshold'])).toBe(false);
    });

    it('reads them again when a config import changes the classification section', () => {
        expect(blockedListsMayHaveChanged(['classification'])).toBe(true);
    });

    it('reads them again when a notice does not say what changed', () => {
        expect(blockedListsMayHaveChanged(null)).toBe(true);
    });
});

describe('a form holding blocked-list edits', () => {
    const filledWith = { labels: ['sparrow'], species: [robin] };

    it('is unedited while it shows the lists it was filled with', () => {
        expect(blockedListsEdited({ labels: ['sparrow'], species: [robin] }, filledWith)).toBe(false);
    });

    it('is edited once a species or a label is added or removed', () => {
        expect(blockedListsEdited({ labels: ['sparrow'], species: [robin, pigeon] }, filledWith)).toBe(true);
        expect(blockedListsEdited({ labels: [], species: [robin] }, filledWith)).toBe(true);
    });
});

describe('what a save says it was edited from', () => {
    it('sends the lists as the server last gave them', () => {
        expect(blockedListBases({ labels: ['sparrow'], species: [robin] })).toEqual({
            blocked_labels_base: ['sparrow'],
            blocked_species_base: [robin]
        });
    });
});
