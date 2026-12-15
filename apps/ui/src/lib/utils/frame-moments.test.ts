import { describe, expect, it } from 'vitest';
import type { SnapshotCandidate } from '../api';
import {
    AS_RECORDED_KEY,
    currentMoment,
    formatOffset,
    groupCandidatesIntoMoments,
    isProtectedChoice,
    momentCandidateIds,
    momentThumbnailUrl,
    photoChoiceRemovalBlockReason,
    preferredCandidate,
    outlineLabelClass,
    outlineLabelPlace,
    wholeSceneOutline
} from './frame-moments';

function candidate(overrides: Partial<SnapshotCandidate>): SnapshotCandidate {
    return {
        candidate_id: 'c',
        frame_index: 1,
        frame_offset_seconds: 1,
        source_mode: 'full_frame',
        clip_variant: 'event',
        ranking_score: 0.5,
        selected: false,
        thumbnail_url: '/thumb/c.jpg',
        image_url: '/image/c.jpg',
        ...overrides
    } as SnapshotCandidate;
}

describe('groupCandidatesIntoMoments (#256)', () => {
    it('removes dismissed photo choices while preserving the input evidence', () => {
        const all = [candidate({ candidate_id: 'bad', photo_hidden: true }), candidate({ candidate_id: 'good', frame_index: 2 })];
        expect(groupCandidatesIntoMoments(all).map((moment) => preferredCandidate(moment)?.candidate_id)).toEqual(['good']);
        expect(all).toHaveLength(2);
    });

    it('folds the framings of one frame into one moment, closest on the bird shown', () => {
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'whole-3', frame_index: 3, frame_offset_seconds: 4.2, source_mode: 'full_frame' }),
            candidate({ candidate_id: 'hint-3', frame_index: 3, frame_offset_seconds: 4.2, source_mode: 'frigate_hint_crop', ranking_score: 0.7 }),
            candidate({ candidate_id: 'model-3', frame_index: 3, frame_offset_seconds: 4.2, source_mode: 'model_crop', ranking_score: 0.6 })
        ]);

        expect(moments).toHaveLength(1);
        expect(moments[0].crop?.candidate_id).toBe('model-3');
        expect(moments[0].whole?.candidate_id).toBe('whole-3');
        expect(preferredCandidate(moments[0])?.candidate_id).toBe('model-3');
        expect(momentThumbnailUrl(moments[0])).toBe('/thumb/c.jpg');
    });

    it('orders moments by time, not by ranking', () => {
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'late', frame_index: 9, frame_offset_seconds: 9.5, ranking_score: 0.99 }),
            candidate({ candidate_id: 'early', frame_index: 2, frame_offset_seconds: 1.0, ranking_score: 0.1 })
        ]);

        expect(moments.map((moment) => moment.whole?.candidate_id)).toEqual(['early', 'late']);
        expect(moments.map((moment) => moment.position)).toEqual([1, 2]);
    });

    it('keeps every earlier photograph reachable on its own, with no frame number or time', () => {
        const retained = (id: string) => candidate({
            candidate_id: `evt__retained_snapshot__${id}`,
            source_mode: 'retained_photo',
            clip_variant: 'retained_snapshot',
            frame_index: 0,
            frame_offset_seconds: null,
            thumbnail_url: `/thumb/${id}.jpg`,
            image_url: `/image/${id}.jpg`
        });
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'frame-4', frame_index: 4, frame_offset_seconds: 2.5, selected: true }),
            retained('first'),
            retained('second')
        ], { asRecordedAvailable: true });

        expect(moments.map((moment) => moment.choice)).toEqual(['as_recorded', 'previous', 'previous', 'folded']);
        const previous = moments.filter((moment) => moment.choice === 'previous');
        expect(previous.map((moment) => preferredCandidate(moment)?.candidate_id)).toEqual([
            'evt__retained_snapshot__first',
            'evt__retained_snapshot__second'
        ]);
        expect(new Set(previous.map((moment) => moment.key)).size).toBe(2);
        for (const moment of previous) {
            // A kept still is not a known frame of the clip, so it claims neither an index nor a time.
            expect(moment.frameIndex).toBeNull();
            expect(moment.offsetSeconds).toBeNull();
            expect(moment.crop).toBeNull();
            expect(moment.whole).toBeNull();
        }
        expect(momentThumbnailUrl(previous[1])).toBe('/thumb/second.jpg');
        expect(currentMoment(moments, 'evt__retained_snapshot__second', false)?.key).toBe(previous[1].key);
    });

    it('treats the tracked region as a framing of its frame, not as one more bird', () => {
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'whole-6', frame_index: 6, source_mode: 'full_frame' }),
            candidate({ candidate_id: 'region-6', frame_index: 6, source_mode: 'frigate_region_crop', crop_box: [660, 689, 1302, 1331], selected: true }),
            candidate({ candidate_id: 'model-6', frame_index: 6, source_mode: 'model_crop', crop_box: [900, 900, 1100, 1100] })
        ]);

        expect(moments).toHaveLength(1);
        expect(moments[0].choice).toBe('folded');
        expect(preferredCandidate(moments[0])?.candidate_id).toBe('region-6');
    });

    it('keeps the same frame index apart across clip variants', () => {
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'event-1', frame_index: 1, clip_variant: 'event' }),
            candidate({ candidate_id: 'visit-1', frame_index: 1, clip_variant: 'full_visit', frame_offset_seconds: 30 })
        ]);
        expect(moments).toHaveLength(2);
    });

    it('leads with the camera\'s own snapshot when it is still available', () => {
        const moments = groupCandidatesIntoMoments(
            [candidate({ candidate_id: 'a', frame_index: 1 })],
            { asRecordedAvailable: true }
        );
        expect(moments[0].key).toBe(AS_RECORDED_KEY);
        expect(moments[0].asRecorded).toBe(true);
        expect(moments[0].position).toBe(1);
        expect(moments[1].position).toBe(2);
    });

    it('reports the read the model was most sure about for the moment', () => {
        const [moment] = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'w', frame_index: 1, classifier_label: 'Dunnock', classifier_score: 0.41 }),
            candidate({ candidate_id: 'c', frame_index: 1, source_mode: 'model_crop', classifier_label: 'Blue Tit', classifier_score: 0.89 }),
            candidate({ candidate_id: 'h', frame_index: 1, source_mode: 'frigate_hint_crop', classifier_label: null })
        ]);
        expect(moment.read).toEqual({ label: 'Blue Tit', score: 0.89 });
    });

    it('has no read when no candidate carries a label', () => {
        const [moment] = groupCandidatesIntoMoments([candidate({ candidate_id: 'w', classifier_label: null })]);
        expect(moment.read).toBeNull();
    });
});

