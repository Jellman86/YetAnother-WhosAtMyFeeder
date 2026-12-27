import { describe, expect, it } from 'vitest';
import { changedSince, editedFields, replayListEdits } from './form-edits';

const robin = { taxa_id: 1, scientific_name: 'Erithacus rubecula', common_name: 'Robin' };
const magpie = { taxa_id: 2, scientific_name: 'Pica pica', common_name: 'Magpie' };
const jay = { taxa_id: 3, scientific_name: 'Garrulus glandarius', common_name: 'Jay' };

describe('what a settings save sends', () => {
    const filled = { mqtt_server: 'mqtt', retention_days: 30, cameras: ['patio'], mqtt_password: '' };

    it('sends only the fields edited here, so a change saved in another tab is kept', () => {
        const savedElsewhere = { ...filled, retention_days: 90 };
        expect(editedFields({ ...filled, mqtt_server: 'broker' }, filled, savedElsewhere)).toEqual({ mqtt_server: 'broker' });
    });

    it('sends nothing for a value the form merely shows differently from the saved one', () => {
        expect(editedFields(filled, filled, { ...filled, cameras: null, retention_days: undefined })).toEqual({});
    });

    it('leaves out a value something else already saved and put in the form', () => {
        expect(editedFields({ ...filled, retention_days: 7 }, filled, { ...filled, retention_days: 7 })).toEqual({});
    });

    it('sends a secret only when one was typed', () => {
        const saved = { ...filled, mqtt_password: '***REDACTED***' };
        expect(editedFields(filled, filled, saved)).toEqual({});
        expect(editedFields({ ...filled, mqtt_password: 'typed' }, filled, saved)).toEqual({ mqtt_password: 'typed' });
    });

    it('sends a cleared value, and skips one the form does not hold', () => {
        expect(changedSince({ a: null, b: undefined, c: 0 }, { a: 'x', b: 'y', c: 1 })).toEqual({ a: null, c: 0 });
    });

    it('sends coordinates as one place, never half of a place saved elsewhere', () => {
        const place = { location_latitude: 51.5, location_longitude: -0.1, location_state: '', location_country: 'GB' };
        expect(editedFields({ ...place, location_latitude: 52 }, place, place)).toEqual({ ...place, location_latitude: 52 });
    });
});

describe('list edits made while the saved list was read again', () => {
    it('adds and removes what the owner did and keeps what arrived', () => {
        expect(
            replayListEdits(
                { labels: ['finch', 'crow'], species: [robin, magpie] },
                { labels: ['finch', 'gull'], species: [robin, jay] },
                { labels: ['finch', 'crow', 'heron'], species: [robin, magpie, jay] }
            )
        ).toEqual({ labels: ['finch', 'heron', 'gull'], species: [robin, jay] });
    });

    it('is the saved list when nothing was edited', () => {
        const before = { labels: ['crow'], species: [robin] };
        const onto = { labels: [], species: [magpie] };
        expect(replayListEdits(before, before, onto)).toEqual(onto);
    });
});
