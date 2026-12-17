import type { AudioHistoryWindow } from './audio-history-window';

/** The audio history filter form. The list shows the last applied copy, not the form as typed. */
export interface AudioHistoryFilters {
    window: AudioHistoryWindow;
    customStartDate: string;
    customEndDate: string;
    species: string;
    source: string;
    minConfidence: number;
}

export const DEFAULT_AUDIO_HISTORY_FILTERS: Readonly<AudioHistoryFilters> = Object.freeze({
    window: '30d',
    customStartDate: '',
    customEndDate: '',
    species: '',
    source: '',
    minConfidence: 0
});

/** The filters as the request sends them: trimmed text and a numeric confidence. */
export function settledAudioHistoryFilters(filters: AudioHistoryFilters): AudioHistoryFilters {
    return {
        window: filters.window,
        customStartDate: filters.customStartDate.trim(),
        customEndDate: filters.customEndDate.trim(),
        species: filters.species.trim(),
        source: filters.source.trim(),
        minConfidence: Number(filters.minConfidence)
    };
}

/** Whether applying the form would change the list. Whitespace alone changes nothing. */
export function audioHistoryFiltersDiffer(form: AudioHistoryFilters, applied: AudioHistoryFilters): boolean {
    const next = settledAudioHistoryFilters(form);
    const current = settledAudioHistoryFilters(applied);
    return (
        next.window !== current.window
        || next.customStartDate !== current.customStartDate
        || next.customEndDate !== current.customEndDate
        || next.species !== current.species
        || next.source !== current.source
        || next.minConfidence !== current.minConfidence
    );
}