describe('currentMoment', () => {
    const moments = groupCandidatesIntoMoments(
        [
            candidate({ candidate_id: 'whole-1', frame_index: 1, source_mode: 'full_frame' }),
            candidate({ candidate_id: 'crop-1', frame_index: 1, source_mode: 'model_crop' }),
            candidate({ candidate_id: 'whole-2', frame_index: 2, frame_offset_seconds: 5 })
        ],
        { asRecordedAvailable: true }
    );

    it('finds the moment through either of its framings', () => {
        expect(currentMoment(moments, 'crop-1', false)?.frameIndex).toBe(1);
        expect(currentMoment(moments, 'whole-1', false)?.frameIndex).toBe(1);
    });

    it('marks the camera snapshot only when the server says it is the photograph', () => {
        expect(currentMoment(moments, null, true)?.asRecorded).toBe(true);
        expect(currentMoment(moments, null, false)).toBeNull();
    });

    it('marks the candidate the server names, even when the camera snapshot is also flagged (#1131)', () => {
        const withEarlier = groupCandidatesIntoMoments(
            [
                candidate({
                    candidate_id: 'evt__retained_snapshot__earlier',
                    source_mode: 'retained_photo',
                    clip_variant: 'retained_snapshot',
                    frame_index: 0,
                    snapshot_source: 'frigate_snapshot',
                    selected: true
                }),
                candidate({ candidate_id: 'whole-1', frame_index: 1, source_mode: 'full_frame' })
            ],
            { asRecordedAvailable: true }
        );

        const current = currentMoment(withEarlier, 'evt__retained_snapshot__earlier', false);
        expect(current?.choice).toBe('previous');
        expect(current?.asRecorded).toBe(false);
        expect(currentMoment(withEarlier, null, true)?.asRecorded).toBe(true);
        // A camera-source photo the server cannot place is marked nowhere, however its rows are flagged.
        expect(currentMoment(withEarlier, null, false)).toBeNull();
    });

    it('is null when the photograph is none of the moments', () => {
        expect(currentMoment(moments, 'missing', false)).toBeNull();
        expect(currentMoment(moments, null, false)).toBeNull();
    });
});

