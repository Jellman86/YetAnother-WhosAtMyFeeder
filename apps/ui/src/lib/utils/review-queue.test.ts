import { describe, expect, it } from 'vitest';
import type { Detection } from '../api';
import {
    buildReviewQueue,
    readingFromResponse,
    reviewReasonFor,
    reviewReasonMessage,
    reviewReasonNote,
    reviewSuggestion,
    withoutEvent,
    type QueuedDetection,
    type ReviewQueueReading,
    type ReviewReason
} from './review-queue';

function detection(overrides: Partial<Detection> & { frigate_event: string }): Detection {
    return {
        display_name: 'Eurasian Blackbird',
        score: 0.94,
        detection_time: '2026-08-11T11:34:45Z',
        camera_name: 'birdcam',
        ...overrides
    } as Detection;
}

function entry(item: Detection, reason: ReviewReason = 'low_score', sightings: number | null = null): QueuedDetection {
    return { detection: item, reason, sightings };
}

function reading(entries: QueuedDetection[], total: number = entries.length): ReviewQueueReading {
    return { entries, total };
}

describe('buildReviewQueue', () => {
    it('keeps the server total when it lists fewer than are waiting (#917)', () => {
        const queue = buildReviewQueue(
            reading([entry(detection({ frigate_event: 'a' })), entry(detection({ frigate_event: 'b' }))], 24),
            { reviewThreshold: 0.99 }
        );

        expect(queue.total).toBe(24);
        expect(queue.items).toHaveLength(2);
        expect(queue.remaining).toBe(22);
    });

    it('says why each detection waits, as the server read it', () => {
        const queue = buildReviewQueue(
            reading([
                entry(detection({ frigate_event: 'unnamed', display_name: 'Unknown Bird' }), 'unknown_species'),
                entry(detection({ frigate_event: 'shaky', score: 0.42 }), 'low_score'),
                entry(detection({ frigate_event: 'ibis' }), 'new_species', 2)
            ]),
            { reviewThreshold: 0.6 }
        );

        expect(queue.reasons.get('unnamed')).toBe('unknown_species');
        expect(queue.reasons.get('shaky')).toBe('low_score');
        expect(queue.reasons.get('ibis')).toBe('new_species');
        expect(queue.newSpeciesSightings.get('ibis')).toBe(2);
        expect(queue.newSpeciesSightings.has('shaky')).toBe(false);
    });

    it('keeps the server order, so a capture skipped earlier stays behind newer ones nobody has looked at (#1183)', () => {
        const queue = buildReviewQueue(
            reading([
                entry(detection({ frigate_event: 'unseen', score: 0.1, detection_time: '2026-08-11T17:49:00Z' })),
                entry(detection({ frigate_event: 'skipped', score: 0.1, detection_time: '2026-08-11T05:19:00Z' }))
            ]),
            { reviewThreshold: 0.6 }
        );

        expect(queue.items.map((item) => item.frigate_event)).toEqual(['unseen', 'skipped']);
    });

    it('previews the first few but keeps reporting everything else as remaining', () => {
        const entries = Array.from({ length: 9 }, (_unused, index) =>
            entry(detection({ frigate_event: `unknown-${index}`, display_name: 'Unknown Bird' }), 'unknown_species')
        );
        const queue = buildReviewQueue(reading(entries), { reviewThreshold: 0.6, limit: 4 });

        expect(queue.items).toHaveLength(4);
        expect(queue.total).toBe(9);
        expect(queue.remaining).toBe(5);
    });

    it('reports an empty reading as done rather than as missing data', () => {
        const queue = buildReviewQueue(reading([]), { reviewThreshold: 0.6 });

        expect(queue.total).toBe(0);
        expect(queue.items).toEqual([]);
        expect(queue.remaining).toBe(0);
    });

    it('does not requeue a low score the live record has since named confidently', () => {
        const listed = detection({ frigate_event: 'renamed', score: 0.2 });
        const queue = buildReviewQueue(reading([entry(listed)], 3), {
            reviewThreshold: 0.6,
            knownDetections: [{ ...listed, score: 0.9 }]
        });

        expect(queue.total).toBe(2);
        expect(queue.items).toEqual([]);
    });

    it('keeps a held species waiting whatever it scores, until it is released or decided (#1389)', () => {
        const held = detection({ frigate_event: 'finch', display_name: 'Purple Finch', score: 0.99, held_for_review: true });
        const queueWith = (listed: Detection[]) => buildReviewQueue(reading([entry(held, 'always_review')]), {
            reviewThreshold: 0.6,
            knownDetections: listed
        });

        expect(queueWith([]).reasons.get('finch')).toBe('always_review');
        // The clip check named another species, so the capture is already in the recent history.
        expect(queueWith([{ ...held, held_for_review: false, display_name: 'House Finch' }]).total).toBe(0);
    });

    it('keeps an unknown bird waiting until the next reading says otherwise', () => {
        const listed = detection({ frigate_event: 'raw', display_name: 'Unknown Bird', score: 0.9 });
        const queue = buildReviewQueue(reading([entry(listed, 'unknown_species')]), {
            reviewThreshold: 0.6,
            knownDetections: [{ ...listed, display_name: 'background' }]
        });

        expect(queue.total).toBe(1);
    });

    it('keeps a waiting low score while settings have not said what the threshold is', () => {
        const queue = buildReviewQueue(reading([entry(detection({ frigate_event: 'weak', score: 0.2 }))]), { reviewThreshold: null });

        expect(queue.total).toBe(1);
    });

    it('a new species waits for confirmation even when its score is confident', () => {
        const queue = buildReviewQueue(reading([entry(detection({ frigate_event: 'ibis', score: 0.97 }), 'new_species', 1)]), { reviewThreshold: 0.6 });

        expect(queue.total).toBe(1);
    });
});

