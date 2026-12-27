import { describe, expect, it } from 'vitest';
import type { Detection } from '../api';
import {
    VISIT_GAP_MS,
    groupDetectionsIntoVisits as groupVisits,
    visitGapMs,
    needsReview,
    ownerConfirmationScope,
    mayHaveLostConfirmation,
    fromServerVisit,
    withinDeskWindow
} from './visit-grouping';

function detection(overrides: Partial<Detection> & { frigate_event: string }): Detection {
    return {
        display_name: 'Eurasian Blackbird',
        score: 0.9,
        detection_time: '2026-08-11T11:34:45Z',
        camera_name: 'birdcam',
        ...overrides
    } as Detection;
}

function groupDetectionsIntoVisits(detections: readonly Detection[], gapMs: number = VISIT_GAP_MS) {
    return groupVisits(detections, { reviewThreshold: 0.6, gapMs });
}

describe('groupDetectionsIntoVisits', () => {
    it('uses the saved classification threshold instead of a hard-coded review floor', () => {
        const named = detection({ frigate_event: 'named', score: 0.52 });

        expect(needsReview(named, 0.3)).toBe(false);
        expect(needsReview(named, 0.6)).toBe(true);
        expect(needsReview(named, null)).toBe(false);
        expect(needsReview(detection({ frigate_event: 'unknown', display_name: 'Unknown Bird' }), null)).toBe(true);
    });

    it('folds repeat frames of one species on one camera into a single visit', () => {
        const visits = groupDetectionsIntoVisits([
            detection({ frigate_event: 'b', detection_time: '2026-08-11T11:34:45Z', score: 0.72 }),
            detection({ frigate_event: 'a', detection_time: '2026-08-11T11:34:16Z', score: 0.94 })
        ]);

        expect(visits).toHaveLength(1);
        expect(visits[0].frames).toHaveLength(2);
        expect(visits[0].lead.frigate_event).toBe('b');
        expect(visits[0].best.frigate_event).toBe('a');
        expect(visits[0].best.score).toBe(0.94);
    });

    it('keeps the same species apart when the gap exceeds the visit window', () => {
        const visits = groupDetectionsIntoVisits([
            detection({ frigate_event: 'late', detection_time: '2026-08-11T07:44:00Z' }),
            detection({ frigate_event: 'early', detection_time: '2026-08-11T06:18:00Z' })
        ]);

        expect(visits).toHaveLength(2);
        expect(visits.map((visit) => visit.lead.frigate_event)).toEqual(['late', 'early']);
    });

    it('never merges across cameras or across species', () => {
        const visits = groupDetectionsIntoVisits([
            detection({ frigate_event: 'a', detection_time: '2026-08-11T11:34:45Z' }),
            detection({
                frigate_event: 'b',
                detection_time: '2026-08-11T11:34:40Z',
                camera_name: 'nestcam'
            }),
            detection({
                frigate_event: 'c',
                detection_time: '2026-08-11T11:34:35Z',
                display_name: 'House Sparrow'
            })
        ]);

        expect(visits).toHaveLength(3);
    });

    it('orders visits newest first even when the input is not sorted', () => {
        const visits = groupDetectionsIntoVisits([
            detection({ frigate_event: 'old', detection_time: '2026-08-11T06:18:00Z' }),
            detection({ frigate_event: 'new', detection_time: '2026-08-11T17:49:00Z' })
        ]);

        expect(visits.map((visit) => visit.lead.frigate_event)).toEqual(['new', 'old']);
    });

    it('measures the gap against the nearest frame, not the first of the visit', () => {
        const withinWindow = groupDetectionsIntoVisits([
            detection({ frigate_event: 'c', detection_time: '2026-08-11T11:01:20Z' }),
            detection({ frigate_event: 'b', detection_time: '2026-08-11T11:00:40Z' }),
            detection({ frigate_event: 'a', detection_time: '2026-08-11T11:00:00Z' })
        ]);

        expect(withinWindow).toHaveLength(1);
        expect(withinWindow[0].frames).toHaveLength(3);
    });

    it('exposes the span of the visit and flags frames needing review', () => {
        const visits = groupDetectionsIntoVisits([
            detection({
                frigate_event: 'b',
                display_name: 'Unknown Bird',
                score: 0.56,
                detection_time: '2026-08-11T11:11:05Z'
            }),
            detection({
                frigate_event: 'a',
                display_name: 'Unknown Bird',
                score: 0.51,
                detection_time: '2026-08-11T11:10:05Z'
            })
        ]);

        expect(visits).toHaveLength(2);
        expect(visits[0].startTime).toBe('2026-08-11T11:11:05Z');
        expect(visits[0].endTime).toBe('2026-08-11T11:11:05Z');
        expect(visits[0].needsReview).toBe(true);
    });

    it('marks a visit as confirmed by a matching call when any of its frames was', () => {
        const visits = groupDetectionsIntoVisits([
            detection({ frigate_event: 'c', detection_time: '2026-08-11T11:12:05Z' }),
            detection({ frigate_event: 'b', detection_time: '2026-08-11T11:11:05Z', audio_confirmed: true }),
            detection({ frigate_event: 'a', detection_time: '2026-08-11T11:10:05Z' })
        ]);

        expect(visits).toHaveLength(1);
        expect(visits[0].audioConfirmed).toBe(true);
    });

    it('does not call a visit audio-confirmed without a heard call, nor a manual observation with one', () => {
        const [silent] = groupDetectionsIntoVisits([detection({ frigate_event: 'a' })]);
        expect(silent.audioConfirmed).toBe(false);

        const [manual] = groupDetectionsIntoVisits([
            detection({ frigate_event: 'm', audio_confirmed: true, observation_source: 'manual_upload' })
        ]);
        expect(manual.audioConfirmed).toBe(false);
    });

    it('treats a named detection above the threshold as resolved', () => {
        const visits = groupDetectionsIntoVisits([detection({ frigate_event: 'a', score: 0.98 })]);

        expect(visits[0].needsReview).toBe(false);
    });

    it('survives detections with unusable timestamps instead of collapsing them', () => {
        const visits = groupDetectionsIntoVisits([
            detection({ frigate_event: 'a', detection_time: 'not-a-date' }),
            detection({ frigate_event: 'b', detection_time: 'also-not-a-date' })
        ]);

        expect(visits).toHaveLength(2);
    });

    it('returns an empty list for no detections', () => {
        expect(groupDetectionsIntoVisits([])).toEqual([]);
    });

    it('accepts a custom gap window', () => {
        const visits = groupDetectionsIntoVisits(
            [
                detection({ frigate_event: 'b', detection_time: '2026-08-11T11:20:00Z' }),
                detection({ frigate_event: 'a', detection_time: '2026-08-11T11:00:00Z' })
            ],
            30 * 60 * 1000
        );

        expect(visits).toHaveLength(1);
        expect(VISIT_GAP_MS).toBe(60 * 1000);
    });

    it("splits a busy feeder's quick returns into more visits when the owner shortens the gap (#1044)", () => {
        const returns = [
            detection({ frigate_event: 'c', detection_time: '2026-08-11T11:00:41Z' }),
            detection({ frigate_event: 'b', detection_time: '2026-08-11T11:00:08Z' }),
            detection({ frigate_event: 'a', detection_time: '2026-08-11T11:00:00Z' })
        ];

        expect(groupDetectionsIntoVisits(returns).map((visit) => visit.frames.length)).toEqual([3]);
        expect(groupDetectionsIntoVisits(returns, visitGapMs(10)).map((visit) => visit.frames.length)).toEqual([1, 2]);
    });

    it("reads the owner's gap in seconds and keeps the default for a gap it cannot use", () => {
        expect(visitGapMs(15)).toBe(15_000);
        expect(visitGapMs(300)).toBe(300_000);
        for (const unusable of [null, undefined, 0, 4, 301, Number.NaN, 12.5]) {
            expect(visitGapMs(unusable)).toBe(VISIT_GAP_MS);
        }
    });

    it('keeps the desk on one window so its numbers cannot contradict each other', () => {
        const now = Date.parse('2026-08-11T18:00:00Z');
        const kept = withinDeskWindow(
            [
                detection({ frigate_event: 'today', detection_time: '2026-08-11T09:00:00Z' }),
                detection({ frigate_event: 'yesterday', detection_time: '2026-08-10T09:00:00Z' }),
                detection({ frigate_event: 'undated', detection_time: 'not-a-date' })
            ],
            now
        );

        // The undated one is kept: dropping a real detection is worse than an odd sort.
        expect(kept.map((item) => item.frigate_event)).toEqual(['today', 'undated']);
    });

    it('keeps Today\'s live captures from its local midnight, never yesterday evening\'s', () => {
        const now = new Date(2026, 7, 11, 0, 20).getTime();
        const midnight = new Date(2026, 7, 11).getTime();
        const kept = withinDeskWindow(
            [
                detection({ frigate_event: 'just-after-midnight', detection_time: new Date(2026, 7, 11, 0, 5).toISOString() }),
                detection({ frigate_event: 'late-yesterday', detection_time: new Date(2026, 7, 10, 23, 55).toISOString() })
            ],
            now,
            midnight
        );
        expect(kept.map((item) => item.frigate_event)).toEqual(['just-after-midnight']);
    });

    it('does not mutate the array it is given', () => {
        const input = [
            detection({ frigate_event: 'old', detection_time: '2026-08-11T06:18:00Z' }),
            detection({ frigate_event: 'new', detection_time: '2026-08-11T17:49:00Z' })
        ];
        const snapshot = input.map((item) => item.frigate_event);

        groupDetectionsIntoVisits(input);

        expect(input.map((item) => item.frigate_event)).toEqual(snapshot);
    });
});