describe('isProtectedChoice (#1131)', () => {
    const moments = groupCandidatesIntoMoments(
        [
            candidate({ candidate_id: 'whole-1', frame_index: 1, source_mode: 'full_frame', selected: true }),
            candidate({ candidate_id: 'crop-1', frame_index: 1, source_mode: 'model_crop' }),
            candidate({ candidate_id: 'whole-2', frame_index: 2, frame_offset_seconds: 5 })
        ],
        { asRecordedAvailable: true }
    );
    const [asRecorded, first, second] = moments;

    it('protects a moment when any of its photo choices is protected, whatever the rows are flagged', () => {
        const protectedIds = new Set(['crop-1', AS_RECORDED_KEY]);
        expect(isProtectedChoice(asRecorded, protectedIds)).toBe(true);
        expect(isProtectedChoice(first, protectedIds)).toBe(true);
        expect(isProtectedChoice(second, protectedIds)).toBe(false);
        expect(isProtectedChoice(first, new Set())).toBe(false);
    });
});

describe('formatOffset', () => {
    it('reads as minutes and seconds', () => {
        expect(formatOffset(7.4)).toBe('0:07');
        expect(formatOffset(65)).toBe('1:05');
        expect(formatOffset(0)).toBe('0:00');
    });

    it('is null for an unknown offset', () => {
        expect(formatOffset(null)).toBeNull();
        expect(formatOffset(-1)).toBeNull();
        expect(formatOffset(Number.NaN)).toBeNull();
    });
});

describe('wholeSceneOutline', () => {
    it('lands on the bird, not on the letterbox bars', () => {
        // A 1600x900 frame shown in a 800x600 box draws at 800x450, offset 75px down.
        const outline = wholeSceneOutline([400, 225, 800, 675], { width: 1600, height: 900 }, { width: 800, height: 600 });
        expect(outline).toEqual({ left: 200, top: 75 + 112.5, width: 200, height: 225 });
    });

    it('clamps a box that runs off the frame', () => {
        const outline = wholeSceneOutline([-50, -50, 100, 100], { width: 100, height: 100 }, { width: 100, height: 100 });
        expect(outline).toEqual({ left: 0, top: 0, width: 100, height: 100 });
    });

    it('is null without a usable box or size', () => {
        expect(wholeSceneOutline(null, { width: 10, height: 10 }, { width: 10, height: 10 })).toBeNull();
        expect(wholeSceneOutline([0, 0, 0, 0], { width: 10, height: 10 }, { width: 10, height: 10 })).toBeNull();
        expect(wholeSceneOutline([0, 0, 5, 5], { width: 0, height: 10 }, { width: 10, height: 10 })).toBeNull();
    });
});


describe('species-safe moment previews (#481)', () => {
    it('shows each distinct model bird in a shared frame as its own selectable photograph', () => {
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'whole', source_mode: 'full_frame', classifier_label: 'Cardinal' }),
            candidate({ candidate_id: 'bird-left', source_mode: 'model_crop', crop_box: [10, 10, 170, 170], classifier_label: 'Cardinal', ranking_score: 0.9 }),
            candidate({ candidate_id: 'bird-right', source_mode: 'model_crop', crop_box: [250, 10, 410, 170], classifier_label: 'Chickadee', ranking_score: 0.7, selected: true })
        ]);

        expect(moments.map((moment) => preferredCandidate(moment)?.candidate_id)).toEqual([
            'whole', 'bird-left', 'bird-right'
        ]);
        expect(moments.map((moment) => moment.read?.label)).toEqual(['Cardinal', 'Cardinal', 'Chickadee']);
        expect(currentMoment(moments, 'bird-right', false)?.key).toBe(moments[2].key);
        expect(currentMoment(moments, 'whole', false)?.key).toBe(moments[0].key);
    });

    it('shows a disjoint Frigate crop and detector crop as separate birds', () => {
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'tracked', source_mode: 'frigate_hint_crop', crop_box: [10, 10, 170, 170], classifier_label: 'Finch', selected: true }),
            candidate({ candidate_id: 'other', source_mode: 'model_crop', crop_box: [250, 10, 410, 170], classifier_label: 'Cardinal' })
        ]);

        expect(moments.map((moment) => preferredCandidate(moment)?.candidate_id)).toEqual(['tracked', 'other']);
        expect(currentMoment(moments, 'tracked', false)?.key).toBe(moments[0].key);
    });

    it('keeps a selected whole-scene photo separate from both bird crops', () => {
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'whole', selected: true }),
            candidate({ candidate_id: 'left', source_mode: 'model_crop', crop_box: [0, 0, 160, 160] }),
            candidate({ candidate_id: 'right', source_mode: 'model_crop', crop_box: [200, 0, 360, 160] })
        ]);

        expect(moments.map((moment) => preferredCandidate(moment)?.candidate_id)).toEqual(['whole', 'left', 'right']);
        expect(currentMoment(moments, 'whole', false)?.choice).toBe('whole');
    });

    it('folds overlapping Frigate and detector framings of the same bird', () => {
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'hint', source_mode: 'frigate_hint_crop', crop_box: [0, 0, 200, 200] }),
            candidate({ candidate_id: 'model', source_mode: 'model_crop', crop_box: [20, 20, 180, 180] })
        ]);

        expect(moments).toHaveLength(1);
        expect(preferredCandidate(moments[0])?.candidate_id).toBe('model');
    });

    it('uses the selected crop and its own species read even when another bird scores higher', () => {
        const [moment] = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'finch', source_mode: 'frigate_hint_crop', selected: true, classifier_label: 'House Finch', classifier_score: 0.9 }),
            candidate({ candidate_id: 'cardinal', source_mode: 'model_crop', classifier_label: 'Northern Cardinal', classifier_score: 0.99 })
        ]);
        expect(preferredCandidate(moment)?.candidate_id).toBe('finch');
        expect(moment.read?.label).toBe('House Finch');
    });
    it('keeps a selected full scene instead of substituting an untrusted crop', () => {
        const [moment] = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'whole', selected: true, classifier_label: 'House Finch', classifier_score: 0.8 }),
            candidate({ candidate_id: 'other', source_mode: 'model_crop', classifier_label: 'Northern Cardinal', classifier_score: 0.99 })
        ]);
        expect(preferredCandidate(moment)?.candidate_id).toBe('whole');
        expect(moment.read?.label).toBe('House Finch');
    });
});


