import { beforeAll, describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import { addMessages, init } from 'svelte-i18n';
import RecordAudioEvidence from './RecordAudioEvidence.svelte';
import modalSource from '../DetectionModal.svelte?raw';
import enAudio from '../../i18n/locales/en/audio.json';
import enDetection from '../../i18n/locales/en/detection.json';
import type { AudioConfidenceFusion } from '../../api';

function makeFusion(overrides: Partial<AudioConfidenceFusion> = {}): AudioConfidenceFusion {
    return {
        event_id: 'evt-1',
        formula_version: 1,
        agreement_state: 'agreement',
        visual_score: 0.72,
        audio_score: 0.9,
        fused_score: 0.8286,
        score_delta: 0.1086,
        manual_tagged: false,
        admission_policy: 'visual_only',
        explanation_code: 'agreement_boosted',
        explanation: 'A matching European Robin call heard 15 s away supports the visual score.',
        selected_call: {
            species: 'European Robin',
            scientific_name: 'Erithacus rubecula',
            species_id: 101,
            confidence: 0.9,
            offset_seconds: 15,
            birdnet_id: 4001,
            sensor_id: 'FeederMic',
            source_name: 'FeederMic'
        },
        factors: {
            visual_score: 0.72,
            visual_gate: 1,
            audio_score: 0.9,
            time_delta_seconds: 15,
            window_seconds: 300,
            temporal_weight: 0.994,
            sensor_link_quality: 'explicit',
            sensor_link_weight: 1,
            correlation_quality: 0.994,
            effective_audio_evidence: 0.894,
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

function renderEvidence(props: Partial<Parameters<typeof render<typeof RecordAudioEvidence>>[1]['props']> = {}): string {
    return render(RecordAudioEvidence, {
        props: {
            confirmed: true,
            nearbySummary: 'European Robin',
            entry: null,
            calls: [],
            loading: false,
            loaded: true,
            error: null,
            suppressed: 0,
            fusion: makeFusion(),
            fusionLoading: false,
            fusionError: null,
            isOwner: true,
            ...props
        }
    }).body;
}

function text(html: string): string {
    let words = '';
    let inTag = false;
    for (const character of html) {
        if (character === '<') inTag = true;
        if (!inTag) words += character;
        else if (character === '>') {
            inTag = false;
            words += ' ';
        }
    }
    return words.split(/\s+/).filter(Boolean).join(' ');
}

beforeAll(() => {
    addMessages('en', { audio: enAudio, detection: enDetection });
    init({ fallbackLocale: 'en', initialLocale: 'en' });
});

describe('explainable audio+visual confidence fusion on a record', () => {
    it('shows the fused score alongside raw visual, raw audio, timing, and correlation factors on agreement', () => {
        const html = renderEvidence();
        const words = text(html);

        expect(html).toContain('data-record-audio-fusion');
        expect(html).toContain('data-fusion-state="agreement"');
        expect(html).toContain('data-status-chip="ok"');
        expect(words).toContain('Supported by audio');
        expect(words).toContain('83%');
        expect(words).toContain('+11%');
        expect(words).toContain('72%');
        expect(words).toContain('90%');
        expect(words).toContain('Linked microphone');
        expect(words).toContain('Naming and admission still use the visual score alone.');
    });

    it('explains the visual-floor cap honestly when audio cannot rescue a weak visual score', () => {
        const fusion = makeFusion({
            visual_score: 0.25,
            fused_score: 0.25,
            score_delta: 0,
            explanation_code: 'agreement_visual_floor',
            factors: {
                ...makeFusion().factors,
                visual_score: 0.25,
                visual_gate: 0,
                boost_cap_reason: 'visual_floor'
            }
        });
        const words = text(renderEvidence({ fusion }));

        expect(words).toContain('25%');
        expect(words).toContain('Unchanged');
        expect(words).toContain('too low for audio to raise it');
    });

    it('renders disagreement with bounded caution without using amber attention or hiding raw visual score', () => {
        const fusion = makeFusion({
            agreement_state: 'disagreement',
            visual_score: 0.58,
            audio_score: 0.92,
            fused_score: 0.506,
            score_delta: -0.074,
            explanation_code: 'disagreement_discounted',
            selected_call: {
                species: 'Blue Tit',
                scientific_name: 'Cyanistes caeruleus',
                species_id: 202,
                confidence: 0.92,
                offset_seconds: -20,
                birdnet_id: 4002,
                sensor_id: 'FeederMic',
                source_name: 'FeederMic'
            },
            factors: {
                ...makeFusion().factors,
                visual_score: 0.58,
                audio_score: 0.92,
                time_delta_seconds: -20,
                match_basis: 'none',
                other_species_heard_count: 1,
                boost_cap_reason: 'disagreement'
            }
        });
        const html = renderEvidence({ confirmed: false, fusion });
        const words = text(html);

        expect(html).toContain('data-fusion-state="disagreement"');
        expect(html).toContain('data-status-chip="info"');
        expect(html).not.toContain('data-status-chip="attention"');
        expect(words).toContain('Other species heard');
        expect(words).toContain('51%');
        expect(words).toContain('-7%');
        expect(words).toContain('58%');
        expect(words).toContain('Blue Tit');
    });

    it('renders silence, unmapped sensors, unknown visual, and owner-confirmed records neutrally', () => {
        const silence = renderEvidence({
            confirmed: false,
            nearbySummary: '',
            fusion: makeFusion({
                agreement_state: 'no_audio',
                audio_score: null,
                fused_score: 0.72,
                score_delta: 0,
                explanation_code: 'no_audio',
                selected_call: null,
                factors: {
                    ...makeFusion().factors,
                    audio_score: null,
                    time_delta_seconds: null,
                    temporal_weight: 0,
                    correlation_quality: 0,
                    effective_audio_evidence: 0,
                    match_basis: 'none',
                    boost_cap_reason: 'no_audio'
                }
            })
        });
        expect(silence).toContain('data-fusion-state="no_audio"');
        expect(text(silence)).toContain('Silence is neutral');

        const ownerConfirmed = renderEvidence({
            fusion: makeFusion({
                agreement_state: 'owner_confirmed',
                manual_tagged: true,
                fused_score: 0.62,
                visual_score: 0.62,
                score_delta: 0,
                explanation_code: 'owner_confirmed_with_match',
                factors: {
                    ...makeFusion().factors,
                    visual_score: 0.62,
                    boost_cap_reason: 'owner_confirmed'
                }
            })
        });
        expect(ownerConfirmed).toContain('data-fusion-state="owner_confirmed"');
        expect(text(ownerConfirmed)).toContain('Owner confirmed');
        expect(text(ownerConfirmed)).toContain('Unchanged');
    });

    it('renders guest view cleanly without leaking redacted sensor identifiers', () => {
        const guestFusion = makeFusion({
            selected_call: {
                species: 'European Robin',
                scientific_name: 'Erithacus rubecula',
                species_id: 101,
                confidence: 0.9,
                offset_seconds: 15,
                birdnet_id: 4001,
                sensor_id: null,
                source_name: null
            }
        });
        const html = renderEvidence({ fusion: guestFusion, isOwner: false });
        const words = text(html);

        expect(words).toContain('83%');
        expect(words).toContain('European Robin');
        expect(html).not.toContain('FeederMic');
    });

    it('shows honest loading and error states without fabricating scores', () => {
        const loadingHtml = renderEvidence({ fusion: null, fusionLoading: true, fusionError: null });
        expect(loadingHtml).toContain('data-record-audio-fusion-loading');
        expect(loadingHtml).not.toContain('data-record-audio-fusion-factors');

        const errorHtml = renderEvidence({ fusion: null, fusionLoading: false, fusionError: 'unavailable' });
        expect(errorHtml).toContain('data-record-audio-fusion-error');
        expect(text(errorHtml)).toContain('Combined score could not be read from YA-WAMF.');
    });

    it('wires fetchEventAudioFusion into DetectionModal while preserving raw visual score display', () => {
        expect(modalSource).toContain('fetchEventAudioFusion');
        expect(modalSource).toContain('fusion={audioFusion}');
        expect(modalSource).toContain('SCORE_FILL[scoreBand(detection.score)]');
    });

    it('never claims no nearby BirdNET species while audio context is loading or failed (P1-2)', () => {
        const loadingHtml = renderEvidence({
            confirmed: false,
            nearbySummary: '',
            loading: true,
            loaded: false,
            error: null,
            fusion: null,
            fusionLoading: true,
            fusionError: null
        });
        expect(text(loadingHtml)).not.toContain('No nearby BirdNET species');
        expect(loadingHtml).toContain('data-record-audio-fusion-loading');

        const errorHtml = renderEvidence({
            confirmed: false,
            nearbySummary: '',
            loading: false,
            loaded: false,
            error: 'Error',
            fusion: null,
            fusionLoading: false,
            fusionError: 'unavailable'
        });
        expect(text(errorHtml)).not.toContain('No nearby BirdNET species');
        expect(errorHtml).toContain('data-record-audio-fusion-error');
    });

    it('explains calls on other microphones honestly for linked cameras in owner and guest views (P1-3)', () => {
        const otherMicsFusion = makeFusion({
            agreement_state: 'no_audio',
            audio_score: null,
            fused_score: 0.72,
            score_delta: 0,
            explanation_code: 'no_audio_other_sensors',
            selected_call: null,
            factors: {
                ...makeFusion().factors,
                audio_score: null,
                time_delta_seconds: null,
                temporal_weight: 0,
                sensor_link_quality: 'explicit',
                correlation_quality: 0,
                effective_audio_evidence: 0,
                match_basis: 'none',
                suppressed_by_mapping: 2,
                boost_cap_reason: 'no_audio'
            }
        });
        const guestHtml = renderEvidence({
            confirmed: false,
            nearbySummary: '',
            calls: [],
            suppressed: 2,
            fusion: otherMicsFusion,
            isOwner: false
        });
        const guestWords = text(guestHtml);
        expect(guestWords).toContain('Linked microphone');
        expect(guestWords).not.toContain('No microphone is linked to this camera');
        expect(guestWords).toContain('other microphones');
        expect(guestWords).not.toContain('No nearby BirdNET species');
    });

    it('uses role="group" on the labelled fusion container and treats negligible deltas as Unchanged (P2-2, P2-5)', () => {
        const html = renderEvidence({
            fusion: makeFusion({
                agreement_state: 'disagreement',
                visual_score: 0.98,
                audio_score: 0.95,
                fused_score: 0.9762,
                score_delta: -0.0038,
                explanation_code: 'disagreement_neutral',
                selected_call: {
                    species: 'Blue Tit',
                    scientific_name: 'Cyanistes caeruleus',
                    species_id: 202,
                    confidence: 0.95,
                    offset_seconds: 0,
                    birdnet_id: 4002,
                    sensor_id: 'FeederMic',
                    source_name: 'FeederMic'
                }
            })
        });
        expect(html).toContain('role="group"');
        const words = text(html);
        expect(words).toContain('Unchanged');
        expect(words).not.toContain('0.0-point');
        expect(words).not.toContain('0-point');
    });

    it('refreshes audio context on identity changes and aligns matched audio with fusion selection (P1-4, P2-6)', () => {
        expect(modalSource).toContain('selectMatchedAudioCall');
        expect(modalSource).toContain('selectDisplayAudioEntry');
        const contextEffectStart = modalSource.indexOf('fetchEventAudioContext(eventId');
        const effectStart = modalSource.lastIndexOf('$effect(() => {', contextEffectStart);
        expect(effectStart).toBeGreaterThan(-1);
        const contextEffectHeader = modalSource.slice(effectStart, contextEffectStart);
        expect(contextEffectHeader).toContain('detection.manual_tagged');
        expect(contextEffectHeader).toContain('detection.display_name');
    });
});
