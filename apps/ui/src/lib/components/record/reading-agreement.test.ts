import { describe, expect, it } from 'vitest';
import type { Detection } from '../../api';
import { getBirdNames } from '../../naming';
import { readingDisagreement, readingNamingInput, videoReadingDisplayName } from './reading-agreement';

const snapshot = { label: 'Columba palumbus', scientific_name: 'Columba palumbus', common_name: 'Common Wood-Pigeon', score: 0.99 };
const video = { label: 'Pica pica', scientific_name: 'Pica pica', common_name: 'Eurasian Magpie', score: 0.67 };
const disagreeing = {
    frigate_event: 'pigeon-magpie',
    display_name: 'Common Wood-Pigeon',
    category_name: 'Columba palumbus',
    score: 0.99,
    manual_tagged: false,
    video_classification_status: 'completed',
    video_classification_label: 'Pica pica',
    video_classification_score: 0.67,
    reading_agreement: 'disagree',
    snapshot_reading: snapshot,
    video_reading: video
} as Detection;

describe('readingDisagreement', () => {
    it('gives both named readings and asks for a person when the readings disagree', () => {
        expect(readingDisagreement(disagreeing)).toEqual({ snapshot, video, needsPerson: true });
    });

    it('keeps both readings but asks nobody once the owner has chosen or confirmed the species', () => {
        const chosen = { ...disagreeing, manual_tagged: true, classification_input: { source: 'owner_species_choice' } } as Detection;
        expect(readingDisagreement(chosen)?.needsPerson).toBe(false);
        // A third species the owner picked is a choice too.
        expect(readingDisagreement({ ...chosen, display_name: 'Eurasian Jay', category_name: 'Garrulus glandarius' })?.needsPerson).toBe(false);
    });

    it('still asks for a look after an owner-requested model run that disagrees again', () => {
        const rerun = { ...disagreeing, manual_tagged: true, classification_input: { source: 'model_crop', is_cropped: true } } as Detection;
        expect(readingDisagreement(rerun)?.needsPerson).toBe(true);
        expect(readingDisagreement({ ...disagreeing, manual_tagged: true, classification_input: null })?.needsPerson).toBe(true);
    });

    it('says nothing when the readings agree, could not be compared or were never compared', () => {
        expect(readingDisagreement({ ...disagreeing, reading_agreement: 'agree' })).toBeNull();
        expect(readingDisagreement({ ...disagreeing, reading_agreement: 'cannot_compare' })).toBeNull();
        expect(readingDisagreement({ ...disagreeing, reading_agreement: null })).toBeNull();
        expect(readingDisagreement({ ...disagreeing, reading_agreement: undefined })).toBeNull();
    });

    it('says nothing while a new video reading is under way or without both readings', () => {
        expect(readingDisagreement({ ...disagreeing, video_classification_status: 'processing' })).toBeNull();
        expect(readingDisagreement({ ...disagreeing, snapshot_reading: null })).toBeNull();
        expect(readingDisagreement({ ...disagreeing, video_reading: null })).toBeNull();
    });
});

describe('readingNamingInput', () => {
    it('names both readings the same way, by the reader’s common name', () => {
        expect(getBirdNames(readingNamingInput(snapshot), true, false).primary).toBe('Common Wood-Pigeon');
        expect(getBirdNames(readingNamingInput(video), true, false).primary).toBe('Eurasian Magpie');
    });

    it('follows the scientific-name preference for both', () => {
        expect(getBirdNames(readingNamingInput(video), true, true).primary).toBe('Pica pica');
        expect(getBirdNames(readingNamingInput(snapshot), false, false).primary).toBe('Columba palumbus');
    });

    it('falls back to the stored label when the catalogue could not name the reading', () => {
        const unnamed = { label: 'Garden blackbird', scientific_name: null, common_name: null, score: 0.5 };
        expect(getBirdNames(readingNamingInput(unnamed), true, false).primary).toBe('Garden blackbird');
    });
});

