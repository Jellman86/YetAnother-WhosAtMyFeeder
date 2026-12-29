import { describe, expect, it } from 'vitest';
import dashboardSource from '../pages/Dashboard.svelte?raw';
import speciesBlockSource from '../utils/species-block.ts?raw';
import cardSource from './ReviewQueueCard.svelte?raw';
import modalSource from './ReviewQueueModal.svelte?raw';

describe('a new species asks for one human call in the review queue (#310)', () => {
    // A 34% Hadeda Ibis in Ohio should not have to be stumbled over in the
    // Explorer. The existing "Needs your call" queue is the home for it:
    // same card, same modal, one more reason.

    it('the dashboard reads unconfirmed newcomers with everything else that is waiting', () => {
        expect(dashboardSource).toContain('fetchReviewQueue');
        expect(dashboardSource).not.toContain('fetchNewSpeciesQueue');
        expect(dashboardSource).toContain('onblock={(detection) => whileWriting(detection, () => blockFromQueue(detection))}');
    });

    it('the card names every reason in words, not just a score', () => {
        // Each row says why it waits, whatever the reason, through the shared wording.
        expect(cardSource).toContain('reviewReasonMessage(');
        expect(cardSource).toContain('reviewReasonFor(detection, queue.reasons)');
        expect(cardSource).toContain('data-review-queue-reason');
        expect(cardSource).not.toContain("=== 'new_species'");
    });

    it('a narrow card shows the reason in place of the camera', () => {
        expect(cardSource).toMatch(/<span class="hidden sm:inline"[^>]*data-review-queue-camera>/);
    });

    it("the modal offers the model's own species in one step, and blocking only for a new species", () => {
        expect(modalSource).toContain('data-review-suggestion-actions');
        expect(modalSource).toContain('dashboard.review_session.confirm_species');
        expect(modalSource).toContain('dashboard.review_session.block_species');
        expect(modalSource).toContain('{#if isNewSpecies && onblock}');
        // Confirm is the detection's own species through the same identify
        // path, which the backend records as a manual confirmation.
        expect(modalSource).toContain('reviewSuggestion(current, reason)');
        expect(modalSource).toContain('identify(suggestion, ');
    });

    it('blocking saves the decision on the current capture and refreshes the queue', () => {
        // One implementation, shared with the record (#1309).
        expect(dashboardSource).toContain('await blockShownSpecies(detection);');
        expect(speciesBlockSource).toContain('await blockSuggestedSpecies(detection.frigate_event');
        expect(modalSource).toContain('await onblock(current)');
        expect(modalSource).toContain('refreshShown(current.frigate_event, capture);');
        const refreshes = dashboardSource.split('loadReviewQueue();').length - 1;
        expect(refreshes).toBeGreaterThanOrEqual(3);
    });
});
