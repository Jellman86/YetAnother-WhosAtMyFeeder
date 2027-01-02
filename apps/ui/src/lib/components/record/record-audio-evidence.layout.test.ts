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
    return words
        .replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>')
        .replace(/&amp;/g, '&')
        .split(/\s+/)
        .filter(Boolean)
        .join(' ');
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
        // P2-b: status chip must not contradict the "other microphones" headline with "No calls heard".
        expect(guestWords).toContain('Other microphone');
        expect(guestWords).not.toContain('No calls heard');
    });

    it('never renders Unchanged when rounded visual and fused percentages differ (P2-a)', () => {
        const roundingBoundaryHtml = renderEvidence({
            fusion: makeFusion({
                visual_score: 0.9828,
                audio_score: 0.95,
                fused_score: 0.9853,
                score_delta: 0.0025,
                explanation_code: 'agreement_at_ceiling'
            })
        });
        const words = text(roundingBoundaryHtml);
        expect(words).toContain('99%');
        expect(words).toContain('98%');
        expect(words).not.toContain('Unchanged');
        expect(words).toContain('+0.3%');
        expect(words).toContain('near or at the upper cap');

        const tinyBoundaryHtml = renderEvidence({
            fusion: makeFusion({
                visual_score: 0.9849,
                audio_score: 0.95,
                fused_score: 0.9851,
                score_delta: 0.0002,
                explanation_code: 'agreement_at_ceiling'
            })
        });
        const tinyWords = text(tinyBoundaryHtml);
        expect(tinyWords).not.toContain('Unchanged');
        expect(tinyWords).not.toContain('+0.0%');
        expect(tinyWords).toContain('+<0.1%');
    });

    it('uses singular and plural percentage point wording accurately for +1 and Russian counts (P2-g)', async () => {
        const singlePointBoostHtml = renderEvidence({
            fusion: makeFusion({
                visual_score: 0.8,
                audio_score: 0.6,
                fused_score: 0.81,
                score_delta: 0.01,
                explanation_code: 'agreement_boosted'
            })
        });
        const enWords = text(singlePointBoostHtml);
        expect(enWords).toContain('1 percentage point within the cap');
        expect(enWords).not.toContain('1 percentage points');

        const singlePointCautionHtml = renderEvidence({
            fusion: makeFusion({
                agreement_state: 'disagreement',
                visual_score: 0.8,
                audio_score: 0.7,
                fused_score: 0.79,
                score_delta: -0.01,
                explanation_code: 'disagreement_discounted'
            })
        });
        expect(text(singlePointCautionHtml)).toContain('1 point');
        expect(text(singlePointCautionHtml)).not.toContain('1 points');

        const ruAudio = await import('../../i18n/locales/ru/audio.json');
        const { addMessages, locale } = await import('svelte-i18n');
        addMessages('ru', { audio: ruAudio.default });
        await locale.set('ru');
        try {
            const ru1 = text(
                renderEvidence({
                    fusion: makeFusion({
                        visual_score: 0.8,
                        fused_score: 0.81,
                        score_delta: 0.01,
                        explanation_code: 'agreement_boosted'
                    })
                })
            );
            const ru2 = text(
                renderEvidence({
                    fusion: makeFusion({
                        visual_score: 0.8,
                        fused_score: 0.82,
                        score_delta: 0.02,
                        explanation_code: 'agreement_boosted'
                    })
                })
            );
            const ru5 = text(
                renderEvidence({
                    fusion: makeFusion({
                        visual_score: 0.8,
                        fused_score: 0.85,
                        score_delta: 0.05,
                        explanation_code: 'agreement_boosted'
                    })
                })
            );
            expect(ru1).toContain('1 процентный пункт');
            expect(ru2).toContain('2 процентных пункта');
            expect(ru5).toContain('5 процентных пунктов');
        } finally {
            await locale.set('en');
        }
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

    it('refreshes audio context on identity changes and delegates matched audio selection cleanly (P1-4, P2-6, P2-f)', () => {
        expect(modalSource).toContain('selectMatchedAudioCall(audioContext, audioFusion)');
        expect(modalSource).toContain('selectDisplayAudioEntry');
        expect(modalSource).not.toContain('audioContext.filter((audio) => audio.matches_visual)');
        const contextEffectStart = modalSource.indexOf('fetchEventAudioContext(eventId');
        const effectStart = modalSource.lastIndexOf('$effect(() => {', contextEffectStart);
        expect(effectStart).toBeGreaterThan(-1);
        const contextEffectHeader = modalSource.slice(effectStart, contextEffectStart);
        expect(contextEffectHeader).toContain('detection.manual_tagged');
        expect(contextEffectHeader).toContain('detection.display_name');
    });

    it('keeps displayed score change and explanation consistent across rounding boundaries', () => {
        // Agreement crossing 72% -> 73% with +0.3% (both promoted code and defensive edge code).
        for (const explanation_code of ['agreement_boosted', 'agreement_edge_of_window'] as const) {
            const html = renderEvidence({
                fusion: makeFusion({
                    agreement_state: 'agreement',
                    visual_score: 0.723,
                    audio_score: 0.9,
                    fused_score: 0.726,
                    score_delta: 0.003,
                    explanation_code
                })
            });
            const words = text(html);
            expect(words).toContain('73%');
            expect(words).toContain('+0.3%');
            expect(words).toContain('72%');
            expect(words).toContain('0.3%');
            expect(words).not.toContain('too weak to raise');
            expect(words).not.toContain('1 percentage point');
        }

        // Disagreement crossing 98% -> 97% with -0.4% (both discounted code and defensive neutral code).
        for (const explanation_code of ['disagreement_discounted', 'disagreement_neutral'] as const) {
            const html = renderEvidence({
                confirmed: false,
                fusion: makeFusion({
                    agreement_state: 'disagreement',
                    visual_score: 0.976,
                    audio_score: 0.8,
                    fused_score: 0.9722,
                    score_delta: -0.0038,
                    explanation_code,
                    selected_call: {
                        species: 'Blue Tit',
                        scientific_name: 'Cyanistes caeruleus',
                        species_id: 202,
                        confidence: 0.8,
                        offset_seconds: 0,
                        birdnet_id: 4002,
                        sensor_id: 'FeederMic',
                        source_name: 'FeederMic'
                    }
                })
            });
            const words = text(html);
            expect(words).toContain('97%');
            expect(words).toContain('-0.4%');
            expect(words).toContain('98%');
            expect(words).toContain('0.4%');
            expect(words).not.toContain('to change the score');
            expect(words).not.toContain('1 point');
        }

        // Tiny <0.1% boundary crossing.
        const tinyHtml = renderEvidence({
            fusion: makeFusion({
                agreement_state: 'agreement',
                visual_score: 0.7249,
                audio_score: 0.9,
                fused_score: 0.7251,
                score_delta: 0.0002,
                explanation_code: 'agreement_boosted'
            })
        });
        const tinyWords = text(tinyHtml);
        expect(tinyWords).toContain('73%');
        expect(tinyWords).toContain('+<0.1%');
        expect(tinyWords).toContain('<0.1%');
        expect(tinyWords).not.toContain('too weak to raise');
        expect(tinyWords).not.toContain('1 percentage point');
    });
});