describe('videoReadingDisplayName', () => {
    const ruNamer = (item: Parameters<typeof getBirdNames>[0], showCommon: boolean, preferSci: boolean) =>
        getBirdNames(item, showCommon, preferSci, 'Неизвестная птица');

    const bullfinch = {
        frigate_event: 'bullfinch-1',
        display_name: 'Eurasian bullfinch',
        category_name: 'Eurasian bullfinch',
        scientific_name: 'Pyrrhula pyrrhula',
        common_name: 'Снегирь',
        score: 0.96,
        video_classification_status: 'completed',
        video_classification_label: 'Eurasian bullfinch',
        video_classification_score: 0.93,
        reading_agreement: 'agree'
    } as Detection;

    it('uses the server-localized video_reading under each naming preference', () => {
        const withVideoReading = {
            ...bullfinch,
            reading_agreement: 'cannot_compare',
            video_reading: {
                label: 'Eurasian bullfinch',
                scientific_name: 'Pyrrhula pyrrhula',
                common_name: 'Снегирь',
                score: 0.93
            }
        } as Detection;

        expect(videoReadingDisplayName(withVideoReading, true, false, ruNamer, 'Неизвестная птица')).toBe('Снегирь');
        expect(videoReadingDisplayName(withVideoReading, true, true, ruNamer, 'Неизвестная птица')).toBe('Pyrrhula pyrrhula');
        expect(videoReadingDisplayName(withVideoReading, false, false, ruNamer, 'Неизвестная птица')).toBe('Pyrrhula pyrrhula');
    });

    it('localizes unknown-bird labels in both video_reading and fallback paths', () => {
        const unknownReading = {
            ...bullfinch,
            video_classification_label: 'background',
            video_reading: { label: 'Unknown Bird', scientific_name: null, common_name: null, score: 0.25 }
        } as Detection;
        expect(videoReadingDisplayName(unknownReading, true, false, ruNamer, 'Неизвестная птица')).toBe('Неизвестная птица');
        expect(videoReadingDisplayName(unknownReading, false, false, ruNamer, 'Неизвестная птица')).toBe('Неизвестная птица');

        const unknownFallback = {
            ...bullfinch,
            video_classification_label: 'background',
            video_reading: null
        } as Detection;
        expect(videoReadingDisplayName(unknownFallback, true, false, ruNamer, 'Неизвестная птица')).toBe('Неизвестная птица');
    });

    it('falls back to the record name when video_reading is absent and the video reading agrees or matches', () => {
        expect(videoReadingDisplayName({ ...bullfinch, video_reading: null }, true, false, ruNamer, 'Неизвестная птица')).toBe('Снегирь');
        expect(videoReadingDisplayName({ ...bullfinch, video_reading: null }, true, true, ruNamer, 'Неизвестная птица')).toBe('Pyrrhula pyrrhula');
        expect(videoReadingDisplayName({ ...bullfinch, video_reading: null }, false, false, ruNamer, 'Неизвестная птица')).toBe('Pyrrhula pyrrhula');

        const pairedAgree = {
            ...bullfinch,
            display_name: 'Great Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Большая синица',
            video_classification_label: 'Parus major (Great Tit)',
            reading_agreement: 'agree',
            video_reading: null
        } as Detection;
        expect(videoReadingDisplayName(pairedAgree, true, false, ruNamer, 'Неизвестная птица')).toBe('Большая синица');

        const caseInsensitiveMatch = {
            ...bullfinch,
            reading_agreement: null,
            video_classification_label: 'EURASIAN BULLFINCH',
            video_reading: null
        } as Detection;
        expect(videoReadingDisplayName(caseInsensitiveMatch, true, false, ruNamer, 'Неизвестная птица')).toBe('Снегирь');
    });

    it('keeps the raw video label when video_reading is absent and the label describes another species', () => {
        const differentSpecies = {
            ...bullfinch,
            reading_agreement: 'cannot_compare',
            video_classification_label: 'Parus major',
            video_reading: null
        } as Detection;
        expect(videoReadingDisplayName(differentSpecies, true, false, ruNamer, 'Неизвестная птица')).toBe('Parus major');

        const manuallyRetaggedStaleAgree = {
            ...bullfinch,
            display_name: 'Great Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Большая синица',
            manual_tagged: true,
            reading_agreement: 'agree',
            video_classification_label: 'Eurasian bullfinch',
            video_reading: null
        } as Detection;
        expect(videoReadingDisplayName(manuallyRetaggedStaleAgree, true, false, ruNamer, 'Неизвестная птица')).toBe(
            'Eurasian bullfinch'
        );
    });

    it('returns an empty string when no video reading or label is present', () => {
        const none = { ...bullfinch, video_classification_label: undefined, video_reading: null } as Detection;
        expect(videoReadingDisplayName(none, true, false, ruNamer, 'Неизвестная птица')).toBe('');
    });
});
