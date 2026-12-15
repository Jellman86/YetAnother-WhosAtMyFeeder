import { describe, expect, it } from 'vitest';
import type { Detection, UpdateDetectionResult } from '../api';
import { getBirdNames } from '../naming';
import { applyManualTagResult } from './manual-tag';
import { buildReviewQueue } from './review-queue';

const detection = {
    frigate_event: 'event-1',
    display_name: 'Blue Tit',
    category_name: 'Cyanistes caeruleus',
    scientific_name: 'Cyanistes caeruleus',
    common_name: 'Blue Tit',
    taxa_id: 144028,
    manual_tagged: false,
    camera_name: 'front',
    detection_time: '2026-08-12T08:00:00Z',
    score: 0.52,
    ai_analysis: 'The bird stayed briefly at the feeder.',
    ai_analysis_timestamp: '2026-08-12T08:05:00Z'
} as Detection;

describe('applyManualTagResult', () => {
    for (const status of ['unchanged', 'updated'] as const) {
        it(`clears a low-confidence whole-view review after a saved ${status} owner choice without a page refresh`, () => {
            const initial = { source: 'recording_frame', is_cropped: false };
            const wholeView = { ...detection, score: 0.4, classification_input: initial, initial_classification_input: initial };
            const waiting = { entries: [{ detection: wholeView, reason: 'low_score' as const, sightings: null }], total: 1 };
            expect(buildReviewQueue(waiting, { reviewThreshold: 0.6 }).total).toBe(1);
            const updated = applyManualTagResult(wholeView, {
                status, event_id: detection.frigate_event, new_species: detection.display_name,
                manual_tagged: true
            });
            expect(updated.classification_input).toEqual({ source: 'owner_species_choice' });
            expect(updated.initial_classification_input).toEqual(initial);
            expect(buildReviewQueue(waiting, { reviewThreshold: 0.6, knownDetections: [updated] }).total).toBe(0);
        });
    }

    it('keeps model evidence when the response does not record an owner decision', () => {
        const wholeView = { ...detection, classification_input: { source: 'recording_frame', is_cropped: false } };
        const updated = applyManualTagResult(wholeView, {
            status: 'unchanged', event_id: detection.frigate_event, new_species: detection.display_name,
            manual_tagged: false
        });
        expect(updated.classification_input).toEqual(wholeView.classification_input);
    });

    it('removes a same-species confirmation from the local queue without waiting for SSE', () => {
        const result = {
            status: 'unchanged',
            event_id: 'event-1',
            new_species: 'Blue Tit',
            species: 'Blue Tit',
            old_species: 'Blue Tit',
            category_name: 'Cyanistes caeruleus',
            scientific_name: 'Cyanistes caeruleus',
            common_name: 'Blue Tit',
            taxa_id: 144028,
            manual_tagged: true
        } satisfies UpdateDetectionResult;

        expect(applyManualTagResult(detection, result)).toMatchObject({
            display_name: 'Blue Tit',
            category_name: 'Cyanistes caeruleus',
            manual_tagged: true,
            ai_analysis: 'The bird stayed briefly at the feeder.',
            ai_analysis_timestamp: '2026-08-12T08:05:00Z'
        });
    });

    it('applies the canonical names returned by the server after a correction', () => {
        const result = {
            status: 'updated',
            event_id: 'event-1',
            new_species: 'Great Tit',
            old_species: 'Blue Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Great Tit',
            taxa_id: 145252,
            manual_tagged: true
        } satisfies UpdateDetectionResult;

        expect(applyManualTagResult(detection, result)).toMatchObject({
            display_name: 'Great Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Great Tit',
            taxa_id: 145252,
            manual_tagged: true,
            ai_analysis: null,
            ai_analysis_timestamp: null
        });
    });

    it('preserves model provenance on same-species confirmation and clears it when renamed to another species', () => {
        const attributed = {
            ...detection,
            model_id: 'bioclip25_inat9025',
            model_name: 'BioCLIP 2.5 (iNat 9025)',
            model_artifact_id: 4,
            model_output_index: 12
        };

        const confirmed = applyManualTagResult(attributed, {
            status: 'unchanged',
            event_id: 'event-1',
            new_species: 'Blue Tit',
            category_name: 'Cyanistes caeruleus',
            scientific_name: 'Cyanistes caeruleus',
            common_name: 'Blue Tit',
            taxa_id: 144028,
            manual_tagged: true
        });
        expect(confirmed.model_id).toBe('bioclip25_inat9025');
        expect(confirmed.model_name).toBe('BioCLIP 2.5 (iNat 9025)');
        expect(confirmed.model_artifact_id).toBe(4);
        expect(confirmed.model_output_index).toBe(12);

        const renamed = applyManualTagResult(attributed, {
            status: 'updated',
            event_id: 'event-1',
            new_species: 'Great Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Great Tit',
            taxa_id: 145252,
            manual_tagged: true
        });
        expect(renamed.model_id).toBeNull();
        expect(renamed.model_name).toBeNull();
        expect(renamed.model_artifact_id).toBeNull();
        expect(renamed.model_output_index).toBeNull();

        const fromSecondOpinion = applyManualTagResult(attributed, {
            status: 'updated',
            event_id: 'event-1',
            new_species: 'Great Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Great Tit',
            taxa_id: 145252,
            manual_tagged: true,
            model_id: 'focalnet_b_eu',
            model_name: 'FocalNet-B (EU)',
            model_artifact_id: null,
            model_output_index: null
        });
        expect(fromSecondOpinion.model_id).toBe('focalnet_b_eu');
        expect(fromSecondOpinion.model_name).toBe('FocalNet-B (EU)');
        expect(fromSecondOpinion.model_artifact_id).toBeNull();
        expect(fromSecondOpinion.model_output_index).toBeNull();
    });

    it('displays localized common names immediately across naming preferences without reload', () => {
        const result = {
            status: 'updated',
            event_id: 'event-1',
            new_species: 'Great Tit',
            old_species: 'Blue Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Большая синица',
            taxa_id: 145252,
            manual_tagged: true
        } satisfies UpdateDetectionResult;

        const updated = applyManualTagResult(detection, result);

        expect(updated).toMatchObject({
            display_name: 'Great Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Большая синица',
            taxa_id: 145252,
            manual_tagged: true
        });
        expect(getBirdNames(updated, true, false)).toEqual({
            primary: 'Большая синица',
            secondary: 'Parus major'
        });
        expect(getBirdNames(updated, true, true)).toEqual({
            primary: 'Parus major',
            secondary: 'Большая синица'
        });
        expect(getBirdNames(updated, false, false)).toEqual({
            primary: 'Parus major',
            secondary: null
        });
    });

    it('preserves existing localized common name on an unchanged confirmation if omitted, and clears it on update to Unknown Bird', () => {
        const localizedDetection: Detection = {
            ...detection,
            common_name: 'Обыкновенная лазоревка'
        };

        const confirmed = applyManualTagResult(localizedDetection, {
            status: 'unchanged',
            event_id: 'event-1',
            new_species: 'Blue Tit',
            manual_tagged: true
        });
        expect(confirmed.common_name).toBe('Обыкновенная лазоревка');
        expect(confirmed.scientific_name).toBe('Cyanistes caeruleus');
        expect(confirmed.taxa_id).toBe(144028);

        const unknown = applyManualTagResult(localizedDetection, {
            status: 'updated',
            event_id: 'event-1',
            new_species: 'Unknown Bird',
            category_name: 'Unknown Bird',
            scientific_name: null,
            common_name: null,
            taxa_id: null,
            manual_tagged: true
        });
        expect(unknown.display_name).toBe('Unknown Bird');
        expect(unknown.common_name).toBeNull();
        expect(unknown.scientific_name).toBeNull();
        expect(unknown.taxa_id).toBeNull();
    });
});
