import { describe, expect, it } from 'vitest';
import type { Detection } from '../api';
import { readingsReadKey, withReadings } from './record-readings';

const listRow = {
    frigate_event: 'pigeon',
    display_name: 'Common Wood-Pigeon',
    score: 0.99,
    detection_time: '2026-10-02T09:00:00Z',
    camera_name: 'feeder',
    video_classification_status: 'completed',
    video_classification_label: 'Pica pica',
    video_classification_score: 0.67,
    video_classification_timestamp: '2026-10-02T09:03:00Z'
} as Detection;
const snapshot = { label: 'Columba palumbus', scientific_name: 'Columba palumbus', common_name: 'Common Wood-Pigeon', score: 0.99 };
const video = { label: 'Pica pica', scientific_name: 'Pica pica', common_name: 'Eurasian Magpie', score: 0.67 };

describe('readingsReadKey', () => {
    it('reads the owner detail of each record opened, whatever list it came from', () => {
        expect(readingsReadKey(listRow, undefined, true)).not.toBeNull();
        expect(readingsReadKey({ ...listRow, frigate_event: 'other' }, undefined, true)).not.toBe(readingsReadKey(listRow, undefined, true));
    });

    it('never reads for a guest, who is not given the readings', () => {
        expect(readingsReadKey(listRow, undefined, false)).toBeNull();
    });

    it('reads again when a video reading finishes or its run settles', () => {
        const opened = readingsReadKey(listRow, undefined, true);
        expect(readingsReadKey({ ...listRow, video_classification_timestamp: '2026-10-02T10:00:00Z' }, undefined, true)).not.toBe(opened);
        expect(readingsReadKey({ ...listRow, video_classification_label: 'Columba palumbus' }, undefined, true)).not.toBe(opened);
        expect(readingsReadKey(listRow, 7, true)).not.toBe(opened);
    });

    it('reads again when the species is blocked, and once more when the block is undone (#1309)', () => {
        const opened = readingsReadKey(listRow, undefined, true);
        const blocked = { ...listRow, classification_input: { source: 'owner_species_rejection' } } as Detection;
        expect(readingsReadKey(blocked, undefined, true)).not.toBe(opened);
        expect(readingsReadKey({ ...blocked, classification_input: null }, undefined, true)).toBe(opened);
    });

    it('does not read again for a change that cannot move the comparison', () => {
        const opened = readingsReadKey(listRow, undefined, true);
        expect(readingsReadKey({ ...listRow, is_favorite: true, ai_analysis: 'A note' }, undefined, true)).toBe(opened);
    });

    it('reads on completion even when the list still says the video reading is running', () => {
        const running = { ...listRow, video_classification_status: 'processing' } as Detection;
        expect(readingsReadKey(running, undefined, true)).toBeNull();
        const firstCompletion = readingsReadKey(running, 1, true);
        expect(firstCompletion).not.toBeNull();
        expect(readingsReadKey(running, 2, true)).not.toBe(firstCompletion);
    });

    it('waits while a video reading is still running', () => {
        expect(readingsReadKey({ ...listRow, video_classification_status: 'processing' }, undefined, true)).toBeNull();
        expect(readingsReadKey({ ...listRow, video_classification_status: 'pending' }, undefined, true)).toBeNull();
    });
});

