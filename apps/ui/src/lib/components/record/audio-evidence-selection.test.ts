import { describe, expect, it } from 'vitest';
import type { AudioConfidenceFusion, AudioContextDetection } from '../../api';
import { selectDisplayAudioEntry, selectMatchedAudioCall } from './audio-evidence-selection';

function call(overrides: Partial<AudioContextDetection> = {}): AudioContextDetection {
    return {
        timestamp: '2026-12-30T12:00:00+00:00',
        species: 'House Sparrow',
        scientific_name: 'Passer domesticus',
        confidence: 0.9,
        sensor_id: 'FeederMic',
        source_name: 'FeederMic',
        birdnet_id: 100,
        offset_seconds: 5,
        matches_visual: false,
        ...overrides
    };
}

function fusion(overrides: Partial<AudioConfidenceFusion> = {}): AudioConfidenceFusion {
    return {
        event_id: 'evt-1',
        formula_version: 1,
        agreement_state: 'agreement',
        visual_score: 0.74,
        audio_score: 0.88,
        fused_score: 0.84,
        score_delta: 0.1,
        manual_tagged: false,
        admission_policy: 'visual_only',
        explanation_code: 'agreement_boosted',
        explanation: 'A matching European Robin call supports the visual score.',
        selected_call: {
            species: 'European Robin',
            scientific_name: 'Erithacus rubecula',
            species_id: 101,
            confidence: 0.88,
            offset_seconds: 5,
            birdnet_id: 5500,
            sensor_id: 'FeederMic',
            source_name: 'FeederMic'
        },
        factors: {
            visual_score: 0.74,
            visual_gate: 1,
            audio_score: 0.88,
            time_delta_seconds: 5,
            window_seconds: 300,
            temporal_weight: 0.999,
            sensor_link_quality: 'explicit',
            sensor_link_weight: 1,
            correlation_quality: 0.999,
            effective_audio_evidence: 0.879,
            match_basis: 'species_id',
            other_species_heard_count: 0,
            suppressed_by_mapping: 0,
            max_boost: 0.15,
            max_penalty: 0.08,
            boost_cap_reason: 'headroom_cap'
        },
        ...overrides
    };
}

describe('audio evidence selection stays aligned with confidence fusion (P1-4)', () => {
    it('picks the fusion-selected matching call over a higher-raw-confidence distant call', () => {
        const distantHighRaw = call({
            species: 'European Robin',
            scientific_name: 'Erithacus rubecula',
            confidence: 0.95,
            offset_seconds: 240,
            birdnet_id: 5400,
            matches_visual: true
        });
        const closeWeightedBest = call({
            species: 'European Robin',
            scientific_name: 'Erithacus rubecula',
            confidence: 0.88,
            offset_seconds: 5,
            birdnet_id: 5500,
            matches_visual: true
        });
        const matched = selectMatchedAudioCall([distantHighRaw, closeWeightedBest], fusion());
        expect(matched?.birdnet_id).toBe(5500);
        expect(matched?.confidence).toBe(0.88);
    });

    it('synthesizes the fusion-selected matching call even when absent from truncated context', () => {
        const sparrows = Array.from({ length: 8 }, (_, idx) =>
            call({ birdnet_id: 5401 + idx, offset_seconds: idx + 1, matches_visual: false })
        );
        const robinFusion = fusion({
            selected_call: {
                species: 'European Robin',
                scientific_name: 'Erithacus rubecula',
                species_id: 101,
                confidence: 0.89,
                offset_seconds: 40,
                birdnet_id: 5500,
                sensor_id: 'FeederMic',
                source_name: 'FeederMic'
            }
        });
        const matched = selectMatchedAudioCall(sparrows, robinFusion);
        expect(matched?.birdnet_id).toBe(5500);
        expect(matched?.species).toBe('European Robin');
        expect(matched?.matches_visual).toBe(true);

        const displayEntry = selectDisplayAudioEntry(sparrows, matched, 'European Robin', robinFusion);
        expect(displayEntry?.birdnet_id).toBe(5500);
    });

    it('aligns the non-matching spectrogram with the fusion-selected call on disagreement', () => {
        const closerWeaker = call({
            species: 'House Sparrow',
            confidence: 0.52,
            offset_seconds: 4,
            birdnet_id: 6001,
            matches_visual: false
        });
        const slightlyFurtherStronger = call({
            species: 'Blue Tit',
            scientific_name: 'Cyanistes caeruleus',
            confidence: 0.94,
            offset_seconds: 12,
            birdnet_id: 6002,
            matches_visual: false
        });
        const disagreeFusion = fusion({
            agreement_state: 'disagreement',
            explanation_code: 'disagreement_discounted',
            selected_call: {
                species: 'Blue Tit',
                scientific_name: 'Cyanistes caeruleus',
                species_id: 202,
                confidence: 0.94,
                offset_seconds: 12,
                birdnet_id: 6002,
                sensor_id: 'FeederMic',
                source_name: 'FeederMic'
            }
        });

        expect(selectMatchedAudioCall([closerWeaker, slightlyFurtherStronger], disagreeFusion)).toBeNull();
        const displayEntry = selectDisplayAudioEntry(
            [closerWeaker, slightlyFurtherStronger],
            null,
            'House Sparrow',
            disagreeFusion
        );
        expect(displayEntry?.birdnet_id).toBe(6002);
        expect(displayEntry?.species).toBe('Blue Tit');
    });

    it('does not confuse calls from different BirdNET-Go instances that share a birdnet_id (P2-e)', () => {
        const otherInstanceSparrow = call({
            species: 'House Sparrow',
            scientific_name: 'Passer domesticus',
            confidence: 0.91,
            offset_seconds: -5,
            birdnet_id: 42,
            sensor_id: 'NorthMic',
            source_name: 'NorthMic',
            matches_visual: false
        });
        const matchedRobin = call({
            species: 'European Robin',
            scientific_name: 'Erithacus rubecula',
            confidence: 0.88,
            offset_seconds: 12,
            birdnet_id: 42,
            sensor_id: 'SouthMic',
            source_name: 'SouthMic',
            matches_visual: true
        });
        const robinFusion = fusion({
            selected_call: {
                species: 'European Robin',
                scientific_name: 'Erithacus rubecula',
                species_id: 101,
                confidence: 0.88,
                offset_seconds: 12,
                birdnet_id: 42,
                sensor_id: 'SouthMic',
                source_name: 'SouthMic'
            }
        });

        const matched = selectMatchedAudioCall([otherInstanceSparrow, matchedRobin], robinFusion);
        expect(matched?.species).toBe('European Robin');
        expect(matched?.sensor_id).toBe('SouthMic');
        expect(matched?.offset_seconds).toBe(12);

        // Even if matchedRobin were absent, never mis-select the colliding House Sparrow row.
        const fallbackMatched = selectMatchedAudioCall([otherInstanceSparrow], robinFusion);
        expect(fallbackMatched?.species).toBe('European Robin');
        expect(fallbackMatched?.offset_seconds).toBe(12);
    });
});
