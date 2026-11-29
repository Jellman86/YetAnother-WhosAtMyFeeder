import { beforeAll, describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import { addMessages, init } from 'svelte-i18n';
import RecordReadings from './RecordReadings.svelte';
import modalSource from '../DetectionModal.svelte?raw';
import enDetection from '../../i18n/locales/en/detection.json';
import type { ReadingDisagreement } from './reading-agreement';

const disagreement: ReadingDisagreement = {
    snapshot: { label: 'Corvus corone', scientific_name: 'Corvus corone', common_name: 'Carrion Crow', score: 0.98 },
    video: { label: 'Pica pica', scientific_name: 'Pica pica', common_name: 'Eurasian Magpie', score: 0.68 },
    needsPerson: true
};

function body(props: Partial<Parameters<typeof render<typeof RecordReadings>>[1]['props']> = {}): string {
    return render(RecordReadings, {
        props: { disagreement, snapshotName: 'Carrion Crow', videoName: 'Eurasian Magpie', videoInput: 'Cropped video frames', ...props }
    }).body;
}

/** The words the markup shows: every character outside a tag, with each tag read as a space. */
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
    addMessages('en', { detection: enDetection });
    init({ fallbackLocale: 'en', initialLocale: 'en' });
});

describe('the snapshot and video readings on a record', () => {
    it('shows both readings with their scores and says in words that a person is needed', () => {
        const html = body();
        expect(html).toContain('data-record-readings="needs-person"');
        expect(html).toContain('data-status-chip="attention"');
        const words = text(html);
        expect(words).toContain('Readings disagree');
        expect(words).toContain('The snapshot and the video named different birds.');
        expect(words).toMatch(/Snapshot Carrion Crow 98%/);
        expect(words).toMatch(/Video Eurasian Magpie 68% Cropped video frames/);
    });

    it('keeps the readings as evidence without amber once the owner has named the bird', () => {
        const html = body({ disagreement: { ...disagreement, needsPerson: false } });
        expect(html).toContain('data-record-readings="decided"');
        expect(html).not.toContain('data-status-chip');
        expect(text(html)).toContain('You chose the name shown.');
    });

    it('offers to score the clip again only when given the action', () => {
        expect(body()).not.toContain('data-record-readings-score-again');
        expect(body({ onscoreagain: () => {} })).toContain('data-record-readings-score-again');
    });

    it('names the video reading in the record the way it names the snapshot reading', () => {
        expect(modalSource).toContain('snapshotName={$birdNames(readingNamingInput(readings.snapshot), settingsStore.displayCommonNames, settingsStore.scientificNamePrimary).primary}');
        expect(modalSource).toContain('videoName={$birdNames(readingNamingInput(readings.video), settingsStore.displayCommonNames, settingsStore.scientificNamePrimary).primary}');
    });

    it('calls the action Score again everywhere on the record', () => {
        expect(text(body({ onscoreagain: () => {} }))).toContain('Score again');
        expect(modalSource).not.toContain('detection.video_analysis.gated_action');
        expect(modalSource).not.toContain("title={$_('actions.reclassify')}");
        expect(modalSource.match(/detection\.score_again/g)?.length).toBe(2);
    });

    it('offers Score again on the record only while a person is still needed', () => {
        expect(modalSource).toContain('onscoreagain={readings.needsPerson && videoPromotionGated && onReclassify ? handleReclassifyClick : undefined}');
    });

    it('says Score again asks for a new score, in the English fallback too', () => {
        expect(modalSource).not.toMatch(/default: '[^']*Reclassify/);
        expect(modalSource).not.toContain('apply it anyway');
        expect(modalSource).not.toContain('confirm to apply');
        // The notice's condition compares labels, so its heading claims no disagreement, and Score
        // again may use the snapshot when no clip is kept, so its sentence names no source.
        expect(modalSource).not.toContain('Video named a different bird');
        expect(modalSource).not.toContain('read the clip again');
        expect(modalSource).toContain("default: 'Video analysis has a result'");
        expect(modalSource).toContain('Choose Score again to score this capture again and use the new result if there is one');
        expect(enDetection.video_analysis.gated_title).toBe('Video analysis has a result');
        expect(enDetection.video_analysis.gated_desc).toContain('Choose Score again to score this capture again and use the new result if there is one');
    });

    it('replaces the held-back notice and the video card in the record rather than repeating them', () => {
        expect(modalSource).toContain('videoPromotionGated && hasOwnerDetectionActions && onReclassify && !readings');
        expect(modalSource).toMatch(/\{#if readings\}\s*<RecordReadings[\s\S]*?\{:else if detection\.video_classification_status === 'completed'/);
    });
});