describe('withReadings', () => {
    it('adds the readings the detail read found to the open record, and nothing else', () => {
        const detail = { ...listRow, display_name: 'Changed elsewhere', reading_agreement: 'disagree', snapshot_reading: snapshot, video_reading: video } as Detection;
        const next = withReadings(listRow, detail);
        expect(next.reading_agreement).toBe('disagree');
        expect(next.snapshot_reading).toEqual(snapshot);
        expect(next.video_reading).toEqual(video);
        expect(next.display_name).toBe('Common Wood-Pigeon');
    });

    it('clears a comparison the detail no longer holds', () => {
        const shown = { ...listRow, reading_agreement: 'disagree', snapshot_reading: snapshot, video_reading: video } as Detection;
        const next = withReadings(shown, { ...listRow, reading_agreement: 'agree' } as Detection);
        expect(next.reading_agreement).toBe('agree');
        expect(next.snapshot_reading).toBeNull();
        expect(next.video_reading).toBeNull();
    });

    it('keeps video_reading for agreeing and non-disagreeing records while clearing snapshot_reading', () => {
        const shown = { ...listRow, reading_agreement: 'disagree', snapshot_reading: snapshot, video_reading: video } as Detection;
        const bullfinchVideo = { label: 'Eurasian bullfinch', scientific_name: 'Pyrrhula pyrrhula', common_name: 'Снегирь', score: 0.93 };
        const next = withReadings(shown, {
            ...listRow,
            reading_agreement: 'agree',
            snapshot_reading: null,
            video_reading: bullfinchVideo
        } as Detection);
        expect(next.reading_agreement).toBe('agree');
        expect(next.snapshot_reading).toBeNull();
        expect(next.video_reading).toEqual(bullfinchVideo);
    });

    it('takes the finished video reading from the same answer as its comparison, and keeps owner edits', () => {
        const opened = { ...listRow, video_classification_status: 'processing', video_classification_label: undefined, video_classification_score: undefined,
            manual_tagged: true, classification_input: { source: 'owner_species_choice' }, display_name: 'Chosen by the owner' } as Detection;
        const detail = { ...listRow, display_name: 'Older name on the server', manual_tagged: false, classification_input: null,
            video_classification_timestamp: '2026-10-02T09:10:00Z', reading_agreement: 'disagree', snapshot_reading: snapshot, video_reading: video } as Detection;
        const next = withReadings(opened, detail);
        expect(next.video_classification_status).toBe('completed');
        expect(next.video_classification_label).toBe('Pica pica');
        expect(next.video_classification_score).toBe(0.67);
        expect(next.video_classification_timestamp).toBe('2026-10-02T09:10:00Z');
        expect(next.reading_agreement).toBe('disagree');
        expect(next.display_name).toBe('Chosen by the owner');
        expect(next.manual_tagged).toBe(true);
        expect(next.classification_input).toEqual({ source: 'owner_species_choice' });
    });

    it('never lets an older answer roll back a newer video reading', () => {
        const shown = { ...listRow, video_classification_timestamp: '2026-10-02T10:00:00Z', video_classification_label: 'Columba palumbus', reading_agreement: 'agree' } as Detection;
        const older = { ...listRow, video_classification_timestamp: '2026-10-02T09:03:00Z', reading_agreement: 'disagree', snapshot_reading: snapshot, video_reading: video } as Detection;
        expect(withReadings(shown, older)).toBe(shown);
    });

    it('keeps the same record when the detail says what it already shows', () => {
        const shown = { ...listRow, reading_agreement: 'disagree', snapshot_reading: snapshot, video_reading: video } as Detection;
        expect(withReadings(shown, { ...shown, snapshot_reading: { ...snapshot } } as Detection)).toBe(shown);
    });

    it('fills model provenance from the owner detail read without overwriting a local owner rename', () => {
        const detail = {
            ...listRow,
            model_id: 'small_birds/eu',
            model_name: 'Small Birds (Europe)',
            model_artifact_id: 7,
            model_output_index: 42
        } as Detection;
        const filled = withReadings(listRow, detail);
        expect(filled.model_id).toBe('small_birds/eu');
        expect(filled.model_name).toBe('Small Birds (Europe)');
        expect(filled.model_artifact_id).toBe(7);
        expect(filled.model_output_index).toBe(42);

        const locallyRenamed = {
            ...listRow,
            manual_tagged: true,
            display_name: 'Eurasian Wren',
            model_id: null,
            model_name: null,
            model_artifact_id: null,
            model_output_index: null
        } as Detection;
        const kept = withReadings(locallyRenamed, detail);
        expect(kept.model_id).toBeNull();
        expect(kept.model_name).toBeNull();
    });
});
