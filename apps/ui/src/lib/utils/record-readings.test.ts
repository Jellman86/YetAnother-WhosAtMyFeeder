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

    it('keeps the same record when the detail says what it already shows', () => {
        const shown = { ...listRow, reading_agreement: 'disagree', snapshot_reading: snapshot, video_reading: video } as Detection;
        expect(withReadings(shown, { ...shown, snapshot_reading: { ...snapshot } } as Detection)).toBe(shown);
    });
});
