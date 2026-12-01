import { describe, expect, it, vi } from 'vitest';

import type { BlockedSpeciesEntry } from '../api/settings';
import { SpeciesEntryNames } from './species-entry-names.svelte';

const titmouse: BlockedSpeciesEntry = { common_name: 'Американская гренадерка', scientific_name: 'Baeolophus bicolor', taxa_id: 13632 };
const martin: BlockedSpeciesEntry = { common_name: 'Eurasian Crag Martin', scientific_name: 'Ptyonoprogne rupestris', taxa_id: null };
const starling: BlockedSpeciesEntry = { common_name: 'Tristrams starling', scientific_name: null, taxa_id: null };

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
    let resolve: (value: T) => void = () => {};
    const promise = new Promise<T>((done) => { resolve = done; });
    return { promise, resolve };
}

describe('the names saved species entries are shown under', () => {
    it('shows each entry in the language the names were read in, and nothing for one with no identity', async () => {
        const names = new SpeciesEntryNames(async () => ['Cincia bicolore', 'Rondine montana', null]);

        await names.readMissing([titmouse, martin, starling]);

        expect(names.shownName(titmouse)).toBe('Cincia bicolore');
        expect(names.shownName(martin)).toBe('Rondine montana');
        expect(names.shownName(starling)).toBeNull();
    });

    it('asks only for entries it has not read, so adding one does not read the list again', async () => {
        const read = vi.fn(async (entries: BlockedSpeciesEntry[]) => entries.map((entry) => `name of ${entry.common_name}`));
        const names = new SpeciesEntryNames(read);

        await names.readMissing([titmouse]);
        await names.readMissing([titmouse, martin]);
        await names.readMissing([titmouse, martin]);

        expect(read.mock.calls.map(([entries]) => entries)).toEqual([[titmouse], [martin]]);
    });

    it('reads every entry again when the language changes and keeps the old names until they answer', async () => {
        const italian = deferred<(string | null)[]>();
        const read = vi.fn().mockResolvedValueOnce(['Tufted Titmouse']).mockReturnValueOnce(italian.promise);
        const names = new SpeciesEntryNames(read);
        await names.readMissing([titmouse]);

        const reading = names.readAgain([titmouse]);
        expect(names.shownName(titmouse)).toBe('Tufted Titmouse');

        italian.resolve(['Cincia bicolore']);
        await reading;
        expect(names.shownName(titmouse)).toBe('Cincia bicolore');
    });

    it('drops an answer asked before the language changed', async () => {
        const english = deferred<(string | null)[]>();
        const read = vi.fn().mockReturnValueOnce(english.promise).mockResolvedValueOnce(['Cincia bicolore']);
        const names = new SpeciesEntryNames(read);

        const before = names.readMissing([titmouse]);
        await names.readAgain([titmouse]);
        english.resolve(['Tufted Titmouse']);
        await before;

        expect(names.shownName(titmouse)).toBe('Cincia bicolore');
    });

    it('shows the saved names when the read fails, and asks again next time', async () => {
        const read = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(['Cincia bicolore']);
        const names = new SpeciesEntryNames(read);

        await names.readMissing([titmouse]);
        expect(names.shownName(titmouse)).toBeNull();

        await names.readMissing([titmouse]);
        expect(names.shownName(titmouse)).toBe('Cincia bicolore');
    });

    it('shows the saved names, not the previous language, when the read after a language change fails', async () => {
        const read = vi.fn().mockResolvedValueOnce(['Tufted Titmouse', 'Eurasian Crag Martin']).mockRejectedValueOnce(new Error('offline'));
        const names = new SpeciesEntryNames(read);
        await names.readMissing([titmouse, martin]);

        await names.readAgain([titmouse, martin]);

        expect(names.shownName(titmouse)).toBeNull();
        expect(names.shownName(martin)).toBeNull();
    });

    it('asks nothing for an empty list', async () => {
        const read = vi.fn();
        const names = new SpeciesEntryNames(read);

        await names.readMissing([]);
        await names.readAgain([]);

        expect(read).not.toHaveBeenCalled();
    });
});
