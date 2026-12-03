import { describe, expect, it } from 'vitest';
import { blockedListsEdited, blockedListsMayHaveChanged, blockedListsRead, blockedListsSave } from './blocked-lists-sync';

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

const sparrow = { scientific_name: 'Passer italiae', common_name: 'Italian Sparrow', taxa_id: 201233 };

// Saved: the robin as a species and "Rock Pigeon" as an older label, which the editor shows as the pigeon.
const read = blockedListsRead(
    { labels: ['Rock Pigeon', 'Mystery finch'], species: [robin] },
    { legacyBlockedLabels: ['Mystery finch'], shownAs: [{ label: 'Rock Pigeon', entry: pigeon }] }
);

describe('the blocked lists as the editor shows them', () => {
    it('offers an older label that names one species as that species, and keeps the rest as labels', () => {
        expect(read.form).toEqual({ labels: ['Mystery finch'], species: [robin, pigeon] });
        expect(read.loaded).toEqual({ labels: ['Rock Pigeon', 'Mystery finch'], species: [robin] });
    });
});

describe('what a save sends for the blocked lists', () => {
    it('sends nothing for lists the owner did not edit, so an older label is never re-sent as a species', () => {
        expect(blockedListsSave(read, read.form)).toEqual({});
    });

    it('sends an added species against the species list it read', () => {
        expect(blockedListsSave(read, { labels: ['Mystery finch'], species: [robin, pigeon, sparrow] })).toEqual({
            blocked_species: [robin, sparrow],
            blocked_species_base: [robin]
        });
    });

    it('removes the older label behind a species shown from it, and leaves the species list alone', () => {
        expect(blockedListsSave(read, { labels: ['Mystery finch'], species: [robin] })).toEqual({
            blocked_labels: ['Mystery finch'],
            blocked_labels_base: ['Rock Pigeon', 'Mystery finch']
        });
    });

    it('removes a saved species and an older label the owner removed', () => {
        expect(blockedListsSave(read, { labels: [], species: [pigeon] })).toEqual({
            blocked_labels: ['Rock Pigeon'],
            blocked_labels_base: ['Rock Pigeon', 'Mystery finch'],
            blocked_species: [],
            blocked_species_base: [robin]
        });
    });

    it('adds a typed label against the labels it read', () => {
        expect(blockedListsSave(read, { labels: ['Mystery finch', 'crow'], species: [robin, pigeon] })).toEqual({
            blocked_labels: ['Rock Pigeon', 'Mystery finch', 'crow'],
            blocked_labels_base: ['Rock Pigeon', 'Mystery finch']
        });
    });
});