it.each([
    { score: 0.8688878715, threshold: 0.6, manual: false, expected: false },
    { score: 0.6, threshold: 0.6, manual: false, expected: false },
    { score: 0.59, threshold: 0.6, manual: false, expected: true },
    { score: 0.2, threshold: 0.6, manual: true, expected: false },
    { score: 0.9, threshold: null, manual: false, expected: false }
])('reviews a whole-view identification by confidence and owner decision: $score/$threshold', ({ score, threshold, manual, expected }) => {
    const frame = detection({ frigate_event: 'whole-view', score, manual_tagged: manual,
        classification_input: { source: 'full_frame', is_cropped: false } });
    expect(needsReview(frame, threshold)).toBe(expected);
    expect(groupVisits([frame], { reviewThreshold: threshold })[0].needsReview).toBe(expected);
});


describe('owner confirmation on a visit', () => {
    it('carries explicit confirmation from any same-species capture, independently of score or audio', () => {
        const frames = [
            detection({ frigate_event: 'latest', score: 1, audio_confirmed: true }),
            detection({ frigate_event: 'older', detection_time: '2026-08-11T11:34:30Z', manual_tagged: true })
        ];
        expect(groupDetectionsIntoVisits(frames)[0].ownerConfirmed).toBe(true);
        expect(groupDetectionsIntoVisits([frames[0]])[0].ownerConfirmed).toBe(false);
        expect(groupDetectionsIntoVisits([detection({ frigate_event: 'unknown', display_name: 'Unknown Bird', manual_tagged: true })])[0].ownerConfirmed).toBe(false);
    });

    it('uses the server aggregate even when the shown captures were not owner confirmed', () => {
        const representative = detection({ frigate_event: 'favorite', score: 1 });
        const summary = { visit_id: 'visit', start_time: representative.detection_time,
            end_time: representative.detection_time, capture_count: 20, best_score: 1,
            needs_review: false, audio_confirmed: false, owner_confirmed: true,
            representative, latest: representative, peak_capture: null };
        expect(fromServerVisit(summary).ownerConfirmed).toBe(true);
        expect(fromServerVisit({ ...summary, owner_confirmed: false }).ownerConfirmed).toBe(false);
    });
});

