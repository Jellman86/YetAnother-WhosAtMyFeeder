import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ blockSuggestedSpecies: vi.fn(), undoReviewDecision: vi.fn() }));
const stores = vi.hoisted(() => ({
    recordOwnerSpeciesChoice: vi.fn(), updateDetection: vi.fn(), load: vi.fn(async () => {}), show: vi.fn()
}));
vi.mock('../api', async () => ({ ...(await import('../api/classifier')), ...api }));
const session = vi.hoisted(() => ({ sessionGeneration: 1 }));
vi.mock('../stores/auth.svelte', () => ({ authStore: session }));
vi.mock('../stores/detections.svelte', () => ({ detectionsStore: stores }));
vi.mock('../stores/settings.svelte', () => ({ settingsStore: { load: stores.load } }));
vi.mock('../stores/toast.svelte', () => ({ toastStore: { show: stores.show } }));

import type { Detection } from '../api';
import { IdentificationChangedError, UndoRefusedError } from '../api/classifier';
import { blockShownSpecies, speciesCanBeBlocked, undoOwnerDecision } from './species-block';

const starling = {
    frigate_event: 'starling', display_name: "Tristram's Starling", category_name: 'Onychognathus tristramii',
    score: 0.79, manual_tagged: false, is_hidden: false
} as Detection;
const unknown = { ...starling, display_name: 'Unknown Bird', category_name: 'Unknown Bird', score: 0 } as Detection;

beforeEach(() => { vi.clearAllMocks(); });

describe('speciesCanBeBlocked', () => {
    it('offers a species the model named, whatever its score and whether or not it is new here', () => {
        expect(speciesCanBeBlocked(starling)).toBe(true);
        expect(speciesCanBeBlocked({ ...starling, score: 0.1 })).toBe(true);
    });

    it('does not offer what the server refuses: hidden, named by a person, or no species', () => {
        expect(speciesCanBeBlocked({ ...starling, is_hidden: true })).toBe(false);
        expect(speciesCanBeBlocked({ ...starling, manual_tagged: true })).toBe(false);
        for (const display_name of ['Unknown Bird', 'unknown', 'Unidentified', 'No bird', ' ']) {
            expect(speciesCanBeBlocked({ ...starling, display_name }), display_name).toBe(false);
        }
    });
});

describe('blockShownSpecies', () => {
    it('sends the name the owner was shown and puts the answer on every list', async () => {
        api.blockSuggestedSpecies.mockResolvedValue({ capture: unknown, undoToken: 'token' });
        await expect(blockShownSpecies(starling)).resolves.toEqual({ capture: unknown, undoToken: 'token' });
        expect(api.blockSuggestedSpecies).toHaveBeenCalledWith('starling', 'Onychognathus tristramii');
        expect(stores.recordOwnerSpeciesChoice).toHaveBeenCalledWith(unknown);
        // Settings shows the blocked list, so its copy is read again.
        expect(stores.load).toHaveBeenCalledOnce();
        expect(stores.show).not.toHaveBeenCalled();
    });

    it('says what a capture changed elsewhere reads now, shows that, and still reports the refusal', async () => {
        const current = { display_name: 'Dunnock', category_name: 'Prunella modularis', manual_tagged: true };
        const refusal = new IdentificationChangedError('It now reads Dunnock.', current as IdentificationChangedError['current']);
        api.blockSuggestedSpecies.mockRejectedValue(refusal);
        await expect(blockShownSpecies(starling)).rejects.toBe(refusal);
        expect(stores.updateDetection).toHaveBeenCalledWith({ ...starling, ...current });
        expect(stores.show).toHaveBeenCalledWith('It now reads Dunnock.', 'info');
        expect(stores.recordOwnerSpeciesChoice).not.toHaveBeenCalled();
    });

    it('reports a failure and changes nothing on screen', async () => {
        api.blockSuggestedSpecies.mockRejectedValue(new Error('The database is busy.'));
        await expect(blockShownSpecies(starling)).rejects.toThrow();
        expect(stores.show).toHaveBeenCalledWith('The database is busy.', 'error');
        expect(stores.recordOwnerSpeciesChoice).not.toHaveBeenCalled();
        expect(stores.updateDetection).not.toHaveBeenCalled();
    });
});

describe('undoOwnerDecision', () => {
    it('restores the capture over any list read begun before the undo', async () => {
        api.undoReviewDecision.mockResolvedValue(starling);
        await expect(undoOwnerDecision(unknown, 'token')).resolves.toBe(starling);
        expect(api.undoReviewDecision).toHaveBeenCalledWith('starling', 'token');
        expect(stores.recordOwnerSpeciesChoice).toHaveBeenCalledWith(starling);
        expect(stores.load).toHaveBeenCalledOnce();
    });

    it('leaves a refusal to the line beside the decision, and reports any other failure', async () => {
        const refusal = new UndoRefusedError('This capture changed after your decision.', 'decision_changed');
        api.undoReviewDecision.mockRejectedValueOnce(refusal);
        await expect(undoOwnerDecision(unknown, 'token')).rejects.toBe(refusal);
        expect(stores.show).not.toHaveBeenCalled();
        api.undoReviewDecision.mockRejectedValueOnce(new Error('Failed to fetch'));
        await expect(undoOwnerDecision(unknown, 'token')).rejects.toThrow();
        expect(stores.show).toHaveBeenCalledWith(expect.any(String), 'error');
        expect(stores.recordOwnerSpeciesChoice).not.toHaveBeenCalled();
    });
});

describe('an answer that arrives after its owner signed out', () => {
    const signOutThen = (settle: () => unknown) => async () => { session.sessionGeneration += 1; return settle(); };
    const refused = new IdentificationChangedError('It now reads Dunnock.', { display_name: 'Dunnock' } as IdentificationChangedError['current']);

    it.each([
        ['a block', api.blockSuggestedSpecies, () => ({ capture: unknown, undoToken: 'token' }), () => blockShownSpecies(starling)],
        ['a refused block', api.blockSuggestedSpecies, () => { throw refused; }, () => blockShownSpecies(starling)],
        ['an undo', api.undoReviewDecision, () => starling, () => undoOwnerDecision(unknown, 'token')],
        ['a failed undo', api.undoReviewDecision, () => { throw new Error('Failed to fetch'); }, () => undoOwnerDecision(unknown, 'token')]
    ])('%s puts nothing on a guest\'s screen', async (_name, request, settle, act) => {
        request.mockImplementation(signOutThen(settle));
        await act().catch(() => undefined);
        expect(request).toHaveBeenCalledOnce();
        for (const write of [stores.recordOwnerSpeciesChoice, stores.updateDetection, stores.load, stores.show]) {
            expect(write).not.toHaveBeenCalled();
        }
    });
});
