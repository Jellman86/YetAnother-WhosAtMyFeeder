import type { CustomDateRange } from '../utils/custom-date-range';
import { createPeriodPreference } from '../utils/period-preference';
import { DEFAULT_AUDIO_HISTORY_FILTERS } from './audio-history-filters';
import { AUDIO_HISTORY_WINDOWS, parseAudioHistoryLink, type AudioHistoryWindow } from './audio-history-window';

const preference = createPeriodPreference<AudioHistoryWindow>({
    periodKey: 'yawamf.audio_history.window',
    customRangeKey: 'yawamf.audio_history.custom_range',
    periods: AUDIO_HISTORY_WINDOWS,
    fallback: DEFAULT_AUDIO_HISTORY_FILTERS.window
});

export interface OpeningAudioWindow {
    window: AudioHistoryWindow;
    customRange: CustomDateRange | null;
    /** The page opens on custom days this browser kept, which a guest may no longer be shown. */
    customDatesRemembered: boolean;
}

/**
 * The window the page opens with: the link's own when the address carries anything, and otherwise
 * the last one chosen in this browser. The two are never mixed.
 */
export function openingAudioWindow(search: string): OpeningAudioWindow {
    if (search) {
        const link = parseAudioHistoryLink(search);
        return {
            window: link?.window ?? DEFAULT_AUDIO_HISTORY_FILTERS.window,
            customRange: link?.customRange ?? null,
            customDatesRemembered: false
        };
    }
    const { period, customRange } = preference.read();
    return { window: period, customRange, customDatesRemembered: period === 'custom' };
}

export function saveAudioWindow(window: 'custom', customRange: CustomDateRange): void;
export function saveAudioWindow(window: Exclude<AudioHistoryWindow, 'custom'>): void;
export function saveAudioWindow(window: AudioHistoryWindow, customRange?: CustomDateRange): void {
    if (customRange) preference.saveCustomRange(customRange);
    preference.savePeriod(window);
}