describe('ownerConfirmationScope (#918)', () => {
    const named = { display_name: 'Dunnock', manual_tagged: false } as Detection;
    const tagged = { display_name: 'Dunnock', manual_tagged: true } as Detection;
    const taggedUnknown = { display_name: 'Unknown Bird', manual_tagged: true } as Detection;

    it('a grouped visit is confirmed when any capture was, even if another one wears its card', () => {
        expect(ownerConfirmationScope(named, { owner_confirmed: true })).toBe('visit');
    });

    it('a grouped card counts a fresh choice before the visit has been read again', () => {
        expect(ownerConfirmationScope(tagged, { owner_confirmed: false })).toBe('visit');
    });

    it('an unconfirmed visit claims nothing', () => {
        expect(ownerConfirmationScope(named, { owner_confirmed: false })).toBeNull();
    });

    it('a single capture speaks only for itself', () => {
        expect(ownerConfirmationScope(tagged, undefined)).toBe('capture');
        expect(ownerConfirmationScope(named, undefined)).toBeNull();
    });

    it.each([false, true])('a loaded visit confirmed in another capture says so even when its photo shows Unknown Bird (manual_tagged %s)', (manualTagged) => {
        // The favourite leads the visit; its raw label is one shown as Unknown Bird ('life').
        const unnamedFavourite = { display_name: 'Unknown Bird', manual_tagged: manualTagged, is_favorite: true } as Detection;
        expect(ownerConfirmationScope(unnamedFavourite, { owner_confirmed: true })).toBe('visit');
    });

    it('a card this page saw lose its species claims nothing until the visit is read again', () => {
        expect(ownerConfirmationScope(taggedUnknown, { owner_confirmed: true }, true)).toBeNull();
        expect(ownerConfirmationScope(named, { owner_confirmed: true }, true)).toBeNull();
    });

    it('notices the model naming another bird over a confirmed one', () => {
        const scoredAgain = { display_name: 'House Sparrow', manual_tagged: false } as Detection;
        expect(mayHaveLostConfirmation(tagged, scoredAgain)).toBe(true);
        expect(mayHaveLostConfirmation(named, scoredAgain)).toBe(false);
    });

    it('notices only a change that takes a species or a confirmation away', () => {
        expect(mayHaveLostConfirmation(tagged, taggedUnknown)).toBe(true);
        expect(mayHaveLostConfirmation(taggedUnknown, tagged)).toBe(false);
        expect(mayHaveLostConfirmation(named, tagged)).toBe(false);
        expect(mayHaveLostConfirmation(taggedUnknown, taggedUnknown)).toBe(false);
    });

    it('tagging a record as unknown confirms no species', () => {
        expect(ownerConfirmationScope(taggedUnknown, undefined)).toBeNull();
        expect(ownerConfirmationScope(taggedUnknown, { owner_confirmed: false })).toBeNull();
    });
});

