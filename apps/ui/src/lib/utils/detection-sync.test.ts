import { describe, expect, it } from 'vitest';
import type { Detection } from '../api';
import { withLiveFields } from './detection-sync';

const record = {
    frigate_event: 'evt-1',
    display_name: 'Dunnock',
    score: 0.8,
    detection_time: '2026-11-26T08:00:00Z',
    camera_name: 'feeder',
    is_hidden: false
} as Detection;

describe('an open record follows the live store', () => {
    it('keeps the same record when nothing it shows has changed', () => {
        expect(withLiveFields(record, { camera_name: 'feeder' })).toBe(record);
        expect(withLiveFields(record, undefined)).toBe(record);
    });

    it('takes the fields the store changed, and ignores the ones it left undefined', () => {
        const next = withLiveFields(record, { display_name: 'Robin', score: undefined, bird_summary: null });
        expect(next).not.toBe(record);
        expect(next.display_name).toBe('Robin');
        expect(next.score).toBe(0.8);
    });

    it('never leaves the old bird’s names or identity beside a new bird', () => {
        const finch = { ...record, display_name: 'House Finch', category_name: 'House Finch', scientific_name: 'Haemorhous mexicanus', common_name: 'House Finch', taxa_id: 1001 } as Detection;
        // A light read of the row says which bird it is now, without its scientific name or identity.
        const next = withLiveFields(finch, { display_name: 'Poecile atricapillus', category_name: 'Poecile atricapillus' });
        expect(next).toMatchObject({ display_name: 'Poecile atricapillus', category_name: 'Poecile atricapillus' });
        expect([next.scientific_name, next.common_name, next.taxa_id]).toEqual([undefined, undefined, undefined]);
        // A patch that says nothing about the bird leaves them alone.
        expect(withLiveFields(finch, { score: 0.9 })).toMatchObject({ scientific_name: 'Haemorhous mexicanus', common_name: 'House Finch', taxa_id: 1001 });
    });

    it('notices a finished video reading and a changed comparison of the two readings', () => {
        expect(withLiveFields(record, { video_classification_timestamp: '2026-11-26T08:05:00Z' })).not.toBe(record);
        expect(withLiveFields(record, { reading_agreement: 'disagree' })).not.toBe(record);
        const reading = { label: 'Pica pica', scientific_name: 'Pica pica', common_name: 'Eurasian Magpie', score: 0.7 };
        expect(withLiveFields(record, { video_reading: reading })).not.toBe(record);
        expect(withLiveFields(record, { snapshot_reading: reading })).not.toBe(record);
    });

    it('notices a capture that starts or stops waiting for the owner', () => {
        const waiting = withLiveFields(record, { held_for_review: true });
        expect(waiting.held_for_review).toBe(true);
        expect(withLiveFields(waiting, { held_for_review: false }).held_for_review).toBe(false);
    });

    it('notices an owner species choice even when the name stays the same', () => {
        expect(withLiveFields(record, { classification_input: { source: 'owner_species_choice' } })).not.toBe(record);
    });

    it('never lets a list row with an older video reading roll back the one the record read', () => {
        const read = { ...record, video_classification_status: 'completed', video_classification_label: 'Pica pica',
            video_classification_timestamp: '2026-11-26T08:10:00Z', reading_agreement: 'disagree' } as Detection;
        const staleRow = { display_name: 'Robin', video_classification_status: 'processing', video_classification_label: undefined,
            video_classification_timestamp: '2026-11-26T08:01:00Z' } as Partial<Detection>;
        const next = withLiveFields(read, staleRow);
        expect(next.display_name).toBe('Robin');
        expect(next.video_classification_status).toBe('completed');
        expect(next.video_classification_timestamp).toBe('2026-11-26T08:10:00Z');
        // A row with no time for its video reading cannot prove it is newer either.
        expect(withLiveFields(read, { video_classification_status: 'processing' })).toBe(read);
        // A run that started later does replace it.
        const newer = withLiveFields(read, { video_classification_status: 'pending', video_classification_timestamp: '2026-11-26T09:00:00Z' });
        expect(newer.video_classification_status).toBe('pending');
    });

    it('notices a bird count change', () => {
        const counted = withLiveFields(record, { bird_summary: { count: 2 } as unknown as Detection['bird_summary'] });
        expect(counted).not.toBe(record);
    });

    it('notices a live patch that only sets video_classification_error', () => {
        const off = withLiveFields(record, { video_classification_error: 'auto_video_off' });
        expect(off).not.toBe(record);
        expect(off.video_classification_error).toBe('auto_video_off');

        const expired = withLiveFields(off, { video_classification_error: 'auto_video_backlog_expired' });
        expect(expired).not.toBe(off);
        expect(expired.video_classification_error).toBe('auto_video_backlog_expired');
    });

    it('notices a localized common_name update even when canonical display_name stays the same', () => {
        const english = {
            ...record,
            display_name: 'Great Tit',
            category_name: 'Parus major',
            scientific_name: 'Parus major',
            common_name: 'Great Tit',
            taxa_id: 145252
        } as Detection;
        const localized = withLiveFields(english, {
            display_name: 'Great Tit',
            common_name: 'Большая синица'
        });
        expect(localized).not.toBe(english);
        expect(localized.common_name).toBe('Большая синица');
    });

    it('keeps its own name when an update gives none for the same bird, and drops it when the bird changed', () => {
        const russian = {
            ...record, display_name: 'Dunnock', category_name: 'Prunella modularis',
            scientific_name: 'Prunella modularis', common_name: 'Лесная завирушка', taxa_id: 13988
        } as Detection;
        const same = withLiveFields(russian, { display_name: 'Dunnock', scientific_name: 'Prunella modularis', taxa_id: 13988, score: 0.99 });
        expect(same.common_name).toBe('Лесная завирушка');
        expect(same.score).toBe(0.99);

        // An edit that says nothing about the species leaves the name alone too.
        expect(withLiveFields(russian, { ai_analysis: 'Feeding' }).common_name).toBe('Лесная завирушка');

        const robin = withLiveFields(russian, { display_name: 'Robin', scientific_name: 'Erithacus rubecula', taxa_id: 13094 });
        expect(robin.common_name).toBeUndefined();
        expect(robin.display_name).toBe('Robin');
    });
});
