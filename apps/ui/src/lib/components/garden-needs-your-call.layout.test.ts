import { describe, expect, it } from 'vitest';
import dashboardSource from '../pages/Dashboard.svelte?raw';
import cardSource from './ReviewQueueCard.svelte?raw';

describe('Garden captures waiting on the owner appear in Needs your call and Unresolved', () => {
    it('Dashboard fetches waiting Garden visits over the same desk window and folds them into Unresolved and Needs your call', () => {
        expect(dashboardSource).toContain("status: 'needs_review'");
        expect(dashboardSource).toContain('let gardenUnresolvedCount = $derived(gardenOwner ? gardenReviewTotal : 0);');
        expect(dashboardSource).toContain('birdUnresolvedCount === null ? null : birdUnresolvedCount + gardenUnresolvedCount');
        expect(dashboardSource).toContain("gardenStatus: gardenOwner ? gardenReviewStatus : 'off'");
        expect(dashboardSource).toContain('gardenTotal: gardenOwner ? gardenReviewTotal : 0');
        expect(dashboardSource).toContain('gardenVisits={gardenOwner ? gardenReviewVisits : []}');
        expect(dashboardSource).toContain('ongardenreview={(visit) => gardenViewer.open(');
    });

    it('ReviewQueueCard renders Garden rows with compact marker, attention reason, walkthrough button, and avoids claiming every visit has a species while Garden waits', () => {
        expect(cardSource).toContain('const showGardenSection = $derived(!call.nothingWaiting && call.garden !== \'clear\' && call.garden !== \'off\');');
        expect(cardSource).toContain('const showBirdVisitsClear = $derived(call.visits === \'clear\' && !showGardenSection);');
        expect(cardSource).toContain('data-review-queue-garden={call.garden}');
        expect(cardSource).toContain('data-review-queue-garden-list');
        expect(cardSource).toContain('data-review-queue-garden-reason');
        expect(cardSource).toContain('data-review-queue-garden-work-through');
        expect(cardSource).toContain('<GardenExplorerMarker compact />');
        expect(dashboardSource).toContain('loadGardenReviewQueueModal');
    });
});