describe('newer knowledge settles a queued detection before the next reading', () => {
    it('honors a saved choice after that event leaves the recent history page', () => {
        const old = detection({ frigate_event: 'outside-page', score: 0.2 });
        const localChoices = new Map([['outside-page', { manual_tagged: true, classification_input: { source: 'owner_species_choice' } }]]);
        expect(buildReviewQueue(reading([entry(old, 'new_species', 1)]), { reviewThreshold: 0.6, localChoices }).total).toBe(0);
    });

    it('does not treat an ordinary automatic patch as an owner decision', () => {
        const old = detection({ frigate_event: 'automatic' });
        const localChoices = new Map([['automatic', { score: 0.98, classification_input: { source: 'full_frame', is_cropped: false } }]]);
        expect(buildReviewQueue(reading([entry(old, 'new_species', 1)]), { reviewThreshold: 0.6, localChoices }).total).toBe(1);
    });

    it('allows review after an explicit new generation replaces the local choice', () => {
        const old = detection({ frigate_event: 'reanalysed' });
        const localChoices = new Map([['reanalysed', { manual_tagged: false, classification_input: { source: 'full_frame', is_cropped: false } }]]);
        expect(buildReviewQueue(reading([entry(old, 'new_species', 1)]), { reviewThreshold: 0.6, localChoices }).total).toBe(1);
    });

    it('uses a saved owner decision over a stale reading', () => {
        const old = detection({ frigate_event: 'yesterday', score: 0.2 });
        const reviewed = { ...old, manual_tagged: true, classification_input: { source: 'owner_species_choice' } };
        expect(buildReviewQueue(reading([entry(old, 'new_species', 2)]), { reviewThreshold: 0.6, knownDetections: [reviewed] }).total).toBe(0);
    });

    it('uses a hidden live record over a stale reading', () => {
        const old = detection({ frigate_event: 'hidden-yesterday' });
        expect(buildReviewQueue(reading([entry(old, 'new_species', 2)]), { reviewThreshold: 0.6, knownDetections: [{ ...old, is_hidden: true }] }).total).toBe(0);
    });

    it('takes a hidden or deleted detection out of the reading at once', () => {
        const before = reading([entry(detection({ frigate_event: 'gone' })), entry(detection({ frigate_event: 'kept' }))], 5);
        const after = withoutEvent(before, 'gone');

        expect(after.total).toBe(4);
        expect(after.entries.map((item) => item.detection.frigate_event)).toEqual(['kept']);
        expect(withoutEvent(before, 'not-listed').total).toBe(5);
    });
});

describe('readingFromResponse', () => {
    it('carries each event, its reason and the full total', () => {
        const event = detection({ frigate_event: 'ibis' });
        const result = readingFromResponse({
            items: [{ event, reason: 'new_species', species_sightings: 2 }, { event: { ...event, frigate_event: 'weak' }, reason: 'low_score' }],
            total: 30,
            window_start: '2026-08-10T00:00:00Z',
            window_end: '2026-08-11T00:00:00Z'
        } as never);

        expect(result.total).toBe(30);
        expect(result.entries[0]).toEqual({ detection: event, reason: 'new_species', sightings: 2 });
        expect(result.entries[1].sightings).toBeNull();
    });
});