it('keeps counted-bird context evidence out of photograph choices', () => {
    const context = candidate({ candidate_id: 'context', source_mode: 'model_observation', classifier_score: .99 });
    const photo = candidate({ candidate_id: 'photo', source_mode: 'model_crop' });
    const moments = groupCandidatesIntoMoments([context, photo]);
    expect(moments).toHaveLength(1);
    expect(preferredCandidate(moments[0])?.candidate_id).toBe('photo');
});

describe('outlineLabelPlace', () => {
    const frame = { width: 560, height: 360 };

    it('hangs the label above the box, clear of the crop it names', () => {
        expect(outlineLabelPlace({ left: 200, top: 180, width: 60, height: 60 }, frame)).toEqual({ block: 'above', inline: 'start' });
    });

    it('moves the label below a box too near the top of the frame to fit one above', () => {
        expect(outlineLabelPlace({ left: 200, top: 6, width: 60, height: 60 }, frame).block).toBe('below');
    });

    it('keeps the label on the picture for a crop the full height of the frame', () => {
        // Neither above nor below is on the picture: it goes inside the box's top corner.
        const place = outlineLabelPlace({ left: 200, top: 0, width: 120, height: 360 }, frame);
        expect(place.block).toBe('inside');
        expect(outlineLabelClass(place)).toBe('top-0 left-0');
    });

    it('does not hang the label under the controls on the picture\'s foot', () => {
        const low = { left: 200, top: 6, width: 60, height: 290 };
        // Room below on a bare picture, none once the controls take the foot.
        expect(outlineLabelPlace(low, frame).block).toBe('below');
        expect(outlineLabelPlace(low, frame, 64).block).toBe('inside');
    });

    it('ends the label at the box\'s right edge when it would run out of the frame', () => {
        expect(outlineLabelPlace({ left: 520, top: 180, width: 30, height: 60 }, frame).inline).toBe('end');
        expect(outlineLabelClass({ block: 'inside', inline: 'end' })).toBe('top-0 right-0');
    });

    it('leaves the label above the box while the frame is unmeasured', () => {
        expect(outlineLabelPlace({ left: 520, top: 2, width: 30, height: 60 }, { width: 0, height: 0 })).toEqual({ block: 'above', inline: 'start' });
    });

    it('places the label outside the box whenever there is room on the picture', () => {
        for (const block of ['above', 'below'] as const) {
            for (const inline of ['start', 'end'] as const) {
                expect(outlineLabelClass({ block, inline })).toMatch(/\b(bottom-full|top-full)\b/);
            }
        }
    });
});

