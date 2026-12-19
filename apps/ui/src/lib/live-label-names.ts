import { derived, type Readable } from 'svelte/store';
import { locale } from 'svelte-i18n';
import { birdNames, isUnknownBirdLabel, UNKNOWN_BIRD_LABEL } from './naming';

/**
 * The names the live stream carries beside a classifier's raw label (#1321). One message reaches
 * every reader, so the common names come in every language and the page picks the one on screen.
 */
export interface LiveLabelNames {
    /** What stands when there is no name: the raw label, or the placeholder for an unknown bird. */
    label: string;
    scientificName: string | null;
    /** Common names by two-letter language. */
    commonNames: Record<string, string>;
}

/** The names in a stream message, or null when an older server sent none. */
export function parseLiveLabelNames(value: unknown): LiveLabelNames | null {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
    const { label, scientific_name: scientificName, common_names: commonNames } = value as Record<string, unknown>;
    if (typeof label !== 'string' || !label.trim()) return null;
    const trimmedScientific = typeof scientificName === 'string' ? scientificName.trim() : '';
    const parsedCommon = typeof commonNames === 'object' && commonNames !== null && !Array.isArray(commonNames)
        ? Object.fromEntries(
            Object.entries(commonNames)
                .filter((entry): entry is [string, string] => typeof entry[1] === 'string' && entry[1].trim().length > 0)
                .map(([lang, name]) => [lang, name.trim()])
        )
        : {};
    return {
        label,
        scientificName: trimmedScientific || null,
        commonNames: parsedCommon
    };
}

export interface FinalResult {
    label: string;
    score: number | null;
    names: LiveLabelNames | null;
}

/** A finished run's result, or null when it ended without one. The stream's payload is untrusted. */
export function finalResult(results: unknown): FinalResult | null {
    const top: unknown = Array.isArray(results) ? results[0] : null;
    if (typeof top !== 'object' || top === null || Array.isArray(top)) return null;
    const { label, score, label_names: names } = top as Record<string, unknown>;
    if (typeof label !== 'string' || !label.trim()) return null;
    return {
        label,
        score: typeof score === 'number' && Number.isFinite(score) ? score : null,
        names: parseLiveLabelNames(names)
    };
}

type LiveLabelNamer = (
    label: string | null | undefined,
    names: LiveLabelNames | null | undefined,
    showCommon: boolean,
    preferSci: boolean
) => string;

/**
 * How a component names a label from the live stream, through the same `birdNames` every record
 * uses. A store for the same reason: the name changes with the language, even in the middle of a run.
 */
export const liveLabelNames: Readable<LiveLabelNamer> = derived([birdNames, locale], ([$birdNames, $locale]): LiveLabelNamer => {
    const language = ($locale ?? 'en').trim().toLowerCase().split(/[-_]/, 1)[0] || 'en';
    return (label, names, showCommon, preferSci) => {
        const raw = names?.label ?? label ?? '';
        if (!raw.trim()) return '';
        return $birdNames(
            {
                display_name: isUnknownBirdLabel(raw) ? UNKNOWN_BIRD_LABEL : raw,
                common_name: names?.commonNames[language] ?? names?.commonNames.en ?? null,
                scientific_name: names?.scientificName ?? null
            },
            showCommon,
            preferSci
        ).primary;
    };
});