describe('reviewReasonMessage', () => {
    it('words every reason a detection can wait for', () => {
        expect(reviewReasonMessage('unknown_species', 0)).toEqual({
            key: 'dashboard.review_queue.reason_unknown_species',
            default: 'No species reached the naming threshold'
        });
        expect(reviewReasonMessage('low_score', 0)).toEqual({
            key: 'dashboard.review_queue.reason_low_score',
            default: 'Below the naming threshold'
        });
        expect(reviewReasonMessage('new_species', 3)).toEqual({
            key: 'dashboard.review_queue.new_species_tag',
            default: 'New species · {count, plural, one {seen once} other {seen # times}}',
            values: { count: 3 }
        });
    });
});

describe('reviewSuggestion', () => {
    it("offers the model's own name for a visit below the naming threshold", () => {
        expect(reviewSuggestion(detection({ frigate_event: 'a', display_name: 'Eurasian Bullfinch' }), 'low_score')).toBe('Eurasian Bullfinch');
    });

    it('offers the name of a species seen here for the first time', () => {
        expect(reviewSuggestion(detection({ frigate_event: 'a', display_name: 'Mallard' }), 'new_species')).toBe('Mallard');
    });

    it('offers nothing when the visit has no species to confirm', () => {
        expect(reviewSuggestion(detection({ frigate_event: 'a', display_name: 'Unknown Bird' }), 'unknown_species')).toBeNull();
        expect(reviewSuggestion(detection({ frigate_event: 'a', display_name: 'Unknown Bird' }), 'low_score')).toBeNull();
        expect(reviewSuggestion(detection({ frigate_event: 'a', display_name: '  ' }), 'low_score')).toBeNull();
        expect(reviewSuggestion(detection({ frigate_event: 'a', display_name: 'Not a bird' }), 'new_species')).toBeNull();
    });

    it('offers nothing for an unknown visit even if a label is attached', () => {
        expect(reviewSuggestion(detection({ frigate_event: 'a', display_name: 'Dunnock' }), 'unknown_species')).toBeNull();
    });
});

describe('the reason a queued visit states', () => {
    it('is the queue\'s own reason whenever it gave one', () => {
        const reasons = new Map([['evt-a', 'new_species' as const]]);
        expect(reviewReasonFor(detection({ frigate_event: 'evt-a', display_name: 'Mallard' }), reasons)).toBe('new_species');
    });

    it('never calls a bird with no species "below the naming threshold" when no reason came with it', () => {
        expect(reviewReasonFor(detection({ frigate_event: 'evt-b', display_name: 'Unknown Bird' }), new Map())).toBe('unknown_species');
        expect(reviewReasonFor(detection({ frigate_event: 'evt-c', display_name: 'Dunnock' }), undefined)).toBe('low_score');
    });

    it('gives each reason its own sentence in the review dialog', () => {
        expect(reviewReasonNote('low_score', 'Dunnock').default).toBe('The model scored this below the naming threshold.');
        expect(reviewReasonNote('unknown_species', 'Unknown bird').default).toBe(
            'The model could not name this bird, so there is no species to confirm. Pick one below.'
        );
        expect(reviewReasonNote('new_species', 'Mallard')).toEqual({
            key: 'dashboard.review_session.new_species_note',
            default: 'First {species} recorded here. Confirm it, correct it, or block the species.',
            values: { species: 'Mallard' }
        });
    });
});

describe('a held species in the queue (#1389)', () => {
    it('says the owner asked to check it, and never blames the score', () => {
        expect(reviewReasonMessage('always_review', 0)).toEqual({
            key: 'dashboard.review_queue.reason_always_review',
            default: 'You asked to check this species'
        });
        expect(reviewReasonNote('always_review', 'Purple Finch')).toEqual({
            key: 'dashboard.review_session.always_review_note',
            default: 'You asked to check every {species}. This capture stays out of your history until you confirm it or pick another species.',
            values: { species: 'Purple Finch' }
        });
    });

    it('offers the name the capture has as the one to confirm', () => {
        expect(reviewSuggestion(detection({ frigate_event: 'a', display_name: 'Purple Finch' }), 'always_review')).toBe('Purple Finch');
    });

    it('gives the reason of a waiting capture that arrived without one', () => {
        expect(reviewReasonFor(detection({ frigate_event: 'a', held_for_review: true }), undefined)).toBe('always_review');
    });
});