describe('removing a photo choice removes every candidate behind it (#1107)', () => {
    const folded = [
        candidate({ candidate_id: 'model', source_mode: 'model_crop', crop_box: [20, 20, 180, 180], ranking_score: 0.6 }),
        candidate({ candidate_id: 'hint', source_mode: 'frigate_hint_crop', crop_box: [0, 0, 200, 200], ranking_score: 0.7 }),
        candidate({ candidate_id: 'whole', source_mode: 'full_frame' }),
        candidate({ candidate_id: 'other-frame', frame_index: 2, frame_offset_seconds: 2, source_mode: 'model_crop' })
    ];

    it('names every framing of a folded frame, the shown crop first', () => {
        const [moment] = groupCandidatesIntoMoments(folded);
        expect(moment.choice).toBe('folded');
        expect(momentCandidateIds(moment)).toEqual(['model', 'hint', 'whole']);
    });

    it('drops the folded frame from the strip at once, never showing its whole frame in its place', () => {
        const removed = new Set(momentCandidateIds(groupCandidatesIntoMoments(folded)[0]));
        const after = groupCandidatesIntoMoments(
            folded.map((item) => ({ ...item, photo_hidden: removed.has(item.candidate_id) }))
        );
        expect(after.map((moment) => momentCandidateIds(moment))).toEqual([['other-frame']]);
    });

    it('restores the same folded choice when its removal is undone', () => {
        const shape = (moments: ReturnType<typeof groupCandidatesIntoMoments>) =>
            moments.map((moment) => [moment.key, preferredCandidate(moment)?.candidate_id, momentCandidateIds(moment)]);
        const restored = groupCandidatesIntoMoments(folded.map((item) => ({ ...item, photo_hidden: false })));
        expect(shape(restored)).toEqual(shape(groupCandidatesIntoMoments(folded)));
        expect(preferredCandidate(restored[0])?.candidate_id).toBe('model');
    });

    const birds = (selected: string | null, hidden: string[] = []) => groupCandidatesIntoMoments([
        candidate({ candidate_id: 'whole', source_mode: 'full_frame', selected: selected === 'whole' }),
        candidate({ candidate_id: 'bird-1', source_mode: 'model_crop', crop_box: [0, 0, 160, 160], selected: selected === 'bird-1' }),
        candidate({ candidate_id: 'bird-2', source_mode: 'model_crop', crop_box: [200, 0, 360, 160], selected: selected === 'bird-2' })
    ].map((item) => ({ ...item, photo_hidden: hidden.includes(item.candidate_id) && !item.selected })));

    it.each([null, 'whole', 'bird-2'])('keeps a multi-bird frame split when one bird is removed (saved: %s)', (selected) => {
        const after = birds(selected, ['bird-1']);
        expect(after.map((moment) => [moment.choice, momentCandidateIds(moment)])).toEqual([
            ['whole', ['whole']],
            ['crop', ['bird-2']]
        ]);
    });

    it('removes only a split crop, never the whole scene it is previewed on', () => {
        const crop = birds(null).find((moment) => moment.choice === 'crop');
        expect(crop?.whole?.candidate_id).toBe('whole');
        expect(crop && momentCandidateIds(crop)).toEqual(['bird-1']);
    });

    it('removes every whole scene behind a split frame\'s whole slot', () => {
        const moments = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'scene', source_mode: 'full_frame' }),
            candidate({ candidate_id: 'scene-hq', source_mode: 'hq_candidate_full_frame' }),
            candidate({ candidate_id: 'left', source_mode: 'model_crop', crop_box: [0, 0, 160, 160] }),
            candidate({ candidate_id: 'right', source_mode: 'model_crop', crop_box: [200, 0, 360, 160] })
        ]);
        const whole = moments.find((moment) => moment.choice === 'whole');
        expect(whole && momentCandidateIds(whole)).toEqual(['scene', 'scene-hq']);
        expect(moments).toHaveLength(3);
    });

    it('protects a choice whose saved photograph is any of its framings, not only the shown one', () => {
        const [moment] = groupCandidatesIntoMoments(folded.map((item) => ({ ...item, selected: item.candidate_id === 'hint' })));
        expect(preferredCandidate(moment)?.candidate_id).toBe('hint');
        const [byWhole] = groupCandidatesIntoMoments([
            candidate({ candidate_id: 'scene', source_mode: 'full_frame' }),
            candidate({ candidate_id: 'scene-hq', source_mode: 'hq_candidate_full_frame', selected: true }),
            candidate({ candidate_id: 'crop', source_mode: 'model_crop' })
        ]);
        expect(isProtectedChoice(byWhole, new Set(['scene-hq']))).toBe(true);
        expect(currentMoment([byWhole], 'scene-hq', false)?.key).toBe(byWhole.key);
    });

    it('names the camera snapshot and an earlier photograph on their own', () => {
        const moments = groupCandidatesIntoMoments(
            [candidate({ candidate_id: 'earlier', source_mode: 'retained_photo' })],
            { asRecordedAvailable: true }
        );
        expect(moments.map((moment) => momentCandidateIds(moment))).toEqual([[AS_RECORDED_KEY], ['earlier']]);
    });
});

