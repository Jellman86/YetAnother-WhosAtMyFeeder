import { describe, expect, it } from 'vitest';

import { parseExplorerQuery } from '../utils/explorer-query';
import { blockedNameLeftoverLines, blockedNameReviewPath } from './blocked-name-leftovers';

const starling = { scientific_name: 'Onychognathus tristramii', common_name: "Tristram's Starling", taxa_id: 123 };
const ibis = { scientific_name: 'Bostrychia hagedash', common_name: 'Hadeda Ibis', taxa_id: null };

describe('captures that still carry a blocked name', () => {
    it('gives a line to each blocked entry the server found captures for, in the list order', () => {
        const lines = blockedNameLeftoverLines([ibis, starling], ['Feral pigeon'], {
            species: [
                { ...starling, capture_count: 3, explorer_species: 'taxa:123' },
                { scientific_name: 'bostrychia hagedash', common_name: null, taxa_id: null, capture_count: 1, explorer_species: 'Hadeda Ibis' }
            ],
            labels: [{ label: 'Feral pigeon', capture_count: 2, explorer_species: 'Feral pigeon' }]
        });

        expect(lines).toEqual([
            { name: 'Hadeda Ibis (Bostrychia hagedash)', captureCount: 1, explorerSpecies: 'Hadeda Ibis' },
            { name: "Tristram's Starling (Onychognathus tristramii)", captureCount: 3, explorerSpecies: 'taxa:123' },
            { name: 'Feral pigeon', captureCount: 2, explorerSpecies: 'Feral pigeon' }
        ]);
    });

    it('names each line as its chip is shown, in the language on screen', () => {
        const report = { species: [{ ...starling, capture_count: 3, explorer_species: 'taxa:123' }], labels: [] };

        expect(blockedNameLeftoverLines([starling], [], report, () => 'Storno di Tristram')).toEqual([
            { name: 'Storno di Tristram (Onychognathus tristramii)', captureCount: 3, explorerSpecies: 'taxa:123' }
        ]);
    });

    it('says nothing about an entry removed from the list, or one the server did not report', () => {
        const report = { species: [{ ...starling, capture_count: 3, explorer_species: 'taxa:123' }], labels: [{ label: 'Gone', capture_count: 1, explorer_species: 'Gone' }] };

        expect(blockedNameLeftoverLines([ibis], [], report)).toEqual([]);
    });

    it('counts an older saved label under the species chip the page shows it as', () => {
        // Settings shows a saved label that names one species as that species, without saving it
        // back, so the report still has it among the labels.
        const report = { species: [], labels: [{ label: "tristram's starling", capture_count: 2, explorer_species: 'taxa:123' }] };

        expect(blockedNameLeftoverLines([starling], [], report)).toEqual([
            { name: "Tristram's Starling (Onychognathus tristramii)", captureCount: 2, explorerSpecies: 'taxa:123' }
        ]);
    });

    it('prefers the saved species over an older label naming the same species', () => {
        const report = {
            species: [{ ...starling, capture_count: 3, explorer_species: 'taxa:123' }],
            labels: [{ label: 'Onychognathus tristramii', capture_count: 2, explorer_species: 'taxa:123' }]
        };

        expect(blockedNameLeftoverLines([starling], [], report)).toEqual([
            { name: "Tristram's Starling (Onychognathus tristramii)", captureCount: 3, explorerSpecies: 'taxa:123' }
        ]);
    });

    it('links to the Explorer showing that species as captures, so the cards number what the line counts', () => {
        const path = blockedNameReviewPath('taxa:123');

        expect(path).toBe('/events?species=taxa%3A123&show=captures');
        const query = parseExplorerQuery(path.split('?')[1], { owner: true });
        expect(query.speciesFilter).toBe('taxa:123');
        expect(query.groupVisits).toBe(false);
    });

    it('keeps a name with spaces and punctuation intact through the address', () => {
        const query = parseExplorerQuery(blockedNameReviewPath("Tristram's Starling (juvenile)").split('?')[1], { owner: true });

        expect(query.speciesFilter).toBe("Tristram's Starling (juvenile)");
    });
});
