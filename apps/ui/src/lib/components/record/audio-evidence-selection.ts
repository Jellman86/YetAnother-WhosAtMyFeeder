import type { AudioConfidenceFusion, AudioContextDetection } from '../../api';

type FusionSelectedCall = NonNullable<AudioConfidenceFusion['selected_call']>;

function findMatchingContextCall(
    calls: AudioContextDetection[],
    selected: FusionSelectedCall
): AudioContextDetection | null {
    if (selected.birdnet_id != null) {
        const byId = calls.find((call) => call.birdnet_id === selected.birdnet_id);
        if (byId) return byId;
    }
    const targetSpecies = selected.species.trim().toLowerCase();
    return (
        calls.find(
            (call) =>
                call.offset_seconds === selected.offset_seconds &&
                call.species.trim().toLowerCase() === targetSpecies
        ) ?? null
    );
}

function toContextDetection(selected: FusionSelectedCall, matchesVisual: boolean): AudioContextDetection {
    return {
        timestamp: '',
        species: selected.species,
        scientific_name: selected.scientific_name ?? null,
        confidence: selected.confidence,
        sensor_id: selected.sensor_id ?? null,
        source_name: selected.source_name ?? null,
        birdnet_id: selected.birdnet_id ?? null,
        offset_seconds: selected.offset_seconds,
        matches_visual: matchesVisual
    };
}

/**
 * Pick the matching audio call for a capture's facts row and spectrogram so it stays aligned with
 * the backend's weighted confidence-fusion selection instead of ranking by raw confidence alone.
 */
export function selectMatchedAudioCall(
    calls: AudioContextDetection[],
    fusion: AudioConfidenceFusion | null
): AudioContextDetection | null {
    const selected = fusion?.selected_call ?? null;
    const fusionMatched =
        selected !== null &&
        (fusion?.agreement_state === 'agreement' || fusion?.explanation_code === 'owner_confirmed_with_match');
    if (fusionMatched) {
        const existing = findMatchingContextCall(calls, selected);
        return existing ? { ...existing, matches_visual: true } : toContextDetection(selected, true);
    }
    const matches = calls.filter((audio) => audio.matches_visual);
    if (!matches.length) return null;
    return [...matches].sort(
        (a, b) => b.confidence - a.confidence || Math.abs(a.offset_seconds) - Math.abs(b.offset_seconds)
    )[0];
}

/**
 * Pick the call whose BirdNET-Go spectrogram and clip are shown on the record, keeping it aligned
 * with the fusion card's cited call for both agreement and nearby disagreement context.
 */
export function selectDisplayAudioEntry(
    calls: AudioContextDetection[],
    matchedCall: AudioContextDetection | null,
    effectiveAudioSpecies: string | null | undefined,
    fusion: AudioConfidenceFusion | null
): AudioContextDetection | null {
    if (matchedCall?.birdnet_id != null) return matchedCall;
    const selected = fusion?.selected_call ?? null;
    if (selected?.birdnet_id != null) {
        const existing = findMatchingContextCall(calls, selected);
        if (existing?.birdnet_id != null) return existing;
        const isMatch =
            fusion?.agreement_state === 'agreement' || fusion?.explanation_code === 'owner_confirmed_with_match';
        return toContextDetection(selected, isMatch);
    }
    if (!calls.length) return null;
    const target = (effectiveAudioSpecies || '').trim().toLowerCase();
    if (target) {
        const match = calls.find(
            (call) => (call.species || '').trim().toLowerCase() === target && call.birdnet_id != null
        );
        if (match) return match;
    }
    const withId = calls.filter((call) => call.birdnet_id != null);
    if (!withId.length) return null;
    return [...withId].sort((a, b) => Math.abs(a.offset_seconds) - Math.abs(b.offset_seconds))[0];
}