describe('the photograph the server names within a folded moment (#1131)', () => {
    const frame = [
        candidate({ candidate_id: 'scene', source_mode: 'full_frame', selected: true, image_url: '/image/scene.jpg', thumbnail_url: '/thumb/scene.jpg' }),
        candidate({ candidate_id: 'tracked', source_mode: 'frigate_hint_crop', image_url: '/image/tracked.jpg', thumbnail_url: '/thumb/tracked.jpg' }),
        candidate({ candidate_id: 'bird', source_mode: 'model_crop', ranking_score: 0.9, image_url: '/image/bird.jpg', thumbnail_url: '/thumb/bird.jpg' })
    ];

    it('shows the named crop over a whole frame that still carries an old selected flag', () => {
        const [moment] = groupCandidatesIntoMoments(frame, { currentCandidateId: 'tracked' });
        expect(preferredCandidate(moment)?.candidate_id).toBe('tracked');
        expect(momentThumbnailUrl(moment)).toBe('/thumb/tracked.jpg');
        expect(momentCandidateIds(moment)).toEqual(['tracked', 'scene', 'bird']);
        expect(currentMoment([moment], 'tracked', false)?.key).toBe(moment.key);
    });

    it('keeps the flagged framing when the server names another moment', () => {
        const [moment] = groupCandidatesIntoMoments(frame, { currentCandidateId: 'elsewhere' });
        expect(preferredCandidate(moment)?.candidate_id).toBe('scene');
        expect(new Set(momentCandidateIds(moment))).toEqual(new Set(['scene', 'tracked', 'bird']));
    });
});

describe('photoChoiceRemovalBlockReason (#1233)', () => {
    const moments = groupCandidatesIntoMoments(
        [
            candidate({ candidate_id: 'whole-1', frame_index: 1, source_mode: 'full_frame', selected: true }),
            candidate({ candidate_id: 'crop-1', frame_index: 1, source_mode: 'model_crop' }),
            candidate({ candidate_id: 'whole-2', frame_index: 2, frame_offset_seconds: 5 })
        ],
        { asRecordedAvailable: true }
    );
    const [asRecorded, first, second] = moments;

    it('reports current for the active photograph, whether a candidate or as-recorded', () => {
        expect(photoChoiceRemovalBlockReason(first, first, new Set(['whole-1']))).toBe('current');
        expect(photoChoiceRemovalBlockReason(first, first, new Set())).toBe('current');
        expect(photoChoiceRemovalBlockReason(asRecorded, asRecorded, new Set([AS_RECORDED_KEY]))).toBe('current');
    });

    it('distinguishes a protected non-current as-recorded frame from the active photograph', () => {
        const protectedIds = new Set(['whole-1', AS_RECORDED_KEY]);
        expect(photoChoiceRemovalBlockReason(asRecorded, first, protectedIds)).toBe('as_recorded_protected');
        expect(photoChoiceRemovalBlockReason(asRecorded, null, protectedIds)).toBe('as_recorded_protected');
    });

    it('distinguishes a protected non-current candidate from the active photograph', () => {
        const protectedIds = new Set(['crop-1', AS_RECORDED_KEY]);
        expect(photoChoiceRemovalBlockReason(first, asRecorded, protectedIds)).toBe('protected');
        expect(photoChoiceRemovalBlockReason(first, null, protectedIds)).toBe('protected');
    });

    it('allows removing any non-current, non-protected photo choice immediately', () => {
        const protectedIds = new Set(['whole-1', AS_RECORDED_KEY]);
        expect(photoChoiceRemovalBlockReason(second, first, protectedIds)).toBeNull();
        expect(photoChoiceRemovalBlockReason(asRecorded, first, new Set(['whole-1']))).toBeNull();
        expect(photoChoiceRemovalBlockReason(second, asRecorded, new Set([AS_RECORDED_KEY]))).toBeNull();
    });
});
