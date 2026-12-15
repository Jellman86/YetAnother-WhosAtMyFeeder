import type { Detection } from '../../api';
import type { BirdNamer, BirdNamingInput } from '../../naming';

type ClassificationReading = NonNullable<Detection['snapshot_reading']>;

export interface ReadingDisagreement {
    snapshot: ClassificationReading;
    video: ClassificationReading;
    /**
     * Amber, and the words for it, only until the owner chooses or confirms a species. A model run
     * the owner asked for is not a choice: if it still disagrees, a person is still needed.
     */
    needsPerson: boolean;
}

/**
 * The record's snapshot and video readings when the server found they name different birds
 * (#804). The comparison and the names are the server's, by catalogue species; nothing here
 * compares labels.
 */
export function readingDisagreement(detection: Detection): ReadingDisagreement | null {
    if (detection.reading_agreement !== 'disagree') return null;
    if (detection.video_classification_status !== 'completed') return null;
    const snapshot = detection.snapshot_reading;
    const video = detection.video_reading;
    if (!snapshot || !video) return null;
    return { snapshot, video, needsPerson: detection.classification_input?.source !== 'owner_species_choice' };
}

/** A reading in the shape `birdNames` names a bird from, its stored label the last resort. */
export function readingNamingInput(reading: ClassificationReading): BirdNamingInput {
    return { scientific_name: reading.scientific_name, common_name: reading.common_name, display_name: reading.label };
}

const UNKNOWN_VIDEO_LABELS = new Set(['unknown bird', 'unknown', 'background']);

function normalizeReadingLabel(value: string | null | undefined): string {
    return (value ?? '').trim().toLowerCase();
}

function isUnknownVideoLabel(value: string | null | undefined): boolean {
    return UNKNOWN_VIDEO_LABELS.has(normalizeReadingLabel(value));
}

/**
 * The species name shown in the Video analysis card under the viewer's naming preference (#1302).
 *
 * Uses the server-localized `video_reading` whenever present. Before that detail read lands (or for
 * guest viewers, who do not receive owner reading evidence), falls back to the record's own localized
 * name when the video reading agrees with or matches any identity field on the record, localizes
 * unknown-bird placeholders, and otherwise shows the raw model label.
 */
export function videoReadingDisplayName(
    detection: Detection,
    showCommon: boolean,
    preferSci: boolean,
    nameBird: BirdNamer,
    unknownBirdLabel: string
): string {
    if (detection.video_reading) {
        if (
            !detection.video_reading.scientific_name
            && !detection.video_reading.common_name
            && isUnknownVideoLabel(detection.video_reading.label)
        ) {
            return unknownBirdLabel;
        }
        return nameBird(readingNamingInput(detection.video_reading), showCommon, preferSci).primary;
    }

    const rawLabel = (detection.video_classification_label ?? '').trim();
    if (!rawLabel) return '';
    if (isUnknownVideoLabel(rawLabel)) return unknownBirdLabel;

    const normalizedRaw = rawLabel.toLowerCase();
    const recordLabels = [
        detection.scientific_name,
        detection.common_name,
        detection.category_name,
        detection.display_name
    ]
        .map(normalizeReadingLabel)
        .filter(Boolean);

    if ((!detection.manual_tagged && detection.reading_agreement === 'agree') || recordLabels.includes(normalizedRaw)) {
        return nameBird(detection, showCommon, preferSci).primary;
    }

    return rawLabel;
}
