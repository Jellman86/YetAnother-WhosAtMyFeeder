import { describe, expect, it } from 'vitest';
import { changedSince, editedFields, filledAfterAdopting, replayListEdits, withCompanions } from './form-edits';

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

describe('settings that only make sense together', () => {
    it.each([
        ['custom alert rules', { notifications_mode: 'standard', notifications_notify_on_insert: true, notifications_notify_on_update: false, notifications_delay_until_video: false }, { notifications_mode: 'custom' }],
        ['a bird finder and its device', { bird_crop_accurate_detector: 'yolox_tiny', bird_crop_inference_provider: 'auto' }, { bird_crop_accurate_detector: 'rfdetr_nano' }],
        ['a custom day limit', { public_access_historical_days_mode: 'retention', public_access_historical_days: 7 }, { public_access_historical_days_mode: 'custom' }],
        ['a location no longer detected', { location_automatic: true, location_latitude: 51.5, location_longitude: -0.1, location_state: '', location_country: 'GB' }, { location_automatic: false }],
        ['chosen Garden channels', { garden_notifications_use_bird_channels: true, garden_notification_channels: ['telegram'] }, { garden_notifications_use_bird_channels: false }],
        ['one camera of several lists', { cameras: ['patio'], camera_roles: {}, garden_cameras: ['patio'], garden_motion_cameras: [] }, { garden_cameras: [] }]
    ])('sends %s as this page shows them, never mixed with another tab', (_name, shown, edit) => {
        expect(editedFields({ ...shown, ...edit }, shown, shown)).toEqual({ ...shown, ...edit });
    });

    it('keeps a filter list with the mode it was typed under when the saved mode changed', () => {
        const form = { notifications_filter_species_mode: 'whitelist', notifications_filter_species_whitelist_structured: [robin, jay] };
        expect(withCompanions({ notifications_filter_species_whitelist_structured: [robin, jay] }, form)).toEqual(form);
    });

    it('sends both halves of the one choice of how names are written', () => {
        const filled = { display_common_names: false, scientific_name_primary: false };
        // Common names only. The other half has not moved here, but another tab may have moved it.
        expect(editedFields({ ...filled, display_common_names: true }, filled, filled))
            .toEqual({ display_common_names: true, scientific_name_primary: false });
    });
});

describe('a value saved by something other than this form', () => {
    const filled = { inference_provider: 'auto', retention_days: 30 };
    const adopted = { inference_provider: 'intel_gpu', retention_days: 30 };

    it('can be set back to what the form first showed', () => {
        const now = filledAfterAdopting(filled, filled, adopted, { inference_provider: 'intel_gpu' });
        expect(editedFields(filled, now, adopted)).toEqual({ inference_provider: 'auto' });
    });

    it('is no edit of the owner’s once taken in', () => {
        const now = filledAfterAdopting(filled, filled, adopted, { inference_provider: 'intel_gpu' });
        expect(changedSince(adopted, now)).toEqual({});
    });

    it('leaves an edit already waiting as an edit', () => {
        const waiting = { ...filled, inference_provider: 'cpu' };
        const now = filledAfterAdopting(filled, waiting, waiting, { inference_provider: 'intel_gpu' });
        expect(editedFields(waiting, now, adopted)).toEqual({ inference_provider: 'cpu' });
    });
});

describe('list edits made while the saved list was read again', () => {
    it('adds and removes what the owner did and keeps what arrived', () => {
        expect(
            replayListEdits(
                { labels: ['finch', 'crow'], species: [robin, magpie], held: [] },
                { labels: ['finch', 'gull'], species: [robin, jay], held: [] },
                { labels: ['finch', 'crow', 'heron'], species: [robin, magpie, jay], held: [] }
            )
        ).toEqual({ labels: ['finch', 'heron', 'gull'], species: [robin, jay], held: [] });
    });

    it('replays the species held for review the same way (#1389)', () => {
        expect(
            replayListEdits(
                { labels: [], species: [], held: [robin] },
                { labels: [], species: [], held: [robin, jay] },
                { labels: [], species: [], held: [magpie] }
            ).held
        ).toEqual([magpie, jay]);
    });

    it('is the saved list when nothing was edited', () => {
        const before = { labels: ['crow'], species: [robin], held: [] };
        const onto = { labels: [], species: [magpie], held: [] };
        expect(replayListEdits(before, before, onto)).toEqual(onto);
    });
});
